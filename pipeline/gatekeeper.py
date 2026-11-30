#!/usr/bin/env python3
"""Gatekeeper (mapa de agentes): aplica ~/pipeline/risk-policy.yml al pie de la letra y arma release-decision.json.

Uso: gatekeeper.py <worktree> <base> [--auditor f.json] [--atacante f.json] [--gates-rojo] [--salida f.json]
Sin LLM: nivel = el más alto de las reglas que disparan (nunca baja), decisión por nivel, notas de deploy deterministas
(migraciones, rollback, qué vigilar). El checklist humano (con LLM) lo agrega kiro-runner encima de esto.
"""
import argparse, json, re, subprocess, time
from pathlib import Path

import yaml

POLITICA = Path.home() / "pipeline" / "risk-policy.yml"
TEST_RE = re.compile(r"(^|/)tests?/|Test\.php$|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$")
# textos traducidos, lockfiles y generados: no cuentan para el tamaño del cambio (una feature con es/en/pt los triplica)
NO_TAMANO_RE = re.compile(r"(^|/)(locales?|i18n|lang)/|(^|/)(package-lock\.json|pnpm-lock\.yaml|composer\.lock|yarn\.lock|uv\.lock)$|\.snap$|\.svg$")
# 17-nov (plan v3 §2.3 e, objeción S3): patrón único de migraciones (ve también alembic_postgres/versions de super-agents)
MIGR_RE = re.compile(r"(^|/)(database/migrations|alembic[^/]*/versions|migrations)/")
RUTA_RE = re.compile(r"Route::(get|post|put|patch|delete|any|match|resource|apiResource)\(\s*['\"]([^'\"]+)|"
                     r"@(router|app|bp)\.(get|post|put|patch|delete|route)\(\s*['\"]([^'\"]+)")


RO = Path.home() / "repos" / "ro"
EXTRA = {"funnelchat-mobile": Path.home() / "repos" / "funnelchat-mobile"}   # clientes que no están en ro
NO_CODIGO = re.compile(r"node_modules|/vendor/|/dist/|/build/|\.min\.js$|\.lock$|\.md$|(^|/)docs?/")
# 17-nov (plan v3 §4.4, objeción C13): las apps del monorepo. Sin apps_mono, todo sigue como antes.
try:
    import sys as _sys
    _sys.path.insert(0, str(Path.home() / ".hermes" / "scripts"))
    import apps_mono as am
except Exception:
    am = None


