#!/usr/bin/env python3
"""Apps del monorepo Funnelchat20/Funnelchat para Jerry 2.0 (17-nov, plan v3 §2.1 y §2.2). El mismo archivo en los 3 VPS.

Una sola lista de apps cortadas: `tools/monorepo/repos.json` de `main` (gh api, caché de 1 h en state/apps-mono.json; si la API
falla, la última lista buena; si no hay, RESPALDO). Cada app se nombra por su REGLA (el repo viejo: whalinks -> «wha-link»).
La API de este módulo es el contrato de los paquetes A, B, C y D de la etapa 1: firmas, nombres de estados y CLI fijos.

Interruptores en ~/pipeline/state/ (cerrados por defecto; <app> es el nombre de la app, «whalinks», no «wha-link»):
  (ninguno)            piloto: solo se lanza a mano (lanzar_issues.py), tope TOPE_PILOTO, todo PR a Juan
  mono-entrada-<app>   entrada automática de esa app, tope TOPE_ABIERTA
  mono-merge-<app>     merge-auto puede mergear esa app (solo con la etapa 3 instalada)
  mono-pausa-<app>     esa app en pausa
  monorepo-off         todo lo del monorepo en pausa (lo pone también el vigía de main)
Borrar un archivo siempre cierra.

Nunca rompe a quien lo importa: ante cualquier error, estado() da «pausa:error», trabajable() (False, "error"),
merge_abierto() False y alcance_push() levanta ValueError. Solo usa la biblioteca estándar.

CLI (una línea de salida; código 0/1): cortadas · estado <regla> · regla-de-dir <dir> · regla-de-rama <rama> ·
destino <regla> · en-mono <dir> · alcance-push <rama> <toplevel> · json
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

HOME = Path.home()
MONO = "Funnelchat20/Funnelchat"
CLON = HOME / "repos" / "Funnelchat"           # clon completo, diff.relative=true, core.hooksPath absoluto
WTS = HOME / "repos" / "Funnelchat-wt"         # worktrees: WTS/<regla>/<nombre>
MONO_WT = HOME / "Funnelchat" / "mono-wt"      # etapa 2 (Laravel): MONO_WT/<app>[-slot<k>]
RO = HOME / "repos" / "ro" / "Funnelchat"      # worktree --detach en origin/main, solo lectura
ST = HOME / "pipeline" / "state"
SOPORTADAS = {"nova", "super-agents", "wha-link"}             # etapa 1; la 2 suma accounts, conversations, communities; la 4 stats, frontend-library
NUNCA = {"wapi-go", "wapi-gateway", "platform-gate"}          # nunca automáticos: solo con Juan (con o sin "cortado")
MIGRACION_RE = re.compile(r"(^|/)(database/migrations|alembic[^/]*/versions|migrations)/")   # patrón único (objeción S3)
RESPALDO = {   # si no hay API ni caché: las 12 cortadas (revisión 17-nov: PR #310, ac20247d15, cortó platform-gate y wapi-gateway)
    "accounts": "apps/accounts", "conversations": "apps/conversations", "communities": "apps/communities",
    "super-agents": "apps/super-agents", "nova": "apps/nova", "stats": "apps/stats", "wha-link": "apps/whalinks",
    "wapi-go": "apps/wapi-go", "webhook-service": "apps/webhook-service", "frontend-library": "packages/frontend-library",
    "platform-gate": "packages/platform-gate", "wapi-gateway": "packages/wapi-gateway"}
SIN_CORTAR = {}
# 25-nov (Juan: «adelante el backoffice habilitado para que Jerry haga push»): apps que nacieron en el monorepo, sin repo viejo
# ni entrada en tools/monorepo/repos.json (no se suman ahí: sincronizar, exportar, cortar y workflows.py tratan cada entrada
# como un repo viejo). NO entran en mapa() ni cortadas(): el runner, merge-auto, release_prod y los demás no las ven. Solo
# cuentan en alcance_push() (rama hermes/<app>-<n> o worktree Funnelchat-wt/<app>/…), con las mismas reglas que una app
# cortada fuera de SOPORTADAS (solo un encargo o la flota con permiso; pausas; nada fuera de <destino>/ ni en .github/), y
# estado() las da como «pausa:nativa» (nunca «viejo», que mandaría a un clon viejo que no existe).
NATIVAS = {"backoffice": "apps/backoffice"}
TOPE_PILOTO = 1
TOPE_ABIERTA = 5        # tarjetas abiertas por app con la entrada automática abierta (decisión 2)


class Pausada(Exception):
    """La regla no se puede trabajar ahora (pausa, sin soporte, NUNCA, tope o un error al armar el worktree)."""


CACHE_F = ST / "apps-mono.json"
CACHE_S = 3600          # la caché de repos.json vale 1 h
MEMO_S = 60             # dentro de un proceso largo (runner, merge-auto) se relee la caché como mucho cada minuto
ESTADOS_ABIERTOS_FUERA = ("done", "archived")
SPECS_PENDIENTES = ("po", "aprobar", "aclarar")
# alias de los prefijos [<app>] de los títulos (y de las etiquetas app:<app>), sin tildes y en minúsculas
ALIAS_APP = {"wha-link": "whalinks", "whalink": "whalinks", "whalinks": "whalinks",
             "stats": "stats", "estadisticas": "stats", "metricas": "stats"}
_RAMA_RESPALDO = {"webhook-service": "production", "frontend-library": "production", "wapi-gateway": "production"}
_MEMO = None            # (ts, entradas, fuente)


# ---------------------------------------------------------------- utilidades

_GIT_LUGAR = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
              "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_QUARANTINE_PATH")


def _env():
    """Entorno para git/gh/hermes: sin GIT_DIR/GIT_INDEX_FILE… heredados (los hooks de git corren con ellos puestos y
    apuntarían cada `git -C <otra carpeta>` al repo del hook)."""
    e = {k: v for k, v in os.environ.items() if k not in _GIT_LUGAR}
    e["PATH"] = f"{HOME}/.local/bin:" + e.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    return e


def _run(args, cwd=None, timeout=60):
    r = subprocess.run(args, cwd=cwd, env=_env(), capture_output=True, text=True, timeout=timeout, errors="replace")
    return r.returncode, r.stdout, r.stderr


def _git(d, *a, timeout=120):
    return _run(["git", "-C", str(d), *a], timeout=timeout)


def _real(p):
    return Path(os.path.realpath(os.path.expanduser(str(p))))


def _dentro(p, raiz):
    try:
        return _real(p).is_relative_to(_real(raiz))
    except Exception:
        return False


def _norm(x):
    x = unicodedata.normalize("NFKD", str(x or "")).encode("ascii", "ignore").decode().strip().lower()
    return x


# ---------------------------------------------------------------- datos (repos.json)

def _validas(d):
    """Entradas de repos.json ({"repos": [...]}) o None si no tiene la forma esperada."""
    repos = d.get("repos") if isinstance(d, dict) else d
    if not isinstance(repos, list) or not repos:
        return None
    out = [r for r in repos if isinstance(r, dict) and r.get("repo") and r.get("destino")]
    return out or None


def _api():
    try:
        rc, out, _ = _run(["gh", "api", f"repos/{MONO}/contents/tools/monorepo/repos.json",
                           "-H", "Accept: application/vnd.github.raw"], timeout=30)
        return _validas(json.loads(out)) if rc == 0 else None
    except Exception:
        return None


def _leer_cache():
    try:
        c = json.loads(CACHE_F.read_text())
        return c if _validas(c.get("repos")) else None
    except Exception:
        return None


def _escribir_cache(repos):
    try:
        ST.mkdir(parents=True, exist_ok=True)
        t = CACHE_F.with_name(f".apps-mono.{os.getpid()}.tmp")
        t.write_text(json.dumps({"ts": int(time.time()), "repos": repos}, ensure_ascii=False))
        t.replace(CACHE_F)
    except Exception:
        pass


def _respaldo():
    out = [{"repo": r, "destino": d, "rama": _RAMA_RESPALDO.get(r, "main"), "prefijo_tags": d.rsplit("/", 1)[-1] + "-",
            "cortado": "respaldo"} for r, d in RESPALDO.items()]
    return out + [{"repo": r, "destino": d, "rama": _RAMA_RESPALDO.get(r, "main"), "prefijo_tags": d.rsplit("/", 1)[-1] + "-"}
                  for r, d in SIN_CORTAR.items()]


def _datos():
    """(entradas, fuente): caché fresca -> API -> caché vieja -> RESPALDO."""
    global _MEMO
    ahora = time.time()
    if _MEMO and ahora - _MEMO[0] < MEMO_S:
        return _MEMO[1], _MEMO[2]
    c = _leer_cache()
    if c and ahora - c.get("ts", 0) < CACHE_S:
        ent, fuente = _validas(c["repos"]), "cache"
    else:
        ent = _api()
        if ent:
            _escribir_cache(ent)
            fuente = "api"
        elif c:
            ent, fuente = _validas(c["repos"]), "cache-vieja"
        else:
            ent, fuente = _respaldo(), "respaldo"
    _MEMO = (ahora, ent, fuente)
    return ent, fuente


def mapa():
    """{regla: {"app", "destino", "cortado", "rama", "prefijo_tags"}} de repos.json (cortadas y sin cortar)."""
    out = {}
    for r in _datos()[0]:
        d = str(r["destino"]).strip("/")
        out[str(r["repo"])] = {"app": d.rsplit("/", 1)[-1], "destino": d, "cortado": r.get("cortado") or None,
                               "rama": r.get("rama"), "prefijo_tags": r.get("prefijo_tags")}
    return out


def cortadas():
    return sorted(r for r, v in mapa().items() if v["cortado"])


def cortada(regla):
    """True solo si su entrada de repos.json tiene "cortado"."""
    try:
        return bool((mapa().get(regla) or {}).get("cortado"))
    except Exception:
        return False


def app(regla):
    try:
        return (mapa().get(regla) or {}).get("app")
    except Exception:
        return None


def regla_de_app(app):  # noqa: F811 (el parámetro se llama como en el contrato, §2.1)
    try:
        return next((r for r, v in mapa().items() if v["app"] == app), None)
    except Exception:
        return None


def destino(regla):
    try:
        return (mapa().get(regla) or {}).get("destino")
    except Exception:
        return None


def nunca(regla):
    return regla in NUNCA


def soportada(regla):
    return regla in SOPORTADAS and regla not in NUNCA


# ---------------------------------------------------------------- estado e interruptores

def _sw(nombre):
    return (ST / nombre).exists()


def _estado(regla):
    m = mapa().get(regla) or {}   # sin el try de cortada()/app(): un error acá es «pausa:error», nunca «viejo»
    if not m and regla in NATIVAS:   # 25-nov: nació en el monorepo; el pipeline no la toma (solo encargos)
        return "pausa:nativa"
    if not m.get("cortado"):
        return "viejo"
    if nunca(regla):
        return "fuera:solo-juan"
    if _sw("monorepo-off"):
        return "pausa:monorepo-off"
    if regla not in SOPORTADAS:
        return "pausa:sin soporte"
    a = m.get("app")
    if not a:
        return "pausa:error"
    if _sw(f"mono-pausa-{a}"):
        return f"pausa:mono-pausa-{a}"
    if _sw(f"mono-entrada-{a}"):
        return "abierta"
    return "piloto"


def estado(regla):
    """viejo · fuera:solo-juan · pausa:monorepo-off · pausa:sin soporte · pausa:mono-pausa-<app> · piloto · abierta ·
    pausa:nativa (NATIVAS, 25-nov) · pausa:error"""
    try:
        return _estado(regla)
    except Exception:
        return "pausa:error"


def trabajable(regla, lanzar=False, tope=True):
    """(bool, motivo). viejo -> (True, "viejo"); fuera/pausa -> False; piloto solo con lanzar=True; con tope=True, además,
    abiertas(regla) < tope de su estado. El runner llama con lanzar=True, tope=False (la tarjeta que toma ya cuenta)."""
    try:
        e = _estado(regla)
        if e == "viejo":
            return True, "viejo"
        if e.startswith(("fuera", "pausa")):
            return False, e
        if e == "piloto" and not lanzar:
            return False, "piloto: solo se lanza a mano (lanzar_issues.py)"
        if tope:
            lim = TOPE_ABIERTA if e == "abierta" else TOPE_PILOTO
            n = _abiertas(regla)
            if n >= lim:
                return False, f"tope: {n} tarjeta(s) de {regla} abiertas en el monorepo (máximo {lim} en {e})"
        return True, e
    except Exception:
        return False, "error"


def entrada_abierta(regla):
    try:
        a = app(regla)
        return bool(a) and _sw(f"mono-entrada-{a}") and trabajable(regla, lanzar=True, tope=False)[0]
    except Exception:
        return False


def merge_abierto(regla):
    try:
        a = app(regla)
        return (bool(a) and _sw(f"mono-merge-{a}") and not _sw("monorepo-off") and not _sw(f"mono-pausa-{a}")
                and regla in SOPORTADAS and regla not in NUNCA)
    except Exception:
        return False


# ---------------------------------------------------------------- tarjetas abiertas (objeción C15)

def _tareas_kanban():
    rc, out, err = _run(["hermes", "kanban", "list", "--json"], timeout=120)
    if rc != 0:
        raise RuntimeError(f"hermes kanban list: rc={rc} {err[:200]}")
    d = json.loads(out[out.index("["):]) if "[" in out else []
    return d if isinstance(d, list) else d.get("tasks", [])


def _specs():
    f = ST / "specs.json"
    if not f.exists():
        return {}
    return json.loads(f.read_text()).get("specs") or {}


def _abiertas(regla):
    n = 0
    for t in _tareas_kanban():
        if not isinstance(t, dict) or t.get("status") in ESTADOS_ABIERTOS_FUERA:
            continue
        ws = str(t.get("workspace_path") or "")
        if ws and en_mono(ws) and regla_de_dir(ws) == regla:
            n += 1
    for s in _specs().values():
        if isinstance(s, dict) and s.get("mono") and s.get("status") in SPECS_PENDIENTES and regla_spec(s) == regla:
            n += 1
    return n


def abiertas(regla):
    """Tarjetas de la regla EN EL MONOREPO (kanban no done/archived con workspace en el monorepo, más specs mono pendientes).
    Las de los clones viejos no cuentan. Si no puede contar devuelve 999 (cuenta como tope lleno)."""
    try:
        return _abiertas(regla)
    except Exception:
        return 999


# ---------------------------------------------------------------- reglas por issue, rama, carpeta y spec

def _app_de_texto(x):
    x = _norm(x)
    x = ALIAS_APP.get(x, x)
    return x if regla_de_app(x) else None


def regla_de_issue(i):
    """Regla de una issue del monorepo: etiqueta app:<app>; si no hay, el prefijo [<app>] del título (con alias). None si no
    se sabe (o si las etiquetas nombran apps distintas)."""
    try:
        nombres = [(l.get("name") if isinstance(l, dict) else l) for l in (i.get("labels") or [])]
        apps = {a for a in (_app_de_texto(n.split(":", 1)[1]) for n in nombres
                            if isinstance(n, str) and _norm(n).startswith("app:")) if a}
        if len(apps) > 1:
            return None
        if apps:
            return regla_de_app(apps.pop())
        m = re.match(r"\s*\[([^\]]+)\]", str(i.get("title") or ""))
        a = _app_de_texto(m.group(1)) if m else None
        return regla_de_app(a) if a else None
    except Exception:
        return None


def regla_de_rama(rama):
    """agent/<regla>-<n> -> regla cortada; agent/<app>-m<n> -> regla de la app; agent/sync-… -> nova; hermes/<x> -> igual
    que agent/<x>; otra -> None."""
    try:
        r = str(rama or "").strip()
        r = r[len("refs/heads/"):] if r.startswith("refs/heads/") else r
        if r.startswith("hermes/"):
            x = r[len("hermes/"):]
            r = x if x.startswith("agent/") else "agent/" + x
        if not r.startswith("agent/"):
            return None
        x = r[len("agent/"):]
        if x.startswith("sync-"):
            return "nova"
        m = re.fullmatch(r"(.+)-m(\d+)", x)
        if m and regla_de_app(m.group(1)):
            return regla_de_app(m.group(1))
        m = re.fullmatch(r"(.+)-(\d+)", x)
        if m and cortada(m.group(1)):
            return m.group(1)
        return None
    except Exception:
        return None


def _regla_por_ruta(rel):
    """Regla cuyo destino contiene la ruta relativa a la raíz del monorepo (rel sin «/» inicial)."""
    rel = rel.strip("/")
    for r, v in sorted(mapa().items(), key=lambda x: -len(x[1]["destino"])):
        if rel == v["destino"] or rel.startswith(v["destino"] + "/"):
            return r
    return None


def _es_mono_git(d):
    rc, url, _ = _git(d, "config", "--get", "remote.origin.url", timeout=20)
    return rc == 0 and re.search(r"[/:]Funnelchat(\.git)?/?$", url.strip()) is not None


def regla_de_dir(path):
    """WTS/<regla>/… -> regla; MONO_WT/<app>[-slot<k>]/… -> regla de la app; dentro de CLON/RO, por el prefijo
    apps/<app>/ o packages/<x>/ (lo mismo que `git rev-parse --show-prefix`). Fuera de esas raíces, si la carpeta es un
    worktree del monorepo, por su `--show-prefix`. None si no se sabe."""
    try:
        p = _real(path)
        if p.is_relative_to(_real(WTS)):
            partes = p.relative_to(_real(WTS)).parts
            return partes[0] if partes and partes[0] in mapa() else None
        if p.is_relative_to(_real(MONO_WT)):
            partes = p.relative_to(_real(MONO_WT)).parts
            return regla_de_app(re.sub(r"-slot\d+$", "", partes[0])) if partes else None
        for raiz in (CLON, RO):
            if p.is_relative_to(_real(raiz)):
                return _regla_por_ruta(p.relative_to(_real(raiz)).as_posix())
        d = p if p.is_dir() else p.parent
        if d.is_dir() and _es_mono_git(d):
            rc, pre, _ = _git(d, "rev-parse", "--show-prefix", timeout=20)
            return _regla_por_ruta(pre.strip()) if rc == 0 and pre.strip() else None
        return None
    except Exception:
        return None


def regla_spec(s):
    """s["regla"], o la regla de s["app"] si s["repo"] == "Funnelchat", o s["repo"]."""
    try:
        if s.get("regla"):
            return s["regla"]
        if s.get("repo") == "Funnelchat":
            return regla_de_app(s.get("app")) if s.get("app") else None
        return s.get("repo")
    except Exception:
        return None


def en_mono(path):
    """El realpath está dentro de CLON, WTS, MONO_WT o RO."""
    return any(_dentro(path, r) for r in (CLON, WTS, MONO_WT, RO))


def escritura_mono(path):
    """El realpath está dentro de WTS o MONO_WT (donde programa un agente)."""
    return any(_dentro(path, r) for r in (WTS, MONO_WT))


def gh_pr(regla):
    return MONO if cortada(regla) else f"Funnelchat20/{regla}"


def ref_cierre(regla, issue_repo, n):
    if issue_repo == "Funnelchat":
        return f"#{n}"
    if cortada(regla):
        return f"Funnelchat20/{issue_repo}#{n}"
    return f"#{n}"


# ---------------------------------------------------------------- worktrees y alcance

def worktree(regla, nombre, rama):
    """(wt, ws): worktree WTS/<regla>/<nombre> en la rama (desde origin/<rama> si existe, si no desde origin/main; si ya
    existe, se reusa) y ws = wt/<destino>. Copia .env desde .env.example en ws/nova/backend y ws/back. Levanta Pausada si la
    regla no es trabajable (lanzar=True, tope=False) o si no se pudo armar."""
    ok, motivo = trabajable(regla, lanzar=True, tope=False)
    if not ok:
        raise Pausada(f"{regla}: {motivo}")
    try:
        d = destino(regla)
        if not d:
            raise Pausada(f"{regla}: sin destino en el monorepo")
        if not (CLON / ".git").exists():
            raise Pausada(f"{regla}: no está el clon del monorepo ({CLON})")
        wt = WTS / regla / nombre
        rc, _, err = _git(CLON, "fetch", "-q", "origin", timeout=600)
        existe = (wt / ".git").exists()
        if rc != 0 and not existe:
            raise Pausada(f"{regla}: fetch del monorepo falló ({err.strip()[:200]})")
        if not existe:
            rc, _, _ = _git(CLON, "rev-parse", "-q", "--verify", f"refs/remotes/origin/{rama}^{{commit}}")
            base = f"origin/{rama}" if rc == 0 else "origin/main"
            wt.parent.mkdir(parents=True, exist_ok=True)
            rc, _, err = _git(CLON, "worktree", "add", "-q", "-B", rama, str(wt), base, timeout=600)
            if rc != 0:
                raise Pausada(f"{regla}: no pude crear el worktree {wt} ({err.strip()[:200]})")
        ws = wt / d
        for e in (ws / "nova" / "backend", ws / "back"):
            if (e / ".env.example").is_file() and not (e / ".env").exists():
                shutil.copyfile(e / ".env.example", e / ".env")
        return str(wt), str(ws)
    except Pausada:
        raise
    except Exception as ex:
        raise Pausada(f"{regla}: error al armar el worktree ({ex})")


def apps_de(archivos):
    """{regla} por prefijo de destino (rutas desde la raíz del monorepo); una ruta fuera de toda app suma ""."""
    out = set()
    for f in archivos or []:
        out.add(_regla_por_ruta(str(f)) or "")
    return out


def fuera_de_alcance(wt, base):
    """Archivos (rutas desde la raíz) del diff <merge-base>..HEAD y de lo no commiteado que no están bajo <destino>/ o están
    bajo <destino>/.github/. Sin renombres (un archivo movido cuenta por los dos lados). Si no puede calcularlo devuelve
    ["(error: …)"]: nunca deja pasar en silencio."""
    try:
        regla = regla_de_dir(wt)
        d = destino(regla) if regla else None
        if not d:
            return [f"(error: no sé la regla de {wt})"]
        rc, top, err = _git(wt, "rev-parse", "--show-toplevel")
        top = top.strip()
        rc2, mb, err2 = _git(top, "merge-base", base, "HEAD")
        if rc or rc2 or not mb.strip():
            return [f"(error: {(err or err2).strip()[:150] or 'sin merge-base'})"]
        rc, dif, err = _git(top, "diff", "--no-relative", "--no-renames", "--name-only", f"{mb.strip()}..HEAD")
        rc3, st, err3 = _git(top, "status", "--porcelain", "--untracked-files=all", "--no-renames")
        if rc or rc3:
            return [f"(error: {(err or err3).strip()[:150]})"]
        archivos = set(l.strip() for l in dif.splitlines() if l.strip())
        for l in st.splitlines():
            if len(l) > 3:
                archivos.update(x.strip().strip('"') for x in l[3:].split(" -> "))
        return sorted(f for f in archivos if not f.startswith(d + "/") or f.startswith(d + "/.github/"))
    except Exception as ex:
        return [f"(error: {ex})"]


FLOTA_REG = ST / "flota-importados.json"
FLOTA_PERMISO_S = 900   # lo más que dura un permiso de push del importador de la flota


def permiso_flota(rama, remote_sha=None):
    """(ok, motivo). 18-nov: importar-flota.py sube una entrega de la flota de Instabox que Juan aprobó en Torre. Puede
    empujar `rama` aunque no sea agent/* ni hermes/* (los PRs pasados en el corte tienen ramas fix/…, rename/…), con force
    solo contra el head que tomó la máquina, y en apps fuera de SOPORTADAS (nunca NUNCA ni fuera del destino: eso lo sigue
    frenando la guardia). Solo si: JERRY_FLOTA=<carpeta>, no es un encargo, el proceso corre en la unidad del importador
    (cgroup «importar-flota») y state/flota-importados.json tiene «empujando» con esa carpeta, esa rama, ese remote_sha
    (si se da) y sin vencer."""
    try:
        car = str(os.environ.get("JERRY_FLOTA") or "").strip()
        if not car:
            return False, "sin JERRY_FLOTA"
        if os.environ.get("JERRY_ENCARGO"):
            return False, "un encargo no usa el permiso de la flota"
        try:
            cg = Path("/proc/self/cgroup").read_text()
        except Exception:
            cg = ""
        if "importar-flota" not in cg:
            return False, "el permiso de la flota es solo para la unidad del importador (jerry-importar-flota)"
        e = (json.loads(FLOTA_REG.read_text()) or {}).get("empujando") or {}
        r = str(rama or "").strip()
        r = r[len("refs/heads/"):] if r.startswith("refs/heads/") else r
        if (not r or r in ("main", "master", "develop", "staging", "production", "gh-pages")
                or r.startswith(("release", "prod", "refs/")) or not re.fullmatch(r"[A-Za-z0-9._/-]+", r)):
            return False, f"la flota nunca empuja a {r or '(vacía)'}"
        if e.get("carpeta") != car or e.get("rama") != r:
            return False, f"el registro de la flota no tiene un push en curso de {car} a {r}"
        if not (time.time() <= float(e.get("hasta") or 0) <= time.time() + FLOTA_PERMISO_S):
            return False, "el permiso de la flota venció"
        if remote_sha is not None and str(e.get("remote_sha") or "") != str(remote_sha):
            return False, f"la rama remota no está en el head que tomó la máquina ({str(remote_sha)[:10]})"
        return True, ""
    except Exception as ex:
        return False, f"error al leer el permiso de la flota: {ex}"


def _nativa_de_rama(rama):
    """25-nov: hermes/<app>-<n> o agent/<app>-<n> (también hermes/agent/…) de una app de NATIVAS que no esté en mapa()."""
    r = str(rama or "").strip()
    r = r[len("refs/heads/"):] if r.startswith("refs/heads/") else r
    m = re.fullmatch(r"(?:hermes/(?:agent/)?|agent/)([a-z][a-z0-9-]*?)-\d+", r)
    a = m.group(1) if m else None
    return a if a in NATIVAS and a not in mapa() else None


def _nativa_de_dir(toplevel):
    """25-nov: el worktree WTS/<app>/<nombre> de una app de NATIVAS que no esté en mapa()."""
    p = _real(toplevel)
    if not p.is_relative_to(_real(WTS)):
        return None
    partes = p.relative_to(_real(WTS)).parts
    a = partes[0] if partes else None
    return a if a in NATIVAS and a not in mapa() else None


def alcance_push(rama, toplevel):
    """(regla, destino) que puede empujar `rama` desde `toplevel`, o ValueError(motivo). Orden: la rama (cortada, después
    NATIVAS) y, si no dice nada, la carpeta (cortada, después NATIVAS)."""
    nat = None
    try:
        regla = regla_de_rama(rama)
        if not regla:
            nat = _nativa_de_rama(rama)
        if not regla and not nat:
            regla = regla_de_dir(toplevel)
            if not regla:
                nat = _nativa_de_dir(toplevel)
    except Exception as ex:
        raise ValueError(f"error al deducir la regla: {ex}")
    regla = regla or nat
    if not regla:
        raise ValueError(f"no sé de qué app es la rama {rama} (ni por su nombre ni por la carpeta {toplevel})")
    try:
        m = {"app": nat, "destino": NATIVAS[nat], "cortado": "nativa"} if nat else (mapa().get(regla) or {})
        if not m.get("cortado"):
            raise ValueError(f"{regla} no está cortada al monorepo")
        if regla in NUNCA:
            raise ValueError(f"{regla} es solo con Juan (NUNCA): Jerry no la empuja")
        # 17-nov (Juan: «lo que necesite el equipo, en los hermes»): un ENCARGO (encargo.py pone JERRY_ENCARGO) puede empujar
        # ramas hermes/* de cualquier app cortada que no sea NUNCA; el PR lo mergea Juan (merge-auto: monorepo -> humano).
        encargo = bool(os.environ.get("JERRY_ENCARGO")) and str(rama).startswith("hermes/")
        # 18-nov: la entrega de la flota que Juan aprobó en Torre (importar-flota.py), de cualquier app cortada no NUNCA
        flota = bool(os.environ.get("JERRY_FLOTA")) and permiso_flota(rama)[0]
        if regla not in SOPORTADAS and not encargo and not flota:
            raise ValueError(f"{regla} no está soportada en esta etapa (SOPORTADAS = {', '.join(sorted(SOPORTADAS))})")
        a, d = m.get("app"), m.get("destino")
        if not a or not d:
            raise ValueError(f"{regla} sin destino en repos.json")
        if _sw("monorepo-off"):
            raise ValueError("state/monorepo-off: todo lo del monorepo está en pausa")
        if _sw(f"mono-pausa-{a}"):
            raise ValueError(f"state/mono-pausa-{a}: {regla} está en pausa")
        return regla, d
    except ValueError:
        raise
    except Exception as ex:
        raise ValueError(f"error: {ex}")


def encabezado(regla, ws, rama, issue_repo, n):
    """Cabecera del encargo de una tarjeta del monorepo (v2 §5.1 paso 1.5 + plan v3 §2.1)."""
    d = destino(regla) or "?"
    issue = f"Issue: Funnelchat20/{issue_repo}#{n}. " if issue_repo and n else ""
    return (f"{issue}Código: monorepo {MONO}, carpeta {d}; trabajas en {ws} (rama {rama}, base origin/main). "
            f"No toques nada fuera de {d} (ni {d}/.github/): el push lo bloquea. Versiones: `git show <rev>:./<ruta>`. "
            f"Rama, commits y PR: {d}/AGENTS.md y el AGENTS.md de la raíz. "
            "En este worktree no hay credenciales de GitHub: no hagas fetch, push ni PRs; el pipeline ya trajo "
            "`origin/main` y tu rama, y sube la rama por vos.")


# ---------------------------------------------------------------- CLI

def _cli(argv):
    cmd, a = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "cortadas" and not a:
        print(" ".join(cortadas()))
        return 0
    if cmd == "estado" and len(a) == 1:
        print(estado(a[0]))
        return 0
    if cmd == "regla-de-dir" and len(a) == 1:
        r = regla_de_dir(a[0])
        if r:
            print(r)
        return 0 if r else 1
    if cmd == "regla-de-rama" and len(a) == 1:
        r = regla_de_rama(a[0])
        if r:
            print(r)
        return 0 if r else 1
    if cmd == "destino" and len(a) == 1:
        d = destino(a[0])
        if d:
            print(d)
        return 0 if d else 1
    if cmd == "en-mono" and len(a) == 1:
        si = en_mono(a[0])
        print("si" if si else "no")
        return 0 if si else 1
    if cmd == "alcance-push" and len(a) == 2:
        try:
            r, d = alcance_push(a[0], a[1])
        except ValueError as ex:
            print(str(ex), file=sys.stderr)
            return 1
        print(f"{r} {d}")
        return 0
    if cmd == "permiso-flota" and len(a) in (1, 2):
        ok, motivo = permiso_flota(a[0], a[1] if len(a) == 2 else None)
        if not ok:
            print(motivo, file=sys.stderr)
        return 0 if ok else 1
    if cmd == "json" and not a:
        m = mapa()
        print(json.dumps({"fuente": _datos()[1], "cortadas": cortadas(), "estados": {r: estado(r) for r in sorted(m)},
                          "mapa": m, "nativas": {a: d for a, d in NATIVAS.items() if a not in m}}, ensure_ascii=False))
        return 0
    print("uso: apps_mono.py cortadas | estado <regla> | regla-de-dir <dir> | regla-de-rama <rama> | destino <regla> | "
          "en-mono <dir> | alcance-push <rama> <toplevel> | permiso-flota <rama> [<remote_sha>] | json", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        sys.exit(_cli(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception as ex:   # nunca un traceback: el que llama (gates, pre-push) lee el código
        print(f"apps_mono: error: {ex}", file=sys.stderr)
        sys.exit(1)
