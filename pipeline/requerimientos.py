#!/usr/bin/env python3
"""Tablero de requerimientos de las reuniones (18-nov, Juan: «haz que el hermes también vea las transcripciones de las
llamadas de las reuniones y que de ahí el PO en Torre saque un tablero de requerimientos nuevos y demás, y que Ana pueda
aprobar cuál sale a la cola de desarrollo y cuál no»).

Registro (contrato con la Torre): ~/pipeline/state/requerimientos-tablero.json =
  {"version": 1, "items": {<id>: {id, reunion: {id, titulo, fecha, fuente: gemini|transcripcion|bot|whatsapp}, titulo, problema,
   app (una app del monorepo o null), tipo: feature|mejora|bug|otro, prioridad: alta|media|baja|sin_decir, pedido_por,
   citas (≤3), falta_definir, estado: propuesto|aprobado|descartado|en_cola|en_desarrollo|en_produccion, decidido_por,
   decidido_at, motivo, issue (número del monorepo), pr (número), historial: [{ts, por, accion, detalle}]}}}
  id = sha1(<id de la reunión> + "|" + título normalizado)[:16]. ts, decidido_at y los «ts» del historial: epoch en segundos.
  El puente de la Torre lo sube en la clave «requerimientos» y ejecuta la orden «decidir_requerimiento» (aprobar/descartar
  de Ana), que también escribe acá. Todo el que escribe toma el lock state/requerimientos-tablero.lock (flock exclusivo) y
  guarda con un temporal + os.replace; para leer no hace falta el lock.

Cada 5 min (timer fischer-requerimientos):
1. Ingesta: reuniones/<id>/requerimientos.json (lo escribe el PO del runner, reunion_flow) -> ítems «propuesto». Un ítem que
   ya está no se toca nunca (no se pisa una decisión ni una edición de Ana). Entran los que el PO marcó «pendiente» o
   «en_roadmap»; «resuelto» y «con_issue» no (ya existen). Solo reuniones desde DESDE y no omitidas (1:1 o de RR. HH.).
   App y tipo: los que propone el PO (campos «app» y «tipo», desde el parche del runner del 18-nov); si no vienen, una regla
   conservadora por palabras (la app solo si hay una sola candidata; si no, null y Ana la elige al aprobar).
2. Estados desde GitHub, para los ítems aprobado/en_cola/en_desarrollo con issue: un PR que lo cierra o lo nombra (abierto o
   mergeado) -> en_desarrollo (pr); el PR mergeado y con «produccion» en state/produccion.jsonl (por el link del PR o por
   «Funnelchat#<issue>») -> en_produccion. Nunca vuelve atrás. Un issue cerrado sin PR queda en el historial (la decisión
   de Ana no cambia). La consulta va fuera del lock y se aplica solo si el ítem sigue igual (compare-and-set).
3. Encargos: si encargos-auto lanzó un encargo para el issue de un ítem, queda en su historial.
4. Specs de antes: con el tablero prendido, las specs «reunion:<id>-<n>» que el runner mandó a #specs-fischer y que siguen
   esperando a Juan (po · aprobar · aclarar) se retiran: quedan «descartada» con el motivo, y si tienen hilo se avisa una
   vez ahí que el requerimiento pasó al tablero de la Torre (lo decide Ana). Las demás specs no se tocan.
Apagar: state/requerimientos-off (y el runner vuelve a mandar los requerimientos de las reuniones a #specs-fischer).
Uso: requerimientos.py [--seco]   (--seco: muestra qué haría, sin escribir nada ni avisar)
"""
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