def consumidores(wt, rutas):
    """Quién llama, en OTROS repos, a las rutas de API que cambia el diff (el cambio de contrato los afecta aunque no
    estén en el PR). Devuelve [{"repo", "archivo", "linea", "texto", "test"}] (máximo 40)."""
    propio = Path(git(wt, "rev-parse", "--show-toplevel").strip() or wt).name
    propio = re.sub(r"^(.*?)(-wt.*)?$", r"\1", propio)
    # 17-nov (plan v3 §4.4, C13): en el monorepo «propio» es la regla de la app (el nombre del worktree ya no lo dice). En
    # ro/Funnelchat se salta la carpeta de la propia app y cada otra app cuenta como «otro repo» con el nombre de su regla.
    # Con ro/Funnelchat presente, las copias ro/<regla> de las apps cortadas (congeladas) no se miran: las reemplaza el monorepo.
    mono = {}
    try:
        if am:
            if am.en_mono(wt):
                propio = am.regla_de_dir(wt) or propio
            if (RO / "Funnelchat").is_dir():
                mono = {r: v["destino"] for r, v in am.mapa().items()}
    except Exception:
        mono = {}
    out = []
    repos = {p.name: p for p in RO.iterdir() if p.is_dir() and not p.name.startswith("_")} if RO.exists() else {}
    repos.update({k: v for k, v in EXTRA.items() if v.exists()})
    if mono:
        repos = {k: v for k, v in repos.items() if not (k in mono and am.cortada(k))}
    for ruta in rutas:
        seg = ruta.strip("/").split("{")[0].rstrip("/")
        if len(seg) < 6:           # rutas demasiado genéricas ("/", "me") darían ruido
            continue
        for nombre, d in sorted(repos.items()):
            if nombre == propio:
                continue
            excluir = [f":(exclude){mono[propio]}"] if mono and nombre == "Funnelchat" and propio in mono else []
            r = subprocess.run(["git", "-C", str(d), "grep", "-n", "-I", "-F", seg, *(["--", ".", *excluir] if excluir else [])],
                               capture_output=True, text=True, errors="replace")  # 3-nov (B82): un archivo no UTF-8 tumbaba el gatekeeper
            exacta = re.compile(r"""['"`]/?""" + re.escape(seg) + r"""/?(['"`?]|\$\{)""")
            for l in r.stdout.splitlines():
                f, n, txt = (l.split(":", 2) + ["", ""])[:3]
                if NO_CODIGO.search(f):
                    continue
                quien = nombre
                if mono and nombre == "Funnelchat":
                    quien = next((rg for rg, dst in mono.items() if f.startswith(dst + "/")), "Funnelchat")
                    if quien == propio:
                        continue
                t = txt.strip()
                # solo llamadas a la ruta EXACTA (no /contacts/{id}/custom-fields, /api/custom-fields de otro servicio,
                # URLs de pantallas ni nombres de íconos) y nada de comentarios
                if not exacta.search(t) or t.startswith(("//", "*", "/*", "#", "<!--")) or re.search(r"https?://", t):
                    continue
                out.append({"repo": quien, "archivo": f, "linea": int(n) if n.isdigit() else 0,
                            "texto": txt.strip()[:140], "test": bool(TEST_RE.search(f)), "ruta": seg,
                            "escribe": bool(re.search(r"(?i)\b(post|put|patch|delete)\b", t))})
    out.sort(key=lambda c: (c["test"], not c["escribe"], c["repo"], c["archivo"]))
    return out[:40]


PREFIX_RE = re.compile(r"Route::prefix\(\s*['\"]([^'\"]*)['\"]")
RUTA_LARAVEL_RE = re.compile(r"Route::(get|post|put|patch|delete|any|match)\(\s*['\"]([^'\"]*)['\"]\s*,\s*\[\s*([A-Za-z0-9_]+)::class\s*,\s*['\"]([A-Za-z0-9_]+)['\"]")
METODO_RE = re.compile(r"function\s+([A-Za-z0-9_]+)\s*\(")


def _indent(l):
    return len(l) - len(l.lstrip())


def _ruta_completa(lineas, i):
    """Path de la ruta de la línea i sumando los Route::prefix(...) que la envuelven (por indentación)."""
    m = RUTA_LARAVEL_RE.search(lineas[i]) or re.search(r"Route::\w+\(\s*['\"]([^'\"]*)", lineas[i])
    partes = [(m.group(2) if m and m.re is RUTA_LARAVEL_RE else (m.group(1) if m else ""))]
    nivel = _indent(lineas[i])
    for j in range(i - 1, -1, -1):
        if lineas[j].strip() and _indent(lineas[j]) < nivel:
            pm = PREFIX_RE.search(lineas[j])
            if pm:
                partes.insert(0, pm.group(1))
            nivel = _indent(lineas[j])
            if nivel == 0:
                break
    return "/".join(x.strip("/") for x in partes if x.strip("/"))


