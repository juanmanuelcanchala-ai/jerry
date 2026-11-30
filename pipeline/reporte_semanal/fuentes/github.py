"""Issues y PRs a producción POR DOMINIO (nunca por desarrollador: no se lee ni se guarda autor ni responsable).

Issues: búsqueda GraphQL (gh, cuenta jerry-funnelchat) en Funnelchat20/Funnelchat y, antes del 17-nov, también en los
repos viejos archivados. Cada issue va a UN dominio: ia > nueva-api (por palabras del título) > la app de su label
(o del repo viejo). En una semana [I, F): inicio = abiertas en I; nuevas = creadas en [I, F); cerradas = cerradas en
[I, F); pendientes = abiertas en F (inicio + nuevas − cerradas). Críticas y altas: labels de criticidad, abiertas en F.
PRs a producción v1: produccion.jsonl (eventos «produccion», PR distinto, por ts) asignados por app y título.
Cobertura: se compara con los PRs mergeados en el monorepo esa semana (GitHub).
"""

import datetime as dt
import json
import subprocess

from .. import util

Q = """query($q: String!, $after: String) { search(query: $q, type: ISSUE, first: 100, after: $after) {
  issueCount pageInfo { hasNextPage endCursor }
  nodes { ... on Issue { number title createdAt closedAt repository { name } labels(first: 30) { nodes { name } } } } } }"""
QN = """query($q: String!) { search(query: $q, type: ISSUE, first: 1) { issueCount } }"""
_CACHE = {}


def _gh(query, **vars_):
    args = ["gh", "api", "graphql", "-f", "query=" + query]
    for k, v in vars_.items():
        if v is not None:
            args += ["-F" if k != "q" and k != "after" else "-f", "%s=%s" % (k, v)]
    r = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("gh: " + (r.stderr or r.stdout)[-300:])
    return json.loads(r.stdout)["data"]["search"]


def contar(q):
    return int(_gh(QN, q=q)["issueCount"])


def buscar(q, desde=None, hasta=None):
    """Todos los issues de la búsqueda `q` (partiendo por fecha de creación si pasan de 1000)."""
    rango = ""
    if desde or hasta:
        rango = " created:%s..%s" % (desde or "2020-01-01", hasta)
    n = contar(q + rango)
    if n > 1000:
        a = dt.date.fromisoformat(desde or "2024-01-01")
        b = dt.date.fromisoformat(hasta)
        m = a + (b - a) / 2
        return buscar(q, str(a), str(m)) + buscar(q, str(m + dt.timedelta(days=1)), str(b))
    out, after = [], None
    while True:
        s = _gh(Q, q=q + rango, after=after)
        out += [x for x in s["nodes"] if x]
        if not s["pageInfo"]["hasNextPage"]:
            return out
        after = s["pageInfo"]["endCursor"]


def _iso(d):
    return util.iso_z(d)


def issues_ventana(ctx, I, F):
    """Issues que estuvieron abiertas en algún momento de [I, F) (en caché por corrida)."""
    k = (I, F)
    if k in _CACHE:
        return _CACHE[k]
    c = ctx.cfg["issues"]
    fi = (F + dt.timedelta(days=1)).date()
    base = "repo:%s is:issue" % c["repo"]
    todos = buscar(base + " is:open", hasta=str(fi)) + buscar(base + " is:closed closed:>=%s" % _iso(I), hasta=str(fi))
    if I.date() < dt.date.fromisoformat(c["corte_monorepo"]):
        viejos = " ".join("repo:Funnelchat20/%s" % r for r in c["repos_archivados"])
        todos += buscar(viejos + " is:issue is:closed closed:>=%s" % _iso(I), hasta=str(fi))
        todos += buscar(viejos + " is:issue is:open", hasta=str(fi))
    vistos, res = set(), []
    for x in todos:
        key = (x["repository"]["name"], x["number"])
        if key in vistos:
            continue
        vistos.add(key)
        res.append(x)
    _CACHE[k] = res
    return res


