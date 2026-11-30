#!/usr/bin/env python3
"""Talleres de encargos (30-nov, Juan: «tenemos 5 servidores kvm8 distribuye todo para que los 5 estén cargados
trabajando… quiero todos los servidores con agentes trabajando»).

hermes sigue siendo el cerebro: crea los encargos, elige, entrega, avisa, mergea y despliega. Un encargo de código de una
app del monorepo (encargo.py: taller_elegible) se OFRECE a los talleres (los VPS satélites jerry-3, jerry-4…). El taller
lo TOMA por su llave restringida, con el mismo modelo «pull» que las novedades (kanban-remoto <taller> → acá:
`talleres.py remoto <taller> encargo tomar | latido <id> | entregar <id>` y `bd-ro <args>`). Corre el agente con
claude-tarea en su copia del monorepo, abre el PR con el mismo guardia de push y DEVUELVE ENTREGA.json, AVANCE.md y la
evidencia. encargo.py, que sigue vivo en su unidad de hermes, espera y entrega como siempre; si el taller no lo toma,
deja de latir o falla, lo corre hermes.

Cola: state/talleres-cola.json (con state/talleres.lock): «ofertas», «tomados», «resultados» y «cortar».
Config: state/talleres.json = {"jerry-3": {"max": 3, "apps": ["accounts", …] o ["*"], "qa": false, "activo": true}, …}
(también envuelto en {"talleres": {…}}, como lo lee backlog.py; sin «apps», todas; «activo»: false lo apaga). Sin el archivo,
vacío o con state/talleres-off no se ofrece nada: todo corre en hermes como antes. «qa»: el taller tiene la cuenta de QA de
producción (las verificaciones «En producción» solo van a uno así).
30-nov (2.ª tanda): también los encargos SIN app que no necesitan nada solo de hermes (análisis, diagnósticos de
soporte, estimaciones, comparaciones; encargo.py decide). Viajan con sus adjuntos (subcarpeta adjuntos/, con tope). Una
oferta «lectura» es la que no debería abrir PR; un taller con "solo_lectura": true (Jerry 1.0, liviano: sin Docker ni
token de GitHub) solo toma esas y trae el monorepo de acá con «encargo monorepo [<sha que tiene>]» (bundle incremental).
Una oferta con «para» solo la toma ese taller («encargo tomar <id>», aunque esté apagado: es para probarlo en seco).
A mano: talleres.py estado | talleres.py poner <taller> <max>
"""
import subprocess
import base64
import contextlib
import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path

HOME = Path.home()
STATE = HOME / "pipeline" / "state"
BASE = HOME / "encargos"
BD_RO = HOME / "pipeline" / "bd-ro.py"
REPO = HOME / "repos" / "Funnelchat"
CONOCIMIENTO = HOME / "pipeline" / "conocimiento"   # notas de producto verificadas: viajan con cada encargo
SHA_RE = re.compile(r"[0-9a-f]{40}")
NOMBRE_RE = re.compile(r"jerry-[0-9]{1,2}")
ID_RE = re.compile(r"[0-9]{4}-[0-9]{6}-[a-z0-9-]{0,40}")
# lo que viaja al taller: los archivos de la carpeta del encargo (ENCARGO.md, AGENTS.md, AGREGADO.md, conversacion.txt,
# PROMPT-taller.md…) y de sus subcarpetas de un nivel (adjuntos/: imágenes, videos, PDF), menos los que son solo de hermes.
# Con algo que no cabe (o subcarpetas más hondas) el encargo no va a un taller (cabe()), así nada se pierde en silencio.
NO_VIAJA = {"estado.json", "encargo.log"}
VIAJA_MAX, VIAJA_TOTAL = 20 * 1024 * 1024, 48 * 1024 * 1024
DIR_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
ARCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ @+-]{0,99}")
# lo que vuelve: nunca pisa lo que hermes escribió (el pedido, su estado, su log); solo nombres simples, en la carpeta o
# en una subcarpeta, con tope de tamaño
NO_VUELVE = {"estado.json", "encargo.log", "ENCARGO.md", "AGREGADO.md", "AGENTS.md", "PROMPT-taller.md",
             "PROMPT-kiro.md", "conversacion.txt", "taller-estado.json"}