def rutas_cambiadas(wt, rng, head, archivos):
    """Rutas Laravel cuyo contrato puede cambiar: líneas de routes/*.php tocadas (con sus prefix) y rutas que apuntan a
    métodos de controlador modificados."""
    rutas, metodos = set(), set()
    for f in archivos:
        if not f.endswith(".php") or TEST_RE.search(f):
            continue
        nuevas = git(wt, "show", f"{head}:./{f}").splitlines()
        cambiadas = set()
        for h in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", git(wt, "diff", "-U0", rng, "--", f), re.M):
            ini, n = int(h.group(1)), int(h.group(2) or 1)
            cambiadas.update(range(ini - 1, ini - 1 + max(n, 1)))
        if "/routes/" in f or f.startswith("routes/"):
            for i in sorted(cambiadas):
                if i < len(nuevas) and "Route::" in nuevas[i]:
                    rutas.add(_ruta_completa(nuevas, i))
        elif "Controller" in f:
            ctrl = f.rsplit("/", 1)[-1][:-4]
            for i in sorted(cambiadas):
                for j in range(min(i, len(nuevas) - 1), -1, -1):
                    m = METODO_RE.search(nuevas[j])
                    if m:
                        metodos.add((ctrl, m.group(1)))
                        break
    if metodos:
        raiz = git(wt, "rev-parse", "--show-toplevel").strip()
        for rf in git(wt, "ls-tree", "-r", "--name-only", head).split():
            if "/routes/" not in rf or not rf.endswith(".php"):
                continue
            ls = git(wt, "show", f"{head}:./{rf}").splitlines()
            for i, l in enumerate(ls):
                m = RUTA_LARAVEL_RE.search(l)
                if m and (m.group(3), m.group(4)) in metodos:
                    rutas.add(_ruta_completa(ls, i))
    return sorted(r for r in rutas if r)


def sentry_sin_cuota():
    """True si Sentry recibe errores pero no acepta ninguno (cuota agotada): sin vigilancia después del deploy.
    Pregunta a Sentry directamente (no depende del Centinela, que se pausa con el freno) y guarda la respuesta 30 min."""
    cache = Path.home() / "pipeline" / "state" / "sentry-cuota.json"
    try:
        c = json.loads(cache.read_text())
        if time.time() - c.get("ts", 0) < 1800:
            return bool(c.get("sin_cuota"))
    except Exception:
        pass
    try:
        import sys
        sys.path.insert(0, str(Path.home() / ".hermes" / "scripts"))
        import sentry_ro
        d = sentry_ro.descartes(dias=1)
        sin = d.get("accepted", 0) == 0 and sum(v for k, v in d.items() if k != "accepted") > 0
    except Exception:
        return False
    cache.write_text(json.dumps({"ts": int(time.time()), "sin_cuota": sin}))
    return sin


def git(wt, *a):
    return subprocess.run(["git", "-C", str(wt), *a], capture_output=True, text=True, errors="replace").stdout


