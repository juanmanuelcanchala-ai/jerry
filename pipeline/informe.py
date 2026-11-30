#!/usr/bin/env python3
"""Informe de lo que hizo Fischer: qué salió a producción, issues resueltos, requerimientos terminados, fallos y pendientes.
Fuente: ~/pipeline/state/produccion.jsonl (lo escribe merge-auto.py en cada salida). Uso: informe.py [AAAA-MM-DD desde] [hasta]
Deja el Markdown en ~/pipeline/informes/informe-<desde>_<hasta>.md y lo imprime.
21-oct (auditoría de Horacio): el informe marcaba como completo lo que no lo estaba. Ahora una issue cuenta como resuelta solo si
GitHub la da CLOSED/COMPLETED y sin casillas abiertas (el resto va a «avanzan una issue (parcial)»), cada salida lleva el último
evento «verificado» de verificar-prod.py, los req_finalizado viejos de issues sueltas (clave con '#') no cuentan, y la sección
«Salud del proceso» mide QA, fail-to-pass, reverts, reaperturas, PRs esperando a una persona y verificaciones. Solo LEE GitHub
(gh api graphql, una consulta por repo) y los clones de solo lectura de ~/repos/ro. INFORME_SIN_GITHUB=1 lo saltea (sale lo
que hay en produccion.jsonl, sin clasificar issues) e INFORME_DIR cambia la carpeta de salida."""
import collections, json, os, re, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
RO = HOME / "repos" / "ro"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
SIN_GH = os.environ.get("INFORME_SIN_GITHUB") == "1"
ORG = "Funnelchat20"
CASILLA_RE = re.compile(r"^\s*[-*]\s+\[ \]", re.M)
FRONT_RE = re.compile(r"(^|/)front(end)?/|\.(css|scss|vue|tsx|jsx)$")   # mismo criterio que solo_front de kiro-runner
SOLO_DEPS_RE = re.compile(r"(^|/)(package\.json|pnpm-lock\.yaml|package-lock\.json)$")
VERIF = {"verificado": "ok", "no_aparece": "no aparece", "sin_superficie": "sin superficie", "error": "error"}


def gh_graphql(q):
    """data de una consulta GraphQL. Con errores parciales (un número que no es issue) gh sale 1 pero igual imprime la data."""
    if SIN_GH:
        return None
    try:
        r = subprocess.run(["gh", "api", "graphql", "-f", f"query={q}"], capture_output=True, text=True, timeout=180, env=ENV)
        return (json.loads(r.stdout or "{}") or {}).get("data")
    except Exception:
        return None


def estado_github(repo, issues, prs):
    """({n: issue}, {n: pr}) de un repo, de a 30 por consulta. issue: state, stateReason, body y reaperturas; pr: state,
    createdAt, body y archivos. Lo que GitHub no devuelve no aparece en el dict."""
    iss, pull = {}, {}
    pedidos = [("i", n) for n in sorted(set(issues))] + [("p", n) for n in sorted(set(prs))]
    for k in range(0, len(pedidos), 30):
        partes = []
        for t, n in pedidos[k:k + 30]:
            if t == "i":
                partes.append(f"i{n}: issue(number: {n}) {{ state stateReason body "
                              "timelineItems(itemTypes: [REOPENED_EVENT], last: 5) { nodes { ... on ReopenedEvent { createdAt } } } }")
            else:
                partes.append(f"p{n}: pullRequest(number: {n}) {{ state createdAt body files(first: 100) {{ nodes {{ path }} }} }}")
        d = gh_graphql(f'query {{ repository(owner: "{ORG}", name: "{repo}") {{ {" ".join(partes)} }} }}')
        for alias, v in ((d or {}).get("repository") or {}).items():
            if v:
                (iss if alias[0] == "i" else pull)[int(alias[1:])] = v
    return iss, pull