VUELVE_RE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9._-]{0,39}/)?(?:[A-Za-z0-9][A-Za-z0-9._ -]{0,99}|\.trazas\.tsv)")
VUELVE_MAX, VUELVE_TOTAL, VUELVE_N = 20 * 1024 * 1024, 100 * 1024 * 1024, 60
OFERTA_VENCE_S = 24 * 3600
RESULTADO_VENCE_S = 7 * 86400


def _ahora():
    return time.time()


@contextlib.contextmanager
def _lock():
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "talleres.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _leer(p, defecto):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return defecto


def _cola():
    c = _leer(STATE / "talleres-cola.json", {})
    c = c if isinstance(c, dict) else {}
    for k in ("ofertas", "tomados", "resultados", "cortar"):
        if not isinstance(c.get(k), dict):
            c[k] = {}
    return c


def _guardar(c):
    ahora = _ahora()   # limpieza: ofertas huérfanas (su proceso de hermes murió), resultados y cortes viejos
    c["ofertas"] = {k: v for k, v in c["ofertas"].items() if ahora - float(v.get("at") or 0) < OFERTA_VENCE_S}
    c["resultados"] = {k: v for k, v in c["resultados"].items() if ahora - float(v.get("at") or 0) < RESULTADO_VENCE_S}
    c["cortar"] = {k: v for k, v in c["cortar"].items() if ahora - float(v or 0) < 86400}
    tmp = STATE / ".talleres-cola.json.tmp"
    tmp.write_text(json.dumps(c, ensure_ascii=False))
    os.replace(tmp, STATE / "talleres-cola.json")


def config():
    """{taller: {"max": n, "apps": [...], "qa": bool}} de los talleres prendidos; {} con talleres-off o sin config."""
    if (STATE / "talleres-off").exists():
        return {}
    c = _leer(STATE / "talleres.json", {})
    if isinstance(c, dict) and isinstance(c.get("talleres"), dict):   # también envuelto: {"talleres": {…}}
        c = c["talleres"]
    out = {}
    for k, v in (c.items() if isinstance(c, dict) else []):
        try:
            mx = int(v.get("max") or 0) if isinstance(v, dict) else 0
        except (TypeError, ValueError):
            mx = 0
        if NOMBRE_RE.fullmatch(str(k)) and mx > 0 and v.get("activo") is not False and not v.get("apagado") \
                and not v.get("off") and not (STATE / f"taller-off-{k}").exists():
            apps = v.get("apps") if isinstance(v.get("apps"), list) else ["*"]
            out[k] = {"max": mx, "apps": [str(a) for a in apps], "qa": v.get("qa") is True,
                      "solo_lectura": v.get("solo_lectura") is True}
    return out


def _acepta(cfg, app, qa, lectura=False):
    """Sin app (None) solo con "*". Un taller solo_lectura toma solo ofertas «lectura» (que no abren PR)."""
    return ("*" in cfg["apps"] or (app is not None and app in cfg["apps"])) and (cfg["qa"] or not qa) \
        and (lectura or not cfg.get("solo_lectura"))


def _ocupados(c, taller):
    return sum(1 for v in c["tomados"].values() if v.get("taller") == taller)


def alguno_acepta(app, qa=False, lectura=False):
    return any(_acepta(v, app, qa, lectura) for v in config().values())


def hay_lugar(app, qa=False, lectura=False):
    c = _cola()
    return any(_acepta(v, app, qa, lectura) and _ocupados(c, k) < v["max"] for k, v in config().items())


def ofrecer(eid, app, prioridad, qa, modo, proyecto, titulo="", lectura=False, para=None):
    with _lock():
        c = _cola()
        if eid in c["tomados"]:
            return False
        c["cortar"].pop(eid, None)
        c["resultados"].pop(eid, None)
        c["ofertas"][eid] = {"app": app, "prio": bool(prioridad), "qa": bool(qa), "modo": modo, "proyecto": proyecto,
                             "titulo": str(titulo or "")[:200], "at": _ahora(), "lectura": bool(lectura),
                             **({"para": para} if para and NOMBRE_RE.fullmatch(str(para)) else {})}
        _guardar(c)
    return True


def estado(eid):
    """("ofrecido" | "tomado" | "resultado" | None, datos)."""
    c = _cola()
    for k in ("resultados", "tomados", "ofertas"):
        if eid in c[k]:
            return {"resultados": "resultado", "tomados": "tomado", "ofertas": "ofrecido"}[k], c[k][eid]
    return None, {}


