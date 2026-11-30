#!/usr/bin/env python3
"""Vigilante de GitHub del pipeline de Hermes (cron sin LLM, cada pocos minutos).

1. Issues abiertos de nova, conversations, accounts, communities, super-agents y wha-link (22-oct) -> tarjeta para Kiro
   (kiro-coder), por prioridad: seguridad > criticidad alta > media > resto de bugs. Salta features/REQ/roadmap
   (de momento solo bugs), etiqueta no-hermes, asignados a otra persona y los que ya tienen PR abierto.
   Sin push (~/pipeline/state/no-push): cada arreglo queda en una rama local agent/<repo>-<n>.
2. PRs abiertos de los autores a revisar (Jerry) -> worktree con el PR + tarjeta para
   `revisor` en modo "revisión de PR". Se repite cuando el PR recibe commits nuevos.
3. Nuestros PRs (ramas agent/*) -> si hay comentarios de revisión nuevos de otra persona
   o checks fallando en el último commit, tarjeta para `coder` sobre ese mismo worktree.

Imprime una línea por acción: el cron de Hermes la entrega por Discord. Sin salida = tick silencioso.
"""
import calendar, json, os, re, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
CONF = {
    "repo": "Funnelchat20/nova",
    "clone": HOME / "repos" / "nova",
    "worktrees": HOME / "repos" / "nova-wt",
    "review_authors": ["jerry-funnelchat"],
    "max_new_issue_cards_per_tick": 6,   # no inundar el tablero (18-oct: 3 → 6, Juan quiere sumar el backlog)
    "max_open_issue_cards": 60,   # 28-oct: 45 → 60           # tope de issues en cola + en curso, entre todos los repos (18-oct: 25 → 45)
    "max_open_per_repo": 25,   # 28-oct: 18 → 25   # 18-oct: 8 → 18 (accounts y conversations tienen ~100 abiertas)
}
FC = HOME / "Funnelchat"
# 14-nov (Juan: «completo para el issue, dejemos soluciones completas»): en estos repos el encargo pide TODO lo que pide el issue.
# Guilherme revisó 22 PRs de fun-api y dejó 93 puntos abiertos o corregidos: el aviso decía «Cambio mínimo», los criterios eran los
# genéricos de Laravel/Python y el issue y sus comentarios llegaban cortados. El runner y pedidos-watch tienen su propia copia de
# alcance_completo (no se importan entre sí). Volver a lo de antes sin instalar nada: touch ~/pipeline/state/alcance-completo-off.
ALCANCE_COMPLETO = {"fun-api"}
# Criterios del encargo de fun-api (reemplazan el bloque genérico de issue_body). {where} y {base} se rellenan ahí; el patrón
# `~/pipeline/gates.sh {where} {base}` va EXACTO: el runner saca la base de la tarjeta con un regex sobre ese texto.
CRITERIOS_FUN_API = """Criterios de aceptación:
- Cada pedido del issue (propuestas, casillas, entradas de «Tests» y «Docs», verificaciones, restricciones) queda entregado, o figura en la tabla «Pedidos del issue» con su estado y su motivo. Nada se omite por tamaño.
- Tests en Go, junto al código y en el estilo del archivo vecino. Los que reproducen un defecto deben FALLAR sin el arreglo y pasar con él (se comprueba automáticamente).
- Sin migraciones, sin dependencias nuevas y sin tocar las rutas vedadas; nada fuera de lo que pide el issue (sin refactors ni renombres).
- Lo que necesita una decisión del mantenedor o un dato de producción no se inventa: se entrega la parte que no depende de eso y la pregunta exacta queda en las notas.
Verificación:
- Prueba lo que tocas con `~/pipeline/repo-tests/fun-api.sh {where} {base} puntual <dir>/x_test.go`. NO corras ~/pipeline/gates.sh ni la suite completa: el pipeline los corre después (`~/pipeline/gates.sh {where} {base}`).
"""
# Frase del aviso de fun-api sobre cómo probar y qué queda sin verificar (la entrega el entorno de tests, 2-4 líneas). El operador
# reemplaza el marcador de abajo por la frase TAL CUAL: aguanta saltos de línea, comillas y «\» (cadena cruda entre triples
# comillas; lo único que no puede traer es una triple comilla doble) y entra al aviso en UNA línea. 14-nov (revisión): antes iba
# dentro de una cadena de una línea y una frase de dos líneas o con comillas dejaba el archivo con SyntaxError (el cron muerto
# para los 9 repos). Es la única vez que el marcador aparece en este archivo; sin rellenar, aviso_repo lo quita del encargo.
FRASE_TESTS_FUN_API = r"""
PRUEBAS: los gates de los criterios corren tus paquetes Go como el job «Test» del CI (Go del `toolchain` de go.mod, `go test -p 1 -race -count=1` con PostgreSQL 16 y las variables TEST_* del CI, Redis, el pooler PgBouncer y ffmpeg) y el lint sobre lo que cambias (gofmt, `goimports -local go.mau.fi/whatsmeow`, go vet, golangci-lint v2.13.2, go mod tidy y los hooks de pre-commit); un test suelto se corre con `~/pipeline/repo-tests/fun-api.sh . origin/main puntual dir/x_test.go`. Es rojo, como en el CI, un test que falla, una carrera de datos, un hallazgo de lint nuevo y un test o subtest que se salta: el CI solo admite los saltos declarados en scripts/testing/audit-go-tests.py, así que no uses t.Skip. El CI compila además con Go 1.26 (go.mod: go 1.26.0), así que no uses nada de la biblioteca estándar posterior a 1.26; lo que este entorno no corre (manager-funnelchat/, deploy/, scripts/, workflow-support/) y cada línea `[no-verificado]` que imprima el gate van a «No verificado» con su motivo.
"""
# kind: worktree (cada issue en su worktree) | shared (checkout único que monta el contenedor fcdev)
ISSUE_REPOS = {
    "nova": {"kind": "worktree", "clone": HOME / "repos" / "nova", "wts": HOME / "repos" / "nova-wt", "prefix": "issue-",
             "sin_issues": True},   # 17-nov (paso 0 del monorepo): nova cortada al monorepo el 16-nov; repo viejo congelado
    "super-agents": {"kind": "worktree", "clone": FC / "super-agents", "wts": HOME / "repos" / "sa-wt", "prefix": "issue-",
                     "sin_issues": True},   # 17-nov (paso 0): cortada al monorepo el 16-nov; repo viejo congelado
    "conversations": {"kind": "shared", "dir": FC / "conversations", "sin_issues": True},   # 17-nov (paso 0): cortada al monorepo el 16-nov; repo viejo congelado
    "accounts": {"kind": "shared", "dir": FC / "accounts", "sin_issues": True},   # 17-nov (paso 0): cortada al monorepo el 16-nov; repo viejo congelado
    "communities": {"kind": "shared", "dir": FC / "communities", "sin_issues": True},   # 17-nov (paso 0): cortada el 16-nov 23:33 UTC
    # 17-oct: librería de front compartida (header, layout): solo tareas del PO; merge-auto la trata como riesgo alto como mínimo
    "frontend-library": {"kind": "worktree", "clone": HOME / "repos" / "frontend-library", "wts": HOME / "repos" / "frontend-library-wt",
                         "prefix": "issue-", "base": "origin/production", "sin_issues": True},
    # 17-oct: servicios CRÍTICOS de WhatsApp. Solo tareas que asigna el PO (no se toman sus issues solos) y nada sale sin Juan.
    "wapi": {"kind": "worktree", "clone": HOME / "repos" / "wapi", "wts": HOME / "repos" / "wapi-wt", "prefix": "issue-",
             "base": "origin/main", "sin_issues": True},
    "wapi-gateway": {"kind": "worktree", "clone": HOME / "repos" / "wapi-gateway", "wts": HOME / "repos" / "wapi-gateway-wt",
                     "prefix": "issue-", "base": "origin/production", "sin_issues": True},
    # 22-oct (Juan): wha-link entra al alcance y SÍ toma sus issues (bugs de seguridad viejos #52-#54; dueño humano: Horacio).
    # Es el redirector PÚBLICO de enlaces de WhatsApp: merge-auto nunca lo mergea solo (aprueban Horacio o Juan). El deploy es
    # manual (workflow_dispatch de deploy.yml, producción solo desde un tag): mergear a main no despliega.
    # 28-oct (Juan): en wha-link se ignora la etiqueta no-hermes; sus issues también se toman.
    "wha-link": {"kind": "worktree", "clone": HOME / "repos" / "wha-link", "wts": HOME / "repos" / "wha-link-wt", "prefix": "issue-",
                 # 6-nov (B87): whalinks se cortó al monorepo el 30-oct y este repo quedó congelado (lo que se mergea acá no
                 # se despliega). No se toman issues nuevos de acá hasta que el pipeline trabaje en apps/whalinks del monorepo.
                 "base": "origin/main", "sin_ci": True, "ignorar_labels": {"no-hermes"}, "sin_issues": True,
                 "aviso": ("wha-link: redirector PÚBLICO de enlaces de WhatsApp (Laravel 11 en Vapor). Cambio mínimo, sin migraciones, "
                           "sin cambiar la forma de las URLs públicas ni las respuestas del redirector; el PR lo aprueba una persona "
                           "(Horacio o Juan). Tests PHPUnit en tests/ (raíz, no back/tests). fctest no aplica a este repo: prueba "
                           "puntual con `~/pipeline/repo-tests/wha-link.sh \"$PWD\" origin/main puntual tests/Feature/XTest.php`.\n")},
    # 28-oct (Juan): fun-api (fork de whatsmeow en Go + servidor api/ + panel manager-funnelchat; lo opera Guilherme en OKE)
    # entra al alcance SOLO EN LOCAL mientras Juan consigue el acceso a su infraestructura: «NO PR» en la tarjeta deja el
    # commit en la rama local y un .patch (deliver_local), y el clon tiene el push desactivado (pushurl inválido + pre-push).
    "fun-api": {"kind": "worktree", "clone": HOME / "repos" / "fun-api", "wts": HOME / "repos" / "fun-api-wt", "prefix": "issue-",
                "base": "origin/main", "solo_local": True,
                # 14-nov: alcance completo para el issue (ALCANCE_COMPLETO). «NO PR» sigue SIEMPRE al principio, en los dos avisos:
                # con ese texto el runner decide no hacer push. El aviso termina con la frase de cómo probar y qué queda sin
                # verificar (FRASE_TESTS_FUN_API, en una línea).
                "aviso": ("NO PR. fun-api es SOLO LOCAL por pedido de Juan (28-oct): no hagas push, no abras PRs ni releases, no "
                          "comentes, etiquetes ni cierres issues y no escribas nada en GitHub. El pipeline deja tu commit en la "
                          "rama local y un .patch. Es un fork de whatsmeow (Go) con el servidor `api/` y el panel "
                          "`manager-funnelchat/`, en producción para clientes reales; lo escribe, revisa y opera una sola persona, "
                          "Guilherme. ALCANCE (Juan, 14-nov): COMPLETO PARA EL ISSUE y nada más allá. Cada pedido del issue se "
                          "entrega o lleva su estado y su motivo en la tabla «Pedidos del issue»; no se recorta por tamaño ni se "
                          "agregan refactors. Qué significa «completo» en este repo y sus reglas están en el CONTEXTO DE fun-api, "
                          "al final de este encargo: mandan sobre las reglas generales. No se toca: tags, releases, VERSION, "
                          "CHANGELOG, .releaserc.json, .github/, docker/, la configuración de lint y de commits, ni nada bajo "
                          "deploy/ ni argo/ (una alerta o un panel que pida el issue va como texto en las notas, con su expresión y "
                          "su caso de prueba). No escribas migraciones (api/migrations/, manager-funnelchat/prisma/: producción las "
                          "aplica sola en el siguiente despliegue) ni agregues dependencias. Variable de entorno nueva: en "
                          "`api/.env.example` y con un valor por defecto seguro en el código (ese valor es el que corre en "
                          "producción). El tipo del commit decide la versión (feat = minor; fix, perf, refactor = patch; docs, "
                          "test, chore = nada): sin `!` ni BREAKING CHANGE. " + " ".join(FRASE_TESTS_FUN_API.split()) + "\n"),
                "criterios": CRITERIOS_FUN_API,
                # el cuerpo del issue entra hasta 30.000 caracteres (antes 12.000, y se cortaba dos veces: ver issue_body)
                "max_body": 30000,
                # el aviso de antes: es el que se usa con el interruptor state/alcance-completo-off (aviso_repo)
                "aviso_minimo": ("NO PR. fun-api es SOLO LOCAL por pedido de Juan (28-oct): no hagas push, no abras PRs ni releases, no "
                          "comentes, etiquetes ni cierres issues y no escribas nada en GitHub. El pipeline deja tu commit en la rama "
                          "local y un .patch. Es un fork de whatsmeow (Go, protocolo de WhatsApp Web) más el servidor `api/` "
                          "compatible con Z-API; está en producción para clientes reales. Lee su CLAUDE.md, AGENTS.md y RULES_.md y "
                          "respétalos, salvo lo que pida publicar, versionar o desplegar (PRs, tags, releases, VERSION, CHANGELOG, "
                          "deploy/, argo/, .github/): eso no se toca. Cambio mínimo. Tests en Go: en este VPS no hay `go` instalado; prueba "
                          "con `~/pipeline/repo-tests/fun-api.sh <worktree> origin/main puntual <dir>/x_test.go` (Docker golang 1.27.2 "
                          "con Redis efímero; corre los paquetes de esos archivos). El pipeline corre después la comparación contra "
                          "la base; en main ya fallan 2 tests de api/internal/statuscache (Redis real).\n")},
    # 6-nov (B88, Juan: «bug que entra, bug que se busca resolver»): la app móvil tenía 7 bugs que nadie miraba. Sus PR los revisa
    # una persona (merge-auto: REPOS_SOLO_PERSONA). Tests: ~/pipeline/repo-tests/funnelchat-mobile.sh (jest + tsc vs la base).
    "funnelchat-mobile": {"kind": "worktree", "clone": HOME / "repos" / "funnelchat-mobile", "wts": HOME / "repos" / "funnelchat-mobile-wt",
                          "prefix": "issue-", "base": "origin/main", "sin_ci": True,
                          "aviso": ("funnelchat-mobile: app móvil de Funnelchat (Expo / React Native, iOS y Android). Cambio mínimo. "
                                    "Tests con jest (`npx jest <archivo>`) y `npx tsc --noEmit`. Lo que depende de un teléfono real "
                                    "(notificaciones push, sonido, gestos, teclado) no se puede probar acá: arréglalo con la mejor "
                                    "evidencia del código, escribe el test de la lógica que sí se puede probar y di en el resumen qué "
                                    "hay que verificar a mano en el teléfono.\n")},
    # 17-nov (plan v3 §2.4): fuente 2, issues del monorepo (clave Funnelchat#<n>; la regla sale de app:<app> o de [<app>] en el
    # título). Se abre quitando sin_issues; además cada issue exige la entrada de su app (state/mono-entrada-<app>) y que su
    # regla no tenga sin_issues. Las reglas (aviso, criterios, cuarentena, ignorar_labels) son las de la regla, no las de acá.
    "Funnelchat": {"kind": "mono", "sin_issues": True},
}
# 18-oct (Juan: sumar las ~200 issues abiertas): las features también entran (pasan por el PO); quedan fuera roadmap, epics y preguntas
SKIP_LABELS = {"no-hermes", "roadmap", "broadcasts-v2", "question",
               # 21-oct (orden de issues): la etiqueta de tipo manda. Una pregunta no es trabajo; bug, mejora, fase,
               # tarea_tecnica y seguimiento entran.
               # 28-oct (Juan: «si se acaban los issues, los REQ, todo a cero»): los REQ y las épicas también entran, por el PO y
               # DESPUÉS de los bugs (van al final del orden). Los ítems del roadmap siguen por Notion (tick_roadmap).
               "tipo:pregunta"}
REQ_LABELS = {"tipo:req", "tipo:epica", "epic"}
STATE_F = HOME / "pipeline" / "state" / "github-watch.json"
# Product Owner: cada issue pasa primero por una spec que Juan aprueba en #specs-fischer. Apagar: touch state/po-off.
PO_OFF = HOME / "pipeline" / "state" / "po-off"
MAX_SPECS_PEND = 40   # 28-oct (Juan: «los 3 VPS a toda»): 25 → 40. specs esperando al PO o a Juan; más allá no se toman issues nuevos (18-oct: 15 → 25)
SPEC_PEND = ("po", "aprobar", "aclarar")
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
import fischer_discord as fd  # noqa: E402
import notion_ro as nro  # noqa: E402  (solo lectura, lista blanca de bases)
# 17-nov (plan v3 §2.1 y §4.7): lista de apps cortadas al monorepo y estado de cada regla (apps_mono.py, igual en los 3 VPS).
# Sin el módulo, toda regla cortada (CORTADAS_SIN_AM) queda en pausa: no se toma, no se lanza y no se prepara nada de ella.
try:
    import apps_mono as am  # noqa: E402
except Exception:
    am = None
MONO = "Funnelchat20/Funnelchat"
CORTADAS_SIN_AM = {"accounts", "conversations", "communities", "super-agents", "nova", "stats", "wha-link", "wapi-go",
                   "webhook-service", "frontend-library", "platform-gate", "wapi-gateway"}   # = apps_mono.RESPALDO (las 12 cortadas desde el PR #310; revisión 17-nov)
NUNCA_SIN_AM = {"wapi-go", "wapi-gateway", "platform-gate"}   # = apps_mono.NUNCA
Pausada = getattr(am, "Pausada", None) or type("Pausada", (Exception,), {})   # la levantan crear_issue_mono y preparar_tarea

ROADMAP_CADA_S = 1800          # el roadmap se mira cada 30 min (29-oct: antes 1 h)
MAX_FEATURES_PEND = 6          # features esperando al PO o a Juan (29-oct: 3 → 6)
ROADMAP_DEVS = (None, "Juan Manual Cano", "Jerry", "Jerry 2.0")   # 29-oct: los ítems asignados a Jerry también  # Fischer solo toma ítems sin dev o de Juan: los demás ya tienen dueño
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
LOG_F = HOME / "pipeline" / "logs" / "github-watch.log"   # 7-nov (B89): fallas de lo nuevo, sin ensuciar el canal (orden.py lo rota a los 5 MB)