def clasificar_issue(d):
    """('resuelta' | 'parcial', detalle). Resuelta solo con CLOSED/COMPLETED y sin '- [ ]' abiertas (#2066 se cerró con 27)."""
    if not d:
        return "parcial", "no pude consultarla en GitHub"
    abiertas = len(CASILLA_RE.findall(d.get("body") or ""))
    if d.get("state") == "CLOSED" and d.get("stateReason") == "COMPLETED" and not abiertas:
        return "resuelta", ""
    if d.get("state") == "CLOSED":
        return "parcial", f"cerrada ({d.get('stateReason') or '-'})" + (f" con {abiertas} casilla(s) abierta(s)" if abiertas else "")
    return "parcial", f"sigue abierta" + (f", {abiertas} casilla(s) sin marcar" if abiertas else "")


def estado_qa(body, tarjeta=None):
    """ok | rojo | sin_qa | sin_ui, leído de la sección de QA que kiro-runner pone en el PR (qa_phase); si el PR no la tiene, de
    state/qa/<tarjeta>/resultado.json. 0/0 pasos cuenta como sin QA (#2454 y #2457: «QA: sin puerto libre»)."""
    body = body or ""
    m = re.search(r"(\d+)/(\d+) pasos OK", body)
    if not m and tarjeta:
        try:
            pasos = json.loads((ST / "qa" / tarjeta / "resultado.json").read_text()).get("pasos") or []
            m = [None, str(sum(1 for p in pasos if p.get("ok"))), str(len(pasos))]
        except Exception:
            pass
    if m:
        ok, total = int(m[1]), int(m[2])
        return "sin_qa" if total == 0 else ("rojo" if ok < total else "ok")
    if re.search(r"QA: (el cambio no toca ninguna pantalla|nada visible)", body):
        return "sin_ui"
    return "sin_qa"


def estado_f2p(body):
    """demuestra | no | no_aplica | sin_dato, de la línea «Fail-to-pass:» del resumen de gates en el PR."""
    m = re.search(r"Fail-to-pass: ([^\n]+)", body or "")
    if not m:
        return "sin_dato"
    if m[1].startswith("los tests fallan sin el arreglo"):
        return "demuestra"
    return "no_aplica" if m[1].startswith("no aplica") else "no"


def toca_front(paths):
    return any(FRONT_RE.search(p) and not SOLO_DEPS_RE.search(p) for p in paths)


def reverts(repo, desde, hasta, nuestros):
    """[(número revertido, fecha, sha, título)] de los commits «Revert…»/«Revertir…» de la rama principal del clon de solo lectura
    en el período que revierten un PR que está en `nuestros` (números de PR de produccion.jsonl en ese repo). El número sale del
    título (lo que no es el «(#N)» final del squash) o, en un «Revert "<título>"» sin número, del commit original con ese título."""
    clon = RO / repo
    if SIN_GH or not (clon / ".git").exists():
        return []
    subprocess.run(["git", "-C", str(clon), "fetch", "-q", "origin"], capture_output=True, timeout=300, env=ENV)
    ref = subprocess.run(["git", "-C", str(clon), "rev-parse", "--abbrev-ref", "origin/HEAD"], capture_output=True, text=True,
                         env=ENV).stdout.strip() or "origin/main"
    o = subprocess.run(["git", "-C", str(clon), "log", ref, f"--since={desde}T00:00:00", f"--until={hasta}T23:59:59", "-i", "-E",
                        "--grep=^Revert", "--format=%H%x1f%ad%x1f%s%x1e", "--date=short"],
                       capture_output=True, text=True, timeout=120, env=ENV).stdout
    out = {}
    for reg in o.split("\x1e"):
        p = reg.strip().split("\x1f")
        if len(p) != 3:
            continue
        sha, fecha, s = p
        resto = re.sub(r"\s*\(#\d+\)\s*$", "", s)
        nums = [int(n) for n in re.findall(r"#(\d+)", resto)]
        q = re.match(r'(?i)revert\s+"(.+)"\s*$', resto)
        if not nums and q:
            orig = subprocess.run(["git", "-C", str(clon), "log", ref, "-F", f"--grep={q[1]}", "--format=%s", "-n", "20"],
                                  capture_output=True, text=True, timeout=120, env=ENV).stdout.splitlines()
            nums =[int(re.search(r"#(\d+)", t)[1]) for t in orig if not t.lower().startswith("revert")
                    and re.search(r"\(#\d+\)\s*$|Merge pull request #\d+", t)][:1]
        for n in nums:
            if n in nuestros and (n not in out or fecha < out[n][1]):
                out[n] = (n, fecha, sha[:9], s[:100])
    return sorted(out.values(), key=lambda x: x[1])


