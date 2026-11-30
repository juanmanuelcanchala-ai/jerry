#!/usr/bin/env python3
"""Auditor de regresión determinista (mapa de agentes: "Auditor"). Uso: auditor.py <worktree> <base> [salida.json]

Mira el diff base...HEAD y devuelve auditor-verdict.json:
  {"bloqueantes": [{"archivo", "motivo"}], "avisos": [{"archivo", "motivo"}], "resumen": "..."}
Bloqueantes = hechos que no se discuten (un test salteado, una migración existente editada, un test borrado).
Avisos = cosas que el revisor debe verificar con el código (contratos, migraciones nuevas destructivas, jobs, dependencias).
21-oct (auditoría de Horacio): también avisa de un revert reciente en main sobre los mismos archivos, de un PR que silencia
un error, de un control de acceso que solo está en el front, de tests que no nombran nada de lo que cambia o que solo fijan
el texto de un SQL o de un prompt; y bloquea una dependencia que BAJA de versión.
Sin LLM: es rápido, barato y no se equivoca en lo que mide.
"""
import json, re, subprocess, sys
from pathlib import Path

TEST_RE = re.compile(r"(^|/)tests?/|Test\.php$|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$")
# 17-nov (plan v3 §2.3 e, objeción S3): patrón único de migraciones en los 6 lugares. El de antes no veía
# alembic_postgres/versions de super-agents (su deploy corre `alembic -c alembic.postgres.ini upgrade head`).
MIGR_RE = re.compile(r"(^|/)(database/migrations|alembic[^/]*/versions|migrations)/")
# 6-nov (B88, nova#1121): un skipif CONDICIONAL (patrón del propio archivo) no es saltear un test; skipif(True) sí.
SKIP_RE = re.compile(r"->skip\(|markTestSkipped|markTestIncomplete|->todo\(|@pytest\.mark\.(skip(?!if)|xfail)|@pytest\.mark\.skipif\(\s*(True|1)\s*[,)]|pytest\.skip\(|"
                     r"\b(it|test|describe)\.(skip|todo)\(|\bx(it|describe|test)\(|@skip\b|unittest\.skip")
DESTRUCTIVO_RE = re.compile(r"dropColumn|dropIfExists|Schema::drop|renameColumn|->change\(\)|dropForeign|dropIndex|"
                            r"DROP\s+(TABLE|COLUMN)|op\.drop_(column|table|index|constraint)|op\.alter_column|"
                            r"op\.rename_table|TRUNCATE", re.I)
RUTA_RE = re.compile(r"Route::(get|post|put|patch|delete|any|match|resource|apiResource)\b|"
                     r"@(router|app|bp)\.(get|post|put|patch|delete|route)\(")
DEPS = {"composer.json": r'^\s*"[\w./-]+/[\w.-]+"\s*:\s*"', "package.json": r'^\s*"[@\w./-]+"\s*:\s*"[\^~><=\d*]',
        "pyproject.toml": r'^\s*"[\w.-]+\s*[<>=~!]'}
# 21-oct (auditoría de Horacio, accounts#969 → #1149): el "arreglo" fue sumar una regex al ignoreErrors de Sentry. Silenciar
# no es arreglar: lo que se agrega a estas listas o funciones, un report() que devuelve bool, un catch vacío o un error que
# pasa a warning/info se avisa para que el PR nombre la causa raíz.
SILENCIA_RE = re.compile(r"\b(dontReport|dontReportDuplicates|ignoreErrors|ignore_errors|ignoreTransactions|denyUrls|"
                         r"before_send|beforeSend|shouldReport)\b")