def _log(msg):
    try:
        LOG_F.parent.mkdir(parents=True, exist_ok=True)
        with LOG_F.open("a") as fh:
            fh.write(time.strftime("%Y-%m-%dT%H:%M:%SZ ", time.gmtime()) + str(msg)[:500] + "\n")
    except Exception:
        pass


def kiro_prefijo():
    """Prefijo para los kiro-cli de las tarjetas: la cuenta de Kiro con más saldo que eligió limits-watch (27-oct: la
    principal se agotó; las demás tienen su login en ~/.kiro-cuentas/<alias>). Vacío = la sesión por defecto."""
    try:
        xdg = (json.loads((HOME / "pipeline" / "state" / "limits.json").read_text()).get("kiro_activa") or {}).get("xdg")
    except Exception:
        xdg = ""
    return f"XDG_DATA_HOME={xdg} " if xdg else ""


def sh(*args, cwd=None, check=True):
    r = subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, args))}: {r.stderr.strip()[:400]}")
    return r.stdout


def NO_PUSH():
    return (HOME / "pipeline" / "state" / "no-push").exists()


def alcance_completo(repo):
    """14-nov: ¿el encargo de este repo pide todo lo que pide el issue? Con state/alcance-completo-off todo vuelve a lo de antes."""
    return repo in ALCANCE_COMPLETO and not (HOME / "pipeline" / "state" / "alcance-completo-off").exists()


def aviso_repo(repo):
    """Aviso del repo para el encargo. 14-nov: un repo de ALCANCE_COMPLETO con el interruptor puesto usa su aviso de antes."""
    rc = ISSUE_REPOS.get(repo) or {}
    if repo in ALCANCE_COMPLETO and not alcance_completo(repo):
        return rc.get("aviso_minimo", rc.get("aviso", ""))
    # el marcador de FRASE_TESTS_FUN_API sin rellenar no se manda al encargo (va partido para que el reemplazo no lo toque)
    return rc.get("aviso", "").replace(" __FRASE" "_TESTS__", "")


def limite_cuerpo(repo):
    """Caracteres del cuerpo del issue que entran al encargo: 12.000, o max_body del repo con alcance completo (14-nov)."""
    return (ISSUE_REPOS.get(repo) or {}).get("max_body", 12000) if alcance_completo(repo) else 12000


# 17-nov (plan v3 §2.1): envoltorios de apps_mono que nunca rompen el tick. Sin el módulo (o si falla), lo cortado es pausa.
def _cortada(regla):
    if not regla:
        return False
    if am is None:
        return regla in CORTADAS_SIN_AM
    try:
        return bool(am.cortada(regla))
    except Exception as e:
        _log(f"am.cortada {regla}: {e}")
        return regla in CORTADAS_SIN_AM


def _nunca(regla):
    try:
        return bool(am.nunca(regla)) if am is not None else regla in NUNCA_SIN_AM
    except Exception:
        return regla in NUNCA_SIN_AM


def _entrada_abierta(regla):
    """¿state/mono-entrada-<app> y la regla trabajable? Sin apps_mono, nunca."""
    if am is None:
        return False
    try:
        return bool(am.entrada_abierta(regla))
    except Exception as e:
        _log(f"am.entrada_abierta {regla}: {e}")
        return False


def _regla_de_issue(i):
    """Regla de una issue del monorepo (app:<app> o [<app>] en el título); None si no se sabe o no hay apps_mono."""
    if am is None:
        return None
    try:
        return am.regla_de_issue(i)
    except Exception as e:
        _log(f"am.regla_de_issue #{i.get('number')}: {e}")
        return None


def _regla_spec(s):
    """La regla de una spec o de una tarea: s["regla"], la de s["app"] si s["repo"] es Funnelchat, o s["repo"]."""
    if am is not None:
        try:
            return am.regla_spec(s)
        except Exception:
            pass
    if s.get("regla"):
        return s["regla"]
    if s.get("repo") == "Funnelchat" and s.get("app"):
        return {"whalinks": "wha-link"}.get(s["app"], s["app"])
    return s.get("repo")


def _gh_pr(repo):
    """Repo de GitHub donde están los PRs de una regla: el monorepo si está cortada (o si es Funnelchat)."""
    if repo == "Funnelchat":
        return MONO
    try:
        return am.gh_pr(repo) if am is not None else f"Funnelchat20/{repo}"
    except Exception:
        return MONO if _cortada(repo) else f"Funnelchat20/{repo}"


def _app_de(regla):
    try:
        return (am.app(regla) if am is not None else None) or {"wha-link": "whalinks"}.get(regla, regla)
    except Exception:
        return {"wha-link": "whalinks"}.get(regla, regla)


def _cabecera_mono(regla, ws, rama, issue_repo=None, n=None):
    """17-nov (plan v3 §2.1): cabecera del encargo en el monorepo (am.encabezado). Una tarea de feature no tiene issue: si
    am.encabezado no la arma sin issue (o falla), va una cabecera con lo mismo (carpeta, rama, base, sin credenciales)."""
    try:
        cab = am.encabezado(regla, ws, rama, issue_repo, n)
        if cab and (n is not None or "None" not in cab):
            return cab.rstrip("\n") + "\n"
    except Exception as e:
        _log(f"am.encabezado {regla}: {e}")
    try:
        destino = am.destino(regla) or f"apps/{_app_de(regla)}"
    except Exception:
        destino = f"apps/{_app_de(regla)}"
    return (f"Código: monorepo {MONO}, carpeta {destino}; trabajas en {ws} (rama {rama}, base origin/main). No toques nada "
            f"fuera de {destino}: el push lo bloquea. Versiones: `git show <rev>:./<ruta>`. Rama, commits y PR: {destino}/AGENTS.md "
            "y el AGENTS.md de la raíz. En este worktree no hay credenciales de GitHub: no hagas fetch, push ni PRs; el pipeline "
            "ya trajo `origin/main` y tu rama, y sube la rama por vos.\n")


def gh_json(*args):
    return json.loads(sh("gh", *args) or "null")


def load_state():
    try:
        return json.loads(STATE_F.read_text())
    except Exception:
        return {"issues": {}, "reviews": {}, "ours": {}}


def save_state(st):
    STATE_F.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=2))
    tmp.replace(STATE_F)


def me():
    return sh("gh", "api", "user", "--jq", ".login").strip()


# 17-nov (Juan: «que todo salga desde Jerry y no con mi cuenta»): Jerry 2.0 publica con jerry-funnelchat. Hasta hoy publicaba
# con la cuenta de Juan, así que sus PRs y comentarios viejos son de juanmanuelcanchala-ai; y jerry-funnelchat la usa también
# Jerry 1.0 (issues de soporte, RETOMAR_AUTORES). Un PR es de Jerry 2.0 si lo abrió una de estas cuentas (o la que gh tiene hoy)
# en una rama agent/* o hermes/* (B79): los de Juan en otras ramas son de una persona y no se pisan, y los de Jerry 1.0 (fix/*,
# feat/*…) siguen siendo de Jerry 1.0. Copia de la regla de kiro-runner (pr_de_jerry); scorecard y el puente tienen la suya.
JERRY_LOGINS = frozenset({"jerry-funnelchat", "juanmanuelcanchala-ai"})   # la segunda, histórica (hasta el 17-nov)
JERRY_HISTORICO = "juanmanuelcanchala-ai"
RAMAS_JERRY = ("agent/", "hermes/")
# Comentarios de Jerry 2.0 en issues (ciclo de bugs y grupos de WhatsApp de dm_bandeja). Con jerry-funnelchat comenta también
# Jerry 1.0: un comentario de esa cuenta es de Jerry 2.0 solo si lleva una de estas marcas.
MARCAS_JERRY2 = ("Jerry 2.0 revisó este bug", "<!-- wa-grupos:")


def logins_jerry(login=None):
    """JERRY_LOGINS más la cuenta con la que gh publica hoy (`login`, o me() si no viene)."""
    yo = str(me() if login is None else login).strip().lower()
    return JERRY_LOGINS | {yo} if yo else JERRY_LOGINS


def pr_de_jerry(p, propios=JERRY_LOGINS):
    """True si el PR (dict de gh con author y headRefName) es de Jerry 2.0: cuenta del pipeline Y rama agent/* o hermes/*."""
    login = str((p.get("author") or {}).get("login") or "").lower()
    return bool(login) and login in propios and str(p.get("headRefName") or "").startswith(RAMAS_JERRY)


# 17-nov (revisión del cambio de cuenta): desde que los 3 VPS publican con jerry-funnelchat, la cuenta de Juan la usa solo Juan.
# El paso 3 del cambio escribe en este archivo la hora (ISO, UTC) en que el último VPS dejó de publicar con ella. Lo de esa
# cuenta de antes de esa hora es de Jerry 2.0; lo de después, de Juan (una persona). Sin el archivo, todo es de Jerry, como hoy.
CORTE_CUENTA_F = HOME / "pipeline" / "state" / "corte-cuenta-juan"


def corte_cuenta():
    """Epoch del corte de la cuenta de Juan, o None si todavía no se cambió. Si el archivo no se entiende, vale su mtime (nunca
    None: con el archivo puesto la cuenta ya es de Juan, y tomar sus respuestas por de Jerry sería perderlas)."""
    try:
        txt = CORTE_CUENTA_F.read_text().strip()
    except Exception:
        return None
    t = _ts(txt)
    if t:
        return t
    try:
        return CORTE_CUENTA_F.stat().st_mtime
    except Exception:
        return None


def de_cuenta_historica(login, creado, corte=None):
    """¿Ese comentario de la cuenta de Juan lo escribió Jerry 2.0? Sí si es anterior al corte (o si no hay corte)."""
    if str(login or "").lower() != JERRY_HISTORICO:
        return False
    corte = corte_cuenta() if corte is None else corte
    return not corte or _ts(creado) < corte


def comentario_de_jerry2(login, body, propios=JERRY_LOGINS, creado=None, corte=None):
    """¿Ese comentario de una issue lo escribió Jerry 2.0? Con juanmanuelcanchala-ai, sí hasta el corte (corte_cuenta; con esa
    cuenta no se distingue a Jerry de Juan) y no después: ahí es Juan respondiendo. Con otra cuenta del pipeline
    (jerry-funnelchat, que comparte con Jerry 1.0), solo si lleva una de sus marcas: lo demás de esa cuenta es de Jerry 1.0 y
    cuenta como respuesta de una persona, igual que antes. `creado`: created_at del comentario."""
    login = str(login or "").lower()
    if login == JERRY_HISTORICO:
        return de_cuenta_historica(login, creado, corte)
    return login in propios and any(m in str(body or "") for m in MARCAS_JERRY2)


def ensure_worktree(name, ref, branch=None, clone=None, wts=None):
    """Crea (o reutiliza) un worktree <wts>/<name> (por defecto, de nova). branch=None -> HEAD separado en ref."""
    clone, wts = clone or CONF["clone"], wts or CONF["worktrees"]
    path = wts / name
    if path.exists():
        return path
    wts.mkdir(parents=True, exist_ok=True)
    sh("git", "fetch", "-q", "origin", cwd=clone)
    if branch:
        sh("git", "worktree", "add", "-q", "-B", branch, str(path), ref, cwd=clone)
    else:
        sh("git", "worktree", "add", "-q", "--detach", str(path), ref, cwd=clone)
    # .env de ejemplo para que los tests del backend arranquen (sin secretos)
    for be in (path / "nova" / "backend", path / "back"):
        if (be / ".env.example").exists() and not (be / ".env").exists():
            (be / ".env").write_text((be / ".env.example").read_text())
    return path


def create_card(title, body, assignee, workspace, key, skills=(), priority=None, _otra=False, parents=()):  # sin skills forzadas: el contexto de Funnelchat lo trae Kiro en su steering
    args = ["hermes", "kanban", "create", title, "--assignee", assignee, "--workspace", f"dir:{workspace}",
            "--body-file", "-", "--idempotency-key", key, "--max-runtime", "3h", "--json"]
    if priority is not None:
        args += ["--priority", str(priority)]
    for s in skills:
        args += ["--skill", s]
    for p in parents:   # 17-nov (plan v3 §2.7): dependencias de las tareas de una feature rehecha (rehacer_spec)
        args += ["--parent", p]
    r = subprocess.run(args, input=body, env=ENV, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"kanban create: {r.stderr.strip()[:300]}")
    try:
        d = json.loads(r.stdout)
        cid = d.get("id") or d.get("task_id") or (d.get("task") or {}).get("id") or "?"
    except Exception:
        return r.stdout.strip()[:40]
    # 19-oct: la clave de idempotencia devuelve la tarea vieja aunque ya haya terminado (el kanban solo ignora las archivadas).
    # Al resetear las issues que el PO descartó por los PR de Jerry, 12 specs quedaron «po» apuntando a su tarjeta done y
    # llenaron MAX_SPECS_PEND: la fábrica dejó de tomar issues. Si vuelve una tarea terminada, se crea otra con clave nueva.
    if cid != "?" and not _otra:
        try:
            est = json.loads(sh("hermes", "kanban", "show", cid, "--json")).get("task", {}).get("status")
        except Exception:
            est = None
        if est in ("done", "archived"):
            return create_card(title, body, assignee, workspace, f"{key}-r{int(time.time())}", skills, priority, _otra=True,
                               parents=parents)
    return cid


VERIFY = """Verificación (corre desde la raíz del worktree):
- Loop rápido en cada intento: `~/pipeline/gates.sh "$PWD" origin/main` (tests afectados + seguridad).
- Tests puntuales: backend `cd nova/backend && uv run pytest -q tests/test_<x>.py`; los gates ya corren backend/MCP/frontend según lo que toques.
- Frontend Nova (si lo tocas): `cd nova/frontend && npm ci && npm run typecheck && npm run build`.
"""


def priority(i):
    """0 = más urgente. Seguridad > criticidad alta > media > bug sin criticidad > baja."""
    labels = {l["name"].lower() for l in i["labels"]}
    t = i["title"].lower()
    if "security" in labels or re.search(r"\b(security|seguridad|idor|ssrf|xss|inyecci|token|secreto|cross-tenant)\b", t):
        return 0
    if "criticidad:alto" in labels:
        return 1
    if "criticidad:medio" in labels:
        return 2
    if "bug" in labels or re.search(r"\b(bug|error|falla|no funciona|exception)\b", t):
        return 3
    return 4


def issue_body(repo, i, where, base, extra, cabecera=None):
    # 14-nov: i["body"] ya llega acotado (limite_cuerpo) y con los comentarios pegados detrás (issue_con_contexto). El segundo
    # corte de acá a 12.000 se comía los comentarios cuando el issue era largo: con alcance completo no se vuelve a cortar.
    # 17-nov (plan v3 §4.7): en el monorepo `repo` es la regla y la primera línea es la cabecera del monorepo (am.encabezado):
    # «Funnelchat20/<repo>» ya no es donde se programa.
    completo = alcance_completo(repo)
    texto = i.get('body') or '(sin descripción)'
    primera = cabecera.rstrip("\n") if cabecera else f"Repo: {repo} (Funnelchat20/{repo}), trabajo en {where}, rama actual. Base: `{base}`."
    cabeza = f"""{primera}
{extra}
Resuelve el issue #{i['number']} ({i['url']}): {i['title']}

{texto if completo else texto[:12000]}

"""
    if completo and (ISSUE_REPOS.get(repo) or {}).get("criterios"):   # criterios propios del repo en vez de los genéricos
        return cabeza + ISSUE_REPOS[repo]["criterios"].replace("{where}", str(where)).replace("{base}", str(base))
    return cabeza + f"""Criterios de aceptación:
- El problema descrito en el issue queda corregido (backend; el front solo si el issue lo exige).
- Hay tests que reproducen el problema: deben FALLAR sin el arreglo y pasar con él (se comprueba automáticamente). Pest/PHPUnit en back/tests para Laravel (sigue el estilo del archivo vecino), pytest para Python.\n- Si es un bug de seguridad o filtración: el test recorre el camino real (token/cabecera reales, no actingAs) y comprueba que el dato sensible no aparece en ninguna parte (serialize del job, logs, respuesta).
- Cambio mínimo y en el estilo del código vecino; sin tocar migraciones existentes ni datos de otros tenants.
- Si algo necesita una decisión de producto, resuelve la parte segura y deja la duda escrita en el resumen.
Verificación:
- Prueba solo lo que tocas (`fctest <repo> tests/...` o `uv run pytest <archivo>`). NO corras ~/pipeline/gates.sh ni la suite completa: el pipeline los corre después (`~/pipeline/gates.sh {where} {base}`).
"""


ISSUE_MIN_AGE_H = 6   # horas desde que se creó la issue
ISSUE_QUIET_H = 2     # horas desde su última edición/comentario
# 7-nov (B89): 106 de 129 bugs empezaban justo al salir de las 6 h, y de los 131 bugs de Jerry 1.0 y de Juan el equipo cerró solo
# 9 antes de las 6 h (con los demás autores, 44 de 68 antes de 2 h). Para esos dos autores, 2 h: bajar de ISSUE_QUIET_H no sirve.
ISSUE_MIN_AGE_CORTA_H = 2
CUARENTENA_CORTA_AUTORES = {"jerry-funnelchat", "juanmanuelcanchala-ai"}
CUARENTENA_CORTA_SIN = {"fun-api", "wapi", "wapi-gateway"}   # 7-nov (B89): repos con reglas propias, siguen con 6 h


# 17-nov (grupos de WhatsApp de Jerry): las issues que abre dm_bandeja.py con lo que reporta soporte se anotan en
# state/sin-cuarentena.json ({"issues": {"repo#n": {at, origen, caso}}}) y entran en el próximo tick, sin cuarentena_h ni
# ISSUE_QUIET_H (Juan: «que se ponga de una»). Lo demás no cambia: topes, saltos y labels. dm_bandeja.py NO crea tarjetas.
SIN_CUARENTENA_F = HOME / "pipeline" / "state" / "sin-cuarentena.json"


def sin_cuarentena():
    try:
        d = json.loads(SIN_CUARENTENA_F.read_text())
        return {str(k) for k in (d.get("issues") or {})} if isinstance(d, dict) and isinstance(d.get("issues"), dict) else set()
    except Exception:
        return set()


def _kanban_attach(cid, ruta):
    r = subprocess.run(["hermes", "kanban", "attach", str(cid), str(ruta)], env=ENV, capture_output=True, text=True, timeout=30,
                       stdin=subprocess.DEVNULL)
    return r.returncode == 0