def cargar():
    """Todos los eventos de produccion.jsonl (los del período se filtran después)."""
    todos, f = [], ST / "produccion.jsonl"
    if f.exists():
        for l in f.read_text().splitlines():
            try:
                todos.append(json.loads(l))
            except Exception:
                continue
    return todos


desde = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
hasta = sys.argv[2] if len(sys.argv) > 2 else time.strftime("%Y-%m-%d")
todos = cargar()
evs = [e for e in todos if desde <= (e.get("fecha") or "")[:10] <= hasta]
for e in evs:   # merge-auto anotaba tipo='conversations#2066' en vez de 'issue' (k.split(':') no corta claves sin ':')
    if re.fullmatch(r"[\w-]+#\d+", e.get("tipo") or ""):
        e["tipo"] = "issue"
prod = [e for e in evs if e["evento"] == "produccion"]
fallos = [e for e in evs if e["evento"] == "deploy_fallo"]
# 21-oct: los req_finalizado con '#' en la clave son issues sueltas (75 de 107), no requerimientos de varias partes
reqs = [e for e in evs if e["evento"] == "req_finalizado" and "#" not in (e.get("spec") or "")]
hallazgos = [e for e in evs if e["evento"] == "hallazgo"]
verifs = [e for e in evs if e["evento"] == "verificado"]
issues = sorted({i for e in prod for i in e.get("issues") or []})
ultima_verif = {}   # pr -> último evento verificado (de todo el registro: la verificación puede caer después del período)
for e in todos:
    if e.get("evento") == "verificado" and e.get("pr"):
        ultima_verif[e["pr"]] = e
# GitHub: una consulta por repo con las issues de las salidas, sus PRs y los PRs que esperan a una persona
try:
    est_ma = json.loads((ST / "merge-auto.json").read_text())
except Exception:
    est_ma = {}
humanos = [v for v in est_ma.values() if v.get("estado") == "humano" and v.get("pr")]
pr_num = lambda u: (re.search(r"github\.com/[^/]+/([^/]+)/pull/(\d+)", u or "") or [None, None, None])
pedir = collections.defaultdict(lambda: (set(), set()))
for i in issues:
    r, _, n = i.partition("#")
    if n.isdigit():
        pedir[r][0].add(int(n))
for u in [e["pr"] for e in prod] + [v["pr"] for v in humanos]:
    m = pr_num(u)
    if m[1]:
        pedir[m[1]][1].add(int(m[2]))
gh_iss, gh_pr = {}, {}
for r, (ni, np_) in pedir.items():
    a, b = estado_github(r, ni, np_)
    gh_iss.update({f"{r}#{n}": v for n, v in a.items()})
    gh_pr.update({f"https://github.com/{ORG}/{r}/pull/{n}": v for n, v in b.items()})
clase = {i: clasificar_issue(gh_iss.get(i)) for i in issues}
# reverts de PRs nuestros (de cualquier fecha) hechos en el período: una issue cuyo único arreglo se revirtió no está resuelta
nuestros = collections.defaultdict(set)
for e in todos:
    m = pr_num(e.get("pr"))
    if e.get("evento") in ("produccion", "deploy_fallo") and m[1]:
        nuestros[m[1]].add(int(m[2]))
