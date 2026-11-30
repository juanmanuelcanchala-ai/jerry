#!/usr/bin/env python3
"""Jerry 2.0 y el resto del equipo (29-nov, Juan, decisión 4 del PDF Jerry_Bloqueos_29nov: «Sí, con límites»).
Tres cosas que antes terminaban en «Me bloquea» para Juan:

1. Pedidos a una persona del equipo. Cuando alguien del equipo se lo pide (Francisco: «pídeles a Alejandro y a Juan
   Diego las decisiones de Agencias», «recuérdales los plazos de App Store»), Jerry le escribe a esa persona de
   personas.json para pedirle una decisión o un dato («decision») o para recordarle un plazo («recordatorio»), y le pasa
   la respuesta a quien lo pidió por el chat de la entrega.
   - Canal: el WhatsApp de Jerry si la persona tiene «whatsapp»; si no, DM de Discord (su id de personas.json); si
     tampoco, correo @funnelchat.com (sin seguimiento: la respuesta no pasa por la bandeja, así que el correo le pide
     contestarle directo a quien lo pidió; el 29-nov las 19 personas tienen WhatsApp o Discord).
   - La respuesta la reconoce la bandeja (dm_bandeja.py: «pedidos_de_jerry» en la entrada del contestador y
     «responde_pedido» en la decisión) y la anota en este estado; pasada() se la reenvía a quien lo pidió.
   - Sin respuesta: un recordatorio cada RECORDATORIO_S (como mucho RECORDATORIOS); CIERRE_S después del último, se
     cierra y se le avisa a quien lo pidió.
   - Límites: solo personas de personas.json (nunca clientes ni números de afuera) y nunca Juan (lo suyo sigue por
     «para_juan»: el «Me bloquea» por privado); nada de plata ni accesos (PROHIBIDO_RE); como mucho TOPE_PERSONA_DIA
     mensajes por persona por día y TOPE_DIA en total (lo que no entra sale al día siguiente); un mismo pedido no se
     repite antes de DUP_S; un WhatsApp por pasada y con los 90-130 s entre envíos de la bandeja.
2. Correo nuevo (correo()): solo a direcciones @funnelchat.com que no sean buzones de rol ni la de Jerry
   (encargo.correo_autorizado), con el SMTP de encargo.py; sin claves ni contraseñas en el texto; como mucho
   CORREOS_DIA por día y CORREOS_DEST_DIA por dirección; registro en logs/equipo.log y en el estado.
3. Avisos «cuando cambie» (avisar()): una issue que se cierra o se reabre («cambio») o que sale a producción
   («produccion»: el evento de state/produccion.jsonl), a un correo @funnelchat.com, a un chat de WhatsApp que la bandeja
   puede contestar (1:1 o un grupo de wa-grupos.json) o a un DM de Discord de alguien de personas.json. Se miran cada
   AVISOS_CADA_S; vencen a los AVISO_DIAS. Los avisos de producción de los reportes por WhatsApp siguen en
   avisar-en-prod.json (dm_bandeja): si ya hay ahí una promesa de la misma issue para el mismo chat, acá no se repite.

Lo usa encargo.py con «para_equipo», «correos» y «avisar_cuando» de ENTREGA.json (después de la entrega, una vez por
encargo). Corre con el timer jerry-equipo (cada minuto). Estado: state/equipo.json. Registro: logs/equipo.log.
Interruptores: state/equipo-pedidos-off, state/equipo-correo-off y state/equipo-avisos-off (cada uno apaga lo suyo:
lo nuevo se rechaza y lo pendiente queda quieto).

Uso:
  equipo.py pedir --a <persona> --texto T --de <nombre> --destino <wa:jid|mail:dir|id de Discord>
                  [--tipo decision|recordatorio] [--titulo T] [--encargo ID]
  equipo.py correo --para <dir@funnelchat.com> --asunto A --texto T [--de <nombre>] [--encargo ID]
  equipo.py avisar --issue <Repo#N|link> --destino D --cuando cambio|produccion [--de <nombre>] [--titulo T]
  equipo.py pasada      (lo que corre el timer)
  equipo.py estado
"""
import argparse
import fcntl
import hashlib
import json
import os
import random
import re
import sys
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

HOME = Path.home()
PIPELINE = Path(__file__).resolve().parent
STATE = HOME / "pipeline" / "state"
LOGF = HOME / "pipeline" / "logs" / "equipo.log"
AVISOS_PROD = HOME / "whatsapp-jerry" / "avisar-en-prod.json"
SCRIPTS = HOME / ".hermes" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

ORG = "Funnelchat20"
DOMINIO = "funnelchat.com"
TIPOS = ("decision", "recordatorio")
CUANDO = ("cambio", "produccion")
RECORDATORIO_S = 86400       # un recordatorio no sale antes de 24 h del mensaje anterior
RECORDATORIOS = 2            # después del pedido, como mucho 2 recordatorios
CIERRE_S = 86400             # 24 h después del último recordatorio sin respuesta: se cierra y se avisa
DUP_S = 86400                # el mismo pedido a la misma persona no sale dos veces en 24 h
TOPE_PERSONA_DIA = 4         # mensajes de pedidos (y recordatorios) a una misma persona por día (UTC)
TOPE_DIA = 30                # en total por día
CORREOS_DIA, CORREOS_DEST_DIA = 20, 5
AVISOS_CADA_S = 600
AVISO_DIAS = 30
TEXTO_MAX = 3000
PEDIDOS_MAX = 400            # el estado guarda los últimos (los abiertos nunca se podan)

