#!/usr/bin/python3
"""Órdenes de la Torre para Jerry 2.0 (26-nov, Jerry sin Discord; contrato: torre-control/docs/SIN-DISCORD.md §3).

Uso: jerry-orden.py <tipo> --json '<params>' [--seco]
  spec.decidir    {"spec": "<clave de specs.json>", "decision": "aprobar" | "descartar", "nota": "…" (opcional, ≤1000)}
                  Lo mismo que el ✅/❌ de Juan en el hilo de #specs-fischer (pedidos-watch): aprobar (spec en «aprobar»)
                  crea las tarjetas de implementación; descartar deja la spec descartada (en «aprobar» o «aclarar») o, si
                  ya la aprobó el aprobador automático, la cancela y archiva sus tareas (como el ❌ de antes, mientras se
                  pueda: menos de 7 días o con tareas vivas). La nota va a la spec (al aprobar) o es el motivo (al descartar).
  spec.responder  {"spec": "<clave>", "texto": "…" (≤4000)}
                  Lo mismo que una respuesta de Juan en el hilo: vuelve al PO como «NOTAS DE JUAN» (spec en aprobar,
                  aclarar, descartada_po o trabada).
  reunion.salir   {"reunion": "<carpeta de ~/pipeline/reuniones>"}   crea <carpeta>/stop (lo que hacía escribir «sal»).
  reunion.entrar  {"url": "https://meet.google.com/xxx-xxxx-xxx"}     lanza reunion.py (systemd-run, como pedidos-watch con
                  un link en #reuniones) con el hilo local reunion:<id>.
  --seco          no cambia nada: dice qué haría.

La última línea de la salida es UNA línea JSON {"ok": bool, "mensaje": str}; sale con 0 aunque la orden no se pueda cumplir
(el motivo va en «mensaje») y con 2 solo si el uso es incorrecto (tipo desconocido o --json que no es un objeto). Cada orden
cumplida queda en el diario de novedades (~/pipeline/state/novedades.jsonl) en el hilo que corresponde (spec:<clave>,
reunion:<id>), con el nombre de quien la dio. Reusa la lógica y los locks de pedidos-watch (specs.json con
fischer_discord.estado, en un lock corto que comprueba que la spec no cambió) y fischer_discord (respeta
state/discord-solo-github).

Lo llama el puente de la Torre (1.4.0) sin shell, con stdin /dev/null, PATH corto y hasta 90 s, con JERRY_ORDEN_ID (id de la
orden) y JERRY_ORDEN_QUIEN (quién la dio). Las órdenes se pueden repetir sin doble efecto: un JERRY_ORDEN_ID ya cumplido
devuelve lo mismo (state/jerry-ordenes.json) y, aun con otro id, aprobar una spec ya aprobada, descartar una ya descartada,
sacar a Jerry de una llamada de la que ya salió o mandarlo a una en la que ya está responden ok sin hacer nada.
Reuniones privadas (1:1, RR. HH.): el diario no lleva su título ni la carpeta si esta lo trae (fd.clave_reunion)."""
import argparse, json, os, pwd, re, subprocess, sys, time
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")   # systemd-run --user desde el puente
os.environ.setdefault("NOVEDADES_EMISOR", "jerry-orden.py")
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
import fischer_discord as fd  # noqa: E402

REUNIONES = HOME / "pipeline" / "reuniones"
MEET_RE = re.compile(r"^https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}$")
TERMINADA = ("terminada", "rechazado", "sin_admision", "no_pude_entrar")
TIPOS = ("spec.decidir", "spec.responder", "reunion.salir", "reunion.entrar")
YA_APROBADA = ("aprobada", "pausada_mono", "desplegando", "mergeado")
QUIEN = re.sub(r"\s+", " ", os.environ.get("JERRY_ORDEN_QUIEN") or "").strip()[:60] or "Juan"
ORDEN_ID = re.sub(r"[^A-Za-z0-9._:-]", "", os.environ.get("JERRY_ORDEN_ID") or "")[:100]
ORDENES_F = fd.STATE_DIR / "jerry-ordenes.json"
ORDENES_MAX = 500
_PW = []


class Uso(Exception):
    pass


def pw():
    """pedidos-watch como módulo (sus transiciones de specs y _lanzar_reunion). No corre su pasada."""
    if not _PW:
        import importlib.util
        sp = importlib.util.spec_from_file_location("pedidos_watch", HOME / ".hermes" / "scripts" / "pedidos-watch.py")
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        _PW.append(m)
    return _PW[0]