rev = [(r, x) for r in sorted(nuestros) for x in reverts(r, desde, hasta, nuestros[r])] if prod else []
revertidos = {f"https://github.com/{ORG}/{r}/pull/{x[0]}" for r, x in rev}
for i in issues:
    suyos = [e["pr"] for e in prod if i in (e.get("issues") or [])]
    if suyos and all(u in revertidos for u in suyos):
        clase[i] = ("parcial", (clase[i][1] + "; " if clase[i][0] != "resuelta" else "") + "su PR se revirtió")
resueltas = [i for i in issues if clase[i][0] == "resuelta"]
parciales = [i for i in issues if clase[i][0] != "resuelta"]
NOMBRE = {"issue": "Issues", "roadmap": "Roadmap", "reunion": "Reuniones", "feedback": "Feedback de usuarios", "pedido": "Pedidos",
          "mejora": "Mejoras del desarrollo", "sentry": "Sentry: errores y costo", "req": "Pedidos de Juan", "otro": "Otros"}
L = [f"# Informe de Fischer · {desde} a {hasta}", "",
     f"**{len(prod)} cambios en producción** · **{len(resueltas)} issues resueltos**"
     + (f" · {len(parciales)} issues avanzadas sin terminar" if parciales else "") + f" · **{len(reqs)} requerimientos terminados**"
     + (f" · {len(fallos)} deploys con problemas" if fallos else "")
     + (f" · {len(hallazgos)} hallazgos de vigilancia" if hallazgos else ""), ""]
por_tipo = collections.Counter(e.get("tipo") or "otro" for e in prod)
por_repo = collections.Counter(e["repo"] for e in prod)
if prod:
    L += ["| Tipo | Cambios |", "|---|---|"] + [f"| {NOMBRE.get(t, t)} | {n} |" for t, n in por_tipo.most_common()] + [""]
    L += ["Por repo: " + ", ".join(f"{r} {n}" for r, n in por_repo.most_common()), ""]
if reqs:
    L += ["## Requerimientos terminados", ""] + [f"- {e['fecha'][:10]} · {e['titulo']} ({e['partes']} parte(s))" for e in reqs] + [""]
if resueltas:
    L += ["## Issues resueltos (CLOSED/COMPLETED y sin casillas abiertas)", "", ", ".join(resueltas), ""]
if parciales:
    prs_de = collections.defaultdict(list)
    for e in prod:
        for i in e.get("issues") or []:
            prs_de[i].append("#" + e["pr"].rsplit("/", 1)[-1])
    L += ["## PR en producción que avanzan una issue (parcial)", ""] + [
        f"- {i} · {clase[i][1]} · PR {', '.join(prs_de[i])}" for i in parciales] + [""]
if prod:
    L += ["## Salidas a producción", "", "| Fecha | Repo | Qué | PR | Riesgo | Verificado en prod |", "|---|---|---|---|---|---|"]
    for e in sorted(prod, key=lambda e: e["ts"]):
        v = ultima_verif.get(e["pr"])
        L.append(f"| {e['fecha']} | {e['repo']} | {e['titulo'][:90].replace('|', '/')} | {e['pr']} | {e.get('nivel') or '-'} | "
                 f"{VERIF.get(v['resultado'], v['resultado']) if v else '-'} |")
    L.append("")