def retirar(eid):
    """Saca la oferta para correrlo en hermes. False si ya lo tomó un taller (entonces hay que esperarlo)."""
    with _lock():
        c = _cola()
        if eid in c["tomados"]:
            return False
        if c["ofertas"].pop(eid, None) is not None:
            _guardar(c)
        return True


def cortar(eid):
    """El encargo de hermes se cortó (stop, cancelación): fuera de la oferta y, si un taller lo corre, que lo corte."""
    with _lock():
        c = _cola()
        c["ofertas"].pop(eid, None)
        t = (c["tomados"].get(eid) or {}).get("taller")
        if t:
            c["cortar"][eid] = _ahora()
        _guardar(c)
        return t


def volver_a_hermes(eid):
    """Sin latido o fuera de plazo: hermes lo corre él; el taller, en su próximo latido, lo corta."""
    with _lock():
        c = _cola()
        t = (c["tomados"].pop(eid, None) or {}).get("taller")
        if t:
            c["cortar"][eid] = _ahora()
        _guardar(c)
        return t


def consumir(eid):
    with _lock():
        c = _cola()
        r = c["resultados"].pop(eid, None)
        c["cortar"].pop(eid, None)
        _guardar(c)
        return r


# ---------------------------------------------------------------- lo que llama el taller (por kanban-remoto)

def _carpeta(eid):
    d = BASE / eid
    if not ID_RE.fullmatch(eid) or not d.is_dir() or d.is_symlink():
        return None
    return d


def _que_viaja(d):
    """[(nombre relativo, Path)] y si todo cabe: archivos sueltos y de subcarpetas de un nivel, con nombres simples y
    sin enlaces; False si algo no cabe en los topes, tiene un nombre raro o hay carpetas más hondas."""
    out, total, cabe_todo = [], 0, True
    for f in sorted(d.iterdir()):
        if f.name in NO_VIAJA or f.name.startswith(".") or f.is_symlink():
            continue
        if f.is_file():
            hijos = [(f.name, f)]
        elif f.is_dir() and DIR_RE.fullmatch(f.name):
            hijos = []
            for g in sorted(f.iterdir()):
                if g.name.startswith(".") or g.is_symlink():
                    continue
                if not g.is_file() or not ARCH_RE.fullmatch(g.name):
                    cabe_todo = False
                    continue
                hijos.append((f"{f.name}/{g.name}", g))
        else:
            cabe_todo = False
            continue
        for nombre, g in hijos:
            if "/" not in nombre and not ARCH_RE.fullmatch(nombre):
                cabe_todo = False
                continue
            n = g.stat().st_size
            if n > VIAJA_MAX or total + n > VIAJA_TOTAL:
                cabe_todo = False
                continue
            total += n
            out.append((nombre, g))
    return out, cabe_todo


def cabe(d):
    """True si toda la carpeta del encargo puede viajar a un taller (encargo.py no ofrece lo que no cabe)."""
    try:
        return _que_viaja(Path(d))[1]
    except OSError:
        return False


def _archivos_que_viajan(d):
    return {n: base64.b64encode(f.read_bytes()).decode() for n, f in _que_viaja(d)[0]}


def _conocimiento():
    out, total = {}, 0
    for f in sorted(CONOCIMIENTO.glob("*.md")) if CONOCIMIENTO.is_dir() else []:
        if f.is_symlink() or not ARCH_RE.fullmatch(f.name):
            continue
        b = f.read_bytes()
        total += len(b)
        if total > 1024 * 1024:
            break
        out[f.name] = base64.b64encode(b).decode()
    return out