def _nov(texto, **kw):
    """La orden en el diario de la Torre. Nunca frena la orden (si falla, queda en stderr)."""
    try:
        fd.novedad(texto, **kw)
    except Exception as e:
        print(f"jerry-orden: no pude anotarla en el diario: {str(e)[:200]}", file=sys.stderr)


def _titulo(s, k):
    return re.sub(r"^\[[^\]]+\]\s*", "", str(s.get("title") or k))[:120]


def _texto(p, campo, maximo, obligatorio=True):
    v = p.get(campo)
    if v is None and not obligatorio:
        return ""
    if not isinstance(v, str):
        raise ValueError(f"«{campo}» tiene que ser texto")
    v = v.strip()
    if obligatorio and not v:
        raise ValueError(f"falta «{campo}»")
    if len(v) > maximo:
        raise ValueError(f"«{campo}» es demasiado largo ({len(v)} caracteres; máximo {maximo})")
    return v


def _spec(p):
    k = _texto(p, "spec", 200)
    sp = fd.leer("specs")
    s = (sp.get("specs") or {}).get(k)
    if not isinstance(s, dict):
        raise ValueError(f"no existe la spec «{k}»")
    return k, s


def _otra_vez(orden, p, seco, reintento, msg):
    """La spec cambió entre la foto y el lock (otro proceso, o la misma orden repetida a la vez): se mira una vez más (si ya
    quedó como se pedía, responde ok sin hacer nada)."""
    if reintento:
        return False, msg
    return orden(p, seco, reintento=True)