# Salud del proceso (21-oct, auditoría de Horacio): lo que dice si el proceso de calidad se cumplió en lo que salió
if prod:
    S = []
    con_datos = [e for e in prod if e["pr"] in gh_pr]
    front = [e for e in con_datos if toca_front([n["path"] for n in ((gh_pr[e["pr"]].get("files") or {}).get("nodes") or [])])]
    qa = {e["pr"]: estado_qa(gh_pr[e["pr"]].get("body"), e.get("tarjeta")) for e in front}
    rojos = [e for e in front if qa[e["pr"]] == "rojo"]
    sin_qa = [e for e in front if qa[e["pr"]] == "sin_qa"]
    corto = lambda es: ", ".join(f"{e['repo']}#{e['pr'].rsplit('/', 1)[-1]}" for e in es[:15]) + (" …" if len(es) > 15 else "")
    if front:
        S.append(f"- **QA de front**: {100 * (len(rojos) + len(sin_qa)) / len(front):.0f} % de las {len(front)} salidas que tocan front "
                 f"salieron con el QA en rojo ({len(rojos)}) o sin QA ({len(sin_qa)}: 0/0 pasos, no corrió o el PR no tiene QA)"
                 + (f" · {sum(1 for v in qa.values() if v == 'sin_ui')} con «nada visible» según el agente" if 'sin_ui' in qa.values() else "")
                 + (f". En rojo: {corto(rojos)}" if rojos else "") + (f". Sin QA: {corto(sin_qa)}" if sin_qa else ""))
    de_issue = [e for e in con_datos if re.match(r"^\[[\w-]+#\d+\]", e.get("titulo") or "")]
    f2p = {e["pr"]: estado_f2p(gh_pr[e["pr"]].get("body")) for e in de_issue}
    aplica = [e for e in de_issue if f2p[e["pr"]] != "no_aplica"]
    no_dem = [e for e in aplica if f2p[e["pr"]] in ("no", "sin_dato")]
    if aplica:
        S.append(f"- **Fail-to-pass**: {100 * len(no_dem) / len(aplica):.0f} % de las {len(aplica)} salidas de issues no demuestran el "
                 f"bug ({sum(1 for e in aplica if f2p[e['pr']] == 'no')} con «Fail-to-pass: NO», "
                 f"{sum(1 for e in aplica if f2p[e['pr']] == 'sin_dato')} sin la línea en el PR)" + (f": {corto(no_dem)}" if no_dem else ""))
    S.append(f"- **Reverts de PRs nuestros en el período**: {len(rev)}" + "".join(
        f"\n  - {r}#{n} revertido el {fe} ({sha} «{t}»)" for r, (n, fe, sha, t) in rev))
    reab = [i for i in issues if any(
        (n.get("createdAt") or "") > min(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e["ts"])) for e in prod if i in (e.get("issues") or []))
        for n in (((gh_iss.get(i) or {}).get("timelineItems") or {}).get("nodes") or []))]
    S.append(f"- **Issues cerradas por nosotros que se reabrieron**: {len(reab)}" + (f" ({', '.join(reab)})" if reab else ""))
    con_casillas = [i for i in issues if clase[i][0] != "resuelta" and (gh_iss.get(i) or {}).get("state") == "CLOSED" and "casilla" in clase[i][1]]
    if con_casillas:
        S.append(f"- **Cerradas con casillas abiertas**: " + ", ".join(f"{i} ({clase[i][1].split(' con ')[-1]})" for i in con_casillas))
    viejos = [v for v in humanos if (gh_pr.get(v["pr"]) or {}).get("state") == "OPEN"
              and time.time() - time.mktime(time.strptime(gh_pr[v["pr"]]["createdAt"][:19], "%Y-%m-%dT%H:%M:%S")) + time.timezone > 48 * 3600]
    cerrados = [v for v in humanos if (gh_pr.get(v["pr"]) or {}).get("state") in ("MERGED", "CLOSED")]
    S.append(f"- **PRs en «humano» abiertos hace más de 48 h**: {len(viejos)}" + "".join(
        f"\n  - {v['pr']} · {v.get('titulo', '')[:80]}" for v in viejos[:20])
        + (f"\n  - además {len(cerrados)} en «humano» con el PR ya mergeado o cerrado (estado viejo en merge-auto.json)" if cerrados else ""))
    cv = collections.Counter(VERIF.get(e.get("resultado"), e.get("resultado")) for e in verifs)
    S.append(f"- **Verificaciones en producción**: {len(verifs)} (" + ", ".join(f"{k} {n}" for k, n in cv.most_common()) + ")" if verifs
             else "- **Verificaciones en producción**: ninguna en el período")
    bajadas = [e for e in verifs if e.get("bajada_lib")]
    if bajadas:
        S.append("- **Bajadas de versión de la librería** (verificar-prod): " + "; ".join(
            f"{e['pr']}: {', '.join(e['bajada_lib'])}" for e in bajadas))
    if SIN_GH or not gh_pr:
        S.append("- _Sin datos de GitHub (INFORME_SIN_GITHUB=1 o gh falló): QA, fail-to-pass, reaperturas y PRs viejos no se midieron._")
    L += ["## Salud del proceso", ""] + S + [""]