def rango(wt, base, head):
    """7-nov (B91): el diff del PR. kiro-runner pasa la base del día (origin/main de la mañana), pero una rama que después trajo
    main (tarjetas de conflicto, retomadas «actualiza con main») tiene un merge-base más nuevo: con base...HEAD entraban al diff
    los commits de otros que llegaron a main después de la base, y el PR salía crítico por archivos que no toca
    (conversations#2967: 50 archivos con CRM y migraciones contra 3 del PR; 17 de los 54 registros críticos en «humano»).
    Se usa merge-base(rama principal del clon, HEAD)...HEAD, como GitHub, solo si ese merge-base es más nuevo que la base.
    Salvaguarda (revisión adversarial, caso 10b): si un archivo que sale del diff nuevo lo tocó algún commit propio de la rama
    (mb..head sin merges), la rama trajo un main que este clon no conoce y lo deshizo: se queda base...HEAD. Si HEAD ya está
    en la rama principal (el evaluador re-decide PRs mergeados con su base) o no hay rama principal (repos de juguete), queda
    base...HEAD como antes. Caso abierto conocido: main reescrito con force-push y origin/main local adelantado (raro)."""
    rng = f"{base}...{head}"
    def rc(*a):
        return subprocess.run(["git", "-C", str(wt), *a], capture_output=True, text=True, errors="replace").returncode
    principal = git(wt, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "origin/main"
    mb = git(wt, "merge-base", principal, head).strip()
    if not mb or rc("merge-base", "--is-ancestor", head, principal) == 0:
        return rng
    b = git(wt, "rev-parse", "--verify", "-q", f"{base}^{{commit}}").strip()
    if b and mb != b and rc("merge-base", "--is-ancestor", b, mb) == 0:
        nuevo = f"{mb}...{head}"
        caidos = set(git(wt, "diff", "--name-only", rng).split()) - set(git(wt, "diff", "--name-only", nuevo).split())
        if any(git(wt, "log", "-1", "--no-merges", "--format=%H", f"{mb}..{head}", "--", f).strip() for f in caidos):
            return rng
        return nuevo
    return rng


def decidir(wt, base, auditor=None, atacante=None, gates_rojo=False, politica=None, head="HEAD"):
    pol = politica or yaml.safe_load(POLITICA.read_text())
    niveles = pol["niveles"]
    rng = rango(wt, base, head)
    archivos = git(wt, "diff", "--name-only", rng).split()
    fuente = [f for f in archivos if not TEST_RE.search(f)]
    # 17-oct (conversations#2379): un PR solo de .md salía "crítico" y "grande" por 1441 líneas de Markdown
    tamano = [f for f in fuente if not NO_TAMANO_RE.search(f) and not NO_CODIGO.search(f)]
    lineas = 0
    for l in git(wt, "diff", "--numstat", rng).splitlines():
        p = l.split("\t")
        if len(p) == 3 and not TEST_RE.search(p[2]) and not NO_TAMANO_RE.search(p[2]) and not NO_CODIGO.search(p[2]):
            lineas += sum(int(x) for x in p[:2] if x.isdigit())
    agregado = "\n".join(l[1:] for l in git(wt, "diff", "-U0", rng, "--", *fuente).splitlines()
                         if l.startswith("+") and not l.startswith("+++")) if fuente else ""
    aud_txt = " ".join(a.get("motivo", "") for a in (auditor or {}).get("avisos", []))
    rutas = sorted({(m.group(2) or m.group(5)) for m in RUTA_RE.finditer(agregado)} | set(rutas_cambiadas(wt, rng, head, fuente)))
    cons = consumidores(wt, rutas) if rutas else []
    cons_prod = [c for c in cons if not c["test"]]
    disparadas = []
    for r in pol["reglas"]:
        motivo = None
        if r.get("contenido_en_rutas"):
            # 21-oct (auditoría de Horacio, nova#685: una tool le devuelve al modelo el secreto whsec_…): la palabra clave
            # tiene que estar en lo que se agrega a ESOS archivos, no en cualquier parte del diff. Clave anidada a propósito:
            # un gatekeeper anterior no la conoce y la ignora (con rutas+contenido sueltos habría subido todo cambio de tools)
            rr, rc = r["contenido_en_rutas"]["rutas"], r["contenido_en_rutas"]["contenido"]
            hit = [f for f in fuente if re.search(rr, f)]
            txt = "\n".join(l[1:] for l in git(wt, "diff", "-U0", rng, "--", *hit).splitlines()
                            if l.startswith("+") and not l.startswith("+++")) if hit else ""
            m = re.search(rc, txt)
            motivo = m and f"agrega «{m.group(0)}» en {', '.join(hit[:3])} (palabra clave: indica dónde mirar, no confirma un problema)"
        elif r.get("rutas"):
            hit = [f for f in fuente if re.search(r["rutas"], f)]
            motivo = hit and f"toca {', '.join(hit[:3])}"
        elif r.get("contenido"):
            m = re.search(r["contenido"], agregado)
            motivo = m and f"agrega código con «{m.group(0)}» (palabra clave: indica dónde mirar, no confirma un problema)"
        elif r.get("consumidores_externos"):
            repos_c = sorted({c["repo"] for c in cons_prod})
            motivo = cons_prod and (f"{len(cons_prod)} lugar(es) en otros repos llaman a rutas que cambia el PR "
                                    f"({', '.join(repos_c)}): el contrato cambia para ellos aunque no estén en el PR")
        elif r.get("sin_observabilidad"):
            motivo = sentry_sin_cuota() and "Sentry no acepta errores (cuota agotada): si algo falla después del deploy, no nos enteramos"
        elif r.get("auditor"):
            motivo = re.search(r["auditor"], aud_txt) and "lo marcó el auditor"
        elif r.get("atacante_no_confirmados"):
            n = len((atacante or {}).get("no_confirmados", []))
            motivo = n >= r["atacante_no_confirmados"] and f"{n} hallazgo(s) del atacante sin confirmar"
        elif r.get("lineas_mayor_que") is not None:
            motivo = lineas > r["lineas_mayor_que"] and f"{lineas} líneas de código"
        elif r.get("archivos_mayor_que") is not None:
            motivo = len(tamano) > r["archivos_mayor_que"] and f"{len(tamano)} archivos de código"
        if motivo:
            disparadas.append({"regla": r["nombre"], "nivel": r["nivel"], "por": motivo})
    nivel = max((d["nivel"] for d in disparadas), key=niveles.index, default=niveles[0])
    b = pol.get("bloquear_si", {})
    bloqueos = []
    if len((auditor or {}).get("bloqueantes", [])) >= b.get("auditor_bloqueantes", 10**9):
        bloqueos.append("el auditor tiene bloqueantes: " + "; ".join(x["motivo"] for x in auditor["bloqueantes"])[:300])
    if len((atacante or {}).get("confirmados", [])) >= b.get("atacante_confirmados", 10**9):
        bloqueos.append("el atacante confirmó vulnerabilidades con test")
    if gates_rojo and b.get("gates_en_rojo"):
        bloqueos.append("gates en rojo")
    decision = "bloquear" if bloqueos else pol["decision_por_nivel"][nivel]
    return {"nivel": nivel, "decision": decision, "reglas": disparadas, "bloqueos": bloqueos,
            "lineas": lineas, "archivos": len(fuente), "notas_deploy": notas_deploy(wt, head, archivos, agregado),
            "rutas_cambiadas": rutas, "consumidores": cons,
            "politica": POLITICA.name, "ts": int(time.time())}


def notas_deploy(wt, head, archivos, agregado):
    migs = [f for f in archivos if MIGR_RE.search(f)]
    rev = []
    for f in migs:
        src = git(wt, "show", f"{head}:./{f}")
        tiene_down = bool(re.search(r"function\s+down\s*\(|def\s+downgrade\s*\(", src))
        rev.append(f"{f}: " + ("tiene down(): se puede revertir con rollback de migraciones"
                               if tiene_down else "SIN down(): el rollback de código no la deshace; hay que planear la reversión"))
    rutas = sorted({(m.group(2) or m.group(5)) for m in RUTA_RE.finditer(agregado)})
    modulos = sorted({re.sub(r"\.(php|py|tsx?|jsx?)$", "", f.rsplit("/", 1)[-1]) for f in archivos
                      if not TEST_RE.search(f) and re.search(r"\.(php|py|tsx?|jsx?)$", f)})[:8]
    return {
        "migraciones": rev or ["ninguna"],
        "flags": ["no hay flags de release en Funnelchat: el cambio sale activo para todos al desplegar"],
        "rollback": ("revertir el merge (git revert -m 1 <merge>) y volver a desplegar"
                     + ("; antes, revisar las migraciones de arriba" if migs else "")),
        "vigilar": ([f"errores nuevos en Sentry en {', '.join(modulos)}"] if modulos else [])
                   + ([f"respuestas 4xx/5xx en {', '.join(rutas[:5])}"] if rutas else []),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("wt"); ap.add_argument("base")
    ap.add_argument("--auditor"); ap.add_argument("--atacante"); ap.add_argument("--gates-rojo", action="store_true")
    ap.add_argument("--salida"); ap.add_argument("--head", default="HEAD")
    a = ap.parse_args()
    leer = lambda f: json.loads(Path(f).read_text()) if f and Path(f).exists() else None
    d = decidir(a.wt, a.base, leer(a.auditor), leer(a.atacante), a.gates_rojo, head=a.head)
    txt = json.dumps(d, ensure_ascii=False, indent=1)
    if a.salida:
        Path(a.salida).write_text(txt)
    print(txt)