HOME = Path.home()
STATE = HOME / "pipeline" / "state"
REUNIONES = HOME / "pipeline" / "reuniones"
REG_F = STATE / "requerimientos-tablero.json"
LOCK_F = STATE / "requerimientos-tablero.lock"
OFF_F = STATE / "requerimientos-off"
PROD_F = STATE / "produccion.jsonl"
ENCARGOS_AUTO_F = STATE / "encargos-auto.json"
MONO = "Funnelchat20/Funnelchat"
DESDE = "2026-11-17"          # las reuniones de antes (pruebas de octubre) no entran
SECO = "--seco" in sys.argv
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
LOCK_ESPERA_S = 120
SYNC_MAX = 40                  # ítems consultados en GitHub por pasada
HISTORIAL_MAX = 60
PROD_LINEAS = 5000             # se lee la cola de produccion.jsonl

APPS = ("accounts", "conversations", "communities", "stats", "super-agents", "nova", "whalinks", "webhook-service", "wapi-go",
        "backoffice", "pay", "ads")   # 27-nov: pay y ads pasaron al monorepo; backoffice vive ahí desde el 25-nov
ALIAS_APP = {"wha-link": "whalinks", "wha-links": "whalinks", "whalink": "whalinks", "super agents": "super-agents",
             "superagents": "super-agents", "super-agent": "super-agents", "webhook": "webhook-service",
             "webhooks": "webhook-service", "wapi": "wapi-go", "stat": "stats", "checkout": "pay", "funnelchat pay": "pay",
             "funnelchat ads": "ads", "back office": "backoffice", "backoffice v2": "backoffice"}
TIPOS = ("feature", "mejora", "bug", "otro")
PRIORIDADES = {"alta": "alta", "media": "media", "baja": "baja", "sin decir": "sin_decir", "sin_decir": "sin_decir"}
ESTADOS = ("propuesto", "aprobado", "descartado", "en_cola", "en_desarrollo", "en_produccion")
ESTADOS_PO_ENTRAN = ("pendiente", "en_roadmap")
SYNC_ESTADOS = ("aprobado", "en_cola", "en_desarrollo")
SPECS_PENDIENTES = ("po", "aprobar", "aclarar")
# Palabras por app (texto sin tildes y en minúsculas). A propósito pocas y claras: con dudas, null (decide Ana).
PALABRAS_APP = {
    "nova": r"\bnova\b|\bnoa\b",
    "super-agents": r"\bsuper[\s-]?agent",
    "whalinks": r"\bwha[\s-]?links?\b|\bwhalinks?\b",
    "communities": r"\bcomunidad(es)?\b|\bcommunit(y|ies)\b",
    "stats": r"\bstats\b|\bestadisticas?\b",
    "conversations": r"\bconversacion(es)?\b|\bconversations\b|\bchat\b|\bbandeja\b|\binbox\b|\bplantillas?\b|\bdifusion(es)?\b",
    "accounts": r"\bsuscripcion(es)?\b|\bfacturacion\b|\bcobros?\b|\bstarter\b|\bplan(es)? (pro|basico|starter)\b|"
                r"\bcancelar (la )?(cuenta|suscripcion)\b|\bbilling\b|\baccounts\b",
    "webhook-service": r"\bwebhooks?\b",
    "pay": r"\bcheckout\b|\bfunnelchat pay\b|\bpay\.funnelchat",
    "ads": r"\bfunnelchat ads\b|\bclick to whatsapp\b|\bcampanas? (de|en) meta\b|\bads\.funnelchat",
    "backoffice": r"\bback ?office\b",
}
TIPO_BUG_RE = re.compile(r"\b(bug|falla|fallo|no funciona|no carga|se cae|caida|roto|se rompe)\b")
TIPO_MEJORA_RE = re.compile(r"\b(mejorar|mejora|optimizar|ajustar|simplificar|reducir|bajar|corregir|errores?)\b")
REF_TPL = (r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?)\b:?\s+"
           r"(?:(?:https?://github\.com/)?funnelchat20/funnelchat(?:/issues/|#)|#){n}\b")


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if SECO else "") + m, flush=True)


def leer(f, defecto):
    try:
        return json.loads(Path(f).read_text())
    except Exception:
        return defecto