if hallazgos:
    L += ["## Hallazgos de vigilancia (Centinela / Sentry)", ""]
    for e in sorted(hallazgos, key=lambda e: e["ts"]):
        L.append(f"- {e['fecha']} · **{e['titulo']}** ({e.get('fuente', '-')}): {e.get('detalle', '')}"
                 + (f" **Acción:** {e['accion']}" if e.get("accion") else "") + (f" **Impacto:** {e['impacto']}" if e.get("impacto") else ""))
    L.append("")
# disponibilidad medida por el vigía de producción (cada minuto)
try:
    dias = json.loads((ST / "vigia-prod-dias.json").read_text())
    tot = collections.defaultdict(lambda: [0, 0, 0])
    for dia, objs in dias.items():
        if desde <= dia <= hasta:
            for n, c in objs.items():
                tot[n][0] += c["ok"]; tot[n][1] += c["total"]; tot[n][2] += c.get("caido_s", 0)
    if tot:
        malos = {n: v for n, v in tot.items() if v[0] < v[1]}
        L += ["## Disponibilidad de producción (vigía, cada minuto)", "",
              f"{len(tot)} partes vigiladas · {len(tot) - len(malos)} sin fallas en el período"]
        if malos:
            L += ["", "| Parte | Disponible | Caída total |", "|---|---|---|"] + [
                f"| {n} | {100 * v[0] / v[1]:.2f} % | {v[2] // 60} min |" for n, v in sorted(malos.items(), key=lambda x: x[1][0] / x[1][1])]
        L.append("")
except FileNotFoundError:
    pass
if fallos:
    L += ["## Deploys con problemas", ""] + [f"- {e['fecha']} · {e['repo']} · {e['titulo'][:90]} · {e['pr']}: {e['deploy'][:160]}" for e in fallos] + [""]
# pendientes de una persona y estado de la cola
try:
    est = json.loads((ST / "merge-auto.json").read_text())
    hum = [v for v in est.values() if v.get("estado") == "humano"]
    if hum:
        L += ["## Esperan a una persona (crítico o el segundo revisor pidió cambios)", ""] + [f"- {v.get('titulo', '')[:100]} · {v.get('pr')}" for v in hum] + [""]
except Exception:
    pass
try:
    d = json.loads(subprocess.run(["hermes", "kanban", "list", "--json"], capture_output=True, text=True).stdout)
    d = d.get("tasks", d) if isinstance(d, dict) else d
    c = collections.Counter(t.get("status") for t in d)
    L += ["## Cola ahora", "", f"En curso {c.get('running', 0)} · en cola {c.get('ready', 0)} · bloqueadas {c.get('blocked', 0)} · terminadas en total {c.get('done', 0)}", ""]
except Exception:
    pass
md = "\n".join(L)
out = Path(os.environ.get("INFORME_DIR") or HOME / "pipeline" / "informes")
out.mkdir(parents=True, exist_ok=True)
(out / f"informe-{desde}_{hasta}.md").write_text(md)
print(md)