def adjuntar_capturas(cid, key):
    """17-nov (revisión de los grupos de WhatsApp): las capturas que soporte mandó por WhatsApp para esta issue
    (~/whatsapp-jerry/avisar-en-prod.json, que escribe dm_bandeja.py) se adjuntan a la tarjeta apenas se crea, antes de que
    el PO empiece. Solo archivos de ~/whatsapp-jerry/media, como mucho 6. Devuelve las rutas adjuntadas (dm_bandeja.py no
    las vuelve a subir). Nunca lanza."""
    try:
        ent = json.loads((HOME / "whatsapp-jerry" / "avisar-en-prod.json").read_text()).get(key)
        base = (HOME / "whatsapp-jerry" / "media").resolve()
    except Exception:
        return []
    if not isinstance(ent, dict) or not cid or cid == "?":
        return []
    hechos = []
    for a in [a for a in ent.get("adjuntos") or [] if isinstance(a, str) and a.startswith("/")][:6]:
        try:
            p = Path(a).resolve(strict=True)
        except Exception:
            continue
        if not (p.is_relative_to(base) and p.is_file()):
            continue
        try:
            if not _kanban_attach(cid, p):
                break
        except Exception:
            break
        hechos.append(a)
    return hechos


def cuarentena_h(repo, i, labels):
    """Horas desde que se creó la issue antes de tomarla: 2 h para los bugs de Jerry 1.0 y de Juan, 6 h para el resto."""
    try:
        if repo not in CUARENTENA_CORTA_SIN and labels & BUG_LABELS \
                and ((i.get("author") or {}).get("login") or "").lower() in CUARENTENA_CORTA_AUTORES:
            return ISSUE_MIN_AGE_CORTA_H
    except Exception as e:   # 7-nov (B89): ante cualquier duda, la cuarentena de siempre
        _log(f"cuarentena_h {repo}#{i.get('number')}: {e}")
    return ISSUE_MIN_AGE_H


