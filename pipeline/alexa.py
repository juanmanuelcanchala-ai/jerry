#!/usr/bin/env python3
"""Pedidos de Jerry 2.0 a Alexa, en el grupo de WhatsApp «Jerry <> Alexa».

25-nov. Francisco (cmo) pidió que Jerry pudiera pedirle a Alexa lo de marketing y la landing pública. Juan: «ya hay un grupo
llamado Jerry <> Alexa; en él Jerry puede arrobar a Alexa y pedirle lo que necesita».

- pedir(): manda un pedido al grupo, arrobando a Alexa, de parte de quien lo pidió. Lo usa encargo.py con «para_alexa» de
  ENTREGA.json (después de la entrega principal, una vez por encargo). A mano: `alexa.py pedir`.
- pasada(): corre con el timer jerry-alexa, cada minuto. Lo que Alexa contesta en el grupo le llega a quien hizo el pedido,
  en su chat (DM, o un grupo de wa-grupos.json donde Jerry escribe), citando su mensaje: el texto y los archivos (imágenes,
  videos, audios y PDFs). Para elegir el pedido: si Alexa cita uno, ese; si no cita nada, el último pedido abierto. Si cita
  otro mensaje (por ejemplo, uno de Juan), no se reenvía. Un pedido queda abierto DIAS_ABIERTO días.
- Jerry nunca le contesta a Alexa solo. No hay ida y vuelta automática: Alexa puede ser otro agente, y así no hay bucles. Si
  quien pidió quiere algo más, se lo dice a Jerry y sale otro pedido.

Estado: state/alexa.json (pedidos y reenvíos). Apagar: touch state/alexa-off. El grupo y Alexa salen de CONFIG;
state/alexa-config.json pisa esos valores (p. ej. si Alexa cambia de número).
Uso:
  alexa.py pedir --de <nombre> --destino wa:<jid> [--cita <msg_id>] [--cita-de <jid>] [--encargo <id>] [--titulo <t>] <texto>
  alexa.py pasada      (lo que corre el timer)
  alexa.py estado      (los pedidos y los reenvíos)
"""
import argparse
import fcntl
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

HOME = Path.home()
PIPELINE = Path(__file__).resolve().parent
STATE = HOME / "pipeline" / "state"
SCRIPTS = HOME / ".hermes" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

CONFIG = {
    "grupo": "120363000000000303@g.us",                                  # «Jerry <> Alexa» (lo creó Alejo Roca el 25-nov)
    "alexa": ["573000000103@s.whatsapp.net", "100000000000201@lid"],    # su número y su LID en ese grupo
    "mencion": "100000000000201@lid",   # el grupo usa LIDs: Juan arrobó a Alejandro con «@<LID>»
}
DIAS_ABIERTO = 7
REENVIO_INTENTOS = 5           # un reenvío que falla por algo pasajero se intenta en las pasadas siguientes
TEXTO_MAX = 3000
MEDIA_DIR = HOME / "whatsapp-jerry" / "media" / "alexa"
COMO = {"imagen": "image", "video": "video", "audio": "audio", "documento": "document"}


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def _db():
    import dm_bandeja as db
    return db


def config():
    c = dict(CONFIG)
    try:
        extra = json.loads((STATE / "alexa-config.json").read_text())
        if isinstance(extra, dict):
            c.update({k: v for k, v in extra.items() if k in CONFIG})
    except Exception:
        pass
    c["alexa"] = [str(x).strip().lower() for x in (c.get("alexa") or []) if str(x).strip()]
    return c


def off():
    return (STATE / "alexa-off").exists()


@contextmanager
def _lock():
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "alexa.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def leer():
    try:
        st = json.loads((STATE / "alexa.json").read_text())
    except Exception:
        st = {}
    st = st if isinstance(st, dict) else {}
    st.setdefault("pedidos", [])
    st.setdefault("reenvios", {})
    return st


def guardar(st):
    p = STATE / "alexa.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    os.replace(tmp, p)


def _limpio(t, n=TEXTO_MAX):
    db = _db()
    t = db.SECRETO_RE.sub("(dato sensible quitado)", str(t or "")).strip()
    return t[:n]


def _usuario(jid):
    return str(jid or "").split("@")[0].split(":")[0]