def limpio(x, maximo=300):
    """Texto del PO para el tablero: una línea, sin caracteres de control ni de formato, recortado."""
    s = "" if x is None else (", ".join(map(str, x)) if isinstance(x, list) else str(x))
    s = "".join(" " if unicodedata.category(c)[0] == "C" else c for c in s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:maximo] + ("…" if len(s) > maximo else "")


def normalizar(t):
    s = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def id_req(reunion_id, titulo):
    return hashlib.sha1(f"{reunion_id}|{normalizar(titulo)}".encode()).hexdigest()[:16]


# ---------------------------------------------------------------- registro y lock

@contextmanager
def bloqueo():
    """flock exclusivo de state/requerimientos-tablero.lock (el mismo que toma el puente al decidir). En --seco no se toma
    (no se escribe nada y leer no lo necesita: el registro se guarda con os.replace)."""
    if SECO:
        yield
        return
    LOCK_F.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_F.open("a") as lf:
        hasta = time.time() + LOCK_ESPERA_S
        while True:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > hasta:
                    raise TimeoutError("el registro de requerimientos sigue tomado (lock)") from None
                time.sleep(0.5)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def cargar():
    """El registro. Si no existe, vacío. Si está roto, levanta: nunca se pisa con uno vacío (se perderían decisiones)."""
    if not REG_F.exists():
        return {"version": 1, "items": {}}
    reg = json.loads(REG_F.read_text())
    if not isinstance(reg, dict) or not isinstance(reg.get("items"), dict):
        raise ValueError("requerimientos-tablero.json no tiene la forma {version, items}")
    return reg


def guardar(reg):
    if SECO:
        return
    tmp = REG_F.with_name(f".{REG_F.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1))
    os.replace(tmp, REG_F)


def anotar(it, ts, por, accion, detalle):
    h = it.setdefault("historial", [])
    h.append({"ts": int(ts), "por": por, "accion": accion, "detalle": limpio(detalle, 400)})
    del h[:-HISTORIAL_MAX]


# ---------------------------------------------------------------- ingesta

def _sin_tildes(s):
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()


# Igual que reunion.PRIVADA_RE (una 1:1 o de RR. HH. no entra al tablero, aunque se haya procesado antes del 18-nov)
PRIVADA_RE = re.compile(r"(\b1\s?(:|a|-|x|on)\s?1\b|\bone[\s-]on[\s-]one\b|\buno a uno\b|\bcara a cara\b|\brr\.?\s?hh\b|"
                        r"\brecursos humanos\b|\bhr\b|\btalento humano\b|\bnomina\b|\bsalari|\bsueldo|\bdesempeno\b|"
                        r"\bfeedback (personal|individual)\b|\bevaluacion (personal|individual|de desempeno)\b|\bdespido|"
                        r"\brenuncia|\bentrevista (de trabajo|laboral|tecnica)\b|\bcandidat[oa]s?\b|\bseleccion de personal\b|"
                        r"\bincapacidad\b)")
MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "set": 9, "oct": 10,
         "nov": 11, "dic": 12, "jan": 1, "apr": 4, "aug": 8, "dec": 12}


def es_privada(titulo):
    return bool(titulo) and bool(PRIVADA_RE.search(_sin_tildes(titulo)))


