"""Común a bateria-instabox.py y refrescar-snapshots-instabox.py.

Batería completa de tests del back de una app del monorepo, repartida en máquinas de Instabox.
Aquí van: la CLI de Instabox (envoltorio), git del lado de hermes, el reparto de archivos en shards,
el phpunit.xml de cada shard, la lectura del log TeamCity y la clasificación de los rojos.
Sin dependencias fuera de la biblioteca estándar.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

AQUI = Path(__file__).resolve().parent
# Estado propio (tiempos aprendidos, líneas base, corridas). Se puede mover con BATERIA_ESTADO.
ESTADO = Path(os.environ.get("BATERIA_ESTADO", str(Path.home() / "pipeline" / "state" / "bateria")))   # 27-nov: instalada en ~/pipeline/bateria
MAX_MAQUINAS = int(os.environ.get("BATERIA_MAX_MAQUINAS", "5"))
REPO_DEFECTO = Path(os.environ.get("BATERIA_REPO", str(Path.home() / "repos" / "Funnelchat")))

# Cada app: dónde está su back en el monorepo, qué snapshot usar si no hay uno `bat-<app>-*`
# (y en qué commit quedó ese snapshot) y el tamaño de máquina. Lo que cambia por app en la máquina
# (bases, variables, comando de tests) está en maquina.sh.
APPS: dict[str, dict] = {
    "accounts": {
        "back": "apps/accounts/back",
        "snapshot_base": "acc-agentes-18nov-b",
        "commit_base": "d9823025e80a0cd1fcd52aac10de1e798aaacf7e",
        "vcpus": 8,
        "mem": 16384,
    },
    "conversations": {
        "back": "apps/conversations/back",
        # Segundos por archivo que mide la app para el reparto de su CI (los aprendidos ganan).
        "tiempos_app": "tests/ci/test-timings.json",
        "snapshot_base": "conv-agentes-18nov-b",
        "commit_base": "d9823025e80a0cd1fcd52aac10de1e798aaacf7e",
        "vcpus": 8,
        "mem": 16384,
    },
}

RE_SNAPSHOT = r"^bat-{app}-(\d{{6}})(-[a-z])?$"
RE_COMMIT_DESC = re.compile(r"\bmain=([0-9a-f]{40})\b")


class ErrorBateria(Exception):
    """Falla de la herramienta (no de los tests): Instabox, git, una máquina que no respondió."""


class SinCupo(ErrorBateria):
    """No hay lugar para más máquinas `uso=bateria` dentro del tope."""


# ---------------------------------------------------------------------------------------------
# Utilidades


def ahora() -> float:
    return time.monotonic()


def hms(segundos: float | None) -> str:
    if segundos is None:
        return "—"
    s = int(round(segundos))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def primer_json(texto: str):
    """Primer valor JSON de una salida (la CLI puede dejar avisos después)."""
    texto = texto.strip()
    if not texto:
        raise ValueError("salida vacía")
    inicio = min((i for i in (texto.find("{"), texto.find("[")) if i >= 0), default=-1)
    if inicio < 0:
        raise ValueError("sin JSON")
    valor, _ = json.JSONDecoder().raw_decode(texto[inicio:])
    return valor


def cargar_env_instabox(ruta: Path | None = None) -> dict[str, str]:
    """Entorno para la CLI: el de este proceso más ~/.config/instabox/env (líneas `export K=V`).

    Nunca se imprime: trae la clave de la API.
    """
    env = dict(os.environ)
    ruta = ruta or Path.home() / ".config" / "instabox" / "env"
    if ruta.is_file():
        # Se carga con bash (puede traer `$(cat …)`) y se leen solo las INSTABOX_*; nada se imprime.
        p = subprocess.run(
            ["bash", "-c", 'set -a; . "$1" >/dev/null 2>&1; env -0', "cargar", str(ruta)],
            capture_output=True, timeout=30,
        )
        for par in p.stdout.decode(errors="replace").split("\0"):
            clave, sep, valor = par.partition("=")
            if sep and clave.startswith("INSTABOX_"):
                env[clave] = valor
    extra = str(Path.home() / ".npm-global" / "bin")
    if extra not in env.get("PATH", "").split(":"):
        env["PATH"] = extra + ":" + env.get("PATH", "")
    env.setdefault("INSTABOX_NO_TELEMETRY", "1")
    return env


@contextlib.contextmanager
def candado(ruta: Path):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# ---------------------------------------------------------------------------------------------
# Instabox


class Instabox:
    """Envoltorio mínimo de la CLI. Las pruebas lo cambian por uno falso con los mismos métodos."""

    def __init__(self, binario: str = "instabox", env: dict[str, str] | None = None):
        self.binario = binario
        self.env = env if env is not None else cargar_env_instabox()

    def _correr(self, args: list[str], timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess:
        try:
            p = subprocess.run(
                [self.binario, *args], capture_output=True, text=True, timeout=timeout, env=self.env
            )
        except subprocess.TimeoutExpired as e:
            raise ErrorBateria(f"instabox {args[0]}: no respondió en {timeout:.0f} s") from e
        if check and p.returncode != 0:
            raise ErrorBateria(f"instabox {' '.join(args[:2])}: código {p.returncode}: {_corto(p.stderr or p.stdout)}")
        return p

    def snapshots(self) -> list[dict]:
        return primer_json(self._correr(["snapshot", "ls", "--json"]).stdout)

    def maquinas(self, meta: dict[str, str] | None = None) -> list[dict]:
        args = ["ls", "--json"]
        for k, v in (meta or {}).items():
            args += ["--meta", f"{k}={v}"]
        return primer_json(self._correr(args).stdout)

    def crear(self, nombre: str, snapshot: str, vcpus: int, mem: int, borrar_en: str, meta: dict[str, str]) -> dict:
        args = [
            "create", "--name", nombre, "--snapshot", snapshot, "--vcpus", str(vcpus), "--mem-mib", str(mem),
            "--auto-suspend", "5m", "--delete-after", borrar_en, "--ready-timeout", "5m", "--json",
        ]
        for k, v in meta.items():
            args += ["--meta", f"{k}={v}"]
        return primer_json(self._correr(args, timeout=420).stdout)

    def borrar(self, nombre: str) -> None:
        self._correr(["rm", nombre, "--yes"], timeout=180)

    def push(self, nombre: str, local: Path, remoto: str) -> None:
        self._correr(["push", "-p", nombre, str(local), remoto], timeout=600)

    def pull(self, nombre: str, remoto: str, local: Path) -> None:
        self._correr(["pull", nombre, remoto, str(local)], timeout=600)

    def exec(self, nombre: str, comando: str, timeout: int = 60, check: bool = True) -> subprocess.CompletedProcess:
        return self._correr(["exec", nombre, "--timeout", str(timeout), "--", comando], timeout=timeout + 60, check=check)

    def exec_fondo(self, nombre: str, comando: str) -> str:
        p = self._correr(["exec", "--background", nombre, "--json", "--", comando])
        try:
            return str(primer_json(p.stdout).get("jobId", ""))
        except ValueError:
            return p.stdout.strip()

    def guardar_snapshot(self, maquina: str, nombre: str, descripcion: str) -> None:
        self._correr(
            ["snapshot", "save", maquina, "--name", nombre, "--description", descripcion, "--no-wait", "--json"],
            timeout=300,
        )

    def borrar_snapshot(self, nombre: str) -> None:
        self._correr(["snapshot", "rm", nombre, "--yes"], timeout=180)


def _corto(texto: str, n: int = 300) -> str:
    texto = " ".join((texto or "").split())
    texto = re.sub(r"instabox [0-9.+a-z]+ is outdated[^.]*\.?[^:]*: run instabox update", "", texto).strip()
    return texto[:n]


def elegir_snapshot(ib, app: str, existe_commit) -> tuple[str, str, str]:
    """(snapshot, commit en el que quedó, origen) para crear las máquinas de `app`.

    Prefiere el `bat-<app>-AAMMDD` listo más nuevo cuyo commit (`main=<sha>` en la descripción) esté
    en el repo local (hace falta para armar el bundle). Si no hay ninguno, el snapshot base de APPS.
    """
    cfg = APPS[app]
    patron = re.compile(RE_SNAPSHOT.format(app=re.escape(app)))
    candidatos = []
    for s in ib.snapshots():
        if not patron.match(s.get("name", "")) or s.get("status") != "ready":
            continue
        m = RE_COMMIT_DESC.search(s.get("description") or "")
        if m:
            candidatos.append((s.get("createdAt", ""), s["name"], m.group(1)))
    for _, nombre, commit in sorted(candidatos, reverse=True):
        if existe_commit(commit):
            return nombre, commit, "refrescado"
    return cfg["snapshot_base"], cfg["commit_base"], "base"


def reservar_cupo(ib, n: int, espera_max: float, aviso=print, dormir=time.sleep) -> None:
    """Espera hasta que haya lugar para `n` máquinas `uso=bateria` más, sin pasar MAX_MAQUINAS.

    Se llama dentro de `candado(ESTADO / ".cupo.lock")` y se crean las máquinas sin soltarlo: así dos
    corridas de hermes no cuentan a la vez y se pasan del tope.
    """
    if n > MAX_MAQUINAS:
        raise SinCupo(f"pediste {n} máquinas y el tope es {MAX_MAQUINAS} (BATERIA_MAX_MAQUINAS)")
    limite = ahora() + espera_max
    avisado = False
    while True:
        vivas = [m for m in ib.maquinas({"uso": "bateria"}) if m.get("state") not in ("deleted", "deleting")]
        if len(vivas) + n <= MAX_MAQUINAS:
            return
        if ahora() >= limite:
            raise SinCupo(
                f"hay {len(vivas)} máquinas de batería vivas y el tope es {MAX_MAQUINAS}: "
                f"no entran {n} más tras esperar {hms(espera_max)}"
            )
        if not avisado:
            aviso(f"esperando cupo: {len(vivas)} máquinas de batería vivas, tope {MAX_MAQUINAS}")
            avisado = True
        dormir(15)


# ---------------------------------------------------------------------------------------------
# git (del lado de hermes)


def git(repo: Path, *args: str, check: bool = True, env: dict | None = None, entrada: bytes | None = None) -> str:
    p = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, env=env, input=entrada
    )
    if check and p.returncode != 0:
        raise ErrorBateria(f"git {' '.join(args[:3])}: {p.stderr.decode(errors='replace').strip()[:300]}")
    return p.stdout.decode(errors="replace").strip()


def existe_commit(repo: Path, sha: str) -> bool:
    return subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True
    ).returncode == 0


def hace_falta_bundle(wt: Path, base: str) -> bool:
    """False si HEAD ya está en la historia de `base` (la máquina lo tiene sin bundle)."""
    return subprocess.run(
        ["git", "-C", str(wt), "merge-base", "--is-ancestor", "HEAD", base], capture_output=True
    ).returncode != 0


def crear_bundle(wt: Path, base: str, salida: Path) -> None:
    """Bundle con HEAD del worktree y lo que le falta a `base` (sin tocar refs del repo)."""
    git(wt, "bundle", "create", "-q", str(salida), "HEAD", f"^{base}")


def cambios_sin_commitear(wt: Path, parche: Path, nuevos_tgz: Path) -> tuple[int, int]:
    """Parche (binario) de lo que difiere de HEAD y un .tgz con los archivos nuevos no ignorados.

    No toca el índice ni el worktree. Devuelve (bytes del parche, cantidad de archivos nuevos).
    """
    p = subprocess.run(["git", "-C", str(wt), "diff", "--binary", "HEAD"], capture_output=True)
    if p.returncode != 0:
        raise ErrorBateria("git diff HEAD falló")
    parche.write_bytes(p.stdout)
    nuevos = [
        x for x in git(wt, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if x
    ]
    if nuevos:
        lista = nuevos_tgz.with_suffix(".lista")
        lista.write_text("\0".join(nuevos))
        subprocess.run(
            ["tar", "-czf", str(nuevos_tgz), "-C", str(wt), "--null", "-T", str(lista)], check=True
        )
        lista.unlink()
    return len(p.stdout), len(nuevos)


def archivos_tests_disco(wt: Path, back: str) -> list[str]:
    """Como archivos_tests, pero de lo que hay en disco (para --con-cambios)."""
    base = wt / back
    res = []
    for sub in ("tests/Unit", "tests/Feature"):
        for p in (base / sub).rglob("*Test.php"):
            if p.is_file():
                res.append(str(p.relative_to(base)))
    return sorted(res)


def archivos_tests(wt: Path, rev: str, back: str) -> list[str]:
    """Archivos *Test.php de tests/Unit y tests/Feature en `rev`, relativos a back/."""
    salida = git(wt, "ls-tree", "-r", "--name-only", rev, "--", f"{back}/tests/Unit", f"{back}/tests/Feature")
    pre = back.rstrip("/") + "/"
    return sorted(l[len(pre) :] for l in salida.splitlines() if l.endswith("Test.php") and l.startswith(pre))


def tamanos(wt: Path, rev: str, back: str) -> dict[str, int]:
    salida = git(wt, "ls-tree", "-r", "-l", rev, "--", f"{back}/tests")
    pre = back.rstrip("/") + "/"
    res = {}
    for l in salida.splitlines():
        meta, _, ruta = l.partition("\t")
        partes = meta.split()
        if len(partes) == 4 and partes[3].isdigit() and ruta.startswith(pre):
            res[ruta[len(pre) :]] = int(partes[3])
    return res


def mostrar(wt: Path, rev: str, ruta: str) -> str | None:
    p = subprocess.run(["git", "-C", str(wt), "show", f"{rev}:{ruta}"], capture_output=True)
    return p.stdout.decode(errors="replace") if p.returncode == 0 else None


def cambio(wt: Path, a: str, b: str, ruta: str) -> bool:
    return subprocess.run(["git", "-C", str(wt), "diff", "--quiet", a, b, "--", ruta]).returncode != 0


RE_FUNCION = re.compile(r"^function\s+&?\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.M)
RE_NAMESPACE = re.compile(r"^namespace\s+([^;{\s]+)\s*[;{]", re.M)


def funciones_globales(fuentes: dict[str, str]) -> dict[str, list[str]]:
    """Funciones declaradas sin condición en el nivel superior de cada archivo: nombre -> archivos.

    Dos archivos de test que declaran la misma función global no pueden cargarse en el mismo proceso
    (fatal «Cannot redeclare function»): Pest carga todos los archivos de la corrida antes de empezar.
    Las declaradas con sangría (p. ej. dentro de `if (! function_exists(...))`) no cuentan.
    """
    res: dict[str, list[str]] = {}
    for archivo, texto in fuentes.items():
        ns = RE_NAMESPACE.search(texto)
        prefijo = (ns.group(1) + "\\") if ns else ""
        for m in RE_FUNCION.finditer(texto):
            res.setdefault((prefijo + m.group(1)).lower(), []).append(archivo)
    return {k: sorted(set(v)) for k, v in res.items() if len(set(v)) > 1}


def fuentes_con_funciones(wt: Path, rev: str, back: str) -> dict[str, str]:
    """Por archivo de tests, sus líneas `namespace …` y `function …` del nivel superior (un git grep)."""
    p = subprocess.run(
        ["git", "-C", str(wt), "grep", "-h", "--full-name", "-E", "--null", "-e", r"^function\s",
         "-e", r"^namespace\s", "-H", rev, "--", f"{back}/tests"],
        capture_output=True,
    )
    pre = f"{rev}:{back.rstrip('/')}/"
    lineas: dict[str, list[str]] = {}
    for l in p.stdout.decode(errors="replace").splitlines():
        ruta, sep, texto = l.partition("\0")
        if not sep or not ruta.startswith(pre) or not ruta.endswith(".php"):
            continue
        lineas.setdefault(ruta[len(pre) :], []).append(texto)
    return {r: "\n".join(ls) + "\n" for r, ls in lineas.items() if any(x.startswith("function") for x in ls)}


# ---------------------------------------------------------------------------------------------
# Reparto en shards y phpunit.xml


def pesos_archivos(archivos: list[str], tiempos: dict[str, float], tamanos_: dict[str, int]) -> dict[str, float]:
    """Segundos estimados por archivo: los medidos; si no, por tamaño con la escala de los medidos."""
    medidos = {a: float(tiempos[a]) for a in archivos if isinstance(tiempos.get(a), (int, float))}
    escala = None
    pares = [(medidos[a], tamanos_[a]) for a in medidos if tamanos_.get(a)]
    if len(pares) >= 20:
        escala = sum(t for t, _ in pares) / max(1, sum(b for _, b in pares))
    mediana = statistics.median(medidos.values()) if medidos else 1.0
    pesos = {}
    for a in archivos:
        if a in medidos:
            p = medidos[a]
        elif escala is not None and tamanos_.get(a):
            p = tamanos_[a] * escala
        elif not medidos and tamanos_.get(a):
            p = tamanos_[a] / 2000.0  # sin ninguna medición: ~2 KB por segundo, solo para ordenar
        else:
            p = mediana
        pesos[a] = max(0.2, p)
    return pesos


def repartir(pesos: dict[str, float], n: int, conflictos: dict[str, list[str]] | None = None) -> list[list[str]]:
    """Reparte los archivos en `n` shards de peso parecido (el más pesado primero, al más liviano).

    Dos archivos que declaran la misma función global van a shards distintos si se puede.
    Cada shard queda ordenado del más pesado al más liviano: paratest da los archivos a sus procesos
    en ese orden, y así un archivo largo no queda solo al final. Determinista.
    """
    if n < 1:
        raise ValueError("n debe ser al menos 1")
    choca: dict[str, set[str]] = {}
    for archivos in (conflictos or {}).values():
        for a in archivos:
            choca.setdefault(a, set()).update(x for x in archivos if x != a)
    carga = [0.0] * n
    shards: list[list[str]] = [[] for _ in range(n)]
    en: dict[str, int] = {}
    for archivo in sorted(pesos, key=lambda a: (-pesos[a], a)):
        prohibidos = {en[x] for x in choca.get(archivo, ()) if x in en}
        opciones = [i for i in range(n) if i not in prohibidos] or list(range(n))
        i = min(opciones, key=lambda k: (carga[k], k))
        carga[i] += pesos[archivo]
        shards[i].append(archivo)
        en[archivo] = i
    return shards


def separar_por_conflictos(
    archivos: list[str], conflictos: dict[str, list[str]], pesos: dict[str, float] | None = None
) -> list[list[str]]:
    """Grupos mínimos de archivos sin dos que declaren la misma función (para una corrida en una máquina).

    Con `pesos` (segundos por archivo), cada grupo va del más pesado al más liviano, como los shards.
    """
    pesos = {a: (pesos or {}).get(a, 1.0) for a in archivos}
    n = 1
    while True:
        grupos = repartir(pesos, n, conflictos)
        if not _hay_choque(grupos, conflictos) or n >= 8:
            return [g for g in grupos if g]
        n += 1


def _hay_choque(grupos: list[list[str]], conflictos: dict[str, list[str]]) -> bool:
    for g in grupos:
        s = set(g)
        for archivos in conflictos.values():
            if len(s.intersection(archivos)) > 1:
                return True
    return False


def _esc(texto: str) -> str:
    return texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def phpunit_shard(phpunit_xml: str, archivos: list[str], nombre: str = "bateria") -> str:
    """Copia de phpunit.xml con una sola testsuite: la lista de archivos (uno por línea).

    Conserva bootstrap, <php>, grupos excluidos y comentarios; cambia solo <testsuites> y el
    defaultTestSuite.
    """
    bloque = "<testsuites>\n        <testsuite name=\"%s\">\n%s        </testsuite>\n    </testsuites>" % (
        _esc(nombre),
        "".join(f"            <file>{_esc(a)}</file>\n" for a in archivos),
    )
    nuevo, cuantos = re.subn(r"<testsuites\b.*?</testsuites>", lambda _: bloque, phpunit_xml, count=1, flags=re.S)
    if cuantos != 1:
        raise ErrorBateria("phpunit.xml sin <testsuites>")

    def raiz(m: re.Match) -> str:
        etiqueta = m.group(0)
        if re.search(r"\bdefaultTestSuite\s*=", etiqueta):
            return re.sub(r'\bdefaultTestSuite\s*=\s*"[^"]*"', f'defaultTestSuite="{_esc(nombre)}"', etiqueta)
        return etiqueta[:-1].rstrip() + f'\n         defaultTestSuite="{_esc(nombre)}">'

    nuevo, cuantos = re.subn(r"<phpunit\b[^>]*>", raiz, nuevo, count=1)
    if cuantos != 1:
        raise ErrorBateria("phpunit.xml sin <phpunit>")
    return nuevo


# ---------------------------------------------------------------------------------------------
# Log TeamCity (el mismo criterio que tests/ci/compare-failures.php de las apps)

RE_ATRIB = {}


def _atrib(linea: str, nombre: str) -> str | None:
    rx = RE_ATRIB.get(nombre)
    if rx is None:
        rx = RE_ATRIB[nombre] = re.compile(r" %s='((?:[^'|]|\|.)*)'" % re.escape(nombre))
    m = rx.search(linea)
    if not m:
        return None
    v = m.group(1)
    for a, b in (("|'", "'"), ("|n", "\n"), ("|r", "\r"), ("|[", "["), ("|]", "]"), ("||", "|")):
        v = v.replace(a, b)
    return v


RE_ARCHIVO_HINT = re.compile(r"::\\(?:P\\)?Tests\\(.+?)::")


@dataclass
class Resultado:
    terminados: int = 0
    fallidos: set[str] = field(default_factory=set)
    mensajes: dict[str, str] = field(default_factory=dict)
    segundos_por_archivo: dict[str, float] = field(default_factory=dict)

    def sumar(self, otro: "Resultado") -> None:
        self.terminados += otro.terminados
        self.fallidos |= otro.fallidos
        for k, v in otro.mensajes.items():
            self.mensajes.setdefault(k, v)
        for k, v in otro.segundos_por_archivo.items():
            self.segundos_por_archivo[k] = self.segundos_por_archivo.get(k, 0.0) + v


def leer_teamcity(texto: str) -> Resultado:
    """Tests terminados, rojos («archivo::test», como known-failures.txt) y segundos por archivo."""
    r = Resultado()
    archivo_de: dict[str, str] = {}
    for linea in texto.splitlines():
        if not linea.startswith("##teamcity["):
            continue
        flujo = _atrib(linea, "flowId") or ""
        if linea.startswith("##teamcity[testStarted "):
            m = RE_ARCHIVO_HINT.search(_atrib(linea, "locationHint") or "")
            archivo_de[flujo] = "tests/" + m.group(1).replace("\\", "/") + ".php" if m else "tests/?"
        elif linea.startswith("##teamcity[testFinished "):
            r.terminados += 1
            archivo = archivo_de.get(flujo, "tests/?")
            try:
                ms = float(_atrib(linea, "duration") or 0)
            except ValueError:
                ms = 0.0
            r.segundos_por_archivo[archivo] = r.segundos_por_archivo.get(archivo, 0.0) + ms / 1000.0
        elif linea.startswith("##teamcity[testFailed "):
            clave = f"{archivo_de.get(flujo, 'tests/?')}::{_atrib(linea, 'name')}"
            r.fallidos.add(clave)
            if clave not in r.mensajes:
                r.mensajes[clave] = (_atrib(linea, "message") or "").strip().splitlines()[0][:300] if (
                    _atrib(linea, "message") or ""
                ).strip() else ""
    return r


def leer_lista(texto: str | None) -> set[str]:
    """Líneas de una lista de rojos (known-failures.txt o línea base), sin comentarios ni vacías."""
    if not texto:
        return set()
    return {l.strip() for l in texto.splitlines() if l.strip() and not l.strip().startswith("#")}


def archivo_de(clave: str) -> str:
    return clave.split("::", 1)[0]


# ---------------------------------------------------------------------------------------------
# Tiempos aprendidos


def ruta_tiempos(app: str) -> Path:
    return ESTADO / "tiempos" / f"{app}.json"


def tiempos_conocidos(app: str, repo: Path, rev: str) -> dict[str, float]:
    """Segundos por archivo: los que trae la app en `rev` (si tiene, p. ej. conversations) y encima los
    medidos por la batería en hermes."""
    cfg = APPS[app]
    extra: dict[str, float] = {}
    if cfg.get("tiempos_app"):
        texto = mostrar(repo, rev, f"{cfg['back']}/{cfg['tiempos_app']}")
        if texto:
            try:
                extra = {k: float(v) for k, v in json.loads(texto).items()}
            except (ValueError, AttributeError, TypeError):
                extra = {}
    return cargar_tiempos(app, extra)


def cargar_tiempos(app: str, extra: dict[str, float] | None = None) -> dict[str, float]:
    res = dict(extra or {})
    ruta = ruta_tiempos(app)
    if ruta.is_file():
        try:
            res.update({k: float(v) for k, v in json.loads(ruta.read_text()).items()})
        except (ValueError, AttributeError):
            pass
    return res


def guardar_tiempos(app: str, medidos: dict[str, float]) -> None:
    """Mezcla los segundos medidos por archivo con los guardados (gana lo medido ahora)."""
    medidos = {k: round(v, 2) for k, v in medidos.items() if k.startswith("tests/") and k != "tests/?"}
    if not medidos:
        return
    ruta = ruta_tiempos(app)
    with candado(ruta.with_suffix(".lock")):
        previo = {}
        if ruta.is_file():
            try:
                previo = json.loads(ruta.read_text())
            except ValueError:
                previo = {}
        previo.update(medidos)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sorted(previo.items())), indent=0) + "\n")
        tmp.replace(ruta)


def ruta_linea_base(snapshot: str) -> Path:
    return ESTADO / "lineas-base" / f"{snapshot}.txt"


RE_DIR_CORRIDA = re.compile(r"^\d{8}-\d{6}-[a-z0-9-]+$")


def aligerar_corrida(d: Path) -> None:
    """Borra de una corrida lo que pesa y ya no sirve: el bundle y los .tgz que ya se extrajeron."""
    for f in [d / "codigo.bundle", *d.glob("*.tgz")]:
        with contextlib.suppress(OSError):
            f.unlink()


def podar(directorio: Path, dias: float, ahora_: float | None = None) -> list[str]:
    """Borra las carpetas de corridas (AAAAMMDD-HHMMSS-...) de más de `dias` días. Devuelve sus nombres."""
    if not directorio.is_dir():
        return []
    limite = (ahora_ if ahora_ is not None else time.time()) - dias * 86400
    borradas = []
    for d in sorted(directorio.iterdir()):
        if d.is_dir() and not d.is_symlink() and RE_DIR_CORRIDA.match(d.name) and d.stat().st_mtime < limite:
            shutil.rmtree(d, ignore_errors=True)
            borradas.append(d.name)
    return borradas


def log(msg: str, archivo: Path | None = None) -> None:
    linea = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(linea, flush=True)
    if archivo is not None:
        with open(archivo, "a") as f:
            f.write(linea + "\n")


def eprint(*a) -> None:
    print(*a, file=sys.stderr, flush=True)