def cuerpo_pedido(texto, de="", c=None):
    """El mensaje que ve Alexa: la mención primero (WhatsApp la muestra con su nombre), el pedido y de parte de quién."""
    c = c or config()
    t = _limpio(texto)
    de = re.sub(r"\s+", " ", str(de or "")).strip()[:60]
    # 26-nov (Juan: «quita eso de (Lo pide Juan)»): lo que pide Juan sale sin firma; el resto lleva de parte de quién.
    if de and de.lower() not in t.lower() and not re.match(r"juan\b", de, re.I):
        t += f"\n\n(Lo pide {de}.)"
    return f"@{_usuario(c['mencion'])} {t}"


# ---------------------------------------------------------------- pedir

def pedir(texto, de="", destino="", cita=None, cita_de=None, encargo=None, titulo=""):
    """Manda el pedido al grupo de Alexa y lo anota. Con `encargo`, una sola vez por encargo: si ya salió, devuelve el
    pedido anotado; si quedó a medias (se cortó entre el envío y la anotación), lo busca en el chat antes de mandarlo de
    nuevo. Lanza ConnectionError (pasajero: se reintenta) o RuntimeError."""
    if off():
        raise RuntimeError("los pedidos a Alexa están apagados (state/alexa-off)")
    if not str(texto or "").strip():
        raise RuntimeError("pedido vacío")
    db, c = _db(), config()
    cuerpo = cuerpo_pedido(texto, de, c)
    pid = str(encargo or f"m-{int(time.time())}")
    with _lock():
        st = leer()
        p = next((x for x in st["pedidos"] if x.get("id") == pid), None)
        if p and p.get("estado") != "enviando":
            return p
        if p is None:
            p = {"id": pid, "ts": int(time.time()), "de": str(de or "")[:60], "destino": str(destino or ""),
                 "cita": cita or None, "cita_de": cita_de or None, "encargo": encargo or None,
                 "titulo": str(titulo or "")[:120], "texto": _limpio(texto), "estado": "enviando", "msg_id": None}
            st["pedidos"].append(p)
            guardar(st)
        llego = db._wa_ya_llego(c["grupo"], cuerpo, p["ts"]) if p.get("enviado_at") else None
        if not llego:
            if not db.wa_vivo():
                raise ConnectionError("wacli: el servicio de WhatsApp (wacli-jerry) no está corriendo")
            p["enviado_at"] = int(time.time())
            guardar(st)
            t0 = time.time()
            args = ["send", "text", f"--to={c['grupo']}", f"--message={cuerpo}", "--no-preview", f"--mention={c['mencion']}"]
            try:
                rc, d, err = db._wacli(args, escribe=True)
            except Exception as x:   # p. ej. TimeoutExpired: pudo salir igual
                rc, d, err = 124, {}, str(x)[:200]
            if rc == 0 and d.get("success") is not False:
                data = d.get("data") if isinstance(d.get("data"), dict) else {}
                llego = {"id": data.get("id") or data.get("msg_id") or data.get("MsgID") or data.get("message_id")}
            else:
                llego = db._wa_ya_llego(c["grupo"], cuerpo, t0)
                if not llego:
                    msg = "wacli send: rc=%s %s" % (rc, db._wa_enmascarar(str(d.get("error") or err)[:200]))
                    raise (ConnectionError if rc == 124 or db.WA_TRANSITORIO.search(msg) else RuntimeError)(msg)
        p["msg_id"] = str(llego.get("id") or "") or None
        p["estado"] = "abierto"
        guardar(st)
        log(f"pedido {pid} a Alexa (de {p.get('de') or '¿?'}): msg {p['msg_id']}")
        return p


# ---------------------------------------------------------------- pasada: lo que contesta Alexa

def _wacli_db():
    db = _db()
    return db._wa_store() / "wacli.db"


def mensajes_del_grupo(desde_ts, c=None, ruta=None):
    """Los mensajes del grupo de Alexa desde `desde_ts` (de wacli.db, solo lectura: la lista de wacli no trae la cita)."""
    c = c or config()
    con = sqlite3.connect(f"file:{ruta or _wacli_db()}?mode=ro", uri=True, timeout=10)
    try:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "select msg_id, sender_jid, sender_name, ts, from_me, text, display_text, quoted_msg_id, reaction_to_id, "
            "media_type, media_caption, filename, mime_type, local_path, revoked from messages "
            "where chat_jid = ? and ts >= ? order by ts asc limit 500", (c["grupo"], int(desde_ts))).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def es_de_alexa(m, c=None):
    c = c or config()
    db = _db()
    if m.get("from_me") or m.get("revoked") or m.get("reaction_to_id"):
        return False
    return (db._wa_norm(m.get("sender_jid")) or "") in {db._wa_norm(a) for a in c["alexa"]}