LISTA_SILENCIO_RE = re.compile(r"\b(dontReport|ignoreErrors|ignore_errors|ignoreTransactions|denyUrls)\b\s*[:=(\[]")
REPORT_BOOL_RE = re.compile(r"function\s+report\s*\([^)]*\)\s*:\s*\??bool\b|function\s+report\s*\([^)]*\)[^{;]*\{\s*return\s+(true|false)\s*;")
# un catch con un comentario adentro es una decisión explicada (localStorage, logger caído: conversations#2453/#2459) y no
# se avisa; el vacío de verdad sí
CATCH_VACIO_RE = re.compile(r"catch\s*(\([^)]*\))?\s*\{\s*\}|\.catch\(\s*\(?\s*\w*\s*\)?\s*=>\s*(\{\s*\}|null|undefined|void 0)\s*\)|"
                            r"except\b[^:\n]*:\s*pass\b")
LOG_ALTO_RE = re.compile(r"(Log::|logger\(\)->|->logger->|\blogger\.|\blogging\.|\blog\.)(error|critical|exception|alert|emergency)\(")
LOG_BAJO_RE = re.compile(r"(Log::|logger\(\)->|->logger->|\blogger\.|\blogging\.|\blog\.)(warning|warn|notice|info|debug)\(")
# 21-oct (auditoría de Horacio, accounts#1155 por #841): «solo la ve el dueño / desde Growth» quedó en
# front/account/src/modules/mcpConnect/access.ts y el back no validó nada (los grants los sirve el MCP de Nova).
FRONT_RE = re.compile(r"(^|/)front(end)?/")
BACK_RE = re.compile(r"^back/|(^|/)backend/|^nova-mcp-tool/")
NO_FUENTE_RE = re.compile(r"(^|/)(locales?|i18n|lang)/|(^|/)docs?/|\.(md|json|ya?ml|css|scss|svg|snap)$|\.d\.ts$")
ACCESO_FRONT_RE = re.compile(r"\b(isOwner|is_owner|isAdmin|is_admin|hasPermission|hasRole|canAccess|userCan)\b|\bcan\(|"
                             r"\brole\s*[!=]==|\bpermissions?\s*(\?\.|\.)\s*(includes|some|has|find)\(|feature_versions|"
                             r"\bplan\s*(===|!==|>=|<=)|\bplan\??\.tier\b")
AUTORIZA_BACK_RE = re.compile(r"(?i)authorize|Gate::|polic(y|ies)|middleware|abort\(\s*403|forbidden|require_owner|"
                              r"\b403\b|HTTP_FORBIDDEN|PermissionDenied|->can\(|'can:")
# 21-oct (auditoría de Horacio, nova#725 y conversations#2438): un test que no nombra nada de lo que cambia, o que solo
# fija el texto del SQL o del prompt, pasa fail-to-pass sin probar el comportamiento.
CODIGO_RE = re.compile(r"\.(php|py|tsx?|jsx?|vue)$")
SIMBOLO_RE = re.compile(r"\b(?:function|def|class|interface|trait|enum)\s+([A-Za-z_]\w{3,})|"
                        r"\b(?:const|let|var)\s+([A-Za-z_]\w{3,})\s*=")
GENERICOS = {"index", "utils", "util", "types", "type", "helpers", "helper", "main", "config", "constants", "service",
             "services", "model", "models", "__init__", "base", "common", "shared", "routes", "schema", "schemas", "core",
             "hooks", "store", "styles", "page", "view", "views", "component", "components", "module", "controller",
             "handler", "handlers", "client", "server", "provider", "test", "tests", "setup", "init", "default", "app",
             "self", "this", "return", "props", "state", "data", "result", "value"}
ASERCION_RE = re.compile(r"\bassert|expect\(|->and\(|\bshould\b|toBe|toEqual")
TEXTUAL_RE = re.compile(r"toContain|toMatch|toStartWith|toEndWith|StringContainsString|StringNotContainsString|"
                        r"MatchesRegularExpression|assert(Not)?Regex|assert(Not)?In\(|\.search\(|\.match\(|\bnot in\b|\bin\b")
FUENTE_SQL_RE = re.compile(r"DB::listen|QueryExecuted|getQueryLog|enableQueryLog|->toSql\(|toRawSql")
# el texto comparado es SQL si la aserción nombra la sentencia o trae una palabra de SQL entre comillas
SQL_TEXTO_RE = re.compile(r"(?i)\b(sql|statements?|quer(y|ies)|toSql|bindings)\b|['\"`/][^'\"`]*\b(for update|select|insert|"
                          r"update|delete|lock|join|where|on duplicate key)\b")