def _fecha_iso(texto):
    f = re.search(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?\s+(\d{4})", _sin_tildes(texto))
    if f and f.group(2) in MESES:
        return f"{int(f.group(3)):04d}-{MESES[f.group(2)]:02d}-{int(f.group(1)):02d}"
    return None


def datos_reunion(d, x):
    """{id, titulo, fecha, fuente} de la carpeta de una reunión: fuente.json (reunion.py desde el 18-nov) o, para las de
    antes, la cabecera de notas-gemini.txt, meta.json del bot, el título que puso el PO y la fecha del archivo."""
    fte = leer(d / "fuente.json", {})
    fte = fte if isinstance(fte, dict) else {}
    titulo, fecha, fuente = fte.get("titulo"), fte.get("fecha"), fte.get("fuente")
    notas = d / "notas-gemini.txt"
    if notas.exists() and (not titulo or not fecha):
        cab = notas.read_text(errors="replace")[:600]
        m = re.search(r"^Notas de Gemini de la reunión «(.+?)» \(([^)]*)\)", cab, re.M)
        if m:
            titulo, fecha = titulo or m.group(1), fecha or _fecha_iso(m.group(2))
    if fuente not in ("gemini", "transcripcion", "bot", "whatsapp"):   # whatsapp: grupo-ideas.py (26-nov, Comité tech)
        fuente = "gemini" if notas.exists() else ("bot" if (d / "meta.json").exists() else "transcripcion")
    if not fecha or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(fecha)):
        fecha = time.strftime("%Y-%m-%d", time.gmtime((d / "requerimientos.json").stat().st_mtime))
    return {"id": d.name, "titulo": limpio(titulo or x.get("titulo") or d.name, 200), "fecha": fecha, "fuente": fuente}


def app_de(req):
    """La app del monorepo: la del PO si es válida; si no, por palabras en título y problema (una sola candidata); si no,
    por la evidencia (apps/<app> o <app>#N). None si hay dudas."""
    a = _sin_tildes(req.get("app")).strip()
    a = ALIAS_APP.get(a, a)
    if a in APPS:
        return a
    texto = _sin_tildes(f"{req.get('titulo') or ''} {req.get('problema') or ''}")
    cand = {app for app, pat in PALABRAS_APP.items() if re.search(pat, texto)}
    if len(cand) == 1:
        return cand.pop()
    if not cand:
        ev = _sin_tildes(req.get("evidencia"))
        nombradas = set()
        for ruta, repo in re.findall(r"\bapps/([a-z-]+)|\b([a-z-]+)#\d+", ev):
            x = ruta or repo
            nombradas.add(ALIAS_APP.get(x, x))
        nombradas &= set(APPS)
        if len(nombradas) == 1:
            return nombradas.pop()
    return None


def tipo_de(req):
    t = _sin_tildes(req.get("tipo")).strip()
    if t in TIPOS:
        return t
    texto = _sin_tildes(f"{req.get('titulo') or ''} {req.get('problema') or ''}")
    if TIPO_BUG_RE.search(texto):
        return "bug"
    if TIPO_MEJORA_RE.search(texto):
        return "mejora"
    return "feature"


def prioridad_de(p):
    return PRIORIDADES.get(_sin_tildes(p).strip().replace("_", " "), "sin_decir")


def detalle_po(req):
    est = {"pendiente": "pendiente (no está hecho ni en curso)", "en_roadmap": "ya está en el roadmap"}.get(req.get("estado"),
                                                                                                          str(req.get("estado")))
    prop = {"spec": "concreto", "aclarar": "faltan definiciones", "anotar": "se mencionó, no se acordó hacerlo"}.get(
        req.get("propuesta"), str(req.get("propuesta")))
    ev = limpio(req.get("evidencia"), 160)
    return f"PO: {est}; {prop}" + (f". Evidencia: {ev}" if ev else "")


def citas_de(req):
    citas = req.get("citas") if isinstance(req.get("citas"), list) else []
    return [c for c in (limpio(x, 300) for x in citas) if c][:3]


def _num(x):
    """Número de issue o PR: int, o un texto de solo dígitos. None si no."""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x if x > 0 else None
    return int(x) if isinstance(x, str) and x.strip().isdigit() and int(x) > 0 else None


