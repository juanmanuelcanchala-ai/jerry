"""Centinela (mapa de agentes): avisa y deja incidentes; no hace rollback ni toca producción.
28-nov: el rollback automático de los deploys del monorepo lo hace ~/pipeline/centinela-rollback.py (política
~/pipeline/rollback-policy.yml, timer jerry-centinela-rollback). Aquí la regresión de un deploy sale como aviso y dice eso.

Cada pasada (la llama github-watch):
1. Deploys fallidos del registro -> aviso.
2. Para cada deploy de producción de las últimas horas: issues de Sentry NUEVOS (firstSeen después del deploy) en los
   proyectos de ese repo con volumen relevante -> propone el rollback en Discord con la evidencia (lo ejecuta una persona).
   Antes de proponerlo descarta causas externas (externos.py): si a esa hora ya venía fallando algo de afuera que puede
   explicar el error (Z-API, Meta, Uazapi, la base, Redis, SQS, AWS) y empezó antes de que terminara el deploy, no lo propone.
3. Picos sin deploy que los explique -> incidente "no vinculado" en state/incidentes.jsonl para el Investigador.
4. Proyectos que dejaron de reportar a Sentry -> aviso (sin eventos no hay vigilancia).
5. Incidentes sin eventos en 72 h -> se cierran.
Estado en ~/pipeline/state/centinela.json. Solo lectura de Sentry y GitHub.
22-oct (plan de ruido de Sentry): ráfagas como un solo incidente, chunks y console.error 4xx nunca justifican rollback,
lista de ruido conocido (~/.hermes/state/sentry_ruido_conocido.json) y resumen diario de una línea.
Prueba en seco: CENTINELA_DRY=1 (no escribe estado, incidentes ni traza, no lanza specs; lo que devuelve no se manda a
Discord si se llama a mano) y CENTINELA_ESTADO_DIR=<dir> para leer el estado de otro lado. Apagado por defecto.
"""
import json, os, pwd, re, time
from datetime import datetime, timezone
from pathlib import Path

import deploy_ledger as dl
import externos
import sentry_ro as sentry

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
DRY = os.environ.get("CENTINELA_DRY") == "1"
_ST_DIR = Path(os.environ.get("CENTINELA_ESTADO_DIR") or HOME / "pipeline" / "state")
ST_F = _ST_DIR / "centinela.json"
INCIDENTES = _ST_DIR / "incidentes.jsonl"
RUIDO_F = Path(os.environ.get("CENTINELA_RUIDO_F") or HOME / ".hermes" / "state" / "sentry_ruido_conocido.json")
PROYECTOS = {   # repo -> proyectos de Sentry que lo reportan
    "conversations": ("conversations-api", "conversations", "chat"),
    "accounts": ("accounts", "accounts-api", "dashboard", "login", "backoffice"),   # accounts-api faltaba (19-oct)
    "communities": ("communities", "communities-api", "cli-communities-api"),
    "super-agents": ("ai-agent-api",),
    "nova": ("nova", "nova-backend", "personal-assistant"),
}
VENTANA_H = 3            # cuánto después de un deploy se le atribuyen errores nuevos
MIN_EVENTOS, MIN_USUARIOS = 20, 3
MUDO_DIAS = 3            # proyecto sin eventos en N días (habiendo tenido) = no está reportando
CIERRE_H = 72
RECURRENTE_MIN = 100     # eventos en 24 h para mandar un error de producción al PO
RECURRENTES_DIA = 2      # como mucho, trabajos nuevos por día salidos de Sentry
GRACIA_CUOTA_H = 6       # tras un corte de cuota, lo que aparece en estas horas es viejo que recién se ve, no nuevo
PROPUESTA_MAX_H = 6      # 20-oct: pasado este tiempo desde el deploy, o con otro deploy encima, un rollback ya no sirve
REANUDADO_H = 48         # proyecto que vuelve a reportar: lo que aparece en estas horas no se le atribuye a un deploy (19-oct)
# Proyectos que no se despliegan con el workflow Deploy del registro: cli-communities-api es el Horizon/cron de Forge y se
# despliega a mano. Sus errores no se le atribuyen a los deploys de Vapor (19-oct: falso rollback de v2.34.19 por SQS en Forge).
SIN_DEPLOY_REGISTRADO = {"cli-communities-api"}
# 22-oct: en los front los warnings son console.warn, CHAT-43 o deltaSync. En el back no: los ErrorException de PHP llegan
# como warning y son reales (CONVERSATIONS-API-8C, «Undefined array key "caption"»).
FRONTS = {"conversations", "chat", "dashboard", "accounts", "login", "backoffice", "communities"}
# 22-oct: con userCount en 0 casi todo el backend pasaba el umbral solo por eventos (79 timeouts en 7 min, 2 cuentas con
# Stripe roto). Para proponer rollback hace falta además handled=no, o tantos usuarios/IPs distintos, o tantas horas con eventos.
ROLLBACK_USUARIOS, ROLLBACK_HORAS = 3, 3
# 22-oct: el Redis del Forge abrió 9 issues en 1 min: issues del mismo proyecto nacidos en 2 min son un solo incidente
RAFAGA_S, RAFAGA_MIN, RAFAGA_QUIETA_MIN = 120, 3, 30
# 22-oct: errores de chunk después de un deploy de front son lo esperable, no un motivo de rollback
CHUNK = re.compile(r"Failed to fetch dynamically imported module|Importing a module script failed|"
                   r"error loading dynamically imported module|stale-chunk-reload", re.I)