# archivos donde el cambio ES texto para el modelo: ahí fijar el texto en un test es lo correcto
PROMPT_ARCHIVO_RE = re.compile(r"(?i)prompt|(^|/)schemas?/|descripci|description|knowledge|conocimiento")
STRING_RE = re.compile(r"""['"]([A-Za-z_][\w./:-]{5,})['"]""")
COMENTARIO_RE = re.compile(r"^\s*(//|\*|/\*|#)")
ID_COMPUESTO_RE = re.compile(r"\b[a-z]+(?:[A-Z][a-z0-9]+)+\b|\b[a-z0-9]+(?:_[a-z0-9]+)+\b|\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b")
FUENTE_PROMPT_RE = re.compile(r"system_prompt|SYSTEM_PROMPT|_prompt_base|__doc__|\[['\"]description['\"]\]|"
                              r"file_get_contents\(\s*(app_path|base_path)|read_text\(|readFileSync\(")


def git(wt, *a):
    # 17-nov (plan v3 §4.4): toda lectura `<rev>:<ruta>` va como `<rev>:./<ruta>` (relativa a wt). En el monorepo wt es la
    # carpeta de la app (apps/<app>) y git leía la ruta desde la raíz: el auditor no veía nada. En un repo viejo es igual.
    r = subprocess.run(["git", "-C", wt, *a], capture_output=True, text=True)
    return r.stdout


def solo_up(src):
    """La parte de una migración que se aplica al desplegar: sin down() (Laravel) ni downgrade() (Alembic)."""
    return re.split(r"function\s+down\s*\(|def\s+downgrade\s*\(", src, maxsplit=1)[0]


def _version(v):
    """'^1.214.2' / '1.214.1' / 'github:org/lib#v2.3' -> (1, 214, 2); None si no hay número de versión comparable."""
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(v))
    return tuple(int(x or 0) for x in m.groups()) if m else None


def deps_nuevas(wt, base, f, bajadas=None):
    """composer.json / package.json: paquetes agregados o con versión cambiada (comparando el JSON, no las líneas).
    21-oct (auditoría de Horacio, conversations#2276 bajó frontend-library de 1.214.2 a 1.214.1 y nadie lo vio): si se pasa
    la lista `bajadas`, le agrega los paquetes cuya versión nueva es MENOR que la anterior ("pkg 1.214.2 → 1.214.1")."""
    def deps(ref):
        try:
            d = json.loads(git(wt, "show", f"{ref}:./{f}") or "{}")
        except Exception:
            return {}
        out = {}
        for k in ("require", "require-dev", "dependencies", "devDependencies", "peerDependencies"):
            out.update(d.get(k) or {})
        return out
    antes, ahora = deps(git(wt, "merge-base", base, "HEAD").strip() or base), deps("HEAD")
    if bajadas is not None:
        for k, v in ahora.items():
            # revisión 21-oct: solo versiones simples ("1.214.2", "^1.214.2"). Un rango (`^17 || ^18`, `^10.0|^11.0`, `>=8.1`)
            # suele AMPLIAR lo permitido y su primer número no es "la versión": sin esto, ensanchar un peerDependencies era bloqueante
            if any(re.search(r"[|<>*]|\s", str(x).strip()) for x in (antes.get(k) or "", v)):
                continue
            va, vn = _version(antes.get(k)), _version(v)
            if va and vn and vn < va:
                bajadas.append(f"{k} {antes[k]} → {v}")
    return [f"{k} {v}" for k, v in ahora.items() if antes.get(k) != v]


def lineas_agregadas(diff):
    """Números de línea (base 0, en HEAD) de lo que agrega un diff -U0, según los encabezados @@."""
    out = []
    for h in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.M):
        ini, n = int(h.group(1)), int(h.group(2) if h.group(2) is not None else 1)
        out += range(ini - 1, ini - 1 + n)
    return out