def item_nuevo(req, reunion, ahora):
    titulo = limpio(req.get("titulo"), 200)
    it = {"id": id_req(reunion["id"], req.get("titulo")), "reunion": dict(reunion), "titulo": titulo,
          "problema": limpio(req.get("problema"), 2000), "app": app_de(req), "tipo": tipo_de(req),
          "prioridad": prioridad_de(req.get("prioridad")), "pedido_por": limpio(req.get("pedido_por"), 120) or None,
          "citas": citas_de(req),
          "falta_definir": limpio(req.get("falta_definir"), 1000) or None, "estado": "propuesto", "decidido_por": None,
          "decidido_at": None, "motivo": None, "issue": None, "pr": None, "historial": []}
    de = "del grupo" if reunion.get("fuente") == "whatsapp" else "de la reunión"
    anotar(it, ahora, "po", "propuesto", f"Salió {de} «{reunion['titulo']}» ({reunion['fecha']}). {detalle_po(req)}")
    return it


def carpetas(base=None):
    """Carpetas de reuniones con requerimientos.json desde DESDE, que no estén omitidas. -> [(carpeta, requerimientos)]."""
    out = []
    for f in sorted(Path(base or REUNIONES).glob("*/requerimientos.json")):
        d = f.parent
        if (d / "omitida.json").exists():
            continue
        if time.strftime("%Y-%m-%d", time.gmtime(f.stat().st_mtime)) < DESDE:
            continue
        x = leer(f, None)
        if not isinstance(x, dict) or not isinstance(x.get("requerimientos"), list):
            log(f"{d.name}: requerimientos.json ilegible; lo salto")
            continue
        out.append((d, x))
    return out


def ingerir(reg, ahora, base=None):
    """Agrega los ítems nuevos. -> cuántos."""
    items, nuevos = reg["items"], 0
    for d, x in carpetas(base):
        reunion = datos_reunion(d, x)
        if es_privada(reunion["titulo"]):
            log(f"{d.name}: «{reunion['titulo']}» parece 1:1 o de RR. HH.; no va al tablero")
            continue
        for req in x["requerimientos"]:
            if not isinstance(req, dict) or not str(req.get("titulo") or "").strip():
                continue
            if req.get("estado") not in ESTADOS_PO_ENTRAN:
                continue
            iid = id_req(reunion["id"], req["titulo"])
            if iid in items:
                continue   # ya está: nunca se pisa (decisiones y ediciones de Ana)
            items[iid] = item_nuevo(req, reunion, ahora)
            nuevos += 1
            log(f"nuevo {iid}: «{items[iid]['titulo'][:80]}» ({reunion['id']}, app {items[iid]['app']}, {items[iid]['tipo']})")
    return nuevos


# ---------------------------------------------------------------- estados desde GitHub

def gh(*a, timeout=60):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout)[-200:])
    return json.loads(r.stdout or "null")


def produccion(f=None, lineas=PROD_LINEAS):
    """(links de PR en producción, claves «funnelchat#n» en producción), de la cola de produccion.jsonl."""
    prs, issues = set(), set()
    try:
        txt = Path(f or PROD_F).read_text(errors="replace").splitlines()[-lineas:]
    except Exception:
        return prs, issues
    for x in txt:
        try:
            e = json.loads(x)
        except Exception:
            continue
        if not isinstance(e, dict) or e.get("evento") != "produccion":
            continue
        if e.get("pr"):
            prs.add(str(e["pr"]).lower().rstrip("/"))
        for i in e.get("issues") or []:
            issues.add(str(i).lower())
    return prs, issues


def _nombra(p, n):
    texto = f"{p.get('body') or ''}\n{p.get('title') or ''}"
    rama = str(p.get("headRefName") or "")
    return bool(re.search(REF_TPL.format(n=int(n)), texto)) or bool(re.search(rf"(^|[/-])(issue-|[a-z-]+-){int(n)}$", rama)
                                                                      and rama.startswith("hermes/"))