def dominio_de_issue(x, cfg):
    c = cfg["issues"]
    titulo = (x.get("title") or "").lower()
    labels = [l["name"] for l in (x.get("labels") or {}).get("nodes", [])]
    if any(p in titulo for p in c["palabras_ia"]) or "app:super-agents" in labels:
        return "ia"
    if any(p in titulo for p in c["palabras_api"]) or any(l in labels for l in ("app:platform-gate", "app:webhook-service")):
        return "api"
    apps = [l[4:] for l in labels if l.startswith("app:")]
    repo = x["repository"]["name"]
    if repo.lower() != "funnelchat":
        apps.append(repo)
    orden = ["mensajes", "pagos", "nova", "comunidades", "otros"]
    doms = sorted({c["app_a_dominio"].get(a, "otros") for a in apps}, key=lambda d: orden.index(d) if d in orden else 9)
    return doms[0] if doms else "sin_app"


def _ts(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ") if s else None


def resumen_issues(lista, I, F, cfg):
    c = cfg["issues"]
    out = {}
    for x in lista:
        d = dominio_de_issue(x, cfg)
        cr, ce = _ts(x["createdAt"]), _ts(x.get("closedAt"))
        o = out.setdefault(d, {"inicio": 0, "nuevas": 0, "cerradas": 0, "pendientes": 0, "criticas": 0, "altas": 0, "lista": []})
        if cr < I and (ce is None or ce >= I):
            o["inicio"] += 1
        if I <= cr < F:
            o["nuevas"] += 1
        if ce is not None and I <= ce < F:
            o["cerradas"] += 1
        if cr < F and (ce is None or ce >= F):
            o["pendientes"] += 1
            labels = {l["name"] for l in (x.get("labels") or {}).get("nodes", [])}
            nivel = "critica" if labels & set(c["labels_criticas"]) else "alta" if labels & set(c["labels_altas"]) else None
            if nivel:
                o["criticas" if nivel == "critica" else "altas"] += 1
                o["lista"].append({"numero": x["number"], "repo": x["repository"]["name"], "titulo": x["title"][:110],
                                   "nivel": nivel, "dias": (F - cr).days})
    return out


def prs_produccion(ctx, a, b):
    cfg = ctx.cfg
    vistos = {}
    try:
        lineas = open(ctx.ruta("produccion")).read().splitlines()
    except OSError:
        return None
    ta, tb = a.replace(tzinfo=dt.timezone.utc).timestamp(), b.replace(tzinfo=dt.timezone.utc).timestamp()
    for l in lineas:
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if e.get("evento") != "produccion" or not (ta <= float(e.get("ts") or 0) < tb):
            continue
        pr = e.get("pr") or ""
        if not pr or pr in vistos:
            continue
        titulo = str(e.get("titulo") or "")
        low = titulo.lower()
        app = str(e.get("app") or e.get("repo") or "").lower()
        if any(p in low for p in cfg["issues"]["palabras_ia"]):
            dom = "ia"
        elif any(p in low for p in cfg["issues"]["palabras_api"]):
            dom = "api"
        else:
            dom = cfg["prs_app_a_dominio"].get(app, "otros")
        num = pr.rstrip("/").split("/")[-1]
        vistos[pr] = {"dominio": dom, "numero": num, "titulo": titulo[:110]}
    out = {}
    for v in vistos.values():
        o = out.setdefault(v["dominio"], {"n": 0, "lista": []})
        o["n"] += 1
        if len(o["lista"]) < 5:
            o["lista"].append({"numero": v["numero"], "titulo": v["titulo"]})
    return out


def medir(ctx, sem):
    a, b = sem["a"], sem["b"]
    vI, vF = getattr(ctx, "ventana_issues", None) or (a, b)
    lista = issues_ventana(ctx, vI, vF)
    iss = resumen_issues(lista, a, b, ctx.cfg)
    M = {}
    for d, o in iss.items():
        M["%s.issues_pendientes" % d] = o["pendientes"]
        M["%s.issues_criticas" % d] = o["criticas"]
        M["%s.issues_altas" % d] = o["altas"]
    prs = prs_produccion(ctx, a, b) or {}
    for d, o in prs.items():
        M["%s.prs" % d] = o["n"]
    for d in [x["clave"] for x in ctx.cfg["dominios"]] + ["otros"]:
        M.setdefault("%s.prs" % d, 0)
        if d != "infra":
            M.setdefault("%s.issues_pendientes" % d, 0)
    mergeados = contar("repo:%s is:pr is:merged merged:%s..%s" % (ctx.cfg["issues"]["repo"], _iso(a), _iso(b - dt.timedelta(seconds=1))))
    M["prs.mergeados_github"] = mergeados
    M["prs.produccion_jsonl"] = sum(o["n"] for o in prs.values())
    return {"metricas": M, "issues": iss, "prs": prs}
