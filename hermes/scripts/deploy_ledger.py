"""Registro de deploys (deploy ledger, mapa de agentes) y cola de merges.

Cada deploy terminado de los repos de Funnelchat queda en ~/pipeline/state/deploy-ledger.jsonl:
  {repo, run_id, workflow, ref, sha, ambiente, conclusion, inicio, fin, migraciones, archivos, prev_sha}
Lo lee el Centinela para correlacionar errores con deploys. `en_curso(repo)` es la cola de merges: nadie mergea en un repo
mientras hay un deploy suyo corriendo (así no se repite el choque de TOOL_REGISTRY entre Nova y el MCP).
Solo lectura de GitHub (gh run list / gh api).
17-nov (plan v3 §4.2, objeción C17): también el monorepo Funnelchat20/Funnelchat. Sus workflows se llaman «<app> · <nombre>»
(los genera tools/monorepo/workflows.py): cada corrida se registra con repo «Funnelchat:<app>», y
en_curso("Funnelchat", prefijo="<app> · ") (o en_curso("Funnelchat:<app>")) mira solo los deploys de esa app.
"""
import json, os, pwd, re, subprocess
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
LEDGER = HOME / "pipeline" / "state" / "deploy-ledger.jsonl"
REPOS = ("nova", "conversations", "accounts", "communities", "super-agents", "Funnelchat")
MONO, MONO_SEP = "Funnelchat", " · "   # 17-nov (plan v3 §4.2): el monorepo y el separador «<app> · <workflow>»
MONO_LIMITE = 50   # el monorepo corre los CI de todas las apps: con 15 corridas, un deploy largo podía quedar fuera de la vista
# 17-nov (plan v3 §2.3 e, objeción S3): patrón único de migraciones (ve alembic_postgres/versions de super-agents)
MIGRACION_RE = re.compile(r"(^|/)(database/migrations|alembic[^/]*/versions|migrations)/")
DEPLOY_RE = re.compile(r"(?i)\bdeploy\b|release|vapor|\becs\b|build & push")
CORRIENDO = {"queued", "in_progress", "waiting", "pending", "requested"}
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}


def _gh(*a):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=120)
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else []


def corridas(repo, limite=30):
    rs = _gh("run", "list", "-R", f"Funnelchat20/{repo}", "--limit", str(limite), "--json",
             "databaseId,name,event,headBranch,headSha,status,conclusion,createdAt,updatedAt")
    return [r for r in rs if DEPLOY_RE.search(r["name"]) and r["event"] in ("push", "workflow_dispatch", "workflow_run", "release")]


def clave(repo, run):
    """Repo con el que se registra una corrida: en el monorepo, «Funnelchat:<app>» por el prefijo del nombre del workflow
    antes de « · » (sin prefijo, «Funnelchat»); en los demás, el repo."""
    nombre = run.get("name") or ""
    if repo == MONO and MONO_SEP in nombre:
        return f"{MONO}:{nombre.split(MONO_SEP, 1)[0].strip()}"
    return repo


def en_curso(repo, prefijo=None):
    """Deploys corriendo ahora en ese repo (lista vacía = se puede mergear).
    17-nov (plan v3 §4.2): con `prefijo`, solo los workflows cuyo nombre empieza así (en el monorepo, "<app> · ").
    "Funnelchat:<app>" equivale a ("Funnelchat", prefijo="<app> · "). en_curso("Funnelchat") sin prefijo cuenta cualquier
    deploy del monorepo (conservador: así lo usa hoy pedidos-watch). Los llamadores de siempre (repo solo) no cambian."""
    if ":" in repo:
        repo, app = repo.split(":", 1)
        prefijo = prefijo or f"{app}{MONO_SEP}"
    return [f"{r['name']} ({r['headBranch']})" for r in corridas(repo, MONO_LIMITE if repo == MONO else 15)
            if r["status"] in CORRIENDO and (prefijo is None or (r.get("name") or "").startswith(prefijo))]


def _ambiente(repo, run, app=None):
    try:
        jobs = _gh("run", "view", str(run["databaseId"]), "-R", f"Funnelchat20/{repo}", "--json", "jobs")
        nombres = " ".join(j["name"] for j in (jobs or {}).get("jobs", [])).lower()
    except Exception:
        nombres = ""
    if "staging" in nombres:
        return "staging"
    if "production" in nombres or "produccion" in nombres or "prod" in nombres.split():
        return "produccion"
    if (app or repo) == "nova" or re.match(r"^v\d+\.\d+", run["headBranch"] or ""):
        return "produccion"
    return "staging?"   # deploy desde una rama: casi siempre staging


def leer():
    if not LEDGER.exists():
        return []
    return [json.loads(l) for l in LEDGER.read_text().splitlines() if l.strip()]


def _diff(repo, prev, sha, rutas=()):
    """(migraciones, cuántos archivos) entre dos deploys. 17-nov (plan v3 §4.2): en el monorepo, en ~/repos/ro/Funnelchat y
    solo bajo `rutas` (la carpeta de la app; git corre en la raíz del worktree, así que las rutas salen desde la raíz)."""
    clon = HOME / "repos" / "ro" / repo
    if not prev or not clon.exists():
        return [], 0
    subprocess.run(["git", "-C", str(clon), "fetch", "-q", "--tags", "origin"], capture_output=True)
    out = subprocess.run(["git", "-C", str(clon), "diff", "--name-only", f"{prev}..{sha}",
                          *(["--", *rutas] if rutas else [])], capture_output=True, text=True).stdout
    archivos = out.split()
    return [f for f in archivos if MIGRACION_RE.search(f)], len(archivos)


def actualizar():
    """Agrega al registro los deploys terminados que todavía no están. Devuelve los nuevos."""
    vistos = {(e["repo"], e["run_id"]) for e in leer()}
    nuevos = []
    for repo in REPOS:
        for r in sorted(corridas(repo), key=lambda r: r["createdAt"]):
            k = clave(repo, r)   # 17-nov (plan v3 §4.2): «Funnelchat:<app>» en el monorepo; el repo en los demás
            if r["status"] != "completed" or r["conclusion"] in ("skipped", "cancelled") or (k, r["databaseId"]) in vistos:
                continue
            app = k.split(":", 1)[1] if ":" in k else None
            amb = _ambiente(repo, r, app)
            prev = next((e["sha"] for e in reversed(leer() + nuevos)
                         if e["repo"] == k and e["ambiente"] == amb and e["conclusion"] == "success"), None)
            migs, n = _diff(repo, prev, r["headSha"], (f"apps/{app}", f"packages/{app}") if app else ())
            e = {"repo": k, "run_id": r["databaseId"], "workflow": r["name"], "ref": r["headBranch"], "sha": r["headSha"],
                 "ambiente": amb, "conclusion": r["conclusion"], "inicio": r["createdAt"], "fin": r["updatedAt"],
                 "prev_sha": prev, "archivos": n, "migraciones": migs}
            nuevos.append(e)
            with LEDGER.open("a") as fh:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    return nuevos