def spec_decidir(p, seco, reintento=False):
    k, s = _spec(p)
    dec = p.get("decision")
    if dec not in ("aprobar", "descartar"):
        raise ValueError("«decision» tiene que ser «aprobar» o «descartar»")
    nota = _texto(p, "nota", 1000, obligatorio=False)
    est, hilo, tit = s.get("status"), f"spec:{k}", _titulo(s, k)
    if dec == "aprobar" and est in YA_APROBADA and not s.get("cancelada_juan"):
        cards = s.get("impl_cards") or ([s["impl_card"]] if s.get("impl_card") else [])
        quien = "el aprobador automático" if s.get("auto_ok") else (s.get("decidida_por") or "Juan")
        return True, (f"Ya estaba aprobada (por {quien}; {len(cards)} tarjeta(s) de implementación, está en «{est}»): "
                      "no creé nada nuevo.")
    if dec == "descartar" and est == "descartada":
        return True, ("Ya estaba cancelada: sus tareas están archivadas." if s.get("cancelada_juan")
                      else "Ya estaba descartada: no se programa.")
    m = pw()
    if dec == "aprobar":
        if est != "aprobar":
            return False, f"La spec {k} está en «{est}»: solo se aprueba cuando espera aprobación («aprobar»)."
        if seco:
            n = len(s.get("tareas") or []) if s.get("tipo") == "feature" else 1
            return True, (f"[seco] Aprobaría {k} v{s.get('version')} («{tit}»): crearía {n} tarjeta(s) de implementación (o la "
                          "dejaría en pausa si su app no puede trabajar en el monorepo)" + (" con la nota de Juan." if nota else "."))

        def fn(sp, k_, s_, out):
            s_["thread"] = s_.get("thread") or hilo
            _nov(f"{QUIEN} aprobó la spec desde la Torre." + (f"\nNota: {nota}" if nota else ""), hilo=hilo)
            if nota:
                s_["spec"] = ((s_.get("spec") or "") + f"\n\nNOTA DE {QUIEN.upper()} AL APROBAR (tenla en cuenta además de la "
                              "spec):\n" + nota)
            s_.update(decidida_en="torre", decidida_por=QUIEN, orden_torre=ORDEN_ID or None)
            m._t_aprobar(sp, k_, s_, out)
        out = []
        try:
            hecho = m._aplicar(k, s, fn, out)
        except Exception as e:
            _nov(f"No pude aprobar la spec: {type(e).__name__}: {str(e)[:200]}", hilo=hilo, severidad="p2")
            raise
        if not hecho:
            return _otra_vez(spec_decidir, p, seco, reintento, f"La spec {k} cambió mientras la aprobaba (la movió otro "
                                                                   "proceso); vuelve a intentarlo.")
        s2 = (fd.leer("specs").get("specs") or {}).get(k) or {}
        if s2.get("status") == "trabada":
            return False, f"Aprobada, pero no pude crear las tarjetas: la spec {k} quedó trabada (detalle en su conversación)."
        if s2.get("status") == "pausada_mono":
            return True, f"Aprobada, pero queda en pausa: {s2.get('nota_mono') or 'su app no puede trabajar en el monorepo'}."
        cards = s2.get("impl_cards") or ([s2["impl_card"]] if s2.get("impl_card") else [])
        return True, f"Aprobada: {len(cards)} tarjeta(s) de implementación ({', '.join(cards)})."
    # descartar (descartada_po: confirma el descarte del PO y la saca de lo que espera a Juan)
    if est in ("aprobar", "aclarar", "descartada_po"):
        if seco:
            return True, f"[seco] Descartaría {k} («{tit}», en «{est}»): no se programa."

        def fn(sp, k_, s_, out):
            s_["thread"] = s_.get("thread") or hilo
            _nov(f"{QUIEN} descartó la spec desde la Torre." + (f"\nMotivo: {nota}" if nota else ""), hilo=hilo)
            m._t_descartar(sp, k_, s_, out)
            s_["motivo"] = f"{QUIEN} la descartó desde la Torre" + (f": {nota}" if nota else "")
            s_.update(decidida_en="torre", decidida_por=QUIEN, orden_torre=ORDEN_ID or None)
        if not m._aplicar(k, s, fn, []):
            return _otra_vez(spec_decidir, p, seco, reintento, f"La spec {k} cambió mientras la descartaba; vuelve a intentarlo.")
        return True, f"Descartada: {k} no se programa."
    if est == "aprobada" and s.get("auto_ok") and not s.get("cancelada_juan"):
        ok = m._cancelable(s, m._tareas_kanban(), time.time(), m._registros_ma())
        ids = s.get("impl_cards") or ([s["impl_card"]] if s.get("impl_card") else [])
        if not ok:
            return False, (f"La spec {k} la aprobó el aprobador automático hace más de {m.CANCELAR_DIAS} días y sus tareas ya "
                           "terminaron: no hay nada que cancelar.")
        if seco:
            return True, f"[seco] Cancelaría la aprobación automática de {k}: archivaría sus tareas ({', '.join(ids) or 'ninguna'})."

        def fn(sp, k_, s_, out):
            s_["thread"] = s_.get("thread") or hilo
            _nov(f"{QUIEN} canceló desde la Torre la aprobación automática de la spec." + (f"\nMotivo: {nota}" if nota else ""),
                 hilo=hilo)
            m._t_cancelar(sp, k_, s_, out)
            s_["motivo"] = (f"{QUIEN} la canceló desde la Torre después de la aprobación automática"
                            + (f": {nota}" if nota else ""))
            s_.update(decidida_en="torre", decidida_por=QUIEN, orden_torre=ORDEN_ID or None)
        if not m._aplicar(k, s, fn, []):
            return _otra_vez(spec_decidir, p, seco, reintento, f"La spec {k} cambió mientras la cancelaba; vuelve a intentarlo.")
        return True, f"Cancelada: archivé sus tareas ({', '.join(ids) or 'ninguna'})."
    if est == "aprobada":
        return False, f"La spec {k} ya está aprobada por Juan: para frenarla, archiva sus tareas en Trabajo."
    return False, f"La spec {k} está en «{est}»: no se puede descartar."