def silencia(wt, f, diff, mas, menos):
    """21-oct (auditoría de Horacio): qué silencia el diff de f (None si nada). Mira lo agregado y, para las listas tipo
    ignoreErrors: [...] de Sentry, si la línea nueva cae dentro de una (accounts#1149 solo agregó la regex, sin la palabra)."""
    txt = "\n".join(mas)
    m = SILENCIA_RE.search(txt)
    if m:
        return f"agrega «{m.group(0)}»"
    if REPORT_BOOL_RE.search(txt):
        return "un report() que devuelve true/false (la excepción deja de llegar a Sentry)"
    m = CATCH_VACIO_RE.search(txt)
    if m:
        return f"un catch/except vacío («{' '.join(m.group(0).split())[:50]}»)"
    if sum(bool(LOG_ALTO_RE.search(l)) for l in menos) > sum(bool(LOG_ALTO_RE.search(l)) for l in mas) and \
            sum(bool(LOG_BAJO_RE.search(l)) for l in mas) > sum(bool(LOG_BAJO_RE.search(l)) for l in menos):
        return "un log de error que pasa a warning/info"
    nuevas = git(wt, "show", f"HEAD:./{f}").splitlines() if mas else []
    for i in lineas_agregadas(diff):
        for j in range(i - 1, max(i - 60, -1), -1):
            if j >= len(nuevas):
                continue
            l = nuevas[j].strip()
            if LISTA_SILENCIO_RE.search(l):
                return f"agrega una entrada a «{LISTA_SILENCIO_RE.search(l).group(1)}» (línea {i + 1})"
            if l.startswith(("]", ")", "}")) or re.match(r"(export\s+)?(async\s+)?(function|def|class|public|private|protected)\b", l):
                break
    return None


def reverts_recientes(wt, base, archivos):
    """21-oct (auditoría de Horacio, communities#1699 volvió a tocar ReconcileDeliveriesCommand.php con lógica de eco fromMe
    que #1627 había revertido el 14-oct): {archivo: [(sha, título, motivo)]} de los reverts de los últimos 90 días en main
    (origin/main; si el worktree no lo tiene, la base) que tocaron esos archivos. Un solo git log para todos, con
    --full-history: con varios archivos la simplificación de historia de git se salteaba el revert de una rama mergeada
    (a0db43bd no salía junto a los otros 10 archivos de #1699). Cuenta como revert el título «Revert …» de git/GitHub o
    «tipo: revert …»; el grep de git también encuentra «Reverts …» en el cuerpo de commits que no lo son."""
    if not archivos:
        return {}
    ref = "origin/main" if git(wt, "rev-parse", "-q", "--verify", "origin/main^{commit}").strip() else base
    out = git(wt, "log", ref, "--full-history", "--since=90.days", "-i", "--grep=^Revert", "--name-only",
              "--format=%x1e%h%x1f%s%x1f%b%x1f", "--", *archivos[:200])
    res = {}
    for reg in out.split("\x1e"):
        p = reg.split("\x1f")
        if len(p) < 4:
            continue
        sha, titulo, cuerpo, tocados = p[0].strip(), p[1].strip(), p[2], p[3].split()
        if not re.match(r"(?i)(revert\b|[\w-]+(\([^)]*\))?!?:\s*revert\b)", titulo):
            continue
        # el motivo: el primer párrafo que no sea el "This reverts commit …" / "Reverts org/repo#N" que agrega git o GitHub
        motivo = next((" ".join(x.split()) for x in re.split(r"\n\s*\n", cuerpo.strip())
                       if x.strip() and not re.match(r"(?i)\s*(this reverts|reverts\s+\S*#\d+|revert\b)", x)), "")
        for f in tocados:
            if f in archivos and len(res.setdefault(f, [])) < 2 and titulo not in (t for _, t, _ in res[f]):
                res[f].append((sha, titulo[:120], motivo[:300] or "sin motivo en el commit (está en el PR del revert)"))
    return res


