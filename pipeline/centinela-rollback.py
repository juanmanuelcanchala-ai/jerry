#!/usr/bin/env python3
"""Centinela: rollback automático de producción (28-nov; Juan: «termina de completar … el centinela»).

El mapa de agentes dice que el Centinela «vigila Sentry, alarmas y QA sintético; según la política hace rollback o apaga el
flag». Hasta el 27-nov solo proponía (centinela.py, en #infra). Esto hace la parte que faltaba, con la política explícita de
~/pipeline/rollback-policy.yml (umbrales, apps, métodos, cómo se mapea cada señal a la parte de la app):

1. Deploys a producción del monorepo (gh run list + state/deploy-ledger.jsonl), por app.
2. Señales de regresión del deploy más nuevo de cada app, dentro de `ventana_min` desde que terminó:
   - Sentry: issue NUEVO (lifetime.firstSeen después del inicio del deploy) en un proyecto de la app, con min_eventos o
     min_usuarios, que sigue apareciendo y con frames propios en archivos que cambió ese deploy en esa parte (nunca chunks,
     console.error 4xx, warnings, ruido conocido, un proyecto que recién volvió a reportar ni la gracia tras un corte de cuota);
   - vigía (vigia-prod.json): una parte de la app caída desde después del deploy, si no cayeron varias apps a la vez;
   - alarma P1 de un servicio de la app (centinela-alarmas.json) que entró en ALARM después del deploy;
   - QA en producción: qa-postdeploy.py (state/qa-postdeploy.jsonl) dio «falla» con «rompe_prod» a un PR que salió en ese
     deploy; o una línea de QA sintético en state/incidentes.jsonl con «regresion»: true (contrato en la política).
3. Lo impiden: causa externa (externos.py; no se avisa, ya lo cuenta centinela.py), migraciones entre el sha anterior y el
   nuevo (en la app o en packages/), un deploy encima, más de `edad_max_min`, un deploy que ya es un rollback, la app ya
   frenada por otro rollback o un rollback de esa app hace menos de `una_por_app_h` (nunca en cadena), un método sin forma
   segura. Entonces no se toca y Juan recibe «Me bloquea: …» con la evidencia, una vez por deploy. Con un deploy de la
   misma app en curso se espera a la próxima vuelta.
4. Rollback: por cada parte que salió en ese deploy, el sha de su deploy anterior en producción; tag rollback-<app>-<run>-<sha7>
   en ese sha y `gh workflow run <app>-deploy.yml --ref <tag>` con esas partes (whalinks: su input «ref»; nova, pay y ads, que
   solo despliegan desde main: PR de revert por el camino rápido). ANTES de disparar, state/rollback-frenos/<app>.json:
   pasada-prs.py no mergea esa app (main sigue trayendo el cambio) salvo los PRs «permitidos» (el arreglo o el revert).
   Encargo de corrección hacia adelante si el PR culpable es de Jerry. Aviso a Juan con la evidencia, y otro cuando el deploy
   del rollback termina («Me bloquea» si falla).
5. Frenos: el PR del arreglo (ENTREGA.json «arreglo_rollback» del encargo, la rama agent/arreglo-rollback-<app>-<run> o un PR
   con «Corrige hacia adelante #N» de un PR culpable, que es lo que abre la corrección de qa-postdeploy.py) pasa a «permitidos»; cuando un deploy en verde de esa app ya lo trae, el freno se levanta y Juan recibe una línea.

Estado: state/centinela-rollback.json (por deploy, una decisión final como mucho). Interruptores: state/centinela-rollback-off
(no corre) y state/rollback-auto-off (detecta y avisa a Juan, NO ejecuta). Lo corre el timer jerry-centinela-rollback.
`--seco`: dice qué haría ahora, sin escribir estado, tags, deploys, encargos ni avisos.
`--backtest --desde AAAA-MM-DD [--hasta AAAA-MM-DD]`: repite la política sobre esos deploys con los datos de entonces (Sentry,
log del vigía, historial de alarmas de CloudWatch); no escribe nada. `--json <archivo>` guarda el detalle.
"""
import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

HOME = Path.home()
PIPE = HOME / "pipeline"
STATE = PIPE / "state"
SCRIPTS = HOME / ".hermes" / "scripts"
POLITICA_F = PIPE / "rollback-policy.yml"
EST_F = STATE / "centinela-rollback.json"
FRENOS = STATE / "rollback-frenos"
OFF = STATE / "centinela-rollback-off"
AUTO_OFF = STATE / "rollback-auto-off"
LEDGER = STATE / "deploy-ledger.jsonl"
INCIDENTES = STATE / "incidentes.jsonl"
QA_POST_F = STATE / "qa-postdeploy.jsonl"   # resultados de qa-postdeploy.py (28-nov)
PASADA = STATE / "pasada-prs.json"
VIGIA_F = STATE / "vigia-prod.json"
ALARMAS_F = STATE / "centinela-alarmas.json"
CENTINELA_F = STATE / "centinela.json"
RUIDO_F = HOME / ".hermes" / "state" / "sentry_ruido_conocido.json"
VIGIA_LOG = PIPE / "logs" / "vigia-prod.log"
ENCARGOS = HOME / "encargos"
CLON_RO = HOME / "repos" / "ro" / "Funnelchat"   # lectura (diffs, workflows viejos)
CLON = HOME / "repos" / "Funnelchat"            # el de los encargos (worktree del PR de revert)
WT = HOME / "repos" / "Funnelchat-wt"
REPO = "Funnelchat20/Funnelchat"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}

AUTORES = {"jerry-funnelchat", "juanmanuelcanchala-ai"}   # como pasada-prs.py
TAG_PREFIJO = "rollback-"
RAMA_ARREGLO = "agent/arreglo-rollback-"
RAMA_REVERT = "agent/rollback-"
MIGRACION_RE = re.compile(r"(^|/)(database/migrations|migrations|alembic[^/]*/versions)/")
PR_RE = re.compile(r"\(#(\d+)\)\s*$")
CORRIGE_RE = re.compile(r"(?i)corrige hacia adelante\s+#(\d+)")   # cuerpo del PR de corrección de qa-postdeploy.py
CHUNK = re.compile(r"Failed to fetch dynamically imported module|Importing a module script failed|"
                   r"error loading dynamically imported module|stale-chunk-reload|ChunkLoadError|Loading chunk \d+ failed", re.I)
RE_5XX = re.compile(r"status code 5\d\d|\bHTTP 5\d\d\b", re.I)          # el front recibe un 5xx de la API
RE_4XX = re.compile(r"status code 4\d\d|\bHTTP 4\d\d\b", re.I)          # una respuesta 4xx no es una rotura
FRONTS = {"conversations", "chat", "dashboard", "accounts", "login", "backoffice", "communities", "ai-agent-frontend"}
REANUDADO_H, GRACIA_CUOTA_H = 48, 6       # como centinela.py
VIGIA_FRESCO_S = 300
METODOS = ("sha", "input_ref", "revert", "ninguno")
FINALES = ("rollback", "juan")
DEFECTOS = {"modo": "auto", "ventana_min": 60, "edad_max_min": 120, "una_por_app_h": 24, "seguir_rollback_min": 30,
            "culpable_ajeno": "juan",
            "sentry": {"min_eventos": 20, "min_usuarios": 5, "exigir_frames": True, "sigue_min": 15,
                       "manejado_min_usuarios": 5, "niveles": ["error", "fatal"],
                       "rafaga_5xx": {"min_issues": 5, "min_eventos": 50, "ventana_min": 30}},
            "vigia": {"min_caido_min": 3, "max_apps_a_la_vez": 2},
            "alarmas": {"severidades": ["P1"]},
            "qa": {"fuentes": ["qa", "qa-postdeploy", "qa-sintetico", "qa-prod"], "ventana_min": 90},
            "flags": {"metodo": "ninguno", "por_app": {}}}

SECO = False
SALIDA = []   # lo que se dice en la corrida (log del timer)


def log(m):
    SALIDA.append(m)
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if SECO else "") + m, flush=True)


# ---------------------------------------------------------------- utilidades

def ts(v):
    if v in (None, ""):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def hhmm(t):
    return time.strftime("%d/%m %H:%M", time.gmtime(t)) + " UTC"


def leer(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def escribir(p, datos):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_suffix(p.suffix + ".tmp")
    t.write_text(json.dumps(datos, ensure_ascii=False, indent=1))
    t.replace(p)


def gh(*a, timeout=90):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(a[:3])}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def gh_json(*a, timeout=90):
    return json.loads(gh(*a, timeout=timeout) or "null")