def pedido_de(m, pedidos, ahora=None):
    """El pedido al que contesta el mensaje `m` de Alexa: el que cita; si no cita nada, el último abierto antes del
    mensaje. Si cita otro mensaje (de Juan o de otra persona del grupo), ninguno: esa charla no es de un pedido."""
    ahora = ahora or time.time()
    vivos = [p for p in pedidos if p.get("estado") == "abierto" and p.get("ts", 0) <= int(m.get("ts") or 0)
             and ahora - p.get("ts", 0) < DIAS_ABIERTO * 86400]
    q = str(m.get("quoted_msg_id") or "")
    if q:
        return next((p for p in pedidos if p.get("msg_id") and p["msg_id"] == q and p.get("estado") == "abierto"), None)
    return max(vivos, key=lambda p: p.get("ts", 0)) if vivos else None


def _destino_ok(destino):
    """(jid, es_grupo) si se le puede escribir al destino del pedido; None si no."""
    db = _db()
    if not str(destino or "").startswith("wa:"):
        return None
    jid = destino[3:]
    g = db._wg_jid(jid)
    if g:
        ok = not db.wg_off() and (db.wg_config()["grupos"].get(g) or {}).get("modo") in ("reportes", "equipo", "menciones")
        return (g, True) if ok else None
    try:
        return (db._wa_norm(jid), False) if db.Ctx([]).wa_autorizado(destino) else None
    except Exception:
        return None


