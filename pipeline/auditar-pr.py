#!/usr/bin/env python3
"""auditar-pr.py <N> [--forzar] [--seco]

28-nov (Juan: «termina de completar … el atacante, auditor…»; mapa de agentes: el Auditor «compara la suite de main contra la
del PR»). El AUDITOR determinista (sin LLM) en el camino rápido del monorepo. Lo lanza pasada-prs.py apenas aparece un PR de
Jerry, en paralelo con el CI; tarda segundos. Mira el diff del PR contra su merge-base con origin/main:
  1. auditor.py (el de la línea vieja, ya probado con el set de evaluación) sobre la carpeta de la app: test borrado, skip o
     xfail agregado, migración existente editada, dependencia que baja de versión (bloquean); pérdida neta de aserciones,
     migración destructiva, rutas de API quitadas, constructor de job cambiado, dependencias nuevas, silenciar errores,
     control de acceso solo en el front, tests que no prueban el cambio (avisos);
  2. la suite de main contra la del PR en TODAS las apps (PHP/Pest y PHPUnit, JS/TS vitest y jest, Python pytest, Go): casos
     de prueba que desaparecen (bloquea si la suite queda con menos casos), skip/only/todo/xfail/fixme agregados (bloquea),
     saltos condicionales, aserciones perdidas, exclusiones nuevas en la configuración de pruebas y código sin pruebas (avisos).
No hace falta checkout: trabaja sobre los objetos de git del clon (~/repos/Funnelchat, head en refs/pr-auditor/<N>), con un
worktree --no-checkout que se borra al terminar.

Veredicto atado al sha del head: state/auditor-pr/pr-<N>-<sha12>.json
  {"pr", "sha", "base", "apps", "veredicto": "ok"|"bloquea", "bloqueantes": [{"archivo", "motivo"}],
   "avisos": [{"archivo", "motivo"}], "suite": {...}, "resumen", "duracion_s", "at"}
Lo que bloquea vuelve al PR por el mismo camino que el «cambios» del revisor (encargo de corrección); los avisos van al
revisor (revisar-pr.py los lee) y a la corrección como contexto. --seco: imprime sin guardar. Interruptor: state/auditor-off.
Salida: 0 ok, 1 bloquea, 2 no se pudo auditar.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
AUD = ST / "auditor-pr"
CLON = HOME / "repos" / "Funnelchat"
WTS = HOME / "repos" / "Funnelchat-wt" / "auditor"
REPO = "Funnelchat20/Funnelchat"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}

APP_RE = re.compile(r"^(apps|packages)/([^/]+)/")
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|spec)/|Test\.php$|(^|/)test_[^/]*\.py$|_test\.(py|go)$|"
                     r"\.(test|spec)\.[cm]?[jt]sx?$")
CODIGO_RE = re.compile(r"\.(php|py|[cm]?[jt]sx?|go|vue)$")
NO_FUENTE_RE = re.compile(r"(^|/)(locales?|i18n|lang)/|(^|/)docs?/|(^|/)openspec/|\.(md|json|ya?ml|css|scss|svg|snap)$|"
                          r"\.d\.ts$|(^|/)(database/)?(migrations|seeders|factories)/")
CONFIG_TEST_RE = re.compile(r"(^|/)(phpunit\.xml(\.dist)?|vitest\.config\.[cm]?[jt]s|vitest\.workspace\.[cm]?[jt]s|"
                            r"jest\.config\.[cm]?[jt]s|pytest\.ini|conftest\.py|setup\.cfg|tox\.ini|pyproject\.toml|package\.json)$")
EXCLUYE_RE = re.compile(r"<exclude>|\bexclude\s*[:=]|testPathIgnorePatterns|--ignore\b|--deselect\b|collect_ignore|"
                        r"norecursedirs|--passWithNoTests|--exclude\b|\bskip_tests\b")
COMENTARIO_RE = re.compile(r"^\s*(//|#(?!\[)|\*|/\*)")

# casos de prueba por lenguaje
PEST_RE = re.compile(r"""^\s*(?:it|test)\(\s*(['"])(.*?)(?<!\\)\1""", re.M)
PHPUNIT_RE = re.compile(r"\bfunction\s+(test\w*)\s*\(")
PHPUNIT_ATRIB_RE = re.compile(r"(?:#\[Test\]|@test\b)[^{;]{0,300}?\bfunction\s+(\w+)\s*\(", re.S)
PY_DEF_RE = re.compile(r"^(\s*)(?:async\s+)?def\s+(test\w*)\s*\(")
PY_CLASE_RE = re.compile(r"^class\s+(\w+)")
JS_CASO_RE = re.compile(r"""(?<![\w.$])[xf]?(?:it|test)(?:\.[A-Za-z]+(?:\([^()]*\))?)*\(\s*(['"`])(.*?)(?<!\\)\1""")
GO_CASO_RE = re.compile(r"^func\s+(Test\w+)\s*\(\s*\w+\s+\*testing\.T\b", re.M)

ASERCION_RE = {
    "php": re.compile(r"\bexpect\(|->assert[A-Z]\w*\(|\bassert[A-Z]\w*\(|->toBe\w*\(|->toEqual\w*\(|->toHave\w*\(|"
                      r"->toContain\w*\(|->toThrow\w*\(|->toMatch\w*\("),
    "py": re.compile(r"^\s*assert\b|\.assert[A-Z_]\w*\(|pytest\.raises\(|pytest\.warns\(", re.M),
    "js": re.compile(r"\bexpect(?:\.\w+)?\(|\bassert(?:\.\w+)?\("),
    "go": re.compile(r"\b(?:assert|require)\.\w+\(|\bt\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\("),
}
# saltos que no se discuten (un test que deja de correr) y condicionales (pueden ser legítimos: se avisan)
SALTO_RE = {
    "php": re.compile(r"->skip\w*\(|->todo\(|->only\(|\bmarkTestSkipped\b|\bmarkTestIncomplete\b"),
    "py": re.compile(r"@pytest\.mark\.skip\b(?!if)|@pytest\.mark\.xfail\b|\bpytest\.(?:skip|xfail)\(|\bunittest\.skip\b|"
                     r"@unittest\.expectedFailure|@pytest\.mark\.skipif\(\s*(?:True|1)\s*[,)]"),
    "js": re.compile(r"(?<![\w.$])(?:it|test|describe|suite)(?:\.\w+)*\.(?:skip|only|todo|fixme)\b|(?<![\w.$])[xf](?:it|test|describe)\("),
    "go": re.compile(r"\bt\.Skip(?:Now|f)?\("),
}
SALTO_COND_RE = {
    "php": re.compile(r"->skipIf\(|->onlyIf\("),   # (Pest no tiene skipIf; queda por si una versión lo agrega)
    "py": re.compile(r"@pytest\.mark\.skipif\((?!\s*(?:True|1)\s*[,)])"),
    "js": re.compile(r"\.(?:skipIf|runIf)\("),
    "go": re.compile(r"(?!x)x"),
}


def log(m):
    print(m, file=sys.stderr, flush=True)


def git(*a, cwd=None, timeout=300, check=True):
    r = subprocess.run(["git", *a], cwd=str(cwd or CLON), capture_output=True, text=True, env=ENV, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(a[:3])}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def mostrar(rev, ruta):
    try:
        return git("show", f"{rev}:{ruta}", check=False, timeout=60)
    except Exception:
        return ""


def traer(n, sha):
    """Trae main y el head del PR al clon (refs/pr-auditor/<n>). Reintenta: pasada-prs, el atacante y los encargos también
    hacen fetch en el mismo clon y se pisan el lock de origin/main."""
    ref = f"refs/pr-auditor/{int(n)}"
    err = ""
    for i in range(4):
        r = subprocess.run(["git", "-C", str(CLON), "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main",
                            f"+refs/pull/{int(n)}/head:{ref}"], capture_output=True, text=True, env=ENV, timeout=240)
        if r.returncode == 0:
            break
        err = (r.stderr or r.stdout).strip()[-200:]
        time.sleep(3 + 5 * i)
    else:
        raise RuntimeError(f"git fetch del PR: {err}")
    if subprocess.run(["git", "-C", str(CLON), "cat-file", "-e", f"{sha}^{{commit}}"], env=ENV).returncode:
        raise RuntimeError(f"el head {sha[:12]} no está en el clon después del fetch (¿cambió el PR?)")
    return ref


# ---------------------------------------------------------------- la suite de main contra la del PR

def lenguaje(f):
    if f.endswith(".php"):
        return "php"
    if f.endswith(".py"):
        return "py"
    if f.endswith(".go"):
        return "go"
    if re.search(r"\.(vue|[cm]?[jt]sx?)$", f):
        return "js"
    return None


def sin_comentarios(txt, leng):
    """Quita los comentarios de línea y los bloques /* */ (un test comentado es un test que no corre)."""
    if leng in ("php", "js", "go"):
        txt = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), txt, flags=re.S)
    return "\n".join("" if COMENTARIO_RE.match(l) else l for l in txt.splitlines())


def casos(txt, leng):
    """Counter de los nombres de casos de prueba del archivo."""
    txt = sin_comentarios(txt or "", leng)
    c = Counter()
    if leng == "php":
        c.update(m.group(2) for m in PEST_RE.finditer(txt))
        nombres = set(PHPUNIT_RE.findall(txt)) | set(PHPUNIT_ATRIB_RE.findall(txt))
        c.update(nombres)
    elif leng == "py":
        clase = None
        for l in txt.splitlines():
            mc = PY_CLASE_RE.match(l)
            if mc:
                clase = mc.group(1)
                continue
            if l and not l[0].isspace() and not l.startswith(("@", ")")):
                clase = None
            md = PY_DEF_RE.match(l)
            if md:
                c[(f"{clase}::" if clase and md.group(1) else "") + md.group(2)] += 1
    elif leng == "js":
        c.update(m.group(2) for m in JS_CASO_RE.finditer(txt))
    elif leng == "go":
        c.update(GO_CASO_RE.findall(txt))
    return c


def contar(rx, txt, leng):
    return len(rx.findall(sin_comentarios(txt or "", leng))) if rx else 0


def cambios(mb, sha):
    """[(estado, ruta_vieja, ruta_nueva)] del diff mb..sha desde la raíz, con renombres."""
    out = git("-c", "diff.relative=false", "diff", "--name-status", "-M", f"{mb}", f"{sha}", "--", timeout=120)
    res = []
    for l in out.splitlines():
        p = l.split("\t")
        if len(p) == 2:
            res.append((p[0][0], p[1], p[1]))
        elif len(p) >= 3:
            res.append((p[0][0], p[1], p[2]))
    return res


def lineas_agregadas(mb, sha, f):
    d = git("-c", "diff.relative=false", "diff", "-U0", mb, sha, "--", f, check=False, timeout=60)
    return [l[1:] for l in d.splitlines() if l.startswith("+") and not l.startswith("+++")]


def comparar_suite(mb, sha, estados):
    """Bloqueantes, avisos y resumen de la suite de main (merge-base) contra la del PR, en todas las apps."""
    bl, av = [], []
    quitados, agregados = Counter(), Counter()
    resumen = {"archivos_test": {"base": 0, "head": 0}, "casos": {"base": 0, "head": 0}, "aserciones": {"base": 0, "head": 0}}
    tests_tocados = []
    neto = 0   # casos head − base sin contar los archivos borrados enteros (esos los ve auditor.py)
    for st, viejo, nuevo in estados:
        leng = lenguaje(nuevo)
        if not leng or not (TEST_RE.search(nuevo) or TEST_RE.search(viejo)):
            continue
        tests_tocados.append(nuevo)
        antes = mostrar(mb, viejo) if st in "MRCD" else ""
        ahora = mostrar(sha, nuevo) if st != "D" else ""
        ca, ch = casos(antes, leng), casos(ahora, leng)
        aa, ah = contar(ASERCION_RE.get(leng), antes, leng), contar(ASERCION_RE.get(leng), ahora, leng)
        resumen["archivos_test"]["base"] += bool(antes)
        resumen["archivos_test"]["head"] += bool(ahora)
        resumen["casos"]["base"] += sum(ca.values())
        resumen["casos"]["head"] += sum(ch.values())
        resumen["aserciones"]["base"] += aa
        resumen["aserciones"]["head"] += ah
        if st != "D":   # el archivo borrado entero lo bloquea auditor.py (con la lista de borrados autorizados)
            neto += sum(ch.values()) - sum(ca.values())
            quitados.update({f"{nuevo} :: {k}": v for k, v in (ca - ch).items()})
        agregados.update({f"{nuevo} :: {k}": v for k, v in (ch - ca).items()})
        if st == "D":
            continue
        sa, sh_ = contar(SALTO_RE[leng], antes, leng), contar(SALTO_RE[leng], ahora, leng)
        if sh_ > sa:
            m = SALTO_RE[leng].search(sin_comentarios(ahora, leng))
            bl.append({"archivo": nuevo, "motivo": f"agrega {sh_ - sa} salto(s) de test («{m.group(0) if m else '?'}»: "
                       "skip/only/todo/xfail/fixme): un test que deja de correr no se arregla así (y un .only apaga los demás)",
                       "tipo": "salto"})
        ca_, ch_ = contar(SALTO_COND_RE[leng], antes, leng), contar(SALTO_COND_RE[leng], ahora, leng)
        if ch_ > ca_:
            av.append({"archivo": nuevo, "motivo": "agrega un salto condicional (skipIf/runIf): ¿en el CI ese test sigue "
                       "corriendo? Tiene que quedar claro por qué y cuándo se saltea", "tipo": "salto_condicional"})
        if st in "MR" and aa > ah:
            av.append({"archivo": nuevo, "motivo": f"el test queda con {aa - ah} aserción(es) menos ({aa} → {ah}): solo vale si "
                       "la issue pide cambiar ese comportamiento", "tipo": "aserciones"})
    # un caso que desaparece de un archivo y aparece en otro (movido o renombrado de archivo) no se perdió
    nombres_nuevos = Counter()
    for k, v in agregados.items():
        nombres_nuevos[k.split(" :: ", 1)[1]] += v
    perdidos = []
    for k, v in quitados.items():
        nombre = k.split(" :: ", 1)[1]
        mover = min(v, nombres_nuevos[nombre])
        nombres_nuevos[nombre] -= mover
        perdidos += [k] * (v - mover)
    borrados = [n for st, _, n in estados if st == "D" and TEST_RE.search(n) and lenguaje(n)]
    if perdidos and neto < 0:
        quita = perdidos[:5]
        bl.append({"archivo": quita[0].split(" :: ", 1)[0],
                   "motivo": f"quita {len(perdidos)} caso(s) de prueba que existían en main y la suite queda con {-neto} "
                             "menos: " + "; ".join(f"«{q.split(' :: ', 1)[1][:80]}» ({q.split(' :: ', 1)[0].rsplit('/', 1)[-1]})"
                                                   for q in quita)
                             + ". Los tests no se borran para pasar: restáuralos o, si la issue pide quitar esa función, dilo "
                               "en el PR con la cita", "tipo": "casos_quitados"})
    elif perdidos:
        av.append({"archivo": perdidos[0].split(" :: ", 1)[0],
                   "motivo": f"cambia o reemplaza {len(perdidos)} caso(s) de prueba de main (la cantidad no baja): "
                             + "; ".join(f"«{q.split(' :: ', 1)[1][:60]}»" for q in perdidos[:4])
                             + ". ¿Los nuevos prueban lo mismo?", "tipo": "casos_cambiados"})
    # exclusiones nuevas en la configuración de las pruebas
    for st, _, f in estados:
        if st != "D" and CONFIG_TEST_RE.search(f):
            nuevas = [l.strip() for l in lineas_agregadas(mb, sha, f) if EXCLUYE_RE.search(l)]
            if f.endswith("package.json"):
                nuevas = [l for l in nuevas if re.search(r'"test[\w:-]*"\s*:', l)]
            if nuevas:
                av.append({"archivo": f, "motivo": f"cambia la configuración de las pruebas y agrega una exclusión («{nuevas[0][:90]}»): "
                           "¿deja de correr tests que antes corrían?", "tipo": "config_pruebas"})
    # código que cambia sin ninguna prueba
    codigo = [n for st, _, n in estados if st != "D" and CODIGO_RE.search(n) and not TEST_RE.search(n)
              and not NO_FUENTE_RE.search(n)]
    if codigo and not [t for t in tests_tocados if t not in borrados]:
        av.append({"archivo": codigo[0], "motivo": f"cambia código ({len(codigo)} archivo(s)) y no agrega ni toca ninguna "
                   "prueba: ¿qué demuestra que el arreglo funciona y que no vuelve?", "tipo": "sin_pruebas"})
    return bl, av, resumen


# ---------------------------------------------------------------- auditor.py por app

def cargar_auditor():
    sp = importlib.util.spec_from_file_location("auditor_pipeline", PIPE / "auditor.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def auditar_apps(n, sha, mb, apps):
    """auditor.py sobre cada carpeta de app del PR, en un worktree --no-checkout del head (lee todo por git)."""
    bl, av = [], []
    if not apps:
        return bl, av
    aud = cargar_auditor()
    WTS.mkdir(parents=True, exist_ok=True)
    wt = WTS / f"pr{int(n)}-{sha[:8]}-{os.getpid()}"
    git("worktree", "add", "-q", "--no-checkout", "--detach", str(wt), sha, timeout=120)
    try:
        for app in sorted(apps):
            d = wt / app
            d.mkdir(parents=True, exist_ok=True)
            v = aud.auditar(str(d), mb)
            for x in v.get("bloqueantes") or []:
                bl.append({**x, "archivo": f"{app}/{x.get('archivo', '')}", "tipo": "auditor"})
            for x in v.get("avisos") or []:
                av.append({**x, "archivo": f"{app}/{x.get('archivo', '')}", "tipo": "auditor"})
    finally:
        subprocess.run(["git", "-C", str(CLON), "worktree", "remove", "--force", str(wt)], capture_output=True, env=ENV,
                       timeout=120)
        if wt.exists():
            shutil.rmtree(wt, ignore_errors=True)
            subprocess.run(["git", "-C", str(CLON), "worktree", "prune"], capture_output=True, env=ENV, timeout=120)
    return bl, av


def unir(bl_app, av_app, bl_s, av_s):
    """auditor.py y la comparación de la suite pueden ver lo mismo (un skip agregado): una sola entrada por archivo y tema."""
    skip_app = {x["archivo"] for x in bl_app if "skip" in x.get("motivo", "")}
    aser_app = {x["archivo"] for x in av_app if "aserción" in x.get("motivo", "")}
    bl = bl_app + [x for x in bl_s if not (x.get("tipo") == "salto" and x["archivo"] in skip_app)]
    av = av_app + [x for x in av_s if not (x.get("tipo") == "aserciones" and x["archivo"] in aser_app)]
    return bl, av


def auditar(n, sha, mb):
    estados = cambios(mb, sha)
    apps = {m.group(0).rstrip("/") for m in (APP_RE.match(n_) for _, _, n_ in estados) if m}
    bl_app, av_app = auditar_apps(n, sha, mb, apps)
    bl_s, av_s, suite = comparar_suite(mb, sha, estados)
    bl, av = unir(bl_app, av_app, bl_s, av_s)
    return {"apps": sorted(apps), "archivos": len(estados), "bloqueantes": bl, "avisos": av, "suite": suite}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args or not args[0].isdigit():
        print(__doc__)
        return 2
    n = int(args[0])
    seco = "--seco" in sys.argv
    if (ST / "auditor-off").exists() and not seco:
        print("auditor-off: no audito")
        return 2
    t0 = time.time()
    try:
        r = subprocess.run(["gh", "pr", "view", str(n), "-R", REPO, "--json", "headRefOid"], capture_output=True, text=True,
                           env=ENV, timeout=90)
        sha = json.loads(r.stdout)["headRefOid"]
    except Exception as ex:
        print(f"no pude leer el PR #{n}: {str(ex)[:200]}")
        return 2
    if len(sys.argv) > 2 and "--sha" in sys.argv:
        sha = sys.argv[sys.argv.index("--sha") + 1]
    dest = AUD / f"pr-{n}-{sha[:12]}.json"
    if dest.exists() and "--forzar" not in sys.argv and not seco:
        txt = dest.read_text()
        print(txt)
        return 1 if json.loads(txt).get("veredicto") == "bloquea" else 0
    try:
        traer(n, sha)
        mb = git("merge-base", "refs/remotes/origin/main", sha, timeout=60).strip()
        res = auditar(n, sha, mb)
    except Exception as ex:
        print(f"no pude auditar #{n}: {type(ex).__name__}: {str(ex)[:300]}")
        return 2
    res.update({"pr": n, "sha": sha, "base": mb, "veredicto": "bloquea" if res["bloqueantes"] else "ok",
                "resumen": (f"{len(res['bloqueantes'])} bloqueante(s), {len(res['avisos'])} aviso(s) sobre {res['archivos']} "
                            f"archivo(s); casos de prueba {res['suite']['casos']['base']} → {res['suite']['casos']['head']} "
                            "en los tests que toca"),
                "duracion_s": round(time.time() - t0, 1), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    txt = json.dumps(res, ensure_ascii=False, indent=1)
    if not seco:
        AUD.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(txt)
        os.replace(tmp, dest)
    print(txt)
    return 1 if res["bloqueantes"] else 0


if __name__ == "__main__":
    sys.exit(main())