def prs_del_issue(n, gh_f):
    """(issue, [PR {number, state, mergedAt, url}]) que lo cierran o lo nombran."""
    iss = gh_f("issue", "view", str(n), "-R", MONO, "--json", "number,state,url,closedByPullRequestsReferences") or {}
    prs = {}
    for p in iss.get("closedByPullRequestsReferences") or []:
        if isinstance(p, dict) and p.get("number"):
            prs[int(p["number"])] = dict(p)
    for p in gh_f("pr", "list", "-R", MONO, "--state", "all", "--search", f"{int(n)} in:body", "--limit", "30", "--json",
                  "number,state,mergedAt,url,body,title,headRefName") or []:
        if isinstance(p, dict) and p.get("number") and (int(p["number"]) in prs or _nombra(p, n)):
            prs.setdefault(int(p["number"]), {}).update(p)
    for k, p in prs.items():
        if not p.get("state"):
            p.update(gh_f("pr", "view", str(k), "-R", MONO, "--json", "number,state,mergedAt,url") or {})
    return iss, [{"number": k, "state": str(p.get("state") or "").upper(), "mergedAt": p.get("mergedAt"),
                  "url": p.get("url") or f"https://github.com/{MONO}/pull/{k}"} for k, p in sorted(prs.items())]


def transicion(it, iss, prs, prod):
    """-> (estado nuevo, pr, detalle) o None. Solo hacia adelante: en_cola -> en_desarrollo -> en_produccion."""
    prod_prs, prod_issues = prod
    actual = it.get("estado")
    mergeados = [p for p in prs if p["state"] == "MERGED" or p.get("mergedAt")]
    abiertos = [p for p in prs if p["state"] == "OPEN"]
    for p in mergeados:
        if str(p["url"]).lower().rstrip("/") in prod_prs or f"funnelchat#{int(it['issue'])}" in prod_issues:
            if actual != "en_produccion":
                return "en_produccion", p["number"], f"PR #{p['number']} mergeado y desplegado a producción"
            return None
    if (mergeados or abiertos) and actual in ("aprobado", "en_cola"):
        p = (mergeados or abiertos)[0]
        return "en_desarrollo", p["number"], f"PR #{p['number']} {'mergeado (falta el despliegue)' if p in mergeados else 'abierto'}"
    if actual == "en_desarrollo" and mergeados and it.get("pr") != mergeados[0]["number"]:
        return "en_desarrollo", mergeados[0]["number"], f"PR #{mergeados[0]['number']} mergeado (falta el despliegue)"
    if str(iss.get("state") or "").upper() == "CLOSED" and not prs:
        if not any(h.get("accion") == "issue_cerrado" for h in it.get("historial") or []):
            return actual, it.get("pr"), "issue_cerrado"
    return None


def consultar(foto, gh_f=None, prod=None):
    """Fuera del lock: {id: (estado esperado, issue esperado, (estado nuevo, pr, detalle))} para los que cambian."""
    gh_f = gh_f or gh
    prod = prod if prod is not None else produccion()
    out = {}
    for iid, it in list(foto.items())[:SYNC_MAX]:
        try:
            iss, prs = prs_del_issue(it["issue"], gh_f)
        except Exception as e:
            log(f"{iid}: no pude leer Funnelchat#{it['issue']} ({str(e)[:120]})")
            continue
        t = transicion(it, iss, prs, prod)
        if t:
            out[iid] = (it.get("estado"), it.get("issue"), t)
    return out


def foto_sync(reg):
    """Copia de los ítems aprobado/en_cola/en_desarrollo con issue (el issue normalizado a int). Los de decisión más reciente
    primero: si alguna vez hay más de SYNC_MAX, los viejos esperan a la próxima pasada."""
    out = {}
    for iid, it in sorted(reg["items"].items(), key=lambda kv: -(_num((kv[1] or {}).get("decidido_at")) or 0)
                          if isinstance(kv[1], dict) else 0):
        if isinstance(it, dict) and it.get("estado") in SYNC_ESTADOS and _num(it.get("issue")):
            out[iid] = {**json.loads(json.dumps(it)), "issue": _num(it.get("issue"))}
    return out