CHUNK_SIGUE_MIN = 60     # chunks que siguen con la release vigente pasado este tiempo desde el deploy -> aviso
RELOAD_SKIPPED = "CHAT-1"   # el chat no pudo recargar tras un chunk viejo: este sí es señal
# 22-oct: issues que jamás se cargan en la lista de ruido conocido (son bugs reales o la señal de que algo se rompió)
NUNCA_RUIDO = {"CLI-COMMUNITIES-API-58", "CLI-COMMUNITIES-API-3Q", "ACCOUNTS-API-C", "CONVERSATIONS-15", "CONVERSATIONS-API-A4",
               "CHAT-1", "CHAT-A", "COMMUNITIES-API-17", "COMMUNITIES-API-1A", "COMMUNITIES-API-1F", "COMMUNITIES-F6",
               "COMMUNITIES-P9", "AI-AGENT-API-JY", "AI-AGENT-API-ED", "AI-AGENT-API-EE", "AI-AGENT-API-HB"}
RUIDO_DISPARO = 3        # ruido conocido por encima de 3 veces su techo -> aviso
RESUMEN_HORA_UTC = 12    # el resumen diario sale en la primera pasada desde esta hora (9 de Argentina)
# 22-oct: límites para el PO. Son los errores que encontraron los verificadores en arreglos que escondían la señal.
LIMITES_PO = ("\n\nLímites (no proponer arreglos que escondan señal):\n"
              "- No silenciar un error sin acotarlo por status, clave o duración.\n"
              "- En cli-communities-api, bajar a warning equivale a sacarlo de Sentry: exige un conteo en CloudWatch.\n"
              "- Un Duplicate entry no se tapa con try/catch: primero buscar un doble dispatch.\n"
              "- Un Network Error no se filtra sin medir la duración (la firma de 29 s es un timeout de API Gateway).\n"
              "- No bajar los 403 de consola sin revisar las URLs.\n"
              "- No quitar el report de failed() en jobs con reintentos.")


def _visible_desde():
    """Inicio de la hora en que Sentry volvió a aceptar errores tras un corte de cuota (últimas 48 h), o 0.
    Los issues que nunca entraron durante el corte tienen firstSeen = ese momento aunque vengan de antes."""
    d = sentry.get(f"/organizations/{sentry.ORG}/stats_v2/", field="sum(quantity)", groupBy="outcome", category="error",
                   statsPeriod="48h", interval="1h")
    horas = d.get("intervals") or []
    serie = {g["by"]["outcome"]: g["series"]["sum(quantity)"] for g in d.get("groups", [])}
    acc = serie.get("accepted", [0] * len(horas))
    otros = [sum(v[i] for k, v in serie.items() if k != "accepted") for i in range(len(horas))]
    desde = 0
    for i in range(1, len(horas)):
        if acc[i] > 0 and acc[i - 1] == 0 and otros[i - 1] > 0:
            desde = _ts(horas[i])
    return desde


def _ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else 0


def _cargar():
    try:
        return json.loads(ST_F.read_text())
    except Exception:
        return {"propuestas": {}, "no_vinculados": {}, "mudos": {}, "fallidos": []}


def _repo_de(proyecto):
    return next((r for r, ps in PROYECTOS.items() if proyecto in ps), None)


def _num(n):
    return f"{int(n):,}".replace(",", ".")


def _primero(i):
    return _ts((i.get("lifetime") or {}).get("firstSeen") or i.get("firstSeen"))


def _texto(i):
    return f"{i.get('title') or ''} {i.get('culprit') or ''} {(i.get('metadata') or {}).get('value') or ''}"


def _texto_estable(i):
    """22-oct: los console.error del front se titulan con el nombre minificado de la función («gG», «Wee», «SN»), que
    cambia en cada deploy; lo que se mantiene es el mensaje."""
    m, t = i.get("metadata") or {}, i.get("title") or ""
    return (m.get("value") or t) if m.get("synthetic") or (len(t) <= 4 and " " not in t) else t


def _usuarios(i):
    """Usuarios o IPs distintos de verdad (tag user de Sentry). 22-oct: userCount da 0 sin setUser y se queda corto con IPs;
    si da 0 es que el issue no tiene el tag y no se pregunta."""
    if "_usuarios" not in i:
        n = int(i.get("userCount") or 0)
        if n:
            try:
                n = max(n, (sentry.reparto(i["id"], "user", n=0) or {}).get("distintos", 0))
            except Exception:
                pass
        i["_usuarios"] = n
    return i["_usuarios"]


def _horas_con_eventos(i):
    serie = (i.get("stats") or {}).get("24h") or ((i.get("filtered") or {}).get("stats") or {}).get("24h") or []
    return {t for t, n in serie if n}


def _horas(i):
    return i["_horas"] if "_horas" in i else len(_horas_con_eventos(i))


def _sin_rollback(i):
    """Por qué un error nuevo detrás de un deploy no alcanza para proponer el rollback, o "" si alcanza (22-oct).
    Nunca: chunks después de un deploy de front, ni console.error con un 4xx. Además hace falta handled=no, o 3 o más
    usuarios/IPs distintos, o eventos en 3 o más horas con handled desconocido: un handled=yes con 1 o 2 usuarios va al
    Investigador."""
    if CHUNK.search(_texto(i)):
        return "es un error de chunks, lo esperable después de un deploy de front: no justifica rollback (se vigila si sigue)"
    try:
        ev = sentry.ultimo_evento(i["id"])
    except Exception:
        return ""   # revisión 22-oct: si Sentry no responde, no se frena la propuesta (antes de este cambio salía igual)
    cuatro = [s for s in ev.get("status_http") or [] if 400 <= s < 500]
    if ev.get("mecanismo") == "auto.core.capture_console" and cuatro:
        return f"es un console.error con status {cuatro[0]} (una respuesta de la API, no una rotura): no justifica rollback"
    manejado, usuarios, horas = (ev.get("tags") or {}).get("handled") or "?", _usuarios(i), _horas(i)
    # 22-oct (operador, delegado por Juan): las 3 h con eventos solo cuentan si no se sabe si está atrapado (handled=?, logs
    # sin excepción como Loguru). Un handled=yes sin usuarios (ACCOUNTS-API-3, Stripe) no propone rollback: va al Investigador.
    if manejado != "no" and usuarios < ROLLBACK_USUARIOS and (horas < ROLLBACK_HORAS or manejado == "yes"):
        return (f"no alcanza para un rollback (handled={manejado}, {usuarios} usuario(s) o IP(s) distintos, eventos en {horas} h)")
    return ""