def spec_responder(p, seco, reintento=False):
    k, s = _spec(p)
    texto = _texto(p, "texto", 4000)
    est, hilo = s.get("status"), f"spec:{k}"
    nota = texto if QUIEN == "Juan" else f"({QUIEN}, desde la Torre) {texto}"
    if est == "po" and (s.get("notas") or [None])[-1] == nota:
        return True, f"Tu respuesta ya volvió al PO: está rehaciendo la spec {k}."
    if est not in ("aprobar", "aclarar", "descartada_po", "trabada"):
        return False, f"La spec {k} está en «{est}»: solo se responde mientras espera a Juan (aprobar, aclarar, descartada_po o trabada)."
    if seco:
        return True, f"[seco] La respuesta volvería al PO como «NOTAS DE JUAN» y {k} se rehace (v{int(s.get('version') or 0) + 1})."
    m = pw()

    def fn(sp, k_, s_, out):
        # lo mismo que una respuesta de Juan en el hilo (pedidos-watch _t_mensajes)
        tarjeta = m.card(f"[spec {k_}] {s_['title'].split('] ', 1)[-1][:85]}", f"MODO SPEC\nSPEC: {k_}\n",
                         f"spec-{s_.get('repo')}-{s_.get('n')}-torre{int(time.time())}")
        if not tarjeta:
            raise RuntimeError("no pude crear la tarjeta del PO")
        for c in ("auto_ok", "auto_motivo", "ajustes_aprobador", "vuelve_al_po"):   # la nota de Juan manda
            s_.pop(c, None)
        da = s_.get("dm_autor")
        if isinstance(da, dict) and da.get("sin_juan"):
            da.pop("sin_juan", None)
        s_.setdefault("notas", []).append(nota)
        m.traza("juan", "po", "nota: rehacer spec", spec=k_, via="torre")
        s_.update(status="po", card=tarjeta, orden_torre=ORDEN_ID or None)
        _nov(f"{QUIEN} respondió desde la Torre:\n{texto}", hilo=hilo)
        try:
            fd.post(s_.get("thread") or hilo, "Gracias, rehago la spec con eso.")
        except Exception as e:
            out.append(f"no pude avisar en el hilo: {str(e)[:150]}")
        out.append(tarjeta)
    out = []
    try:
        hecho = m._aplicar(k, s, fn, out, huella=m.HUELLA_NOTA)
    except RuntimeError as e:
        return False, f"No pude devolverla al PO: {e}."
    if not hecho:
        return _otra_vez(spec_responder, p, seco, reintento, f"La spec {k} cambió mientras le pasaba tu respuesta; vuelve a "
                                                                 "intentarlo.")
    return True, f"Tu respuesta volvió al PO: rehace la spec {k} (tarjeta {out[-1]})."


def _unidad_activa(unidad):
    r = subprocess.run(["systemctl", "--user", "is-active", unidad], capture_output=True, text=True)
    return r.stdout.strip() in ("active", "activating", "reloading")


def _hilo_reunion(rid):
    r = ((fd._json(fd.STATE_DIR / "reuniones.json", {}) or {}).get("reuniones") or {}).get(rid) or {}
    return r.get("thread") or fd.clave_reunion(rid)


def reunion_salir(p, seco):
    rid = _texto(p, "reunion", 160)
    if "/" in rid or ".." in rid or not ID_RE.fullmatch(rid):
        raise ValueError("«reunion» tiene que ser el nombre de una carpeta de reuniones (sin «/» ni «..»)")
    d = REUNIONES / rid
    if not d.is_dir() or d.resolve().parent != REUNIONES.resolve():
        return False, f"No existe la reunión «{rid}»."
    try:
        est = json.loads((d / "meta.json").read_text()).get("estado")
    except Exception:
        est = None
    activa = _unidad_activa(f"fischer-reunion-{rid}.service")
    if (d / "stop").exists():
        return True, "Ya le pedí que salga; tarda hasta 15 s." if activa else "Jerry ya salió de esa llamada."
    if not activa and (est in TERMINADA or (d / "transcripcion.txt").exists() or (d / "card").exists()):
        return True, f"Jerry ya no está en esa reunión ({est or 'terminada'}): no hay nada que hacer."
    if seco:
        return True, f"[seco] Crearía {rid}/stop: Jerry sale de la llamada (estado {est or 'desconocido'})."
    (d / "stop").touch()
    hilo = fd.clave_reunion(rid)
    _nov(f"{QUIEN} pidió desde la Torre que Jerry salga de la llamada.", canal="reuniones", hilo=hilo)
    try:
        fd.post(_hilo_reunion(rid), "Salgo de la llamada (tarda hasta 15 s).", clave=hilo)
    except Exception:
        pass
    return True, "Jerry sale de la llamada (tarda hasta 15 s)."