def git(*a, clon=None, timeout=180, check=True):
    r = subprocess.run(["git", "-C", str(clon or CLON_RO), *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(a[:2])}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout if not check else r.stdout


def _sentry():
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import sentry_ro
    return sentry_ro


def _externos():
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import externos
    return externos


# ---------------------------------------------------------------- política

def _mezclar(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = _mezclar(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def cargar_politica(f=None):
    """La política con sus valores por defecto. Falla (ValueError) si algo no tiene sentido: mejor no correr que correr mal."""
    pol = _mezclar(DEFECTOS, yaml.safe_load(Path(f or POLITICA_F).read_text()) or {})
    if pol["modo"] not in ("auto", "propone"):
        raise ValueError(f"modo «{pol['modo']}»: tiene que ser auto o propone")
    for k in ("ventana_min", "edad_max_min", "una_por_app_h", "seguir_rollback_min"):
        if not isinstance(pol[k], (int, float)) or pol[k] <= 0:
            raise ValueError(f"{k} tiene que ser un número positivo")
    for app, c in (pol.get("apps") or {}).items():
        if c.get("metodo") not in METODOS:
            raise ValueError(f"{app}: metodo «{c.get('metodo')}» (opciones: {', '.join(METODOS)})")
        c.setdefault("partes", {})
        for clave in ("sentry", "vigia", "alarmas"):
            c[clave] = c.get(clave) or {}
            for nombre, parte in c[clave].items():
                if parte not in c["partes"] and c["metodo"] != "ninguno":
                    raise ValueError(f"{app}: {clave}.{nombre} apunta a la parte «{parte}», que no existe")
        for p, pc in c["partes"].items():
            if not pc.get("rutas") or not pc.get("jobs"):
                raise ValueError(f"{app}.{p}: faltan rutas o jobs")
    return pol


def app_de_nombre(nombre, pol):
    """«conversations · Deploy» → conversations, si es el workflow de deploy de esa app en la política."""
    app = str(nombre or "").split(" · ", 1)[0].strip()
    c = (pol.get("apps") or {}).get(app)
    if not c:
        return None
    wf = c.get("workflow") or ""
    nombres = c.get("nombres_workflow") or ([f"{app} · Deploy"] if wf.endswith("-deploy.yml") else [])
    if app == "nova":
        nombres = nombres or ["nova · Build & Push image (GHCR)"]
    return app if (not nombres or str(nombre).strip() in nombres) else None


def _coincide(patron, nombre):
    return bool(re.search(patron, nombre)) if patron.startswith("^") else nombre.startswith(patron)


# ---------------------------------------------------------------- deploys

def leer_ledger():
    try:
        return [json.loads(l) for l in LEDGER.read_text().splitlines() if l.strip()]
    except FileNotFoundError:
        return []


def deploy_de_ledger(e):
    return {"app": e["repo"].split(":", 1)[1], "run_id": int(e["run_id"]), "sha": e.get("sha"), "ref": e.get("ref") or "",
            "inicio": ts(e.get("inicio")), "fin": ts(e.get("fin")), "conclusion": e.get("conclusion"),
            "ambiente": e.get("ambiente"), "fuente": "ledger"}


def deploy_de_run(r, app):
    fin = ts(r.get("updatedAt")) if str(r.get("status")) == "completed" else 0
    return {"app": app, "run_id": int(r["databaseId"]), "sha": r.get("headSha"), "ref": r.get("headBranch") or "",
            "inicio": ts(r.get("createdAt")), "fin": fin, "conclusion": r.get("conclusion"), "status": r.get("status"),
            "event": r.get("event"), "url": r.get("url"), "fuente": "gh"}


def historial(pol, runs, ledger, fallidos=None):
    """({app: [deploys completados en verde, del más viejo al más nuevo]}, {app: [corridas en curso]}). Si se pasa
    `fallidos` (dict), ahí quedan los deploys que terminaron en rojo (uno encima también impide volver atrás)."""
    hist, curso, vistos = {}, {}, set()
    for e in ledger:
        if not str(e.get("repo", "")).startswith("Funnelchat:"):
            continue
        d = deploy_de_ledger(e)
        if d["app"] not in (pol.get("apps") or {}) or d["ambiente"] != "produccion":
            continue
        vistos.add(d["run_id"])
        if e.get("conclusion") == "success":
            hist.setdefault(d["app"], []).append(d)
        elif fallidos is not None:
            fallidos.setdefault(d["app"], []).append(d)
    for r in runs or []:
        app = app_de_nombre(r.get("name"), pol)
        if not app:
            continue
        d = deploy_de_run(r, app)
        if str(r.get("status")) != "completed":
            curso.setdefault(app, []).append(d)
        elif r.get("conclusion") == "success" and d["run_id"] not in vistos:
            d["sin_confirmar"] = True   # no está en el ledger todavía: hay que mirar si fue a producción (jobs)
            hist.setdefault(app, []).append(d)
            vistos.add(d["run_id"])
        elif r.get("conclusion") == "failure" and d["run_id"] not in vistos and fallidos is not None:
            d["sin_confirmar"] = True
            fallidos.setdefault(app, []).append(d)
            vistos.add(d["run_id"])
    for app in hist:
        hist[app].sort(key=lambda d: (d["inicio"], d["run_id"]))
    return hist, curso


def info_run(st, pol, d):
    """{"partes": [...], "prod": bool} de una corrida (jobs en verde), con caché en el estado."""
    cache = st.setdefault("runs", {})
    k = str(d["run_id"])
    if k in cache:
        return cache[k]
    c = pol["apps"][d["app"]]
    jobs = (gh_json("run", "view", k, "-R", REPO, "--json", "jobs") or {}).get("jobs") or []
    ok = [str(j.get("name") or "") for j in jobs if j.get("conclusion") == "success"]
    partes = [p for p, pc in c["partes"].items() if any(_coincide(rx, n) for rx in pc["jobs"] for n in ok)]
    if c.get("entorno_github"):
        prod = deployment_en(c["entorno_github"], d["sha"], d["inicio"], d["fin"] or time.time())
    elif c.get("job_prod"):
        prod = any(_coincide(rx, n) for rx in c["job_prod"] for n in ok)
    else:
        prod = d.get("ambiente") == "produccion"
    cache[k] = {"partes": partes, "prod": bool(prod), "at": int(time.time())}
    return cache[k]


def deployment_en(entorno, sha, desde, hasta):
    """¿GitHub registró un deployment a `entorno` de ese sha mientras corría el workflow? (super-agents: sus jobs no dicen
    el ambiente)."""
    try:
        ds = gh_json("api", f"repos/{REPO}/deployments?environment={entorno}&sha={sha}&per_page=20") or []
    except Exception:
        return False
    return any(desde - 120 <= ts(x.get("created_at")) <= hasta + 600 for x in ds)


def es_prod(st, pol, d):
    c = pol["apps"][d["app"]]
    if d.get("sin_confirmar") or c.get("entorno_github"):
        return info_run(st, pol, d)["prod"]
    return d.get("ambiente") == "produccion"


def cadena_de(D, hist_app, ahora):
    """D y los deploys seguidos del MISMO sha (re-corridas, o las partes en corridas separadas): cuentan como uno solo.
    23-nov: v1.20.108 salió en dos corridas (17:04 y 17:09); la segunda no es «un deploy encima» de la primera."""
    lst = sorted({h["run_id"]: h for h in [*(h for h in hist_app if h["inicio"] <= ahora), D]}.values(),
                 key=lambda h: (h["inicio"], h["run_id"]))
    i = next(k for k, h in enumerate(lst) if h["run_id"] == D["run_id"])
    a, b = i, i
    while a > 0 and lst[a - 1].get("sha") == D.get("sha"):
        a -= 1
    while b + 1 < len(lst) and lst[b + 1].get("sha") == D.get("sha"):
        b += 1
    return lst[a:b + 1]


def anteriores(st, pol, D, hist_app, cadena=None):
    """(partes que sacó D —o su cadena del mismo sha—, {parte: deploy anterior en producción, de OTRO sha, que sacó esa
    parte})."""
    cadena = cadena or [D]
    partes = []
    for x in cadena:
        try:
            pp = info_run(st, pol, x)["partes"] if x["run_id"] == D["run_id"] or es_prod(st, pol, x) else []
        except Exception:
            pp = []
        partes += [p for p in pp if p not in partes]
    out = {}
    ids = {x["run_id"] for x in cadena}
    previos = [h for h in hist_app if h["inicio"] < cadena[0]["inicio"] and h["run_id"] not in ids
               and h.get("sha") != D.get("sha")][-40:]
    for prev in reversed(previos):
        if len(out) == len(partes):
            break
        try:
            if not es_prod(st, pol, prev):
                continue
            pp = info_run(st, pol, prev)["partes"]
        except Exception:
            continue
        for p in partes:
            if p not in out and p in pp:
                out[p] = prev
    return partes, out


# ---------------------------------------------------------------- git

def asegurar(*shas):
    """Trae los commits que falten al clon de lectura (un deploy de hace 1 min todavía no está en el sync horario)."""
    faltan = [s for s in shas if s and subprocess.run(["git", "-C", str(CLON_RO), "cat-file", "-e", f"{s}^{{commit}}"],
                                                       capture_output=True, env=ENV).returncode]
    if not faltan:
        return
    for intento in range(2):
        r = subprocess.run(["git", "-C", str(CLON_RO), "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main",
                            *faltan], capture_output=True, text=True, env=ENV, timeout=240)
        if not r.returncode:
            return
        time.sleep(3)
    raise RuntimeError(f"no pude traer {', '.join(s[:9] for s in faltan)}: {(r.stderr or '').strip()[-200:]}")


def archivos_entre(a, b, rutas):
    return [f for f in git("diff", "--name-only", a, b, "--", *rutas).split("\n") if f.strip()]


def migraciones(archivos):
    return [f for f in archivos if MIGRACION_RE.search(f)]


def objetivos(pol, D, partes, prevs):
    """Qué volver a desplegar: ({sha anterior: [partes]}, {parte: archivos que cambió D}, [migraciones], [problemas])."""
    c = pol["apps"][D["app"]]
    obj, cambios, migs, problemas = {}, {}, [], []
    for p in partes:
        prev = prevs.get(p)
        if not prev:
            problemas.append(f"no encuentro el deploy anterior en producción de «{p}»")
            continue
        asegurar(prev["sha"], D["sha"])
        rutas = c["partes"][p]["rutas"]
        arch = archivos_entre(prev["sha"], D["sha"], rutas)
        cambios[p] = arch
        migs += migraciones(archivos_entre(prev["sha"], D["sha"], [f"apps/{D['app']}/", "packages/"]))
        if arch or archivos_entre(prev["sha"], D["sha"], ["packages/"]):
            obj.setdefault(prev["sha"], []).append(p)
    return obj, cambios, sorted(set(migs)), problemas


def prs_del_deploy(D, prevs, rutas):
    """[(pr, sha del commit, archivos)] de los commits que trajo D en esas rutas (squash: «… (#1234)»)."""
    out, vistos = [], set()
    for prev in {p["sha"] for p in prevs.values() if p}:
        try:
            lineas = git("log", "--format=%H%x09%s", f"{prev}..{D['sha']}", "--", *rutas).split("\n")
        except Exception:
            continue
        for l in lineas:
            if "\t" not in l:
                continue
            sha, asunto = l.split("\t", 1)
            m = PR_RE.search(asunto)
            if not m or sha in vistos:
                continue
            vistos.add(sha)
            arch = [f for f in git("show", "--name-only", "--format=", sha).split("\n") if f.strip()]
            out.append((int(m.group(1)), sha, arch))
    return out


def es_de_jerry(n):
    try:
        v = gh_json("pr", "view", str(n), "-R", REPO, "--json", "author,headRefName") or {}
    except Exception:
        return False
    rama = str(v.get("headRefName") or "")
    return ((v.get("author") or {}).get("login") in AUTORES) or rama.startswith(("agent/", "hermes/"))


# ---------------------------------------------------------------- señales

def norm_frame(p):
    p = re.sub(r"^[a-z]+:///?", "", str(p or ""))            # app:///, webpack://
    p = re.sub(r"^(\./|\.\./)+", "", p)
    p = re.sub(r"^/?(var/task|var/www/html|srv/app|usr/src/app|opt/app)/", "", p)
    return p.lstrip("/")


def ruta_de_frame(f):
    """«ruta:línea función» (sentry_ro.ultimo_evento) → ruta, o "" para las líneas «=> Excepción: …»."""
    if str(f).startswith("=> "):
        return ""
    m = re.match(r"^(.*?):(\d+|None)(\s|$)", str(f))
    return m.group(1) if m else ""


def frames_en(frames, archivos):
    """Archivos que cambió el deploy y aparecen en los frames propios del error (por sufijo de ruta, 2 partes o más)."""
    out = set()
    for f in frames or []:
        p = norm_frame(ruta_de_frame(f))
        if not p or "/" not in p or re.search(r"(^|/)(vendor|node_modules|site-packages)/", p) \
                or re.search(r"(^|/)assets/[^/]*-[A-Za-z0-9_-]{6,}\.m?js$", p):
            continue
        comps = p.split("/")
        sufijos = ["/".join(comps[i:]) for i in range(len(comps) - 1)]
        for a in archivos or []:
            if any(a == s or a.endswith("/" + s) for s in sufijos):
                out.add(a)
    return sorted(out)


def ruido_conocido():
    d = leer(RUIDO_F, {}) or {}
    ents = d if isinstance(d, list) else d.get("entradas") or []
    return {str(e.get("issue_id") or "").upper() for e in ents if isinstance(e, dict)}


def evaluar_issue(c, pol, archivos, ctx):
    """("", [archivos tocados]) si el issue alcanza para atribuirle una regresión al deploy; (motivo, []) si no."""
    s = pol["sentry"]
    if str(c.get("nivel") or "error") not in s["niveles"]:
        return f"nivel {c.get('nivel')}", []
    if c.get("categoria") not in (None, "", "error"):
        return f"categoría {c.get('categoria')}", []
    if c.get("nivel") == "warning" and c.get("proyecto") in FRONTS:
        return "warning de un front", []
    if CHUNK.search(c.get("texto") or ""):
        return "error de chunks (lo esperable tras un deploy de front)", []
    if str(c.get("short") or "").upper() in ctx.get("ruido", set()):
        return "ruido conocido", []
    rean = (ctx.get("reanudados") or {}).get(c.get("proyecto"))
    if rean and rean - 6 * 3600 <= c["primero"] <= rean + REANUDADO_H * 3600:
        return "el proyecto volvió a reportar hace poco (puede ser viejo)", []
    g = ctx.get("gracia") or 0
    if g and g <= c["primero"] <= g + GRACIA_CUOTA_H * 3600:
        return "apareció al volver la cuota de Sentry", []
    if c["eventos"] < s["min_eventos"] and c["usuarios"] < s["min_usuarios"]:
        return f"pocos eventos ({c['eventos']}) y usuarios ({c['usuarios']})", []
    if ctx["t"] - c["ultimo"] > s["sigue_min"] * 60:
        return f"ya no aparece (último evento {hhmm(c['ultimo'])})", []
    if c.get("mecanismo") == "auto.core.capture_console" and any(400 <= x < 500 for x in c.get("status_http") or []):
        return "console.error con un 4xx", []
    if RE_4XX.search(c.get("texto") or ""):
        return "una respuesta 4xx de la API, no una rotura", []
    if c.get("handled") == "yes" and c["usuarios"] < s["manejado_min_usuarios"]:
        return f"atrapado por el código (handled=yes) y {c['usuarios']} usuario(s)", []
    tocados = frames_en(c.get("frames"), archivos)
    if s["exigir_frames"] and not tocados:
        return "sus frames no pasan por archivos que cambió este deploy", []
    return "", tocados


def senales_sentry(D, cfg_app, candidatos, pol, cambios, ctx, completar=None):
    """Señales de Sentry para D. `candidatos`: issues normalizados (ver candidatos_sentry); `completar(c)` trae frames,
    handled y mecanismo solo de los que pasan los conteos (un pedido por issue)."""
    fin_v = D["fin"] + pol["ventana_min"] * 60
    out, descartes = [], []
    for c in candidatos:
        parte = cfg_app["sentry"].get(c.get("proyecto"))
        if parte is None or not (D["inicio"] + 30 <= c["primero"] <= fin_v):
            continue
        if completar and c["eventos"] >= 0 and (c["eventos"] >= pol["sentry"]["min_eventos"]
                                                or c["usuarios"] >= pol["sentry"]["min_usuarios"]):
            completar(c)
        motivo, tocados = evaluar_issue(c, pol, cambios.get(parte) or [], ctx)
        if motivo:
            descartes.append((c.get("short"), motivo))
            continue
        out.append({"tipo": "sentry", "parte": parte, "t": c["primero"],
                    "que": f"{c.get('short')} «{str(c.get('titulo') or '')[:110]}» ({c['eventos']} eventos, "
                           f"{c['usuarios']} usuarios, desde {hhmm(c['primero'])})",
                    "archivos": tocados, "link": c.get("link") or "", "texto": c.get("texto") or "", "issue": c.get("id")})
    r5 = rafaga_5xx(D, cfg_app, candidatos, pol, cambios, ctx)
    if r5:
        out.append(r5)
    return out, descartes


def rafaga_5xx(D, cfg_app, candidatos, pol, cambios, ctx):
    """28-nov (backtest: la caída del 23-nov, deploy de conversations sin APP_KEY, fueron ~20 issues nuevos «Request failed
    with status code 500» en conversations, chat y dashboard en 5 min): muchos issues NUEVOS de respuestas 5xx en los front
    de la app justo después de un deploy que sacó su backend. Sin frames (el código del front no cambió): la señal es la
    ráfaga. Unos pocos 503 o un Network Error suelto no alcanzan."""
    r = pol["sentry"].get("rafaga_5xx") or {}
    parte = cfg_app.get("parte_backend")
    if not r or not parte or parte not in cambios:
        return None
    fin_r = D["fin"] + r["ventana_min"] * 60
    g = sorted((c for c in candidatos if c.get("proyecto") in cfg_app["sentry"] and D["inicio"] + 30 <= c["primero"] <= fin_r
                and RE_5XX.search(c.get("texto") or "") and not CHUNK.search(c.get("texto") or "")),
               key=lambda c: c["primero"])
    total = sum(c["eventos"] for c in g)
    if len(g) < r["min_issues"] or total < r["min_eventos"]:
        return None
    if ctx["t"] - max(c["ultimo"] for c in g) > pol["sentry"]["sigue_min"] * 60:
        return None
    cortos = ", ".join(str(c.get("short")) for c in g[:8]) + ("…" if len(g) > 8 else "")
    return {"tipo": "sentry-5xx", "parte": parte, "t": g[0]["primero"], "t_cruce": g[r["min_issues"] - 1]["primero"],
            "que": f"ráfaga de {len(g)} issues nuevos con respuestas 5xx de la API ({total} eventos desde "
                   f"{hhmm(g[0]['primero'])}: {cortos})", "texto": "status code 500", "link": g[0].get("link") or "",
            "issue": None}


def senales_vigia(D, cfg_app, est, pol, ahora, app_de_servicio):
    """Partes de la app caídas desde después del deploy (vigia-prod.json). Si cayeron muchas apps a la vez, nada."""
    if not est or ahora - float(est.get("_ultima") or 0) > VIGIA_FRESCO_S:
        return [], "el vigía no corrió en los últimos 5 min"
    fin_v = D["fin"] + pol["ventana_min"] * 60
    v = pol["vigia"]
    caidas = {n: e for n, e in est.items() if isinstance(e, dict) and e.get("caido_desde")}
    apps = {app_de_servicio.get(n, n) for n, e in caidas.items() if ahora - float(e["caido_desde"]) < 3 * 3600}
    out = []
    for nombre, parte in cfg_app["vigia"].items():
        e = caidas.get(nombre)
        if not e:
            continue
        cd = float(e["caido_desde"])
        if D["inicio"] <= cd <= fin_v and ahora - cd >= v["min_caido_min"] * 60:
            out.append({"tipo": "vigia", "parte": parte, "t": cd, "texto": str(e.get("motivo") or ""),
                        "que": f"{nombre} no responde desde {hhmm(cd)} ({e.get('motivo') or '?'})"})
    if out and len(apps) > v["max_apps_a_la_vez"]:
        return [], f"cayeron {len(apps)} apps a la vez ({', '.join(sorted(apps)[:6])}): algo compartido, no el deploy"
    return out, ""


def senales_alarmas(D, cfg_app, est, pol):
    fin_v = D["fin"] + pol["ventana_min"] * 60
    out = []
    for nombre, parte in cfg_app["alarmas"].items():
        a = ((est or {}).get("alarmas") or {}).get(nombre) or {}
        desde = float(a.get("alarma_desde") or 0)
        if a.get("estado") == "ALARM" and a.get("sev") in pol["alarmas"]["severidades"] and D["inicio"] <= desde <= fin_v:
            out.append({"tipo": "alarma", "parte": parte, "t": desde, "texto": nombre,
                        "que": f"alarma {nombre} en ALARM desde {hhmm(desde)}"})
    return out


def senales_qa(D, incidentes, pol):
    q = pol["qa"]
    fin_v = D["fin"] + q["ventana_min"] * 60
    out = []
    for i in incidentes or []:
        if i.get("fuente") not in q["fuentes"] or i.get("app") != D["app"] or i.get("regresion") is not True:
            continue
        t = float(i.get("ts") or 0)
        if not D["inicio"] <= t <= fin_v:
            continue
        if i.get("sha") and not str(D["sha"]).startswith(str(i["sha"])[:7]):
            continue
        if i.get("run_id") and str(i["run_id"]) != str(D["run_id"]):
            continue
        out.append({"tipo": "qa", "parte": None, "t": t, "texto": str(i.get("resumen") or ""),
                    "que": f"QA sintético: {str(i.get('resumen') or 'falla')[:160]}"
                           + (f" ({i['evidencia']})" if i.get("evidencia") else "")})
    return out


def senales_qa_post(D, eventos, prs, pol):
    """qa-postdeploy.py probó en producción un PR que salió en ESTE deploy (`prs`: números de prs_del_deploy) y dio «falla»
    con «rompe_prod» (rompió algo que andaba). Una prueba (--sin-entrega) o un «no funciona como dice el PR» no cuentan."""
    fin_v = D["fin"] + pol["qa"]["ventana_min"] * 60
    out, vistos = [], set()
    for e in eventos or []:
        n = e.get("pr")
        if e.get("evento") != "resultado" or e.get("resultado") != "falla" or e.get("rompe_prod") is not True \
                or e.get("prueba") or n not in prs or n in vistos:
            continue
        t = float(e.get("ts") or 0)
        if not D["inicio"] <= t <= fin_v:
            continue
        vistos.add(n)
        det = re.sub(r"\s+", " ", str(e.get("detalle") or ""))
        out.append({"tipo": "qa", "parte": None, "t": t, "texto": det, "pr": n,
                    "que": f"QA en producción: #{n} rompió producción ({det[:160] or 'sin detalle'})"
                           + (f" · verificación {e['verificacion']}" if e.get("verificacion") else "")})
    return out


TEXTO_INFRA = ("timed out timeout SQLSTATE Too many connections server has gone away Redis SQS Queue throttl Rate exceeded "
               "memory Runtime Fatal z-api uazapi meta Connection refused")


def excusa_externa(s, D, externos_en):
    """Lo de afuera que explica la señal (externos.en), o "". La caída o la alarma no traen un error con texto: se prueban
    contra todos los temas de infraestructura (una base o un Redis que ya fallaban antes del deploy lo explican)."""
    texto = s.get("texto") or ""
    if s["tipo"] in ("vigia", "alarma", "sentry-5xx"):
        texto = f"{texto} {TEXTO_INFRA}"
    try:
        afuera = externos_en(s["t"], D["fin"], texto, D["app"]) or []
    except Exception:
        afuera = []
    return "; ".join(t for _, t, _ in afuera[:2])


# ---------------------------------------------------------------- decisión

def decidir(D, senales, ctx, pol):
    """{"accion": rollback|juan|esperar|nada, "motivo": str, "senales": [...], "externas": [...]}.
    ctx: externos_en, freno, ultimo_rollback (ts de la app), encima (deploy posterior o None), en_curso, ahora, auto,
    metodo, objetivos, migraciones, problemas."""
    externas, vivas = [], []
    for s in senales:
        e = excusa_externa(s, D, ctx["externos_en"])
        (externas if e else vivas).append({**s, "externa": e} if e else s)
    r = {"senales": vivas, "externas": externas}
    if not vivas:
        return {**r, "accion": "nada", "motivo": ("causa externa: " + externas[0]["externa"]) if externas else "sin señales"}
    if str(D.get("ref") or "").startswith(TAG_PREFIJO):
        return {**r, "accion": "juan", "motivo": "este deploy ya es un rollback y también muestra el problema: no hago otro "
                                                 "(nunca en cadena)"}
    if ctx.get("freno") and ctx["freno"].get("sha_malo") and ctx["freno"]["sha_malo"] == D.get("sha"):
        return {**r, "accion": "nada", "motivo": f"esta versión ya se volvió atrás (rollback del deploy "
                                                 f"{ctx['freno'].get('deploy')})"}
    if ctx.get("freno"):
        fr = ctx["freno"]
        return {**r, "accion": "juan", "motivo": f"{D['app']} ya está frenada por el rollback del deploy {fr.get('deploy')} "
                                                 "y este deploy también falla: no hago otro (nunca en cadena)"}
    ult = ctx.get("ultimo_rollback") or 0
    if ult and ctx["ahora"] - ult < pol["una_por_app_h"] * 3600:
        return {**r, "accion": "juan", "motivo": f"ya hubo un rollback automático de {D['app']} a las {hhmm(ult)}: "
                                                 f"como mucho uno cada {pol['una_por_app_h']} h"}
    if ctx.get("encima"):
        e = ctx["encima"]
        return {**r, "accion": "juan", "motivo": f"después salió otro deploy de {D['app']} ({e.get('ref')} "
                                                 f"{str(e.get('sha'))[:9]}, {hhmm(e['inicio'])}): volver atrás también lo desharía"}
    edad = ctx["ahora"] - D["fin"]
    if edad > pol["edad_max_min"] * 60:
        return {**r, "accion": "juan", "motivo": f"el deploy terminó hace {int(edad // 60)} min (más de "
                                                 f"{pol['edad_max_min']}): un rollback ya no es seguro"}
    if ctx.get("en_curso"):
        return {**r, "accion": "esperar", "motivo": "hay un deploy de esa app corriendo"}
    if ctx["metodo"] == "ninguno":
        return {**r, "accion": "juan", "motivo": f"{D['app']} no tiene una forma segura de volver atrás por sha"}
    if ctx.get("migraciones"):
        return {**r, "accion": "juan", "motivo": "trae migraciones entre el sha anterior y el nuevo (revertir el código no "
                                                 "las deshace): " + ", ".join(m.rsplit("/", 1)[-1] for m in ctx["migraciones"][:3])}
    if ctx.get("problemas"):
        return {**r, "accion": "juan", "motivo": "; ".join(ctx["problemas"])[:300]}
    if ctx["metodo"] in ("sha", "input_ref") and not ctx.get("objetivos"):
        return {**r, "accion": "juan", "motivo": "el deploy no cambió código de las partes que salieron: no hay a qué volver"}
    if not ctx.get("auto"):
        return {**r, "accion": "juan", "motivo": "haría el rollback, pero el rollback automático está apagado "
                                                 "(state/rollback-auto-off o modo «propone»)"}
    return {**r, "accion": "rollback", "motivo": "regresión atribuible a este deploy"}


# ---------------------------------------------------------------- Sentry en vivo

def proyectos_sentry(st):
    c = st.get("proyectos") or {}
    if c and time.time() - float(c.get("_at") or 0) < 86400:
        return c
    s = _sentry()
    c = {p["slug"]: p["id"] for p in s.get(f"/organizations/{s.ORG}/projects/")}
    c["_at"] = int(time.time())
    st["proyectos"] = c
    return c


def normalizar_issue(i):
    primero = ts((i.get("lifetime") or {}).get("firstSeen") or i.get("firstSeen"))
    m = i.get("metadata") or {}
    return {"id": str(i.get("id")), "short": i.get("shortId"), "proyecto": (i.get("project") or {}).get("slug"),
            "titulo": i.get("title"), "texto": f"{i.get('title') or ''} {i.get('culprit') or ''} {m.get('value') or ''}",
            "nivel": i.get("level"), "categoria": i.get("issueCategory"), "primero": primero,
            "eventos": int(i.get("count") or 0), "usuarios": int(i.get("userCount") or 0), "ultimo": ts(i.get("lastSeen")),
            "link": i.get("permalink")}


def candidatos_sentry(st, D, cfg_app, ahora):
    slugs = [s for s in cfg_app["sentry"]]
    if not slugs:
        return []
    ids = proyectos_sentry(st)
    pids = [ids[s] for s in slugs if s in ids]
    if not pids:
        return []
    horas = max(1, math.ceil((ahora - D["inicio"]) / 3600) + 1)
    s = _sentry()
    crudos = s.issues(query=f"environment:production firstSeen:-{horas}h", periodo="24h", orden="new", limite=100,
                      proyecto=pids)
    return [normalizar_issue(i) for i in crudos or []]


def completar_vivo(st, c, usuarios=True):
    """Frames, handled y mecanismo del último evento (y usuarios distintos de verdad si userCount se queda corto)."""
    cache = st.setdefault("issues", {})
    if c["id"] in cache:
        c.update(cache[c["id"]])
        return
    s = _sentry()
    extra = {}
    try:
        ev = s.ultimo_evento(c["id"])
        extra = {"frames": ev.get("frames") or [], "mecanismo": ev.get("mecanismo") or "",
                 "status_http": ev.get("status_http") or [], "handled": (ev.get("tags") or {}).get("handled") or "?"}
    except Exception as e:
        extra = {"frames": [], "error": str(e)[:120]}
    if usuarios and c["usuarios"] and c["usuarios"] < 5:
        try:
            c["usuarios"] = max(c["usuarios"], (s.reparto(c["id"], "user", n=0) or {}).get("distintos", 0))
        except Exception:
            pass
    c.update(extra)
    cache[c["id"]] = {**extra, "_at": int(time.time())}


# ---------------------------------------------------------------- acciones

def avisar_juan(texto):
    """A Juan por WhatsApp (encargo.avisar_juan, como avisar_juan_fondo de pasada-prs.py), sin frenar la vuelta."""
    if SECO:
        log("[a Juan] " + texto.replace("\n", " | ")[:900])
        return
    py = "import sys; sys.path.insert(0, sys.argv[1]); import encargo; encargo.avisar_juan(sys.argv[2])"
    subprocess.Popen(["python3", "-c", py, str(PIPE), texto[:3500]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=ENV, cwd=str(HOME), start_new_session=True)


def inputs_del_workflow(wf, sha):
    """Inputs de workflow_dispatch del workflow en ESE sha (el que corre es el del ref que se despliega)."""
    d = yaml.safe_load(git("show", f"{sha}:.github/workflows/{wf}")) or {}
    on = d.get("on", d.get(True)) or {}
    wd = on.get("workflow_dispatch") if isinstance(on, dict) else None
    return set(((wd or {}).get("inputs") or {}).keys())


def crear_tag(tag, sha):
    try:
        gh("api", "-X", "POST", f"repos/{REPO}/git/refs", "-f", f"ref=refs/tags/{tag}", "-f", f"sha={sha}", timeout=60)
    except RuntimeError as e:
        if "Reference already exists" not in str(e):
            raise
        actual = gh("api", f"repos/{REPO}/git/ref/tags/{tag}", "--jq", ".object.sha", timeout=60).strip()
        if actual != sha:
            raise RuntimeError(f"el tag {tag} ya existe y apunta a {actual[:9]}, no a {sha[:9]}")


def escribir_freno(app, datos):
    escribir(FRENOS / f"{app}.json", {"app": app, **datos})


def leer_freno(app):
    d = leer(FRENOS / f"{app}.json")
    return d if isinstance(d, dict) and d.get("app") == app else None


PLANTILLA_ARREGLO = """Arreglo hacia adelante después de un ROLLBACK automático de producción ({fecha}).

El Centinela (~/pipeline/centinela-rollback.py, política ~/pipeline/rollback-policy.yml) volvió a desplegar {app} al
estado anterior porque el deploy {run} ({sha}, {fin}) dejó esta regresión:
{senales}

PRs que salieron en ese deploy (el culpable más probable primero):
{prs}

Producción ya quedó como antes del deploy, pero main TODAVÍA trae el cambio: {app} está frenada en el camino rápido (no
mergea nada más sola) hasta que salga tu arreglo.

Qué hacer:
1. Rama nueva desde origin/main, con este nombre EXACTO: {rama}
   (`git -C ~/repos/Funnelchat fetch origin main` y
   `git -C ~/repos/Funnelchat worktree add -b {rama} ~/repos/Funnelchat-wt/{app}/arreglo-rollback-{run} origin/main`).
2. Reproduce el error con una prueba que hoy falle (los frames y el link de arriba dicen dónde) y arréglalo con el cambio
   mínimo. Si en ~30 min no tienes un arreglo claro y seguro, revierte en esa rama el commit del PR culpable
   (`git revert --no-edit <sha>`) y deja anotado en el PR qué habría que rehacer.
3. Corre las pruebas del cambio, commit, push y abre el PR contra main (`gh pr create -R {repo} --base main --head {rama}`)
   con «Arreglo del rollback automático de {app} (deploy {run})» en el cuerpo y el link del PR culpable. No mergees ni
   despliegues: el servicio de merge lo saca solo (es el único PR de {app} que deja pasar el freno).
4. ENTREGA.json: {{"texto": "<una línea: qué arreglaste o por qué no>", "arreglo_rollback": "<url del PR>", "archivos": []}}.
No escribas en producción. Anota el avance en AVANCE.md.
"""


def lanzar_arreglo(D, dec, prs_jerry, prs_todos):
    run = D["run_id"]
    rama = f"{RAMA_ARREGLO}{D['app']}-{run}"
    lista = "\n".join(f"- #{n} https://github.com/{REPO}/pull/{n}" + (" (de Jerry)" if n in prs_jerry else "")
                      + (f" — toca {', '.join(a.rsplit('/', 1)[-1] for a in arch[:3])}" if arch else "")
                      for n, arch in prs_todos) or "- (no encontré PRs en el rango)"
    texto = PLANTILLA_ARREGLO.format(fecha=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), app=D["app"], run=run,
                                     sha=str(D["sha"])[:9], fin=hhmm(D["fin"]), senales=_lista_senales(dec["senales"]),
                                     prs=lista, rama=rama, repo=REPO)
    if SECO:
        log(f"lanzaría el encargo de arreglo de {D['app']} (rama {rama})")
        return None, rama
    f = STATE / "staging" / f"arreglo-rollback-{D['app']}-{run}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(texto)
    r = subprocess.run(["python3", str(PIPE / "encargo.py"), "nuevo", "--titulo",
                        f"Arreglo tras el rollback de {D['app']} (deploy {run})"[:120], "--archivo", str(f),
                        "--clave", f"arreglo-rollback-{D['app']}-{run}", "--de-juan", "--prioridad", "--sin-entrega",
                        "--app", D["app"]], capture_output=True, text=True, env=ENV, timeout=90)
    lineas = (r.stdout or "").strip().splitlines()
    if r.returncode or not lineas:
        log(f"no pude lanzar el encargo de arreglo: {(r.stderr or r.stdout).strip()[-200:]}")
        return None, rama
    return lineas[-1].strip(), rama


def abrir_revert(D, prevs, cfg):
    """PR de revert de los commits del deploy en la app (nova, pay, ads: solo despliegan desde main). Devuelve el número."""
    if D.get("ref") != "main":
        raise RuntimeError(f"el deploy salió de «{D.get('ref')}», no de main: no hay commits que revertir en main")
    rutas = [r for p in cfg["partes"].values() for r in p["rutas"]]
    prev = next(iter({p["sha"] for p in prevs.values()}))
    commits = [l.split("\t") for l in git("log", "--first-parent", "--format=%H\t%P", f"{prev}..{D['sha']}", "--",
                                          *rutas).split("\n") if l.strip()]
    if not commits:
        raise RuntimeError("no encontré commits de la app entre el deploy anterior y este")
    rama = f"{RAMA_REVERT}{D['app']}-{D['run_id']}"
    wt = WT / D["app"] / f"rollback-{D['run_id']}"
    git("fetch", "-q", "origin", "main", clon=CLON)
    git("worktree", "add", "-f", "-b", rama, str(wt), "origin/main", clon=CLON)
    try:
        for sha, padres in commits:   # del más nuevo al más viejo
            extra = ["-m", "1"] if len(padres.split()) > 1 else []
            r = subprocess.run(["git", "-C", str(wt), "revert", "--no-edit", *extra, sha], capture_output=True, text=True,
                               env=ENV, timeout=120)
            if r.returncode:
                subprocess.run(["git", "-C", str(wt), "revert", "--abort"], capture_output=True, env=ENV)
                raise RuntimeError(f"el revert de {sha[:9]} tiene conflictos con main")
        git("push", "-q", "-u", "origin", rama, clon=wt)
        cuerpo = (f"Rollback automático del Centinela: el deploy {D['run_id']} de {D['app']} ({str(D['sha'])[:9]}) dejó una "
                  f"regresión en producción y {D['app']} solo despliega desde main, así que se revierte por el camino rápido.\n\n"
                  "Revierte: " + ", ".join(c[0][:9] for c in commits) + "\n\nPolítica: ~/pipeline/rollback-policy.yml")
        url = gh("pr", "create", "-R", REPO, "--base", "main", "--head", rama, "--title",
                 f"Revert: rollback de {D['app']} (deploy {D['run_id']})", "--body", cuerpo, timeout=120).strip()
        return int(url.rstrip("/").rsplit("/", 1)[-1])
    finally:
        subprocess.run(["git", "-C", str(CLON), "worktree", "remove", "--force", str(wt)], capture_output=True, env=ENV)


def _lista_senales(senales):
    out = []
    for s in senales[:6]:
        linea = f"- [{s['tipo']}] {s['que']}"
        if s.get("archivos"):
            linea += f" · frames en {', '.join(a.rsplit('/', 1)[-1] for a in s['archivos'][:3])}"
        if s.get("link"):
            linea += f" · {s['link']}"
        out.append(linea)
    return "\n".join(out)


def ejecutar(st, pol, D, dec, ctx):
    """Freno primero, después el rollback por el método de la app, el encargo de arreglo y el aviso a Juan."""
    app, run, cfg = D["app"], D["run_id"], pol["apps"][D["app"]]
    ahora = int(time.time())
    reg = {"app": app, "deploy": run, "sha_malo": D["sha"], "metodo": cfg["metodo"], "at": ahora, "estado": "corriendo",
           "objetivos": ctx.get("objetivos") or {}, "tags": [], "permitidos": [], "motivo": _lista_senales(dec["senales"])}
    if not SECO:
        escribir_freno(app, {"deploy": run, "sha_malo": D["sha"], "at": ahora, "permitidos": [], "encargo": None,
                             "rama_arreglo": f"{RAMA_ARREGLO}{app}-{run}", "motivo": reg["motivo"][:600]})
    try:
        if cfg["metodo"] == "sha":
            validos = None
            for sha, partes in ctx["objetivos"].items():
                tag = f"{TAG_PREFIJO}{app}-{run}-{sha[:7]}"
                validos = inputs_del_workflow(cfg["workflow"], sha)
                if "environment" not in validos:
                    raise RuntimeError(f"{cfg['workflow']} en {sha[:9]} no tiene el input environment")
                args = ["workflow", "run", cfg["workflow"], "-R", REPO, "--ref", tag, "-f", "environment=production"]
                for p in partes:
                    if cfg["partes"][p].get("sin_input"):
                        continue
                    if p not in validos:
                        raise RuntimeError(f"{cfg['workflow']} en {sha[:9]} no tiene el input «{p}»")
                    args += ["-f", f"{p}=true"]
                if SECO:
                    log(f"{app}: crearía el tag {tag} en {sha[:9]} y dispararía {' '.join(args[2:])}")
                    continue
                crear_tag(tag, sha)
                gh(*args, timeout=60)
                reg["tags"].append(tag)
                log(f"{app}: rollback disparado ({tag}, partes {', '.join(partes)})")
        elif cfg["metodo"] == "input_ref":
            sha = next(iter(ctx["objetivos"]))
            args = ["workflow", "run", cfg["workflow"], "-R", REPO, "--ref", "main", "-f", "environment=production",
                    "-f", f"ref={sha}"]
            if SECO:
                log(f"{app}: dispararía {' '.join(args[2:])}")
            else:
                gh(*args, timeout=60)
                reg["input_ref"] = sha
        elif cfg["metodo"] == "revert":
            if SECO:
                log(f"{app}: abriría el PR de revert {RAMA_REVERT}{app}-{run}")
            else:
                n = abrir_revert(D, ctx["prevs"], cfg)
                reg["permitidos"] = [n]
                reg["estado"] = "pr_revert"
                fr = leer_freno(app) or {}
                fr["permitidos"] = sorted(set((fr.get("permitidos") or []) + [n]))
                escribir_freno(app, {k: v for k, v in fr.items() if k != "app"})
                log(f"{app}: PR de revert #{n} abierto")
    except Exception as e:
        reg["estado"] = "fallo"
        reg["error"] = str(e)[:300]
        log(f"{app}: el rollback no se pudo hacer ({str(e)[:200]})")
        if not SECO:
            if not reg["tags"] and not reg.get("input_ref") and not reg["permitidos"]:
                (FRENOS / f"{app}.json").unlink(missing_ok=True)   # no se tocó nada: sin freno
            st.setdefault("rollbacks", {})[str(run)] = reg
        avisar_juan(f"Me bloquea: {app} tiene una regresión en producción tras el deploy {run} ({str(D['sha'])[:9]}, "
                    f"{hhmm(D['fin'])}) y el rollback automático no se pudo hacer ({str(e)[:200]}).\n"
                    + _lista_senales(dec["senales"]))
        return reg
    # encargo de arreglo hacia adelante: si el PR culpable es de Jerry
    prs = ctx.get("prs") or []
    tocados = {a for s in dec["senales"] for a in s.get("archivos") or []}
    de_qa = {s["pr"] for s in dec["senales"] if s.get("pr")}   # PRs que qa-postdeploy vio romper producción
    orden = sorted(prs, key=lambda x: (x[0] not in de_qa, -len(tocados & set(x[2]))))
    sospechosos = [x for x in orden if tocados & set(x[2]) or x[0] in de_qa] or orden
    jerry = [n for n, _, _ in sospechosos if es_de_jerry(n)] if prs else []
    culpables = [n for n, _, _ in sospechosos[:6]]
    if not SECO and culpables:   # su PR de corrección («Corrige hacia adelante #N») también pasa el freno
        fr = leer_freno(app) or {}
        fr["culpables"] = culpables
        escribir_freno(app, {k: v for k, v in fr.items() if k != "app"})
    eid = None
    if jerry and set(jerry) <= de_qa:
        reg["encargo"] = "qa-postdeploy"   # su corrección hacia adelante (fix-prod-<N>) ya la lanza qa-postdeploy.py
    elif jerry and cfg["metodo"] != "revert":
        eid, _ = lanzar_arreglo(D, dec, set(jerry), [(n, sorted(tocados & set(a))) for n, _, a in orden])
        reg["encargo"] = eid
        if eid and not SECO:
            fr = leer_freno(app) or {}
            fr["encargo"] = eid
            escribir_freno(app, {k: v for k, v in fr.items() if k != "app"})
    if not SECO:
        st.setdefault("rollbacks", {})[str(run)] = reg
        st.setdefault("ultimo_por_app", {})[app] = ahora
    como = {"sha": "vuelvo a desplegar el sha anterior (" + ", ".join(f"{s[:9]}: {', '.join(p)}" for s, p in
                                                                     (ctx.get("objetivos") or {}).items()) + ")",
            "input_ref": f"vuelvo a desplegar {next(iter(ctx.get('objetivos') or {'?': 0}))[:9]}",
            "revert": "abrí un PR de revert que sale por el camino rápido"}[cfg["metodo"]]
    culpa = ", ".join(f"#{n}" for n, _, _ in sospechosos[:4]) or "sin PR identificado"
    avisar_juan(f"Rollback automático de {app}: el deploy {run} ({str(D['sha'])[:9]}, {hhmm(D['fin'])}) dejó una regresión; "
                f"{como}.\n{_lista_senales(dec['senales'])}\nPRs del deploy: {culpa}. "
                + (f"Lancé el arreglo hacia adelante ({eid}). " if eid else
                   "La corrección hacia adelante la lanza QA en producción. " if reg.get("encargo") == "qa-postdeploy" else
                   "El PR culpable no es de Jerry: no lancé arreglo. " if prs and not jerry else "")
                + f"{app} queda frenada en el camino rápido hasta que salga el arreglo "
                  f"(soltarla: borrar state/rollback-frenos/{app}.json).")
    return reg


def seguir_rollbacks(st, pol, ahora, runs_wf=None):
    """Los rollbacks por sha en curso: en verde → aviso corto; rojo o vencido → «Me bloquea»."""
    for k, r in (st.get("rollbacks") or {}).items():
        if r.get("estado") != "corriendo" or r.get("metodo") not in ("sha", "input_ref"):
            continue
        cfg = pol["apps"].get(r["app"]) or {}
        try:
            rs = runs_wf(cfg["workflow"]) if runs_wf else (gh_json(
                "run", "list", "-R", REPO, "--workflow", cfg["workflow"], "--limit", "15", "--json",
                "databaseId,headBranch,status,conclusion,createdAt,url,event") or [])
        except Exception as e:
            log(f"{r['app']}: no pude mirar el deploy del rollback ({str(e)[:120]})")
            continue
        if r["metodo"] == "sha":
            mios = [x for x in rs if x.get("headBranch") in r["tags"]]
        else:
            mios = [x for x in rs if x.get("event") == "workflow_dispatch" and ts(x.get("createdAt")) >= r["at"] - 60][:1]
        esperados = len(r["tags"]) if r["metodo"] == "sha" else 1
        malos = [x for x in mios if x.get("status") == "completed" and x.get("conclusion") != "success"]
        bien = [x for x in mios if x.get("status") == "completed" and x.get("conclusion") == "success"]
        if malos:
            r["estado"] = "fallo"
            avisar_juan(f"Me bloquea: el deploy del rollback de {r['app']} terminó en {malos[0].get('conclusion')} "
                        f"({malos[0].get('url')}). {r['app']} sigue frenada en el camino rápido; producción puede seguir "
                        f"con el problema del deploy {r['deploy']}.")
        elif len(bien) >= esperados:
            r["estado"] = "hecho"
            r["fin"] = int(ahora)
            avisar_juan(f"✅ Rollback de {r['app']} terminado: producción volvió al estado de antes del deploy {r['deploy']} "
                        f"({', '.join(x.get('url', '') for x in bien)}).")
        elif ahora - r["at"] > pol["seguir_rollback_min"] * 60:
            r["estado"] = "vencido"
            avisar_juan(f"Me bloquea: el deploy del rollback de {r['app']} no terminó en {pol['seguir_rollback_min']} min "
                        f"(tags {', '.join(r['tags']) or '-'}). {r['app']} sigue frenada en el camino rápido.")


def incluye(sha, run_sha):
    if not sha or not run_sha:
        return False
    if sha == run_sha:
        return True
    try:
        c = gh_json("api", f"repos/{REPO}/compare/{sha}...{run_sha}", "--jq", "{status: .status}") or {}
    except Exception:
        return False
    return c.get("status") in ("ahead", "identical")


def prs_del_arreglo(fr, prs_abiertos):
    """Números de los PRs del arreglo: ENTREGA.json «arreglo_rollback» del encargo, la rama acordada o un PR abierto que dice
    «Corrige hacia adelante #N» de un PR culpable (la corrección de qa-postdeploy.py)."""
    out = []
    if fr.get("encargo"):
        e = leer(ENCARGOS / str(fr["encargo"]) / "ENTREGA.json", {}) or {}
        m = re.search(r"/pull/(\d+)", str((e if isinstance(e, dict) else {}).get("arreglo_rollback") or ""))
        if m:
            out.append(int(m.group(1)))
    rama = fr.get("rama_arreglo")
    culpables = {int(n) for n in fr.get("culpables") or []}
    for p in prs_abiertos or []:
        if rama and str(p.get("headRefName") or "").startswith(rama):
            out.append(int(p["number"]))
        elif culpables and any(int(n) in culpables for n in CORRIGE_RE.findall(str(p.get("body") or ""))):
            out.append(int(p["number"]))
    return sorted(set(out))


def _prod_seguro(st, pol, d):
    try:
        return es_prod(st, pol, d) if d["app"] in pol.get("apps", {}) else False
    except Exception:
        return False


def mantener_frenos(st, pol, hist, ahora, prs_abiertos=None, pr_view=None, incluye_fn=None):
    """Suma el PR del arreglo a «permitidos» y levanta el freno cuando un deploy en verde de la app ya lo trae."""
    pr_view = pr_view or (lambda n: gh_json("pr", "view", str(n), "-R", REPO, "--json", "state,mergeCommit,mergedAt") or {})
    incluye_fn = incluye_fn or incluye
    for f in sorted(FRENOS.glob("*.json")) if FRENOS.exists() else []:
        fr = leer(f)
        if not isinstance(fr, dict) or not fr.get("app"):
            continue
        app = fr["app"]
        nuevos = [n for n in prs_del_arreglo(fr, prs_abiertos) if n not in (fr.get("permitidos") or [])]
        if nuevos:
            fr["permitidos"] = sorted(set((fr.get("permitidos") or []) + nuevos))
            log(f"{app}: el arreglo del rollback es {', '.join(f'#{n}' for n in nuevos)}; el freno lo deja pasar")
            if not SECO:
                escribir(f, fr)
        for n in fr.get("permitidos") or []:
            try:
                v = pr_view(n)
            except Exception:
                continue
            if v.get("state") != "MERGED" or not (v.get("mergeCommit") or {}).get("oid"):
                continue
            sha, desde = v["mergeCommit"]["oid"], ts(v.get("mergedAt"))
            listos = [d for d in hist.get(app, []) if d["inicio"] >= desde - 60 and not str(d.get("ref")).startswith(TAG_PREFIJO)
                      and _prod_seguro(st, pol, d)]
            if any(incluye_fn(sha, d["sha"]) for d in listos):
                log(f"{app}: el arreglo #{n} ya está en producción; levanto el freno")
                if not SECO:
                    f.unlink(missing_ok=True)
                    st.setdefault("frenos_levantados", []).append({**fr, "levantado": int(ahora), "por": n})
                    st["frenos_levantados"] = st["frenos_levantados"][-50:]
                avisar_juan(f"{app} vuelve a salir sola por el camino rápido: el arreglo del rollback (#{n}) ya está en "
                            "producción.")
                break


# ---------------------------------------------------------------- la pasada

def cargar_estado():
    st = leer(EST_F, {}) or {}
    for k in ("deploys", "rollbacks", "ultimo_por_app", "runs", "issues"):
        st.setdefault(k, {})
    return st


def podar(st, ahora):
    for k in ("runs", "issues"):
        for x in [x for x, v in st[k].items() if ahora - float((v or {}).get("at") or (v or {}).get("_at") or 0) > 20 * 86400]:
            st[k].pop(x)
    for x in [x for x, v in st["deploys"].items() if ahora - float(v.get("fin") or 0) > 20 * 86400]:
        st["deploys"].pop(x)


def leer_qa_post(desde):
    """Fallas que rompen producción según qa-postdeploy.py (state/qa-postdeploy.jsonl), desde `desde`."""
    out = []
    try:
        with QA_POST_F.open() as fh:
            for l in fh:
                if '"falla"' not in l:
                    continue
                try:
                    d = json.loads(l)
                except ValueError:
                    continue
                if float(d.get("ts") or 0) >= desde and d.get("evento") == "resultado" and d.get("rompe_prod") is True:
                    out.append(d)
    except FileNotFoundError:
        pass
    return out


def leer_incidentes(desde):
    out = []
    try:
        with INCIDENTES.open() as fh:
            for l in fh:
                try:
                    d = json.loads(l)
                except ValueError:
                    continue
                if float(d.get("ts") or 0) >= desde and str(d.get("fuente") or "").startswith("qa"):
                    out.append(d)
    except FileNotFoundError:
        pass
    return out


def app_de_servicio(pol):
    m = {}
    for app, c in pol["apps"].items():
        for n in c.get("vigia") or {}:
            m[n] = app
    return m


def evaluar(st, pol, D, hist_app, ahora, ctx_base, fuentes):
    """Señales + contexto + decisión para el deploy D (sin ejecutar)."""
    cfg = pol["apps"][D["app"]]
    cadena = cadena_de(D, hist_app, ahora)
    if len(cadena) > 1:   # la versión entera: desde que empezó la primera corrida hasta que terminó la última
        D = {**D, "inicio": cadena[0]["inicio"], "fin": max(x["fin"] or 0 for x in cadena)}
    ids = {x["run_id"] for x in cadena}
    partes, prevs = anteriores(st, pol, D, hist_app, cadena) if cfg["metodo"] != "ninguno" else ([], {})
    obj, cambios, migs, problemas = objetivos(pol, D, partes, prevs) if partes else ({}, {}, [], [])
    if cfg["metodo"] != "ninguno" and not partes:
        problemas = problemas + ["no sé qué partes salieron en este deploy"]
    ctx_iss = {"t": ahora, "ruido": ctx_base["ruido"], "reanudados": ctx_base["reanudados"], "gracia": ctx_base["gracia"]}
    sen, descartes = senales_sentry(D, cfg, fuentes["sentry"](D, cfg), pol, cambios, ctx_iss, fuentes.get("completar"))
    vig, nota_vigia = fuentes["vigia"](D, cfg)
    sen += vig + fuentes["alarmas"](D, cfg) + senales_qa(D, fuentes["qa"], pol)
    rutas = [r for p in cfg["partes"].values() for r in p["rutas"]]
    prs = None
    qa_post = [e for e in fuentes.get("qa_post") or []
               if D["inicio"] <= float(e.get("ts") or 0) <= D["fin"] + pol["qa"]["ventana_min"] * 60]
    if qa_post and prevs:
        try:
            prs = prs_del_deploy(D, prevs, rutas)
        except Exception:
            prs = []
        sen += senales_qa_post(D, qa_post, {n for n, _, _ in prs}, pol)
    encima = None
    for h in sorted(hist_app + (ctx_base.get("fallidos") or {}).get(D["app"], []), key=lambda h: h["inicio"]):
        if h["inicio"] > D["inicio"] and h["run_id"] not in ids and h.get("sha") != D.get("sha") and h["inicio"] <= ahora:
            try:
                if not h.get("sin_confirmar") and h.get("conclusion") != "success" or es_prod(st, pol, h):
                    encima = h
                    break
            except Exception:
                encima = h
                break
    ctx = {**ctx_base, "ahora": ahora, "metodo": cfg["metodo"], "objetivos": obj, "migraciones": migs,
           "problemas": problemas, "encima": encima, "prevs": prevs, "partes": partes,
           "freno": ctx_base["frenos"].get(D["app"]), "ultimo_rollback": ctx_base["ultimos"].get(D["app"]),
           "en_curso": bool(ctx_base["en_curso"].get(D["app"])), "D": D, "cadena": sorted(ids)}
    dec = decidir(D, sen, ctx, pol)
    if dec["accion"] in ("rollback", "juan") and prevs:
        try:
            ctx["prs"] = prs if prs is not None else prs_del_deploy(D, prevs, rutas)
        except Exception:
            ctx["prs"] = []
    dec["descartes"] = descartes[:12]
    dec["nota_vigia"] = nota_vigia
    return dec, ctx


def texto_juan(D, dec, ctx):
    prs = ", ".join(f"#{n}" for n, _, _ in (ctx.get("prs") or [])[:5])
    return (f"Me bloquea: {D['app']} muestra una regresión en producción después del deploy {D['run_id']} "
            f"({D.get('ref')} {str(D['sha'])[:9]}, {hhmm(D['fin'])}) y no hago el rollback solo porque {dec['motivo']}.\n"
            + _lista_senales(dec["senales"]) + (f"\nPRs del deploy: {prs}." if prs else "")
            + f"\nDeploy: https://github.com/{REPO}/actions/runs/{D['run_id']}")


def pasada(pol):
    ahora = time.time()
    st = cargar_estado()
    runs = gh_json("run", "list", "-R", REPO, "--limit", "40", "--json",
                   "databaseId,name,event,headBranch,headSha,status,conclusion,createdAt,updatedAt,url") or []
    fallidos = {}
    hist, curso = historial(pol, runs, leer_ledger(), fallidos)
    rapido = ((leer(PASADA, {}) or {}).get("rapido") or {}).get("apps") or {}
    for app, d in rapido.items():
        if d.get("deploy"):
            curso.setdefault(app, []).append({"pasada-prs": True})
    seguir_rollbacks(st, pol, ahora)
    try:
        abiertos = gh_json("pr", "list", "-R", REPO, "--state", "open", "--limit", "100", "--json",
                           "number,headRefName,author,body") if FRENOS.exists() and any(FRENOS.glob("*.json")) else []
    except Exception:
        abiertos = []
    mantener_frenos(st, pol, hist, ahora, prs_abiertos=abiertos)
    cen = leer(CENTINELA_F, {}) or {}
    ex = _externos()
    ctx_base = {"externos_en": ex.en, "ruido": ruido_conocido(), "reanudados": cen.get("reanudados") or {},
                "gracia": float(cen.get("visible_desde") or 0),
                "frenos": {f.stem: leer(f) for f in FRENOS.glob("*.json")} if FRENOS.exists() else {},
                "ultimos": st.get("ultimo_por_app") or {}, "en_curso": curso, "fallidos": fallidos,
                "auto": pol["modo"] == "auto" and not AUTO_OFF.exists()}
    vig, alarmas = leer(VIGIA_F, {}) or {}, leer(ALARMAS_F, {}) or {}
    svc = app_de_servicio(pol)
    fuentes = {"sentry": lambda D, cfg: candidatos_sentry(st, D, cfg, ahora),
               "completar": lambda c: completar_vivo(st, c),
               "vigia": lambda D, cfg: senales_vigia(D, cfg, vig, pol, ahora, svc),
               "alarmas": lambda D, cfg: senales_alarmas(D, cfg, alarmas, pol),
               "qa": leer_incidentes(ahora - 6 * 3600), "qa_post": leer_qa_post(ahora - 6 * 3600)}
    vigilar_s = max(pol["ventana_min"], pol["qa"]["ventana_min"]) * 60
    mirados = []
    for app, lst in sorted(hist.items()):
        cfg = pol["apps"].get(app)
        if not cfg:
            continue
        for D in reversed(lst[-6:]):
            if not D["fin"] or ahora - D["fin"] > vigilar_s:
                break
            k = str(D["run_id"])
            reg = st["deploys"].get(k) or {}
            if reg.get("accion") in FINALES:
                continue
            hermanos = [x for x in lst if x.get("sha") == D.get("sha") and x["run_id"] != D["run_id"]]
            if any((st["deploys"].get(str(x["run_id"])) or {}).get("accion") in FINALES for x in hermanos):
                continue   # la misma versión ya tuvo su decisión (rollback o aviso) en otra corrida
            try:
                if not es_prod(st, pol, D):
                    continue
                dec, ctx = evaluar(st, pol, D, lst, ahora, ctx_base, fuentes)
                D = ctx.get("D") or D
            except Exception as e:
                log(f"{app}: no pude evaluar el deploy {k} ({type(e).__name__}: {str(e)[:200]})")
                continue
            mirados.append(f"{app} {k} ({D.get('ref')}, {hhmm(D['fin'])}): {dec['accion']} ({dec['motivo'][:60]})")
            res = {"app": app, "sha": D["sha"], "ref": D.get("ref"), "fin": D["fin"], "accion": dec["accion"],
                   "motivo": dec["motivo"], "senales": [s["que"] for s in dec["senales"]][:6], "at": int(ahora),
                   "externas": [f"{s['que']} ({s['externa']})" for s in dec["externas"]][:4]}
            if dec["accion"] == "rollback":
                log(f"{app}: ROLLBACK del deploy {k} — " + "; ".join(res["senales"]))
                r = ejecutar(st, pol, D, dec, ctx)
                res["rollback"] = r.get("estado")
                if r.get("estado") == "fallo":
                    res["accion"] = "juan"
            elif dec["accion"] == "juan":
                log(f"{app}: deploy {k} con regresión, para Juan: {dec['motivo']}")
                avisar_juan(texto_juan(D, dec, ctx))
            elif dec["senales"] or dec["externas"]:
                log(f"{app}: deploy {k}: {dec['accion']} ({dec['motivo']})")
            if not SECO and (dec["accion"] != "nada" or dec["externas"] or k not in st["deploys"]):
                st["deploys"][k] = res
    if SECO:
        log(f"deploys a producción de los últimos {vigilar_s // 60} min: {len(mirados)}"
            + "".join(f"\n  {x}" for x in mirados))
    podar(st, ahora)
    st["_ultima"] = int(ahora)
    if not SECO:
        escribir(EST_F, st)
    return 0


# ---------------------------------------------------------------- backtest

def _sentry_pag(path, params, paginas=20):
    """GET paginado de Sentry (sentry_ro solo trae la primera página)."""
    import urllib.parse
    import urllib.request
    s = _sentry()
    out, cursor = [], None
    for _ in range(paginas):
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        url = s.API + path + "?" + urllib.parse.urlencode(p, doseq=True)
        for intento in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": "Bearer " + s._token()}),
                                            timeout=60) as r:
                    out += json.loads(r.read().decode() or "[]")
                    link = r.headers.get("Link") or ""
                break
            except Exception as e:
                if "429" in str(e) and intento < 3:
                    time.sleep(3)
                    continue
                raise
        m = re.search(r'<[^>]*[?&]cursor=([^&>]+)[^>]*>;\s*rel="next";\s*results="true"', link)
        if not m:
            break
        cursor = urllib.parse.unquote(m.group(1))
    return out


def nombres_vigia():
    """Los nombres de APIS y FRONTS de vigia-prod.py (algunos traen paréntesis, como «super-agents (ai-agent-api)»)."""
    try:
        src = (PIPE / "vigia-prod.py").read_text()
    except FileNotFoundError:
        return []
    return re.findall(r'^\s*\("([^"]+)", "https?://', src, re.M)


def _fallan(texto, nombres):
    """«a (motivo), b (motivo (con paréntesis))» → {nombre: motivo}, con los nombres conocidos (el más largo primero)."""
    out, i = {}, 0
    orden = sorted(nombres, key=len, reverse=True)
    while i < len(texto):
        n = next((n for n in orden if texto.startswith(n + " (", i)), None)
        if not n:
            j = texto.find(", ", i)
            if j < 0:
                break
            i = j + 2
            continue
        k, prof = i + len(n) + 2, 1
        ini = k
        while k < len(texto) and prof:
            prof += {"(": 1, ")": -1}.get(texto[k], 0)
            k += 1
        out[n] = texto[ini:k - 1]
        i = k + 2 if texto.startswith(", ", k) else k
    return out


def vigia_caidas_log(desde, hasta):
    """[(servicio, inicio, fin, motivo)] de caídas (2+ minutos seguidos fallando) según logs/vigia-prod.log."""
    racha, out = {}, []
    nombres = nombres_vigia()
    try:
        lineas = VIGIA_LOG.read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    for l in lineas:
        m = re.match(r"^(\S+)\s+\d+/\d+ ok\s*(.*)$", l)
        if not m:
            continue
        t = ts(m.group(1))
        if t < desde - 3600 or t > hasta + 3600:
            continue
        fallan = _fallan(m.group(2)[8:], nombres) if m.group(2).startswith("fallan: ") else {}
        for n in list(racha):
            if n not in fallan:
                ini, ult, mot, k = racha.pop(n)
                if k >= 2:
                    out.append((n, ini, ult, mot))
        for n, mot in fallan.items():
            ini, ult, m0, k = racha.get(n, (t, t, mot, 0))
            racha[n] = (ini, t, mot, k + 1)
    for n, (ini, ult, mot, k) in racha.items():
        if k >= 2:
            out.append((n, ini, ult, mot))
    return out


def alarmas_historial(pol, desde, hasta):
    """{alarma: [inicio de cada ALARM]} de CloudWatch (DescribeAlarmHistory) para las alarmas de la política."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import aws_ro
    nombres = {n for c in pol["apps"].values() for n in c.get("alarmas") or {}}
    out = {}
    for n in sorted(nombres):
        token = None
        for _ in range(10):
            cuerpo = {"AlarmName": n, "HistoryItemType": "StateUpdate", "StartDate": int(desde), "EndDate": int(hasta),
                      "MaxRecords": 100}
            if token:
                cuerpo["NextToken"] = token
            try:
                r = aws_ro.cw("DescribeAlarmHistory", **cuerpo) or {}
            except Exception as e:
                log(f"backtest: no pude leer el historial de {n} ({str(e)[:100]})")
                break
            for it in r.get("AlarmHistoryItems") or []:
                try:
                    dd = json.loads(it.get("HistoryData") or "{}")
                except ValueError:
                    continue
                if (dd.get("newState") or {}).get("stateValue") == "ALARM":
                    out.setdefault(n, []).append(ts(it.get("Timestamp")))
            token = r.get("NextToken")
            if not token:
                break
    return out


def backtest(pol, desde, hasta, salida_json=None):
    st = cargar_estado()
    st["runs"] = dict(st.get("runs") or {})
    fallidos = {}
    hist, _ = historial(pol, [], leer_ledger(), fallidos)
    ids = proyectos_sentry(st)
    s = _sentry()
    # issues nuevos de producción de cada proyecto en el período (con lifetime)
    issues = []
    slugs = sorted({sl for c in pol["apps"].values() for sl in c.get("sentry") or {}})
    dias = max(1, math.ceil((time.time() - desde) / 86400) + 1)
    for sl in slugs:
        if sl not in ids:
            continue
        crudos = _sentry_pag(f"/organizations/{s.ORG}/issues/", {"query": f"environment:production firstSeen:-{dias}d",
                                                                   "statsPeriod": "14d" if dias <= 14 else "90d",
                                                                   "sort": "new", "limit": 100, "project": ids[sl]})
        for i in crudos:
            c = normalizar_issue(i)
            c["eventos_total"] = int((i.get("lifetime") or {}).get("count") or i.get("count") or 0)
            c["usuarios_total"] = int((i.get("lifetime") or {}).get("userCount") or i.get("userCount") or 0)
            if desde - 3600 <= c["primero"] <= hasta + 3 * 3600:
                issues.append(c)
    log(f"backtest: {len(issues)} issues nuevos de producción en {len(slugs)} proyectos")
    caidas = vigia_caidas_log(desde, hasta)
    alarmas = alarmas_historial(pol, desde, hasta)
    ex = _externos()
    cen = leer(CENTINELA_F, {}) or {}
    ctx_base = {"externos_en": ex.en, "ruido": ruido_conocido(), "reanudados": cen.get("reanudados") or {},
                "gracia": float(cen.get("visible_desde") or 0), "frenos": {}, "ultimos": {}, "en_curso": {}, "auto": True}
    svc = app_de_servicio(pol)
    ventana_cache = {}

    def ventana_issue(c, hasta_t):
        """Eventos y usuarios distintos del issue entre que nació y hasta_t, y el instante del evento que cruza el umbral."""
        k = (c["id"], int(hasta_t))
        if k in ventana_cache:
            return ventana_cache[k]
        evs = _sentry_pag(f"/organizations/{s.ORG}/issues/{c['id']}/events/",
                          {"start": iso(c["primero"] - 60), "end": iso(hasta_t), "full": "false"}, paginas=5)
        tiempos = sorted(ts(e.get("dateCreated")) for e in evs)
        usuarios, t_u = set(), None
        for e in sorted(evs, key=lambda e: ts(e.get("dateCreated"))):
            u = e.get("user") or {}
            clave = u.get("id") or u.get("ip_address") or u.get("email") or u.get("username")
            if clave:
                usuarios.add(hashlib.sha1(str(clave).encode()).hexdigest())
                if len(usuarios) >= pol["sentry"]["min_usuarios"] and t_u is None:
                    t_u = ts(e.get("dateCreated"))
        n = pol["sentry"]["min_eventos"]
        t_e = tiempos[n - 1] if len(tiempos) >= n else None
        cruce = min([t for t in (t_e, t_u) if t] or [None]) if (t_e or t_u) else None
        ventana_cache[k] = (len(tiempos), len(usuarios), cruce, tiempos[-1] if tiempos else 0, tiempos)
        return ventana_cache[k]

    filas, rollbacks_sim = [], {}
    for app, lst in sorted(hist.items()):
        cfg = pol["apps"].get(app)
        if not cfg:
            continue
        for D in lst:
            if not desde <= D["inicio"] <= hasta or str(D.get("ref")).startswith(TAG_PREFIJO):
                continue
            ant = [h for h in lst if (h["inicio"], h["run_id"]) < (D["inicio"], D["run_id"])]
            if ant and ant[-1].get("sha") == D.get("sha"):
                continue   # otra corrida de la misma versión: se evalúa junto con la primera (cadena_de)
            fin_v = D["fin"] + pol["ventana_min"] * 60
            sig = next((h for h in lst if h["inicio"] > D["inicio"] and h.get("sha") != D.get("sha")), None)
            r5 = pol["sentry"].get("rafaga_5xx") or {}
            r5_min = int(r5.get("min_issues") or 10 ** 6)
            n5xx = {D["run_id"]: sum(1 for c in issues if c["proyecto"] in cfg["sentry"] and RE_5XX.search(c["texto"])
                                     and D["inicio"] + 30 <= c["primero"] <= D["fin"] + int(r5.get("ventana_min") or 0) * 60)}
            cands = []
            for c in issues:
                if c["proyecto"] not in cfg["sentry"] or not (D["inicio"] + 30 <= c["primero"] <= fin_v):
                    continue
                if sig and c["primero"] >= sig["inicio"]:
                    continue   # nació después del deploy siguiente: es de ese
                if RE_5XX.search(c["texto"]) and n5xx.get(D["run_id"], 0) >= r5_min:
                    n_ev, n_us, cruce, ultimo, tiempos = ventana_issue(c, min(fin_v, time.time()))
                    cands.append({**c, "eventos": n_ev, "usuarios": n_us, "ultimo": ultimo or c["primero"],
                                  "_cruce": None, "_tiempos": tiempos})
                    continue
                if c["eventos_total"] < pol["sentry"]["min_eventos"] and c["usuarios_total"] < pol["sentry"]["min_usuarios"]:
                    continue
                n_ev, n_us, cruce, ultimo, tiempos = ventana_issue(c, min(fin_v, time.time()))
                if not cruce:
                    continue
                cands.append({**c, "eventos": n_ev, "usuarios": n_us, "ultimo": cruce, "_cruce": cruce, "_tiempos": tiempos})
            t_dec = min([c["_cruce"] for c in cands if c.get("_cruce")] or [fin_v])

            def fuente_vigia(D_, cfg_, t_dec=t_dec):
                out = []
                for n, ini, ult, mot in caidas:
                    parte = cfg_["vigia"].get(n)
                    if parte is None or not (D_["inicio"] <= ini <= D_["fin"] + pol["ventana_min"] * 60):
                        continue
                    if ult - ini < pol["vigia"]["min_caido_min"] * 60:
                        continue
                    otras = {svc.get(m, m) for m, i2, u2, _ in caidas if abs(i2 - ini) < 600}
                    if len(otras) > pol["vigia"]["max_apps_a_la_vez"]:
                        return [], "varias apps a la vez"
                    out.append({"tipo": "vigia", "parte": parte, "t": ini, "texto": mot,
                                "que": f"{n} no respondió {int((ult - ini) // 60) + 1} min desde {hhmm(ini)} ({mot})"})
                return out, ""

            def fuente_alarmas(D_, cfg_):
                out = []
                for n, parte in cfg_["alarmas"].items():
                    for t in alarmas.get(n, []):
                        if D_["inicio"] <= t <= D_["fin"] + pol["ventana_min"] * 60:
                            out.append({"tipo": "alarma", "parte": parte, "t": t, "texto": n,
                                        "que": f"alarma {n} en ALARM desde {hhmm(t)}"})
                return out

            def completar(c):
                completar_vivo(st, c, usuarios=False)

            vig_sen, _ = fuente_vigia(D, cfg)
            ala_sen = fuente_alarmas(D, cfg)
            cands = [c for c in cands if c.get("_cruce") or RE_5XX.search(c["texto"])]
            if not cands and not vig_sen and not ala_sen:
                filas.append({"app": app, "run": D["run_id"], "ref": D.get("ref"), "fin": iso(D["fin"]), "accion": "nada",
                              "motivo": "sin señales"})
                continue

            def corriendo(ahora_):
                return [h for h in lst + fallidos.get(app, []) if h["inicio"] <= ahora_ < h["fin"] and h["run_id"] != D["run_id"]]

            def correr(ahora_, cands_):
                ctx_b = {**ctx_base, "ultimos": {a_: t for a_, t in rollbacks_sim.items() if t <= ahora_},
                         "fallidos": fallidos, "en_curso": {app: corriendo(ahora_)}}
                vivos_c = [{**c, "eventos": sum(1 for t in c.get("_tiempos") or [] if t <= ahora_) or c["eventos"]}
                           for c in cands_ if c["primero"] <= ahora_]
                vivos_v = [x for x in vig_sen if x["t"] + pol["vigia"]["min_caido_min"] * 60 <= ahora_]
                vivos_a = [x for x in ala_sen if x["t"] <= ahora_]
                fuentes = {"sentry": lambda D_, cfg_: vivos_c, "completar": completar,
                           "vigia": lambda D_, cfg_: (vivos_v, ""), "alarmas": lambda D_, cfg_: vivos_a, "qa": []}
                return evaluar(st, pol, D, lst, ahora_, ctx_b, fuentes)

            def cruce_5xx(cands_, cfg_):
                """Primer instante con min_issues issues 5xx nacidos y min_eventos eventos entre todos."""
                r = pol["sentry"]["rafaga_5xx"]
                g = [c for c in cands_ if RE_5XX.search(c["texto"]) and c["proyecto"] in cfg_["sentry"]
                     and D["inicio"] + 30 <= c["primero"] <= D["fin"] + r["ventana_min"] * 60]
                for t in sorted(t for c in g for t in (c.get("_tiempos") or [c["primero"]])):
                    if sum(1 for c in g if c["primero"] <= t) >= r["min_issues"] and \
                            sum(sum(1 for x in c.get("_tiempos") or [] if x <= t) for c in g) >= r["min_eventos"]:
                        return t
                return fin_v

            # 1.ª pasada al cierre de la ventana y sin «sigue» (no se puede medir hacia atrás): qué señales sobreviven;
            # 2.ª en el instante en que la primera de ellas cruzó el umbral (así «encima» y el rollback previo son los de ese momento)
            cruce = {c["id"]: c["_cruce"] for c in cands}
            try:
                dec, ctx = correr(fin_v, [{**c, "ultimo": 1e12} for c in cands])
                if dec["senales"]:
                    t_eval = min((cruce.get(x.get("issue")) or x["t"]) if x["tipo"] == "sentry"
                                 else cruce_5xx(cands, cfg) if x["tipo"] == "sentry-5xx"
                                 else x["t"] + (pol["vigia"]["min_caido_min"] * 60 if x["tipo"] == "vigia" else 0)
                                 for x in dec["senales"])
                    dec, ctx = correr(t_eval, cands)
                    for _ in range(3):   # con otra corrida de la app en curso, la pasada espera a que termine
                        if dec["accion"] != "esperar" or not corriendo(t_eval):
                            break
                        t_eval = max(h["fin"] for h in corriendo(t_eval)) + 60
                        dec, ctx = correr(t_eval, cands)
                else:
                    t_eval = fin_v
            except Exception as e:
                filas.append({"app": app, "run": D["run_id"], "ref": D.get("ref"), "fin": iso(D["fin"]), "accion": "error",
                              "motivo": f"{type(e).__name__}: {str(e)[:150]}"})
                continue
            if dec["accion"] == "rollback":
                rollbacks_sim[app] = t_eval
            filas.append({"app": app, "run": D["run_id"], "ref": D.get("ref"), "sha": str(D["sha"])[:9],
                          "fin": iso(D["fin"]), "accion": dec["accion"], "motivo": dec["motivo"],
                          "decision_min": round((t_eval - D["fin"]) / 60, 1),
                          "senales": [x["que"] + (f" · frames en {', '.join(a.rsplit('/', 1)[-1] for a in x['archivos'][:3])}"
                                                  if x.get("archivos") else "") for x in dec["senales"]],
                          "externas": [x["que"] + " ← " + x["externa"] for x in dec["externas"]],
                          "descartes": dec.get("descartes"), "prs": [n for n, _, _ in ctx.get("prs") or []],
                          "objetivos": {k[:9]: v for k, v in (ctx.get("objetivos") or {}).items()},
                          "migraciones": [m.rsplit("/", 1)[-1] for m in ctx.get("migraciones") or []]})
    res = {"desde": iso(desde), "hasta": iso(hasta), "deploys": len(filas),
           "por_accion": {a: sum(1 for f in filas if f["accion"] == a) for a in sorted({f["accion"] for f in filas})},
           "filas": filas}
    if salida_json:
        Path(salida_json).write_text(json.dumps(res, ensure_ascii=False, indent=1))
    log(f"backtest {res['desde'][:10]} → {res['hasta'][:10]}: {res['deploys']} deploys, {res['por_accion']}")
    for f in filas:
        if f["accion"] != "nada" or f.get("externas"):
            log(f"  {f['app']} {f['run']} ({f.get('ref')}, {f['fin'][:16]}): {f['accion']} — {f['motivo']}")
            for x in f.get("senales") or []:
                log(f"      · {x}")
            for x in f.get("externas") or []:
                log(f"      · externa: {x}")
    return res


def main():
    global SECO
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--seco", action="store_true", help="dice qué haría ahora, sin escribir ni ejecutar nada")
    ap.add_argument("--backtest", action="store_true", help="repite la política sobre deploys pasados (no escribe nada)")
    ap.add_argument("--desde", help="AAAA-MM-DD (backtest)")
    ap.add_argument("--hasta", help="AAAA-MM-DD, inclusive (backtest; por defecto, ahora)")
    ap.add_argument("--json", help="backtest: guarda el detalle en este archivo")
    ap.add_argument("--politica", help="otra política (para probar umbrales)")
    a = ap.parse_args()
    SECO = a.seco or a.backtest
    pol = cargar_politica(a.politica)
    if a.backtest:
        desde = ts((a.desde or time.strftime("%Y-%m-%d", time.gmtime(time.time() - 14 * 86400))) + "T00:00:00+00:00")
        hasta = ts(a.hasta + "T23:59:59+00:00") if a.hasta else time.time()
        backtest(pol, desde, hasta, a.json)
        return 0
    if OFF.exists():
        log("state/centinela-rollback-off: no hago nada")
        return 0
    STATE.mkdir(parents=True, exist_ok=True)
    lf = (STATE / "centinela-rollback.lock").open("a")
    try:
        fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("otra corrida de centinela-rollback.py sigue andando")
        return 0
    try:
        return pasada(pol)
    finally:
        lf.close()


if __name__ == "__main__":
    sys.exit(main())