def _para_grupo(t):
    """Lo que sale en un grupo lleva los filtros de las entregas de encargo.py (sin links de afuera, teléfonos ni @)."""
    import importlib.util
    sp = importlib.util.spec_from_file_location("encargo_alexa", PIPELINE / "encargo.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m.texto_para_grupo(t)


def texto_reenvio(p, m):
    t = str(m.get("text") or m.get("media_caption") or m.get("display_text") or "").strip()
    t = re.sub(r"@\d{6,20}\b", "", t).strip()   # las @ del grupo (a Jerry, a Juan) no sirven afuera
    tema = re.sub(r"\s+", " ", p.get("titulo") or (p.get("texto") or "")[:80]).strip()
    cab = f"🎨 Alexa respondió a tu pedido «{tema}»"
    return (cab + (":\n\n" + t if t else "."))[:TEXTO_MAX]


def _reenviar(p, m, wm=None):
    """Reenvía un mensaje `m` de Alexa al destino del pedido `p`: el texto y, si trae, el archivo. Devuelve lo que pasó."""
    db = _db()
    dest = _destino_ok(p.get("destino"))
    if not dest:
        return "sin destino: no reenvío (ni WhatsApp autorizado ni grupo de la lista)"
    jid, es_grupo = dest
    texto = texto_reenvio(p, m)
    if es_grupo:
        texto = _para_grupo(texto)
    cita, cita_de = p.get("cita"), p.get("cita_de")
    medio = str(m.get("media_type") or "").strip()
    cls, ruta = None, None
    if medio:
        if wm is None:
            import wa_medios as wm
        cls = wm.clase(medio, m.get("mime_type"))
        if cls:
            ruta = wm.bajar(config()["grupo"], {"id": m["msg_id"], "medio": medio, "mime": m.get("mime_type"),
                                                "local": m.get("local_path")},
                            MEDIA_DIR / re.sub(r"[^\w.-]", "", p["id"])[:80], db._wacli,
                            almacen=db._wa_store() / "media", transitorio=db.WA_TRANSITORIO)
        else:
            nombre = str(m.get("filename") or medio)
            texto += f"\n\n(Mandó un archivo que no puedo reenviar: {nombre[:80]}. Está en el grupo con Alexa.)"
    if ruta:
        # el texto va al pie del archivo; si no entra, el pie es la cabecera y el texto sale después, aparte
        pie = texto if len(texto) <= 1000 else texto.split("\n", 1)[0]
        db.wa_enviar_archivo(jid, ruta, COMO[cls], pie, cita, cita_de if es_grupo else None)
        if pie != texto:
            resto = texto.split("\n", 1)[1].strip()
            db.wa_enviar_grupo(jid, resto) if es_grupo else db.wa_enviar(jid, resto)
        return "reenviado con archivo"
    if es_grupo:
        db.wa_enviar_grupo(jid, texto, cita, cita_de)
    else:
        db.wa_enviar(jid, texto, cita)
    return "reenviado"


def pasada(ahora=None, ruta_db=None, wm=None):
    """Reenvía lo nuevo que Alexa escribió en el grupo. Devuelve la lista de (msg_id, resultado)."""
    if off():
        return []
    db, c = _db(), config()
    ahora = ahora or time.time()
    hechos = []
    with _lock():
        st = leer()
        cambio = False
        for p in st["pedidos"]:   # se cierran los viejos
            if p.get("estado") == "abierto" and ahora - p.get("ts", 0) >= DIAS_ABIERTO * 86400:
                p["estado"] = "cerrado"
                cambio = True
        abiertos = [p for p in st["pedidos"] if p.get("estado") == "abierto"]
        if not abiertos:
            if cambio:
                guardar(st)
            return []
        if not db.wa_vivo():
            if cambio:
                guardar(st)
            return [("-", "WhatsApp caído: la próxima pasada")]
        desde = min(p["ts"] for p in abiertos)
        for m in mensajes_del_grupo(desde, c, ruta_db):
            mid = str(m.get("msg_id") or "")
            r = st["reenvios"].get(mid) or {}
            if not mid or r.get("ok") or r.get("descartado") or not es_de_alexa(m, c):
                continue
            p = pedido_de(m, st["pedidos"], ahora)
            if not p:
                st["reenvios"][mid] = {"descartado": "sin pedido", "ts": int(ahora)}
                cambio = True
                hechos.append((mid, "sin pedido: no se reenvía"))
                continue
            try:
                res = _reenviar(p, m, wm)
                st["reenvios"][mid] = {"ok": True, "pedido": p["id"], "ts": int(ahora), "resultado": res}
                p.setdefault("respuestas", []).append(mid)
            except ConnectionError as x:
                n = int(r.get("intentos") or 0) + 1
                st["reenvios"][mid] = {"intentos": n, "pedido": p["id"], "ts": int(ahora), "error": str(x)[:200],
                                       **({"descartado": "demasiados intentos"} if n >= REENVIO_INTENTOS else {})}
                res = f"falló (pasajero, intento {n}): {str(x)[:120]}"
            except Exception as x:
                st["reenvios"][mid] = {"descartado": "error", "pedido": p["id"], "ts": int(ahora), "error": str(x)[:200]}
                res = f"falló: {str(x)[:160]}"
            cambio = True
            hechos.append((mid, res))
            log(f"respuesta de Alexa {mid} → pedido {p['id']}: {res}")
        if len(st["reenvios"]) > 2000:   # se poda lo viejo
            viejos = sorted(st["reenvios"].items(), key=lambda kv: kv[1].get("ts", 0))[:-1500]
            for k, _ in viejos:
                st["reenvios"].pop(k, None)
        st["pedidos"] = [p for p in st["pedidos"] if p.get("estado") != "cerrado" or ahora - p.get("ts", 0) < 60 * 86400]
        if cambio:
            guardar(st)
    return hechos


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="Pedidos de Jerry a Alexa (grupo «Jerry <> Alexa»)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("pedir")
    a.add_argument("--de", default="")
    a.add_argument("--destino", default="")
    a.add_argument("--cita")
    a.add_argument("--cita-de")
    a.add_argument("--encargo")
    a.add_argument("--titulo", default="")
    a.add_argument("texto")
    sub.add_parser("pasada")
    sub.add_parser("estado")
    x = ap.parse_args(argv)
    if x.cmd == "pedir":
        p = pedir(x.texto, x.de, x.destino, x.cita, x.cita_de, x.encargo, x.titulo)
        print(json.dumps(p, ensure_ascii=False))
    elif x.cmd == "pasada":
        for mid, res in pasada():
            print(mid, res)
    else:
        st = leer()
        for p in st["pedidos"][-30:]:
            print(f"{time.strftime('%m-%d %H:%M', time.gmtime(p.get('ts', 0)))} {p.get('estado'):9} {p.get('id')} "
                  f"de {p.get('de') or '¿?'} → {p.get('destino') or '-'}: {(p.get('texto') or '')[:70]!r} "
                  f"respuestas={len(p.get('respuestas') or [])}")


if __name__ == "__main__":
    main()