# 29-nov (Juan: «nada de plata ni accesos por esta vía»): esto no sale como pedido; va a Juan («para_juan»)
PROHIBIDO_RE = re.compile(
    r"(?i)\b(cobr(ar|arle|arles|o|os|e|en)|reembols\w*|devoluci[oó]n del (dinero|pago)|devolver (el|la|los|las) "
    r"(dinero|pagos?|plata)|anular (la |una |las )?facturas?|emitir (la |una |las )?facturas?|precios?|descuentos?|"
    r"regal(ar|arle|e) (un |el )?plan|transferencias?|tarjetas? de cr[eé]dito|"
    r"(dar|darle|darles|dale|dales|(le|les) d[eé]n?|quitar|quitarle|quitarles|qu[ií]tale|qu[ií]tales|otorgar|"
    r"otorgarle|conceder|concederle|compartir|compartirle|comp[aá]rtele|pasar|pasarle|p[aá]sale|p[aá]sales|mandar|"
    r"mandarle|m[aá]ndale|enviar|enviarle|env[ií]ale|habilitar|habilitarle|habil[ií]tale|revocar|revocarle|rev[oó]cale)"
    r"( el| la| los| las| un| una)? (accesos?|permisos?|contraseñas?|claves?|tokens?|credenciales?)|"
    r"contraseñas?|passwords?|api[ _-]?keys?|credenciales?)\b")
CREDENCIAL_RE = re.compile(r"(?i)\b(contraseñas?|passwords?|api[ _-]?keys?|credenciales?|tokens? de acceso)\b")