def tomar(quien, solo=None):
    """La primera oferta que este taller acepta (prioridad, después la más vieja). Con «solo» (un id): esa oferta y solo
    si es «para» este taller; vale aunque el taller esté apagado (la prueba en seco de un taller nuevo)."""
    if (STATE / "stop-all").exists():
        return {}
    cfg = config().get(quien)
    if solo:
        cfg = cfg or {"max": 1, "apps": ["*"], "qa": False, "solo_lectura": False}
    elif not cfg:
        return {}
    with _lock():
        c = _cola()
        if not solo and _ocupados(c, quien) >= cfg["max"]:
            return {}
        orden = sorted(c["ofertas"].items(), key=lambda kv: (not kv[1].get("prio"), float(kv[1].get("at") or 0)))
        for eid, o in orden:
            if solo and (eid != solo or o.get("para") != quien):
                continue
            if o.get("para") and o.get("para") != quien:
                continue
            if not solo and not _acepta(cfg, o.get("app"), o.get("qa"), o.get("lectura")):
                continue
            d = _carpeta(eid)
            st = _leer(d / "estado.json", {}) if d else {}
            if not d or st.get("estado") != "en_cola" or not (d / "PROMPT-taller.md").is_file():
                c["ofertas"].pop(eid, None)   # su encargo ya no espera (cancelado, corrió en hermes…)
                continue
            c["ofertas"].pop(eid)
            c["tomados"][eid] = {"taller": quien, "at": _ahora(), "latido": _ahora(), "app": o.get("app")}
            _guardar(c)
            return {"id": eid, "titulo": o.get("titulo"), "app": o.get("app"), "modo": o.get("modo") or {},
                    "proyecto": o.get("proyecto"), "lectura": bool(o.get("lectura")),
                    "archivos": _archivos_que_viajan(d), "conocimiento": _conocimiento()}
        _guardar(c)
    return {}


def latido(quien, eid, avance=b""):
    """El taller sigue con el encargo. Trae su AVANCE.md (así «cómo va» en hermes lo ve) y se lleva AGREGADO.md."""
    d = _carpeta(eid)
    with _lock():
        c = _cola()
        t = c["tomados"].get(eid)
        if not d or not t or t.get("taller") != quien or eid in c["cortar"]:
            return {"seguir": False}
        t["latido"] = _ahora()
        _guardar(c)
        if avance and len(avance) <= 300_000 and not (d / "AVANCE.md").is_symlink():
            tmp = d / ".AVANCE.md.taller-tmp"
            tmp.write_bytes(avance)
            os.replace(tmp, d / "AVANCE.md")
    ag = d / "AGREGADO.md" if d else None
    agregado = base64.b64encode(ag.read_bytes()).decode() if ag and ag.is_file() and not ag.is_symlink() else ""
    return {"seguir": True, "agregado": agregado}


def _destino_valido(d, nombre):
    if not isinstance(nombre, str) or not VUELVE_RE.fullmatch(nombre) or ".." in nombre:
        return None
    base = nombre.split("/")[-1]
    if base in NO_VUELVE or (base.startswith(".") and nombre != ".trazas.tsv"):
        return None
    p = d / nombre
    if p.parent != d and (p.parent.is_symlink() or (p.parent.exists() and not p.parent.is_dir())):
        return None
    if p.is_symlink():
        return None
    return p


def entregar(quien, eid, crudo):
    """Escribe lo que devolvió el taller (todo con el lock: si hermes lo dio por perdido y lo corre él, no se pisa nada)."""
    try:
        datos = json.loads(crudo)
        assert isinstance(datos, dict) and isinstance(datos.get("archivos") or {}, dict)
    except Exception:
        raise ValueError("entrega ilegible")
    d = _carpeta(eid)
    with _lock():
        c = _cola()
        if not d or (c["tomados"].get(eid) or {}).get("taller") != quien:
            raise ValueError("ese encargo no está corriendo en este taller (hermes ya no lo espera)")
        escritos, total = [], 0
        for nombre, b64 in list((datos.get("archivos") or {}).items())[:VUELVE_N]:
            p = _destino_valido(d, nombre)
            if p is None or not isinstance(b64, str):
                continue
            try:
                b = base64.b64decode(b64, validate=True)
            except Exception:
                continue
            if len(b) > VUELVE_MAX or total + len(b) > VUELVE_TOTAL:
                continue
            total += len(b)
            p.parent.mkdir(exist_ok=True)
            tmp = p.with_name(f".{p.name}.taller-tmp")
            tmp.write_bytes(b)
            os.replace(tmp, p)
            escritos.append(nombre)
        fin = datos.get("estado") if datos.get("estado") in ("terminado", "devuelto", "error") else "error"
        c["tomados"].pop(eid)
        c["resultados"][eid] = {"taller": quien, "estado": fin, "motivo": str(datos.get("motivo") or "")[:300],
                                "intentos": [i for i in (datos.get("intentos") or []) if isinstance(i, dict)][:12],
                                "archivos": escritos, "at": _ahora()}
        _guardar(c)
    return escritos