def _rafagas(issues):
    """22-oct: issues del mismo proyecto nacidos en los mismos 2 min son un incidente, no N (el Redis del Forge abrió 9 issues
    a las 17:57). Cada ráfaga de 3 o más queda como su issue con más eventos, con la suma de eventos y la lista en `_rafaga`.
    Revisión 22-oct: los chunks van en ráfagas aparte. Si no, un deploy roto que abre chunks y un TypeError en el mismo
    minuto quedaba como «error de chunks» (el de más eventos) y se perdía la propuesta de rollback."""
    def clave(i):
        return i["project"]["slug"], bool(CHUNK.search(_texto(i)))
    grupos, out = [], []
    for i in sorted(issues, key=lambda i: (clave(i), _primero(i))):
        g = grupos[-1] if grupos else None
        if g and clave(g[0]) == clave(i) and _primero(i) - _primero(g[0]) <= RAFAGA_S:
            g.append(i)
        else:
            grupos.append([i])
    for g in grupos:
        if len(g) < RAFAGA_MIN:
            out += g
            continue
        rep = dict(max(g, key=lambda i: int(i.get("count") or 0)))
        rep["_rafaga"] = {"ids": [i["id"] for i in g], "cortos": [i.get("shortId") or i["id"] for i in g], "issues": len(g),
                          "min": max(1, -(-int(_primero(g[-1]) - _primero(g[0])) // 60)),
                          "ultimo": max(_ts(i.get("lastSeen")) for i in g)}
        rep["_miembros"] = g
        rep["count"] = sum(int(i.get("count") or 0) for i in g)
        rep["_horas"] = len(set().union(*(_horas_con_eventos(i) for i in g)))
        out.append(rep)
    return sorted(out, key=_primero, reverse=True)


def _que(i):
    """Cómo se nombra el error en los avisos: el título, o la ráfaga entera."""
    r = i.get("_rafaga")
    if not r:
        return f"«{i['title'][:110]}»"
    hh = datetime.fromtimestamp(r["ultimo"], timezone.utc).strftime("%H:%M")
    sigue = (f"ya no se repite (último evento {hh} UTC)" if time.time() - r["ultimo"] > RAFAGA_QUIETA_MIN * 60
             else f"sigue apareciendo (último evento {hh} UTC)")
    return (f"ráfaga: {r['issues']} issues en {r['min']} min ({', '.join(r['cortos'][:9])}{'…' if r['issues'] > 9 else ''}), "
            f"{sigue}; el mayor: «{i['title'][:90]}»")


def _ids(i):
    return (i.get("_rafaga") or {}).get("ids") or [i["id"]]


def _reparto_txt(iid, ev):
    """22-oct: para el PO, el reparto del issue (environment, handled, mecanismo, usuarios distintos, transactions y URLs
    más frecuentes). Sale de /issues/{id}/tags/{clave}/; un tag que el issue no tiene no aparece."""
    partes = []
    for clave, nombre, n in (("environment", "environment", 3), ("handled", "handled", 2), ("mechanism", "mechanism", 3),
                             ("user", "usuarios o IPs distintos", 0), ("transaction", "transactions más frecuentes", 5),
                             ("url", "URLs más frecuentes", 5)):
        try:
            r = sentry.reparto(iid, clave, n=n)
        except Exception:
            r = None
        if r is not None:
            partes.append(f"- {nombre}: " + (str(r["distintos"]) if clave == "user" else ", ".join(f"{v} ({c})" for v, c in r["top"]) or "-"))
    if ev.get("mecanismo"):
        partes.append(f"- mechanism.type del último evento: {ev['mecanismo']}")
    return "Reparto en Sentry (todo el issue):\n" + "\n".join(partes) if partes else ""


def _vencida(e):
    return bool(e.get("hasta")) and datetime.now(timezone.utc).strftime("%Y-%m-%d") > str(e["hasta"])


def _ruido_conocido(st, out):
    """22-oct: lista de ruido conocido, {shortId: {issue_id, motivo, tarjeta_que_lo_arregla, hasta, techo_24h}}. Los de
    NUNCA_RUIDO no se cargan aunque estén en el archivo (se avisa una vez)."""
    try:
        d = json.loads(RUIDO_F.read_text())
    except FileNotFoundError:
        return {}
    except Exception as e:
        out.append(("Centinela", f"No pude leer la lista de ruido conocido ({RUIDO_F.name}): {str(e)[:120]}"))
        return {}
    lista, rech, malas = {}, st.setdefault("ruido", {}).setdefault("rechazados", []), 0
    for e in (d if isinstance(d, list) else (d.get("entradas") if isinstance(d, dict) else None) or []):
        try:   # revisión 22-oct: una entrada mal escrita (techo «5.000», sin issue_id) se salta; no tumba la pasada
            sid = str(e.get("issue_id") or "").strip().upper()
            if sid in NUNCA_RUIDO:
                if sid not in rech:
                    rech.append(sid)
                    out.append(("Centinela", f"**{sid}** está en la lista de ruido conocido pero nunca es ruido: no lo cargo. "
                                             f"Hay que sacarlo de {RUIDO_F.name}."))
                continue
            if sid and int(e.get("techo_24h") or 0) > 0:
                lista[sid] = {**e, "techo_24h": int(e["techo_24h"]), "hasta": str(e.get("hasta") or "")}
            else:
                malas += 1
        except Exception:
            malas += 1
    if malas and st["ruido"].get("malas_dia") != datetime.now(timezone.utc).strftime("%Y-%m-%d"):
        st["ruido"]["malas_dia"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        out.append(("Centinela", f"La lista de ruido conocido ({RUIDO_F.name}) tiene {malas} entrada(s) que no pude leer: no las cargo."))
    return lista


def _vigilar_ruido(st, ruido, conteos, out, hoy):
    """22-oct: ruido conocido que pasa 3 veces su techo -> aviso (una vez por día). Vencido el plazo `hasta`, si sigue con
    la mitad del techo o más, el arreglo no funcionó (una vez) y desde ahí cuenta como un error más."""
    vistos = st.setdefault("ruido", {}).setdefault("issues", {})
    for sid, e in ruido.items():
        n, techo, s = conteos.get(sid, 0), int(e["techo_24h"]), vistos.setdefault(sid, {})
        tarjeta = f" Lo arregla: {e['tarjeta_que_lo_arregla']}." if e.get("tarjeta_que_lo_arregla") else ""
        if n > RUIDO_DISPARO * techo and s.get("disparo") != hoy:
            s["disparo"] = hoy
            out.append(("Centinela", f"Ruido conocido se disparó: **{sid}** tiene {_num(n)} eventos en 24 h, más de {RUIDO_DISPARO} "
                                     f"veces su techo ({_num(techo)}). Motivo en la lista: {e.get('motivo') or '-'}.{tarjeta}"))
        if _vencida(e) and n >= techo / 2 and not s.get("no_funciono"):
            s["no_funciono"] = hoy
            out.append(("Centinela", f"El arreglo no funcionó: **{sid}** sigue con {_num(n)} eventos en 24 h y su plazo en la lista "
                                     f"de ruido conocido venció el {e['hasta']}.{tarjeta} Desde ahora cuenta como un error normal."))
    for sid in [k for k in vistos if k not in ruido]:
        vistos.pop(sid)


def _chunks(st, prod, conteos, out, ahora, hoy):
    """22-oct: lo que sí es señal en los chunks: que suba reloadSkipped (CHAT-1) o que los errores de chunk sigan más de
    60 min después del deploy con la release vigente (ya no es el reacomodo de las pestañas abiertas)."""
    c = st.setdefault("chunks", {"avisados": {}, "reload": {}})
    n = conteos.get(RELOAD_SKIPPED, 0)
    c["reload"].setdefault(hoy, n)   # primera foto del día de los eventos en 24 h
    ayer = c["reload"].get(datetime.fromtimestamp(ahora - 86400, timezone.utc).strftime("%Y-%m-%d"))
    if ayer is not None and n >= max(30, 2 * ayer) and c.get("reload_avisado") != hoy:
        c["reload_avisado"] = hoy
        out.append(("Centinela", f"Sube **{RELOAD_SKIPPED}** (reloadSkipped: el chat no pudo recargarse tras un chunk viejo): "
                                 f"{_num(n)} eventos en 24 h, ayer {_num(ayer)}. Son usuarios con la pantalla rota."))
    for k in sorted(c["reload"])[:-3]:
        c["reload"].pop(k)
    for i in sentry.issues(query="is:unresolved environment:production lastSeen:-1h", periodo="24h", orden="freq", limite=25):
        slug = i["project"]["slug"]
        if not CHUNK.search(_texto(i)):
            continue
        dep = max((e for e in prod if e["repo"] == _repo_de(slug)), key=lambda e: _ts(e["fin"]), default=None)
        if not dep or ahora - _ts(dep["fin"]) < CHUNK_SIGUE_MIN * 60 or f"{i['id']}:{dep['run_id']}" in c["avisados"]:
            continue
        rel = (sentry.ultimo_evento(i["id"]).get("tags") or {}).get("release") or ""
        if rel and dep["sha"] and rel[:12] == dep["sha"][:12]:
            c["avisados"][f"{i['id']}:{dep['run_id']}"] = int(ahora)
            out.append(("Centinela", f"Errores de chunk en **{slug}** que siguen {int((ahora - _ts(dep['fin'])) / 60)} min después del "
                                     f"deploy {dep['ref']} y con la release vigente ({rel[:9]}): «{i['title'][:100]}» ({i['count']} "
                                     f"eventos en 24 h). Ya no son pestañas viejas: el build nuevo tiene chunks rotos. {i.get('permalink', '')}"))
    for k in [k for k, t in c["avisados"].items() if ahora - t > CIERRE_H * 3600]:
        c["avisados"].pop(k)


def _resumen(st, ruido, total, filas, out, hoy):
    """22-oct: una línea por día para Juan («muchos errores y todo va bien»): cuánto es ruido conocido y cuánto es real."""
    if datetime.now(timezone.utc).hour < RESUMEN_HORA_UTC or st.get("resumen_dia") == hoy:
        return
    st["resumen_dia"] = hoy
    vivos = {sid: e for sid, e in ruido.items() if not _vencida(e)}
    staging = sentry.eventos_por_issue("staging", limite=1)[0]
    en_ruido = [(sid, n) for sid, n in filas if sid in vivos]
    dups = [(sid, n) for sid, n in en_ruido if vivos[sid].get("duplicado_de")]
    reales = [(sid, n) for sid, n in filas if sid not in vivos and n]
    x = sum(n for _, n in en_ruido)
    out.append(("Centinela", f"Sentry 24 h: {_num(total)} eventos en producción · {_num(x)} ruido conocido ({len(en_ruido)} de los "
                             f"{len(vivos)} de la lista)"
                             + (f" · de esos, {_num(sum(n for _, n in dups))} duplicados ("
                                + ", ".join(f"{sid} copia de {vivos[sid]['duplicado_de']}" for sid, _ in dups) + ")" if dups else "")
                             + f" · {_num(total - x)} en {'más de ' if len(filas) >= 100 else ''}{len(reales)} issues reales"
                             + (f", de los cuales {_num(reales[0][1])} son {reales[0][0]}" if reales else "")
                             + f" · staging {_num(staging)}"))


def pasada():
    """Devuelve una lista de (sección, texto) para Discord."""
    st, out, ahora = _cargar(), [], time.time()
    if not DRY:   # en seco no se toca el historial de externos.json
        externos.foto()
    ledger = dl.leer()
    # 1. deploys fallidos
    for e in ledger:
        k = f"{e['repo']}:{e['run_id']}"
        if e["conclusion"] == "failure" and k not in st["fallidos"] and ahora - _ts(e["fin"]) < 86400:
            st["fallidos"].append(k)
            despues = [x for x in ledger if x["repo"] == e["repo"] and x["ambiente"] == e["ambiente"]
                       and x["conclusion"] == "success" and _ts(x["fin"]) > _ts(e["fin"])]
            simult = [x for x in ledger if x["repo"] == e["repo"] and abs(_ts(x["inicio"]) - _ts(e["inicio"])) < 300 and x is not e]
            # 20-oct: dos «Deploy FALLIDO en accounts · SIN deploy OK posterior» eran deploys a staging; producción estaba bien
            es_prod = e["ambiente"] == "produccion"
            donde = "producción" if es_prod else f"staging ({e['ambiente']}), producción no se tocó"
            out.append(("Centinela", f"Deploy FALLIDO en **{e['repo']}**, {donde} ({e['workflow']}, {e['ref']}, {e['fin'][:16]} UTC): "
                                     f"https://github.com/Funnelchat20/{e['repo'].split(':')[0]}/actions/runs/{e['run_id']}"
                                     + (f" · {len(simult)} deploy(s) arrancaron a la vez: merges simultáneos" if simult else "")
                                     + (f" · ya se recuperó: deploy OK a las {despues[0]['fin'][11:16]} UTC" if despues
                                        else " · SIN deploy OK posterior" if es_prod else "")))
    st["fallidos"] = st["fallidos"][-200:]
    # issues nuevos de las últimas horas
    # solo producción: staging/dev no justifican un rollback ni un incidente
    # 22-oct: solo la categoría error (los N+1 de rendimiento quedan afuera) y sin los warnings de los front
    crudos = sentry.issues(query="is:unresolved environment:production issue.category:error", periodo="24h", orden="new", limite=100)
    crudos = [i for i in crudos if not (i.get("level") == "warning" and i["project"]["slug"] in FRONTS)]
    recientes = _rafagas(crudos)
    try:
        st["visible_desde"] = max(st.get("visible_desde", 0), _visible_desde())
    except Exception:
        pass
    gracia = st.get("visible_desde", 0)
    prod = [e for e in ledger if e["ambiente"] == "produccion" and e["conclusion"] == "success"
            and ahora - _ts(e["fin"]) < 24 * 3600]
    # 28-nov: desde el monorepo el registro dice «Funnelchat:<app>» y PROYECTOS usa la app: sin esto ningún error nuevo se
    # le atribuía a un deploy (82 de los últimos 200 incidentes decían «sin deploy de producción en las 3 h previas»)
    prod = [{**e, "repo": e["repo"].split(":", 1)[1]} if str(e.get("repo", "")).startswith("Funnelchat:") else e for e in prod]
    for i in recientes:
        # firstSeen a secas viene filtrado por el período de la consulta (24 h): el de verdad es lifetime.firstSeen
        proy, primero = i["project"]["slug"], _ts((i.get("lifetime") or {}).get("firstSeen") or i.get("firstSeen"))
        if ahora - primero > 24 * 3600:
            continue   # no es nuevo: ya existía antes (lo que se repite lo toma el paso 6)
        # 22-oct: usuarios distintos reales (tag user), no userCount; se pregunta solo si hace falta para pasar el umbral
        uc = int(i.get("userCount") or 0)
        if int(i.get("count") or 0) < MIN_EVENTOS and uc < MIN_USUARIOS and (not uc or _usuarios(i) < MIN_USUARIOS):
            continue
        if gracia and gracia <= primero <= gracia + GRACIA_CUOTA_H * 3600:
            continue   # aparecido al volver la cuota: no se sabe desde cuándo existe
        repo = _repo_de(proy)
        dep = next((e for e in sorted(prod, key=lambda e: _ts(e["fin"]), reverse=True)
                    if e["repo"] == repo and 0 <= primero - _ts(e["fin"]) <= VENTANA_H * 3600), None)
        # 19-oct: communities-api volvió a reportar después de casi un mes y sus errores viejos (una tabla sin migrar desde el
        # 9-oct, un enum desalineado con wapi desde julio) salieron como «nuevos» detrás de cada deploy: dos rollbacks falsos.
        rean = (st.get("reanudados") or {}).get(proy)
        if dep and rean and rean - 6 * 3600 <= primero <= rean + REANUDADO_H * 3600:
            dep = None   # puede ser viejo que recién se ve: va al Investigador, sin propuesta de rollback
        if proy in SIN_DEPLOY_REGISTRADO:
            dep = None   # ese código no lo despliega el workflow del registro: un rollback de Vapor no lo toca
        tarde = ""
        if dep:   # 20-oct: 4 de 5 propuestas llegaron 16-22 h después o con deploys nuevos encima: no se podían usar
            encima = [e for e in prod if e["repo"] == dep["repo"] and _ts(e["fin"]) > _ts(dep["fin"])]
            if encima or ahora - _ts(dep["fin"]) > PROPUESTA_MAX_H * 3600:
                tarde = (f"apareció {int((primero - _ts(dep['fin'])) / 60)} min después del deploy {dep['ref']} de {dep['repo']}, pero "
                         + (f"ya hubo {len(encima)} deploy(s) después" if encima else f"pasaron más de {PROPUESTA_MAX_H} h")
                         + ": un rollback ya no sirve")
                dep = None
        if dep:   # 20-oct: descartar causas externas antes de culpar al deploy
            afuera = externos.en(primero, _ts(dep["fin"]), f"{i['title']} {i.get('culprit') or ''}", dep["repo"])
            if afuera:
                tarde = (f"apareció {int((primero - _ts(dep['fin'])) / 60)} min después del deploy {dep['ref']} de {dep['repo']}, pero a esa "
                         "hora ya venía fallando algo de afuera que lo puede explicar (" + "; ".join(t for _, t, _ in afuera[:2])
                         + "): no propongo rollback")
                dep = None
        if dep:   # 22-oct: chunks, console.error 4xx o pocos usuarios con handled=yes: se informa, sin propuesta
            motivo = _sin_rollback(i)
            if motivo and i.get("_rafaga"):   # revisión 22-oct: la ráfaga se propone si alguno de sus issues alcanza solo
                motivo = "" if any(not _sin_rollback(x) for x in i["_miembros"][:10] if x["id"] != i["id"]) else motivo
            if motivo:
                tarde = f"apareció {int((primero - _ts(dep['fin'])) / 60)} min después del deploy {dep['ref']} de {dep['repo']}, pero {motivo}"
                dep = None
        ids = _ids(i)
        ya_propuesto = any(x in p["issues"] for p in st["propuestas"].values() for x in ids)
        if dep:   # 2. vinculado a un deploy -> propuesta de rollback (una por deploy)
            k = f"{dep['repo']}:{dep['run_id']}"
            p = st["propuestas"].setdefault(k, {"issues": [], "avisado": False, "ts": int(ahora)})
            p["issues"] += [x for x in ids if x not in p["issues"]]
            if not p["avisado"]:
                p["avisado"] = True
                migs = f" Ojo: trae migraciones ({', '.join(dep['migraciones'][:3])}); revertir el código no las deshace." if dep["migraciones"] else ""
                out.append(("Centinela", f"**Regresión tras el deploy de {dep['repo']}** ({dep['ref']} {dep['sha'][:9]}, "
                                         f"{dep['fin'][:16]} UTC): error nuevo en Sentry {int((primero - _ts(dep['fin'])) / 60)} min después "
                                         f"— {_que(i)} ({i['count']} eventos, {_usuarios(i)} usuarios) {i.get('permalink', '')}. "
                                         "El rollback lo decide centinela-rollback.py (política rollback-policy.yml: lo hace "
                                         f"solo o le escribe a Juan «Me bloquea»).{migs}"))
                if i.get("_rafaga"):
                    st.setdefault("rafagas", {})[i["id"]] = {"proyecto": proy, **i["_rafaga"], "ts": int(ahora), "recuperado": False}
        elif not any(x in st["no_vinculados"] for x in ids) and not ya_propuesto:   # 3. sin deploy que lo explique -> para el Investigador
            for x in ids:
                st["no_vinculados"][x] = {"ts": int(ahora), "proyecto": proy}
            inc = {"ts": int(ahora), "fuente": "sentry", "issue": i["id"], "proyecto": proy, "repo": repo,
                   "titulo": i["title"], "eventos": i["count"], "usuarios": _usuarios(i), "link": i.get("permalink"),
                   "razon": tarde or "sin deploy de producción en las " + str(VENTANA_H) + " h previas en ese repo",
                   **({"rafaga": i["_rafaga"]["cortos"]} if i.get("_rafaga") else {})}
            if not DRY:
                with INCIDENTES.open("a") as fh:
                    fh.write(json.dumps(inc, ensure_ascii=False) + "\n")
            out.append(("Centinela", (f"Error nuevo en **{proy}** que {tarde}: {_que(i)} " if tarde else
                                      f"Error nuevo sin deploy que lo explique en **{proy}**: {_que(i)} ") +
                                     f"({i['count']} eventos, {_usuarios(i)} usuarios) → queda para el Investigador. {i.get('permalink', '')}"
                                     + (" (el proyecto volvió a reportar hace poco: puede ser un error viejo que recién se ve)" if rean and primero <= rean + REANUDADO_H * 3600 else "")))
            if i.get("_rafaga"):   # si el primer aviso ya dice que no se repite, no hace falta otro
                st.setdefault("rafagas", {})[i["id"]] = {"proyecto": proy, **i["_rafaga"], "ts": int(ahora),
                                                         "recuperado": ahora - i["_rafaga"]["ultimo"] > RAFAGA_QUIETA_MIN * 60}
    # 3b. 22-oct: ráfaga avisada cuyo último evento no avanza en 30 min -> transitorio recuperado
    # revisión 22-oct: el lastSeen de cada issue de la ráfaga, no el del mayor (si el mayor paró y otro sigue, no se recuperó)
    ultimos = {i["id"]: _ts(i.get("lastSeen")) for i in crudos}
    for k, r in list((st.get("rafagas") or {}).items()):
        r["ultimo"] = max([r["ultimo"]] + [ultimos[x] for x in r["ids"] if x in ultimos])
        if not r["recuperado"] and ahora - r["ultimo"] > RAFAGA_QUIETA_MIN * 60:
            r["recuperado"] = True
            out.append(("Centinela", f"Ráfaga en **{r['proyecto']}** ({r['issues']} issues, {', '.join(r['cortos'][:4])}{'…' if r['issues'] > 4 else ''}): transitorio "
                                     f"recuperado, sin eventos nuevos desde las {datetime.fromtimestamp(r['ultimo'], timezone.utc):%H:%M} UTC."))
        if ahora - r["ts"] > CIERRE_H * 3600:
            st["rafagas"].pop(k)
    # 4. proyectos mudos. 19-oct: se pregunta proyecto por proyecto. Con los 100 issues más recientes de toda la org, un
    # proyecto con poco movimiento (communities-api: 0 errores en 50 h) no entraba en la lista y nunca se daba por mudo.
    ids = {p["slug"]: p["id"] for p in sentry.get(f"/organizations/{sentry.ORG}/projects/")}
    ultimo = {}
    for proy in sorted({p for ps in PROYECTOS.values() for p in ps} & ids.keys()):
        try:
            h = sentry.issues(query="", periodo="90d", orden="date", limite=1, proyecto=ids[proy])
        except Exception:
            continue
        if h:
            ultimo[proy] = _ts(h[0].get("lastSeen"))
    for proy, t in ultimo.items():
        dias = (ahora - t) / 86400
        if dias >= MUDO_DIAS and not st["mudos"].get(proy):
            st["mudos"][proy] = int(ahora)
            out.append(("Centinela", f"**{proy}** no reporta errores a Sentry hace {dias:.0f} días (último: "
                                     f"{datetime.fromtimestamp(t, timezone.utc):%d/%m %H:%M} UTC). Sin eventos no hay vigilancia: "
                                     "¿se cambió el DSN, se agotó la cuota o se apagó el SDK?"))
        elif dias < 1 and st["mudos"].pop(proy, None):
            st.setdefault("reanudados", {})[proy] = int(ahora)
            out.append(("Centinela", f"**{proy}** volvió a reportar a Sentry. Lo que aparezca en las próximas {REANUDADO_H} h "
                                     "puede ser viejo: no lo voy a atribuir a un deploy."))
    # 4b. cuota: errores que llegan pero Sentry descarta todos (plan agotado) -> sin vigilancia aunque las apps reporten
    try:
        d = sentry.descartes(dias=2)
        perdidos = sum(v for k, v in d.items() if k != "accepted")
        hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if d.get("accepted", 0) == 0 and perdidos > 0:
            if st.get("cuota_avisada") != hoy:
                st["cuota_avisada"] = hoy
                out.append(("Centinela", f"Sentry recibe errores pero **no acepta ninguno** (últimas 48 h: {perdidos:,} descartados, "
                                         f"{d.get('rate_limited', 0):,} por límite, {d.get('client_discard', 0):,} descartados por el SDK). "
                                         "La cuota del plan de Sentry está agotada: los errores de producción no se ven."))
        elif d.get("accepted", 0) > 0 and st.pop("cuota_avisada", None):
            out.append(("Centinela", "Sentry vuelve a aceptar errores (la cuota se repuso)."))
    except Exception as e:
        out.append(("Centinela", f"No pude leer las estadísticas de Sentry: {str(e)[:150]}"))
    # 22-oct: lista de ruido conocido y eventos por issue en 24 h (para el paso 6, el ruido, los chunks y el resumen)
    try:
        ruido = _ruido_conocido(st, out)
    except Exception as e:
        ruido = {}
        out.append(("Centinela", f"No pude cargar la lista de ruido conocido: {str(e)[:150]}"))
    try:
        total, filas = sentry.eventos_por_issue()
    except Exception as e:
        total, filas = 0, None
        print("centinela: no pude leer los eventos por issue:", str(e)[:150])
    conteos = dict(filas or [])
    # 6. errores de producción que se repiten -> al PO como trabajo (lanzar_sentry), con la evidencia. Espera 24 h de datos
    #    frescos después de un corte de cuota; el PO descarta lo externo o ya resuelto citando la evidencia.
    try:
        r = st.setdefault("recurrentes", {"lanzados": {}, "dia": "", "n": 0})
        hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if r["dia"] != hoy:
            r["dia"], r["n"] = hoy, 0
        if ahora - st.get("visible_desde", 0) > 24 * 3600 and r["n"] < RECURRENTES_DIA:
            import sys
            sys.path.insert(0, str(HOME / "pipeline"))
            import lanzar_sentry
            for i in sentry.issues(query="is:unresolved environment:production level:[error,fatal]", periodo="24h",
                                   orden="freq", limite=15):
                if r["n"] >= RECURRENTES_DIA:
                    break
                repo = _repo_de(i["project"]["slug"])
                if (i["id"] in r["lanzados"] or not repo or int(i.get("count") or 0) < RECURRENTE_MIN
                        or ahora - _ts(i.get("lastSeen")) > 6 * 3600):
                    continue
                e = ruido.get(i.get("shortId"))
                if e and not _vencida(e) and int(i.get("count") or 0) <= int(e["techo_24h"]):
                    continue   # 22-oct: ruido conocido bajo su techo: ya tiene quien lo arregle (t_c716ce47 no se habría lanzado)
                h = lanzar_sentry.huella(i["project"]["slug"], _texto_estable(i))
                # revisión 22-oct: los «nunca ruido» no se dan por duplicados de otro issue. CONVERSATIONS-15 («Network Error»)
                # coincidía con la spec de otro Network Error del 18-oct y no habría salido nunca
                forzar = str(i.get("shortId") or "").upper() in NUNCA_RUIDO
                if not forzar and lanzar_sentry.duplicado(h, repo, i["title"][:70]):
                    r["lanzados"][i["id"]] = int(ahora)
                    continue   # 22-oct: el mismo error ya tiene spec con otro issue (cada deploy de front abre uno nuevo)
                ev = sentry.ultimo_evento(i["id"])
                texto = (f"Error de PRODUCCIÓN que se repite, detectado por el Centinela en Sentry (proyecto {i['project']['slug']}, "
                         f"repo {repo}).\n\nIssue de Sentry {i['id']}: {i['title'][:300]}\n{i.get('permalink', '')}\n"
                         f"Eventos en las últimas 24 h: {i['count']} · usuarios afectados: {i.get('userCount')} · "
                         f"visto por primera vez: {((i.get('lifetime') or {}).get('firstSeen') or i.get('firstSeen') or '')[:16]} · última vez: {i.get('lastSeen', '')[:16]} UTC\n"
                         f"Dónde: {i.get('culprit') or '-'}\nÚltimo evento: {json.dumps(ev.get('tags'), ensure_ascii=False)}\n"
                         + "\n".join(ev.get("frames") or []) + "\n\n" + _reparto_txt(i["id"], ev) +
                         "\n\nQué se espera: si es un bug, una spec con un test que reproduzca el error y el arreglo mínimo. Si es "
                         "un error de un proveedor externo, ruido de logs o algo ya resuelto en origin/main, decidir 'rechazar' o "
                         "'duplicado' citando la evidencia. Si la causa es infraestructura (conexiones a la base, colas, Temporal), "
                         "no cambiar infraestructura: proponer el cambio de código que corresponda o dejarlo para Juan."
                         + LIMITES_PO)
                key, cid = lanzar_sentry.lanzar(f"issue-{i['id']}", f"{repo}: {i['title'][:70]}", texto, repo,
                                                huella_=h, proyecto=i["project"]["slug"], titulo_error=i["title"][:70], forzar=forzar)
                r["lanzados"][i["id"]] = int(ahora)
                if key != f"sentry:issue-{i['id']}":
                    continue   # duplicado encontrado recién al lanzar: no gasta el cupo del día
                r["n"] += 1
                if cid:
                    out.append(("Centinela", f"Error de producción que se repite ({i['count']} eventos en 24 h) en **{i['project']['slug']}**: "
                                             f"«{i['title'][:110]}» → al PO como trabajo ({cid}). {i.get('permalink', '')}"))
    except Exception as e:
        out.append(("Centinela", f"No pude mandar los errores recurrentes al PO: {str(e)[:150]}"))
    # 6b. 22-oct: ruido conocido que se dispara o cuyo arreglo no funcionó, chunks que sí son señal y resumen diario
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for nombre, paso in (("vigilar el ruido conocido", lambda: _vigilar_ruido(st, ruido, conteos, out, hoy)),
                         ("revisar los chunks", lambda: _chunks(st, prod, conteos, out, ahora, hoy)),
                         ("armar el resumen diario", lambda: _resumen(st, ruido, total, filas, out, hoy))):
        if filas is None:
            break
        try:
            paso()
        except Exception as e:
            out.append(("Centinela", f"No pude {nombre}: {str(e)[:150]}"))
    # 7. los vigías con timer propio tienen que estar corriendo: si se paran, nadie se entera de una caída.
    # El de AWS (nivel 6, cada 5 min) se agregó el 19-oct.
    for clave, archivo, max_min, nombre, timer, sin_aviso in (
            ("vigia_parado", "vigia-prod.json", 10, "vigía de producción", "fischer-vigia-prod", "si algo se cae, no hay aviso"),
            ("aws_parado", "centinela-aws.json", 30, "Centinela de AWS (nivel 6)", "fischer-centinela-aws",
             "no hay aviso de la base de datos, Redis, SQS ni Lambda")):
        try:
            vp = json.loads((HOME / "pipeline" / "state" / archivo).read_text())
            parado = ahora - int(vp.get("_ultima") or 0) > max_min * 60
            if parado and not st.get(clave):
                st[clave] = int(ahora)
                out.append(("Centinela", f"El **{nombre}** no corre hace más de {max_min} min: {sin_aviso}. "
                                         f"Revisar `systemctl --user status {timer}.timer` en el VPS."))
            elif not parado and st.pop(clave, None):
                out.append(("Centinela", f"El {nombre} volvió a correr."))
        except FileNotFoundError:
            pass
        except Exception as e:
            out.append(("Centinela", f"No pude revisar el {nombre}: {str(e)[:120]}"))
    # 5. cierre a las 72 h sin repetición
    for k, p in list(st["propuestas"].items()):
        if ahora - p["ts"] > CIERRE_H * 3600:
            st["propuestas"].pop(k)
    for k, v in list(st["no_vinculados"].items()):
        if ahora - v["ts"] > CIERRE_H * 3600:
            st["no_vinculados"].pop(k)
    if DRY:   # en seco: ni estado ni traza
        return out
    ST_F.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    try:   # queda en la traza para el informe
        import sys
        sys.path.insert(0, str(HOME / "pipeline"))
        import hallazgo
        for _, texto in out:
            hallazgo.anotar("centinela", re.sub(r"\*\*", "", texto.split(":")[0])[:120], re.sub(r"\*\*", "", texto))
    except Exception:
        pass
    return out