def log(msg):
    linea = time.strftime("%Y-%m-%d %H:%M:%S") + " " + str(msg)
    print(linea, flush=True)
    try:
        LOGF.parent.mkdir(parents=True, exist_ok=True)
        with open(LOGF, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    except Exception:
        pass


def _db():
    import dm_bandeja as db
    return db


_MODS = {}


def _modulo(nombre, archivo):
    if nombre not in _MODS:
        import importlib.util
        sp = importlib.util.spec_from_file_location(nombre, PIPELINE / archivo)
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        _MODS[nombre] = m
    return _MODS[nombre]


def _encargo_mod():
    """encargo.py como módulo: su SMTP (armar_correo, enviar_correo), su control de destinatario (correo_autorizado) y
    sus filtros para grupos (texto_para_grupo)."""
    return _modulo("encargo_equipo", "encargo.py")


def _alexa_mod():
    """alexa.py: el mismo control de destino para reenviar una respuesta (_destino_ok) que los pedidos a Alexa."""
    return _modulo("alexa_equipo", "alexa.py")


def off(que):
    """que: "pedidos", "correo" o "avisos"."""
    return (STATE / f"equipo-{que}-off").exists()


@contextmanager
def _lock():
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "equipo.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def leer():
    try:
        st = json.loads((STATE / "equipo.json").read_text())
    except Exception:
        st = {}
    st = st if isinstance(st, dict) else {}
    for k, v in (("pedidos", []), ("correos", []), ("avisos", []), ("dia", {})):
        if not isinstance(st.get(k), type(v)):
            st[k] = v
    return st


ABIERTOS = ("por_enviar", "enviado", "respondido", "sin_respuesta")


def guardar(st):
    if len(st["pedidos"]) > PEDIDOS_MAX:   # se podan los cerrados más viejos; los abiertos nunca
        sobran = len(st["pedidos"]) - PEDIDOS_MAX
        fuera = set()
        for i, p in enumerate(st["pedidos"]):
            if len(fuera) >= sobran:
                break
            if p.get("estado") not in ABIERTOS:
                fuera.add(i)
        st["pedidos"] = [p for i, p in enumerate(st["pedidos"]) if i not in fuera]
    st["correos"] = st["correos"][-PEDIDOS_MAX:]
    st["avisos"] = [a for a in st["avisos"] if a.get("estado") in ("activo", "avisando")
                    or time.time() - int(a.get("ts") or 0) < 2 * AVISO_DIAS * 86400]
    desde = _hoy(time.time() - 8 * 86400)
    st["dia"] = {k: v for k, v in st["dia"].items() if k >= desde}
    p = STATE / "equipo.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    os.replace(tmp, p)


def _hoy(t=None):
    return time.strftime("%Y-%m-%d", time.gmtime(t if t is not None else time.time()))


def _limpio(t, n=TEXTO_MAX):
    db = _db()
    t = db.SECRETO_RE.sub("(dato sensible quitado)", str(t or "")).strip()
    return t[:n]


def _una_linea(t, n=120):
    return re.sub(r"\s+", " ", str(t or "")).strip()[:n]


def _sin_tildes(s):
    s = unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip().lower()


def _pila(nombre):
    return (str(nombre or "").split() or [""])[0]


def _fecha(t):
    return time.strftime("%d-%m %H:%M UTC", time.gmtime(t or 0))


# ---------------------------------------------------------------- personas

def personas():
    try:
        p = json.loads((STATE / "personas.json").read_text())
    except Exception:
        p = {}
    return {str(k): v for k, v in p.items() if not str(k).startswith("_") and isinstance(v, dict)}


def _lista(x):
    return [x] if isinstance(x, str) else [y for y in (x or []) if isinstance(y, str)]


def buscar(quien, ps=None):
    """(clave, ficha) de personas.json por su clave, su nombre completo o el comienzo de su nombre («Alejandro», «Juan
    Diego»). Lanza ValueError si no está o si el nombre es de dos personas distintas (dos claves con el mismo nombre son
    la misma persona con dos números: vale la primera)."""
    ps = personas() if ps is None else ps
    q = _sin_tildes(quien)
    if not q:
        raise ValueError("falta a quién")
    if str(quien).strip() in ps:
        k = str(quien).strip()
        return k, ps[k]
    for prueba in (lambda n: n == q, lambda n: n.startswith(q + " ")):
        claves = [k for k, v in ps.items() if prueba(_sin_tildes(v.get("nombre")))]
        nombres = {_sin_tildes(ps[k].get("nombre")) for k in claves}
        if len(nombres) == 1:
            return claves[0], ps[claves[0]]
        if len(nombres) > 1:
            raise ValueError(f"«{_una_linea(quien, 40)}» puede ser {', '.join(sorted(ps[k]['nombre'] for k in claves))}: "
                             "di el nombre completo")
    raise ValueError(f"«{_una_linea(quien, 40)}» no está en personas.json (solo le escribo al equipo)")


def es_juan(clave, ficha):
    return ficha.get("rol") == "approver"


def canal_de(clave, ficha):
    """("wa", "wa:<jid>") | ("discord", "<id>") | ("mail", "mail:<dir>"). ValueError si no hay por dónde."""
    db = _db()
    wa = [j for j in (db._wa_norm(x) for x in _lista(ficha.get("whatsapp"))) if j]
    if wa:
        return "wa", "wa:" + next((j for j in wa if j.endswith("@s.whatsapp.net")), wa[0])
    if re.fullmatch(r"\d{15,21}", clave):
        return "discord", clave
    for em in _lista(ficha.get("email")):
        em = em.strip().lower()
        if em.endswith("@" + DOMINIO):
            return "mail", "mail:" + em
    raise ValueError(f"{ficha.get('nombre') or clave} no tiene WhatsApp, Discord ni correo @{DOMINIO} en personas.json")


def _destino_valido(destino):
    """El chat de quien lo pidió: wa:<jid> (lo que acepta alexa._destino_ok), mail:<dir> de @funnelchat.com o el id de
    Discord de alguien de personas.json (solo o como «dc:<id>:<canal>», el «para» de un encargo pedido por Discord)."""
    d = str(destino or "").strip()
    if d.startswith("wa:"):
        return bool(_alexa_mod()._destino_ok(d))
    if d.startswith("mail:"):
        dir_ = d[5:].lower()
        return dir_.endswith("@" + DOMINIO) and _encargo_mod().correo_autorizado(dir_)
    d = _discord_id(d)
    return bool(re.fullmatch(r"\d{15,21}", d)) and d in personas()


def _discord_id(d):
    """El id de Discord de «dc:<id>[:<canal>]» (el «para» de un encargo pedido por Discord) o de «<id>»."""
    d = str(d or "").strip()
    return d.split(":")[1] if d.startswith("dc:") and d.count(":") >= 1 else d


# ---------------------------------------------------------------- 1. pedidos

def texto_pedido(p):
    nombre, de, t = _pila(p.get("nombre")), p.get("de") or "alguien del equipo", p.get("texto") or ""
    if p.get("canal") == "mail":   # por correo no hay seguimiento: la respuesta no pasa por la bandeja
        dest = str(p.get("destino") or "")
        a_quien = f"{de} ({dest[5:]})" if dest.startswith("mail:") else de
        intro = ("Te escribo de parte de {de} para recordarte esto:" if p.get("tipo") == "recordatorio"
                 else "{de} me pidió consultarte esto:").format(de=de)
        return f"Hola, {nombre}. {intro}\n\n{t}\n\nRespóndele directo a {a_quien}: por correo no puedo pasarle tu respuesta."
    if p.get("tipo") == "recordatorio":
        return (f"Hola, {nombre}. Te escribo de parte de {de} para recordarte esto:\n\n{t}\n\n"
                "Si ya está o tienes alguna novedad, cuéntame por acá y se lo paso.")
    return f"Hola, {nombre}. {de} me pidió consultarte esto:\n\n{t}\n\nCuando puedas, respóndeme por acá y se lo paso."


def texto_recordatorio(p):
    nombre, de, t = _pila(p.get("nombre")), p.get("de") or "alguien del equipo", p.get("texto") or ""
    if p.get("tipo") == "recordatorio":
        return f"{nombre}, te lo vuelvo a recordar de parte de {de}:\n\n{t[:1200]}\n\nSi ya está, avísame por acá."
    return (f"{nombre}, te lo recuerdo: {de} sigue esperando tu respuesta sobre esto:\n\n{t[:1200]}\n\n"
            "Cuando puedas, respóndeme por acá.")


def _tema(p):
    return _una_linea(p.get("titulo") or p.get("texto"), 80)


def texto_respuesta(p):
    r = p.get("respuesta") or {}
    return (f"📨 {r.get('nombre') or p.get('nombre')} respondió a tu pedido «{_tema(p)}»:\n\n"
            f"{_limpio(r.get('texto'), TEXTO_MAX - 200) or '(sin texto)'}")


def texto_sin_respuesta(p):
    n = int(p.get("recordatorios") or 0)
    return (f"{p.get('nombre')} no contestó tu pedido «{_tema(p)}». Se lo mandé el {_fecha(p.get('enviado_at'))}"
            + (f" y se lo recordé {n} {'vez' if n == 1 else 'veces'}." if n else ".")
            + " Si sigue en pie, pídemelo de nuevo o escríbele directo.")


def pedir(a, texto, de="", destino="", tipo="decision", titulo="", encargo=None, cita=None, cita_de=None):
    """Anota un pedido para una persona del equipo; sale en la próxima pasada (o en esta, si se llama a pasada()).
    Devuelve el pedido (el que ya estaba, si es el mismo de hace menos de DUP_S o el mismo id de encargo). Lanza
    ValueError si no corresponde: a Juan, plata o accesos, alguien que no está en personas.json, sin canal, sin texto,
    destino que no vale, o apagado."""
    if off("pedidos"):
        raise ValueError("los pedidos al equipo están apagados (state/equipo-pedidos-off)")
    tipo = tipo if tipo in TIPOS else "decision"
    texto = _limpio(texto)
    if not texto:
        raise ValueError("pedido vacío")
    if PROHIBIDO_RE.search(texto) or PROHIBIDO_RE.search(str(titulo or "")):
        raise ValueError("toca plata o accesos: eso no se pide por esta vía (va a Juan)")
    clave, ficha = buscar(a)
    if es_juan(clave, ficha):
        raise ValueError("a Juan no se le escribe por esta vía: lo suyo va en «para_juan»")
    canal, uid = canal_de(clave, ficha)
    if not _destino_valido(destino):
        raise ValueError("no sé a quién pasarle la respuesta (el destino no es un chat del equipo)")
    huella = hashlib.sha1(f"{clave}|{_sin_tildes(texto)}".encode()).hexdigest()[:12]
    ahora = int(time.time())
    with _lock():
        st = leer()
        pid = str(encargo) if encargo else f"m-{ahora}-{huella[:6]}"
        for p in st["pedidos"]:
            if p.get("id") == pid or (p.get("huella") == huella and (
                    p.get("estado") in ("por_enviar", "enviado") or ahora - int(p.get("ts") or 0) < DUP_S)):
                return p
        p = {"id": pid, "ts": ahora, "a": clave, "nombre": ficha.get("nombre") or clave, "canal": canal, "uid": uid,
             "tipo": tipo, "texto": texto, "titulo": _una_linea(titulo, 120), "de": _una_linea(de, 60),
             "destino": str(destino), "cita": cita or None, "cita_de": cita_de or None, "encargo": encargo or None,
             "huella": huella, "estado": "por_enviar", "recordatorios": 0}
        st["pedidos"].append(p)
        guardar(st)
    log(f"pedido {pid} para {p['nombre']} ({canal}) de parte de {p['de'] or '¿?'}: {tipo}")
    return p


def abiertos_de(clave):
    """Los pedidos que esperan respuesta de esta persona (lo que la bandeja le muestra al contestador)."""
    return [p for p in leer()["pedidos"] if p.get("a") == clave and p.get("estado") == "enviado"]


def anotar_respuesta(pid, texto, nombre=""):
    """La bandeja reconoció la respuesta a un pedido: queda «respondido» y pasada() se la reenvía a quien lo pidió.
    Devuelve True si se anotó (False si el pedido ya no esperaba respuesta)."""
    with _lock():
        st = leer()
        p = next((x for x in st["pedidos"] if x.get("id") == str(pid)), None)
        if not p or p.get("estado") != "enviado":
            return False
        p["estado"] = "respondido"
        p["respuesta"] = {"texto": _limpio(texto), "at": int(time.time()), "nombre": _una_linea(nombre, 60)}
        guardar(st)
    log(f"pedido {pid}: respondió {nombre or p.get('nombre')}")
    return True


def _cuenta(st, clave):
    d = st["dia"].setdefault(_hoy(), {})
    return int(d.get(clave) or 0), int(d.get("*total") or 0)


def _sumar(st, clave):
    d = st["dia"].setdefault(_hoy(), {})
    d[clave] = int(d.get(clave) or 0) + 1
    d["*total"] = int(d.get("*total") or 0) + 1


def _ctx():
    db = _db()
    return db.Ctx([])


class _EsperaWA(Exception):
    """Un WhatsApp que tiene que esperar su turno (90-130 s entre envíos, o ya salió uno en esta pasada)."""


def _enviar(ctx, envio, uid, texto, cita=None, cita_de=None, asunto=""):
    """Un mensaje de Jerry a un chat: uid = wa:<jid> (1:1 o grupo), mail:<dir> o un id de Discord. WhatsApp: uno por
    pasada y con la espera entre envíos de la bandeja (_EsperaWA si no le toca)."""
    db = _db()
    if uid.startswith("mail:"):
        _mandar_correo(uid[5:], asunto or "Mensaje de Jerry 2.0", texto)
        return
    if uid.startswith("wa:"):
        if envio["wa"] or db.wa_off() or db._wg_espera_grupo(ctx):
            raise _EsperaWA()
        envio["wa"] = True
        dest = _alexa_mod()._destino_ok(uid)
        if not dest:
            raise ValueError("ese chat de WhatsApp ya no está autorizado")
        jid, grupo = dest
        try:
            if grupo:
                db.wa_enviar_grupo(jid, _encargo_mod().texto_para_grupo(texto), cita, cita_de)
            else:
                db.enviar_dm(ctx, f"wa:{jid}", texto, cita)
        finally:
            ctx.grupos.mutar(lambda s: s.update(ultimo_envio_at=time.time(), gap_s=random.randint(*db.WG_ENVIO_S)))
        return
    db.enviar_dm(ctx, _discord_id(uid), texto, cita)   # Discord («<id>» o el «dc:<id>:<canal>» de un encargo)


def _persona_vigente(ctx, p):
    """Justo antes de escribirle: sigue en personas.json, no es Juan y su WhatsApp sigue siendo suyo (no bloqueado ni en
    dos personas). Devuelve el motivo si no vale, o ""."""
    ps = personas()
    ficha = ps.get(p.get("a"))
    if not ficha:
        return "ya no está en personas.json"
    if es_juan(p["a"], ficha):
        return "es Juan"
    if str(p.get("uid") or "").startswith("wa:"):
        tipo, quien = ctx.wa_identidad(p["uid"][3:])
        if tipo != "persona" or quien != p["a"]:
            return f"su WhatsApp no está habilitado ({tipo})"
    return ""


def _pasada_pedidos(ctx, st, envio, ahora):
    hechos = []
    for p in st["pedidos"]:
        e = p.get("estado")
        try:
            if e == "respondido":   # 1) la respuesta a quien lo pidió
                _enviar(ctx, envio, p["destino"], texto_respuesta(p), p.get("cita"), p.get("cita_de"),
                        asunto=f"Respuesta de {p.get('nombre')}: {_tema(p)}")
                p.update(estado="cerrado", cierre="respondió", cerrado_at=int(ahora))
                hechos.append((p["id"], "respuesta reenviada"))
            elif e == "sin_respuesta":   # 2) nadie contestó
                _enviar(ctx, envio, p["destino"], texto_sin_respuesta(p), p.get("cita"), p.get("cita_de"),
                        asunto=f"Sin respuesta de {p.get('nombre')}: {_tema(p)}")
                p.update(estado="cerrado", cierre="no contestó", cerrado_at=int(ahora))
                hechos.append((p["id"], "aviso de que no contestó"))
            elif e == "por_enviar":   # 3) el pedido
                motivo = _persona_vigente(ctx, p)
                if motivo:
                    p.update(estado="error", error=motivo)
                    hechos.append((p["id"], f"no sale: {motivo}"))
                    continue
                n, total = _cuenta(st, p["a"])
                if n >= TOPE_PERSONA_DIA or total >= TOPE_DIA:
                    continue   # mañana
                _enviar(ctx, envio, p["uid"], texto_pedido(p), asunto=f"Pedido de {p.get('de')}: {_tema(p)}")
                _sumar(st, p["a"])
                p.update(estado="enviado", enviado_at=int(ahora), ultimo_at=int(ahora))
                if p.get("canal") == "mail":   # sin seguimiento: el correo le pide contestarle directo a quien lo pidió
                    p.update(estado="cerrado", cierre="por correo, sin seguimiento", cerrado_at=int(ahora))
                hechos.append((p["id"], "pedido enviado"))
            elif e == "enviado" and ahora - int(p.get("ultimo_at") or p.get("enviado_at") or ahora) >= RECORDATORIO_S:
                if int(p.get("recordatorios") or 0) >= RECORDATORIOS:   # 4) se cierra sin respuesta
                    if ahora - int(p.get("ultimo_at") or 0) >= CIERRE_S:
                        p["estado"] = "sin_respuesta"
                        hechos.append((p["id"], "sin respuesta: se avisa en la próxima"))
                    continue
                motivo = _persona_vigente(ctx, p)
                if motivo:
                    p.update(estado="sin_respuesta", error=motivo)
                    continue
                n, total = _cuenta(st, p["a"])
                if n >= TOPE_PERSONA_DIA or total >= TOPE_DIA:
                    continue
                _enviar(ctx, envio, p["uid"], texto_recordatorio(p), asunto=f"Recordatorio: {_tema(p)}")
                _sumar(st, p["a"])
                p["recordatorios"] = int(p.get("recordatorios") or 0) + 1
                p["ultimo_at"] = int(ahora)
                hechos.append((p["id"], f"recordatorio {p['recordatorios']}"))
        except _EsperaWA:
            continue
        except ConnectionError as x:   # pasajero: la próxima pasada
            p["intentos"] = int(p.get("intentos") or 0) + 1
            hechos.append((p["id"], f"falló (pasajero): {str(x)[:120]}"))
        except Exception as x:
            p["intentos"] = int(p.get("intentos") or 0) + 1
            if p["intentos"] >= 5:
                p.update(estado="error", error=str(x)[:200])
            hechos.append((p["id"], f"falló: {str(x)[:160]}"))
    return hechos


# ---------------------------------------------------------------- 2. correo nuevo

def _correo_ok(dest):
    dest = str(dest or "").strip().lower()
    return dest if dest.endswith("@" + DOMINIO) and _encargo_mod().correo_autorizado(dest) else ""


def _mandar_correo(dest, asunto, texto, encargo=None):
    """El envío en sí, con el SMTP de encargo.py: un correo nuevo (sin «Re:»), solo To."""
    en = _encargo_mod()
    asunto = _una_linea(re.sub(r"[\x00-\x1f\x7f]", " ", str(asunto or "")), 150) or "Mensaje de Jerry 2.0"
    m = en.armar_correo(dest, asunto, texto, extra={"X-Jerry-Encargo": str(encargo)} if encargo else None)
    m.replace_header("Subject", asunto)
    m.replace_header("Auto-Submitted", "auto-generated")
    en.enviar_correo(m, dest)


def correo(para, asunto, texto, de="", encargo=None):
    """Un correo nuevo de jerry@funnelchat.com a alguien del equipo. Solo @funnelchat.com (no buzones de rol ni la de
    Jerry), sin claves ni contraseñas, con tope por día y por dirección. Una sola vez por encargo y dirección y asunto.
    Devuelve "enviado" o "ya enviado"; ValueError si no corresponde; RuntimeError/ConnectionError si el envío falló."""
    if off("correo"):
        raise ValueError("los correos nuevos están apagados (state/equipo-correo-off)")
    dest = _correo_ok(para)
    if not dest:
        raise ValueError(f"solo escribo a direcciones @{DOMINIO} del equipo (no a buzones de rol ni a la mía)")
    texto, asunto = _limpio(texto), _una_linea(asunto, 150)
    if not texto or not asunto:
        raise ValueError("el correo necesita asunto y texto")
    if CREDENCIAL_RE.search(texto) or CREDENCIAL_RE.search(asunto):
        raise ValueError("el correo habla de claves o contraseñas: eso no sale por correo")
    cid = hashlib.sha1(f"{encargo or ''}|{dest}|{asunto}".encode()).hexdigest()[:12]
    de = _una_linea(de, 60)
    with _lock():
        st = leer()
        if any(c.get("id") == cid and c.get("estado") == "enviado" for c in st["correos"]):
            return "ya enviado"
        hoy = [c for c in st["correos"] if c.get("estado") == "enviado" and _hoy(c.get("at")) == _hoy()]
        if len(hoy) >= CORREOS_DIA or sum(1 for c in hoy if c.get("para") == dest) >= CORREOS_DEST_DIA:
            raise ValueError("ya mandé los correos que puedo hoy (tope por día)")
        cuerpo = texto + (f"\n\n(Te escribo de parte de {de}.)" if de and not re.match(r"juan\b", de, re.I) else "") + \
            "\n\nJerry 2.0 · jerry@funnelchat.com"
        _mandar_correo(dest, asunto, cuerpo, encargo)
        st["correos"].append({"id": cid, "para": dest, "asunto": asunto, "de": de, "encargo": encargo or None,
                              "at": int(time.time()), "estado": "enviado"})
        guardar(st)
    log(f"correo a {dest} de parte de {de or '¿?'}: «{asunto}»")
    return "enviado"


# ---------------------------------------------------------------- 3. avisos «cuando cambie»

ISSUE_LINK_RE = re.compile(r"github\.com/([\w.-]+)/([\w.-]+)/issues/(\d+)", re.I)


def clave_issue(x):
    """«Funnelchat#1405» (repo#número, como avisar-en-prod.json y produccion.jsonl) de «#1405» (el monorepo),
    «Funnelchat20/Funnelchat#1405», «Funnelchat20/funnelchat#1405», «ads#18» o el link de la issue. "" si no se entiende."""
    s = str(x or "").strip()
    m = ISSUE_LINK_RE.search(s)
    if m:
        if m.group(1).lower() != ORG.lower():
            return ""
        repo, n = m.group(2), m.group(3)
    else:
        m = re.fullmatch(r"(?:(?:" + ORG + r")/)?([\w.-]*)#(\d+)", s, re.I)
        if not m:
            return ""
        repo, n = m.group(1) or "Funnelchat", m.group(2)
    repo = "Funnelchat" if repo.lower() == "funnelchat" else repo
    return f"{repo}#{int(n)}"


def avisar(issue, destino, cuando="cambio", de="", nombre="", titulo="", encargo=None):
    """Anota un aviso: cuando la issue se cierre o se reabra («cambio»), o cuando salga a producción («produccion»), le
    escribe a `destino`. Devuelve el aviso (el mismo si ya estaba). ValueError si no corresponde."""
    if off("avisos"):
        raise ValueError("los avisos están apagados (state/equipo-avisos-off)")
    clave = clave_issue(issue)
    if not clave:
        raise ValueError(f"no entiendo qué issue es «{_una_linea(issue, 60)}»")
    if cuando not in CUANDO:
        raise ValueError("cuando: cambio o produccion")
    if not _destino_valido(destino):
        raise ValueError("el destino no es un chat del equipo ni un correo @funnelchat.com")
    with _lock():
        st = leer()
        for a in st["avisos"]:
            if a.get("issue") == clave and a.get("destino") == destino and a.get("cuando") == cuando \
                    and a.get("estado") == "activo":
                return a
        a = {"id": f"{clave}|{cuando}|{hashlib.sha1(str(destino).encode()).hexdigest()[:8]}|{int(time.time())}",
             "issue": clave, "destino": str(destino), "cuando": cuando, "de": _una_linea(de, 60),
             "nombre": _pila(nombre or de), "titulo": _una_linea(titulo, 120), "encargo": encargo or None,
             "ts": int(time.time()), "estado": "activo", "visto": None, "por_avisar": []}
        st["avisos"].append(a)
        guardar(st)
    log(f"aviso {a['id']} ({cuando}) para {destino}")
    return a


def _eventos_produccion():
    """{clave de issue: {ts, titulo}} de los eventos «produccion» de state/produccion.jsonl."""
    out = {}
    try:
        with open(STATE / "produccion.jsonl", encoding="utf-8", errors="replace") as f:
            for linea in f:
                if '"produccion"' not in linea:
                    continue
                try:
                    e = json.loads(linea)
                except Exception:
                    continue
                if e.get("evento") == "produccion":
                    for k in e.get("issues") or []:
                        out[str(k)] = {"ts": e.get("ts") or 0, "titulo": e.get("titulo") or ""}
    except Exception:
        pass
    return out


def _cubre_avisar_en_prod(a):
    """¿Ya hay una promesa de producción de la bandeja (avisar-en-prod.json) para esta issue y este chat?"""
    if not str(a.get("destino") or "").startswith("wa:"):
        return False
    try:
        av = json.loads(AVISOS_PROD.read_text())
    except Exception:
        return False
    v = av.get(a["issue"]) if isinstance(av, dict) else None
    db = _db()
    jid = a["destino"][3:]
    return isinstance(v, dict) and (v.get("jid") == jid or (db._wa_norm(v.get("jid")) or "x") == db._wa_norm(jid))


def _ref(clave):
    repo, n = clave.split("#")
    return f"#{n}" if repo == "Funnelchat" else clave


def _link(clave):
    repo, n = clave.split("#")
    return f"https://github.com/{ORG}/{repo}/issues/{n}"


def texto_aviso(a, que, titulo):
    hola = f"{a.get('nombre')}, " if a.get("nombre") else ""
    t = f" «{_una_linea(titulo, 100)}»" if titulo else ""
    link = "" if str(a.get("destino")).startswith("wa:") and "@g.us" in str(a.get("destino")) else f"\n{_link(a['issue'])}"
    if que == "produccion":
        return f"✅ {hola}lo de {_ref(a['issue'])}{t} ya está en producción.{link}"
    if que == "reabierta":
        return f"🔔 {hola}la issue {_ref(a['issue'])}{t} se reabrió.{link}"
    razon = {"COMPLETED": " como resuelta", "NOT_PLANNED": " sin arreglo (no se va a hacer)",
             "DUPLICATE": " como duplicada"}.get(que.split(":", 1)[1] if ":" in que else "", "")
    return f"🔔 {hola}la issue {_ref(a['issue'])}{t} se cerró{razon}.{link}"


def _mirar_avisos(st, ahora, estado_issue=None):
    """Lo nuevo de cada aviso activo queda en «por_avisar». estado_issue(clave) -> {estado, razon, titulo} o None."""
    activos = [a for a in st["avisos"] if a.get("estado") == "activo"]
    if not activos:
        return []
    db = _db()
    estado_issue = estado_issue or db._wg_estado_issue
    prod = _eventos_produccion() if any(a.get("cuando") == "produccion" for a in activos) else {}
    cache, hechos = {}, []
    for a in activos:
        if ahora - int(a.get("ts") or ahora) > AVISO_DIAS * 86400:
            a["estado"] = "vencido"
            hechos.append((a["id"], "vencido"))
            continue
        if a.get("cuando") == "produccion":
            ev = prod.get(a["issue"])
            if ev:
                if _cubre_avisar_en_prod(a):
                    a.update(estado="hecho", nota="lo avisa la bandeja (avisar-en-prod.json)")
                else:
                    titulo = a.get("titulo") or re.sub(r"^\[[^\]]+\]\s*", "", str(ev.get("titulo") or ""))
                    a["por_avisar"].append(texto_aviso(a, "produccion", titulo))
                    a["estado"] = "avisando"
                hechos.append((a["id"], "salió a producción"))
            continue
        if a["issue"] not in cache:
            try:
                cache[a["issue"]] = estado_issue(a["issue"])
            except Exception:
                cache[a["issue"]] = None
        e = cache[a["issue"]]
        if not e or not e.get("estado"):
            continue
        titulo = a.get("titulo") or e.get("titulo") or ""
        if not a.get("titulo") and e.get("titulo"):
            a["titulo"] = _una_linea(e["titulo"], 120)
        if a.get("visto") is None:
            a["visto"] = e["estado"]
            continue
        if e["estado"] != a["visto"]:
            que = "reabierta" if e["estado"] == "OPEN" else f"cerrada:{e.get('razon') or ''}"
            a["por_avisar"].append(texto_aviso(a, que, titulo))
            a["visto"] = e["estado"]
            hechos.append((a["id"], f"cambió a {e['estado']}"))
    return hechos


def _pasada_avisos(ctx, st, envio, ahora, estado_issue=None):
    hechos = []
    if ahora - float(st.get("avisos_at") or 0) >= AVISOS_CADA_S:
        st["avisos_at"] = int(ahora)
        hechos += _mirar_avisos(st, ahora, estado_issue)
    for a in st["avisos"]:
        while a.get("por_avisar"):
            try:
                _enviar(ctx, envio, a["destino"], a["por_avisar"][0],
                        asunto=f"Aviso: {_ref(a['issue'])} {_una_linea(a.get('titulo'), 80)}".strip())
            except _EsperaWA:
                break
            except ConnectionError as x:
                hechos.append((a["id"], f"falló (pasajero): {str(x)[:120]}"))
                break
            except Exception as x:
                a["intentos"] = int(a.get("intentos") or 0) + 1
                hechos.append((a["id"], f"falló: {str(x)[:160]}"))
                if a["intentos"] >= 5:
                    a.update(estado="error", error=str(x)[:200], por_avisar=[])
                break
            a["por_avisar"].pop(0)
            a.setdefault("avisados", []).append(int(ahora))
            hechos.append((a["id"], "avisado"))
        if a.get("estado") == "avisando" and not a.get("por_avisar"):
            a["estado"] = "hecho"
    return hechos


# ---------------------------------------------------------------- pasada

def pasada(ahora=None, estado_issue=None):
    """Lo que corre el timer: respuestas, cierres, pedidos y recordatorios; después, los avisos. Como mucho un WhatsApp
    por pasada. Devuelve la lista de (id, qué pasó)."""
    ahora = ahora or time.time()
    hechos = []   # sin WhatsApp igual salen Discord y correo; lo de WhatsApp espera (ConnectionError: la próxima)
    with _lock():
        st = leer()
        ctx = _ctx()
        envio = {"wa": False}
        if not off("pedidos"):
            hechos += _pasada_pedidos(ctx, st, envio, ahora)
        if not off("avisos"):
            hechos += _pasada_avisos(ctx, st, envio, ahora, estado_issue)
        guardar(st)
    for h in hechos:
        log(f"{h[0]}: {h[1]}")
    return hechos


def estado():
    st = leer()
    for p in st["pedidos"][-30:]:
        print(f"pedido {p.get('id')} · {p.get('estado')} · a {p.get('nombre')} ({p.get('canal')}) · de {p.get('de')} · "
              f"{p.get('tipo')} · recordatorios {p.get('recordatorios') or 0} · «{_tema(p)}»")
    for c in st["correos"][-15:]:
        print(f"correo {c.get('id')} · {c.get('estado')} · {c.get('para')} · «{c.get('asunto')}» · {_fecha(c.get('at'))}")
    for a in st["avisos"][-30:]:
        print(f"aviso {a.get('id')} · {a.get('estado')} · {a.get('cuando')} · {a.get('destino')} · visto {a.get('visto')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pedidos al equipo, correos nuevos y avisos «cuando cambie» (equipo.py)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pedir")
    p.add_argument("--a", required=True)
    p.add_argument("--texto", required=True)
    p.add_argument("--de", default="")
    p.add_argument("--destino", required=True)
    p.add_argument("--tipo", default="decision", choices=TIPOS)
    p.add_argument("--titulo", default="")
    p.add_argument("--encargo")
    c = sub.add_parser("correo")
    c.add_argument("--para", required=True)
    c.add_argument("--asunto", required=True)
    c.add_argument("--texto", required=True)
    c.add_argument("--de", default="")
    c.add_argument("--encargo")
    v = sub.add_parser("avisar")
    v.add_argument("--issue", required=True)
    v.add_argument("--destino", required=True)
    v.add_argument("--cuando", default="cambio", choices=CUANDO)
    v.add_argument("--de", default="")
    v.add_argument("--titulo", default="")
    v.add_argument("--encargo")
    sub.add_parser("pasada")
    sub.add_parser("estado")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "pedir":
            r = pedir(a.a, a.texto, a.de, a.destino, a.tipo, a.titulo, a.encargo)
            print(f"{r['id']} {r['estado']}")
        elif a.cmd == "correo":
            print(correo(a.para, a.asunto, a.texto, a.de, a.encargo))
        elif a.cmd == "avisar":
            r = avisar(a.issue, a.destino, a.cuando, a.de, a.de, a.titulo, a.encargo)
            print(f"{r['id']} {r['estado']}")
        elif a.cmd == "pasada":
            pasada()
        else:
            estado()
    except ValueError as x:
        print(f"no corresponde: {x}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
