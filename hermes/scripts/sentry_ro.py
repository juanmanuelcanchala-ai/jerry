"""Lectura de Sentry para Fischer (org funnelchat-st). SOLO lectura: no tiene ninguna llamada que escriba.

Token: SENTRY_USER_TOKEN en ~/.hermes/.env (de Juan, 14-oct; scopes de lectura) y, si falta, SENTRY_TOKEN_FUNNELCHAT
(de Jerry). Lo usan el Centinela y el Investigador.
"""
import json, os, pwd, re, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
API = "https://us.sentry.io/api/0"   # region de la org funnelchat-st
ORG = "funnelchat-st"


def _token():
    env = (HOME / ".hermes" / ".env").read_text()
    for var in ("SENTRY_USER_TOKEN", "SENTRY_TOKEN_FUNNELCHAT"):
        m = re.search(rf"^{var}=(.+)$", env, re.M)
        if m and m.group(1).strip().strip('"'):
            return m.group(1).strip().strip('"')
    raise RuntimeError("falta SENTRY_USER_TOKEN o SENTRY_TOKEN_FUNNELCHAT en ~/.hermes/.env")


def get(path, **params):
    q = ("?" + urllib.parse.urlencode(params, doseq=True)) if params else ""
    for _ in range(4):
        req = urllib.request.Request(API + path + q, headers={"Authorization": "Bearer " + _token()})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode() or "null")
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(e.headers.get("Retry-After") or 3) + 0.5)
                continue
            raise RuntimeError(f"sentry GET {path}: {e.code} {e.read().decode()[:200]}")
    raise RuntimeError("sentry: rate limit persistente")


def proyectos():
    return [p["slug"] for p in get(f"/organizations/{ORG}/projects/")]


def issues(query="is:unresolved", periodo="24h", orden="freq", limite=25, proyecto=None):
    params = {"query": query, "statsPeriod": periodo, "sort": orden, "limit": limite}
    if proyecto:
        params["project"] = proyecto
    return get(f"/organizations/{ORG}/issues/", **params)


def ultimo_evento(issue_id):
    """Último evento del issue (stack trace, release, tags). Sin datos personales: se quitan user, request y breadcrumbs
    con cuerpo, que pueden traer teléfonos, mensajes o tokens."""
    ev = get(f"/organizations/{ORG}/issues/{issue_id}/events/latest/")
    tags = {t["key"]: t["value"] for t in ev.get("tags") or [] if t["key"] in
            ("release", "environment", "transaction", "url", "server_name", "handled", "level", "runtime", "browser")}
    frames, mecanismo = [], ""
    for ent in ev.get("entries") or []:
        if ent.get("type") == "exception":
            for ex in (ent.get("data") or {}).get("values") or []:
                mecanismo = mecanismo or (ex.get("mechanism") or {}).get("type") or ""
                for fr in ((ex.get("stacktrace") or {}).get("frames") or [])[-12:]:
                    if fr.get("inApp"):
                        frames.append(f"{fr.get('filename') or fr.get('absPath')}:{fr.get('lineNo')} {fr.get('function')}")
                frames.append(f"=> {ex.get('type')}: {str(ex.get('value') or '')[:300]}")
    # 22-oct: el Centinela necesita saber si es un console.error con un 4xx (401 del login, 402, 404, 422) para no proponer
    # rollback. De extra.arguments solo salen los códigos HTTP, nunca el contenido (puede traer datos de clientes).
    txt = json.dumps((ev.get("context") or {}).get("arguments"), ensure_ascii=False) + " " + str(ev.get("title") or "")
    status = sorted({int(m) for m in re.findall(r"status(?:\s*code)?\W{0,4}([1-5]\d\d)\b", txt, re.I)})
    return {"id": ev.get("eventID"), "fecha": ev.get("dateCreated"), "tags": tags, "frames": frames[-25:],
            "titulo": ev.get("title"), "mecanismo": mecanismo, "status_http": status}


def reparto(issue_id, clave, n=5):
    """Reparto de un tag del issue: {"distintos": n, "top": [(valor, eventos), ...]}, o None si el issue no tiene ese tag.
    22-oct: `distintos` de `user` cuenta usuarios o IPs reales (userCount da 0 en casi todo el backend). Las URLs se
    devuelven sin la query string, que puede traer tokens."""
    try:
        d = get(f"/organizations/{ORG}/issues/{issue_id}/tags/{clave}/")
    except RuntimeError as e:
        if " 404 " in str(e):
            return None
        raise
    top = [(re.sub(r"\?.*$", "", str(v.get("value"))) if v.get("value") is not None else "(sin valor)", int(v.get("count") or 0))
           for v in (d.get("topValues") or [])[:n]]
    return {"distintos": int(d.get("uniqueValues") or 0), "top": top}


def eventos_por_issue(entorno="production", periodo="24h", limite=100):
    """Eventos de error por issue (Discover) en un entorno: (total del entorno, [(shortId, eventos), ...] de mayor a menor).
    22-oct: para el resumen diario y la lista de ruido conocido. Solo trae los `limite` issues con más eventos."""
    tot = get(f"/organizations/{ORG}/events/", field=["count()"], query=f"environment:{entorno}", statsPeriod=periodo,
              dataset="errors")
    d = get(f"/organizations/{ORG}/events/", field=["issue", "count()"], query=f"environment:{entorno}", statsPeriod=periodo,
            dataset="errors", sort="-count()", per_page=limite)
    total = int(((tot.get("data") or [{}])[0]).get("count()") or 0)
    return total, [(str(f.get("issue") or ""), int(f.get("count()") or 0)) for f in d.get("data") or []]


def descartes(dias=2, categoria="error"):
    """Errores recibidos por la org en los ultimos `dias`, por resultado: {"accepted": n, "rate_limited": n, ...}.
    Si llegan pero no se acepta ninguno, la cuota del plan esta agotada y no hay vigilancia real."""
    d = get(f"/organizations/{ORG}/stats_v2/", field="sum(quantity)", groupBy="outcome", category=categoria,
            statsPeriod=f"{dias}d", interval="1d")
    return {g["by"]["outcome"]: int(sum(g["series"]["sum(quantity)"])) for g in d.get("groups", [])}