def monorepo(base=""):
    """Bundle de git con origin/main del monorepo de hermes (después de un fetch corto), por stdout: incremental desde
    «base» si hermes la tiene y es ancestro; si no, completo. Nada (y sale 0) si el taller ya está al día."""
    def git(*args, t=300, **kw):
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, timeout=t, **kw)
    try:
        git("fetch", "-q", "origin", "main", t=120)
    except Exception:
        pass   # sin fetch: va lo que hermes ya tiene
    ref = "refs/remotes/origin/main"
    head = git("rev-parse", ref).stdout.decode().strip()
    if not SHA_RE.fullmatch(head):
        sys.exit("hermes no tiene origin/main")
    if base == head:
        return 0
    rango = [ref]
    if base and SHA_RE.fullmatch(base) and git("merge-base", "--is-ancestor", base, ref).returncode == 0:
        rango = [ref, f"^{base}"]
    sys.stdout.flush()
    r = subprocess.run(["git", "-C", str(REPO), "bundle", "create", "-q", "-", *rango], stdout=sys.stdout.buffer,
                       stderr=subprocess.PIPE, timeout=1800)
    if r.returncode:
        sys.exit("no pude armar el bundle: " + r.stderr.decode(errors="replace")[-200:])
    return 0


def remoto(quien, a):
    """Verbos del taller (kanban-remoto <taller> los pasa tal cual). Sale con 0 y JSON por stdout, o con un error."""
    if not NOMBRE_RE.fullmatch(quien or ""):
        sys.exit("taller sin nombre válido")
    if a[:1] == ["bd-ro"]:   # la lectura de producción corre acá, con las reglas y el tope de bd-ro.py
        os.execv(sys.executable, [sys.executable, str(BD_RO), *a[1:]])
    if a == ["encargo", "tomar"] or (len(a) == 3 and a[:2] == ["encargo", "tomar"] and ID_RE.fullmatch(a[2])):
        print(json.dumps(tomar(quien, a[2] if len(a) == 3 else None), ensure_ascii=False))
        return 0
    if a[:2] == ["encargo", "monorepo"] and len(a) <= 3 and (len(a) == 2 or SHA_RE.fullmatch(a[2])):
        return monorepo(a[2] if len(a) == 3 else "")
    if len(a) == 3 and a[:2] == ["encargo", "latido"] and ID_RE.fullmatch(a[2]):
        print(json.dumps(latido(quien, a[2], sys.stdin.buffer.read(300_001))))
        return 0
    if len(a) == 3 and a[:2] == ["encargo", "entregar"] and ID_RE.fullmatch(a[2]):
        crudo = sys.stdin.buffer.read(VUELVE_TOTAL * 2)
        try:
            print("ok " + " ".join(entregar(quien, a[2], crudo)))
        except ValueError as x:
            sys.exit(str(x))
        return 0
    sys.exit("verbo de taller no permitido")


def ver():
    c, cfg = _cola(), config()
    print("talleres:", json.dumps(cfg, ensure_ascii=False) if cfg else "ninguno prendido (state/talleres.json)")
    for t in sorted(set(cfg) | {v.get("taller") for v in c["tomados"].values()}):
        ids = [k for k, v in c["tomados"].items() if v.get("taller") == t]
        print(f"  {t}: {len(ids)} corriendo " + " ".join(ids))
    print(f"ofrecidos: {len(c['ofertas'])} · resultados sin leer: {len(c['resultados'])} · por cortar: {len(c['cortar'])}")


def poner(taller, n):
    if not NOMBRE_RE.fullmatch(taller):
        sys.exit("nombre de taller inválido")
    with _lock():
        c = _leer(STATE / "talleres.json", {})
        c = c if isinstance(c, dict) else {}
        dentro = c["talleres"] if isinstance(c.get("talleres"), dict) else c
        dentro.setdefault(taller, {"apps": ["*"], "qa": False})["max"] = int(n)
        tmp = STATE / ".talleres.json.tmp"
        tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1))
        os.replace(tmp, STATE / "talleres.json")
    ver()


def main(argv):
    if len(argv) >= 3 and argv[0] == "remoto":
        return remoto(argv[1], argv[2:])
    if argv[:1] == ["estado"]:
        ver()
        return 0
    if len(argv) == 3 and argv[0] == "poner":
        poner(argv[1], argv[2])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