def _ids(lineas):
    """Identificadores compuestos (camelCase, snake_case, PascalCase; 6+ letras) del código, sin comentarios."""
    return {m for l in lineas if not COMENTARIO_RE.match(l) for m in ID_COMPUESTO_RE.findall(l) if len(m) >= 6}


def vuelve_lo_revertido(wt, sha, f, ids_nuevos):
    """Nombres que el revert `sha` sacó de f (dejaron de existir en f) y que el PR vuelve a agregar en cualquier archivo.
    communities#1699: el revert a0db43bd sacó GroupChatDirectionEnum de ReconcileDeliveriesCommand.php y el PR lo vuelve a
    usar en RetryTimedOutGroupMessageJob.php para dar por entregado con el eco, la premisa que el revert dijo que era falsa.
    Sin esto avisaba en 20 de 80 PRs reales, casi todos por reverts grandes de otra cosa en el mismo archivo."""
    d = git(wt, "show", "--format=", "-U0", sha, "--", f)
    sacados = _ids(l[1:] for l in d.splitlines() if l.startswith("-") and not l.startswith("---"))
    return sorted((sacados - _ids(git(wt, "show", f"{sha}:./{f}").splitlines())) & ids_nuevos)


def tests_debiles(wt, rng, estados, mas_por_archivo):
    """21-oct (auditoría de Horacio): avisos sobre los tests nuevos o modificados del diff.
    - 'test sin relación con el cambio': ninguno nombra un módulo (stem del archivo) ni un símbolo (función/clase agregada o
      tocada) del código fuente cambiado, o el PR solo cambia tests (nova#725: 2 tests de regex sobre descripciones, 0 código).
    - 'test solo fija texto': todas sus aserciones nuevas comparan texto del prompt/descripciones (salvo que el cambio sea
      solo de prompts/descripciones), o el test captura el SQL (DB::listen/QueryExecuted) y un bloque agregado solo compara
      el texto de la sentencia (conversations#2438: toMatch(<INSERT>) y toContain('for update') no prueban el deadlock)."""
    tests = [f for f, st in estados.items() if st in "AM" and TEST_RE.search(f) and CODIGO_RE.search(f) and mas_por_archivo.get(f)]
    if not tests:
        return []
    fuente = [f for f, st in estados.items() if st != "D" and not TEST_RE.search(f) and CODIGO_RE.search(f)
              and not NO_FUENTE_RE.search(f)]
    av = []
    contenido = {t: git(wt, "show", f"HEAD:./{t}") for t in tests}
    otros = [f for f, st in estados.items() if not TEST_RE.search(f) and not re.search(r"\.md$|(^|/)(docs?|openspec)/", f)]
    if not fuente and not otros:
        # (si cambia textos, prompts o config sin código, no hay símbolos con qué comparar: no se avisa; conversations#2458)
        av.append({"archivo": tests[0], "motivo": f"test sin relación con el cambio: el PR solo cambia tests ({len(tests)} "
                   "archivo(s)) y ningún código; un test que pasa antes y después no arregla nada. Solo vale si la spec pide "
                   "únicamente tests"})
    else:
        simbolos = {f.rsplit("/", 1)[-1].split(".")[0] for f in fuente}
        for f in fuente:
            d = git(wt, "diff", "-U0", rng, "--", f)
            for l in mas_por_archivo.get(f, []) + re.findall(r"^@@[^@]*@@(.*)$", d, re.M):
                simbolos.update(a or b for a, b in SIMBOLO_RE.findall(l))
        simbolos = {s for s in simbolos if len(s) >= 4 and s.lower() not in GENERICOS}
        # los tests de Feature llaman a la ruta, no al controlador: también cuentan los textos que agrega el código
        # (claves del JSON, mensajes, nombres de ruta), que es lo que esos tests comparan (conversations#2491, communities#1741)
        textos = {m for f in fuente for l in mas_por_archivo.get(f, []) if not COMENTARIO_RE.match(l) for m in STRING_RE.findall(l)}
        # y un test de front al lado del archivo cambiado (FlowCardDetails.test.tsx junto a useFlowDetailsData.ts,
        # conversations#2460) prueba el componente que lo usa
        carpetas = {f.rsplit("/", 1)[0] for f in fuente if "/" in f}
        nombra = lambda t: any(re.search(r"(?<![A-Za-z0-9_])" + re.escape(s) + r"(?![a-z0-9_])", t + "\n" + contenido[t])
                               for s in simbolos) or any(x in contenido[t] for x in textos) or t.rsplit("/", 1)[0] in carpetas
        if fuente and simbolos and not any(nombra(t) for t in tests):
            av.append({"archivo": tests[0], "motivo": "test sin relación con el cambio: ningún test nuevo o modificado nombra "
                       f"un módulo o símbolo del código cambiado ({', '.join(sorted(simbolos)[:5])}): ¿qué prueba entonces?"})
    textuales, sql = [], []
    for t in tests:
        aserc = [l for l in mas_por_archivo[t] if ASERCION_RE.search(l)]
        if not aserc:
            continue
        # SQL: algún bloque de líneas agregadas (hunk) cuyas aserciones TODAS comparan el texto de la sentencia capturada
        # (#2438 agregó una sola línea: ->toMatch(<regex del INSERT>)); contar filas o comparar datos no es fijar texto
        if FUENTE_SQL_RE.search(contenido[t]):
            for h in re.split(r"^@@.*$", git(wt, "diff", "-U0", rng, "--", t), flags=re.M)[1:]:
                ah = [l[1:] for l in h.splitlines() if l.startswith("+") and ASERCION_RE.search(l)]
                if ah and all(TEXTUAL_RE.search(l) and SQL_TEXTO_RE.search(l) for l in ah):
                    sql.append(t)
                    break
        # prompt: TODAS las aserciones nuevas del archivo comparan texto y el test lee el prompt o las descripciones
        textuales.append(t if all(TEXTUAL_RE.search(l) for l in aserc) and FUENTE_PROMPT_RE.search(contenido[t]) else None)
    if fuente and all(PROMPT_ARCHIVO_RE.search(f) for f in fuente):
        textuales = []          # el cambio ES el texto del prompt o de las descripciones: fijarlo es el test que corresponde
    if sql or (textuales and all(textuales)):
        t = (sql or textuales)[0]
        av.append({"archivo": t, "motivo": "test solo fija texto " + ("del SQL que se ejecuta" if sql else "del prompt o de "
                   "las descripciones") + ": compara el texto, no el comportamiento. Solo vale si el cambio ES ese texto; si "
                   "arregla un comportamiento (concurrencia, datos, permisos), falta un test que lo ejercite"})
    return av