def aplicar(reg, cambios, ahora):
    """Bajo el lock: aplica solo si el ítem sigue en el estado y con el issue de la foto. -> cuántos."""
    n = 0
    for iid, (est0, iss0, (est, pr, detalle)) in cambios.items():
        it = reg["items"].get(iid)
        if not isinstance(it, dict) or it.get("estado") != est0 or _num(it.get("issue")) != iss0:
            continue
        if detalle == "issue_cerrado":
            anotar(it, ahora, "jerry", "issue_cerrado", f"El issue #{iss0} se cerró sin PR")
        else:
            it["estado"], it["pr"] = est, pr
            anotar(it, ahora, "jerry", est, detalle)
        n += 1
        log(f"{iid}: {est0} -> {est} ({detalle})")
    return n


def anotar_encargos(reg, ahora, reg_auto=None):
    """Historial «encargo» de los ítems cuyo issue tiene un encargo de encargos-auto. -> cuántos."""
    auto = reg_auto if reg_auto is not None else leer(ENCARGOS_AUTO_F, {})
    n = 0
    for iid, it in reg["items"].items():
        if not isinstance(it, dict) or not _num(it.get("issue")):
            continue
        e = (auto or {}).get(f"Funnelchat#{_num(it['issue'])}")
        eid = e.get("encargo") if isinstance(e, dict) else None
        if not eid or any(h.get("accion") == "encargo" and eid in str(h.get("detalle")) for h in it.get("historial") or []):
            continue
        anotar(it, ahora, "jerry", "encargo", f"Jerry empezó a trabajarlo en hermes (encargo {eid})")
        n += 1
    return n


# ---------------------------------------------------------------- specs de antes (#specs-fischer)

def specs_de_reunion(reg, base=None):
    """{clave de spec: id del ítem} con la misma numeración que el runner (reunion_flow): los requerimientos «pendiente»
    con propuesta spec/aclarar, desde 1, en el orden de requerimientos.json."""
    out = {}
    for d, x in carpetas(base):
        reqs = [r for r in x["requerimientos"] if isinstance(r, dict)
                and r.get("propuesta") in ("spec", "aclarar") and r.get("estado") == "pendiente"]
        for i, r in enumerate(reqs, 1):
            iid = id_req(d.name, r.get("titulo"))
            if iid in reg["items"]:
                out[f"reunion:{d.name}-{i}"] = iid
    return out


AVISO_SPEC = ("Este requerimiento pasó al tablero de requerimientos de la Torre: ahí lo decide Ana (aprobar o descartar). "
              "Ya no hace falta el ✅ acá.")


def retirar_specs(reg, ahora, fd=None, base=None):
    """Specs de reunión de #specs-fischer (lo de antes del tablero). -> [(clave, id del ítem, acción, detalle)]:
    - «retirada»: esperaba a Juan (po · aprobar · aclarar): queda «descartada» con el motivo y, si tiene hilo, un aviso ahí
      (una vez). En --seco solo se lista.
    - «aprobada_juan» / «descartada_juan»: Juan ya la había decidido con ✅/❌ en Discord (antes de que se retirara): el ítem
      lo refleja (main) para que Ana no la decida otra vez."""
    mapa = specs_de_reunion(reg, base)
    if not mapa:
        return []
    if fd is None:
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import fischer_discord as fd
    specs = (fd.leer("specs") or {}).get("specs") or {}
    out = []
    for clave, iid in mapa.items():
        s = specs.get(clave)
        if not isinstance(s, dict):
            continue
        st = s.get("status")
        if st == "aprobada":
            out.append((clave, iid, "aprobada_juan", f"Juan la aprobó con ✅ en #specs-fischer (spec {clave})"))
            continue
        if st == "descartada" and not s.get("tablero"):
            out.append((clave, iid, "descartada_juan",
                        f"Juan la descartó en #specs-fischer (spec {clave}): {limpio(s.get('motivo'), 200) or 'sin motivo'}"))
            continue
        if st not in SPECS_PENDIENTES:
            continue
        out.append((clave, iid, "retirada", f"La spec {clave} de #specs-fischer quedó retirada: decide Ana acá"))
        if SECO:
            log(f"retiraría {clave} ({st}) -> tablero {iid}")
            continue
        fd.actualizar_spec(clave, status="descartada", motivo="pasó al tablero de requerimientos de la Torre (lo decide Ana)",
                           tablero=iid, tablero_at=int(ahora))
        if s.get("thread") and not s.get("tablero_aviso"):
            try:
                fd.post(s["thread"], AVISO_SPEC)
                fd.actualizar_spec(clave, tablero_aviso=int(ahora))
            except Exception as e:
                log(f"{clave}: no pude avisar en el hilo ({str(e)[:100]})")
        log(f"{clave} ({st}) retirada de #specs-fischer -> tablero {iid}")
    return out