def reunion_entrar(p, seco):
    url = _texto(p, "url", 200)
    if not MEET_RE.fullmatch(url):
        raise ValueError("«url» tiene que ser un link de Google Meet: https://meet.google.com/xxx-xxxx-xxx")
    codigo = url.rsplit("/", 1)[1]
    act = subprocess.run(["systemctl", "--user", "list-units", f"fischer-reunion-*-{codigo}.service", "--state=active,activating",
                          "--no-legend", "--plain"], capture_output=True, text=True).stdout.strip()
    if act:
        return True, f"Jerry ya está en esa reunión ({act.split()[0].replace('fischer-reunion-', '').replace('.service', '')})."
    rid = time.strftime("%m%d-%H%M", time.gmtime()) + "-" + codigo
    if (REUNIONES / rid).exists() or _unidad_activa(f"fischer-reunion-{rid}.service"):
        return True, f"Ya lo mandé a esa reunión hace menos de un minuto ({rid})."
    hilo = f"reunion:{rid}"
    if seco:
        return True, f"[seco] Lanzaría reunion.py {rid} con {url} (unidad fischer-reunion-{rid}, hilo {hilo})."
    m = pw()
    titulo = f"Reunión {rid}"
    try:
        fd.registrar_hilo(hilo, "reuniones", hilo, titulo)
    except Exception:
        pass
    _nov(f"{QUIEN} pidió desde la Torre que Jerry entre a la reunión {url}.", canal="reuniones", hilo=hilo, hilo_titulo=titulo)
    r = m._lanzar_reunion(rid, url, hilo)
    if r.returncode:
        motivo = (r.stderr or r.stdout).strip()[-300:]
        try:
            fd.post(hilo, f"No pude lanzar el proceso: {motivo}")
        except Exception:
            pass
        return False, f"No pude lanzar el proceso de la reunión: {motivo[:200]}"
    try:
        with fd.estado("reuniones") as st:
            st.setdefault("reuniones", {})[rid] = {"thread": hilo, "fuente": url, "user": fd._aprobador() or "torre",
                                                   "at": int(time.time()), "visto": hilo, "origen": "torre",
                                                   "pedida_por": QUIEN, "orden_torre": ORDEN_ID or None}
    except Exception:
        pass
    try:
        fd.post(hilo, "Voy a la reunión. Cuando me admitan, grabo; al terminar transcribo y el PO saca los requerimientos.")
    except Exception:
        pass
    return True, f"Jerry va a la reunión ({rid}). Cuando lo admitan, graba."


ORDENES = {"spec.decidir": spec_decidir, "spec.responder": spec_responder, "reunion.salir": reunion_salir,
           "reunion.entrar": reunion_entrar}


def _orden_hecha(tipo):
    """Lo que respondió esta misma orden (JERRY_ORDEN_ID) si ya se cumplió; None si no."""
    if not ORDEN_ID:
        return None
    r = (((fd._json(ORDENES_F, {}) or {}).get("ordenes") or {}).get(ORDEN_ID)) or {}
    return r.get("mensaje") if r.get("tipo") == tipo and r.get("ok") else None


def _anotar_orden(tipo, p, ok, msg):
    """state/jerry-ordenes.json: las últimas ORDENES_MAX órdenes cumplidas (id → tipo, quién, mensaje); las fallidas no, así
    la misma orden se puede reintentar."""
    if not ORDEN_ID or not ok:
        return
    try:
        with fd.estado("jerry-ordenes") as st:
            o = st.setdefault("ordenes", {})
            o[ORDEN_ID] = {"tipo": tipo, "ok": True, "mensaje": str(msg)[:1000], "quien": QUIEN, "at": int(time.time()),
                           "params": {c: p.get(c) for c in ("spec", "decision", "reunion", "url") if c in p}}
            if len(o) > ORDENES_MAX:
                for viejo in sorted(o, key=lambda i: o[i].get("at") or 0)[:len(o) - ORDENES_MAX]:
                    o.pop(viejo, None)
    except Exception as e:
        print(f"jerry-orden: no pude anotar la orden {ORDEN_ID}: {str(e)[:200]}", file=sys.stderr)


def responder(ok, mensaje):
    print(json.dumps({"ok": bool(ok), "mensaje": str(mensaje)[:1000]}, ensure_ascii=False), flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="jerry-orden.py", add_help=True)
    ap.add_argument("tipo")
    ap.add_argument("--json", required=True)
    ap.add_argument("--seco", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        responder(False, "uso: jerry-orden.py <tipo> --json '<params>' [--seco]")
        return 2
    if a.tipo not in ORDENES:
        responder(False, f"tipo desconocido: {a.tipo} (válidos: {', '.join(TIPOS)})")
        return 2
    try:
        p = json.loads(a.json)
    except Exception:
        p = None
    if not isinstance(p, dict):
        responder(False, "--json tiene que ser un objeto JSON")
        return 2
    previa = None if a.seco else _orden_hecha(a.tipo)
    if previa is not None:
        responder(True, previa)
        return 0
    try:
        ok, msg = ORDENES[a.tipo](p, a.seco)
    except ValueError as e:
        ok, msg = False, f"Parámetros inválidos: {e}"
    except Exception as e:
        ok, msg = False, f"No pude cumplir la orden: {type(e).__name__}: {str(e)[:300]}"
    if not a.seco:
        _anotar_orden(a.tipo, p, ok, msg)
    responder(ok, msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