def borrados_autorizados(wt):
    """21-oct (Juan: «limpieza de tests, eliminar los inútiles»): archivos de test que el operador autorizó a borrar después de
    verificarlos uno por uno (inventario + escéptico). ~/pipeline/state/tests-borrar-ok.json = {"<repo>": ["back/tests/...", ...]}.
    Cualquier otro borrado de tests sigue bloqueando."""
    try:
        lista = json.loads((Path.home() / "pipeline" / "state" / "tests-borrar-ok.json").read_text())
        url = git(wt, "remote", "get-url", "origin").strip()
        repo = url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
        return set(lista.get(repo) or [])
    except Exception:
        return set()


def base_efectiva(wt, base):
    """La base contra la que se mide el diff: si la rama ya trajo un main más nuevo que la base (merge de origin/main),
    lo que entró a main en el medio no es de la tarjeta. 21-oct: cuatro tarjetas de conversations quedaron bloqueadas por
    «modifica la migración 0005_create_mac_buckets_table» y «agrega un skip a WorkspacePermissionEndpointTest», cambios
    de main (66bf0df53) que ninguna de las cuatro ramas tocaba."""
    if not git(wt, "rev-parse", "-q", "--verify", "origin/main^{commit}").strip():
        return base
    mb = git(wt, "merge-base", "origin/main", "HEAD").strip()
    if mb and mb != base and subprocess.run(["git", "-C", wt, "merge-base", "--is-ancestor", base, mb]).returncode == 0:
        return mb
    return base