def reflejar_specs(reg, specs_viejas, ahora):
    """Bajo el lock: historial de las specs retiradas y, si Juan ya había decidido en Discord, el estado del ítem (solo si
    sigue «propuesto»: nunca se pisa una decisión de Ana). -> cuántos cambios."""
    n = 0
    for clave, iid, accion, detalle in specs_viejas:
        it = reg["items"].get(iid)
        if not isinstance(it, dict):
            continue
        marca = "spec_retirada" if accion == "retirada" else accion
        if any(h.get("accion") == marca and clave in str(h.get("detalle")) for h in it.get("historial") or []):
            continue
        if accion == "aprobada_juan" and it.get("estado") == "propuesto":
            it.update(estado="aprobado", decidido_por="Juan (#specs-fischer)", decidido_at=int(ahora))
        elif accion == "descartada_juan" and it.get("estado") == "propuesto":
            it.update(estado="descartado", decidido_por="Juan (#specs-fischer)", decidido_at=int(ahora),
                      motivo=detalle.split(": ", 1)[-1][:300])
        elif accion != "retirada":
            continue   # Ana ya decidió en el tablero: lo de Discord no cambia nada
        anotar(it, ahora, "jerry", marca, detalle)
        n += 1
        log(f"{iid}: {marca} ({clave})")
    return n


# ---------------------------------------------------------------- pasada

def main(argv=None, gh_f=None, fd=None):
    global SECO
    argv = sys.argv[1:] if argv is None else list(argv)
    SECO = "--seco" in argv
    if OFF_F.exists():
        if SECO:
            log("apagado (state/requerimientos-off)")
        return 0
    ahora = int(time.time())
    try:
        with bloqueo():
            reg = cargar()
            nuevos = ingerir(reg, ahora)
            if nuevos:
                guardar(reg)
            foto = foto_sync(reg)
    except Exception as e:
        log(f"no pude leer o escribir el registro: {str(e)[:200]}")
        return 1
    cambios = consultar(foto, gh_f) if foto else {}
    try:   # fuera del lock: puede escribir en un hilo de Discord
        retiradas = retirar_specs(reg, ahora, fd=fd)
    except Exception as e:
        log(f"no pude revisar las specs de reuniones: {str(e)[:200]}")
        retiradas = []
    try:
        with bloqueo():
            reg2 = reg if SECO else cargar()   # en seco no se guardó la ingesta: se sigue sobre la copia en memoria
            n = aplicar(reg2, cambios, ahora) + anotar_encargos(reg2, ahora) + reflejar_specs(reg2, retiradas, ahora)
            if n:
                guardar(reg2)
    except Exception as e:
        log(f"no pude guardar los cambios de estado: {str(e)[:200]}")
        return 1
    if nuevos or n or SECO:
        log(f"{nuevos} nuevo(s), {n} cambio(s); {len(reg2['items'])} en el tablero")
    return 0


if __name__ == "__main__":
    sys.exit(main())