def age_h(iso):
    if not iso:
        return 1e9
    return (time.time() - calendar.timegm(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S"))) / 3600


def issue_context(repo, n, clone, tope=None):
    """Comentarios de la issue y ramas del equipo que mencionan su número (para no ignorar lo que ya se sabe).
    tope (14-nov, solo lo pasa issue_con_contexto con alcance completo): caracteres que pueden ocupar los comentarios en total."""
    txt = ""
    # 14-nov: con alcance completo, los últimos 12 comentarios de hasta 6.000 caracteres (antes 6 y 1.500: la revisión del
    # mantenedor con lo que dejó abierto llegaba cortada)
    cuantos, largo = (12, 6000) if alcance_completo(repo) else (6, 1500)
    try:
        d = gh_json("issue", "view", str(n), "-R", f"Funnelchat20/{repo}", "--json", "comments")
        cs = (d.get("comments") or [])[-cuantos:]
        if cs:
            cortes = [largo] * len(cs)
            if tope is not None:
                # 14-nov (revisión): con un issue enorme el encargo llegaba a 105.000 caracteres y el PO (lee 40.000) veía solo
                # los comentarios más VIEJOS y nunca los criterios. El tope se reparte desde el más reciente hacia atrás; el que
                # no entra entero se corta y los anteriores no van (lo dice una línea).
                for j in reversed(range(len(cs))):
                    cortes[j] = min(largo, tope) if tope >= 200 else 0
                    tope -= min(len(cs[j].get("body") or ""), cortes[j])
            txt += "\nCOMENTARIOS DE LA ISSUE (el más reciente pesa más que el título: soporte suele corregir la hipótesis inicial):\n"
            if not all(cortes):
                txt += f"(los {cortes.count(0)} comentarios anteriores a estos no entran por tamaño: `gh issue view {n} -R Funnelchat20/{repo} --comments`)\n"
            txt += "".join(f"- {c.get('createdAt', '')[:10]} @{(c.get('author') or {}).get('login')}: {(c.get('body') or '')[:k]}\n"
                           for c, k in zip(cs, cortes) if k)
    except Exception:
        pass
    try:
        if not clone:   # 17-nov (plan v3 §4.7): sin clon (monorepo sin clonar todavía) no se listan ramas; antes se miraba el cwd
            return txt
        refs = sh("git", "ls-remote", "--heads", "origin", cwd=clone, check=False).split("\n")
        # 14-nov (revisión): con alcance completo tampoco se listan jerry/<N>-… ni respaldo/…: son la ENTREGA ANTERIOR del pipeline
        # para este mismo issue (publicada el 12-nov; la que el mantenedor revisó y dejó con pendientes). Listadas acá, el texto
        # de abajo («si ya lo resuelve, verifícalo y dilo en vez de rehacerlo») invitaba al PO a darla por duplicada.
        propias = ("agent/", "hermes/") + (("jerry/", "respaldo/") if alcance_completo(repo) else ())
        ramas = [l.split("refs/heads/", 1)[1] for l in refs if "refs/heads/" in l
                 and re.search(rf"(?<!\d){n}(?!\d)", l.split("refs/heads/", 1)[1]) and not l.split("refs/heads/", 1)[1].startswith(propias)]   # hermes/*: respaldos de Fischer (17-oct)
        if ramas:
            txt += ("\nRAMAS DEL EQUIPO QUE MENCIONAN ESTA ISSUE (sin PR): " + ", ".join(ramas[:5])
                    + ". Revisa primero ese trabajo (`git log -p origin/<rama>`): si ya lo resuelve, verifícalo y dilo en vez de rehacerlo.\n")
    except Exception:
        pass
    return txt


def issue_con_contexto(repo, i):
    """El issue con el cuerpo acotado y, detrás, sus comentarios y las ramas del equipo: lo que leen el PO y el programador.
    14-nov: sale de tick_issues tal cual (el corte era [:12000] fijo) para que funapi-respec.py regenere el mismo encargo."""
    rc = ISSUE_REPOS[repo]
    cuerpo = (i.get("body") or "(sin descripción)")[:limite_cuerpo(repo)]
    # 14-nov (revisión): con alcance completo el encargo entero tiene que caber en los 40.000 caracteres que lee el PO (po_flow del
    # runner; si ese número cambia, cambia acá): a los comentarios les toca lo que deja el cuerpo, menos ~6.000 de aviso, cabecera
    # y criterios (que van al final).
    tope = max(40000 - 6000 - len(cuerpo), 0) if alcance_completo(repo) else None
    return {**i, "body": cuerpo + issue_context(repo, i["number"], rc.get("clone") or rc.get("dir"), tope)}


def encargo_worktree(repo, i, wt, base, branch, cabecera=None):
    """Cuerpo de la tarjeta de un issue en un repo con worktrees (14-nov: sale de tick_issues, mismo texto).
    17-nov (plan v3 §4.7): `cabecera` = la del monorepo (crear_issue_mono); `repo` es entonces la regla."""
    # 14-nov: en un repo solo local (fun-api) la frase del PR en borrador contradecía el «NO PR» del aviso
    destino = ("el pipeline la deja en local con un .patch cuando pasa la revisión."
               if alcance_completo(repo) and ISSUE_REPOS.get(repo, {}).get("solo_local")
               else "el pipeline sube la rama y abre el PR en borrador cuando pasa la revisión.")
    return issue_body(repo, i, wt, base, aviso_repo(repo) + f"Deja el commit en la rama actual {branch}; no hagas push ni abras PRs: "
                      + destino, cabecera=cabecera)


def open_issue_cards(st):
    return [k for k, v in st["issues"].items() if v.get("status") == "carded"]


def sync_specs(st):
    """Lleva a github-watch lo que pasó con las specs (lo escribe pedidos-watch / el PO): aprobada -> tarjeta para
    programar abierta; descartada -> no se vuelve a tomar. Devuelve cuántas siguen pendientes."""
    specs = fd.leer("specs").get("specs") or {}
    pend = 0
    for k, v in st["issues"].items():
        s = specs.get(k) or {}
        # 17-nov (plan v3 §2.7): una spec rehecha en el monorepo (rehacer_spec, p. ej. desde pedidos-watch) tiene tarjeta nueva:
        # se sigue esa y no la vieja (archivada), también si el registro ya estaba «carded» o «blocked»
        if s.get("rehecha_at") and s.get("status") == "aprobada" and s.get("impl_card") and v.get("card") != s["impl_card"] \
                and v.get("status") in ("spec", "carded", "blocked", "archived", "done"):
            st["issues"][k] = {"status": "carded", "card": s["impl_card"], "at": int(time.time()), "spec": True, "mono": True}
            continue
        if v.get("status") != "spec":
            continue
        # 17-nov (plan v3 §2.4): «pausada_mono» (aprobada pero su app no puede trabajar en el monorepo) no cuenta como pendiente
        if s.get("status") == "aprobada" and s.get("impl_card"):
            st["issues"][k] = {"status": "carded", "card": s["impl_card"], "at": int(time.time()), "spec": True}
        elif s.get("status") == "descartada":
            st["issues"][k] = {"status": "skipped", "reason": f"spec descartada: {s.get('motivo', '')[:120]}", "at": int(time.time())}
        elif s.get("status") in ("po", "aprobar"):
            # 19-oct: las «aclarar» quedan esperando a Juan (billing, planes, migraciones) y no gastan nada; contarlas
            # llenaba el tope (12 de 25) y frenaba issues que sí se pueden hacer
            pend += 1
    return pend


RETOMAR_AUTORES = {"jerry-funnelchat"}   # agente automático: sus PR se retoman y, al salir el nuestro, se cierran (18-oct)
RETOMAR_QUIETO_H = 24                    # PR de una persona sin movimiento en 1 día: también se retoma (29-oct, Juan: «de 1 semana a 1 día»)


def retomar_contexto(gh_repo, ps):
    """Texto para la issue: los PR abiertos que ya la intentan, para que el PO y el programador los RETOMEN."""
    filas = "".join(f"- #{p['number']} de @{(p.get('author') or {}).get('login')} ({'borrador, ' if p.get('isDraft') else ''}"
                    f"actualizado {str(p.get('updatedAt'))[:10]}): {p.get('title', '')[:100]}\n" for p in ps[:10])
    return ("\n\nPR ABIERTOS QUE YA INTENTAN RESOLVER ESTA ISSUE (sin review ni merge). RETÓMALOS en vez de empezar de cero: "
            f"revísalos (`gh pr diff <n> -R {gh_repo}` y `gh pr view <n> -R {gh_repo} --comments`), elige el mejor o combina lo "
            "útil de cada uno, tráelo a tu rama (`git fetch origin pull/<n>/head` + cherry-pick o copia) y complétalo con tests. "
            "Si ninguno sirve, dilo con la razón. En la descripción del PR pon «Retoma #<n> de @<autor>» por cada uno que uses.\n" + filas)


def tick_issues(st, out):
    global DIFICULTAD
    try:
        DIFICULTAD = json.loads((HOME / "pipeline" / "state" / "dificultad.json").read_text())
    except Exception:
        DIFICULTAD = {}
    pend_specs = sync_specs(st)
    # las tarjetas terminadas o bloqueadas dejan de contar como abiertas
    for k in open_issue_cards(st):
        cid = st["issues"][k].get("card")
        try:
            t = json.loads(sh("hermes", "kanban", "show", cid, "--json")).get("task", {})
        except Exception:
            continue
        if t.get("status") in ("done", "blocked", "archived"):
            st["issues"][k]["status"] = t["status"]
    if len(open_issue_cards(st)) >= CONF["max_open_issue_cards"]:
        return
    propios = logins_jerry()   # 17-nov (cuenta propia): las cuentas del pipeline, no solo la de hoy
    cands = []
    libres = sin_cuarentena()
    for repo, rc in ISSUE_REPOS.items():
        if rc.get("sin_issues"):
            continue
        # 17-nov (plan v3 §2.4): fuente 1 (repo viejo de una app cortada) solo con la entrada de esa app abierta
        # (state/mono-entrada-<app>); fuente 2 (repo == "Funnelchat", issues del monorepo): la regla de cada issue, más abajo.
        # En los dos casos los PRs que ya nombran la issue están en el monorepo.
        fuente2 = repo == "Funnelchat"
        mono = fuente2 or _cortada(repo)
        if (fuente2 and am is None) or (mono and not fuente2 and not _entrada_abierta(repo)):
            continue
        gh_repo = f"Funnelchat20/{repo}"
        gh_prs = MONO if mono else gh_repo
        if sum(1 for k in open_issue_cards(st) if k.startswith(f"{repo}#")) >= CONF["max_open_per_repo"]:
            continue
        issues = gh_json("issue", "list", "-R", gh_repo, "--state", "open", "--limit", "200",
                         "--json", "number,title,body,labels,assignees,url,createdAt,updatedAt,author")   # 7-nov (B89): author, para la cuarentena
        prs = gh_json("pr", "list", "-R", gh_prs, "--state", "open", "--limit", "200",
                      *(["--label", f"app:{_app_de(repo)}"] if mono and not fuente2 else []),
                      "--json", "number,body,headRefName,title,closingIssuesReferences,author,updatedAt,isDraft,state")
        referenced, prs_de = set(), {}
        for p in prs:
            if mono:   # 17-nov: en el monorepo, solo las referencias de cierre a una issue de ESTE repo (fuente 1: el viejo)
                refs = {x["number"] for x in p.get("closingIssuesReferences") or [] if _cierra_issue_de(x, repo)}
            else:
                refs = {x["number"] for x in p.get("closingIssuesReferences") or []}
            text = f"{p.get('body') or ''} {p.get('title') or ''} {p.get('headRefName') or ''}"
            for i in issues:
                # 17-nov (plan v3 §2.4): en el monorepo también «Closes Funnelchat20/<repo>#n» (así cierran los PRs de la fuente 1)
                pref = rf"(?:Funnelchat20/{re.escape(repo)})?" if mono else ""
                if re.search(rf"(?i)\b(clos|fix|resolv)\w*:?\s+{pref}#{i['number']}\b|(^|[/-])(issue|fix|feat)-{i['number']}\b", text):
                    refs.add(i["number"])
            referenced |= refs
            for n in refs:
                prs_de.setdefault(n, []).append(p)
        def activos_de(n):
            """(PRs abiertos de otros que nombran la issue, los de una persona con movimiento reciente). `prs` es la lista
            --state open de ESTE tick: un PR que se mergeó, se cerró o se revirtió ya no está."""
            # 1-nov (B79): Juan abre sus PRs a mano con la misma cuenta que el pipeline (login). Un PR de esa cuenta es del pipeline
            # solo si su rama es agent/* o hermes/*; si no, es de una persona y no se pisa (t_0afeb98d duplicó conversations#2804).
            # 17-nov: la cuenta puede ser cualquiera de las del pipeline (JERRY_LOGINS: la de Juan, histórica, y jerry-funnelchat)
            def de_jerry(p):
                return pr_de_jerry(p, propios)
            ps = [p for p in prs_de.get(n, []) if not de_jerry(p) and p.get("state", "OPEN") == "OPEN"]
            return ps, [p for p in ps if (p.get("author") or {}).get("login") not in RETOMAR_AUTORES and age_h(p.get("updatedAt")) < RETOMAR_QUIETO_H]

        for i in issues:
            key = f"{repo}#{i['number']}"
            if repo == "nova" and str(i["number"]) in st["issues"]:  # claves antiguas de nova
                continue
            regla = repo
            if fuente2:
                # 17-nov (plan v3 §2.4): la regla de la issue; sin app, de NUNCA, sin la entrada abierta o con sin_issues, no
                # se toma (las que no tienen app van una vez por día a #infra: tick_mono_avisos)
                regla = _regla_de_issue(i)
                if not regla or _nunca(regla) or not _cortada(regla) or (ISSUE_REPOS.get(regla) or {}).get("sin_issues") \
                        or not _entrada_abierta(regla):
                    continue
            rcr = ISSUE_REPOS.get(regla) or {}   # 17-nov: ignorar_labels y cuarentena salen de la regla
            # 21-oct (auditoría de Horacio, accounts#1061): el salto «ya tiene un PR abierto activo» quedaba para siempre. #1061 se
            # saltó el 18-oct por #1063 de dev-horacio; #1063 se mergeó y se revirtió (#1203) el 20-oct, la issue se reabrió sin ningún
            # PR abierto y el pipeline la seguía salteando. Ahora el salto se revisa en cada tick contra los PRs OPEN de verdad: si
            # ya ninguno la nombra con movimiento reciente, se borra el registro y la issue vuelve a evaluarse (PO, cupos, cuarentena).
            # 21-oct (revisión g4): volver a evaluar publica hacia afuera (spec en #specs-fischer o, con po-off, tarjeta y PR), y
            # #1061 se revirtió a pedido de Horacio. Por eso va APAGADO por defecto: sin state/reevaluar-saltos solo anota en seco
            # en st["issues_reevaluables"] qué issues volverían a entrar; con el archivo, las reevalúa de verdad.
            rec = st["issues"].get(key)
            if rec and rec.get("status") == "skipped" and str(rec.get("reason", "")).startswith("ya tiene un PR abierto activo"):
                _, act = activos_de(i["number"])
                if act:
                    rec["prs"] = sorted({p["number"] for p in act})
                    st.get("issues_reevaluables", {}).pop(key, None)
                elif not (HOME / "pipeline" / "state" / "reevaluar-saltos").exists():
                    st.setdefault("issues_reevaluables", {}).setdefault(key, {"antes": rec.get("prs") or rec.get("reason"), "at": int(time.time())})
                else:
                    st.setdefault("issues_reevaluadas", []).append({"issue": key, "antes": rec.get("prs") or rec.get("reason"), "at": int(time.time())})
                    st["issues_reevaluadas"] = st["issues_reevaluadas"][-50:]
                    st.get("issues_reevaluables", {}).pop(key, None)
                    del st["issues"][key]
            if key in st["issues"]:
                continue
            labels = {l["name"].lower() for l in i["labels"]} - rcr.get("ignorar_labels", set())
            assignees = {a["login"] for a in i["assignees"]}
            # Cuarentena: las issues nacen con una hipótesis que el equipo corrige en horas (conv#2126, acc#911).
            # No se registra: se vuelve a mirar en el próximo tick. 7-nov (B89): 2 h para los bugs de Jerry 1.0 y de Juan.
            if priority(i) != 0 and key not in libres and (age_h(i.get("createdAt")) < cuarentena_h(regla, i, labels)
                                                           or age_h(i.get("updatedAt")) < ISSUE_QUIET_H):
                continue
            ref = re.search(r"(?i)(duplicad[oa] de|seguimiento de|follow-?up (?:of|de)|dup(?:licate)? of)\s+#(\d+)", i.get("body") or "")
            if ref and f"{repo}#{ref.group(2)}" in open_issue_cards(st):
                continue  # ya hay una tarjeta abierta para la issue relacionada
            reason, skip_prs = None, None
            if labels & SKIP_LABELS or re.match(r"^\s*(\[?roadmap|archivar (el )?(change|cambio))", i["title"], re.I):   # archivar OpenSpec: lo hace quien mergea (17-oct)
                tipo = next((l for l in sorted(labels) if l.startswith("tipo:")), "")
                reason = f"{tipo} (necesita spec o decisión de producto)" if tipo in ("tipo:req", "tipo:epica") else (tipo or "roadmap/epic/pregunta")
            elif i["number"] in referenced:   # 18-oct: las asignadas a otra persona también se hacen (Juan)
                # 18-oct (Juan): los PR de Jerry (agente automático, hasta 8 por issue) o sin movimiento en 7 días se RETOMAN;
                # si una persona tiene un PR activo, no se le pisa el trabajo
                ps, activos = activos_de(i["number"])
                if activos:
                    reason = "ya tiene un PR abierto activo de " + ", ".join(sorted({p["author"]["login"] for p in activos}))
                    skip_prs = sorted({p["number"] for p in activos})
                elif ps:
                    i = {**i, "body": (i.get("body") or "") + retomar_contexto(gh_prs, ps)}   # 17-nov: los PRs, del monorepo
            if reason:
                st["issues"][key] = {"status": "skipped", "reason": reason, "at": int(time.time())}
                if skip_prs:
                    st["issues"][key]["prs"] = skip_prs   # para revisar el salto en los próximos ticks (accounts#1061)
                continue
            # 18-oct (Juan): primero las fáciles, después las medias, al final las difíciles (clasificar-issues.py);
            # la seguridad va siempre primero y lo que no está clasificado cuenta como media
            dif = {"facil": 0, "media": 1, "dificil": 2}.get((DIFICULTAD.get(key) or {}).get("dif"), 1)
            es_req = bool(labels & REQ_LABELS) or bool(re.match(r"^\s*(req\b|\[?[ée]pica|epic)", i["title"], re.I))
            if es_req:
                i = {**i, "body": (i.get("body") or "") + "\n\nNOTA DEL OPERADOR (28-oct): es un REQ o una épica de producto. Si es "
                     "grande, la spec arranca por la primera fase más chica que aporte valor, acotada a un repo, y deja el resto escrito "
                     "como tareas aparte. Lo que sea de precios, planes, legal o de otro equipo va a «aclarar»."}
            cands.append((2 if es_req else 0 if priority(i) == 0 else 1, dif, priority(i), -i["number"], repo, i))
    created = 0
    for *_, repo, i in sorted(cands, key=lambda c: c[:4]):
        if created >= CONF["max_new_issue_cards_per_tick"] or len(open_issue_cards(st)) >= CONF["max_open_issue_cards"]:
            break
        if not PO_OFF.exists() and pend_specs >= MAX_SPECS_PEND:
            break
        if sum(1 for k in open_issue_cards(st) if k.startswith(f"{repo}#")) >= CONF["max_open_per_repo"]:
            continue
        if repo == "Funnelchat" or _cortada(repo):
            # 17-nov (plan v3 §2.4 y §4.7): apps cortadas, por crear_issue_mono (workspace y cabecera del monorepo; nunca el clon
            # viejo). Con la entrada abierta, el tope es TOPE_ABIERTA tarjetas por app (am.trabajable con tope).
            regla = _regla_de_issue(i) if repo == "Funnelchat" else repo
            try:
                ok, motivo = am.trabajable(regla) if am is not None else (False, "sin apps_mono")
            except Exception as e:
                ok, motivo = False, f"error: {e}"
            if not ok:
                _log(f"tick_issues {repo}#{i['number']}: {regla} no trabajable ({motivo})")
                continue
            try:
                crear_issue_mono(st, repo, i, out)
            except Pausada as e:
                _log(f"tick_issues {repo}#{i['number']}: en pausa ({e})")
                continue
            pend_specs += 1
            created += 1
            continue
        rc, n = ISSUE_REPOS[repo], i["number"]
        branch = f"agent/{repo}-{n}"
        i = issue_con_contexto(repo, i)   # 14-nov: el corte del cuerpo sale de limite_cuerpo (12.000 salvo alcance completo)
        if rc["kind"] == "worktree":
            # 22-oct (wha-link): la base y el aviso salen de ISSUE_REPOS, como en preparar_tarea (antes origin/main fijo)
            base = rc.get("base", "origin/main")
            wt = ensure_worktree(f"{rc['prefix']}{n}", base, branch, clone=rc["clone"], wts=rc["wts"])
            body = encargo_worktree(repo, i, wt, base, branch)   # 14-nov: el aviso sale de aviso_repo (interruptor)
            ws = wt
        else:
            ws = rc["dir"]
            body = (f"PREPARAR: shared {repo} {branch}\n"
                    + issue_body(repo, i, ws, "__BASE__", f"Deja el commit en la rama actual {branch} (no crees otra rama, no cambies de rama, no hagas push ni abras PRs: "
                    "el pipeline sube la rama y abre el PR en borrador cuando pasa la revisión)."))
        prio = ["seguridad", "crítica alta", "crítica media", "bug", "otro"][priority(i)]
        if not PO_OFF.exists():
            # La tarjeta para programar la crea pedidos-watch cuando Juan aprueba la spec (mismo título, cuerpo y clave).
            key = f"{repo}#{n}"
            fd.actualizar_spec(key, status="po", title=f"[{repo}#{n}] {i['title'][:90]}", body=body, workspace=str(ws),
                               key=f"issue-{repo}-{n}", url=i["url"], repo=repo, n=n, at=int(time.time()), notas=[])
            cid = create_card(f"[spec {repo}#{n}] {i['title'][:85]}", f"MODO SPEC\nSPEC: {key}\n", "kiro-coder",
                              str(HOME / "repos" / "ro"), f"spec-{repo}-{n}", priority=[9, 8, 7, 6, 5][priority(i)])
            fd.actualizar_spec(key, card=cid)
            st["issues"][key] = {"status": "spec", "card": cid, "at": int(time.time())}
            adj = adjuntar_capturas(cid, key)   # 17-nov: capturas de soporte (grupos de WhatsApp), antes de que empiece el PO
            if adj:
                st["issues"][key]["adjuntos"] = adj
            pend_specs += 1
            out.append(("Issues tomados", f"[{repo}#{n}]({i['url']}) {i['title'][:80]}\n  prioridad {prio} · pasa por el PO (spec en #specs-fischer) · tarjeta `{cid}`"))
            created += 1
            continue
        cid = create_card(f"[{repo}#{n}] {i['title'][:90]}", body, "kiro-coder", ws, f"issue-{repo}-{n}")
        st["issues"][f"{repo}#{n}"] = {"status": "carded", "card": cid, "at": int(time.time())}
        adj = adjuntar_capturas(cid, f"{repo}#{n}")
        if adj:
            st["issues"][f"{repo}#{n}"]["adjuntos"] = adj
        out.append(("Issues tomados", f"[{repo}#{n}]({i['url']}) {i['title'][:80]}\n  prioridad {prio} · rama local `{branch}` · tarjeta `{cid}`"))
        created += 1


# ── 17-nov (plan v3 §2.4, §2.7 y §4.7): entrada de las apps cortadas al monorepo ─────────────────────────────────────────
# Dos fuentes (v2 §2.2): la issue del repo viejo (clave <repo>#n, rama agent/<regla>-<n>) y la del monorepo (clave
# Funnelchat#n, rama agent/<app>-m<n>, título «[Funnelchat#n] <app>: …»). Las dos pasan por crear_issue_mono: workspace en el
# monorepo (worktree de apps_mono o, en las Laravel, el checkout compartido de siempre), nunca el clon viejo congelado.

def _cierra_issue_de(x, repo):
    """¿La referencia de cierre `x` (closingIssuesReferences de un PR del monorepo) es una issue de `repo`? Por
    repository.name o, si gh no lo trae, por la URL; sin ninguno de los dos, solo vale para las issues del monorepo."""
    nombre = (x.get("repository") or {}).get("name") if isinstance(x, dict) else None
    if not nombre:
        m = re.search(r"github\.com/[^/]+/([^/]+)/issues/", str((x or {}).get("url") or ""))
        nombre = m.group(1) if m else None
    if not nombre:
        return repo == "Funnelchat"
    return nombre.lower() == repo.lower()


def _contexto_mono(repo, regla, i):
    """Como issue_con_contexto, para una regla cortada: topes de la regla, comentarios de la issue (repo viejo o monorepo) y
    las ramas que la nombran en el clon del monorepo (si todavía no está clonado, ninguna)."""
    cuerpo = (i.get("body") or "(sin descripción)")[:limite_cuerpo(regla)]
    tope = max(40000 - 6000 - len(cuerpo), 0) if alcance_completo(regla) else None
    clon = getattr(am, "CLON", None)
    clon = clon if clon and Path(clon).is_dir() else None
    return {**i, "body": cuerpo + issue_context(repo, int(i["number"]), clon, tope)}


def _encargo_mono(repo, i, regla=None):
    """Workspace y cuerpo de la tarjeta de una issue de una app cortada. Fuente 1 (`repo` = el repo viejo): worktree
    issue-<n>; fuente 2 (`repo` = "Funnelchat"): worktree issue-m<n>. Levanta Pausada sin apps_mono, sin app, en NUNCA, con
    una regla sin cortar o si la regla no es trabajable (lanzar=True, sin tope; también en las shared, que no pasan por
    am.worktree: verificación 17-nov)."""
    n = int(i["number"])
    if am is None:
        raise Pausada(f"{repo}#{n}: sin apps_mono las apps cortadas quedan en pausa")
    fuente2 = repo == "Funnelchat"
    regla = regla or (am.regla_de_issue(i) if fuente2 else repo)
    if not regla:
        raise Pausada(f"Funnelchat#{n}: no sé de qué app es (falta la etiqueta app:<app> o el prefijo [<app>] en el título)")
    if am.nunca(regla):
        raise Pausada(f"{repo}#{n}: {regla} es solo con Juan (NUNCA)")
    if not am.cortada(regla):
        raise Pausada(f"{repo}#{n}: {regla} no está cortada al monorepo")
    ok, motivo = am.trabajable(regla, lanzar=True, tope=False)   # verificación 17-nov: antes solo lo miraba am.worktree
    if not ok:
        raise Pausada(f"{repo}#{n}: {regla} no trabajable ({motivo})")
    app = am.app(regla) or regla
    rama = f"agent/{app}-m{n}" if fuente2 else f"agent/{regla}-{n}"
    nombre = f"issue-m{n}" if fuente2 else f"issue-{n}"
    i = _contexto_mono(repo, regla, i)
    rc = ISSUE_REPOS.get(regla) or {}
    if rc.get("kind") == "shared":
        # C4: las Laravel siguen con su checkout compartido que monta fcdev (en la etapa 2, ~/Funnelchat/<app> es el enlace al
        # monorepo); el runner lo prepara con PREPARAR y no lo prepara si sigue siendo el clon viejo (paquete D)
        ws, wt = Path(rc["dir"]), None
        body = (f"PREPARAR: shared {regla} {rama}\n"
                + issue_body(regla, i, ws, "__BASE__", f"Deja el commit en la rama actual {rama} (no crees otra rama, no cambies de "
                             "rama, no hagas push ni abras PRs: el pipeline sube la rama y abre el PR en borrador cuando pasa la revisión).",
                             cabecera=_cabecera_mono(regla, ws, rama, repo, n)))
    else:
        wt, ws = am.worktree(regla, nombre, rama)
        # el cuerpo de siempre (aviso, criterios y topes de la regla) con la línea exacta `~/pipeline/gates.sh {ws} origin/main`
        body = encargo_worktree(regla, i, ws, "origin/main", rama, cabecera=_cabecera_mono(regla, ws, rama, repo, n))
    tit = i["title"]
    if fuente2:   # «[whalinks] …» (dm_bandeja): la app ya va como «<app>: »
        tit = re.sub(r"^\s*\[[^\]]{1,40}\]\s*", "", tit) or tit
    corto = (f"{app}: " if fuente2 else "") + tit
    return {"n": n, "regla": regla, "app": app, "rama": rama, "ws": ws, "wt": wt, "body": body, "corto": corto,
            "title": f"[{repo}#{n}] {corto[:90]}"}


def crear_issue_mono(st, repo, i, out, forzada_por=None):
    """La única entrada de una issue de una app cortada (tick_issues y lanzar_issues.py): workspace en el monorepo, spec para
    el PO (status «po», mono=True, con regla, app y workspace) y su tarjeta [spec …]. Siempre pasa por el PO, también con
    po-off: en el piloto la spec la aprueba Juan con ✅. Devuelve la tarjeta de spec. Levanta Pausada sin tocar nada."""
    e = _encargo_mono(repo, i)
    n, key = e["n"], f"{repo}#{e['n']}"
    prio = priority(i)
    extra = {"forzada_por": forzada_por} if forzada_por else {}
    fd.actualizar_spec(key, status="po", title=e["title"], body=e["body"], workspace=str(e["ws"]), key=f"issue-{repo}-{n}",
                       url=i["url"], repo=repo, n=n, app=e["app"], regla=e["regla"], mono=True, rama=e["rama"],
                       at=int(time.time()), notas=[], **extra)
    cid = create_card(f"[spec {key}] {e['corto'][:85]}", f"MODO SPEC\nSPEC: {key}\n", "kiro-coder", str(HOME / "repos" / "ro"),
                      f"spec-{repo}-{n}", priority=[9, 8, 7, 6, 5][prio])
    fd.actualizar_spec(key, card=cid)
    st["issues"][key] = {"status": "spec", "card": cid, "at": int(time.time()), "mono": True, **extra}
    adj = adjuntar_capturas(cid, key)   # clave de la fuente: <repo>#n o Funnelchat#n (la que anota dm_bandeja)
    if adj:
        st["issues"][key]["adjuntos"] = adj
    out.append(("Issues tomados", f"[{key}]({i['url']}) {i['title'][:80]}\n  prioridad "
                f"{['seguridad', 'crítica alta', 'crítica media', 'bug', 'otro'][prio]} · monorepo ({e['regla']}, rama "
                f"`{e['rama']}`) · pasa por el PO (spec en #specs-fischer) · tarjeta `{cid}`" + (" · lanzada a mano" if forzada_por else "")))
    return cid


_PW = []


def _pw():
    """pedidos-watch como módulo, solo por sus textos (spec_aprobada, FEATURE_TAREA, autorizar_cards, traza): la tarjeta
    rehecha lleva el mismo texto que la que crea _t_aprobar. No tiene efectos al importarse."""
    if not _PW:
        import importlib.util
        sp = importlib.util.spec_from_file_location("pw_textos", HOME / ".hermes" / "scripts" / "pedidos-watch.py")
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        _PW.append(m)
    return _PW[0]


def _tarea_kanban(cid):
    try:
        return json.loads(sh("hermes", "kanban", "show", cid, "--json")).get("task") or {}
    except Exception:
        return None


def _archivar(ids):
    """`hermes kanban archive` (nunca complete: B100). Devuelve las que siguen sin archivar."""
    ids = [c for c in ids if c]
    if not ids:
        return []
    r = subprocess.run(["hermes", "kanban", "archive", *ids], env=ENV, capture_output=True, text=True)
    if r.returncode == 0:
        return []
    return [c for c in ids if (_tarea_kanban(c) or {}).get("status") != "archived"]


def rehacer_spec(k, forzada_por=None, s=None, st=None, pw=None):
    """Retoma en el monorepo una spec «aprobada» con su tarjeta vieja (clon congelado) o una «pausada_mono», sin volver a
    pasar por el PO: arma el workspace del monorepo (issue: el de crear_issue_mono; feature: preparar_tarea(forzada=True)
    para cada tarea de una regla cortada), crea la tarjeta para programar con el texto de _t_aprobar, actualiza la spec
    (workspace, mono, regla, app, status «aprobada», impl_card/impl_cards) y archiva la tarjeta vieja (archive, nunca
    complete). Devuelve una línea para el operador.
    `s`: la spec viva cuando la llama pedidos-watch con el lock de specs ya tomado (se modifica esa y no se toma el lock;
    por eso acá apps_mono se consulta siempre con tope=False, que no lee specs.json). Sin `s` toma el lock él mismo.
    El tope del piloto (trabajable con lanzar=True) lo exige quien lo llama: lanzar_issues.py --rehacer."""
    if s is not None:
        return _rehacer(k, s, forzada_por, st, pw)
    with fd.estado("specs") as sp:
        s = (sp.get("specs") or {}).get(k)
        if s is None:
            raise ValueError(f"{k}: no hay spec")
        return _rehacer(k, s, forzada_por, st, pw)


def _rehacer(k, s, forzada_por, st, pw):
    if am is None:
        raise Pausada(f"{k}: sin apps_mono las apps cortadas quedan en pausa")
    if s.get("status") not in ("aprobada", "pausada_mono"):
        raise ValueError(f"{k}: está «{s.get('status')}»; se rehacen solo las specs aprobadas (tarjeta vieja) o en pausada_mono")
    pw = pw or _pw()
    ahora = int(time.time())
    if s.get("tipo") == "feature":
        ids, nuevas, viejas = _rehacer_feature(k, s, pw)
        s.update(status="aprobada", impl_cards=ids, aprobada_at=ahora, rehecha_at=ahora, rehechas=nuevas)
        if viejas:
            s["rehecha_de"] = viejas
        try:
            pw.autorizar_cards(k, nuevas)   # como _t_aprobar: si la spec está autorizada, sus tareas nuevas también
        except Exception:
            pass
        tarjetas, dest = nuevas, f"{len(nuevas)} tarea(s) en el monorepo ({', '.join(nuevas)})"
    else:
        cid, e, viejas = _rehacer_issue(k, s, pw)
        s.update(status="aprobada", impl_card=cid, aprobada_at=ahora, rehecha_at=ahora, workspace=str(e["ws"]), body=e["body"],
                 mono=True, regla=e["regla"], app=e["app"], rama=e["rama"])
        if viejas:
            s["rehecha_de"] = viejas[0]
        if st is not None:
            st.setdefault("issues", {})[k] = {"status": "carded", "card": cid, "at": ahora, "spec": True, "mono": True}
        tarjetas, dest = [cid], f"tarjeta {cid} en {e['ws']} (rama {e['rama']})"
    s.pop("nota_mono", None)
    if forzada_por:
        s["rehecha_por"] = forzada_por
    fallidas = _archivar(viejas)
    msg = f"{k}: rehecha en el monorepo, {dest}"
    hechas = [c for c in viejas if c not in fallidas]
    if hechas:
        msg += f"; archivé la vieja: {', '.join(hechas)}"
    if fallidas:
        msg += f"; NO pude archivar {', '.join(fallidas)} (archívalas a mano)"
    try:
        pw.traza("operador" if forzada_por else "pipeline", "programador", "spec rehecha en el monorepo", spec=k, tarjetas=tarjetas,
                 viejas=viejas)
    except Exception:
        pass
    if s.get("thread"):
        try:
            fd.post(s["thread"], f"La retomo en el monorepo (plan v3 §2.7): {dest}."
                    + (f" La tarjeta vieja ({', '.join(viejas)}) queda archivada." if viejas and not fallidas else ""))
        except Exception as ex:
            msg += f" (no pude avisar en el hilo: {str(ex)[:100]})"
    return msg


def _rehacer_issue(k, s, pw):
    repo, n, regla = s.get("repo"), s.get("n"), _regla_spec(s)
    if not _cortada(regla):
        raise ValueError(f"{k}: {regla} no está cortada al monorepo: se rehace por el camino de siempre")
    if s.get("status") == "aprobada" and am.en_mono(s.get("workspace") or ""):
        raise ValueError(f"{k}: ya está en el monorepo (tarjeta {s.get('impl_card')})")
    vieja = s.get("impl_card") if s.get("status") == "aprobada" else None
    if vieja and (_tarea_kanban(vieja) or {}).get("status") == "running":
        raise ValueError(f"{k}: su tarjeta vieja {vieja} está corriendo: espera a que termine o se bloquee")
    if am.nunca(regla):
        raise Pausada(f"{k}: {regla} es solo con Juan (NUNCA)")
    ok, motivo = am.trabajable(regla, lanzar=True, tope=False)
    if not ok:
        raise Pausada(f"{k}: {regla} no trabajable ({motivo})")
    i = gh_json("issue", "view", str(n), "-R", f"Funnelchat20/{repo}", "--json",
                "number,title,body,labels,assignees,url,createdAt,updatedAt,author")
    e = _encargo_mono(repo, i, regla=regla)
    texto = pw.spec_aprobada(regla).format(spec=s.get("spec", "")) + e["body"]
    cid = create_card(s.get("title") or e["title"], texto, "kiro-coder", e["ws"],
                      f"{s.get('key') or f'issue-{repo}-{n}'}-mono-v{s.get('version', 1)}", priority=7)
    if not cid or cid == "?":
        raise RuntimeError(f"{k}: no pude crear la tarjeta en el monorepo")
    return cid, e, [vieja] if vieja and vieja != cid else []


def _rehacer_feature(k, s, pw):
    """Tareas de una feature: rehace solo las de reglas cortadas cuya tarjeta vieja no terminó (en pausada_mono no hay
    tarjetas: se crean todas, las no cortadas como siempre) y conserva las dependencias que sigan abiertas."""
    tareas, viejos = s.get("tareas") or [], list(s.get("impl_cards") or [])
    info = {c: _tarea_kanban(c) for c in viejos if c}
    plan = []
    for i, t in enumerate(tareas):
        regla, vieja = _regla_spec(t), (viejos[i] if i < len(viejos) else None)
        if vieja:
            ti = info.get(vieja)
            if not _cortada(regla) or ti is None or ti.get("status") in ("done", "archived") \
                    or am.en_mono(ti.get("workspace_path") or ""):
                plan.append((i, t, regla, vieja, False))
                continue
            if ti.get("status") == "running":
                raise ValueError(f"{k}: la tarea {i + 1} ({regla}) corre en {vieja}: espera a que termine o se bloquee")
        plan.append((i, t, regla, vieja, True))
    if not any(p[4] and _cortada(p[2]) for p in plan):
        raise ValueError(f"{k}: no hay tareas de apps cortadas que rehacer")
    for i, t, regla, vieja, rehacer in plan:   # antes de crear nada: ninguna feature queda a medias por una regla en pausa
        if rehacer and _cortada(regla):
            if am.nunca(regla):
                raise Pausada(f"{k}: tarea {i + 1}: {regla} es solo con Juan (NUNCA)")
            ok, motivo = am.trabajable(regla, lanzar=True, tope=False)
            if not ok:
                raise Pausada(f"{k}: tarea {i + 1}: {regla} no trabajable ({motivo})")
    titulo, v = s["title"].split("] ", 1)[-1], int(s.get("version") or 1)
    base = s['n'][:8] if re.fullmatch(r"[0-9a-f]{8,}", str(s['n'])) else re.sub(r"[^a-z0-9-]", "-", str(s['n']).lower())[:32]
    ids, nuevas = [], []
    try:
        for i, t, regla, vieja, rehacer in plan:
            if not rehacer:
                ids.append(vieja)
                continue
            # mismo nombre y rama que crear_tareas_feature (pedidos-watch); en el monorepo el worktree es WTS/<regla>/<nombre>
            nombre = f"roadmap-{base}-{i}" if v <= 1 else f"roadmap-{base}-v{v}-{i}"
            rama = str(t.get("rama") or "")
            if rama.startswith("agent/"):
                nombre = rama.split("/", 1)[1]
            else:
                rama = f"agent/{nombre}"
            ws, encabezado = preparar_tarea(regla, rama, nombre, forzada=_cortada(regla))
            dep = [ids[j] for j in t.get("depende_de") or [] if j < len(ids) and ids[j]
                   and (ids[j] in nuevas or (info.get(ids[j]) or {}).get("status") not in ("done", "archived"))]
            cuerpo = encabezado + pw.FEATURE_TAREA.format(
                url=s.get("url", ""), titulo=titulo, i=i + 1, n=len(tareas), tarea=t["titulo"],
                criterios="\n".join(f"- {c}" for c in t.get("criterios") or []),
                depende=("Va después de: " + ", ".join(f"tarea {j + 1} ({tareas[j]['repo']}: {tareas[j]['titulo']})"
                                                       for j in t.get("depende_de") or []) + "\n") if t.get("depende_de") else "",
                spec=s.get("spec", ""))
            pref = f"[pedido-{k.split(':', 1)[1]} · {t['repo']}]" if k.startswith("pedido:") else f"[{t['repo']} · roadmap]"
            cid = create_card(f"{pref} {t['titulo'][:80]}", cuerpo, "kiro-coder", ws, f"{nombre}-v{v}-mono", priority=7, parents=dep)
            if not cid or cid == "?":
                raise RuntimeError(f"no pude crear la tarea {i + 1} ({regla})")
            ids.append(cid)
            nuevas.append(cid)
    except Exception:
        _archivar(nuevas)   # nada a medias: lo creado en esta vuelta se archiva y la spec queda como estaba
        raise
    return ids, nuevas, [p[3] for p in plan if p[4] and p[3]]


def tick_mono_avisos(st, out):
    """17-nov (plan v3 §4.7): una vez por día, las issues abiertas del monorepo sin app (ni etiqueta app:<app> ni prefijo
    [<app>] en el título) van a #infra para que alguien las etiquete: la fuente 2 no las puede tomar."""
    if am is None:
        return
    hoy = time.strftime("%Y-%m-%d")
    ma = st.setdefault("mono_avisos", {})
    if ma.get("dia") == hoy:
        return
    issues = gh_json("issue", "list", "-R", MONO, "--state", "open", "--limit", "200", "--json", "number,title,labels,url") or []
    sin = [i for i in issues if not _regla_de_issue(i)]
    ma.update(dia=hoy, sin_app=[i["number"] for i in sin])
    if sin:
        out.append(("Monorepo: issues sin app", f"{len(sin)} issue(s) abiertas de {MONO} sin `app:<app>` ni `[<app>]` en el "
                    "título: Jerry no las puede tomar hasta que se etiqueten. "
                    + ", ".join(f"[#{i['number']}]({i['url']}) {i['title'][:60]}" for i in sin[:15])))


REVIEW_QUIET_MIN = 40     # el autor tiene que llevar 40 min sin subir commits (evita revisar a mitad de una ráfaga)
REVIEW_COOLDOWN_H = 3      # entre dos re-revisiones del mismo PR
REVIEW_MAX_DIA = 2         # re-revisiones completas por PR y día; más allá, solo a pedido (label fischer-revisar)
LITE_RE = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|_test\.py$|\.(md|txt)$|(^|/)docs?/")


def review_skip_reason(n, rec, sha, base):
    """None = revisar ahora; 'esperar' = todavía no (sin registrar); otro texto = no se re-revisa este sha."""
    clone = CONF["clone"]
    try:
        age_min = (time.time() - int(sh("git", "log", "-1", "--format=%ct", sha, cwd=clone).strip())) / 60
    except Exception:
        age_min = REVIEW_QUIET_MIN
    if age_min < REVIEW_QUIET_MIN:
        return "esperar"
    if not rec or not rec.get("sha"):
        return None  # primera revisión
    last = rec.get("reviewed") or rec["sha"]

    def patch_id(ref):
        mb = sh("git", "merge-base", f"origin/{base}", ref, cwd=clone, check=False).strip()
        df = subprocess.run(["git", "diff", mb, ref], cwd=clone, capture_output=True, text=True).stdout
        return subprocess.run(["git", "patch-id", "--stable"], input=df, capture_output=True, text=True).stdout.split(" ")[0]
    try:
        if patch_id(last) == patch_id(sha):
            return "solo rebase/merge de main: el cambio del PR es idéntico al ya revisado"
        delta = sh("git", "diff", "-w", "--ignore-blank-lines", "--name-only", last, sha, cwd=clone, check=False).split()
        mb_new = sh("git", "merge-base", f"origin/{base}", sha, cwd=clone, check=False).strip()
        pr_files = set(sh("git", "diff", "--name-only", mb_new, sha, cwd=clone, check=False).split())
        delta = [f for f in delta if f in pr_files]  # lo que viene de main no es del autor
    except Exception:
        return None
    if not delta:
        return "solo formato/espacios"
    if all(LITE_RE.search(f) for f in delta):
        return "solo tests/docs (" + ", ".join(delta[:4]) + ")"
    a_pedido = "fischer-revisar" in sh("gh", "pr", "view", n, "-R", CONF["repo"], "--json", "labels",
                                       "--jq", ".labels[].name", check=False)
    if not a_pedido and time.time() - rec.get("at", 0) < REVIEW_COOLDOWN_H * 3600:
        return "esperar"
    hoy = time.strftime("%Y-%m-%d")
    cnt = rec.get("count_day", {})
    if not a_pedido and cnt.get("day") == hoy and cnt.get("n", 0) >= REVIEW_MAX_DIA + 1:
        return f"tope de {REVIEW_MAX_DIA} re-revisiones hoy (label fischer-revisar para pedir otra)"
    return None


def tick_reviews(st, out):
    # 23-nov (orden de los VPS): apagado. Revisaba los PRs de Jerry 1.0 (jerry-funnelchat) en Funnelchat20/nova, archivado desde
    # el 17-nov (la última revisión fue del 19-oct). En el monorepo esa cuenta es la de Jerry 2.0 (189 de sus 190 PRs son agent/* o
    # hermes/*, que pr_de_jerry salta) y una tarjeta de revisión en Funnelchat-wt queda en pausa (mono_bloqueo, entrada cerrada) y
    # sin credenciales para `gh pr review`. Volver a prenderlo (revisa CONF["repo"]) sin instalar nada: touch state/revisiones-pr-on.
    if not (HOME / "pipeline" / "state" / "revisiones-pr-on").exists():
        return
    for author in CONF["review_authors"]:
        prs = gh_json("pr", "list", "-R", CONF["repo"], "--state", "open", "--author", author, "--limit", "50",
                      "--json", "number,title,headRefOid,isDraft,url,baseRefName,headRefName")
        for p in prs:
            if p["isDraft"]:
                continue
            if pr_de_jerry({**p, "author": {"login": author}}):   # 17-nov: jerry-funnelchat es también Jerry 2.0; lo suyo no se revisa acá
                continue
            n, sha = str(p["number"]), p["headRefOid"]
            if st["reviews"].get(n, {}).get("sha") == sha:
                continue
            sh("git", "fetch", "-q", "origin", f"pull/{n}/head", cwd=CONF["clone"])
            motivo = review_skip_reason(n, st["reviews"].get(n), sha, p["baseRefName"])
            if motivo == "esperar":
                continue
            if motivo:
                # se registra el sha como visto (sin revisión nueva) y se avisa una vez
                rec = st["reviews"][n]
                rec["sha"] = sha
                rec["skipped"] = (rec.get("skipped") or [])[-9:] + [{"sha": sha[:9], "why": motivo, "at": int(time.time())}]
                out.append(("Revisiones de PR en curso", f"[PR #{n}]({p['url']}) commit nuevo {sha[:9]}: sin re-revisión ({motivo})"))
                continue
            wt = CONF["worktrees"] / f"pr-{n}"
            if wt.exists():
                sh("git", "checkout", "-q", "--detach", sha, cwd=wt)
            else:
                ensure_worktree(f"pr-{n}", sha)
            first = n not in st["reviews"]
            body = f"""MODO REVISIÓN DE PR (no implementas nada): PR #{n} de {author} en {CONF['repo']} — {p['url']}
Worktree {wt} en el commit {sha[:9]} del PR. Base: `origin/{p['baseRefName']}`.
{"" if first else "Es una RE-REVISIÓN: el autor subió commits nuevos desde tu revisión anterior; céntrate en lo nuevo y en si atendió tus comentarios previos."}

Pasos:
0. Lee ~/pipeline/notas/lecciones-revision.md y aplica esas lecciones (re-revisión verificada, afirmaciones sobre otro servicio se leen en ~/repos/ro/<repo>, alcance vs otros PRs).
1. Contexto: `gh pr view {n} -R {CONF['repo']} --comments` y `git diff origin/{p['baseRefName']}...HEAD`.
2. Gates: `~/pipeline/gates.sh "$PWD" origin/{p['baseRefName']}` (tests afectados + seguridad, solo lo nuevo).
3. Revisión de código y seguridad con Kiro (NO uses `claude -p`; cuida el cupo de Claude): `{kiro_prefijo()}kiro-cli chat --no-interactive --wrap never --agent-engine v1 --model gpt-5.6-terra --trust-tools=read,grep,glob "Revisa el PR #{n} (diff vs origin/{p['baseRefName']}): bugs, regresiones, seguridad, tests faltantes y patrones del repo. Solo hallazgos concretos con archivo:línea, priorizados Bloqueante/Importante/Menor. Nada de estilo."`. Tú solo redactas el comentario a partir de su informe y los gates.
4. Publica UNA revisión en GitHub como comentario (NUNCA approve ni request-changes, NUNCA merge):
   `gh pr review {n} -R {CONF['repo']} --comment --body-file <archivo>`
   Formato del cuerpo: título "Revisión automática (Hermes)", resultado de gates, hallazgos priorizados (Bloqueante / Importante / Menor) con archivo:línea, y "Sin hallazgos" si no hay. En español, conciso.
5. `kanban_complete` con el resumen y el link del comentario.
"""
            cid = create_card(f"[revisar nova PR#{n}] {p['title'][:80]}", body, "kiro-revisor", wt, f"nova-review-{n}-{sha[:9]}")
            prev = st["reviews"].get(n) or {}
            hoy = time.strftime("%Y-%m-%d")
            cnt = prev.get("count_day", {}) if prev.get("count_day", {}).get("day") == hoy else {"day": hoy, "n": 0}
            cnt["n"] += 1
            st["reviews"][n] = {"sha": sha, "reviewed": sha, "card": cid, "at": int(time.time()), "count_day": cnt}
            out.append(("Revisiones de PR en curso", f"[PR #{n}]({p['url']}) {p['title'][:80]}\n  de {author} · {'primera revisión' if first else 'commits nuevos, re-revisión'} · tarjeta `{cid}`"))


def ci_por_facturacion(failed):
    """B39/B44 (29-oct): con GitHub Actions frenado por facturación el job ni arranca y falla en segundos. Arreglarlo no es
    trabajo de código: cada tarjeta «arreglar CI» empujaba un commit, el CI volvía a fallar igual y salía otra (3 en PR#1006)."""
    for c in failed:
        m = re.search(r"/job/(\d+)", c.get("link") or "")
        if not m:
            return False
        r = subprocess.run(["gh", "api", f"repos/{CONF['repo']}/check-runs/{m.group(1)}/annotations", "--jq", ".[].message"],
                           env=ENV, capture_output=True, text=True)
        if not re.search(r"payments have failed|spending limit", r.stdout or ""):
            return False
    return bool(failed)


def tick_ours(st, out):
    # 17-nov (cuenta propia): los PRs de Jerry 2.0 pueden ser de cualquiera de sus cuentas (los viejos, de la de Juan)
    propios = logins_jerry()
    prs, vistos = [], set()
    for login in sorted(propios):
        for p in gh_json("pr", "list", "-R", CONF["repo"], "--state", "open", "--author", login, "--limit", "50",
                         "--json", "number,title,headRefName,headRefOid,url") or []:
            if p["number"] not in vistos:
                vistos.add(p["number"])
                prs.append(p)
    for p in prs:
        br = p["headRefName"]
        if not br.startswith("agent/"):
            continue
        n, sha = str(p["number"]), p["headRefOid"]
        rec = st["ours"].setdefault(n, {"last_comment": 0, "ci_sha": None})
        wt = CONF["worktrees"] / br.split("/", 1)[1]
        if not wt.exists():
            continue
        # comentarios / reviews de otras personas posteriores al último atendido
        data = gh_json("pr", "view", n, "-R", CONF["repo"], "--json", "comments,reviews")
        stamp = lambda c: c.get("submittedAt") or c.get("createdAt") or ""
        # 17-nov (revisión): lo de la cuenta de Juan después del corte es de Juan, una persona: cuenta como revisión
        items = [c for c in (data.get("comments") or []) + (data.get("reviews") or [])
                 if (c.get("body") or "").strip() and not (
                     str((c.get("author") or {}).get("login") or "").lower() in propios
                     and (str((c.get("author") or {}).get("login") or "").lower() != JERRY_HISTORICO
                          or de_cuenta_historica(JERRY_HISTORICO, stamp(c))))]
        new = [c for c in items if stamp(c) and time.mktime(time.strptime(stamp(c)[:19], "%Y-%m-%dT%H:%M:%S")) > rec["last_comment"]]
        if new and NO_PUSH():
            rec["last_comment"] = max(time.mktime(time.strptime(stamp(c)[:19], "%Y-%m-%dT%H:%M:%S")) for c in new)
            out.append(("Nuestros PRs", f"[PR #{n}]({p['url']}) recibió {len(new)} comentario(s). Sin push activo: no los atiendo yo."))
        elif new:
            rec["last_comment"] = max(time.mktime(time.strptime(stamp(c)[:19], "%Y-%m-%dT%H:%M:%S")) for c in new)
            quoted = "\n\n".join(f"- @{c['author']['login']}: {c['body'][:1500]}" for c in new)
            body = f"""Atender revisión del PR #{n} ({p['url']}) en la rama `{br}`, worktree {wt}.
Comentarios nuevos de otras personas:

{quoted}

Haz los cambios que pidan (si algo es discutible o ambiguo, NO lo cambies: responde con una pregunta en el PR con `gh pr comment {n} -R {CONF['repo']} --body ...`). Luego gates, commit y `git push origin {br}` (misma rama, sin force). Responde en el PR qué cambiaste.
{VERIFY}"""
            cid = create_card(f"[nova PR#{n}] atender revisión", body, "kiro-coder", wt, f"nova-ours-rev-{n}-{int(rec['last_comment'])}")
            out.append(("Nuestros PRs", f"[PR #{n}]({p['url']}) recibió {len(new)} comentario(s) · tarjeta `{cid}` para atenderlos"))
        # CI del último commit
        if rec.get("ci_sha") != sha:
            r = subprocess.run(["gh", "pr", "checks", n, "-R", CONF["repo"], "--json", "name,bucket,link"], env=ENV, capture_output=True, text=True)
            checks = json.loads(r.stdout or "[]") if r.stdout.strip().startswith("[") else []  # sin checks = []
            failed = [c for c in checks or [] if c.get("bucket") == "fail"]
            pending = [c for c in checks or [] if c.get("bucket") == "pending"]
            if failed and NO_PUSH():
                rec["ci_sha"] = sha
                out.append(("Nuestros PRs", f"[PR #{n}]({p['url']}) tiene el CI en rojo. Sin push activo: no lo arreglo yo."))
            elif failed and ci_por_facturacion(failed):   # sin ci_sha: cuando se pague y se re-corra, se vuelve a mirar
                if rec.get("ci_billing_sha") != sha:
                    rec["ci_billing_sha"] = sha
                    out.append(("Nuestros PRs", f"[PR #{n}]({p['url']}) tiene el CI en rojo por la facturación de GitHub Actions (el job no arrancó): no creo tarjeta."))
            elif failed:
                rec["ci_sha"] = sha
                lst = "\n".join(f"- {c['name']}: {c.get('link','')}" for c in failed)
                body = f"""El CI falla en el PR #{n} ({p['url']}), commit {sha[:9]}, rama `{br}`, worktree {wt}.
Checks fallidos:
{lst}

Lee los logs (`gh run view <id> --log-failed -R {CONF['repo']}`), arregla la causa real, gates, commit y `git push origin {br}` (sin force).
{VERIFY}"""
                cid = create_card(f"[nova PR#{n}] arreglar CI", body, "kiro-coder", wt, f"nova-ours-ci-{n}-{sha[:9]}")
                out.append(("Nuestros PRs", f"[PR #{n}]({p['url']}) tiene el CI en rojo · tarjeta `{cid}` para arreglarlo"))
            elif not pending:
                rec["ci_sha"] = sha


# 23-nov (orden de los VPS): vacío. Eran accounts, conversations, communities, super-agents, whalinks-api, stats y
# new-frontend-library: todos archivados o borrados (sus apps están en el monorepo) y el PR de impacto iba al clon de nova,
# también archivado. Así, quitar state/impacto-nova-off no reanima el análisis sobre los repos viejos. Para hacerlo en el monorepo
# hace falta leer los merges de Funnelchat20/Funnelchat por carpeta (apps/<app>) y que el runner suba el PR de nova (el agente no
# tiene credenciales en Funnelchat-wt): queda para cuando se abra la entrada de nova.
UPSTREAM = []
# Cambios que no pueden afectar a Nova (consume APIs, no pantallas): se saltan sin gastar créditos.
IRRELEVANT = ("front/", "docs/", ".github/", "openspec/", "back/tests/", "tests/", "README", "CHANGELOG", ".md")


def relevant_files(repo, files):
    if repo == "new-frontend-library":
        return [f for f in files if not f.startswith(("docs/", ".github/")) and not f.endswith(".md")]
    return [f for f in files if not (f.startswith(IRRELEVANT) or f.endswith(".md") or "/tests/" in f)]


def upstream_diff(repo, number, rel):
    """Diff del PR limitado a los archivos relevantes. `gh pr diff` falla (HTTP 406) con más de
    20.000 líneas; en ese caso se arma con los parches de la API de archivos."""
    relset = set(rel)
    full = sh("gh", "pr", "diff", str(number), "-R", f"Funnelchat20/{repo}", check=False)
    if full.strip():
        parts = re.split(r"(?m)^(?=diff --git )", full)
        keep = [x for x in parts if (m := re.match(r"diff --git a/(\S+) b/", x)) and m.group(1) in relset]
        return "".join(keep or parts)[:400000]
    pages = json.loads(sh("gh", "api", "--paginate", "--slurp", f"repos/Funnelchat20/{repo}/pulls/{number}/files", check=False) or "[]")
    out = []
    for f in (x for page in pages for x in page):
        if f["filename"] not in relset:
            continue
        head = f"diff --git a/{f['filename']} b/{f['filename']}\n# {f['status']} +{f['additions']} -{f['deletions']}\n"
        out.append(head + (f.get("patch") or f"# parche no disponible (archivo grande): {f.get('raw_url', '')}") + "\n")
    return "".join(out)[:400000]
def upstream_card(st, out, repo, p, key, solo_analisis=False):
    paths = [f["path"] for f in p.get("files") or []]
    if len(paths) >= 100:  # gh corta la lista en 100 archivos
        pages = json.loads(sh("gh", "api", "--paginate", "--slurp", f"repos/Funnelchat20/{repo}/pulls/{p['number']}/files", check=False) or "[]")
        paths = [x["filename"] for page in pages for x in page] or paths
    rel = relevant_files(repo, paths)
    if not rel:
        st.setdefault("upstream_seen", {})[key] = "sin archivos relevantes"
        return None
    slug = f"sync-{repo}-{p['number']}"
    branch = f"agent/{slug}"
    wt = ensure_worktree(slug, "origin/main", branch)
    diff_f = HOME / "pipeline" / "state" / "upstream" / f"{repo}-{p['number']}.diff"
    diff_f.parent.mkdir(parents=True, exist_ok=True)
    diff = upstream_diff(repo, p["number"], rel)
    if not diff.strip():
        # Nunca analizar un diff vacío: daría un falso "sin impacto".
        st.setdefault("upstream_seen", {})[key] = "error: diff vacío"
        out.append(("Merges analizados para Nova", f"[{repo}#{p['number']}]({p['url']}) no pude obtener el diff; no lo analicé (revisar a mano)"))
        return None
    diff_f.write_text(diff)
    body = f"""MODO ANÁLISIS DE IMPACTO EN NOVA.
Se mergeó en {repo} el PR #{p['number']} de {(p.get('author') or {}).get('login','?')}: «{p['title']}» — {p['url']}
Diff completo: {diff_f}   Archivos relevantes: {', '.join(rel[:30])}
Worktree de nova: {wt}, rama `{branch}` (desde origin/main). Base: `origin/main`.

Paso 1 — Análisis con Kiro (solo lectura, desde el worktree):
  {kiro_prefijo()}kiro-cli chat --no-interactive --wrap never --agent-engine v1 --model claude-sonnet-5 --trust-tools=read,grep,glob "Eres analista de integración de Funnelchat. Lee el diff {diff_f} (cambio mergeado en {repo}) y el código de Nova en este repo (nova/backend: clientes HTTP y tools del TOOL_REGISTRY que llaman a {repo}; nova-mcp-tool). Decide UNA: (A) SIN IMPACTO, (B) ROMPE A NOVA (Nova llama a un endpoint/campo/contrato que cambió o se quitó), (C) DESACTUALIZA A NOVA (hay capacidad nueva o cambio de comportamiento que Nova debería exponer o reflejar en sus tools/prompts/docs; incluye funcionalidad visible para el usuario, precios, cobros, consumo de cupos o límites del plan que el conocimiento de Nova (el prompt en nova/backend/app/agent/prompt/, por dominio, y app/lib/hechos_del_producto.py) no refleja). A es solo si no hay nada que Nova deba saber ni consumir. Responde con el veredicto en la primera línea y la evidencia con archivo:línea de ambos lados. No modifiques archivos."
{"MODO SOLO ANÁLISIS (prueba): NO implementes ni abras PR. Haz solo el Paso 1 y cierra con kanban_complete con el veredicto y la evidencia. Borra el worktree al final." if solo_analisis else ""}
Paso 2 — Según el veredicto:
  - (A) SIN IMPACTO: `kanban_complete` con una línea de por qué. Borra el worktree: `git -C {CONF['clone']} worktree remove --force {wt}` y `git -C {CONF['clone']} branch -D {branch}`.
  - (B) o (C): implementa el ajuste mínimo en nova siguiendo tu flujo normal (Claude orquesta con /kiro, Kiro programa, gates), commit, `git push -u origin {branch}` y
    `gh pr create --draft -R {CONF['repo']} --base main --head {branch} --title "<tipo>: <resumen> (por {repo}#{p['number']})" --body "<Qué pasaba / Qué se hizo / Cómo se probó>\\n\\nOrigen: {p['url']}"`.
    Luego `kanban_request_review` a `revisor` con el link del PR, el veredicto y la evidencia.
{VERIFY}"""
    cid = create_card(f"[impacto nova] {repo}#{p['number']} {p['title'][:70]}", body, "kiro-coder", wt, f"nova-upstream-{repo}-{p['number']}")
    st.setdefault("upstream_seen", {})[key] = cid
    st.setdefault("upstream_cards", {})[cid] = key
    out.append(("Merges analizados para Nova", f"[{repo}#{p['number']}]({p['url']}) {p['title'][:70]} · tarjeta `{cid}`"))
    return cid


def tick_upstream(st, out):
    """Merges en los repos de los que depende Nova -> tarjeta de análisis de impacto (Kiro) y, si hay, PR en nova."""
    # 17-nov (paso 0 del monorepo): nova se cortó al monorepo y su repo viejo está congelado: un PR de impacto ahí no se puede
    # subir. Con state/impacto-nova-off no se crea ninguna tarjeta y el cursor no avanza: al quitarlo se analizan los merges
    # del período (hasta 50 por repo).
    if (HOME / "pipeline" / "state" / "impacto-nova-off").exists():
        return
    up = st.setdefault("upstream", {})
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for repo in UPSTREAM:
        since = up.get(repo)
        if not since:
            up[repo] = now_iso  # primera vez: no se procesa el historial, solo lo que se mergee desde ahora
            continue
        prs = gh_json("pr", "list", "-R", f"Funnelchat20/{repo}", "--state", "merged", "--limit", "50",
                      "--search", f"merged:>{since}", "--json", "number,title,url,mergedAt,files,body,author")
        latest = since
        for p in sorted(prs, key=lambda x: x["mergedAt"]):
            latest = max(latest, p["mergedAt"])
            key = f"{repo}#{p['number']}"
            if key in st.setdefault("upstream_seen", {}):
                continue
            upstream_card(st, out, repo, p, key)
        up[repo] = latest


def limpiar_wt_upstream(t):
    """21-oct (auditoría de Horacio, mejora 6): el encargo de [impacto nova] le pedía al agente «Borra el worktree» y casi nunca
    lo hacía (123 sync-* de tarjetas done, 207 .venv en nova-wt). Al pasar a done se borra por código si: es un sync-* de
    nova-wt, git status está limpio y la rama no tiene PR abierto (tick_ours lo necesita para atender revisiones y CI). La rama
    local se borra solo si no tiene commits propios (sin impacto: nada que perder). state/limpieza-off lo apaga."""
    if (HOME / "pipeline" / "state" / "limpieza-off").exists():
        return None
    try:
        wt = Path(t.get("workspace_path") or "").resolve()
        if wt.parent != CONF["worktrees"].resolve() or not wt.name.startswith("sync-") or not wt.is_dir():
            return None
        branch = f"agent/{wt.name}"
        # 21-oct (revisión g4): la rama que tiene el worktree ahora (si el agente cambió de rama, el PR abierto es de esa)
        actual = sh("git", "rev-parse", "--abbrev-ref", "HEAD", cwd=wt, check=False).strip()
        if sh("git", "status", "--porcelain", cwd=wt).strip():
            return f"{wt.name}: tiene cambios sin commitear, lo dejo"
        for b in dict.fromkeys(x for x in (branch, actual) if x and x != "HEAD"):
            if gh_json("pr", "list", "-R", CONF["repo"], "--head", b, "--state", "open", "--json", "number"):
                return f"{wt.name}: la rama {b} tiene un PR abierto, lo dejo"
        sh("git", "worktree", "remove", "--force", str(wt), cwd=CONF["clone"])
        propios = sh("git", "rev-list", "--count", f"origin/main..{branch}", cwd=CONF["clone"], check=False).strip()
        if propios == "0":
            sh("git", "branch", "-D", branch, cwd=CONF["clone"], check=False)
        return f"{wt.name}: worktree borrado" + (" y rama local" if propios == "0" else " (la rama queda: tiene commits)")
    except Exception as e:   # nunca frena el tick por la limpieza
        return f"no pude limpiar el worktree: {str(e)[:120]}"


def tick_status(st, out):
    """Avisa cuando una tarjeta nuestra termina o se bloquea (una vez por cambio de estado)."""
    seen = st.setdefault("card_status", {})
    quiet_noimpact = []
    cards = [(f"issue nova#{k}", v.get("card")) for k, v in st["issues"].items() if v.get("card")]
    cards += [(f"revisión PR nova#{k}", v.get("card")) for k, v in st["reviews"].items() if v.get("card")]
    cards += [(f"impacto de {k} en nova", cid) for cid, k in st.get("upstream_cards", {}).items()]
    for label, cid in cards:
        try:
            d = json.loads(sh("hermes", "kanban", "show", cid, "--json"))
        except Exception:
            continue
        t = d.get("task", d)
        status = t.get("status")
        if status and seen.get(cid) != status:
            seen[cid] = status
            if status == "done" and label.startswith("impacto"):
                lim = limpiar_wt_upstream(t)
                if lim:
                    st.setdefault("limpieza_wt", []).append({"card": cid, "res": lim, "at": int(time.time())})
                    st["limpieza_wt"] = st["limpieza_wt"][-100:]
            resumen = (t.get("result") or t.get("summary") or "").strip()
            pr = re.search(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+", resumen)
            if status == "done" and pr and not label.startswith("revisión PR"):
                out.append(("Listos para tu merge", f"{label}: {pr.group(0)}\n  {resumen[:900]}"))
            elif status == "done" and label.startswith("impacto"):
                st["upstream_sin_impacto"] = st.get("upstream_sin_impacto", 0) + 1
                quiet_noimpact.append(label)
            elif status in ("done", "blocked", "triage"):
                verbo = {"done": "terminó", "blocked": "está BLOQUEADA (te necesita)", "triage": "pasó a triage"}[status]
                out.append(("Tarjetas", f"`{cid}` {label} **{verbo}**" + (f"\n  {resumen[:300]}" if resumen else "")))
    if quiet_noimpact:
        out.append(("Merges analizados para Nova", f"{len(quiet_noimpact)} sin impacto en Nova: " + ", ".join(l.replace('impacto de ', '').replace(' en nova', '') for l in quiet_noimpact[:15])))


def preparar_tarea(repo, branch, nombre, forzada=False):
    """Workspace para una tarea de feature (mismo esquema que los issues). Devuelve (workspace, encabezado del cuerpo).
    17-nov (plan v3 §4.7): una regla cortada va al monorepo o levanta Pausada. NUNCA: siempre Pausada. Sin `forzada`
    (pedidos-watch al aprobar) exige la entrada de la app abierta (state/mono-entrada-<app>); con `forzada` (rehacer_spec,
    lanzado a mano) basta que sea trabajable sin tope. shared (Laravel con fcdev, C4): el PREPARAR de siempre con la
    cabecera del monorepo; si no, el worktree del monorepo (am.worktree) y la cabecera."""
    if _cortada(repo):
        if am is None:
            raise Pausada(f"{repo}: sin apps_mono las apps cortadas quedan en pausa")
        if _nunca(repo):
            raise Pausada(f"{repo}: solo con Juan (NUNCA)")
        if not forzada and not _entrada_abierta(repo):
            try:
                est = am.estado(repo)
            except Exception:
                est = "?"
            raise Pausada(f"{repo}: {est} (sin state/mono-entrada-{_app_de(repo)})")
        ok, motivo = am.trabajable(repo, lanzar=True, tope=False)
        if not ok:
            raise Pausada(f"{repo}: no trabajable ({motivo})")
        rcm = ISSUE_REPOS.get(repo) or {}
        if rcm.get("kind") == "shared":
            ws = rcm["dir"]
            return ws, (f"PREPARAR: shared {repo} {branch}\n" + _cabecera_mono(repo, ws, branch)
                        + f"Verificación: `~/pipeline/gates.sh {ws} __BASE__`\n")
        wt, ws = am.worktree(repo, nombre, branch)
        return ws, (_cabecera_mono(repo, ws, branch) + f"Verificación: `~/pipeline/gates.sh {ws} origin/main`\n" + aviso_repo(repo))
    rc = ISSUE_REPOS[repo]
    if rc["kind"] == "worktree":
        base = rc.get("base", "origin/main")   # wapi-gateway trabaja sobre origin/production
        wt = ensure_worktree(nombre, base, branch, clone=rc["clone"], wts=rc["wts"])
        aviso = ("CRÍTICO: servicio de WhatsApp en producción. Cambio mínimo, sin migraciones, sin romper la interfaz pública; "
                 "el PR lo revisa y lo mergea Juan.\n") if repo in ("wapi", "wapi-gateway") else aviso_repo(repo)   # 22-oct: wha-link; 14-nov: aviso_repo
        return wt, (f"Repo: {repo} (Funnelchat20/{repo}), trabajo en {wt}, rama actual {branch}. Base: `{base}`.\n"
                    f"Verificación: `~/pipeline/gates.sh {wt} {base}`\n" + aviso)
    ws = rc["dir"]
    return ws, (f"PREPARAR: shared {repo} {branch}\nRepo: {repo} (Funnelchat20/{repo}), trabajo en {ws}, rama actual {branch}. "
                f"Base: `__BASE__`.\nVerificación: `~/pipeline/gates.sh {ws} __BASE__`\n")


ISSUE_REF_RE = re.compile(r"(?i)\b(conversations|accounts|communities|nova|super-agents|frontend-library|wha-link|whalinks|stats|Funnelchat)\s*#\s*(\d+)"   # 22-oct: wha-link; 17-nov (plan v3 §4.7): monorepo, whalinks, stats
                          r"|issue\s*#\s*(\d+)\s+en\s+(conversations|accounts|communities|nova|super-agents|frontend-library|wha-link|whalinks|stats|Funnelchat)")


def _ref_repo(nombre):
    """17-nov (plan v3 §4.7): repo de GitHub de una referencia «<x>#n» del roadmap: «funnelchat» es el monorepo y «whalinks» la
    app del repo wha-link (la issue vieja vive ahí)."""
    nombre = nombre.lower()
    return {"funnelchat": "Funnelchat", "whalinks": "wha-link"}.get(nombre, nombre)


def issues_cerrados(r):
    """Issues de GitHub que menciona una tarjeta del roadmap y ya están cerrados (Notion a veces queda viejo)."""
    texto = f"{r.get('Tarea') or ''} {r.get('Plazo / Nota') or ''} {(r.get('Detalle') or '')[:1500]}"
    refs = {_ref_repo(m.group(1) or m.group(4)) + "#" + (m.group(2) or m.group(3)) for m in ISSUE_REF_RE.finditer(texto)}
    cerrados = []
    for ref in sorted(refs)[:4]:
        repo, n = ref.split("#")
        try:
            o = sh("gh", "issue", "view", n, "-R", f"Funnelchat20/{repo}", "--json", "state", "--jq", ".state", check=False)
        except Exception:
            continue
        if str(o).strip() == "CLOSED":
            cerrados.append(ref)
    return cerrados


def roadmap_con_pr_activo(r):
    """¿Algún PR abierto de una persona (no de Jerry) que nombre las issues de la tarjeta se movió en el último día?"""
    texto = f"{r.get('Tarea') or ''} {r.get('Plazo / Nota') or ''} {(r.get('Detalle') or '')[:1500]}"
    refs = {_ref_repo(m.group(1) or m.group(4)) + "#" + (m.group(2) or m.group(3)) for m in ISSUE_REF_RE.finditer(texto)}
    propios = logins_jerry() if refs else JERRY_LOGINS
    for ref in sorted(refs)[:4]:
        repo, n = ref.split("#")
        try:   # 17-nov (plan v3 §4.7): los PRs de una regla cortada están en el monorepo
            ps = json.loads(sh("gh", "pr", "list", "-R", _gh_pr(repo), "--state", "open", "--search", n,
                               "--json", "number,author,updatedAt,title,body,headRefName", check=False) or "[]")
        except Exception:
            continue
        for p in ps:
            # 17-nov (cuenta propia): Jerry 2.0 por cuenta Y rama (B79), como en tick_issues; antes, todo PR de la cuenta de hoy
            if (p.get("author") or {}).get("login") in RETOMAR_AUTORES or pr_de_jerry(p, propios):
                continue
            if re.search(rf"#{n}\b", f"{p.get('title') or ''} {p.get('body') or ''}") and age_h(p.get("updatedAt")) < RETOMAR_QUIETO_H:
                return True
    return False


def tick_roadmap(st, out):
    """Ítems 'Sin empezar' del roadmap (Notion, solo lectura) sin dev asignado o de Juan -> spec del PO en #specs-fischer."""
    if PO_OFF.exists():
        return
    rm = st.setdefault("roadmap", {"ultimo": 0, "items": {}})
    if time.time() - rm.get("ultimo", 0) < ROADMAP_CADA_S:
        return
    rm["ultimo"] = int(time.time())
    specs = fd.leer("specs").get("specs") or {}
    pend = sum(1 for v in specs.values() if v.get("tipo") == "feature" and v.get("status") in SPEC_PEND)
    if pend >= MAX_FEATURES_PEND:
        return
    filas = nro.consultar("roadmap", {"property": "Estado", "status": {"equals": "Sin empezar"}})
    filas.sort(key=lambda r: {"Alta": 0, "Media": 1}.get(r.get("Prioridad"), 9))
    creadas = 0
    for r in filas:
        pid = r["_id"].replace("-", "")[:12]
        key = f"roadmap:{pid}"
        titulo = (r.get("Tarea") or "").strip()
        if key in rm["items"] or key in specs:
            continue
        # 29-oct (Juan: «toma los del roadmap asignados»): un ítem «Sin empezar» con un dev asignado también se toma, salvo
        # que ese trabajo tenga un PR de una persona con movimiento en el último día (RETOMAR_QUIETO_H).
        dev_humano = r.get("Dev") not in ROADMAP_DEVS
        if dev_humano and roadmap_con_pr_activo(r):
            continue
        if re.match(r"^\s*\[?DESESTIMAD", titulo, re.I) or r.get("Tipo") == "Bloqueado" or r.get("Prioridad") not in ("Alta", "Media"):
            continue
        cerr = issues_cerrados(r)
        if cerr:
            rm["items"][key] = "issue-cerrado"
            out.append(("Issues tomados", f"[roadmap · {titulo[:80]}]({r['_url']})\n  NO pasa al PO: su issue ya está cerrado en GitHub "
                                          f"({', '.join(cerr)}). Notion sigue en «Sin empezar»: hay que actualizarlo."))
            continue
        try:
            cuerpo = nro.texto_pagina(r["_id"], 8000)
        except Exception:
            cuerpo = ""
        aviso_dev = (f"OJO: en Notion este ítem está asignado a {r.get('Dev')}. Jerry lo toma por decisión de Juan (29-oct) porque "
                     "sigue «Sin empezar» y no tiene un PR de una persona con movimiento en el último día; el PR debe mencionarlo para "
                     "que lo revise.\n") if r.get("Dev") not in ROADMAP_DEVS else ""
        texto = (aviso_dev + f"Tarea: {titulo}\nPrioridad: {r.get('Prioridad')} · Tipo: {r.get('Tipo')} · Dev: {r.get('Dev') or 'sin asignar'}\n"
                 f"Plazo / Nota: {r.get('Plazo / Nota') or '-'} · Fecha de entrega: {r.get('Fecha de entrega') or '-'}\n"
                 f"Notion: {r['_url']}\n\nDetalle:\n{(r.get('Detalle') or '(sin detalle)')[:9000]}\n"
                 + (f"\nPágina:\n{cuerpo}\n" if cuerpo else ""))
        fd.actualizar_spec(key, status="po", tipo="feature", title=f"[roadmap] {titulo[:90]}", body=texto, url=r["_url"],
                           repo="varios", n=pid, notion_id=r["_id"], at=int(time.time()), notas=[])
        cid = create_card(f"[spec roadmap] {titulo[:85]}", f"MODO SPEC\nSPEC: {key}\n", "kiro-coder",
                          str(HOME / "repos" / "ro"), f"spec-roadmap-{pid}", priority=6)
        fd.actualizar_spec(key, card=cid)
        rm["items"][key] = cid
        out.append(("Issues tomados", f"[roadmap · {titulo[:80]}]({r['_url']})\n  prioridad {r.get('Prioridad')} · pasa por el PO (#specs-fischer) · tarjeta `{cid}`"))
        creadas += 1
        pend += 1
        if creadas >= 4 or pend >= MAX_FEATURES_PEND:
            break


FEEDBACK_CADA_S = 7 * 86400   # la base de feedback se mueve poco: una foto por semana
FEEDBACK_SNAP = HOME / "pipeline" / "state" / "feedback-snapshot.json"


def _fb_id(v):
    if isinstance(v, dict):
        return f"{v.get('prefix') or 'FB'}-{v.get('number')}"
    m = re.search(r"'prefix': '(\w+)', 'number': (\d+)", str(v))
    return f"{m.group(1)}-{m.group(2)}" if m else str(v)


def tick_feedback(st, out):
    """Foto semanal del feedback de usuarios (clientes anonimizados) + roadmap + issues abiertos -> tarjeta para el runner."""
    if PO_OFF.exists():
        return
    fb = st.setdefault("feedback", {"ultimo": 0})
    if time.time() - fb.get("ultimo", 0) < FEEDBACK_CADA_S:
        return
    import hashlib
    filas = nro.consultar("feedback", maximo=1000)
    items = [{"id": _fb_id(r.get("ID")), "titulo": r.get("Título"), "descripcion": (r.get("Descripción") or "")[:600],
              "modulo": r.get("Módulo / Área"), "tipo": r.get("Tipo"), "prioridad": r.get("Prioridad"),
              "fecha": r.get("Fecha de recepción"), "estado": r.get("Estado"),
              "cliente": hashlib.sha1(str(r.get("Cliente / Quién lo pidió") or "").encode()).hexdigest()[:8]}
             for r in filas if r.get("Estado") != "Listo"]
    roadmap = [{"tarea": r.get("Tarea"), "estado": r.get("Estado")} for r in nro.consultar("roadmap", maximo=500)]
    issues, fallas = [], []
    for repo in ISSUE_REPOS:
        try:   # 17-nov (revisión del cambio de cuenta): un repo que la cuenta no puede leer (wapi) no deja sin foto a los demás
            issues += [f"{repo}#{i['number']} {i['title']}" for i in
                       gh_json("issue", "list", "-R", f"Funnelchat20/{repo}", "--state", "open", "--limit", "200", "--json", "number,title")]
        except Exception as e:
            fallas.append(f"{repo}: {str(e)[:200]}")
    FEEDBACK_SNAP.write_text(json.dumps({"fecha": time.strftime("%Y-%m-%d"), "items": items, "roadmap": roadmap,
                                         "issues": issues}, ensure_ascii=False))
    cid = create_card(f"[feedback semanal] {len(items)} pedidos abiertos de usuarios", f"MODO FEEDBACK\nSNAPSHOT: {FEEDBACK_SNAP}\n",
                      "kiro-coder", str(HOME / "repos" / "ro"), f"feedback-{time.strftime('%Y-%m-%d')}")
    fb["ultimo"] = int(time.time())
    out.append(("Issues tomados", f"Feedback de usuarios: {len(items)} pedidos abiertos a analizar · tarjeta `{cid}`"))
    if fallas:
        raise RuntimeError("issues sin leer para la foto: " + "; ".join(fallas))


CENTINELA_CADA_S = 900   # registro de deploys + Centinela cada 15 min


def tick_centinela(st, out):
    """Registro de deploys (deploy_ledger) y Centinela (solo propone; avisa en #infra)."""
    c = st.setdefault("centinela", {"ultimo": 0})
    if time.time() - c.get("ultimo", 0) < CENTINELA_CADA_S:
        return
    c["ultimo"] = int(time.time())
    import deploy_ledger, centinela
    deploy_ledger.actualizar()
    out.extend(centinela.pasada())


CI_MALO = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}
CI_CORRIENDO = {"QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED", "EXPECTED"}


def estado_ci(rollup):
    """verde | rojo (+ nombres) | corriendo | sin_ci, a partir del statusCheckRollup de un PR."""
    malos, corriendo = [], False
    for c in rollup or []:
        concl = (c.get("conclusion") or c.get("state") or "").upper()
        if (c.get("status") or "").upper() in CI_CORRIENDO or concl in CI_CORRIENDO:
            corriendo = True
        elif concl in CI_MALO:
            malos.append(c.get("name") or c.get("context") or "?")
    if malos:
        return "rojo", malos
    if corriendo:
        return "corriendo", []
    return ("verde", []) if rollup else ("sin_ci", [])


def tick_ci_borradores(st, out):
    """Hermes verifica por su cuenta el CI de los PRs en borrador que abrió Fischer (agent/*) en los repos de issues.
    Avisa una vez por commit: verde = listo para revisión humana; rojo = qué falló. Nova lo atiende tick_ours."""
    propios = None   # 17-nov (cuenta propia): los borradores de Jerry 2.0 pueden ser de cualquiera de sus cuentas
    seen = st.setdefault("ci_borradores", {})
    vivos, fallas = set(), []
    for repo in ISSUE_REPOS:
        # 17-nov (plan v3 §4.7, N9): ni el monorepo ni las reglas cortadas (sus PRs nuevos están en el monorepo y los sigue
        # merge-auto; los borradores del repo viejo congelado ya no salen) hasta la etapa 3
        if repo == "nova" or repo == "Funnelchat" or _cortada(repo):
            continue
        propios = propios or logins_jerry()
        prs, numeros = [], set()
        try:
            for login in sorted(propios):
                for p in gh_json("pr", "list", "-R", f"Funnelchat20/{repo}", "--state", "open", "--author", login, "--limit", "50",
                                 "--json", "number,title,url,headRefName,headRefOid,isDraft,statusCheckRollup,createdAt") or []:
                    if p["number"] not in numeros:
                        numeros.add(p["number"])
                        prs.append(p)
        except Exception as e:
            # 17-nov (revisión del cambio de cuenta): un repo que la cuenta no puede leer (wapi se movió a funnelchat-backups y
            # jerry-funnelchat no lo ve) no corta a los demás. Sus avisos ya dados se guardan (no se repiten al volver).
            fallas.append(f"{repo}: {str(e)[:200]}")
            vivos |= {k for k in seen if k.startswith(f"{repo}#")}
            continue
        for p in prs:
            if not p["headRefName"].startswith("agent/"):
                continue
            key = f"{repo}#{p['number']}"
            vivos.add(key)
            est, malos = estado_ci(p.get("statusCheckRollup"))
            if est == "corriendo" or (est == "sin_ci" and age_h(p.get("createdAt")) < 0.5):
                continue
            marca = f"{p['headRefOid']}:{est}"
            if seen.get(key) == marca:
                continue
            seen[key] = marca
            if est == "verde":
                out.append(("Listos para tu merge", f"[{key}]({p['url']}) {p['title'][:80]}\n  borrador con CI verde: listo para revisión humana"))
            elif est == "rojo":
                out.append(("CI rojo en borradores de Fischer", f"[{key}]({p['url']}) {p['title'][:80]}\n  falló: {', '.join(malos[:5])}"))
            elif ISSUE_REPOS[repo].get("sin_ci"):
                # 22-oct: wha-link no corre CI en los PR (solo deploy.yml manual): el CI son los gates del VPS, que ya pasaron
                out.append(("Listos para tu merge", f"[{key}]({p['url']}) {p['title'][:80]}\n  borrador listo para revisión humana "
                                                    "(el repo no tiene CI en PR; pasó los gates del VPS). Lo aprueban Horacio o Juan."))
            else:
                out.append(("CI rojo en borradores de Fischer", f"[{key}]({p['url']}) {p['title'][:80]}\n  sin checks de CI tras 30 min (¿el repo no corre CI en borradores?)"))
    for k in list(seen):
        if k not in vivos:
            seen.pop(k)
    if fallas:   # al final: los demás repos ya se atendieron; main lo avisa una vez (mismo error = no se repite)
        raise RuntimeError("repos sin leer: " + "; ".join(fallas))


# 6-nov (B88, Juan: «bug que entra, bug que se busca resolver»): el PO revisaba cada bug y, si concluía «no hay que tocar código»
# (descartada_po) o «faltan datos» (aclarar), eso quedaba solo en el hilo de #specs-fischer. La issue seguía abierta sin respuesta y
# el pipeline no la volvía a mirar nunca (`if key in st["issues"]: continue`): 26 de 52 bugs abiertos estaban así. Ahora la
# conclusión se publica en la issue (con las preguntas, si faltan datos) y una etiqueta; cuando alguien responde en GitHub, la
# respuesta entra como nota y la spec vuelve al PO (mismo camino que una respuesta de Juan en el hilo). No cierra issues: eso lo
# hace el operador después de verificar. Apagar: touch ~/pipeline/state/ciclo-bugs-off.
CICLO_ETIQUETA = {"descartada_po": "revisado-por-jerry", "aclarar": "necesita-datos"}
CICLO_MAX_POR_TICK = 6
CICLO_SIN_TOCAR = {"fun-api"}   # Juan: no se tocan issues de fun-api sin que él lo pida (se trabaja solo en local)
BUG_LABELS = {"bug", "tipo:bug"}


def _fmt_preg(i, q):
    if isinstance(q, dict):
        ops = " / ".join(q.get("opciones") or [])
        return f"{i}. {q.get('pregunta')}" + (f" (opciones: {ops})" if ops else "")
    return f"{i}. {q}"


def _comentario_ciclo(s):
    resumen = (s.get("resumen") or s.get("motivo") or "").strip()
    if s["status"] == "aclarar":
        preg = s.get("preguntas") or []
        cuerpo = ("**Jerry 2.0 revisó este bug y necesita más información para arreglarlo.**\n\n" + resumen +
                  ("\n\nPara seguir necesitamos:\n" + "\n".join(_fmt_preg(i, q) for i, q in enumerate(preg, 1)) if preg else "") +
                  "\n\nCuando respondan aquí, Jerry lo retoma solo.")
    else:
        if s.get("evidencia"):
            resumen += "\n\nEvidencia: " + str(s["evidencia"]).strip()
        cuerpo = ("**Jerry 2.0 revisó este bug y no encontró un cambio de código que hacer.**\n\n" + resumen +
                  "\n\nSi no están de acuerdo o hay datos nuevos (cuenta, número, hora, captura), respondan aquí y Jerry lo vuelve a revisar.")
    return cuerpo[:6000]


def tick_ciclo_bugs(st, out):
    if (HOME / "pipeline" / "state" / "ciclo-bugs-off").exists():
        return
    try:
        specs = json.loads((HOME / "pipeline" / "state" / "specs.json").read_text())["specs"]
    except Exception:
        return
    # 17-nov (cuenta propia): `login` pasa a ser el conjunto de cuentas del pipeline (logins_jerry); _ciclo_uno lo usa así
    cic, login, hechos = st.setdefault("ciclo", {}), logins_jerry(), 0
    etiquetas_hechas = st.setdefault("ciclo_etiquetas", [])
    for k, s in specs.items():
        repo, n = s.get("repo"), s.get("n")
        regla = _regla_spec(s)   # 17-nov (plan v3 §4.7): las reglas se buscan por la regla; GitHub sigue con s["repo"]
        if s.get("status") not in CICLO_ETIQUETA or not repo or not str(n).isdigit() or regla not in ISSUE_REPOS or regla in CICLO_SIN_TOCAR \
                or ISSUE_REPOS[regla].get("sin_issues"):   # specs de Sentry, REQs de Notion, etc.: no son una issue numerada
            continue
        try:
            hechos += _ciclo_uno(k, s, repo, str(n), cic, login, etiquetas_hechas, hechos, out)
        except Exception as e:   # un problema con una issue no frena las demás
            cic.setdefault(k, {})["error"] = str(e)[:200]
    # 7-nov (B89): después del ciclo, para ver en este mismo tick las cerradas que acaba de encontrar. Solo lee GitHub: no cuenta
    # para CICLO_MAX_POR_TICK. Una falla acá no frena el resto del tick (mismo aviso sin repetir que main()).
    errores = st.setdefault("last_errors", {})
    try:
        _ciclo_cierres(st, specs, out)
        errores.pop("ciclo_cierres", None)
    except Exception as e:
        _log(f"ciclo_cierres: {e}")
        if errores.get("ciclo_cierres") != str(e)[:300]:
            out.append(("Errores del vigilante", f"ciclo_cierres: {str(e)[:300]}"))
        errores["ciclo_cierres"] = str(e)[:300]


# 7-nov (B89): una spec en «aclarar» o «descartada_po» cuya issue ya se cerró o se transfirió a otro repo seguía en la lista de Juan
# (9 el 7-nov; el ciclo las marcaba «cerrada» o fallaba con «Could not resolve», pero no las sacaba) y pedidos-watch leía su hilo
# en cada pasada. Pasa a «descartada», como hizo el operador a mano el 28-oct: es el estado final que nadie revive (ni el PO, ni el
# aprobador, ni pedidos-watch) y no avisa a nadie. GitHub se consulta fuera del lock de specs; el cambio va en un lock corto que
# vuelve a comprobar status y versión.
# 26-nov (Juan: la Torre con 30 de 60 avisos de specs con la issue cerrada): también las reglas cortadas al monorepo (sin_issues),
# por la issue del monorepo a la que se transfirió la del repo viejo (no por la del repo viejo), y también «aprobar».
CIERRE_CADA_H = 6           # cada spec en juego se vuelve a mirar cada 6 h (102 hoy, ~48 después: menos de 1 consulta por tick)
CIERRE_MAX_POR_TICK = 15    # consultas a GitHub por tick; primero las que el ciclo ya vio cerradas o sin resolver, y «aclarar»
# 26-nov (Juan): fun-api sale de la lista: acá solo se LEE su issue (GET) y el cambio queda en specs.json; en GitHub no se escribe
# nada (el ciclo de comentarios y etiquetas sigue sin tocarla: CICLO_SIN_TOCAR). Volver atrás: CICLO_SIN_TOCAR | {...}.
CIERRE_SIN_TOCAR = {"wapi", "wapi-gateway"}   # 7-nov (B89): repos con reglas propias, ni se miran
# 26-nov: «aprobar» también (una spec por aprobar con la issue cerrada no salía nunca); «aprobada» y las que ya corren, no
CIERRE_ESTADOS = set(CICLO_ETIQUETA) | {"aprobar"}
# 26-nov: mapa del corte del 17-nov (inventario/corte; issues["<repo>#<n>"] = número en Funnelchat20/Funnelchat). Sin el archivo
# o sin la issue en el mapa, se sigue la transferencia por la API (_issue_cerrada con mono=True).
MONO_TRANSFERIDAS_F = HOME / "pipeline" / "state" / "mono-transferidas.json"
CIERRE_RAZON = {"completed": "completada", "not_planned": "no planificada", "duplicate": "duplicada"}


def _issue_cerrada(repo, n, mono=False):
    """None si la issue sigue abierta en su repo. Si no, (nota, detalle). La API REST sigue la redirección de una issue
    transferida y devuelve la del repo nuevo; GraphQL solo dice «Could not resolve». 26-nov: con `mono` (regla cortada), una
    transferencia al monorepo es el corte, no un cierre: manda el estado de la issue allá."""
    d = gh_json("api", f"repos/Funnelchat20/{repo}/issues/{n}")
    if not isinstance(d, dict) or not d.get("number"):
        return None
    m, pre = re.search(r"/repos/([^/]+)/([^/]+)$", str(d.get("repository_url") or "")), ""
    if m and (m.group(1).lower(), m.group(2).lower(), str(d["number"])) != ("funnelchat20", repo.lower(), str(n)):
        destino = (m.group(2) if m.group(1).lower() == "funnelchat20" else f"{m.group(1)}/{m.group(2)}") + f"#{d['number']}"
        if not (mono and (m.group(1).lower(), m.group(2).lower()) == ("funnelchat20", "funnelchat")):
            nota = f"issue transferida a {destino}" + (" (allá ya está cerrada)" if d.get("state") == "closed" else "")
            return nota, {"transferida_a": destino, "url": d.get("html_url")}
        pre = f"en el monorepo ({destino}), "   # 26-nov
    if d.get("state") != "closed":
        return None
    quien, dia = (d.get("closed_by") or {}).get("login") or "alguien", str(d.get("closed_at") or "")[:10] or "?"
    razon = CIERRE_RAZON.get(d.get("state_reason"), d.get("state_reason") or "")
    return (pre + f"issue cerrada por {quien} el {dia}" + (f" ({razon})" if razon else ""),
            {"cerrada_por": quien, "cerrada_at": d.get("closed_at"), "state_reason": d.get("state_reason"),
             **({"monorepo": destino} if pre else {})})


def _mono_transferidas():
    """26-nov: issues["<repo>#<n>"] = número en el monorepo (MONO_TRANSFERIDAS_F); {} si no está o no se lee."""
    try:
        return json.loads(MONO_TRANSFERIDAS_F.read_text()).get("issues") or {}
    except Exception:
        return {}


def _ciclo_cierres(st, specs, out):
    cic, visto, ahora = st.setdefault("ciclo", {}), st.setdefault("ciclo_cierre_visto", {}), int(time.time())
    eleg = {k: s for k, s in specs.items()   # 17-nov (plan v3 §4.7): por la regla (_regla_spec); GitHub con s["repo"]
            if s.get("status") in CIERRE_ESTADOS and s.get("repo") and _regla_spec(s) in ISSUE_REPOS and str(s.get("n")).isdigit()
            and _regla_spec(s) not in CIERRE_SIN_TOCAR
            and (not ISSUE_REPOS[_regla_spec(s)].get("sin_issues") or _cortada(_regla_spec(s)))}   # 26-nov: y las cortadas
    for k in [k for k in visto if k not in eleg]:   # acotado a las specs que hoy están en juego
        visto.pop(k)

    def ya_vista(k):   # el ciclo ya la vio cerrada o GitHub no la encontró (transferida)
        r = cic.get(k) or {}
        return bool(r.get("cerrada")) or "Could not resolve" in str(r.get("error") or "")
    toca = sorted((k for k in eleg if ahora - int((visto.get(k) or {}).get("at") or 0) >= CIERRE_CADA_H * 3600),
                  key=lambda k: (not ya_vista(k), eleg[k]["status"] != "aclarar", int((visto.get(k) or {}).get("at") or 0)))
    hallados, mapa = {}, _mono_transferidas()
    for k in toca[:CIERRE_MAX_POR_TICK]:
        s = eleg[k]
        try:
            # 26-nov: regla cortada → la issue del monorepo (mapa del corte o, si no está, siguiendo la transferencia)
            mono = _cortada(_regla_spec(s))
            nm = mapa.get(f"{s['repo']}#{s['n']}") if mono and s["repo"] != "Funnelchat" else None
            if str(nm or "").isdigit():
                r = _issue_cerrada("Funnelchat", str(nm))
                r = r and (f"en el monorepo (Funnelchat#{nm}), {r[0]}", {**r[1], "monorepo": f"Funnelchat#{nm}"})
            else:
                r = _issue_cerrada(s["repo"], str(s["n"]), mono=mono)
            visto[k] = {"at": ahora}
        except Exception as e:   # una issue borrada o un error de GitHub no frena las demás; se reintenta en CIERRE_CADA_H
            visto[k] = {"at": ahora, "error": str(e)[:200]}
            _log(f"ciclo_cierres {k}: {e}")
            continue
        if r:
            hallados[k] = r
    if not hallados:
        return
    hechas = []
    with fd.estado("specs") as stt:
        for k, (nota, det) in hallados.items():
            cur, s = stt["specs"].get(k) or {}, eleg[k]
            if cur.get("status") != s.get("status") or cur.get("version") != s.get("version"):
                continue   # Juan, el PO o el aprobador la movieron mientras se consultaba GitHub: no se pisa
            antes = cur["status"]
            if cur.get("motivo"):
                cur["motivo_anterior"] = cur["motivo"]
            cur.update(status="descartada", motivo=f"Sacada de «{antes}» el {time.strftime('%Y-%m-%d', time.gmtime(ahora))} "
                                                   f"por github-watch (B89): {nota}.",
                       cierre_issue={**det, "antes": antes, "at": ahora})
            hechas.append((k, antes, nota))
    for k, antes, nota in hechas:
        cic.setdefault(k, {})["descartada"] = {"at": ahora, "antes": antes, "nota": nota}
        st.setdefault("ciclo_descartadas", []).append({"spec": k, "antes": antes, "nota": nota, "at": ahora})
    st["ciclo_descartadas"] = st.get("ciclo_descartadas", [])[-200:]
    if hechas:   # una sola línea por tick en #vigilante, sin menciones
        out.append(("Bugs: specs fuera de la lista de Juan (issue cerrada o transferida)",
                    "; ".join(f"{k} ({antes}): {nota}" for k, antes, nota in hechas)[:1500]))


def _ciclo_uno(k, s, repo, n, cic, login, etiquetas_hechas, hechos, out):
    """Un paso del ciclo para una spec. Devuelve cuántos comentarios publicó (0 o 1). `login`: las cuentas del pipeline
    (conjunto, 17-nov) o una sola cuenta (texto)."""
    publicado = 0
    propios = logins_jerry(login) if isinstance(login, str) else frozenset(login)
    if True:
        rec, gh_repo = cic.get(k) or {}, f"Funnelchat20/{repo}"
        marca = f"{s['status']}:{s.get('version')}"
        if rec.get("marca") != marca:
            if hechos >= CICLO_MAX_POR_TICK:
                return 0
            i = gh_json("issue", "view", str(n), "-R", gh_repo, "--json", "state,labels,comments")
            if not i or i.get("state") != "OPEN":
                cic[k] = {"marca": marca, "cerrada": True, "at": int(time.time())}
                return 0
            if not {l["name"].lower() for l in i.get("labels") or []} & BUG_LABELS:
                cic[k] = {"marca": marca, "no_bug": True, "at": int(time.time())}
                return 0
            po_at = int(s.get("po_at") or 0)
            ya = [c for c in i.get("comments") or [] if str((c.get("author") or {}).get("login") or "").lower() in propios
                  and "Jerry 2.0 revisó este bug" in (c.get("body") or "") and _ts(c.get("createdAt")) >= po_at]
            if not ya:   # el operador pudo haberlo publicado a mano: no se repite
                sh("gh", "issue", "comment", str(n), "-R", gh_repo, "--body", _comentario_ciclo(s))
                publicado = 1
            et = CICLO_ETIQUETA[s["status"]]
            if f"{repo}:{et}" not in etiquetas_hechas:
                sh("gh", "label", "create", et, "-R", gh_repo, "--color", "d4c5f9" if et == "necesita-datos" else "c2e0c6",
                   "--description", "Jerry 2.0: " + ("faltan datos para arreglarlo" if et == "necesita-datos" else "revisado, sin cambio de código"),
                   "--force", check=False)
                etiquetas_hechas.append(f"{repo}:{et}")
            otra = [x for x in CICLO_ETIQUETA.values() if x != et]
            sh("gh", "issue", "edit", str(n), "-R", gh_repo, "--add-label", et, *sum((["--remove-label", x] for x in otra), []), check=False)
            cic[k] = {"marca": marca, "comentado_at": int(time.time()), "etiqueta": et}
            if not ya:
                out.append(("Bugs: conclusión publicada en GitHub", f"[{k}](https://github.com/{gh_repo}/issues/{n}) · {et}"))
            return publicado
        if not rec.get("comentado_at") or rec.get("reabierta_at"):
            return 0
        # ¿alguien respondió en GitHub después de nuestro comentario? (no cuenta lo nuestro ni los bots)
        # 17-nov (cuenta propia): «lo nuestro» = comentario_de_jerry2 (lo de Jerry 1.0 con jerry-funnelchat sigue contando, y lo
        # de la cuenta de Juan después del corte también: es Juan respondiendo)
        cs = gh_json("api", f"repos/{gh_repo}/issues/{n}/comments?per_page=100") or []
        nuevas = [c for c in cs if _ts(c.get("created_at")) > rec["comentado_at"]
                  and not comentario_de_jerry2((c.get("user") or {}).get("login"), c.get("body"), propios, c.get("created_at"))
                  and (c.get("user") or {}).get("type") != "Bot"]
        if not nuevas:
            return 0
        nota = "\n\n".join(f"Respuesta en GitHub de {c['user']['login']}: {(c.get('body') or '').strip()[:3000]}" for c in nuevas)
        with fd.estado("specs") as stt:
            cur = stt["specs"].get(k) or {}
            if cur.get("status") != s["status"] or not cur.get("thread"):
                return 0
            cur.setdefault("notas", []).append(nota)
            cur["status"], cur["vuelve_al_po"] = "aclarar", True   # pedidos-watch la devuelve al PO con la nota
        rec["reabierta_at"] = int(time.time())
        sh("gh", "issue", "edit", str(n), "-R", gh_repo, "--remove-label", rec.get("etiqueta") or "necesita-datos", check=False)
        out.append(("Bugs: vuelven al PO con datos nuevos", f"[{k}](https://github.com/{gh_repo}/issues/{n}) · respondió {nuevas[-1]['user']['login']}"))
    return publicado


def _ts(iso):
    try:
        return calendar.timegm(time.strptime(str(iso)[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0


def main():
    if (HOME / "pipeline" / "state" / "stop-all").exists():
        return  # freno único (~/pipeline/fischer frena)
    st = load_state()
    out = []
    errors = st.setdefault("last_errors", {})
    for step in (tick_reviews, tick_ours, tick_upstream, tick_issues, tick_ciclo_bugs, tick_ci_borradores, tick_roadmap, tick_centinela, tick_feedback,
                 tick_mono_avisos):   # 17-nov (plan v3 §4.7): issues del monorepo sin app, una vez por día a #infra
        try:
            step(st, out)
            errors.pop(step.__name__, None)
        except Exception as e:  # un fallo de un paso no frena los otros; mismo error = no se repite
            msg = str(e)[:300]
            if errors.get(step.__name__) != msg:
                out.append(("Errores del vigilante", f"{step.__name__}: {msg}"))
            errors[step.__name__] = msg
        save_state(st)
    if out:
        route(out)


SECTION_CHANNEL = {"Revisiones de PR en curso": "revisiones-prs", "Merges analizados para Nova": "impacto-nova",
                   "Listos para tu merge": "listos",
                   "CI rojo en borradores de Fischer": "bloqueados", "Centinela": "infra",
                   "Monorepo: issues sin app": "infra"}   # 17-nov (plan v3 §4.7)


def route(items):
    """Cada sección a su canal del servidor de Discord (Fischer). Lo demás sale por stdout al canal del cron (#vigilante)."""
    try:
        chans = json.loads((HOME / "pipeline" / "state" / "discord-channels.json").read_text())
    except Exception:
        chans = {}
    rest = []
    for sec in {s for s, _ in items}:
        group = [it for it in items if it[0] == sec]
        cname = SECTION_CHANNEL.get(sec)
        if cname and chans.get(cname):
            subprocess.run(["hermes", "send", "-t", f"discord:{chans[cname]}", "-q"], input=render(group)[:1900],
                           env=ENV, capture_output=True, text=True, timeout=60)
        else:
            rest += group
    if rest:
        print(render(rest))


def render(items):
    """Mensaje para Discord: secciones en negrita, una viñeta por evento, enlaces a GitHub."""
    order = ["Listos para tu merge", "Revisiones de PR en curso", "Merges analizados para Nova", "Issues tomados",
             "Nuestros PRs", "Tarjetas", "Errores del vigilante"]
    groups = {}
    for sec, line in items:
        groups.setdefault(sec, []).append(line)
    parts = ["**Fischer · vigilante**"]
    for sec in order + [k for k in groups if k not in order]:
        if sec in groups:
            parts.append(f"\n**{sec}** ({len(groups[sec])})")
            parts += [f"- {l}" for l in groups[sec]]
    return "\n".join(parts)


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--upstream":
        # Analisis manual de un merge puntual: github-watch.py --upstream <repo> <pr> [--solo-analisis]
        repo, num = sys.argv[2], sys.argv[3]
        st, out = load_state(), []
        p = gh_json("pr", "view", num, "-R", f"Funnelchat20/{repo}", "--json", "number,title,url,mergedAt,files,body,author")
        cid = upstream_card(st, out, repo, p, f"{repo}#{num}", solo_analisis="--solo-analisis" in sys.argv)
        save_state(st)
        print(render(out) if out else f"sin archivos relevantes ({cid})")
    else:
        main()