def auditar(wt, base):
    base = base_efectiva(wt, base)
    rng = f"{base}...HEAD"
    estados = {}
    for l in git(wt, "diff", "--name-status", rng).splitlines():
        p = l.split("\t")
        if len(p) >= 2:
            estados[p[-1]] = p[0][0]
    bl, av = [], []
    mas_por_archivo = {}
    for f, st in estados.items():
        diff = git(wt, "diff", "-U0", rng, "--", f)
        mas = [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
        menos = [l[1:] for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]
        mas_por_archivo[f] = mas
        es_test = bool(TEST_RE.search(f))
        if not es_test and st != "D" and CODIGO_RE.search(f):
            que = silencia(wt, f, diff, mas, menos)
            if que:
                av.append({"archivo": f, "motivo": f"silencia un error ({que}): el PR tiene que nombrar la causa raíz "
                           "(archivo:línea) o enlazar la issue que la arregla; tapar el aviso no es arreglarlo"})
        if es_test and st == "D":
            if f in borrados_autorizados(wt):
                av.append({"archivo": f, "motivo": "borra un archivo de tests: autorizado por el operador en la limpieza de tests "
                           "(state/tests-borrar-ok.json)"})
            else:
                bl.append({"archivo": f, "motivo": "borra un archivo de tests existente"})
        if es_test and any(SKIP_RE.search(l) for l in mas):
            bl.append({"archivo": f, "motivo": "agrega un skip/todo/xfail a un test (los tests no se saltean para pasar)"})
        if es_test and st == "M":
            es_asercion = lambda l: re.search(r"assert|expect\(|should|toBe|toEqual", l)
            neto = sum(1 for l in menos if es_asercion(l)) - sum(1 for l in mas if es_asercion(l))
            if neto > 0:
                av.append({"archivo": f, "motivo": f"un test existente queda con {neto} aserción(es) menos: solo vale si la "
                           "spec pide cambiar ese comportamiento"})
        if MIGR_RE.search(f) and st == "M":
            bl.append({"archivo": f, "motivo": "modifica una migración que ya existe (las migraciones aplicadas no se editan: "
                       "se agrega una nueva)"})
        if MIGR_RE.search(f) and st == "A" and DESTRUCTIVO_RE.search(solo_up(git(wt, "show", f"HEAD:./{f}"))):
            av.append({"archivo": f, "motivo": "migración nueva destructiva (drop/rename/change): ¿el código de la versión "
                       "anterior sigue funcionando durante el deploy? ¿hay datos que se pierden?"})
        quitadas = [l.strip() for l in menos if RUTA_RE.search(l)]
        agregadas = {l.strip() for l in mas if RUTA_RE.search(l)}
        quitadas = [q for q in quitadas if q not in agregadas]
        if quitadas and not es_test:
            av.append({"archivo": f, "motivo": f"elimina o cambia {len(quitadas)} ruta(s) de API ({quitadas[0][:90]}): ¿hay "
                       "consumidores en otros repos, el front o la app móvil?"})
        if re.search(r"Jobs?/.*\.php$|_job\.py$|/jobs?/", f) and not es_test and st == "M":
            if any(re.search(r"function __construct|def __init__", l) for l in menos + mas):
                av.append({"archivo": f, "motivo": "cambia el constructor de un job: los jobs ya encolados con el formato "
                           "anterior deben seguir procesándose"})
        nombre = f.rsplit("/", 1)[-1]
        bajadas = []
        nuevas = deps_nuevas(wt, base, f, bajadas) if nombre in ("composer.json", "package.json") and st != "D" else \
            [l.strip()[:60] for l in mas if nombre in DEPS and re.search(DEPS[nombre], l)]
        if nuevas:
            av.append({"archivo": f, "motivo": f"dependencias nuevas o cambiadas ({', '.join(nuevas[:4])}): deben estar justificadas"})
        if bajadas:
            bl.append({"archivo": f, "motivo": f"baja de versión una dependencia ({', '.join(bajadas[:4])}): una bajada deshace "
                       "arreglos de esa librería (conversations#2276 bajó frontend-library sin que nadie lo viera). Se vuelve a "
                       "la versión anterior; si la spec pide bajarla, lo decide una persona"})
    # 21-oct (auditoría de Horacio): avisos que miran el diff entero, no un archivo
    modificados = [f for f, st in estados.items() if st == "M" and not TEST_RE.search(f) and CODIGO_RE.search(f)
                   and not NO_FUENTE_RE.search(f)]
    revs_por_archivo = reverts_recientes(wt, base, modificados)
    if revs_por_archivo:
        mb = git(wt, "merge-base", base, "HEAD").strip() or base
        fuente_base = {f: git(wt, "show", f"{mb}:./{f}").splitlines() if st == "M" else [] for f, st in estados.items()
                       if st != "D" and not TEST_RE.search(f) and CODIGO_RE.search(f)}
        ids_nuevos = set().union(*[_ids(mas_por_archivo[f]) - _ids(fb) for f, fb in fuente_base.items()]) if fuente_base else set()
    for f, revs in revs_por_archivo.items():
        con_vuelta = [(sha, titulo, motivo, v) for sha, titulo, motivo in revs if (v := vuelve_lo_revertido(wt, sha, f, ids_nuevos))]
        if con_vuelta:
            av.append({"archivo": f, "motivo": f"revert reciente en {f}: "
                       + " · ".join(f"{sha} {titulo}; motivo: {motivo[:200]}; el PR vuelve a traer {', '.join(v[:5])}"
                                    for sha, titulo, motivo, v in con_vuelta)
                       + ". ¿Este PR vuelve a introducir lo revertido? Tiene que decir por qué no"})
    front = []
    for f, st in estados.items():
        if st != "D" and FRONT_RE.search(f) and not TEST_RE.search(f) and not NO_FUENTE_RE.search(f):
            m = next((m for m in map(ACCESO_FRONT_RE.search, mas_por_archivo[f]) if m), None)
            if m:
                front.append((f, m.group(0)))
    # solo en repos con back propio (en la librería de front no hay servidor con el que comparar)
    if front and git(wt, "ls-tree", "-d", "--name-only", "HEAD", "back", "nova/backend", "nova-mcp-tool").strip():
        back_autoriza = any(BACK_RE.search(f) and (AUTORIZA_BACK_RE.search(f) or any(map(AUTORIZA_BACK_RE.search, mas_por_archivo[f])))
                            for f, st in estados.items() if st != "D" and not TEST_RE.search(f))
        if not back_autoriza:
            f, m = front[0]
            mas_f = f" y {len(front) - 1} archivo(s) más" if len(front) > 1 else ""
            av.append({"archivo": f, "motivo": f"control de acceso solo en el front («{m}»{mas_f}): el diff no toca la "
                       "autorización del back (back/**, nova/backend/**, nova-mcp-tool/**). ¿El endpoint, la tool de Nova o "
                       "el MCP validan lo mismo? Falta un test 403 del servidor o citar archivo:línea de la validación que ya existe"})
    av += tests_debiles(wt, rng, estados, mas_por_archivo)
    resumen = (f"{len(bl)} bloqueante(s), {len(av)} aviso(s) sobre {len(estados)} archivo(s)" if bl or av
               else f"sin hallazgos sobre {len(estados)} archivo(s)")
    return {"bloqueantes": bl, "avisos": av, "resumen": resumen}


if __name__ == "__main__":
    v = auditar(sys.argv[1], sys.argv[2])
    txt = json.dumps(v, ensure_ascii=False, indent=1)
    if len(sys.argv) > 3:
        open(sys.argv[3], "w").write(txt)
    print(txt)
