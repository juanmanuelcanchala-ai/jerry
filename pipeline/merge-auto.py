#!/usr/bin/env python3
"""Merge y deploy automáticos (16-oct, Juan: "que la IA haga todo"; política: "todo menos crítico").
Corre cada 5 min (timer fischer-merge). Por cada tarjeta terminada con PR (desde ACTIVO_DESDE):
  crítico -> se lo deja a Juan (aviso en #listos, una vez)
  alto    -> segundo revisor IA (Claude Opus, otro paso que el revisor del pipeline); si aprueba, sigue; si no, a Juan
  bajo/medio -> sigue
  sigue = CI del PR en verde (o sin CI) + dependencias de la misma spec ya en producción + repo sin deploy en curso
          -> gh pr ready + merge --admin --match-head-commit -> release y deploy (release_prod) -> aviso en #listos
Estado: state/merge-auto.json. Modo prueba: --dry (no mergea ni despliega, solo dice qué haría). Apagar: touch state/merge-auto-off."""
import ast, fcntl, hashlib, importlib.util, io, json, re, subprocess, sys, time, tokenize
from datetime import datetime
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
DRY = "--dry" in sys.argv
# 17-nov (plan v3 §2.2 y §4.2): `--pr-mono <url>` solo lee (imprime guardia_mono de ese PR y sale): fuerza DRY.
# `--simular-merge <app>` hace que merge_abierto de esa app dé True en esta corrida (etapa 3, P6). Solo vale con --dry: en
# una pasada que escribe sería abrir el merge de una app sin su interruptor.
DRY = DRY or "--pr-mono" in sys.argv
SIMULAR_MERGE = None
if "--simular-merge" in sys.argv:
    _i = sys.argv.index("--simular-merge")
    SIMULAR_MERGE = sys.argv[_i + 1] if _i + 1 < len(sys.argv) and not sys.argv[_i + 1].startswith("--") else ""
    if not DRY or not SIMULAR_MERGE:
        sys.exit("merge-auto: --simular-merge <app> solo corre con --dry (plan v3 §2.2); no corrió nada")
# 19-oct (presentación, «Ahora»: frenar el merge cuando el QA falla): con el QA con video en rojo no sale solo, queda para
# Juan. Apagado hasta que Juan lo active con `touch state/freno-qa`; --freno-qa lo prende solo para probar con --dry.
FRENO_QA = (ST / "freno-qa").exists() or "--freno-qa" in sys.argv
# 21-oct (auditoría de Horacio): los frenos estaban repartidos y faltaban casos (#2417 salió con el QA en 2/7 a los 50 s de
# abrirse; accounts#1180 cerró #789 con el #795 de una persona abierto; 34 merges con "Necesita revisión de una persona" y
# 0 reviews). Todo lo que impide que un PR salga solo se junta en motivos_para_no_salir(); estas son sus piezas.
MARCAS_HUMANAS = {"requiere-revision", "no-automerge", "wip", "no-mergear", "fischer-revisar"}   # etiqueta en el PR o la issue
MARCAS_FUERTES = {"no-automerge", "wip", "no-mergear"}   # estas frenan aun con ok_juan: alguien tiene que quitarlas
FRENO_COMENTARIO_RE = re.compile(r"(?i)no (lo )?mergear|esperar|revisi[oó]n humana|requiere revisi[oó]n")
BOTS = {"juanmanuelcanchala-ai", "jerry-funnelchat", "github-actions", "coderabbitai", "sentry-io", "vercel", "linear", "notion"}
# 17-nov (cuenta propia): juanmanuelcanchala-ai SIGUE en BOTS. Los PRs abiertos de Jerry tienen sus revisiones y comentarios
# automáticos («Revisión automática (Hermes)», gatekeeper…) hechos con esa cuenta; sacarla los volvería frenos de una persona
# (FRENO_COMENTARIO_RE casa con «esperar», «revisión humana»). Pero en el gate (motivos_para_no_salir) esa cuenta es Juan:
#  - sus reviews APPROVED / CHANGES_REQUESTED siempre (Jerry nunca aprueba ni pide cambios: solo `gh pr review --comment`);
#  - sus comentarios desde el corte (state/corte-cuenta-juan, lo escribe el paso 3 del cambio): desde ahí solo la usa Juan.
JERRY_HISTORICO = "juanmanuelcanchala-ai"
CORTE_CUENTA_F = ST / "corte-cuenta-juan"


def corte_cuenta():
    """Epoch desde el que la cuenta de Juan es solo de Juan, o None si los VPS todavía publican con ella. Si el archivo no se
    entiende, vale su mtime: con el archivo puesto, tomar a Juan por un bot sería ignorar sus frenos."""
    try:
        txt = CORTE_CUENTA_F.read_text().strip()
    except Exception:
        return None
    try:
        return datetime.fromisoformat(txt.replace("Z", "+00:00")).timestamp()
    except Exception:
        try:
            return CORTE_CUENTA_F.stat().st_mtime
        except Exception:
            return None


def _iso_ts(x):
    try:
        return datetime.fromisoformat(str(x or "").replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0


def es_persona_en_pr(c, corte=None):
    """¿Ese comentario o review del PR (dict de gh pr view) es de una persona? Como es_bot, salvo la cuenta de Juan: sus
    reviews APPROVED o CHANGES_REQUESTED son de Juan siempre, y lo demás desde el corte."""
    autor = (c.get("author") or {}).get("login") or ""
    if autor != JERRY_HISTORICO:
        return not es_bot(autor)
    if c.get("state") in ("APPROVED", "CHANGES_REQUESTED"):
        return True
    corte = corte_cuenta() if corte is None else corte
    return bool(corte) and _iso_ts(c.get("submittedAt") or c.get("createdAt")) >= corte
ESPERA_MIN_S = {"alto": 1800, "critico": 1800}   # desde el último commit o la apertura; bajo/medio: 600 (nunca revisar y mergear en el mismo minuto)
ESPERA = "espera: "   # prefijo de los motivos pasajeros: el PR no va a Juan, se vuelve a mirar en la pasada siguiente
FRONT_RE = re.compile(r"^(front/|nova/frontend/).*\.(tsx|jsx|vue|ts)$")
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|e2e)/|\.(test|spec)\.[jt]sx?$|\.d\.ts$|Test\.php$|(^|/)test_[^/]*\.py$")
# segunda_revision: con más que esto el diff no se embebe (se cortaba en [:60000] sin aviso: #2454 tenía 265 k, se leía el 23 %)
DIFF_MAX_EMBEBIDO = 60000
NO_LEER_RE = re.compile(TEST_RE.pattern + r"|(^|/)(locales?|lang|i18n)/|(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|composer\.lock"
                        r"|poetry\.lock|uv\.lock)$|\.(png|jpe?g|gif|webp|ico|svg|mp4|woff2?)$")
# registrar(): solo estas claves son specs con partes; una clave repo#N es una issue suelta (75 de 107 req_finalizado lo eran)
SPEC_PREFIJOS_RE = re.compile(r"^(req|roadmap|feature|sentry|mejora|feedback|reunion|pedido):")
# huecos que el propio PR declara (conversations#2427: "Bug de front (fuera de alcance)", "Caso que queda: PUT parcial")
HUECO_RE = re.compile(r"(?i)fuera de alcance|queda pendiente|no se resuelve|limitaci|caso que queda")
CREAR_HUECOS_F = ST / "crear-huecos"   # apagado por defecto: crea issues de seguimiento solo con `touch state/crear-huecos`
import os
REPOS_CRITICOS = {"wapi", "wapi-gateway"}   # 17-oct, Juan: "de ahí salen servicios críticos, lo crítico es muy peligroso de salir"
# 17-nov (plan v3 §2.3 f, objeción S1): wapi-go (la wapi en Go) también: solo con Juan. RESCATE_FUERA y QA_REPETIR_EXCLUIDOS
# lo heredan. En el monorepo (apps/wapi-go) la frena guardia_mono con CRITICOS_MONO.
REPOS_CRITICOS |= {"wapi-go"}
# 25-oct: nova tampoco tiene tests en los PR: su único check (Notion Sync) corre solo al abrir; al actualizar la rama no queda
# ningún check en el último commit y los [impacto nova] volvían «para Juan» por CI que nunca llega (730-864, 24-oct). Lección C11.
# 26-oct: revisé los workflows de todos los repos: solo communities (ci.yml) y webhook-service (test.yml) corren tests en los
# PR. En los demás el único check es Notion Sync o las etiquetas de Jira, y corren solo al abrir: un PR que Jerry 2.0 actualiza
# (conflicto, revisión) quedaba sin checks en el último commit y volvía «para Juan» (accounts#1122 y otros). Lección C11/B22.
REPOS_SIN_CI = {"conversations", "frontend-library", "wapi", "wapi-gateway",
                "wha-link", "nova", "accounts", "super-agents", "stats", "user-api", "insights", "import-export-api",
                "file-manager", "funnelchat-mobile", "funnelchat-dev-platform"}   # sin workflows de tests en pull_request (17-oct; wha-link 22-oct: solo tiene deploy.yml manual)
# 22-oct (Juan suma wha-link): redirector PÚBLICO de enlaces de WhatsApp. Sus PR nunca se mergean solos, ni con ok_juan: quedan
# para Horacio (dueño, @dev-horacio) o Juan, como mínimo en riesgo alto. Mergear a main NO despliega (deploy.yml es workflow_dispatch
# y producción exige un tag y estar en DEPLOY_USERS): el deploy lo lanza una persona desde Actions.
REPOS_SOLO_PERSONA = {"wha-link": "dev-horacio", "funnelchat-mobile": "dev-horacio"}   # repo -> revisor de GitHub que se pide en el PR
# 6-nov (B88): la app móvil entra al alcance de Jerry (7 bugs sin dueño). Mergear a main no publica la app (EAS build/update a
# mano), pero lo que se prueba en un teléfono real no lo cubren los gates: siempre revisa una persona.
AVISO_PERSONA = {"wha-link": ("wha-link, para Horacio o Juan", "Redirector público: nunca se mergea solo. ", "Mergear a main no despliega: "
                              "el deploy es manual (Actions → Deploy; producción solo desde un tag)."),
                 "funnelchat-mobile": ("app móvil, para Horacio o Juan", "Lo que depende del teléfono (push, sonido, gestos) no lo "
                                       "prueban los gates. ", "Mergear a main no publica la app: el build o el update de EAS es a mano.")}
# 4-nov (Juan: «el hermes que está mergeando agrega mucho texto al system prompt y agrega basura»): el prompt de Nova
# (system_prompt.py + hechos_del_producto.py, que se interpola en él) pasó de 58 KB (1-sep) a 480 KB sin comentarios (4-nov) y
# se manda entero en cada turno: 259 de 263 merges lo hicieron crecer (mediana +1,2 KB). El Gatekeeper cuenta líneas y el prompt
# tiene líneas de 10 KB, así que +3 KB en una línea es «1 línea» y sale en bajo. Presupuesto: un PR de nova que hace crecer el
# prompt más de NETO_MAX bytes, o que lo hace crecer con el prompt sobre el TOPE, queda para Juan. Solo lo deja salir
# "prompt_nova": true en su entrada de state/ok-juan-prs.json: el ok_juan general NO alcanza (lo pone también el operador por
# delegación). Con el TOPE debajo del tamaño actual, hoy TODO crecimiento va a Juan: ese es el freno inmediato.
# Se mide en bytes sin las líneas de comentario (tokenize: un «## Título» dentro del texto SÍ cuenta) de los dos archivos juntos.
# Se ajusta sin tocar código con state/presupuesto-prompt-nova.json: {"neto_max": 1024, "tope": …, "nucleo_neto_max": 0}.
# 6-nov (nova#1115): el prompt se partió por dominio en nova/backend/app/agent/prompt/ (los fragmentos «nucleo» van en TODOS los turnos; cada
# guía solo con las tools de su dominio) y system_prompt.py quedó como fachada. Se mide la fachada + hechos + toda esa carpeta.
# Dos reglas más: (a) el núcleo viaja siempre, así que cualquier crecimiento del texto de los fragmentos con dominio «nucleo»
# va a Juan (nucleo_neto_max, 0 bytes; se lee con ast, sin ejecutar el código del PR);
# (b) el repo trae su propio tope (tests/test_prompt_por_dominio.py: TOPE_NUCLEO, TOPE_GUIA, TOPE_TOTAL), pero un PR podría
# subirlo en el mismo cambio y sus tests pasarían: un PR que toca una línea con TOPE en ese test va a Juan.
PROMPT_NOVA = "nova/backend/app/agent/system_prompt.py"
PROMPT_NOVA_ARCHIVOS = (PROMPT_NOVA, "nova/backend/app/lib/hechos_del_producto.py")   # hechos se interpola en el prompt
PROMPT_NOVA_DIR = "nova/backend/app/agent/prompt"   # desde nova#1115: el texto vive acá, partido por dominio
PROMPT_NOVA_TEST_TOPES = "nova/backend/tests/test_prompt_por_dominio.py"
PROMPT_NOVA_NETO_MAX, PROMPT_NOVA_TOPE, PROMPT_NOVA_NUCLEO_NETO_MAX = 1024, 250_000, 0
PROMPT_NOVA_MAX_SIN_MEDIR = 12   # pasadas (~1 h) sin poder medir: el PR va a Juan en vez de esperar para siempre
ACTIVO_DESDE = int(os.environ.get("MERGE_DESDE") or 1792171200)   # 2026-10-16 17:20 UTC: solo lo que termina desde que Juan aprobó la política
# 17-nov (plan v3 §2.2, objeción S7): con --dry (o --pr-mono, que lo fuerza) corre aunque exista merge-auto-off o stop-all: no
# escribe ni mergea, y así se prueba sin borrar interruptores con el timer andando. El lock se sigue tomando.
if not DRY and ((ST / "merge-auto-off").exists() or (ST / "stop-all").exists()):
    # 7-nov (B89): las órdenes del operador (--repetir-qa, --qa-de) dicen por qué no corren; la pasada del timer, en silencio
    sys.exit("merge-auto: apagado (state/merge-auto-off o stop-all); la orden no corrió"
             if {"--repetir-qa", "--qa-de", "--conciliar"} & set(sys.argv) else 0)
lockf = open(ST / "merge-auto.lock", "w")
try:
    fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)   # un deploy puede tardar; nunca dos pasadas a la vez
except BlockingIOError:
    sys.exit("merge-auto: hay una pasada en curso; reintentá en unos minutos"   # 7-nov (B89): las órdenes del operador lo dicen
             if {"--repetir-qa", "--qa-de", "--pr-mono", "--simular-merge", "--conciliar"} & set(sys.argv) else 0)
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
_s = importlib.util.spec_from_file_location("kr", str(HOME / ".hermes" / "scripts" / "kiro-runner.py"))
kr = importlib.util.module_from_spec(_s); _s.loader.exec_module(kr)
import release_prod as rp, deploy_ledger, yaml  # noqa: E402
try:   # 17-nov (plan v3 §2.1): la lista común de apps del monorepo. Si falta o falla, todo PR del monorepo va a «humano»
    import apps_mono as am  # noqa: E402
except Exception:
    am = None
fd = kr.fd
EST_F = ST / "merge-auto.json"
NIVELES = ["bajo", "medio", "alto", "critico"]
POL = yaml.safe_load((HOME / "pipeline" / "risk-policy.yml").read_text())
NIVEL_REGLA = {r["nombre"]: r["nivel"] for r in POL["reglas"]}
FINALES = ("en_produccion", "humano", "cerrado", "deploy_fallo", "sin_pr")
MAX_CONFLICTOS = 6   # intentos de actualizar la rama por conflictos con main (aparte de los 2 de CI en rojo)
# 7-nov (B89): «humano» y «cerrado» son finales y nadie los volvía a mirar (24 registros viejos, 8 PRs de Jerry con la issue ya
# cerrada por una persona). rescate() pasa una vez cada RESCATE_CADA_S (o con --rescate); nunca mergea, solo toca PRs de Jerry
# (RAMAS_JERRY) y deja fuera RESCATE_FUERA y los PRs con migración. Con state/rescate-dry solo dice qué haría.
RESCATE_FUERA = REPOS_CRITICOS | {"fun-api"}
RAMAS_JERRY = ("agent/", "hermes/")
# 17-nov (plan v3 §2.3 e, objeción S3): patrón único de migraciones en los 6 lugares. El de antes no veía
# alembic_postgres/versions (super-agents corre `alembic -c alembic.postgres.ini upgrade head` en cada deploy del backend).
MIGRACION_RE = re.compile(r"(^|/)(database/migrations|alembic[^/]*/versions|migrations)/")
# 17-nov (plan v3 §2.3 d y f, §2.5 y §4.2): el monorepo Funnelchat20/Funnelchat. Hasta la etapa 3 (MERGE_MONO_ETAPA) ningún PR
# suyo sale solo: guardia_mono() lo deja en «humano» con un aviso a Juan. La etapa 3 pasa la constante a 3 y entonces sale solo
# un PR de una sola app, no crítico, sin cruce, sin .github/ ni tools/, sin migraciones, con los archivos completos y con
# am.merge_abierto(regla) (state/mono-merge-<app>, sin monorepo-off ni mono-pausa-<app>).
MONO = "Funnelchat20/Funnelchat"
MERGE_MONO_ETAPA = 1
CRITICOS_MONO = ("apps/wapi-go/", "packages/wapi-gateway/", "packages/platform-gate/")   # solo Juan, también en la etapa 3
SENSIBLES_MONO = (".github/", "tools/")   # de la raíz: los workflows de todas las apps y las herramientas del corte
RO_MONO_NOVA = HOME / "repos" / "ro" / "Funnelchat" / "apps" / "nova"   # worktree --detach en origin/main, solo lectura


def es_mono(repo_full):
    """True si `repo_full` (owner/repo) es el monorepo."""
    return (repo_full or "").strip().lower() == MONO.lower()


RESCATE_CADA_S = 82800   # 23 h, como el barrido diario del conserje
RESCATE_DRY_F = ST / "rescate-dry"
# 26-nov (Juan: destrabar la cola de la Torre de Control): conciliar() pone al día los «humano» con PR mergeado o cerrado (también
# del monorepo y de RESCATE_FUERA, que rescate() salta) y los «deploy_fallo» viejos de repos ya cortados. Solo contabilidad: corre
# en la pasada del timer como mucho cada CONCILIAR_CADA_S (marca en _conciliar) o a mano con --conciliar.
CONCILIAR_CADA_S = 1800   # 30 min
CONCILIAR_LOTE = 50   # PRs por consulta GraphQL
CONCILIAR_DEPLOY_S = 14 * 86400   # un deploy_fallo de un repo cortado se da por salido con el monorepo pasados 14 días del merge
CORTE_MONO_TS = int(datetime(2026, 11, 17).timestamp())   # el corte al monorepo: solo lo mergeado antes entró con él
# 7-nov (B89): las tarjetas de vps2/vps3 no dejan gatekeeper/<cid>.json en hermes (aquí se ven «alto»), pero su resultado trae
# «Gatekeeper (sombra): nivel X -> Y». Y autoreparar archiva la tarjeta trabada y la reencola con «la tarjeta anterior (<id>)».
GK_SOMBRA_RE = re.compile(r"Gatekeeper \(sombra\): nivel (\w+) -> (\w+)")
ANTERIOR_RE = re.compile(r"la tarjeta anterior \((t_[0-9a-f]+)\)")


def sh(*a, inp=None, timeout=600):
    try:   # 22-oct: un comando colgado no tumba la pasada entera (ver release_prod.sh)
        r = subprocess.run(list(a), input=inp, capture_output=True, text=True, timeout=timeout, env=kr.ENV)
    except subprocess.TimeoutExpired:
        return 124, f"timeout tras {timeout}s: {' '.join(map(str, a))[:200]}"
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def canal(nombre):
    return json.loads((ST / "discord-channels.json").read_text()).get(nombre)


def avisar(texto, mention=None, donde="listos"):
    if DRY:
        print("   [aviso]", texto[:200]); return
    fd.post(canal(donde), texto, mention=mention)


def qa_en_rojo(cid):
    """Pasos del QA con video que fallaron en la última corrida de la tarjeta (vacío si pasó, si no corrió o si no tenía UI)."""
    try:
        pasos = json.loads((ST / "qa" / cid / "resultado.json").read_text()).get("pasos") or []
    except Exception:
        return []
    return [p.get("nombre") or "?" for p in pasos if not p.get("ok")]


# 21-oct (operador): sin QA pero tocando front no va a Juan sino al segundo revisor (Opus lee el diff de UI). En el backtest de
# 66 salidas desde el 19-oct, 14 se habrían ido a Juan solo por esto; el QA en rojo sí va a Juan.
REVISAR = "revisar: "


def qa_motivos(cids, archivos, rojo=None):
    """21-oct (auditoría de Horacio): qa_en_rojo() devolvía [] sin resultado.json o con 0 pasos, y así salieron #2454 y #2457
    (QA 0/0, 'sin puerto libre') y 10 PR de communities con .tsx marcados 'sin UI'. Lee state/qa/<tid>/estado.json (lo escribe
    el runner en todas las salidas de qa_phase: {estado, apps, pasos, ok}) y si no está, el resultado.json de siempre.
    `cids`: la tarjeta y las que comparten PR (los reintentos por CI no vuelven a correr el QA), la más nueva primero.
    7-nov (B89): con `rojo` (un dict), si el motivo es un rojo deja ahí de qué tarjeta es y sus pasos (qa_rojo_info)."""
    front = [f for f in archivos if FRONT_RE.search(f) and not TEST_RE.search(f)]
    # 7-nov (B89): un QA que no corrió no borra el rojo de una entrega anterior del mismo PR (conversations#2404: el más nuevo
    # no pudo iniciar sesión en vps3 y los dos anteriores estaban en rojo). Se guarda su motivo y se sigue buscando.
    no_corrio, nota = None, " · el QA más nuevo del PR no corrió"
    for c in cids:
        try:
            es = json.loads((ST / "qa" / c / "estado.json").read_text())
        except Exception:
            es = None
        # 7-nov (B89): el QA de las tarjetas de vps2 y vps3 queda en esos VPS y aquí no había nada: 8 PRs de conversations
        # salieron con el QA en rojo. Sin estado.json ni resultado.json en hermes, se lee de la cola central (qa_de_kanban).
        if es is None and not (ST / "qa" / c / "resultado.json").exists():
            es = qa_de_kanban(c)
        if isinstance(es, dict):
            pasos, ok = es.get("pasos"), es.get("ok")
            if isinstance(pasos, list):
                ok, pasos = sum(1 for p in pasos if p.get("ok")), len(pasos)
            pasos, ok = int(pasos or 0), int(ok or 0)
            if es.get("estado") == "fallo" or ok < pasos:
                malos = es.get("malos") or qa_en_rojo(c)
                if rojo is not None:
                    rojo.update(qa_rojo_info(c, es))
                return [f"QA con video en rojo ({ok}/{pasos} pasos)" + (": " + "; ".join(malos)[:300] if malos else "")
                        + qa_clase_rojo(qa_errores(c, es)) + (nota if no_corrio is not None else "")]
            if front and (es.get("estado") in ("no_corrio", "sin_ui") or not pasos):
                m = [f"{REVISAR}QA {es.get('estado') or 'sin estado'} ({pasos} pasos) y el PR toca {len(front)} archivo(s) de front ({front[0]}…)"]
            else:
                m = []
            if es.get("estado") != "sin_ui" and (es.get("estado") == "no_corrio" or not pasos):
                no_corrio = m if no_corrio is None else no_corrio
                continue
            return m if no_corrio is None else no_corrio
        try:
            pasos = json.loads((ST / "qa" / c / "resultado.json").read_text()).get("pasos") or []
        except Exception:
            continue
        malos = qa_en_rojo(c)
        if malos:
            if rojo is not None:
                rojo.update(qa_rojo_info(c, None))
            return [f"QA con video en rojo ({len(pasos) - len(malos)}/{len(pasos)} pasos): " + "; ".join(malos)[:300]
                    + (nota if no_corrio is not None else "")]
        if not pasos:
            no_corrio = ([f"{REVISAR}QA sin pasos (0/0) y el PR toca {len(front)} archivo(s) de front ({front[0]}…)"] if front else []) \
                if no_corrio is None else no_corrio
            continue
        return [] if no_corrio is None else no_corrio
    if no_corrio is not None:
        return no_corrio
    return [f"{REVISAR}QA no corrió y el PR toca {len(front)} archivo(s) de front ({front[0]}…)"] if front else []


# 7-nov (B89): el QA de cada tarjeta también queda en la cola central, esté donde esté el runner: la línea «QA: …» del resultado
# (el QA final de la entrega y la única que dice «sin UI») y el comentario «[kiro-runner] QA con video (…): X/Y pasos OK» con un
# «❌ paso — error» por paso en rojo. Se lee de ~/.hermes/kanban.db en solo lectura, como respaldo.py.
KANBAN_DB = HOME / ".hermes" / "kanban.db"
QA_PASOS_RE = re.compile(r"QA con video \(.*?\): (\d+)/(\d+) pasos OK")
QA_SIN_UI_RE = re.compile(r"^QA: (el cambio no toca ninguna pantalla|nada visible que grabar)")
QA_NO_CORRIO_RE = re.compile(r"^(QA NO CORRIÓ|QA no corrió|QA: )")   # «QA: no se pudo grabar…», «QA: el agente no devolvió…»
QA_B27_RE = re.compile(r"does not provide an export named|Failed to fetch dynamically imported module")
QA_TIMEOUT_RE = re.compile(r"Timeout \d+ ?ms exceeded")
# 7-nov (B89, Juan aprobó el punto 4): un QA en rojo se repite UNA vez antes de dejar el PR para Juan. Mientras se repite, el
# PR espera. Apagado hasta que el operador instale el runner nuevo en los 3 VPS: `touch state/qa-repetir` (--qa-repetir lo
# prende solo para probar, y solo con --dry). Un runner viejo tomaría la tarjeta de repetición como un encargo de programar.
QA_REPETIR = (ST / "qa-repetir").exists() or ("--qa-repetir" in sys.argv and DRY)
QA_REP_K = "_qa_repetido_por_pr"   # en merge-auto.json: {url del PR: {n, tarjeta, de, pedido, cabeza, por, rojo, aserciones}}
QA_REPETIR_MAX = 1   # repeticiones por PR
QA_REPETIR_MAX_S = 6 * 3600   # una repetición que no terminó en 6 h deja de frenar: vale el rojo de antes
QA_REPETIR_EXCLUIDOS = REPOS_CRITICOS | {"fun-api"}   # sin acciones automáticas nuevas
QA_REPETIR_MARCA = "MODO QA-REPETIR"   # la reconoce kiro-runner (qa_repetir_flow)
QA_REPETIDO_RES = "QA repetido (B89)"   # así empieza el resultado de qa_repetir_flow: otro resultado no cuenta como repetición
QA_REP_CORRIENDO = ("todo", "ready", "running")
# qa-record.sh espera qa.lock 30 min como máximo y cada rojo corre 2 veces: más de 2 repeticiones a la vez en un VPS terminan
# en «otro QA ocupa el entorno» (sin resultado). La que no tiene turno espera la pasada siguiente.
QA_REPETIR_A_LA_VEZ = 2


def _kanban(sql, args=()):
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{KANBAN_DB}?mode=ro", uri=True, timeout=60)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()
    except sqlite3.Error as ex:   # el gate falla y el PR espera (main avisa en #infra): nunca se lee como «sin QA»
        raise RuntimeError(f"no pude leer el QA en la cola central: {ex}") from ex


def qa_de_kanban(cid):
    """7-nov (B89): el QA de una tarjeta según la cola central, con la forma de estado.json ({estado, pasos, ok}) más «malos»
    (pasos en rojo) y «errores». None si la tarjeta no tiene QA (no le tocó, o el QA estaba apagado)."""
    fila = _kanban("SELECT result FROM tasks WHERE id = ?", (cid,))
    lineas = [x[4:] for x in ((fila[0][0] if fila else "") or "").splitlines() if x.startswith("QA: ")]
    coms = [b for (b,) in _kanban("SELECT body FROM task_comments WHERE task_id = ? AND author LIKE 'kiro-runner%' AND "
                                  "body LIKE '[kiro-runner] QA%' ORDER BY created_at DESC, id DESC", (cid,))]
    texto = lineas[-1] if lineas else (coms[0][len("[kiro-runner] "):].split("\n", 1)[0] if coms else "")
    m = QA_PASOS_RE.search(texto)
    if m:
        ok, pasos = int(m.group(1)), int(m.group(2))
        com = next((b for b in coms if (mc := QA_PASOS_RE.search(b.split("\n", 1)[0])) and mc.groups() == m.groups()), "")
        fallas = [x[1:].strip().split(" — ", 1) for x in com.splitlines() if x.startswith("❌")]
        return {"estado": "ok" if pasos and ok == pasos else "fallo" if pasos else "no_corrio", "pasos": pasos, "ok": ok,
                "malos": [f[0] for f in fallas], "fuente": "cola", "fallas": [(f[0], f[1] if len(f) > 1 else "") for f in fallas],
                "errores": [f[1] for f in fallas if len(f) > 1] + re.findall(r"^Errores del navegador: (.+)$", com, re.M)}
    if QA_SIN_UI_RE.match(texto):
        return {"estado": "sin_ui", "pasos": 0, "ok": 0, "fuente": "cola"}
    if QA_NO_CORRIO_RE.match(texto):
        return {"estado": "no_corrio", "pasos": 0, "ok": 0, "fuente": "cola", "motivo": texto[:200]}
    return None


def qa_errores(c, es=None):
    """Errores de los pasos en rojo de una tarjeta: de la cola central o del resultado.json local."""
    if (es or {}).get("fuente") == "cola":
        return es.get("errores") or []
    try:
        r = json.loads((ST / "qa" / c / "resultado.json").read_text())
    except Exception:
        return []
    return [str(p.get("error") or "") for p in r.get("pasos") or [] if not p.get("ok")] + [str(x) for x in r.get("errores") or []]


def qa_clase_rojo(errores):
    """7-nov (B89): qué parece el rojo, para Juan (decide si un rojo solo por timeouts va al segundo revisor)."""
    errores = [x for x in errores if x]
    if any(QA_B27_RE.search(x) for x in errores):
        return " [error de carga de módulo: parece del entorno (B27)]"
    if errores and all(QA_TIMEOUT_RE.search(x) for x in errores):
        return " [solo timeouts de Playwright]"
    return ""


def qa_rojo_info(c, es=None):
    """7-nov (B89): de qué tarjeta es un rojo, sus pasos en rojo («nombre — error», de la cola o del resultado.json local) y su
    clase. La repetición le pasa esos pasos al agente del QA para que su guion los vuelva a comprobar."""
    if (es or {}).get("fuente") == "cola":
        fallas = list(es.get("fallas") or [])
    else:
        try:
            r = json.loads((ST / "qa" / c / "resultado.json").read_text())
        except Exception:
            r = {}
        fallas = [(str(p.get("nombre") or "?"), str(p.get("error") or "")) for p in r.get("pasos") or [] if not p.get("ok")]
    una = lambda s: " ".join(str(s).split())   # en una línea: el runner corta el bloque en la primera línea en blanco
    errs = [una(x) for _, x in fallas]
    return {"tarjeta": c, "pasos": [(f"{una(n)} — {x}" if x else una(n))[:300] for (n, _), x in zip(fallas, errs)][:12],
            "clase": qa_clase_rojo(qa_errores(c, es)),
            # algún paso falló por algo que no es un timeout ni B27 (o no se sabe por qué): un verde repetido no alcanza solo
            "aserciones": not errs or any(not x or not (QA_TIMEOUT_RE.search(x) or QA_B27_RE.search(x)) for x in errs)}


def qa_rojo_en(cids):
    """7-nov (B89): el rojo más nuevo entre las tarjetas del PR, aunque después haya un verde (para la orden del operador)."""
    for c in cids:
        rojo = {}
        if qa_motivos([c], [], rojo=rojo) and rojo:
            return rojo
    return {}


def _tareas(ids):
    """{id: (status, completed_at)} de la cola central."""
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return {}
    filas = _kanban(f"SELECT id, status, COALESCE(completed_at, 0) FROM tasks WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))
    return {i: (s, int(c or 0)) for i, s, c in filas}


def qa_de_tarjeta(c):
    try:
        return json.loads((ST / "qa" / c / "estado.json").read_text())
    except Exception:
        return qa_de_kanban(c)


GK_COLA_RE = re.compile(r"^Gatekeeper \(sombra\): nivel (\w+) -> (\w+)", re.M)   # línea del resultado de la tarjeta


def pr_critico(cids, est):
    """7-nov (B89): ¿algún registro del PR es crítico? El Gatekeeper de las tarjetas de vps2/vps3 queda en ese VPS (aquí se
    ven como «alto, sin evaluación»), pero su línea «Gatekeeper (sombra): nivel X -> Y» está en el resultado de la tarjeta.
    Repetir el QA nunca abre un camino nuevo a producción para un crítico (conversations#2404 es crítico en vps3)."""
    if any(((est or {}).get(c) or {}).get("nivel") == "critico" for c in cids):
        return True
    ids = [c for c in dict.fromkeys(cids) if c]
    filas = _kanban(f"SELECT result FROM tasks WHERE id IN ({','.join('?' * len(ids))})", tuple(ids)) if ids else []
    return any(m.group(1) == "critico" or m.group(2) == "bloquear" for (r,) in filas for m in GK_COLA_RE.finditer(r or ""))


def gk_de_la_cola(resultado):
    """7-nov (B89-bis, H1): el Gatekeeper de una tarjeta de vps2/vps3 queda en ese VPS (state/gatekeeper/<tid>.json) y aquí la
    tarjeta se veía «alto, sin evaluación»: 16 PRs críticos o bloqueados en el satélite salieron sin ok_juan por el segundo
    revisor (conversations#2715, #2952; accounts#1461…). Su línea «Gatekeeper (sombra): nivel X -> Y» está en el resultado de la
    tarjeta. Solo SUBE el nivel: con «critico» o «-> bloquear» devuelve un gk crítico; con otro nivel devuelve {} y la tarjeta
    sigue «alto, sin evaluación del Gatekeeper», como hoy (nunca baja a bajo o medio sin las reglas del satélite)."""
    for m in GK_COLA_RE.finditer(resultado or ""):
        if m.group(1) == "critico" or m.group(2) == "bloquear":
            return {"reglas": [{"regla": "Gatekeeper del satélite", "nivel": "critico",
                                "por": f"resultado de la tarjeta: nivel {m.group(1)} -> {m.group(2)}"}],
                    "bloqueos": ["el Gatekeeper del satélite decidió bloquear"] if m.group(2) == "bloquear" else []}
    return {}


def turno_de_repetir(cid):
    """7-nov (B89): ¿puede pedirse ya la repetición del QA de la tarjeta `cid`? Devuelve (respuesta, vps, por qué), con respuesta
    «si», «espera» (el VPS dueño ya tiene QA_REPETIR_A_LA_VEZ repeticiones en curso) o «no». «no» cuando el runner del VPS que
    la tomaría (kiro-runner dueno(), con el mismo título y workspace) arrancó antes de que se instalara el kiro-runner.py de
    hermes, o no hay foto reciente suya en state/flota/<vps>.json (la manda cada VPS cada minuto): un runner viejo la tomaría
    como un encargo de programar (drenar-y-reiniciar.sh puede terminar «sigo SIN reiniciar»)."""
    vps = "?"
    try:
        fila = _kanban("SELECT title, workspace_path FROM tasks WHERE id = ?", (cid,))
        if not fila:
            return "no", vps, f"{cid} no está en la cola"
        vps = kr.dueno({"title": fila[0][0], "workspace_path": fila[0][1], "created_at": time.time()}) or "?"
        d = json.loads((ST / "flota" / f"{vps}.json").read_text())
        visto, seg = int(d.get("recibido") or d.get("ts") or 0), int((d.get("runner") or {}).get("seg") or 0)
        if not seg or time.time() - visto > 900:
            return "no", vps, f"sin foto reciente del runner de {vps} (state/flota)"
        if visto - seg < (HOME / ".hermes" / "scripts" / "kiro-runner.py").stat().st_mtime:
            return "no", vps, f"el runner de {vps} arrancó antes de instalar el kiro-runner.py de hermes (falta reiniciarlo)"
        en_curso = _kanban("SELECT title, workspace_path, created_at FROM tasks WHERE status IN ('todo', 'ready', 'running') AND "
                           "body LIKE ? AND created_at > ?", (QA_REPETIR_MARCA + "%", int(time.time() - QA_REPETIR_MAX_S)))
        n = sum(1 for ti, ws, cr in en_curso if kr.dueno({"title": ti, "workspace_path": ws, "created_at": cr}) == vps)
        if n >= QA_REPETIR_A_LA_VEZ:
            return "espera", vps, f"{vps} ya tiene {n} repeticiones del QA en curso"
        return "si", vps, ""
    except Exception as ex:
        return "no", vps, f"no pude comprobar el runner de {vps} ({type(ex).__name__}: {str(ex)[:100]})"


def qa_motivos_con_repeticion(cids, archivos, est, url):
    """7-nov (B89): qa_motivos() con la repetición del QA. Si hay una repetición pedida para este PR: mientras corre, el PR
    espera; si terminó con resultado (verde o rojo), entra en la línea de tiempo del PR como una entrega más: manda sobre lo
    anterior, y una entrega más nueva (conflicto, CI) manda sobre ella, salvo que su QA no haya corrido. Si no dio resultado
    (no corrió, sin UI, bloqueada, más de 6 h o la terminó algo que no es qa_repetir_flow), vale el QA de antes. Un verde
    repetido después de un rojo con aserciones (no solo timeouts ni B27) pasa por el segundo revisor."""
    rep = ((est or {}).get(QA_REP_K) or {}).get(url) or {}
    tr, nota, extra = rep.get("tarjeta"), "", []
    if tr:
        t = _tareas([tr] + list(cids))
        st_r, fin_r = t.get(tr, ("?", 0))
        espera_s = time.time() - int(rep.get("pedido") or 0)
        if st_r in QA_REP_CORRIENDO and espera_s < QA_REPETIR_MAX_S:
            return [f"{ESPERA}repitiendo el QA con video (tarjeta {tr}, pedida hace {int(espera_s // 60)} min)"]
        res = ((_kanban("SELECT result FROM tasks WHERE id = ?", (tr,)) or [("",)])[0][0] or "") if st_r == "done" else ""
        v = qa_de_tarjeta(tr) if res.startswith(QA_REPETIDO_RES) else None
        if (v or {}).get("estado") in ("ok", "fallo"):
            mas_nuevas = [c for c in cids if t.get(c, ("", 0))[1] > fin_r]
            cids = mas_nuevas + [tr] + [c for c in cids if c not in mas_nuevas]
            rojo = {}
            m = qa_motivos(cids, archivos, rojo=rojo)
            nota = f" · QA repetido una vez (tarjeta {tr})" if rojo.get("tarjeta") == tr else \
                f" · el QA ya se repitió una vez en este PR (tarjeta {tr})"
            if v["estado"] == "ok" and not mas_nuevas and not m and rep.get("aserciones", True):
                extra = [f"{REVISAR}el QA repetido salió en verde (tarjeta {tr}) después de un rojo con aserciones: "
                         f"{str(rep.get('rojo') or '')[:200]}"]
            return [x + nota if x.startswith("QA con video en rojo") else x for x in m] + extra
        if st_r != "done":
            por = st_r
        elif not res.startswith(QA_REPETIDO_RES):
            por = "la terminó algo que no es qa_repetir_flow (¿un runner viejo?)"
        else:
            por = (v or {}).get("estado") or "sin QA"
        nota = f" · la repetición (tarjeta {tr}) no dio resultado: {por}"
    return [m + nota if m.startswith("QA con video en rojo") else m for m in qa_motivos(cids, archivos)]


def pedir_qa_repetido(cid, repo_full, num, j, motivo, clave=None, rojo=None):
    """Tarjeta «MODO QA-REPETIR» en la cola central con el MISMO título, responsable y workspace que la original: la toma el
    runner dueño (reparto.json, es_mia: hermes, vps2 o vps3) en un slot libre y solo vuelve a correr qa_phase sobre la cabeza
    del PR (kiro-runner, qa_repetir_flow). El resultado no lleva la URL del PR: aquí queda como sin_pr. Devuelve el id o None.
    7-nov (B89, revisión): lleva los pasos en rojo del QA anterior (`rojo`, de qa_rojo_info: el guion nuevo tiene que volver a
    comprobarlos) y el análisis previo que tuvo ese QA, y una línea «NO PR»: si la tomara un runner viejo, implement_flow
    trabajaría sin push (y merge-auto no cuenta su resultado: no empieza con QA_REPETIDO_RES)."""
    full = json.loads(subprocess.run(["hermes", "kanban", "show", cid, "--json"], capture_output=True, text=True, env=kr.ENV,
                                     timeout=120).stdout)["task"]
    rama, cabeza = j.get("headRefName") or "", j.get("headRefOid") or ""
    if not re.fullmatch(r"[\w./-]+", rama) or not full.get("workspace_path"):
        return None
    # 7-nov (B89, rev2): un runner viejo despacha estas clases por título (pedido_flow, impact_flow) sin mirar «NO PR» y podría
    # hacer push o borrar la rama del PR: para ellas no se pide repetición y el rojo va a Juan, como antes
    if re.match(r"^\[(impacto|revisar|spec |feedback|reunion|pedido-)", full.get("title") or ""):
        return None
    spec = "\n".join(x for x in (full.get("body") or "").splitlines() if not x.startswith(("PREPARAR:", "MODO ")))
    pasos, analisis = (rojo or {}).get("pasos") or [], ""
    for t_ in dict.fromkeys([(rojo or {}).get("tarjeta") or cid, cid]):   # el análisis que tuvo el QA en rojo, o el de la original
        fila = _kanban("SELECT body FROM task_comments WHERE task_id = ? AND body LIKE '[kiro-runner] análisis previo:%' "
                       "ORDER BY created_at DESC, id DESC LIMIT 1", (t_,))
        if fila:
            analisis = fila[0][0].split("\n", 1)[-1]
            break
    body = (f"{QA_REPETIR_MARCA}\nTARJETA: {cid}\nPR: {repo_full}#{num}\nRAMA: {rama}\nCABEZA: {cabeza}\nNO PR\n\n"
            f"7-nov (B89): merge-auto vio el QA con video en rojo ({motivo[:300]}) y lo repite una vez antes de dejar el PR para "
            "Juan. kiro-runner solo vuelve a correr el QA sobre la cabeza del PR: no programa, no revisa y no publica nada en "
            "GitHub.\n\n"
            + (f"PASOS EN ROJO (QA de la tarjeta {rojo.get('tarjeta')}):\n" + "\n".join(f"- {p}" for p in pasos) + "\n\n" if pasos else "")
            + "LO PEDIDO (de la tarjeta original):\n" + (spec + ("\n\n" + analisis if analisis else ""))[:9000])
    o = subprocess.run(["hermes", "kanban", "create", full["title"], "--assignee", full.get("assignee") or "kiro-coder",
                        "--workspace", f"{full['workspace_kind']}:{full['workspace_path']}", "--body-file", "-",
                        "--idempotency-key", clave or f"qa-repetir-{cid}-{cabeza[:12]}", "--max-runtime", "3h",
                        "--priority", "10", "--json"], input=body, capture_output=True, text=True, env=kr.ENV, timeout=120).stdout
    try:
        jj = json.loads(o[o.find("{"):])
        return jj.get("id") or jj.get("task_id") or (jj.get("task") or {}).get("id")
    except Exception:
        return None


def qa_pedir_repeticion(cid, e, j, est, motivos):
    """7-nov (B89): un QA con video en rojo se repite UNA vez antes de dejar el PR para Juan (B27: 6 de los 9 rojos frenados
    eran la caché de Vite; de 16 rojos revisados, 11 eran solo timeouts de Playwright). Solo si el rojo es lo único que lo
    manda a Juan: con otro motivo duro va igual. Mientras se repite, el PR espera (no sale ni pasa a «humano»). Si no se puede
    pedir, queda como antes: a Juan."""
    rojos = [m for m in motivos if m.startswith("QA con video en rojo")]
    otros = [m for m in motivos if not m.startswith((ESPERA, REVISAR)) and m not in rojos]
    url, repo_full = e.get("pr") or "", e.get("repo") or ""
    rep = ((est or {}).get(QA_REP_K) or {}).get(url) or {}
    if not rojos or otros or est is None or not QA_REPETIR or repo_full.split("/")[-1] in QA_REPETIR_EXCLUIDOS \
            or int(rep.get("n") or 0) >= QA_REPETIR_MAX:
        return motivos
    if not hasattr(kr, "qa_repetir_flow"):   # el runner de hermes todavía no sabe repetir: un runner viejo programaría
        print("   QA repetido: kiro-runner.py no tiene qa_repetir_flow; el rojo va a Juan como antes")
        return motivos
    cids = [cid] + [k for k, v in reversed(list(est.items())) if k != cid and isinstance(v, dict) and v.get("pr") == url]
    if pr_critico(cids, est):
        print("   QA repetido: el PR es crítico según el Gatekeeper; el rojo va a Juan sin repetir")
        return motivos
    turno, vps, por = turno_de_repetir(cid)   # 7-nov (B89, revisión): el runner del VPS dueño tiene que tener el código nuevo
    if turno == "no":
        print(f"   QA repetido: {por}; el rojo va a Juan como antes")
        return motivos
    if turno == "espera":
        return [m for m in motivos if m not in rojos] + [f"{ESPERA}el QA con video en rojo espera turno para repetirse ({por})"]
    rojo = qa_rojo_en(cids)
    if DRY:
        print(f"   repetiría el QA una vez en {vps} antes de dejarlo para Juan: {rojos[0][:200]}")
        return [m for m in motivos if m not in rojos] + [f"{ESPERA}repetiría el QA con video una vez (--dry)"]
    clave = f"qa-repetir-{cid}-{(j.get('headRefOid') or '')[:12]}"
    try:
        nuevo = pedir_qa_repetido(cid, repo_full, url.rsplit("/", 1)[-1], j, rojos[0], clave=clave, rojo=rojo)
    except Exception as ex:
        nuevo = None
        print(f"   QA repetido: no pude crear la tarjeta ({type(ex).__name__}: {str(ex)[:150]}); pudo quedar creada con la "
              f"clave {clave}")
    if not nuevo:
        return motivos
    est.setdefault(QA_REP_K, {})[url] = {"n": int(rep.get("n") or 0) + 1, "tarjeta": nuevo, "de": cid, "pedido": int(time.time()),
                                         "cabeza": j.get("headRefOid") or "", "por": "merge-auto", "rojo": rojos[0][:300],
                                         "aserciones": rojo.get("aserciones", True)}
    e.pop("segunda_ok", None)   # rev2: el verde repetido tras un rojo con aserciones tiene que pasar por el segundo revisor
    EST_F.write_text(json.dumps(est, indent=1))   # que el contador no se pierda si la pasada se corta
    avisar(f"🔁 QA con video en rojo en {url}: lo repito una vez antes de dejarlo para Juan (tarjeta `{nuevo}`). "
           f"{rojos[0][:300]} · {(e.get('titulo') or '')[:80]}", donde="infra")
    return [m for m in motivos if m not in rojos] + [f"{ESPERA}repitiendo el QA con video (tarjeta {nuevo})"]


def repetir_qa_cli(urls):
    """7-nov (B89), acción del operador: `merge-auto.py [--dry] --repetir-qa <url del PR>…` repite el QA de PRs que ya quedaron
    en «humano» (p. ej. los rojos de B27, que nunca se repitieron). Corre con el lock de merge-auto, nunca a la vez que una
    pasada. Un error en un PR no corta los demás.
    7-nov (B89, revisión): vuelve a evaluarse solo un registro que está en «humano» únicamente por el QA en rojo: sin otro
    freno, sin rechazo del segundo revisor (conversations#2716), sin ok_juan (salta el QA: saldría sin esperar), sin el CI o
    los conflictos agotados y que no sea crítico. Ese registro pasa a «nuevo» y la repetición la pide la pasada normal
    (qa_pedir_repeticion) cuando el VPS dueño tenga turno: QA_REPETIR_A_LA_VEZ, sin ráfagas sobre qa.lock. Al terminar decide
    como siempre (verde: el camino de siempre; rojo o sin resultado: «humano» con aviso nuevo). En los demás casos, o si el PR
    ya se repitió una vez, la orden crea la tarjeta ahora (si hay turno): la repetición queda como evidencia y el registro
    sigue en «humano», salvo el reabrible ya repetido, que vuelve a evaluarse esperándola."""
    if not DRY and not (QA_REPETIR and hasattr(kr, "qa_repetir_flow")):
        sys.exit("--repetir-qa: primero el runner nuevo en los 3 VPS (reiniciados) y después `touch ~/pipeline/state/qa-repetir`")
    est = json.loads(EST_F.read_text()) if EST_F.exists() else {}
    pedidas = {}   # --dry: tarjetas que esta orden crearía por VPS (para mostrar el tope)
    for url in urls:
        try:
            _repetir_qa_de(url, est, pedidas)
        except Exception as ex:
            print(f"{url}: falló ({type(ex).__name__}: {str(ex)[:200]}); sigo con los demás")


def _repetir_qa_de(url, est, pedidas):
    regs = [(k, v) for k, v in est.items() if not k.startswith("_") and isinstance(v, dict) and v.get("pr") == url]
    if not regs:
        print(f"{url}: no hay registro en merge-auto.json"); return
    cid, e = regs[-1]
    repo_full, num = e.get("repo") or "", url.rsplit("/", 1)[-1]
    rep = (est.get(QA_REP_K) or {}).get(url) or {}
    if repo_full.split("/")[-1] in QA_REPETIR_EXCLUIDOS | set(REPOS_SOLO_PERSONA):
        print(f"{url}: repo sin acciones automáticas; no lo toco"); return
    if e.get("estado") != "humano":
        print(f"{url}: {cid} está en «{e.get('estado')}», no en «humano»; no lo toco"); return
    if _tareas([cid]).get(cid, ("",))[0] != "done":
        print(f"{url}: la tarjeta {cid} no está «done» en la cola (la pasada no la vería); no lo toco"); return
    if rep.get("tarjeta") and _tareas([rep["tarjeta"]]).get(rep["tarjeta"], ("",))[0] in QA_REP_CORRIENDO:
        print(f"{url}: ya hay una repetición en curso ({rep['tarjeta']})"); return
    rc, o = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "state,headRefName,headRefOid", timeout=60)
    try:
        j = json.loads(o) if rc == 0 else {}
    except Exception:
        j = {}
    if j.get("state") != "OPEN":
        print(f"{url}: el PR no está abierto ({j.get('state') or o.strip()[-120:]}); no lo toco"); return
    gate = e.get("motivos_gate") or []
    motivo = "; ".join(gate)[:300] or "repetición pedida por el operador"
    cids = [k for k, _ in reversed(regs)]
    # por qué el registro NO vuelve a evaluarse (vacío: vuelve); un crítico puede verse «alto» en hermes y saldría por el
    # segundo revisor; con otro freno, el CI agotado o «No pude mergear», reabrir repetiría ese camino sin pasar por el QA
    ci_agotado = int((est.get("_ci_por_pr") or {}).get(url) or 0) >= 2 or \
        int((est.get("_conflictos_por_pr") or {}).get(url) or 0) >= MAX_CONFLICTOS
    porque = ("crítico: es de Juan" if pr_critico(cids, est) else
              "el segundo revisor pidió cambios" if e.get("segunda_rev") and not e.get("segunda_ok") else
              "tiene ok_juan: el QA no lo frena y saldría sin esperar la repetición" if any(v.get("ok_juan") for _, v in regs) else
              "el CI o los conflictos ya agotaron sus intentos" if ci_agotado else
              f"no está en «humano» solo por el QA en rojo ({motivo[:120]})"
              if not gate or any(not m.startswith("QA con video en rojo") for m in gate) else "")
    turno, vps, por = turno_de_repetir(cid)
    rojo = qa_rojo_en(cids)
    ahora_ = bool(porque) or int(rep.get("n") or 0) >= QA_REPETIR_MAX   # la orden crea la tarjeta (si no, la pide la pasada)
    if DRY and ahora_ and turno == "si" and pedidas.get(vps, 0) >= QA_REPETIR_A_LA_VEZ:
        turno, por = "espera", f"con las {pedidas[vps]} de esta orden, {vps} llega al tope de {QA_REPETIR_A_LA_VEZ} a la vez"
    pedidas[vps] = pedidas.get(vps, 0) + (ahora_ and turno == "si")
    hoy = [] if ahora_ else qa_motivos_con_repeticion(cids, [], est, url)   # sin turno ni tarjeta: solo la lectura de hoy
    despues = (f"{cid} sigue en «humano» ({porque}): la repetición queda como evidencia" if porque else
               f"{cid} vuelve a evaluarse y espera la repetición" if ahora_ else
               f"{cid} vuelve a evaluarse; la pasada normal pide la repetición cuando {vps} tenga turno"
               if any(m.startswith("QA con video en rojo") for m in hoy) else
               f"{cid} vuelve a evaluarse; hoy su QA ya no está en rojo ({'; '.join(hoy)[:100] or 'el más nuevo dio verde'}), "
               "así que la pasada no lo repite")
    if DRY:
        print(f"{url}: {'repetiría ahora' if ahora_ else 'reabriría'} el QA de {cid} ({vps}, cabeza "
              f"{(j.get('headRefOid') or '')[:9]}, {len(rojo.get('pasos') or [])} paso(s) en rojo de {rojo.get('tarjeta') or '—'}); "
              f"{despues}" + (f". OJO, hoy no: {por}" if turno == "no" or (ahora_ and turno != "si") else "")
              + f". Freno guardado: {motivo[:140]}")
        return
    if turno == "no" or (ahora_ and turno != "si"):   # runner viejo en el VPS dueño, o sin turno para crearla ya
        print(f"{url}: no la pido: {por}" + ("; repetí la orden cuando termine alguna" if turno == "espera" else "")); return
    nuevo = ""
    if ahora_:
        clave = f"qa-repetir-{cid}-{(j.get('headRefOid') or '')[:12]}-op{int(rep.get('n') or 0) + 1}"
        nuevo = pedir_qa_repetido(cid, repo_full, num, j, motivo, clave=clave, rojo=rojo)
        if not nuevo:
            print(f"{url}: no pude crear la tarjeta o leer su id; si se creó, repetir la orden la reusa (clave {clave})"); return
        est.setdefault(QA_REP_K, {})[url] = {"n": int(rep.get("n") or 0) + 1, "tarjeta": nuevo, "de": cid, "pedido": int(time.time()),
                                             "cabeza": j.get("headRefOid") or "", "por": "operador", "rojo": motivo,
                                             "aserciones": rojo.get("aserciones", True)}
    if not porque:
        e.update(estado="nuevo", aviso_gate=False, motivos_gate_antes=e.get("motivos_gate"), qa_repetir_operador=int(time.time()))
        e.pop("segunda_ok", None)
        e.pop("motivos_gate", None)
    EST_F.write_text(json.dumps(est, indent=1))
    print(f"{url}: " + (f"tarjeta {nuevo} creada en {vps}; " if nuevo else "") + despues)


def qa_de_cli(urls):
    """7-nov (B89): `merge-auto.py --dry --qa-de <url del PR>…` muestra el motivo de QA que da hoy cada PR (local o cola
    central), sin escribir nada. Sirve para verificar la instalación con los PRs que salieron con el QA de vps3 en rojo."""
    est = json.loads(EST_F.read_text()) if EST_F.exists() else {}
    for url in urls:
        cids = [k for k, v in reversed(list(est.items())) if not k.startswith("_") and isinstance(v, dict) and v.get("pr") == url]
        m = qa_motivos_con_repeticion(cids, [], est, url) if cids else ["sin registro en merge-auto.json"]
        print(f"{url} ({', '.join(cids)}): " + ("; ".join(m) or "sin motivo de QA (sale)")[:400])


def nivel_actual(gk):
    """Nivel con la política vigente: las reglas que hoy valen menos (16-oct) bajan; las que cambiaron de nombre conservan."""
    if not gk:
        return "alto", ["sin evaluación del Gatekeeper"]
    lv, motivos = "bajo", []
    for r in gk.get("reglas") or []:
        n = NIVEL_REGLA.get(r["regla"], r["nivel"])
        if NIVELES.index(n) > NIVELES.index(lv):
            lv = n
        if n in ("alto", "critico"):
            motivos.append(f"{r['regla']} ({r.get('por', '')[:80]})")
    if gk.get("bloqueos"):
        return "critico", ["bloqueos: " + "; ".join(gk["bloqueos"])[:200]]
    return lv, motivos


def segunda_revision(repo_full, num, titulo):
    rc, diff = sh("gh", "pr", "diff", num, "-R", repo_full, timeout=120)
    rc2, body = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "body", "--jq", ".body")
    repo = repo_full.split("/")[-1]
    wt = HOME / "repos" / "ro" / repo
    kr.git(wt, "fetch", "-q", "origin")
    # 21-oct (auditoría de Horacio): 37 de 216 merges superaban los 60 k caracteres y el segundo revisor veía solo el
    # principio (#2454: 265 k, ~23 %). Arriba de DIFF_MAX_EMBEBIDO no se embebe: se le da la rama y la lista de archivos, los
    # lee uno por uno con git en el clon de solo lectura y declara LEÍDOS: n/N; si no los leyó todos, queda para Juan.
    leer = []
    if len(diff) > DIFF_MAX_EMBEBIDO:
        rc3, o3 = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "headRefName,files")
        try:
            jj = json.loads(o3) if rc3 == 0 else {}
        except Exception:
            jj = {}
        rama = jj.get("headRefName") or ""
        leer = [f.get("path", "") for f in jj.get("files") or [] if f.get("path") and not NO_LEER_RE.search(f["path"])]
        if not rama or not leer:
            return False, f"[merge-auto] diff de {len(diff)} caracteres y no pude leer la rama o la lista de archivos del PR: queda para Juan"
        kr.git(wt, "fetch", "-q", "origin", f"+refs/heads/{rama}:refs/remotes/origin/{rama}")
        diff_txt = (f"DIFF: NO va embebido porque tiene {len(diff)} caracteres y no cabe entero. Rama del PR: origin/{rama}.\n"
                    f"Lee TODOS estos {len(leer)} archivos (tests, locales y lockfiles quedan fuera), uno por uno, con\n"
                    f"  git diff origin/main...origin/{rama} -- <archivo>\n"
                    "y si hace falta el archivo entero con git show origin/<rama>:<archivo>. No apruebes sin haberlos leído todos.\n"
                    "ARCHIVOS:\n" + "\n".join(leer) + f"\nAntes del VEREDICTO escribe la línea exacta: LEÍDOS: <cuántos leíste>/{len(leer)}")
    else:
        diff_txt = f"DIFF:\n{diff}"
    prompt = f"""Eres el SEGUNDO REVISOR de un PR de riesgo ALTO de Funnelchat: decides si se puede mergear y desplegar a producción
sin una persona. Directorio actual: copia de solo lectura del repo {repo} (compara contra origin/main). Ya pasó tests, la suite completa
y otro revisor. Busca SOLO problemas que rompan producción: datos de otras cuentas, contratos de API que cambian para otros servicios o
la app móvil sin compatibilidad, migraciones peligrosas (borran datos, bloquean tablas grandes), seguridad, pagos. Estilo y detalles
no frenan. Título: {titulo}
DESCRIPCIÓN DEL PR:
{body[:6000]}
{diff_txt}
{kr.REVIEW_FMT}"""
    out = kr.claude_read_only(str(wt), prompt, model="opus")
    ok = bool(re.search(r"VEREDICTO:\s*APROBADO", out))
    if leer:
        m = re.findall(r"LE[IÍ]DOS:\s*(\d+)\s*/\s*(\d+)", out)
        n, tot = (int(m[-1][0]), int(m[-1][1])) if m else (0, len(leer))
        if n != len(leer) or tot != len(leer):
            return False, out[-1300:] + f"\n[merge-auto] lectura incompleta del PR grande: LEÍDOS {n}/{len(leer)}: queda para Juan"
    return ok, out[-1500:]


def deps_listas(cid, est):
    """Si la tarjeta es parte de una spec con dependencias, ¿ya están en producción las partes de las que depende?"""
    # orden explícito puesto por el operador (p. ej. el front después del back): {"despues_de": ["t_..."]}
    antes = [d for d in (est.get(cid) or {}).get("despues_de") or [] if (est.get(d) or {}).get("estado") != "en_produccion"]
    if antes:
        return False, antes
    for k, s in (fd.leer("specs").get("specs") or {}).items():
        cards = s.get("impl_cards") or []
        if cid not in cards:
            continue
        i = cards.index(cid)
        tareas = s.get("tareas") or []
        deps = [cards[j] for j in ((tareas[i].get("depende_de") or []) if i < len(tareas) else []) if j < len(cards)]
        pend = [d for d in deps if (est.get(d) or {}).get("estado") != "en_produccion"]
        return not pend, pend
    return True, []


def ci(repo_full, num):
    # 21-oct (auditoría de Horacio): también labels, comentarios, reviews, body, apertura e issues, para motivos_para_no_salir()
    rc, o = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "statusCheckRollup,headRefOid,state,isDraft,mergeable,files,commits,"
               "labels,comments,reviews,body,createdAt,headRefName,closingIssuesReferences")
    j = json.loads(o) if rc == 0 else {}
    malos, corriendo = [], False
    # 17-oct (conversations#2292): sin ningún check, "verde" dejaba mergear código que el CI nunca probó. Si el PR toca algo
    # más que documentación y no hay checks, espera 20 min al CI y después lo devuelve para actualizar la rama.
    archivos = [f.get("path", "") for f in j.get("files") or []]
    solo_docs = bool(archivos) and all(re.search(r"\.md$|(^|/)docs?/", f) for f in archivos)
    # 17-oct (#2378, frontend-library#147): estos repos NO tienen CI de tests en los PR (conversations solo corre la
    # sincronización con Notion al abrir). Ahí el CI son los gates del VPS, que ya corrieron antes del PR: esperar checks
    # que nunca llegan devolvía el PR para siempre. Lección C11.
    sin_ci = repo_full.split("/")[-1] in REPOS_SIN_CI
    if rc == 0 and not (j.get("statusCheckRollup") or []) and not solo_docs and not sin_ci:
        ult = ((j.get("commits") or [{}])[-1].get("committedDate") or "").replace("Z", "+00:00")
        try:
            edad = time.time() - datetime.fromisoformat(ult).timestamp()
        except Exception:
            edad = 10 ** 9
        if edad < 1200:
            return j, "corriendo", []
        return j, "rojo", ["el CI no corrió sobre el último commit del PR: actualiza la rama con origin/main y súbela para que corra"]
    for c in j.get("statusCheckRollup") or []:
        concl = (c.get("conclusion") or c.get("state") or "").upper()
        if (c.get("status") or "").upper() in ("QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED") or concl in ("PENDING", "EXPECTED"):
            corriendo = True
        elif concl in ("FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"):
            malos.append(c.get("name") or c.get("context") or "?")
    return j, ("rojo" if malos else "corriendo" if corriendo else "verde"), malos


def avisar_pedido(titulo, texto):
    """Tareas de un pedido de #pedidos-fischer ([pedido-N · repo] ...): avisa también en el hilo de quien lo pidió."""
    m = re.match(r"^\[pedido-(\d+)", titulo)
    if not m or DRY:
        return
    p = (fd.leer().get("pedidos") or {}).get(m.group(1)) or {}
    if p.get("thread"):
        fd.post(p["thread"], texto)


REGISTRO_F = ST / "produccion.jsonl"   # todo lo que sale a producción (para el informe: ~/pipeline/informe.py)


def spec_de(cid, specs=None):
    # 7-nov (B89): `specs` ya leído (el rescate lo lee una vez): fd.leer toma el lock de specs, que pedidos-watch retiene mucho
    for k, s in ((specs if specs is not None else fd.leer("specs")).get("specs") or {}).items():
        if cid in (s.get("impl_cards") or []) or cid == s.get("impl_card"):
            return k, s
    return None, None


RETOMAR_AUTORES = {"jerry-funnelchat"}   # agente automático: sus PR reemplazados se cierran (18-oct, Juan)
# 17-nov (cuenta propia, Juan: «que todo salga desde Jerry»): antes YO = "juanmanuelcanchala-ai" fijo (kr no tiene me(), así
# que siempre se usaba YO) y se saltaba TODO PR de esa cuenta. Ahora un PR es de Jerry 2.0 con la regla del runner
# (kr.pr_de_jerry): cuenta del pipeline (jerry-funnelchat, o la de Juan para los viejos) Y rama agent/* o hermes/* (B79). Lo de
# jerry-funnelchat en otras ramas es de Jerry 1.0 (RETOMAR_AUTORES: se cierra al salir el nuestro, como antes) y lo de Juan en
# otras ramas es de una persona (solo comentario; no frena el gate porque su cuenta sigue en BOTS).
JERRY_LOGINS = frozenset({"jerry-funnelchat", "juanmanuelcanchala-ai"})


def pr_de_jerry(p):
    f = getattr(kr, "pr_de_jerry", None)   # copia local por si merge-auto se instala antes que el runner nuevo
    if f:
        return f(p)
    login = str((p.get("author") or {}).get("login") or "").lower()
    return login in JERRY_LOGINS and str(p.get("headRefName") or "").startswith(("agent/", "hermes/"))


def prs_sobre_issues(repo_full, num, issues):
    """Otros PR abiertos del repo que atacan alguna de `issues` (repo#N): [(pr, autor, [N...])]. Solo lee, no publica:
    la usan cerrar_retomados() (después de salir) y el gate (antes de mergear, 21-oct)."""
    repo = repo_full.split("/")[-1]
    ns = {int(x.split("#")[1]) for x in issues if x.split("#")[0] == repo and x.split("#")[1].isdigit()}
    if not ns:
        return []
    rc, o = sh("gh", "pr", "list", "-R", repo_full, "--state", "open", "--limit", "200",
               "--json", "number,author,title,body,headRefName,closingIssuesReferences,updatedAt")
    if rc != 0:
        return []
    res = []
    for p in json.loads(o):
        autor = (p.get("author") or {}).get("login")
        if str(p["number"]) == str(num) or pr_de_jerry(p):
            continue
        refs = {x["number"] for x in p.get("closingIssuesReferences") or []}
        text = f"{p.get('body') or ''} {p.get('title') or ''} {p.get('headRefName') or ''}"
        refs |= {n for n in ns if re.search(rf"(?i)\b(clos|fix|resolv)\w*:?\s+#{n}\b|(^|[/-])(issue|fix|feat)-{n}\b", text)}
        hit = sorted(refs & ns)
        if hit:
            res.append((p, autor, hit))
    return res


def cerrar_retomados(repo_full, num, issues):
    """18-oct (Juan): cuando sale a producción un PR nuestro que resuelve una issue, los otros PR abiertos de esa issue
    quedan reemplazados. Se comenta en todos; se cierran SOLO los de Jerry. Los de personas reciben solo el comentario."""
    if DRY:
        return
    url = f"https://github.com/{repo_full}/pull/{num}"
    for p, autor, hit in prs_sobre_issues(repo_full, num, issues):
        cerrar = autor in RETOMAR_AUTORES
        msg = (f"Hermes retomó {', '.join('#' + str(n) for n in hit)} en {url}, que ya está en producción."
               + (" Cierro este PR porque quedó reemplazado." if cerrar else " Si este PR agrega algo más, avisa; si no, se puede cerrar."))
        kr.publish(["gh", "pr", "comment", str(p["number"]), "-R", repo_full, "--body", msg])
        if cerrar:
            kr.publish(["gh", "pr", "close", str(p["number"]), "-R", repo_full])
        print(f"   {'cerré' if cerrar else 'comenté'} #{p['number']} de @{autor} (reemplazado por {url})")


def es_bot(login):
    return not login or login in BOTS or login.endswith("[bot]") or login.endswith("-bot")


def issues_del_pr(repo_full, j, titulo=""):
    """Issues que el PR resuelve, como repo#N: las que cierra (closingIssuesReferences) y la de la tarjeta [repo#N]."""
    repo = repo_full.split("/")[-1]
    res = [f"{((x.get('repository') or {}).get('name') or repo)}#{x['number']}" for x in j.get("closingIssuesReferences") or [] if x.get("number")]
    m = re.match(r"^\[([\w-]+)#(\d+)\]", titulo or "")
    if m and f"{m.group(1)}#{m.group(2)}" not in res:
        res.append(f"{m.group(1)}#{m.group(2)}")
    return res


def edad_s(j, ahora=None):
    """Segundos desde lo último que cambió el PR para una persona: el último commit o la apertura, lo que sea más nuevo."""
    ts = []
    for x in [((j.get("commits") or [{}])[-1] or {}).get("committedDate"), j.get("createdAt")]:
        try:
            ts.append(datetime.fromisoformat((x or "").replace("Z", "+00:00")).timestamp())
        except Exception:
            pass
    return (ahora or time.time()) - max(ts) if ts else 10 ** 9


def revert_reciente(cids):
    """Avisos de 'revert reciente' del auditor (state/auditor/<tarjeta>-r<ronda>.json, la última ronda que haya)."""
    for c in cids:
        fs = sorted((ST / "auditor").glob(f"{c}-r*.json"), key=lambda f: int(re.sub(r"\D", "", f.stem.rsplit("-r", 1)[-1]) or 0))
        if not fs:
            continue
        try:
            aud = json.loads(fs[-1].read_text())
        except Exception:
            continue
        return [f"{a.get('archivo') or '?'}: {a.get('motivo') or ''}"[:300] for a in (aud.get("bloqueantes") or []) + (aud.get("avisos") or [])
                if re.search(r"(?i)\brevert", a.get("motivo") or "")]
    return []


def deps_externas(body, repo_full, num):
    """'## Depende de' del body: PR o issues (Funnelchat20/<repo>/pull/N, <repo>#N) que tienen que estar MERGED (PR) o
    CLOSED (issue) antes de salir. communities#1681 salió el 17-oct "apagado mientras wapi-gateway no exponga la edición" con
    wapi-gateway#90 OPEN y la dependencia solo en prosa. Devuelve (pendientes, rotas): rotas = PR cerrados sin mergear."""
    sec = re.search(r"(?ims)^#{2,4}\s*Depende de\b[^\n]*\n(.*?)(?=^#{1,4}\s|\Z)", body or "")
    if not sec:
        return [], []
    org, propio = repo_full.split("/")[0], repo_full.split("/")[-1]
    refs = re.findall(r"github\.com/[\w.-]+/([\w.-]+)/(?:pull|issues)/(\d+)", sec.group(1))
    try:   # un "PR#12" o "C#1" en prosa no es un repo: solo cuentan los repos que conocemos (o los que vienen en una URL)
        conocidos = {d.name for d in (HOME / "repos" / "ro").iterdir()} | REPOS_CRITICOS | {"frontend-library"}
    except Exception:
        conocidos = REPOS_CRITICOS | {"frontend-library"}
    refs += [x for x in re.findall(r"(?<![\w/.-])([A-Za-z][\w.-]*)#(\d+)\b", sec.group(1)) if x[0] in conocidos]
    pend, rotas, vistos = [], [], set()
    for repo, n in refs:
        if (repo, n) in vistos or (repo == propio and n == str(num)):
            continue
        vistos.add((repo, n))
        rc, o = sh("gh", "api", f"repos/{org}/{repo}/issues/{n}", "--jq",
                   "{state: .state, pr: (.pull_request != null), merged: .pull_request.merged_at}", timeout=60)
        try:
            d = json.loads(o) if rc == 0 else None
        except Exception:
            d = None
        if not d:
            pend.append(f"{repo}#{n} (no pude consultarlo)")
        elif d.get("pr") and d.get("merged"):
            continue
        elif d.get("pr") and d.get("state") == "closed":
            rotas.append(f"{repo}#{n} (PR cerrado sin mergear)")
        elif d.get("state") != "closed":
            pend.append(f"{repo}#{n} ({'PR' if d.get('pr') else 'issue'} abierto)")
    return pend, rotas


def _bytes_sin_comentarios(src):
    """Bytes de un .py sin las líneas que son solo un comentario. Con tokenize, no con startswith('#'): el texto del prompt
    tiene 55 títulos «## …» que son prompt. Si el archivo no tokeniza, cuenta todo (falla hacia el lado de Juan)."""
    if not src:
        return 0
    lineas = src.splitlines(keepends=True)
    try:
        com = {t.start[0] for t in tokenize.generate_tokens(io.StringIO(src).readline)
               if t.type == tokenize.COMMENT and t.line.lstrip().startswith("#")}
    except Exception:
        return len(src.encode())
    return sum(len(ln.encode()) for i, ln in enumerate(lineas, 1) if i not in com)


def archivos_prompt_nova(wt, rev):
    """Los archivos que forman el prompt en `rev`: la fachada, hechos y, desde nova#1115, los .py de PROMPT_NOVA_DIR.
    17-nov (plan v3 §2.5): `wt` puede ser la carpeta de nova dentro del monorepo (~/repos/ro/Funnelchat/apps/nova): ls-tree sin
    --full-name toma la ruta desde la carpeta actual y devuelve nombres relativos a ella (probado en tests/)."""
    rc, ls = kr.git(wt, "ls-tree", "--name-only", rev, PROMPT_NOVA_DIR + "/")
    carpeta = sorted(x.strip() for x in ls.splitlines() if x.strip().endswith(".py")) if rc == 0 else []
    return list(PROMPT_NOVA_ARCHIVOS) + carpeta


def _bytes_del_nucleo(src):
    """Bytes del texto de los Fragmento(orden, dominios, texto) de un módulo de prompt/ que viajan con «nucleo» (en todos los
    turnos), leídos sin ejecutar el código del PR: el texto suele ser el nombre de una constante del módulo y se cuenta el largo
    de su valor en el fuente. Es una medida para comparar base contra head, no el largo exacto de armar([]). Si no parsea,
    None (y el PR va por el camino de «no pude medir»)."""
    try:
        arbol = ast.parse(src)
    except Exception:
        return None
    consts = {}
    for nodo in arbol.body:
        destino = nodo.targets[0] if isinstance(nodo, ast.Assign) and len(nodo.targets) == 1 else \
            nodo.target if isinstance(nodo, ast.AnnAssign) and nodo.value is not None else None
        if isinstance(destino, ast.Name):
            consts[destino.id] = len((ast.get_source_segment(src, nodo.value) or "").encode())
    total = 0
    for nodo in ast.walk(arbol):
        if not (isinstance(nodo, ast.Call) and getattr(nodo.func, "id", getattr(nodo.func, "attr", "")) == "Fragmento"):
            continue
        args = list(nodo.args) + [k.value for k in nodo.keywords]
        kw = {k.arg: k.value for k in nodo.keywords}
        dominios = kw.get("dominios", nodo.args[1] if len(nodo.args) > 1 else None)
        texto = kw.get("texto", nodo.args[2] if len(nodo.args) > 2 else None)
        if dominios is None or texto is None or not args:
            continue
        nombres = {getattr(x, "value", None) for x in ast.walk(dominios) if isinstance(x, ast.Constant)} | \
                  {x.id for x in ast.walk(dominios) if isinstance(x, ast.Name)}
        if not nombres & {"nucleo", "NUCLEO"}:
            continue
        total += consts[texto.id] if isinstance(texto, ast.Name) and texto.id in consts else \
            len((ast.get_source_segment(src, texto) or "").encode())
    return total


def medir_prompt_nova(wt, rev):
    """(total, núcleo) en bytes en `rev`, o None si no hay ni system_prompt.py ni PROMPT_NOVA_DIR (otra ruta = no se mide).
    total: fachada + hechos + prompt/*.py sin las líneas de comentario. núcleo: el texto de los fragmentos que viajan en todos
    los turnos (ver _bytes_del_nucleo; un fragmento con dominios de guía puede vivir en nucleo.py y no cuenta). Antes de
    nova#1115 no hay carpeta: se mide como siempre (fachada + hechos) y el núcleo da 0."""
    total, nucleo, alguno = 0, 0, False
    for a in archivos_prompt_nova(wt, rev):
        # 17-nov (plan v3 §2.5): `rev:./ruta` es relativa a la carpeta actual (en la raíz de un repo viejo da lo mismo que antes)
        rc, src = kr.git(wt, "show", f"{rev}:./{a}")
        if rc != 0:
            continue   # hechos_del_producto.py no existía antes del 20-oct; la fachada podría desaparecer algún día
        alguno = alguno or a == PROMPT_NOVA or a.startswith(PROMPT_NOVA_DIR + "/")
        total += _bytes_sin_comentarios(src)
        if a.startswith(PROMPT_NOVA_DIR + "/"):
            n = _bytes_del_nucleo(src)
            if n is None:
                return None
            nucleo += n
    return (total, nucleo) if alguno else None


def tam_prompt_nova(wt, rev):
    """Bytes sin comentarios de todo el prompt en `rev` (ver medir_prompt_nova), o None si no se puede medir."""
    m = medir_prompt_nova(wt, rev)
    return m[0] if m else None


def ok_prompt_nova(url):
    """Solo Juan deja crecer el prompt: "prompt_nova": true en la entrada del PR en state/ok-juan-prs.json."""
    try:
        return bool(((json.loads((ST / "ok-juan-prs.json").read_text()).get("prs") or {}).get(url) or {}).get("prompt_nova"))
    except Exception:
        return False


def presupuesto_prompt_nova(e, j, num, wt=None):
    """Motivo para no salir si el PR de nova se pasa del presupuesto del prompt (ver PROMPT_NOVA_TOPE), o None. Mide en el clon
    de solo lectura el head que se va a mergear (el headRefOid de `j`, el mismo de --match-head-commit) contra su merge-base con
    main, como lo ve GitHub. Si no puede medir, espera; después de PROMPT_NOVA_MAX_SIN_MEDIR pasadas, va a Juan.
    17-nov (plan v3 §2.5, objeción S10): `wt` es la carpeta donde se mide; por defecto ~/repos/ro/nova (como siempre). Con
    RO_MONO_NOVA (~/repos/ro/Funnelchat/apps/nova) el `origin` es el monorepo, así que el fetch trae el PR del monorepo, y
    `diff -- <rutas>` desde esa carpeta toma las rutas relativas a ella."""
    try:
        cfg = json.loads((ST / "presupuesto-prompt-nova.json").read_text())
    except Exception:
        cfg = {}
    neto_max, tope = int(cfg.get("neto_max", PROMPT_NOVA_NETO_MAX)), int(cfg.get("tope", PROMPT_NOVA_TOPE))
    nucleo_max = int(cfg.get("nucleo_neto_max", PROMPT_NOVA_NUCLEO_NETO_MAX))
    wt = Path(wt) if wt else HOME / "repos" / "ro" / "nova"
    ref = f"refs/merge-auto/pr-{num}"   # fuera de refs/remotes: un fetch --prune no la borra
    # sh() con timeout (kr.git no tiene): un fetch colgado no traba la pasada; si vence, sh() da 124 y cuenta como no medido
    rc, _ = sh("git", "-C", str(wt), "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main",
               f"+refs/pull/{num}/head:{ref}", timeout=180)
    rc_h, head = kr.git(wt, "rev-parse", "-q", "--verify", ref)
    rc_b, mb = kr.git(wt, "merge-base", "origin/main", ref)
    medida = None
    if rc == 0 and rc_h == 0 and rc_b == 0 and head.strip() == (j.get("headRefOid") or head.strip()):
        m_mb, m_head, m_main = (medir_prompt_nova(wt, x) for x in (mb.strip(), ref, "origin/main"))
        rc_d, d = kr.git(wt, "diff", "-U0", f"{mb.strip()}..{ref}", "--", PROMPT_NOVA, PROMPT_NOVA_DIR)
        rc_t, dt = kr.git(wt, "diff", "-U0", f"{mb.strip()}..{ref}", "--", PROMPT_NOVA_TEST_TOPES)
        if None not in (m_mb, m_head, m_main) and rc_d == 0 and rc_t == 0:
            # imports nuevos de app.* que meterían texto sin pasar por esta medida (los de la propia carpeta, hechos y config
            # sí se miden o no son texto)
            imports = [ln[1:].strip() for ln in d.splitlines()
                       if re.match(r"\+\s*(from\s+app\.(?!config\b|agent\.prompt\b|lib\.hechos_del_producto\b)\S+\s+import"
                                   r"|import\s+app\.(?!agent\.prompt\b))", ln)]
            topes = [ln[1:].strip() for ln in dt.splitlines() if re.match(r"[+-](?![+-]).*\bTOPE", ln)]
            medida = (m_head[0] - m_mb[0], m_main[0], imports,
                      # núcleo: solo cuenta si la base ya tenía la carpeta (un PR viejo puesto al día no «crea» el núcleo)
                      m_head[1] - m_mb[1] if m_mb[1] else 0, topes)
    if medida is None:
        e["prompt_sin_medir"] = int(e.get("prompt_sin_medir") or 0) + 1
        if e["prompt_sin_medir"] >= PROMPT_NOVA_MAX_SIN_MEDIR:
            return (f"no pude medir el prompt de Nova en el PR #{num} en {e['prompt_sin_medir']} pasadas (fetch, head distinto "
                    "del de GitHub o el prompt en otra ruta): revisalo a mano")
        return f"{ESPERA}no pude medir el prompt de Nova en el PR #{num} ({e['prompt_sin_medir']}/{PROMPT_NOVA_MAX_SIN_MEDIR})"
    e.pop("prompt_sin_medir", None)
    neto, t_main, imports, neto_nucleo, topes = medida
    e["prompt_nova"] = {"neto": neto, "main": t_main, "nucleo": neto_nucleo}
    if topes:   # el test del repo es el otro freno: subirle el tope en el mismo PR lo apaga
        return (f"el PR cambia los topes del prompt en test_prompt_por_dominio.py ({'; '.join(topes)[:150]}): subir un tope "
                "es decisión de Juan")
    if imports:   # texto que entraría al prompt desde otro módulo, sin pasar por esta medida
        return f"el prompt de Nova importa algo nuevo ({'; '.join(imports)[:150]}): puede crecer por otro archivo"
    if neto_nucleo > nucleo_max:
        return (f"el núcleo del prompt de Nova (los fragmentos con dominio «nucleo», van en TODOS los turnos) crece {neto_nucleo} B sin comentarios: "
                "lo nuevo va en la guía de su dominio salvo una barrera de seguridad o un formato que parsea el cliente")
    if neto > neto_max:
        return (f"el prompt de Nova crece {neto} B netos (fachada, hechos y prompt/ sin comentarios; máximo "
                f"{neto_max} B por PR): ¿no iba en la tool, en su descripción o en el corpus de soporte?")
    if neto > 0 and t_main + neto > tope:
        return (f"el prompt de Nova crece {neto} B y ya pesa {t_main} B sin comentarios, sobre el tope de {tope} B: solo salen "
                "solos los PR que no lo hacen crecer")
    return None


def motivos_para_no_salir(cid, e, j, gk, body, est=None, nivel=None, ahora=None):
    """21-oct (auditoría de Horacio): el gate único de merge. Junta en un solo lugar todo lo que impide que el PR salga solo;
    lista vacía = puede seguir (segundo revisor si es alto, CI, deps de la spec). Los motivos que empiezan con ESPERA son
    pasajeros (espera mínima, dependencias abiertas): no van a Juan, se vuelven a mirar en la pasada siguiente. El resto deja
    el PR en 'humano'. FRENO_QA y ok_juan como antes: el QA solo frena con el freno prendido, y ok_juan (Juan ya miró el PR)
    se salta QA, PR de persona, revert, espera y requiere-revision, pero no wip/no-mergear/no-automerge ni las dependencias.
    `gk` queda en la firma para las reglas del Gatekeeper que se sumen (gk['f2p'], gk['ui_contradice'] los escribe el runner)."""
    repo_full, url = e.get("repo") or "", e.get("pr") or ""
    repo, num = repo_full.split("/")[-1], url.rsplit("/", 1)[-1]
    nivel, ok_juan, motivos = nivel or e.get("nivel") or "alto", bool(e.get("ok_juan")), []
    cids = [cid] + [k for k, v in reversed(list((est or {}).items())) if k != cid and isinstance(v, dict) and v.get("pr") == url]
    archivos = [f.get("path", "") for f in j.get("files") or []]
    # 1. QA en rojo, o ausente / 0 pasos / no corrió cuando el PR toca front (#2417 2/7, #2411 0/5, #2454 y #2457 0/0)
    if FRENO_QA and not ok_juan:
        motivos += qa_motivos_con_repeticion(cids, archivos, est, url)   # 7-nov (B89): lee también la cola central
    for k in ("f2p", "ui_contradice"):
        if FRENO_QA and not ok_juan and (gk or {}).get(k) and (gk or {}).get(k) not in ("ok", "no_aplica"):
            motivos.append(f"Gatekeeper: {k}={gk[k]}")
    issues = issues_del_pr(repo_full, j, e.get("titulo") or "")
    # 2. PR abierto de una PERSONA sobre la misma issue (accounts#1180 cerró #789 con el #795 de dev-cristian abierto)
    if not ok_juan:
        for p, autor, hit in prs_sobre_issues(repo_full, num, issues):
            # 21-oct (operador): un PR de persona quieto hace más de 7 días se retoma (github-watch RETOMAR_QUIETO_H, decisión
            # de Juan del 18-oct): frenaba los 6 retomados del backtest (#1680, #1196, #1476, #2053, #1894, #2217)
            if autor not in RETOMAR_AUTORES and not es_bot(autor) and (not p.get("updatedAt") or edad_s({"createdAt": p["updatedAt"]}, ahora) < 7 * 86400):
                motivos.append(f"PR #{p['number']} de @{autor} sigue abierto para {', '.join('#' + str(n) for n in hit)}: "
                               "confirmar con el autor antes de cerrar")
    # 3. marcas humanas: etiquetas del PR o de la issue, comentarios y reviews de personas
    marcas = {x.get("name") for x in j.get("labels") or []}
    for it in issues:
        r_, n_ = it.split("#")
        rc, o = sh("gh", "issue", "view", n_, "-R", f"{repo_full.split('/')[0]}/{r_}", "--json", "labels", "--jq", "[.labels[].name]", timeout=60)
        try:
            marcas |= set(json.loads(o)) if rc == 0 else set()
        except Exception:
            pass
    for mk in sorted(marcas & MARCAS_HUMANAS):
        if mk in MARCAS_FUERTES or not ok_juan:
            motivos.append(f"etiqueta {mk}")
    if not ok_juan:
        corte = corte_cuenta()   # 17-nov (revisión del cambio de cuenta): la cuenta de Juan, como persona (es_persona_en_pr)
        ultima = {}   # la última review de cada persona manda: si pidió cambios y después aprobó, no frena
        for c in j.get("reviews") or []:
            if c.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED") and es_persona_en_pr(c, corte):
                ultima[(c.get("author") or {}).get("login") or ""] = c.get("state")
        motivos += [f"@{a} pidió cambios en una review" for a, st in ultima.items() if st == "CHANGES_REQUESTED"]
        for c in (j.get("comments") or []) + (j.get("reviews") or []):
            autor = (c.get("author") or {}).get("login") or ""
            if not es_persona_en_pr(c, corte):
                continue
            if FRENO_COMENTARIO_RE.search(c.get("body") or ""):
                motivos.append(f"@{autor} comentó: «{(c.get('body') or '').strip()[:120]}»")
    # 4. aviso de revert reciente del auditor (communities#1699 volvió a tocar lo que #1627 había revertido)
    if not ok_juan:
        motivos += ["revert reciente: " + x for x in revert_reciente(cids)]
    # 5. dependencias de otros repos ('## Depende de'): abiertas -> espera; PR cerrado sin mergear -> Juan
    pend, rotas = deps_externas(body or j.get("body") or "", repo_full, num)
    motivos += [f"depende de {x}" for x in rotas] + [f"{ESPERA}depende de {x}" for x in pend]
    # 7. (4-nov) presupuesto del prompt de Nova: crecer el prompt de cada turno lo decide Juan. El ok_juan general NO lo salta
    # (lo pone también el operador por delegación: 78 registros de nova con ok_juan del operador al 4-nov); hace falta
    # "prompt_nova": true en ok-juan-prs.json.
    # 17-nov (plan v3 §2.5): en el monorepo el freno vale para la app nova (repo «Funnelchat», regla que dejó guardia_mono en
    # e["mono_regla"]) y se mide en RO_MONO_NOVA. Un PR del monorepo sin regla conocida no sale (segunda guardia; en la
    # etapa 1 ningún PR del monorepo llega acá).
    regla_mono = e.get("mono_regla") if es_mono(repo_full) else None
    if es_mono(repo_full) and not regla_mono:
        motivos.append("monorepo: no sé de qué app es el PR (guardia_mono no lo dejó pasar): lo revisa Juan")
    if (repo == "nova" or regla_mono == "nova") and not ok_prompt_nova(url):
        m = presupuesto_prompt_nova(e, j, num, wt=RO_MONO_NOVA if regla_mono else None)
        if m:
            motivos.append(m)
    # 6. espera mínima: que una persona alcance a ver el PR (#2417 se abrió 08:38:27 y se mergeó 08:39:17)
    minimo = ESPERA_MIN_S.get(nivel, 600)
    if not ok_juan and edad_s(j, ahora) < minimo:
        motivos.append(f"{ESPERA}{int(minimo - edad_s(j, ahora)) // 60 + 1} min más de espera mínima ({nivel}: {minimo // 60} min desde el último commit)")
    # 7-nov (B89): si lo único que lo manda a Juan es el QA en rojo, se repite una vez y mientras tanto el PR espera
    if FRENO_QA and not ok_juan:
        motivos = qa_pedir_repeticion(cid, e, j, est, motivos)
    return motivos


def huecos_del_body(body):
    """Frases del PR que declaran algo que queda sin resolver (fuera de alcance, caso que queda, limitación...)."""
    res = []
    for ln in (body or "").splitlines():
        t = re.sub(r"^\s*(?:[-*>]|\d+\.)\s*", "", ln).strip()
        if len(t) < 25 or t.startswith("#") or not HUECO_RE.search(t):
            continue
        res.append(t[:500])
    return res


def crear_huecos(repo_full, num, huecos):
    """21-oct (auditoría de Horacio): cada hueco declarado pasa a una issue de seguimiento (conversations#2427 declaró dos
    y no quedó ninguna). Solo con state/crear-huecos (apagado por defecto); con --dry imprime lo que crearía. No duplica: busca
    primero la clave del hueco y la frase en las issues del repo."""
    url = f"https://github.com/{repo_full}/pull/{num}"
    hechos = []
    for h in huecos:
        clave = "hueco-" + hashlib.sha1(f"{url} {h}".encode()).hexdigest()[:10]
        titulo = f"Seguimiento de #{num}: " + re.sub(r"[`*_]", "", h)[:90]
        cuerpo = (f"Hueco que el PR {url} declaró al salir a producción y que no resolvió:\n\n> {h}\n\n"
                  f"Lo abrió merge-auto (Fischer) para que no quede solo en la descripción del PR. Ref. {clave}")
        if DRY or not CREAR_HUECOS_F.exists():
            if DRY:
                print(f"   [dry] crearía issue en {repo_full}: {titulo}")
            hechos.append({"hueco": h[:200], "issue": None})
            continue
        frase = re.sub(r"[\"`*_:]", " ", h)[:60].strip()
        rc, o = sh("gh", "issue", "list", "-R", repo_full, "--state", "all", "--search", f"\"{clave}\" OR \"{frase}\" in:title,body",
                   "--json", "url", "--jq", "[.[].url]", timeout=60)
        try:
            ya = json.loads(o) if rc == 0 else None
        except Exception:
            ya = None
        if ya is None or ya:
            hechos.append({"hueco": h[:200], "issue": (ya or [None])[0]}); continue   # ya existe, o no pude buscar: no crea a ciegas
        rc, o = kr.publish(["gh", "issue", "create", "-R", repo_full, "--title", titulo, "--body", cuerpo, "--label", "seguimiento-fischer"])
        if rc != 0 and re.search(r"(?i)label", o):
            rc, o = kr.publish(["gh", "issue", "create", "-R", repo_full, "--title", titulo, "--body", cuerpo])
        m = re.search(r"https://github\.com/\S+/issues/\d+", o or "")
        hechos.append({"hueco": h[:200], "issue": m.group(0) if rc == 0 and m else None})
    return hechos


def registrar(cid, ti, url, repo_full, nivel, deploy, bien, est, ts=None, rescate=False, specs=None):
    """Anota la salida a producción; si con esta quedan todas las partes de una spec en producción, anota el REQ como finalizado.
    7-nov (B89): el rescate pasa `ts` (la hora real del merge, para que el informe lo cuente en su día y verificar-prod no
    lo tome por nuevo), `specs` (leído una vez) y rescate=True: no comenta ni cierra otros PRs, no crea issues de huecos y no
    anota req_finalizado (un merge viejo saldría hoy como «✅ Requerimiento terminado» en #listos)."""
    num = url.rsplit("/", 1)[-1]
    rc, o = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "closingIssuesReferences,mergeCommit,additions,deletions,changedFiles,body")
    j = json.loads(o) if rc == 0 else {}
    cerrados = [f"{repo_full.split('/')[-1]}#{i['number']}" for i in j.get("closingIssuesReferences") or []]
    k, s = spec_de(cid, specs)
    m = re.match(r"^\[([\w-]+)#(\d+)\]", ti)
    # 21-oct (auditoría de Horacio): la clave de una issue es "repo#N" (sin ':') y el tipo quedaba "conversations#2066"
    tipo = ("issue" if re.fullmatch(r"[\w-]+#\d+", k or "") else (k.split(":", 1)[0] if k else None)) or (
        "issue" if m else "pedido" if ti.startswith("[pedido-") else "otro")
    if m and f"{m.group(1)}#{m.group(2)}" not in cerrados:
        cerrados.append(f"{m.group(1)}#{m.group(2)}")
    ts = int(ts or time.time())
    ev = {"ts": ts, "fecha": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)), "evento": "produccion" if bien else "deploy_fallo",
          "tarjeta": cid, "titulo": ti[:160], "repo": repo_full.split("/")[-1], "pr": url, "tipo": tipo, "spec": k,
          "issues": cerrados, "nivel": nivel, "deploy": deploy[:300], "lineas": (j.get("additions") or 0) + (j.get("deletions") or 0),
          "archivos": j.get("changedFiles"), "commit": ((j.get("mergeCommit") or {}).get("oid") or "")[:12]}
    if rescate:
        ev["rescate"] = True
    huecos = huecos_del_body(j.get("body")) if bien else []
    if huecos:
        ev["huecos"] = [h[:200] for h in huecos]
    with REGISTRO_F.open("a") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    if bien and not rescate:
        try:
            cerrar_retomados(repo_full, num, cerrados)
        except Exception as e:
            print("cerrar_retomados falló:", str(e)[:200])
    if huecos and not rescate:
        try:
            creadas = [h["issue"] for h in crear_huecos(repo_full, num, huecos) if h.get("issue")]
            if creadas:
                avisar(f"📌 {len(creadas)} hueco(s) declarado(s) en {url} tienen issue de seguimiento: " + " ".join(creadas)[:400], donde="infra")
        except Exception as e:
            print("crear_huecos falló:", str(e)[:200])
    # 21-oct: req_finalizado solo para specs de verdad; una issue suelta (repo#N) no es un requerimiento terminado (#2066
    # salió "✅ terminado" con 26 de sus 27 casillas abiertas)
    if bien and k and s and SPEC_PREFIJOS_RE.match(k) and not rescate:
        cards = s.get("impl_cards") or ([s["impl_card"]] if s.get("impl_card") else [])
        if cards and all((est.get(c) or {}).get("estado") == "en_produccion" or c == cid for c in cards):
            with REGISTRO_F.open("a") as fh:
                fh.write(json.dumps({"ts": int(time.time()), "fecha": time.strftime("%Y-%m-%d %H:%M"), "evento": "req_finalizado",
                                     "spec": k, "titulo": (s.get("title") or "")[:160], "tipo": k.split(":", 1)[0],
                                     "partes": len(cards), "prs": [(est.get(c) or {}).get("pr") for c in cards]}, ensure_ascii=False) + "\n")
            avisar(f"✅ **Requerimiento terminado y en producción**: {(s.get('title') or k)[:120]} ({len(cards)} parte(s)).")


def reintentar_deploy(r, max_min=40):
    """Un deploy que falló se reintenta UNA vez (solo los jobs fallidos): muchas fallas son del runner de GitHub y no del cambio
    (16-oct: el build de chat se quedó sin memoria, exit 134; el reintento salió bien)."""
    m = re.search(r"https://github\.com/(\S+?/\S+?)/actions/runs/(\d+)", r)
    if not m or DRY:
        return None
    repo_full, rid = m.group(1), m.group(2)
    rc, o = kr.publish(["gh", "run", "rerun", rid, "-R", repo_full, "--failed"])
    if rc != 0:
        return f"no pude reintentar: {o.strip()[-150:]}"
    fin = time.time() + max_min * 60
    time.sleep(30)
    while time.time() < fin:
        rc, o = sh("gh", "run", "view", rid, "-R", repo_full, "--json", "status,conclusion")
        try:
            j = json.loads(o)
        except Exception:
            j = {}
        if j.get("status") == "completed":
            return f"{j.get('conclusion')} → {'success' if j.get('conclusion') == 'success' else 'failure'} https://github.com/{repo_full}/actions/runs/{rid}"
        time.sleep(45)
    return "el reintento no terminó → timeout"


# 17-oct, communities#1681: dos devoluciones terminaron "sin regresiones" y sin un solo commit, porque la suite local (en
# grupos) no reproducía lo que falla en CI (suite entera en un proceso, sqlite en memoria) y la rama quedó 19 commits atrás.
CI_COMO_REPRODUCIR = """

ANTES DE TOCAR NADA
1. Trae primero lo que ya está en la rama remota del PR (git fetch origin && git merge origin/<esta-rama>): si no, el push se
   rechaza (non-fast-forward, nova#692). Después actualiza con origin/main (git merge origin/main) y resuelve los conflictos:
   CI prueba el PR mezclado con main, y si hay conflicto ni siquiera corre.
2. Reproduce la falla COMO CI: mismo comando que el workflow (.github/workflows/*.yml del repo) y la config de phpunit.xml /
   vitest del repo, en UN solo proceso (sin grupos ni paralelo). Si pasa suelto, corre el directorio entero de esos tests en un
   solo proceso: las fallas que dependen del orden o de caches (p. ej. "Expected at most N queries") solo salen así. Para los
   de consultas, lista las consultas con DB::listen y encuentra la que sobra.
3. Terminar sin commits nuevos NO arregla el CI: esta tarjeta solo cuenta si el CI del PR queda en verde. Si concluyes que el
   test está mal planteado, corrígelo con la razón en el commit y en el PR. Si no puedes, responde BLOQUEO: con la evidencia.
"""


def fallas_heredadas_de_main(repo_full, num):
    """B50 (29-oct): el CI de un PR puede estar en rojo por jobs que ya fallan en main (en accounts, los dos jobs de la
    «Instagram CI» fallan igual en PRs de Jerry y de personas). devolver_por_ci creaba una tarjeta por PR y cada una intentaba
    arreglar main en su rama. Si state/main-rojo/<repo>.txt lista esos jobs (un nombre de check, o parte de él, por línea) y
    TODOS los checks en rojo del PR están en la lista, devuelve sus nombres y no se crea tarjeta. Un check en rojo fuera de la
    lista cuenta como rojo de verdad. Se borra la línea cuando main vuelve a verde."""
    f = ST / "main-rojo" / (repo_full.split("/")[-1] + ".txt")
    try:
        pats = [p.strip() for p in f.read_text().splitlines() if p.strip() and not p.startswith("#")]
    except OSError:
        return []
    if not pats:
        return []
    rc, o = sh("gh", "pr", "checks", num, "-R", repo_full, "--json", "name,state")
    try:
        rojos = [c["name"] for c in json.loads(o) if c.get("state") == "FAILURE"]
    except Exception:
        return []
    if not rojos or not all(any(p in n for p in pats) for n in rojos):
        return []
    return sorted(set(rojos))


def devolver_por_ci(t, repo_full, num, malos):
    """CI en rojo: una tarjeta nueva con el mismo encargo, para arreglarlo en la MISMA rama y el MISMO PR, con los tests que fallan."""
    rc, o = sh("gh", "pr", "checks", num, "-R", repo_full, "--json", "name,state,link")
    try:
        links = [c["link"] for c in json.loads(o) if c.get("state") == "FAILURE"]
    except Exception:
        links = []
    detalle = ""
    for ln in links[:2]:
        m = re.search(r"/runs/(\d+)", ln)
        if not m:
            continue
        rc, log = sh("gh", "run", "view", m.group(1), "-R", repo_full, "--log-failed", timeout=180)
        lineas = log.splitlines()
        # solo fallas reales: "FAILED  Tests\\..." (PHPUnit/Pest), "  ⨯ ", "FAIL " de vitest, aserciones y excepciones
        idx = [i for i, l in enumerate(lineas) if re.search(r"FAILED\s+Tests\\|\s⨯\s|\sFAIL\s+\S+\.(test|spec)\.|Failed asserting|Expected at most|Error: ", l)][:10]
        for i in idx:
            detalle += "\n".join(re.sub(r"^.*?Z ", "", x) for x in lineas[i:i + 6]) + "\n...\n"
    full = json.loads(subprocess.run(["hermes", "kanban", "show", t["id"], "--json"], capture_output=True, text=True, env=kr.ENV).stdout)["task"]
    body = (full.get("body") or "") + (
        f"\n\nCI EN ROJO EN EL PR {repo_full}#{num} ({', '.join(malos)}). El trabajo ya está en la rama y en el PR: corrige lo que falla "
        "en la MISMA rama (no abras otro PR, no empieces de cero). Lo que falla en GitHub Actions:\n" + (detalle[:6000] or "(ver el PR)")
        + CI_COMO_REPRODUCIR)
    o = subprocess.run(["hermes", "kanban", "create", full["title"], "--assignee", full["assignee"], "--workspace",
                        f"{full['workspace_kind']}:{full['workspace_path']}", "--body-file", "-", "--idempotency-key",
                        f"ci-{t['id']}-{int(time.time())}", "--max-runtime", "3h", "--priority", "10", "--json"],
                       input=body, capture_output=True, text=True, env=kr.ENV).stdout
    try:
        j = json.loads(o[o.find("{"):])
        return j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
    except Exception:
        return None


def esperar_workflows(repo_full, num, max_min=60):
    """Repos que se despliegan solos al mergear (nova, ...): espera el deploy que INCLUYE el commit del merge. Con varios merges
    seguidos, GitHub cancela o saltea los deploys intermedios y despliega solo el último (16-oct, nova#688): vale ese."""
    rc, mc = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "mergeCommit", "--jq", ".mergeCommit.oid")
    sha, fin = mc.strip(), time.time() + max_min * 60
    incluye = {}

    def contiene(head):
        if head not in incluye:
            rc, o = sh("gh", "api", f"repos/{repo_full}/compare/{sha}...{head}", "--jq", ".status")
            incluye[head] = o.strip() in ("ahead", "identical")
        return incluye[head]
    while time.time() < fin:
        rc, o = sh("gh", "run", "list", "-R", repo_full, "--branch", "main", "--limit", "30",
                   "--json", "name,status,conclusion,headSha,url,createdAt")
        try:
            runs = [r for r in json.loads(o) if not r["name"].startswith(("Notion", "Fetch"))]
        except Exception:
            runs = []
        # los workflows del merge: los que corrieron sobre nuestro commit o sobre uno posterior que lo incluye (el deploy de ECS
        # puede correr solo para el último de una tanda de merges)
        propios = {r["name"] for r in runs if r["headSha"] == sha or contiene(r["headSha"])}
        # por cada workflow del merge, el run más nuevo que incluye nuestro commit y terminó de verdad (no skipped/cancelled)
        estado = {}
        for name in propios:
            cand = [r for r in runs if r["name"] == name and contiene(r["headSha"])]
            hechos = [r for r in cand if r["status"] == "completed" and r["conclusion"] not in ("skipped", "cancelled")]
            if hechos:
                estado[name] = hechos[0]   # gh run list viene del más nuevo al más viejo
            elif any(r["status"] != "completed" for r in cand):
                estado[name] = None        # todavía corre
            else:
                estado[name] = {"conclusion": "skipped", "url": ""}   # todos salteados: no había nada que desplegar
        if propios and all(v is not None for v in estado.values()):
            malos = [n for n, r in estado.items() if r["conclusion"] not in ("success", "skipped")]
            if malos:
                return f"{repo_full.split('/')[-1]}: falló {', '.join(malos)} → failure " + estado[malos[0]]["url"]
            return f"{repo_full.split('/')[-1]}: " + ", ".join(f"{n} ({r['conclusion']})" for n, r in estado.items()) + " → success"
        time.sleep(60)
    return f"{repo_full.split('/')[-1]}: los workflows del merge no terminaron en {max_min} min → timeout"


def libreria_en_apps(ver, titulo):
    """Fija la librería `ver` en cada app (PR validado con pnpm build) y despliega la app. Devuelve el resumen."""
    res = [f"frontend-library {ver}"]
    for app in rp.APPS:
        # 17-nov (plan v3 §2.3 d y §4.2, objeción S5): solo las apps de LIB_APPS y que no estén cortadas al monorepo (nova y
        # stats nunca: en nova mergear es desplegar; stats, siempre Juan). release_prod tiene el mismo freno.
        if app not in getattr(rp, "LIB_APPS", ()) or regla_cortada(app):
            res.append(f"{app}: no se actualizó (monorepo: el PR de versión lo hace la etapa 4)")
            continue
        bien, r2 = rp.actualizar_libreria_en_app(app, ver, titulo, kr.publish)
        res.append(rp.release_y_deploy_app(app, r2, f"frontend-library {ver}", kr.publish) if bien else f"{app}: no se actualizó ({str(r2)[:120]})")
    return "\n".join(res)


def version_de_release(titulo, desde):
    """Versión que publicó el merge de la librería cuando la pasada se cortó antes de guardarla: la release creada después
    del merge cuyo título lleva el de la tarjeta (release_libreria la titula «<versión> — <título>»)."""
    rc, o = sh("gh", "release", "list", "-R", rp.LIB_REPO, "--limit", "20", "--json", "name,createdAt")
    try:
        rels = json.loads(o) if rc == 0 else []
    except Exception:
        rels = []
    for r in rels:
        creada = datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00")).timestamp()
        if creada >= desde - 60 and titulo[:60] in (r.get("name") or "") and " — " in r["name"]:
            return r["name"].split(" — ", 1)[0].strip()
    return None


# 7-nov (B89): rescate de «humano» y «cerrado», registros para los PRs de ok-juan-prs.json sin tarjeta y tarjetas «actualizar
# con main» cuando se borra una línea de main-rojo. Van aparte del gate y del QA para no mezclarse con esos cambios.
def fuera_de_rescate(repo, j, cids=(), titulo=""):
    """Por qué un PR queda fuera de toda acción automática nueva (B89), o "". `j` trae headRefName y files (el de ci()).
    Migración: un archivo de migraciones en el PR, el título que la nombra o el Gatekeeper de alguna de sus tarjetas (`cids`)
    que la marcó (accounts#1126 hoy no trae el archivo en el diff, pero su título y su Gatekeeper sí la nombran)."""
    if repo in RESCATE_FUERA:
        return f"{repo}: sin acciones automáticas"
    if not (j.get("headRefName") or "").startswith(RAMAS_JERRY):
        return f"la rama {j.get('headRefName') or '?'} no es de Jerry"
    archivos = [f.get("path", "") for f in j.get("files") or []]
    mig = [f for f in archivos if MIGRACION_RE.search(f)]
    if mig:
        return f"trae migración ({mig[0]}): sigue de Juan"
    if len(archivos) >= 100:   # gh trae como mucho 100 archivos: no se puede descartar una migración
        return f"{len(archivos)} archivos o más: no puedo descartar una migración"
    if re.search(r"(?i)\bmigraci[oó]n", f"{titulo or ''} {j.get('title') or ''}"):
        return "el título nombra una migración: sigue de Juan"
    for c in cids:
        try:
            reglas = json.loads((ST / "gatekeeper" / f"{c}.json").read_text()).get("reglas") or []
        except Exception:
            continue
        if any("migraci" in (r.get("regla") or "") for r in reglas):
            return f"el Gatekeeper marcó migración en {c}: sigue de Juan"
    return ""


def grupos_por_pr(est):
    """{url del PR: [tarjetas]} en el orden de merge-auto.json, que es el de las tarjetas terminadas: la última es la vigente."""
    g = {}
    for k, v in est.items():
        if isinstance(v, dict) and v.get("pr") and v.get("estado"):
            g.setdefault(v["pr"], []).append(k)
    return g


def cola_con_archivadas():
    """{id: tarjeta} de `hermes kanban list --archived --json` (vivas y archivadas, con body y result), o None si no se pudo leer."""
    try:
        kd = json.loads(subprocess.run(["hermes", "kanban", "list", "--archived", "--json"], capture_output=True, text=True,
                                       env=kr.ENV, timeout=600).stdout)
        return {t["id"]: t for t in (kd.get("tasks", kd) if isinstance(kd, dict) else kd)}
    except Exception as ex:
        print(f"   no pude leer la cola con las archivadas: {str(ex)[:150]}")
        return None


def critico_por(cids, est, tarjetas):
    """7-nov (B89): por qué el PR de estas tarjetas es crítico, o "". Basta un registro «critico», un gatekeeper/<cid>.json
    crítico o con bloqueos, o «Gatekeeper (sombra): nivel critico» (o «-> bloquear») en el resultado de una tarjeta. En hermes
    las de vps2/vps3 se ven «alto»: accounts#1422, #1261, #1271, #1447 y #1460 son críticos en sombra y el rescate o main-rojo
    les abrían un camino a producción sin Juan. Mismo criterio que pr_critico() de u4 (otro nombre para no chocar)."""
    for c in dict.fromkeys(c for c in cids if c):
        if ((est or {}).get(c) or {}).get("nivel") == "critico":
            return f"el registro {c} es crítico"
        try:
            gk = json.loads((ST / "gatekeeper" / f"{c}.json").read_text())
            gk_crit = gk.get("nivel") == "critico" or bool(gk.get("bloqueos")) or nivel_actual(gk)[0] == "critico"
        except Exception:
            gk_crit = False
        if gk_crit:
            return f"el Gatekeeper de {c} lo marcó crítico"
        for n, dec in GK_SOMBRA_RE.findall(((tarjetas or {}).get(c) or {}).get("result") or ""):
            if n == "critico" or dec == "bloquear":
                return f"el Gatekeeper (sombra) de {c} dice {n} -> {dec}"
    return ""


def reemplazos(tarjetas):
    """{id: [tarjetas que la citan como «la tarjeta anterior»]}, con la ÚLTIMA cita del body (las que devolver_por_ci crea
    después copian el body y repiten la cita: por eso el reemplazo directo es la más vieja de la lista)."""
    hijos = {}
    for t in (tarjetas or {}).values():
        a = ANTERIOR_RE.findall(t.get("body") or "")
        if a:
            hijos.setdefault(a[-1], []).append(t)
    return hijos


def ultimo_reemplazo(sig, tarjetas, hijos):
    """7-nov (B89): una tarjeta archivada no siempre es trabajo abandonado: autoreparar archiva la que se trabó y la reencola
    (174 de las 295 archivadas tienen reemplazo). Sigue la cadena desde `sig` y devuelve la última: viva, terminada o una
    archivada sin reemplazo (accounts#1460: t_ff182fa6 siguió en t_d15ee9d5, que terminó «Obsoleta al entregar»)."""
    vistos, c = set(), sig
    while c and c not in vistos and ((tarjetas or {}).get(c) or {}).get("status") == "archived" and hijos.get(c):
        vistos.add(c)
        c = min(hijos[c], key=lambda t: (t.get("created_at") or 0, t["id"]))["id"]
    return c


def mergeable_de(repo_full, num, j):
    """`mergeable` del PR. GitHub lo calcula a pedido y la primera consulta suele dar UNKNOWN: se repite una vez."""
    m = j.get("mergeable") or "UNKNOWN"
    if m == "UNKNOWN":
        time.sleep(3)
        rc, o = sh("gh", "pr", "view", str(num), "-R", repo_full, "--json", "mergeable", "--jq", ".mergeable", timeout=60)
        m = o.strip() if rc == 0 and o.strip() else m
    return m


def registrar_ok_sin_registro(est, okp):
    """B89 (y B83): merge-auto arma los registros desde las tarjetas terminadas, así que un PR que abrió el operador (sin tarjeta)
    con OK en ok-juan-prs.json no se veía nunca (communities#1908, OK desde el 3-nov). Cada URL sin registro recibe uno
    («pr-<repo>-<n>», sin_tarjeta, con ok_juan) que pasa por el mismo gate. Sin tarjeta no hay encargo que devolver al
    programador: CI en rojo o conflicto lo dejan en «humano». Rama que no es de Jerry, migración o repo fuera: «humano»."""
    tienen, nuevas = {v.get("pr") for v in est.values() if isinstance(v, dict)}, []
    for url in okp:
        m = re.fullmatch(r"https://github\.com/([\w.-]+/([\w.-]+))/pull/(\d+)", url or "")
        if not m or url in tienen:
            continue
        repo_full, repo, num = m.groups()
        rc, o = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "state,title,headRefName,files", timeout=60)
        try:
            j = json.loads(o) if rc == 0 else None
        except ValueError:
            j = None
        if not j:
            print(f"   no pude leer {url} para registrarlo: se reintenta en la pasada siguiente")
            continue
        e = {"estado": "nuevo", "titulo": (j.get("title") or url)[:120], "pr": url, "repo": repo_full, "ok_juan": True,
             "sin_tarjeta": True, "creado_at": int(time.time())}
        fuera = fuera_de_rescate(repo, j) if j.get("state") == "OPEN" else ""
        if j.get("state") != "OPEN":
            e["estado"] = "en_produccion" if j.get("state") == "MERGED" else "cerrado"
        elif fuera:   # reabierto_ok: que el «reabrir» de ok-juan-prs.json no lo vuelva a «nuevo»
            e.update(estado="humano", motivos_gate=[fuera], reabierto_ok=True)
        est[f"pr-{repo}-{num}"] = e
        nuevas.append(f"pr-{repo}-{num}")
        print(f"   registro nuevo pr-{repo}-{num} para {url} (OK en ok-juan-prs.json, sin tarjeta): {e['estado']}"
              + (f" ({fuera})" if fuera else ""))
    return nuevas


def main_rojo_borrados(est):
    """B89: líneas de state/main-rojo/<repo>.txt (B50) que se borraron desde la pasada anterior: {repo: [patrón]}. La foto vive
    en est["_main_rojo"]; la primera vez solo se toma. Si un archivo no se puede leer, queda su foto vieja (no dispara nada)."""
    antes = est.get("_main_rojo")
    hoy = {}
    for f in sorted((ST / "main-rojo").glob("*.txt")):
        try:
            hoy[f.stem] = sorted({p.strip() for p in f.read_text().splitlines() if p.strip() and not p.startswith("#")})
        except OSError:
            hoy[f.stem] = list((antes or {}).get(f.stem) or [])
    est["_main_rojo"] = hoy
    if not isinstance(antes, dict):
        return {}
    return {r: [p for p in ps if p not in hoy.get(r, [])] for r, ps in antes.items() if set(ps) - set(hoy.get(r, []))}


def actualizar_con_main(est, repo, borrados, dry):
    """B89: main de `repo` dejó de estar en rojo en `borrados` (patrones de main-rojo). Cada PR de Jerry cuyo registro vigente
    agotó los intentos de CI («humano»: accounts#1261 y otros 5 por el rojo de Instagram del 28-oct) o espera a main (B50), y
    cuyos checks en rojo son todos de main (de los borrados o de los que siguen en la lista, al menos uno borrado), recibe la
    tarjeta «actualizar con main» SIN descontar intentos: el rojo no era suyo. Devuelve las acciones.
    Quedan fuera los críticos sin OK de Juan (también en sombra: critico_por) y los de tarjeta vigente archivada."""
    try:
        siguen = [p.strip() for p in (ST / "main-rojo" / f"{repo}.txt").read_text().splitlines() if p.strip() and not p.startswith("#")]
    except OSError:
        siguen = []
    hechas, ci_pr, tarjetas = [], est.get("_ci_por_pr") or {}, False   # la cola se lee solo si hay algún candidato
    for url, ks in grupos_por_pr(est).items():
        cid, e = ks[-1], est[ks[-1]]
        repo_full = e.get("repo") or ""
        # 17-nov (plan v3 §2.3 d): los PRs del monorepo no reciben tarjetas automáticas desde acá (los ve Juan)
        if repo_full.split("/")[-1] != repo or e.get("sin_tarjeta") or es_mono(repo_full):
            continue
        # «agotó el CI» solo si quedó en «humano» por eso: un freno del gate (QA en rojo, persona…) o un segundo revisor que pidió
        # cambios no se arreglan actualizando con main
        agoto = e["estado"] == "humano" and int(ci_pr.get(url) or 0) >= 2 and not e.get("motivos_gate") \
            and not (e.get("segunda_rev") and not e.get("segunda_ok"))
        espera = e["estado"] not in FINALES and any("fallan en main" in x for x in e.get("espera") or [])
        if not (agoto or espera):
            continue
        num = url.rsplit("/", 1)[-1]
        if tarjetas is False:
            tarjetas = cola_con_archivadas()
        if tarjetas is None:
            print(f"   [main-rojo] queda {url}: sin la cola no sé si es crítico; repetir con --main-rojo-borrado {repo} …")
            continue
        crit = critico_por(ks, est, tarjetas)
        if crit and not any(est[k].get("ok_juan") for k in ks):
            print(f"   [main-rojo] queda {url}: crítico ({crit}), lo decide Juan")
            continue
        if (tarjetas.get(cid) or {}).get("status") != "done":
            print(f"   [main-rojo] queda {url}: la tarjeta {cid} está {(tarjetas.get(cid) or {}).get('status') or 'fuera de la cola'}")
            continue
        try:
            j, ci_est, malos = ci(repo_full, num)
            fuera = fuera_de_rescate(repo, j, ks, e.get("titulo")) if j.get("state") == "OPEN" else f"el PR está {j.get('state') or 'sin dato'}"
            de_main = bool(malos) and all(any(p in n for p in list(borrados) + siguen) for n in malos) \
                and any(any(p in n for p in borrados) for n in malos)
            if fuera or not de_main:
                por = fuera or f"CI {ci_est} ({', '.join(malos)[:120]})"
                print(f"   [main-rojo] queda {url}: {por}")
                continue
            txt = f"{url}: tarjeta «actualizar con main» sin descontar intentos ({', '.join(malos)[:120]})"
            if dry:
                hechas.append("[en seco] " + txt)
                print("   " + hechas[-1])
                continue
            nuevo = devolver_por_ci({"id": cid}, repo_full, num, [f"main ya no está en rojo en {', '.join(borrados)[:150]}: actualiza "
                                                                  "la rama con origin/main y súbela para que el CI vuelva a correr"])
            if nuevo:
                e.update(estado="cerrado", siguio_en=nuevo, main_rojo_borrado=list(borrados))
                hechas.append(f"{txt} → `{nuevo}`")
                print("   " + hechas[-1])
        except Exception as ex:
            print(f"   [main-rojo] {url}: falló ({type(ex).__name__}: {str(ex)[:150]})")
    if hechas and not dry:
        avisar(f"🔁 main de {repo} ya no está en rojo en {', '.join(borrados)[:150]}: " + "; ".join(hechas)[:1500], donde="infra")
    return hechas


def cierre_de_issue(org, ref):
    """B89: cómo se cerró la issue `ref` (repo#N): {estado, motivo, actor, y url y autor de lo que la cerró si fue un PR mergeado
    o un commit}, o None si no pude leerla (o si el número es de un PR). Solo lectura (GraphQL)."""
    repo, n = ref.split("#", 1)
    q = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){state stateReason "
         "timelineItems(itemTypes:[CLOSED_EVENT],last:1){nodes{... on ClosedEvent{actor{login} closer{__typename "
         "... on PullRequest{url merged author{login}} ... on Commit{url author{user{login}}}}}}}}}}")
    rc, o = sh("gh", "api", "graphql", "-f", f"query={q}", "-F", f"o={org}", "-F", f"r={repo}", "-F", f"n={n}", timeout=60)
    try:
        iss = json.loads(o)["data"]["repository"]["issue"]
    except Exception:
        return None
    if not iss:
        return None
    ev = (((iss.get("timelineItems") or {}).get("nodes") or [{}])[-1]) or {}
    cl = ev.get("closer") or {}
    res = {"estado": iss.get("state"), "motivo": iss.get("stateReason"), "actor": (ev.get("actor") or {}).get("login")}
    if cl.get("__typename") == "PullRequest" and cl.get("merged"):
        res.update(url=cl.get("url"), autor=(cl.get("author") or {}).get("login"))
    elif cl.get("__typename") == "Commit":
        res.update(url=cl.get("url"), autor=((cl.get("author") or {}).get("user") or {}).get("login") or res["actor"])
    return res


def cerrar_pr_de_jerry(repo_full, num, msg, dry):
    """Cierra un PR de Jerry y lo comenta, como cerrar_retomados(). True si quedó cerrado (o si es en seco). Primero cierra: si el
    cierre falla no queda un comentario por día mientras siga fallando."""
    if dry:
        return True
    rc, o = kr.publish(["gh", "pr", "close", str(num), "-R", repo_full])
    if rc != 0:
        print(f"   no pude cerrar {repo_full}#{num}: {o.strip()[-200:]}")
        return False
    kr.publish(["gh", "pr", "comment", str(num), "-R", repo_full, "--body", msg])
    return True


def rescate(est, dry):
    """B89: pasada sobre los registros «humano» y «cerrado» que tienen PR, agrupados por PR (la tarjeta vigente es la última).
    - PR MERGED: los «humano» (y el «cerrado» vigente) pasan a en_produccion; si el PR no estaba en produccion.jsonl se anota
      con nivel «persona» y la hora real del merge.  PR CLOSED: los «humano» pasan a cerrado.
    - PR abierto, solo de Jerry, sin migración y fuera de RESCATE_FUERA:
      1. todas sus issues las cerró como COMPLETED otro PR mergeado o un commit: se cierra con un comentario que da el crédito;
      2. su tarjeta de seguimiento terminó «Sin impacto»: se cierra; si se archivó: se reencola con devolver_por_ci (sin
         descontar intentos) o, si el CI ya está bien, se reevalúa;
      3. «humano» cuyo freno ya no vale (el gate de hoy no da motivos duros y, si el freno fue de CI o no se sabe, el CI está
         en verde, o en rojo solo por main, y se puede mergear): vuelve a «nuevo» UNA vez y lo decide la pasada normal.
    Un crítico sin OK de Juan (también en sombra, critico_por) nunca se reencola ni se reevalúa. Un PR que alguien reabrió no
    se vuelve a cerrar. Nunca mergea. Con dry no cambia nada. Devuelve las acciones (también en state/rescate-ultimo.json)."""
    global DRY   # solo para consultar el gate sin efectos (ver más abajo)
    acciones, ahora, specs = [], int(time.time()), None

    def anotar(url, accion, detalle=""):
        acciones.append({"pr": url, "accion": accion, "detalle": detalle[:300]})
        print(f"   [rescate{' en seco' if dry else ''}] {accion}: {url} · {detalle[:220]}")

    def reevaluar(e, cid, url, por):
        if e.get("rescate_reevaluado"):
            anotar(url, "queda", f"ya se reevaluó una vez ({por})")
            return
        # la pasada normal recorre solo la cola sin archivadas: con la tarjeta archivada el registro quedaría «nuevo» para siempre
        st_c = ((tarjetas or {}).get(cid) or {}).get("status")
        if st_c != "done":
            anotar(url, "queda", f"la tarjeta {cid} está {st_c or 'fuera de la cola'}: la pasada normal no la vería ({por})")
            return
        anotar(url, "reevaluar", por)
        if not dry:
            # la segunda revisión y los avisos eran de otra cabeza del PR (accounts#1422 recibió después un merge de main): la
            # pasada normal los rehace sobre la de hoy y, si vuelve a «humano», Juan recibe el aviso
            antes = "; ".join(e.get("motivos_gate") or [])[:300]
            for k in ("segunda_ok", "segunda_rev", "aviso_gate", "motivos_gate", "espera_gate", "motivos_revisar"):
                e.pop(k, None)
            e.update(estado="nuevo", rescate_reevaluado=ahora, rescate={"accion": "reevaluar", "por": por[:300], "antes": antes, "ts": ahora})
    tarjetas = cola_con_archivadas()   # None: sin la cola no se decide nada sobre tarjetas de seguimiento ni criticidad
    hijos = reemplazos(tarjetas)
    ya_prod = set()
    try:
        for ln in REGISTRO_F.read_text().splitlines():
            if '"produccion"' in ln or '"deploy_fallo"' in ln:
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                if ev.get("evento") in ("produccion", "deploy_fallo"):
                    ya_prod.add(ev.get("pr"))
    except OSError:
        pass
    ci_pr, cf_pr = est.get("_ci_por_pr") or {}, est.get("_conflictos_por_pr") or {}
    for url, ks in grupos_por_pr(est).items():
        regs = [est[k] for k in ks]
        # un registro no final con la tarjeta archivada ya no lo ve nadie (conversations#2291 t_8a4b4a9f): no frena el rescate
        vivos = [k for k in ks if est[k]["estado"] not in FINALES
                 and (tarjetas is None or ((tarjetas.get(k) or {}).get("status") != "archived"))]
        if not any(v["estado"] in ("humano", "cerrado") for v in regs) or vivos:
            continue   # nada que rescatar, o la pasada normal todavía lo sigue
        cid, e = ks[-1], regs[-1]
        humanos = [k for k in ks if est[k]["estado"] == "humano"]
        if e["estado"] != "cerrado" and not humanos:
            continue   # salió (o quedó sin PR) por la tarjeta vigente; los «cerrado» de antes siguieron en ella
        repo_full = e.get("repo") or ""
        repo, num = repo_full.split("/")[-1], url.rsplit("/", 1)[-1]
        if repo in RESCATE_FUERA or es_mono(repo_full):   # 17-nov (plan v3 §2.3 d): el monorepo no se rescata (lo ve Juan)
            continue
        sig0 = e.get("siguio_en") if e["estado"] == "cerrado" else None
        sig = ultimo_reemplazo(sig0, tarjetas, hijos) if sig0 else None   # la archivada por autoreparar siguió en otra
        t_sig = ((tarjetas or {}).get(sig) or {}) if sig else {}
        if sig and (tarjetas is None or (sig not in est and t_sig.get("status") != "archived")):
            continue   # la de seguimiento (o su reemplazo) sigue en la cola, o no pude leerla: es de la pasada normal
        cadena = f"{sig0} (siguió en {sig})" if sig != sig0 else f"{sig}"
        try:
            j, ci_est, malos = ci(repo_full, num)
            st = j.get("state")
            if st == "MERGED":
                cambia = humanos + ([cid] if e["estado"] == "cerrado" else [])
                if not cambia:
                    continue
                rc, o = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "mergedAt,mergedBy", timeout=60)
                try:
                    mj = json.loads(o) if rc == 0 else {}
                except ValueError:
                    mj = {}
                try:
                    mts = int(datetime.fromisoformat((mj.get("mergedAt") or "").replace("Z", "+00:00")).timestamp())
                except ValueError:
                    mts = ahora
                quien = (mj.get("mergedBy") or {}).get("login") or "una persona"
                if not mj.get("mergedAt"):   # rev2: con la hora de hoy, verificar-prod lo tomaría por una salida nueva
                    anotar(url, "sin dato", "MERGED pero no pude leer mergedAt: se mira mañana")
                    continue
                destino = e["estado"] if e["estado"] in ("en_produccion", "deploy_fallo") else "en_produccion"
                al_registro = destino == "en_produccion" and url not in ya_prod \
                    and not any(est[k]["estado"] in ("en_produccion", "deploy_fallo") for k in ks)
                anotar(url, "a producción", f"lo mergeó {quien} el {time.strftime('%d-%m %H:%M', time.localtime(mts))}: "
                       f"{len(cambia)} registro(s) a {destino}" + ("; se anota en produccion.jsonl (nivel persona)" if al_registro else ""))
                if not dry:
                    dep = f"mergeado por una persona ({quien}); lo vio el rescate del {time.strftime('%d-%m')}, el deploy no lo verificó merge-auto"
                    for k in cambia:
                        est[k].update(estado=destino, merged_at=mts, rescate={"accion": "a producción", "ts": ahora})
                        if destino == "en_produccion":
                            est[k]["deploy"] = dep
                    if al_registro:
                        if specs is None:
                            specs = fd.leer("specs")
                        registrar(cambia[-1], est[cambia[-1]].get("titulo") or "", url, repo_full, "persona", dep, True, est,
                                  ts=mts, rescate=True, specs=specs)
                        ya_prod.add(url)
                continue
            if st == "CLOSED":
                if humanos:
                    anotar(url, "cerrado", f"el PR se cerró sin mergear: {len(humanos)} registro(s) «humano» a cerrado")
                    if not dry:
                        for k in humanos:
                            est[k].update(estado="cerrado", rescate={"accion": "cerrado", "ts": ahora})
                continue
            if st != "OPEN":
                anotar(url, "sin dato", "no pude leer el PR")
                continue
            fuera = fuera_de_rescate(repo, j, ks, e.get("titulo"))
            if fuera:
                anotar(url, "queda", fuera)
                continue
            # un «cerrado» sin tarjeta de seguimiento con el PR abierto es un PR que alguien reabrió (después de cerrarlo una
            # persona o el propio rescate): esa decisión es de quien lo reabrió; el rescate no lo vuelve a cerrar cada día
            if (e["estado"] == "cerrado" and not sig0) or any((v.get("rescate") or {}).get("accion") == "PR cerrado" for v in regs):
                anotar(url, "queda", "alguien reabrió el PR después de cerrarse: no lo vuelvo a tocar")
                continue
            vigentes = humanos + ([cid] if e["estado"] == "cerrado" else [])
            # 1. todas sus issues las cerró como COMPLETED otro PR (mergeado) o un commit de una persona: el PR de Jerry sobra.
            # Si lo que la cerró es de Jerry (otra parte de la misma spec, con «Closes #N») o de un bot, no se cierra nada.
            issues = issues_del_pr(repo_full, j, e.get("titulo") or "")
            cierres = [cierre_de_issue(repo_full.split("/")[0], i) for i in issues]
            propios = {v.get("pr") for v in est.values() if isinstance(v, dict) and v.get("pr")}
            de_jerry = [f"{i} la cerró {c['url']} ({c.get('autor') or '?'}), que es de Jerry o de un bot" for i, c in zip(issues, cierres)
                        if c and c.get("url") and (c["url"] in propios or c.get("autor") in RETOMAR_AUTORES or es_bot(c.get("autor")))]
            if issues and not de_jerry and all(c and c["estado"] == "CLOSED" and c["motivo"] == "COMPLETED" and c.get("url")
                                               and c["url"] != url for c in cierres):
                credito = "; ".join(f"{i} la resolvió {c.get('autor') or 'otra persona'} en {c['url']}" for i, c in zip(issues, cierres))
                anotar(url, "PR cerrado", credito)
                if cerrar_pr_de_jerry(repo_full, num, f"{credito}. Gracias. Cierro este PR de Hermes porque quedó reemplazado; si "
                                      "agrega algo que falte, se puede reabrir.", dry) and not dry:
                    for k in vigentes:
                        est[k].update(estado="cerrado", rescate={"accion": "PR cerrado", "por": credito[:300], "ts": ahora})
                continue
            a_mano = [f"{i} (la cerró {c.get('actor') or '?'} sin PR)" for i, c in zip(issues, cierres)
                      if c and c["estado"] == "CLOSED" and not c.get("url")]
            nota = f" · {'; '.join(a_mano + de_jerry)}" if a_mano or de_jerry else ""
            if tarjetas is None:
                anotar(url, "queda", "no pude leer la cola: sin ella no sé si es crítico" + nota)
                continue
            ok_juan = e.get("ok_juan") or next((v.get("ok_juan") for v in regs if v.get("ok_juan")), None)
            critico = critico_por(ks + [sig0, sig], est, tarjetas)
            # 2. la tarjeta de seguimiento (la que siguió al registro vigente, o su reemplazo) terminó sin PR o se archivó
            if sig:
                res = re.sub(r"\s+", " ", t_sig.get("result") or "").strip()[:150]
                if (est.get(sig) or {}).get("estado") == "sin_pr" and re.search(r"(?i)sin impacto", res):
                    anotar(url, "PR cerrado", f"la tarjeta de seguimiento {cadena} terminó «{res}»")
                    if cerrar_pr_de_jerry(repo_full, num, f"La tarjeta de seguimiento de este PR ({sig}) terminó sin cambios: «{res}». "
                                          "Cierro el PR de Hermes porque ya no hace falta; si hace falta, se puede reabrir.", dry) and not dry:
                        e["rescate"] = {"accion": "PR cerrado", "por": f"seguimiento {sig}: {res}", "ts": ahora}
                    continue
                if t_sig.get("status") == "archived" and sig not in est:
                    # el reencolado nunca abre un camino nuevo a un crítico, ni revive una tarjeta archivada (p. ej. una spec que
                    # Juan canceló), ni insiste con una issue que una persona ya cerró, ni se repite (si la nueva también se archiva)
                    st_c = (tarjetas.get(cid) or {}).get("status")
                    if critico and not ok_juan:
                        anotar(url, "queda", f"el seguimiento {cadena} se archivó, pero es crítico ({critico}): lo decide Juan" + nota)
                    elif st_c != "done":
                        anotar(url, "queda", f"el seguimiento {cadena} se archivó y la tarjeta {cid} está {st_c or 'fuera de la cola'}" + nota)
                    elif a_mano:
                        anotar(url, "queda", f"el seguimiento {cadena} se archivó y la issue ya está cerrada" + nota)
                    else:
                        mrg = mergeable_de(repo_full, num, j)
                        if mrg == "MERGEABLE" and (ci_est == "verde" or (ci_est == "rojo" and fallas_heredadas_de_main(repo_full, num))):
                            reevaluar(e, cid, url, f"el seguimiento {cadena} se archivó y el CI está {ci_est} (o solo con rojos de main), "
                                      "mergeable" + nota)
                        elif ci_est == "corriendo" or mrg == "UNKNOWN":
                            anotar(url, "queda", f"el seguimiento {cadena} se archivó; CI {ci_est}, {mrg}: se mira mañana")
                        elif any(v.get("rescate_reencolado") for v in regs):
                            anotar(url, "queda", f"el seguimiento {cadena} se archivó y el rescate ya lo reencoló una vez" + nota)
                        else:
                            motivo = (["conflicto con main: actualiza la rama con origin/main (merge o rebase) y resuelve los conflictos"]
                                      if mrg == "CONFLICTING" else malos or ["actualiza la rama con origin/main y súbela para que el CI corra"])
                            anotar(url, "reencolar", f"el seguimiento {cadena} se archivó sin terminar; CI {ci_est}, {mrg}: "
                                   f"{', '.join(motivo)[:120]}")
                            if not dry:
                                nuevo = devolver_por_ci({"id": cid}, repo_full, num, motivo)   # sin descontar: la archivada no trabajó
                                if nuevo:
                                    e.update(siguio_en=nuevo, rescate_reencolado=ahora,
                                             rescate={"accion": "reencolar", "archivada": sig, "ts": ahora})
                                else:
                                    anotar(url, "error", "no pude crear la tarjeta")
                    continue
                anotar(url, "queda", f"el seguimiento {cadena} terminó {(est.get(sig) or {}).get('estado') or t_sig.get('status')}"
                       + (f": «{res}»" if res else "") + nota)
                continue
            if e["estado"] != "humano":
                anotar(url, "queda", f"registro {e['estado']} con el PR abierto" + nota)
                continue
            # 3. «humano» cuyo freno ya no vale: se reevalúa una vez (los frenos de una persona o del segundo revisor no son de acá)
            if critico and not ok_juan:
                anotar(url, "queda", f"crítico ({critico}): lo decide Juan" + nota)
                continue
            if a_mano:   # una persona cerró la issue sin PR: quizá ya no se quiere; que lo decida alguien
                anotar(url, "queda", "la issue ya está cerrada" + nota)
                continue
            if repo in REPOS_SOLO_PERSONA:
                anotar(url, "queda", f"{repo}: lo revisa una persona" + nota)
                continue
            if e.get("segunda_rev") and not e.get("segunda_ok"):
                anotar(url, "queda", "el segundo revisor pidió cambios" + nota)
                continue
            mrg = mergeable_de(repo_full, num, j)
            limpio = mrg == "MERGEABLE" and (ci_est == "verde" or (ci_est == "rojo" and bool(fallas_heredadas_de_main(repo_full, num))))
            freno_ci = int(ci_pr.get(url) or 0) >= 2 or int(cf_pr.get(url) or 0) >= MAX_CONFLICTOS or not e.get("motivos_gate")
            if freno_ci and not limpio:
                anotar(url, "queda", f"CI {ci_est}" + (f" ({', '.join(malos)[:100]})" if malos else "") + f", {mrg}" + nota)
                continue
            try:
                gk = json.loads((ST / "gatekeeper" / f"{cid}.json").read_text())
            except Exception:
                gk = {}
            copia = json.loads(json.dumps(e))   # el gate anota cosas en el registro: que no queden si no se reevalúa
            copia["ok_juan"] = ok_juan
            antes_dry, DRY = DRY, True   # el gate solo se consulta: que no pida nada (p. ej. repetir un QA) desde el rescate
            try:
                gate = motivos_para_no_salir(cid, copia, j, gk, j.get("body") or "", est=est, nivel=e.get("nivel"))
            finally:
                DRY = antes_dry
            # una espera que no se pudo medir o un QA por repetir siguen frenando: el QA en rojo lo decide su propio camino
            frenan = [x for x in gate if not x.startswith((ESPERA, REVISAR)) or re.search(r"no pude|falló|QA con video", x)]
            if frenan:
                anotar(url, "queda", "; ".join(frenan)[:250] + nota)
                continue
            reevaluar(e, cid, url, (f"CI agotado o freno de CI, hoy {ci_est} y {mrg}" if freno_ci else
                               "el gate ya no frena (antes: " + "; ".join(e.get("motivos_gate") or [])[:150] + ")") + nota)
        except Exception as ex:
            anotar(url, "error", f"{type(ex).__name__}: {str(ex)[:200]}")
    hechas = [a for a in acciones if a["accion"] != "queda"]
    if not DRY:
        try:
            (ST / "rescate-ultimo.json").write_text(json.dumps({"ts": ahora, "en_seco": dry, "acciones": acciones},
                                                               ensure_ascii=False, indent=1))
        except OSError as ex:
            print(f"   [rescate] no pude escribir rescate-ultimo.json: {ex}")
    if hechas:
        cuenta = {}
        for a in hechas:
            cuenta[a["accion"]] = cuenta.get(a["accion"], 0) + 1
        avisar(f"🧹 Rescate de «humano»{' EN SECO (existe state/rescate-dry: no cambié nada)' if dry else ''}: "
               + ", ".join(f"{a} {n}" for a, n in cuenta.items()) + "\n" + "\n".join(f"- {a['accion']}: {a['pr']}" for a in hechas)[:1400]
               + "\nDetalle: state/rescate-ultimo.json", donde="infra")
    print(f"   [rescate] {len(hechas)} acción(es); {len(acciones) - len(hechas)} quedan como están")
    return acciones


def conciliar(est, dry):
    """26-nov: conciliación de contabilidad, sin efectos en GitHub, en las tarjetas ni en Discord (nunca mergea, comenta ni cierra).
    - «humano» con PR (cualquier repo, también el monorepo y RESCATE_FUERA; todos los registros del PR, grupos_por_pr): estado del
      PR con `gh api graphql` en lotes de CONCILIAR_LOTE. MERGED -> en_produccion con la hora real del merge (en los repos viejos
      se anota en produccion.jsonl como hace rescate(), con registrar(rescate=True); en el monorepo NO: ese aviso lo da
      prod-mono). CLOSED -> cerrado. OPEN (o sin dato) -> igual.
    - «deploy_fallo» de un repo ya cortado al monorepo (am.cortadas()) mergeado antes del corte y hace más de CONCILIAR_DEPLOY_S
      -> en_produccion (el texto de antes queda en deploy_antes). Los recientes no se tocan.
    Falla cerrada: si una consulta a GitHub, produccion.jsonl o apps_mono fallan, no cambia nada y lo dice en una línea. Cada
    registro cambiado queda con `conciliado` (qué hizo, cuándo y el estado de antes). Con dry solo imprime. Devuelve los cambios."""
    ahora, hoy = int(time.time()), time.strftime("%d-%m")
    pfx = f"merge-auto: conciliación{' en seco' if dry else ''}:"
    humanos, grupos = {}, grupos_por_pr(est)   # url -> [tarjetas «humano»]
    for url, ks in grupos.items():
        hs = [k for k in ks if est[k].get("estado") == "humano"]
        if hs and re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+", url):
            humanos[url] = hs
    estados, urls = {}, sorted(humanos)
    try:
        for i in range(0, len(urls), CONCILIAR_LOTE):
            lote = urls[i:i + CONCILIAR_LOTE]
            q = "query{" + " ".join(
                'p%d: repository(owner:"%s",name:"%s"){pullRequest(number:%s){state mergedAt mergedBy{login}}}'
                % ((n,) + tuple(re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)", u).groups()))
                for n, u in enumerate(lote)) + "}"
            # 26-nov: un PR de un repo que ya no existe o que la cuenta no ve (Funnelchat20/wapi pasó a funnelchat-backups)
            # da NOT_FOUND solo en su parte: gh sale con rc 1 pero trae el resto en stdout. Ese PR queda sin dato y los
            # demás siguen; cualquier otro error sigue frenando todo (falla cerrada).
            rc, o = _gh_stdout("api", "graphql", "-f", f"query={q}", timeout=120)
            try:
                res = json.loads(o)
            except ValueError:
                res = {}
            errs = res.get("errors") if isinstance(res, dict) else None
            if not isinstance(res, dict) or not isinstance(res.get("data"), dict) or (
                    rc != 0 and (not errs or any((x or {}).get("type") != "NOT_FOUND" for x in errs))):
                raise RuntimeError(f"gh api graphql salió {rc}: {o.strip()[-200:]}")
            data = res["data"]
            for n, u in enumerate(lote):
                estados[u] = ((data.get(f"p{n}") or {}).get("pullRequest")) or {}
        ya_prod = set()
        if REGISTRO_F.exists():
            for ln in REGISTRO_F.read_text().splitlines():
                if '"produccion"' in ln or '"deploy_fallo"' in ln:
                    try:
                        ev = json.loads(ln)
                    except ValueError:
                        continue
                    if ev.get("evento") in ("produccion", "deploy_fallo"):
                        ya_prod.add(ev.get("pr"))
        if am is None:
            raise RuntimeError("no está apps_mono")
        cortados = set(am.cortadas())
    except Exception as ex:
        print(f"{pfx} no cambié nada: falló la lectura ({type(ex).__name__}: {str(ex)[:200]})")
        return []
    cambios = []   # (tarjeta, campos, url para registrar() o None)
    for url, hs in humanos.items():
        pr = estados.get(url) or {}
        if pr.get("state") == "MERGED" and pr.get("mergedAt"):
            try:
                mts = int(datetime.fromisoformat(pr["mergedAt"].replace("Z", "+00:00")).timestamp())
            except ValueError:   # sin la hora real del merge verificar-prod lo tomaría por nuevo (como en rescate): queda igual
                continue
            quien = (pr.get("mergedBy") or {}).get("login") or "?"
            dep = (f"mergeado por una persona ({quien}); lo vio la conciliación del {hoy}; el deploy no lo verificó merge-auto")
            repo_full = est[hs[-1]].get("repo") or "/".join(url.split("/")[3:5])
            # como rescate(): a produccion.jsonl una sola vez por PR, y nunca en el monorepo (lo avisa prod-mono)
            reg = not es_mono(repo_full) and url not in ya_prod \
                and not any(est[k].get("estado") in ("en_produccion", "deploy_fallo") for k in grupos[url]) \
                and all(est[k].get("estado") in FINALES for k in grupos[url])   # con una tarjeta viva lo sigue la pasada
            for k in hs:
                cambios.append((k, {"estado": "en_produccion", "merged_at": mts, "deploy": dep}, url if reg and k == hs[-1] else None))
        elif pr.get("state") == "CLOSED":
            for k in hs:
                cambios.append((k, {"estado": "cerrado", "motivo": f"el PR se cerró sin mergear; lo vio la conciliación del {hoy}"}, None))
    for k, v in est.items():
        if not isinstance(v, dict) or v.get("estado") != "deploy_fallo":
            continue
        regla = (v.get("repo") or "").split("/")[-1]
        mts = int(v.get("merged_at") or 0)
        if regla in cortados and 0 < mts < CORTE_MONO_TS and ahora - mts > CONCILIAR_DEPLOY_S:
            cambios.append((k, {"estado": "en_produccion", "deploy_antes": v.get("deploy") or "",
                                "deploy": "el código entró al monorepo con el corte del 17-nov y salió con los deploys siguientes "
                                          f"(lo vio la conciliación del {hoy}; merge-auto no verificó ese deploy)"}, None))
    cuenta, specs = {}, None
    for k, campos, reg in cambios:
        e = est[k]
        cuenta[f"{e['estado']}->{campos['estado']}"] = cuenta.get(f"{e['estado']}->{campos['estado']}", 0) + 1
        print(f"   [conciliación{' en seco' if dry else ''}] {k} {e['estado']} -> {campos['estado']}: {e.get('pr') or '?'}"
              + (" · se anota en produccion.jsonl" if reg else ""))
        if dry:
            continue
        antes = {c: e.get(c) for c in ("estado", "motivo", "merged_at", "deploy") if e.get(c) is not None}
        e.update(campos, conciliado={"ts": ahora, "antes": antes})
        if reg:
            try:   # rescate=True: no comenta, no cierra PRs, no crea issues ni avisa (ver registrar)
                specs = specs if specs is not None else fd.leer("specs")
                registrar(k, e.get("titulo") or "", reg, e.get("repo") or "", "persona", e["deploy"], True, est, ts=e["merged_at"],
                          rescate=True, specs=specs)
            except Exception as ex:
                print(f"{pfx} no pude anotar {reg} en produccion.jsonl ({type(ex).__name__}: {str(ex)[:150]})")
    tocados = {est[k].get("pr") for k, _, _ in cambios}
    abiertos = sum(1 for u in humanos if u not in tocados)
    print(f"{pfx} {len(cambios)} registro(s) " + (", ".join(f"{a} {n}" for a, n in sorted(cuenta.items())) or "sin cambios")
          + f"; {abiertos} PR(s) «humano» siguen abiertos o sin dato")
    return cambios


# 17-nov (plan v3 §2.3 d y f, §2.5 y §4.2): guardia del monorepo. Hasta la etapa 3 (MERGE_MONO_ETAPA) ningún PR de
# Funnelchat20/Funnelchat sale solo, por ningún camino de este archivo: el bucle principal lo deja en «humano» con un aviso a
# Juan que dice qué apps toca, si es crítico, si trae migraciones, si cruza apps o toca .github/ o tools/ y, en nova, cuánto
# crece el prompt. rescate() y actualizar_con_main() lo saltan, y libreria_en_apps() salta las apps cortadas.
def regla_cortada(regla):
    """True si la regla (el nombre del repo viejo) está cortada al monorepo. Sin apps_mono, o si falla, True: se frena."""
    if am is None:
        return True
    try:
        return bool(am.cortada(regla))
    except Exception:
        return True


def _gh_stdout(*a, timeout=180):
    """(rc, stdout) de gh sin stderr: un aviso de gh en stderr no puede contarse como un archivo del PR."""
    try:
        r = subprocess.run(["gh", *a], capture_output=True, text=True, timeout=timeout, env=kr.ENV)
    except (subprocess.TimeoutExpired, OSError) as ex:
        return 124, f"{type(ex).__name__}: {str(ex)[:200]}"
    return r.returncode, r.stdout or ""


def vista_pr_mono(num):
    """Lo que la guardia lee de un PR del monorepo con `gh pr view` (sin files: corta en 100), o {} si no pudo."""
    rc, o = _gh_stdout("pr", "view", str(num), "-R", MONO, "--json", "changedFiles,headRefOid,headRefName,state,title", timeout=60)
    try:
        j = json.loads(o) if rc == 0 else {}
    except ValueError:
        j = {}
    return j if isinstance(j, dict) else {}


def archivos_mono(num, vista=None):
    """(archivos, completo) de un PR del monorepo (objeción S9: `gh pr view --json files` corta en 100; el #300 dio 100 de
    218). La API paginada da hasta 3000. Suma el nombre anterior de los renombrados (mover un archivo desde apps/wapi-go/
    también toca wapi-go). `completo` solo si la API respondió y la cuenta de archivos es igual a changedFiles."""
    vista = vista_pr_mono(num) if vista is None else vista
    rc, o = _gh_stdout("api", "--paginate", f"repos/{MONO}/pulls/{num}/files", "--jq",
                       '.[] | .filename + "\\t" + (.previous_filename // "")', timeout=300)
    nombres, archivos = [], []
    if rc == 0:
        for ln in o.splitlines():
            nuevo, _, viejo = ln.partition("\t")
            if nuevo.strip():
                nombres.append(nuevo.strip())
                archivos += [x.strip() for x in (nuevo, viejo) if x.strip()]
    total = vista.get("changedFiles")
    completo = rc == 0 and isinstance(total, int) and len(set(nombres)) == total
    return list(dict.fromkeys(archivos)), completo


def _prompt_mono(num, vista, url):
    """Medición del prompt de Nova de un PR del monorepo para el aviso a Juan (S10): neto, total, núcleo y el motivo de
    presupuesto_prompt_nova (incluye si toca los topes de test_prompt_por_dominio.py), o «no pude medir: …». No pone etiquetas."""
    if not RO_MONO_NOVA.is_dir():
        return f"no pude medir: falta {RO_MONO_NOVA} (clon de solo lectura del monorepo)"
    tmp = {}
    try:
        m = presupuesto_prompt_nova(tmp, vista, num, wt=RO_MONO_NOVA)
    except Exception as ex:
        return f"no pude medir: {type(ex).__name__}: {str(ex)[:150]}"
    pn = tmp.get("prompt_nova")
    if not pn:
        return "no pude medir: fetch del PR, head distinto del de GitHub o el prompt en otra ruta"
    return (f"neto {pn['neto']:+d} B, núcleo {pn['nucleo']:+d} B, main {pn['main']} B (sin comentarios); "
            + (m if m else "dentro del presupuesto")
            + ("; tiene prompt_nova de Juan en ok-juan-prs.json" if ok_prompt_nova(url) else ""))


def guardia_mono(num, url, vista=None):
    """Qué hacer con un PR del monorepo: {"apps", "critico", "cruza", "sensibles", "migraciones", "completo", "prompt",
    "motivo", "humano"} (más detalle: criticos, cambiados, leidos, estado_pr). Solo lee GitHub. Falla cerrada: ante cualquier
    duda, humano=True. Con MERGE_MONO_ETAPA < 3, humano=True siempre."""
    num = str(num)
    vista = vista_pr_mono(num) if vista is None else vista
    archivos, completo = archivos_mono(num, vista)
    g = {"pr": url, "apps": [], "critico": False, "criticos": [], "cruza": False, "sensibles": [], "migraciones": [],
         "completo": completo, "cambiados": vista.get("changedFiles"), "leidos": len(archivos), "prompt": None,
         "estado_pr": vista.get("state"), "motivo": "", "humano": True}
    por = []
    g["criticos"] = [f for f in archivos if f.startswith(CRITICOS_MONO)][:10]
    g["critico"] = bool(g["criticos"])
    # de la raíz (.github/, tools/) y los .github/ de cada app, que generan los workflows de la raíz (plan v3 §2.3 b)
    g["sensibles"] = [f for f in archivos if f.startswith(SENSIBLES_MONO) or "/.github/" in f][:10]
    g["migraciones"] = [f for f in archivos if MIGRACION_RE.search(f)][:10]
    apps = None
    if am is None:
        por.append("sin apps_mono: no sé qué apps toca")
    else:
        try:
            apps = sorted(am.apps_de(archivos))
        except Exception as ex:
            por.append(f"apps_mono falló ({type(ex).__name__}: {str(ex)[:100]})")
    if apps is None:   # solo para el aviso: por la ruta (apps/<x>/, packages/<x>/; lo demás es la raíz)
        apps = sorted({m.group(1) if m else "" for m in (re.match(r"(?:apps|packages)/([^/]+)/", f) for f in archivos)})
    g["apps"] = apps
    g["cruza"] = len(apps) > 1 or "" in apps
    if g["critico"]:
        tocados = sorted({c.rstrip("/") for c in CRITICOS_MONO if any(f.startswith(c) for f in g["criticos"])})
        por.insert(0, f"crítico: toca {', '.join(tocados)} (solo Juan, nunca sale solo)")
    if not archivos:
        por.append("no pude leer los archivos del PR")
    elif not completo:
        por.append(f"no pude leer todos los archivos ({len(archivos)} de {g['cambiados'] if g['cambiados'] is not None else '?'})")
    if g["cruza"]:
        por.append("cruza apps: " + ", ".join(a or "raíz" for a in apps))
    if g["sensibles"]:
        por.append(f"toca .github/ o tools/ ({g['sensibles'][0]})")
    if g["migraciones"]:
        por.append(f"trae migraciones ({g['migraciones'][0]})")
    # prompt de Nova: si toca sus archivos (con el prefijo de la app), o si es de nova y no pude leer todos los archivos
    dest = "apps/nova"
    try:
        dest = (am.destino("nova") if am is not None else None) or dest
    except Exception:
        pass
    pref = dest.rstrip("/") + "/"
    rutas = {pref + a for a in PROMPT_NOVA_ARCHIVOS + (PROMPT_NOVA_TEST_TOPES,)}
    if any(f in rutas or f.startswith(pref + PROMPT_NOVA_DIR + "/") for f in archivos) or ("nova" in apps and not completo):
        g["prompt"] = _prompt_mono(num, vista, url)
    # etapa 3 (inalcanzable con MERGE_MONO_ETAPA = 1): sale por el camino normal solo un PR de una sola app sin ninguna marca
    # de arriba, sin monorepo-off ni mono-pausa-<app>, y con am.merge_abierto(regla) (o --simular-merge <app> con --dry)
    if MERGE_MONO_ETAPA >= 3 and am is not None and not por and len(apps) == 1 and apps[0] and completo:
        regla = apps[0]
        try:
            app_ = am.app(regla) or regla
        except Exception:
            app_ = regla
        try:
            abierto = bool(am.merge_abierto(regla))
        except Exception:
            abierto = False
        simulado = DRY and bool(SIMULAR_MERGE) and SIMULAR_MERGE in (app_, regla)
        if (ST / "monorepo-off").exists() or (ST / f"mono-pausa-{app_}").exists():
            por.append(f"en pausa (monorepo-off o mono-pausa-{app_})")
        elif abierto or simulado:
            g["humano"] = False
            g["motivo"] = f"monorepo, etapa {MERGE_MONO_ETAPA}: {regla} con merge abierto" + (" (simulado)" if simulado else "")
            return g
        else:
            por.append(f"sin state/mono-merge-{app_}: lo revisa Juan")
    if MERGE_MONO_ETAPA < 3:
        por.insert(1 if g["critico"] else 0, f"monorepo, etapa {MERGE_MONO_ETAPA} (piloto): todo PR del monorepo lo revisa y lo mergea Juan")
    g["motivo"] = "; ".join(por) or "monorepo: lo revisa Juan"
    g["humano"] = True
    return g


def texto_aviso_mono(g, ti, url, ok_juan=False):
    """El aviso a Juan de un PR del monorepo que queda en «humano». Con crítico empieza con «🚨 crítico (solo Juan)»."""
    apps = ", ".join(a or "raíz" for a in g.get("apps") or []) or "?"
    lin = [f"{'🚨 crítico (solo Juan)' if g.get('critico') else '🟠 **Monorepo, para Juan**'}: {ti[:100]}", url,
           f"Etapa {MERGE_MONO_ETAPA} del monorepo: ningún PR del monorepo se mergea solo. Revisalo y mergealo vos"
           + (" (en nova, mergear es desplegar)." if "nova" in (g.get("apps") or []) else "."),
           f"Apps: {apps} · archivos: {g.get('leidos')} de {g.get('cambiados')}{'' if g.get('completo') else ' (INCOMPLETO)'}"
           f" · migraciones: {'sí (' + g['migraciones'][0] + ')' if g.get('migraciones') else 'no'}"
           f" · cruza apps: {'sí' if g.get('cruza') else 'no'}"
           f" · .github/tools: {'sí (' + g['sensibles'][0] + ')' if g.get('sensibles') else 'no'}"]
    if g.get("critico"):
        lin.append("Crítico: " + ", ".join(g.get("criticos") or [])[:300])
    if g.get("prompt"):
        lin.append("Prompt de Nova: " + str(g["prompt"])[:400])
    if ok_juan:
        lin.append("Tiene tu OK en ok-juan-prs.json, pero en esta etapa el OK no lo mergea: hacelo vos.")
    lin.append("Por qué: " + (g.get("motivo") or "")[:500])
    return "\n".join(lin)[:1900]


def main():
    est = json.loads(EST_F.read_text()) if EST_F.exists() else {}
    # 29-oct (B58): aprobaciones por PR en state/ok-juan-prs.json, un archivo que merge-auto solo LEE. Editar merge-auto.json desde
    # afuera se perdía si coincidía con una pasada (lee el estado al empezar y lo reescribe varias veces; con deploys, una pasada
    # dura hasta una hora). Formato: {"prs": {"<url del PR>": {"por": "...", "reabrir": true|false}}}. Todo registro de ese PR queda
    # con ok_juan; con «reabrir», UN registro «humano» del PR vuelve a evaluarse una sola vez (sale ahora); sin «reabrir», el OK lo
    # hereda el próximo registro del PR (p. ej. el de la tarjeta «actualizar con main»).
    try:
        okp = json.loads((ST / "ok-juan-prs.json").read_text()).get("prs") or {}
    except Exception:
        okp = {}
    reabiertos = set()
    for v in est.values():
        if not isinstance(v, dict) or v.get("pr") not in okp:
            continue
        v["ok_juan"] = True
        if okp[v["pr"]].get("reabrir") and v.get("estado") == "humano" and not v.get("reabierto_ok"):
            v["reabierto_ok"] = True
            if v["pr"] not in reabiertos:
                reabiertos.add(v["pr"])
                v["estado"] = "nuevo"
        # 4-nov: «prompt_nova» (solo Juan) deja salir un PR frenado por el presupuesto del prompt de Nova, aunque el registro ya
        # se haya reabierto antes con un ok_juan del operador (reabierto_ok es de una sola vez y lo dejaría «humano» para siempre)
        if okp[v["pr"]].get("prompt_nova") and v.get("estado") == "humano" and not v.get("reabierto_prompt") \
                and any("prompt de Nova" in x for x in v.get("motivos_gate") or []):
            v["reabierto_prompt"] = True
            if v["pr"] not in reabiertos:
                reabiertos.add(v["pr"])
                v["estado"] = "nuevo"
    # 7-nov (B89): un PR reabierto con OK empieza con los intentos de CI y de conflicto en cero (communities#1928 volvió a
    # «humano» en la misma pasada del 6-nov porque _ci_por_pr seguía en 2)
    # rev2: UNA vez por aprobación. La entrada de ok-juan-prs.json queda para siempre y cada registro nuevo del PR que vuelve a
    # «humano» se reabre: si se reiniciara cada vez, un CI que sigue en rojo reencolaría sin fin (2 tarjetas por vuelta)
    reiniciados = est.setdefault("_ci_reiniciado_ok", {})
    for u in reabiertos:
        marca = str((okp.get(u) or {}).get("at") or "")
        if u in reiniciados and reiniciados[u] == marca:
            continue
        reiniciados[u] = marca
        for k in ("_ci_por_pr", "_conflictos_por_pr"):
            (est.get(k) or {}).pop(u, None)
    d = json.loads(subprocess.run(["hermes", "kanban", "list", "--json"], capture_output=True, text=True, env=kr.ENV).stdout)
    d = d.get("tasks", d) if isinstance(d, dict) else d
    # 7-nov (B89): pasos nuevos antes del recorrido, cada uno con su try: un error no tumba la pasada. (b) registros para los PRs
    # de ok-juan-prs.json sin tarjeta; (c) tarjetas «actualizar con main» cuando se borra una línea de main-rojo; (a) el rescate
    # diario (lo que se reevalúa vuelve a «nuevo» y sale en esta misma pasada).
    for paso, fn in (("registros de ok-juan", lambda: registrar_ok_sin_registro(est, okp)),
                     ("main-rojo", lambda: [actualizar_con_main(est, r, p, DRY) for r, p in main_rojo_borrados(est).items()])):
        try:
            fn()
        except Exception as ex:
            print(f"merge-auto: falló el paso {paso} ({type(ex).__name__}: {str(ex)[:200]})")
    r_ = est.get("_rescate") if isinstance(est.get("_rescate"), dict) else {}
    if "--rescate" in sys.argv or time.time() - int(r_.get("ultimo") or 0) > RESCATE_CADA_S:
        est["_rescate"] = {"ultimo": int(time.time())}
        try:
            rescate(est, DRY or RESCATE_DRY_F.exists() or not r_.get("ultimo"))
        except Exception as ex:
            print(f"merge-auto: el rescate falló ({type(ex).__name__}: {str(ex)[:200]})")
            avisar(f"⚠️ merge-auto: el rescate diario falló ({type(ex).__name__}: {str(ex)[:200]}). La pasada sigue; se reintenta mañana.",
                   donde="infra")
        if "--rescate" in sys.argv:   # a mano: solo el rescate; lo reevaluado lo toma la pasada siguiente del timer
            if not DRY:
                EST_F.write_text(json.dumps(est, indent=1))
            return
    # 26-nov: la conciliación (solo contabilidad) como mucho cada CONCILIAR_CADA_S; la marca se pone aunque falle (reintenta a
    # los 30 min, no en cada pasada). Se guarda con el resto, abajo; en DRY solo imprime
    c_ = est.get("_conciliar") if isinstance(est.get("_conciliar"), dict) else {}
    if time.time() - int(c_.get("ultimo") or 0) >= CONCILIAR_CADA_S:
        try:
            n_ = conciliar(est, DRY)
            if not DRY:
                est["_conciliar"] = {"ultimo": int(time.time()), "cambios": len(n_)}
        except Exception as ex:
            print(f"merge-auto: conciliación: no cambié nada, falló ({type(ex).__name__}: {str(ex)[:200]})")
            if not DRY:
                est["_conciliar"] = {"ultimo": int(time.time()), "error": f"{type(ex).__name__}: {str(ex)[:200]}"}
    if not DRY:   # que las tarjetas y los PRs cerrados recién no se repitan si la pasada se corta más abajo
        EST_F.write_text(json.dumps(est, indent=1))
    d = list(d) + [{"id": k, "status": "done", "completed_at": int(v.get("creado_at") or time.time()), "title": v.get("titulo") or "",
                    "result": v.get("pr") or ""} for k, v in est.items()
                   if isinstance(v, dict) and v.get("sin_tarjeta") and v.get("estado") not in FINALES]
    ap = fd.leer("specs").get("approver")
    for t in sorted(d, key=lambda t: t.get("completed_at") or 0):
        cid, ti = t["id"], t.get("title") or ""
        # los [impacto nova] también entran: adaptan Nova a cambios ya mergeados en otros repos (16-oct)
        if t.get("status") != "done" or (t.get("completed_at") or 0) < ACTIVO_DESDE or ti.startswith(("[revisar", "[spec ")):
            continue
        e = est.setdefault(cid, {"estado": "nuevo", "titulo": ti[:120]})
        if e["estado"] in FINALES:
            continue
        m = re.search(r"https://github\.com/(\S+?/\S+?)/pull/(\d+)", t.get("result") or "")
        if not m:
            e["estado"] = "sin_pr"; continue
        repo_full, num = m.group(1), m.group(2)
        url = f"https://github.com/{repo_full}/pull/{num}"
        e.update(pr=url, repo=repo_full)
        # 17-nov (plan v3 §2.3 d y §4.2): PR del monorepo → guardia_mono(). Hasta la etapa 3 nunca sigue de acá: «humano», con
        # un aviso a Juan en #infra por PR (y otro si después recibe su OK en ok-juan-prs.json: en esta etapa el OK no mergea).
        # La guardia falla cerrada. En DRY solo imprime (ni aviso ni cambios en el registro).
        if es_mono(repo_full):
            try:
                g = guardia_mono(num, url)
            except Exception as ex:
                g = {"apps": [], "critico": False, "migraciones": [], "prompt": None, "humano": True, "estado_pr": None,
                     "motivo": f"la guardia del monorepo falló ({type(ex).__name__}: {str(ex)[:150]}): lo revisa Juan"}
            print(f"{cid} monorepo {url} · {ti[:60]}\n   guardia: {'humano' if g.get('humano', True) else 'sigue'} · "
                  f"apps={','.join(a or 'raíz' for a in g.get('apps') or [])} crítico={bool(g.get('critico'))} · {g['motivo'][:300]}")
            if g.get("humano", True):
                mono = {k: g.get(k) for k in ("apps", "critico", "migraciones", "prompt")}
                if DRY:
                    print("   [en seco] quedaría «humano» y avisaría a Juan en #infra")
                    continue
                if g.get("estado_pr") == "CLOSED":
                    e.update(estado="cerrado", motivo="monorepo: el PR se cerró sin mergear", mono=mono)
                    continue
                if g.get("estado_pr") == "MERGED":
                    e.update(estado="humano", motivo="monorepo: lo mergeó una persona; merge-auto no sigue su deploy en la etapa "
                             f"{MERGE_MONO_ETAPA}", mono=mono)
                    continue
                avisos = [v.get("aviso_mono") for v in est.values()
                          if isinstance(v, dict) and v.get("pr") == url and v.get("aviso_mono")]
                ok_j = bool(e.get("ok_juan"))
                marca = avisos[-1] if avisos else True
                if not avisos or (ok_j and "ok_juan" not in avisos):
                    avisar(texto_aviso_mono(g, ti, url, ok_j), mention=ap, donde="infra")
                    marca = "ok_juan" if ok_j else True
                e.update(estado="humano", motivo=g["motivo"][:300], mono=mono, aviso_mono=marca)
                if g.get("critico"):
                    e["nivel"] = "critico"
                continue
            # etapa 3 (inalcanzable con MERGE_MONO_ETAPA = 1): sigue el camino normal con las reglas de la app. La regla queda
            # en el registro: motivos_para_no_salir la usa para el freno del prompt de nova y frena si falta
            e["mono_regla"] = (g.get("apps") or [""])[0]
        if repo_full.split("/")[-1] == "frontend-library" and e.get("estado") in ("mergeado", "npm_pendiente"):
            # 19-oct: el flujo de la librería se cortaba después del merge y las apps nunca se actualizaban: #147 (pasada cortada;
            # al retomar solo esperaba workflows) y #152 (npm tardó más de 40 min en servir la versión). Se retoma acá: release
            # publicada -> npm la sirve -> PR de versión y deploy en cada app. A npm se lo espera hasta 12 h desde el merge.
            if DRY:
                print(f"   retomaría frontend-library ({e.get('estado')}) en las apps"); continue
            ver = e.get("lib_ver") or version_de_release(ti, int(e.get("merged_at") or 0))
            if not ver:
                e["estado"] = "humano"
                avisar(f"⚠️ frontend-library: el merge de {url} no tiene release publicada y las apps no se actualizaron. "
                       "Hay que publicar la versión a mano.", mention=ap, donde="infra")
                continue
            if not rp.esperar_npm(ver, max_min=1):
                if time.time() - int(e.get("merged_at") or time.time()) > 12 * 3600:
                    e.update(estado="deploy_fallo", deploy=f"npm no sirvió frontend-library {ver} en 12 h")
                    avisar(f"⚠️ npm no sirve frontend-library {ver} después de 12 h: las apps no se actualizaron. {url}",
                           mention=ap, donde="infra")
                else:
                    e.update(estado="npm_pendiente", lib_ver=ver)
                continue
            r = libreria_en_apps(ver, ti[:80])
            bien = "→ success" in r
            e.update(estado="en_produccion" if bien else "deploy_fallo", deploy=r[:600])
            registrar(cid, ti, url, repo_full, e.get("nivel") or "?", r, bien, est)
            avisar((f"🚀 **En producción**: {ti[:100]}\n{url}\n{r[:500]}") if bien else
                   (f"⚠️ Mergeado pero el deploy tuvo problemas: {ti[:100]}\n{url}\n{r[:500]}"), mention=None if bien else ap,
                   donde="listos" if bien else "infra")
            EST_F.write_text(json.dumps(est, indent=1))
            continue
        j, ci_est, malos = ci(repo_full, num)
        if e.get("estado") == "mergeado" and j.get("state") == "MERGED":
            # lo mergeamos nosotros y el deploy quedó sin verificar (pasada cortada): se termina de verificar
            if DRY:
                print("   verificaría el deploy del merge"); continue
            r = esperar_workflows(repo_full, num) if repo_full.split("/")[-1] not in rp.APPS else (e.get("deploy") or "sin dato de deploy")
            bien = "→ success" in r
            e.update(estado="en_produccion" if bien else "deploy_fallo", deploy=r[:600])
            registrar(cid, ti, url, repo_full, e.get("nivel") or "?", r, bien, est)
            avisar((f"🚀 **En producción**: {ti[:100]}\n{url}\n{r[:400]}") if bien else
                   (f"⚠️ Mergeado pero el deploy tuvo problemas: {ti[:100]}\n{url}\n{r[:400]}"), mention=None if bien else ap,
                   donde="listos" if bien else "infra")
            EST_F.write_text(json.dumps(est, indent=1))
            continue
        if j.get("state") == "CLOSED":
            e["estado"] = "cerrado"   # lo cerró una persona sin mergear
            continue
        if j.get("state") == "MERGED":
            if DRY:   # 7-nov (B89, rev2): --dry no escribe produccion.jsonl (la pasada real lo volvía a escribir: duplicado)
                print("   registraría el merge de una persona")
                continue
            # lo mergeó una persona: igual es trabajo de la fábrica que sale a producción; se verifica el deploy y se registra
            r = esperar_workflows(repo_full, num, max_min=5) if repo_full.split("/")[-1] not in rp.APPS else "mergeado por una persona (deploy fuera de merge-auto)"
            e.update(estado="en_produccion", deploy=("mergeado por una persona · " + r)[:600])
            registrar(cid, ti, url, repo_full, "persona", e["deploy"], True, est)
            continue
        try:
            gk = json.loads((ST / "gatekeeper" / f"{cid}.json").read_text())
        except Exception:
            gk = {}
        if not gk:   # 7-nov (B89-bis, H1): tarjeta de vps2/vps3; su Gatekeeper quedó allá, pero un crítico se ve en la cola
            gk = gk_de_la_cola(t.get("result") or "")
        nivel, motivos = nivel_actual(gk)
        e["nivel"] = nivel
        print(f"{cid} {nivel:7} CI={ci_est:9} {url} · {ti[:60]}")
        if repo_full.split("/")[-1] in REPOS_CRITICOS:   # wapi, wapi-gateway y wapi-go: nunca salen solos, ni con autorización
            if not e.get("aviso_critico"):
                avisar(f"🔴 **Repo crítico, para Juan**: {ti[:100]}\n{url}\nwapi, wapi-gateway y wapi-go nunca se mergean ni se despliegan solos: "
                       "revisalo y mergealo vos.", mention=ap)
                e["aviso_critico"] = True
            e.update(estado="humano", nivel="critico"); continue
        if repo_full.split("/")[-1] in REPOS_SOLO_PERSONA:   # 22-oct: wha-link, siempre a una persona (Horacio o Juan)
            nivel = max(nivel if nivel in NIVELES else "alto", "alto", key=NIVELES.index)
            revisor = REPOS_SOLO_PERSONA[repo_full.split("/")[-1]]
            if not e.get("aviso_persona"):
                if DRY:
                    print(f"   pediría revisión a @{revisor} en el PR")
                else:
                    rc, o = kr.publish(["gh", "pr", "edit", num, "-R", repo_full, "--add-reviewer", revisor])
                    if rc != 0:
                        print(f"   no pude pedir revisión a @{revisor}: {o.strip()[-200:]}")
                quien, antes, despues = AVISO_PERSONA.get(repo_full.split("/")[-1], AVISO_PERSONA["wha-link"])
                avisar(f"🟠 **{quien}** ({nivel}): {ti[:100]}\n{url}\n{antes}Pedí revisión a @{revisor} en GitHub. {despues}",
                       mention=ap)
                e["aviso_persona"] = True
            e.update(estado="humano", nivel=nivel); continue
        if repo_full.split("/")[-1] == "frontend-library" and nivel in ("bajo", "medio"):
            nivel = "alto"   # la librería sale a TODAS las apps al mergear (release + bump): siempre segundo revisor
        if not e.get("ok_juan"):   # la autorización de Juan es del PR, no de la tarjeta: la heredan los reintentos (17-oct, #1685)
            e["ok_juan"] = next((v.get("ok_juan") for v in est.values() if isinstance(v, dict) and v.get("pr") == url and v.get("ok_juan")), None)
        if nivel == "critico" and e.get("ok_juan"):
            nivel = "alto"   # Juan autorizó este crítico: sigue el camino del alto (segundo revisor + CI verde)
        if nivel == "critico":
            avisar(f"🔴 **Crítico, para Juan**: {ti[:100]}\n{url}\nPor qué: " + "; ".join(motivos)[:500]
                   + "\nMergealo vos (o decime y lo hago).", mention=ap)
            e["estado"] = "humano"; continue
        # 21-oct (auditoría de Horacio): gate único antes de gastar el segundo revisor y antes del merge; vale para los dos
        # caminos (alto con segundo revisor, bajo/medio directo). Reemplaza al freno de QA suelto (qa_en_rojo).
        # 21-oct (revisión de g1): el gate hace varias llamadas a gh por PR (pr list, issue view, api) y lee estado.json, que
        # todavía no escribe nadie; sh() no ataja TimeoutExpired y un json raro lanza. Sin esto, una excepción tumbaba la pasada
        # entera (ningún PR salía y merge-auto.json no se guardaba). Si falla, ESTE PR espera y los demás siguen.
        try:
            gate = motivos_para_no_salir(cid, e, j, gk, j.get("body") or "", est=est, nivel=nivel)
        except Exception as ex:
            gate = [f"{ESPERA}el gate falló ({type(ex).__name__}: {str(ex)[:150]}); se reintenta en la pasada siguiente"]
            if not e.get("aviso_gate_error"):
                avisar(f"⚠️ merge-auto: el gate falló en {url} ({type(ex).__name__}: {str(ex)[:200]}). El PR espera; se reintenta "
                       f"en cada pasada. {ti[:80]}", donde="infra")
                e["aviso_gate_error"] = True
        duros = [x for x in gate if not x.startswith((ESPERA, REVISAR))]
        revisar = [x[len(REVISAR):] for x in gate if x.startswith(REVISAR)]
        gate = [x for x in gate if not x.startswith(REVISAR)]
        if revisar and nivel != "alto" and not duros:
            print("   sube a segundo revisor: " + "; ".join(revisar)[:300])
            e["motivos_revisar"] = revisar
            nivel = "alto"
        if duros:
            e["motivos_gate"] = duros
            print("   queda para Juan: " + "; ".join(duros)[:400])
            if not e.get("aviso_gate"):
                avisar(f"🟠 **Queda para Juan** ({nivel}): {ti[:100]}\n{url}\nPor qué: " + "; ".join(duros)[:600]
                       + "\nSi está bien así, autorizalo (ok_juan) o quitá la marca.", mention=ap)
                e["aviso_gate"] = True
            e["estado"] = "humano"; continue
        if gate:
            e["espera_gate"] = gate
            print("   espera: " + "; ".join(x[len(ESPERA):] for x in gate)[:400])
            deps_ext = [x[len(ESPERA):] for x in gate if x.startswith(ESPERA + "depende de")]
            if deps_ext and not e.get("aviso_deps"):
                avisar(f"⏳ {url} espera a que salga lo que declara en '## Depende de': " + "; ".join(deps_ext)[:400]
                       + f". Sale solo cuando esté mergeado. {ti[:80]}", donde="infra")
                e["aviso_deps"] = True
            continue
        e.pop("espera_gate", None)
        if nivel == "alto" and not e.get("segunda_ok"):
            if DRY:
                print("   haría la segunda revisión IA"); continue
            ok, rev = segunda_revision(repo_full, num, ti)
            e["segunda_rev"] = rev[-800:]
            if not ok:
                avisar(f"🟠 **Alto, el segundo revisor pide cambios** — queda para Juan: {ti[:100]}\n{url}\n{rev[-700:]}", mention=ap)
                e["estado"] = "humano"; continue
            e["segunda_ok"] = True
        if ci_est == "corriendo":
            continue
        # 21-oct: un conflicto no es un CI en rojo. Los PR [impacto nova] tocan casi todos system_prompt.py y registry.py: al salir
        # uno, los demás quedan en conflicto, gastaban los 2 intentos de CI y terminaban «para Juan» (826-842 el 21-oct).
        # Los conflictos tienen su propio contador y tope (MAX_CONFLICTOS); un CI en rojo de verdad sigue con 2.
        # 7-nov (B89): en conflicto el CI que trae es viejo (accounts#1261 y #1271 fueron a «humano» por un rojo de main del 28-oct
        # en vez de recibir la tarjeta de conflicto): primero se resuelve el conflicto, con su propio contador
        solo_conflicto = j.get("mergeable") == "CONFLICTING"
        if j.get("mergeable") == "CONFLICTING":
            ci_est, malos = "rojo", ["conflicto con main: actualiza la rama con origin/main (merge o rebase) y resuelve los conflictos"]
        if ci_est == "rojo" and not solo_conflicto and j.get("mergeable") != "CONFLICTING":
            heredadas = fallas_heredadas_de_main(repo_full, num)
            if heredadas:   # B50: el rojo es de main; espera a que main se arregle, sin gastar intentos
                e["espera"] = [f"CI en rojo solo por tests que ya fallan en main: {', '.join(heredadas)[:200]}"]
                if not e.get("aviso_main_rojo"):
                    avisar(f"⏸️ CI en rojo en {url} solo por tests que ya fallan en main ({', '.join(heredadas)[:160]}): no creo tarjeta, "
                           f"espera a que se arregle main. {ti[:80]}", donde="infra")
                    e["aviso_main_rojo"] = True
                continue
        if ci_est == "rojo" and e.get("sin_tarjeta"):   # 7-nov (B89): sin tarjeta no hay encargo que devolver al programador
            avisar(f"⚠️ {'Conflicto con main' if solo_conflicto else 'CI en rojo'} en {url} ({', '.join(malos)[:150]}): el PR no tiene "
                   f"tarjeta (registro de ok-juan-prs.json), queda para Juan. {ti[:80]}", mention=ap, donde="infra")
            e["estado"] = "humano"; continue
        if ci_est == "rojo":
            ci_pr = est.setdefault("_conflictos_por_pr" if solo_conflicto else "_ci_por_pr", {})   # por PR (cada intento es otra tarjeta)
            tope = MAX_CONFLICTOS if solo_conflicto else 2
            if int(ci_pr.get(url) or 0) < tope and not DRY:
                nuevo = devolver_por_ci(t, repo_full, num, malos)
                if nuevo:
                    ci_pr[url] = int(ci_pr.get(url) or 0) + 1
                    e["ci_intentos"] = ci_pr[url]
                    e["estado"] = "cerrado"   # sigue la tarjeta nueva (misma rama y mismo PR): la toma esta misma lógica al terminar
                    e["siguio_en"] = nuevo
                    avisar(f"🔁 {'Conflicto con main' if solo_conflicto else 'CI en rojo'} en {url} ({', '.join(malos)[:120]}): lo devuelvo al "
                           f"programador (intento {e['ci_intentos']}/{tope}, tarjeta `{nuevo}`). {ti[:80]}", donde="infra")
                    continue
            avisar(f"⚠️ {'Conflicto con main' if solo_conflicto else 'CI en rojo'} en {url} ({', '.join(malos)[:150]}) después de {tope} intentos: "
                   f"queda para Juan. {ti[:80]}", mention=ap, donde="infra")
            e["estado"] = "humano"; continue
        ok, pend = deps_listas(cid, est)
        if not ok:
            e["espera"] = pend; continue
        repo = repo_full.split("/")[-1]
        if deploy_ledger.en_curso(repo):
            continue   # cola de merges: el repo está desplegando
        if DRY:
            print(f"   MERGEARÍA y desplegaría ({nivel})"); continue
        sh("gh", "pr", "ready", num, "-R", repo_full)
        rc, o = kr.publish(["gh", "pr", "merge", num, "-R", repo_full, "--merge", "--admin", "--match-head-commit", j.get("headRefOid", "")])
        if rc != 0:
            ci_pr = est.setdefault("_conflictos_por_pr", {})
            if re.search(r"conflict|not mergeable|merge commit cannot be cleanly created", o, re.I) and int(ci_pr.get(url) or 0) < MAX_CONFLICTOS \
                    and not e.get("sin_tarjeta"):
                nuevo = devolver_por_ci(t, repo_full, num, ["conflicto con main: actualiza la rama con origin/main y resuelve los conflictos"])
                if nuevo:
                    ci_pr[url] = int(ci_pr.get(url) or 0) + 1
                    e.update(estado="cerrado", siguio_en=nuevo)
                    avisar(f"🔁 {url} tiene conflictos con main: lo devuelvo al programador para actualizar la rama (tarjeta `{nuevo}`).", donde="infra")
                    continue
            avisar(f"No pude mergear {url}: {o.strip()[-250:]}", donde="infra")
            e["estado"] = "humano"; continue
        e.update(estado="mergeado", merged_at=int(time.time()))
        EST_F.write_text(json.dumps(est, indent=1))
        archivos = [f["path"] for f in j.get("files") or []]
        try:
            if repo == "frontend-library":
                ver = rp.release_libreria(ti[:80], kr.publish)
                e["lib_ver"] = ver
                EST_F.write_text(json.dumps(est, indent=1))   # si la pasada se corta, el bloque de arriba sabe qué versión retomar
                r = libreria_en_apps(ver, ti[:80])
            elif repo in rp.APPS:
                r = rp.release_y_deploy_app(repo, archivos, ti[:80], kr.publish)
            else:
                r = esperar_workflows(repo_full, num)
        except Exception as ex:
            r = f"error: {str(ex)[:300]}"
            mv = re.search(r"npm no sirve (\S+) después", str(ex)) if repo == "frontend-library" else None
            if mv:
                # la versión ya está publicada: la retoma el bloque de arriba en las próximas pasadas, cuando npm la sirva
                e.update(estado="npm_pendiente", lib_ver=mv.group(1), deploy=r)
                avisar(f"⏳ npm todavía no sirve frontend-library {mv.group(1)}: actualizo las apps cuando aparezca "
                       f"(se reintenta en cada pasada, hasta 12 h). {url}", donde="infra")
                EST_F.write_text(json.dumps(est, indent=1))
                continue
        bien = "→ success" in r or "nada desplegable" in r   # docs/tests: no hay nada que desplegar, el merge es la salida
        if not bien:
            r2 = reintentar_deploy(r)
            if r2:
                r, bien = r + "\nReintento de los jobs fallidos: " + r2, "→ success" in r2
        e.update(estado="en_produccion" if bien else "deploy_fallo", deploy=r[:600])
        registrar(cid, ti, url, repo_full, nivel, r, bien, est)
        kr.traza("merge-auto", "produccion" if bien else "persona", "desplegada" if bien else "deploy con problemas", tarjeta=cid, nivel=nivel)
        if bien:
            avisar(f"🚀 **En producción** ({nivel}): {ti[:100]}\n{url}\n{r[:500]}")
            avisar_pedido(ti, "Ya está en producción: " + re.sub(r"^\[[^\]]+\]\s*", "", ti)[:120] + ".")
        else:
            avisar(f"⚠️ Mergeado pero el deploy tuvo problemas: {ti[:100]}\n{url}\n{r[:500]}", mention=ap, donde="infra")
        EST_F.write_text(json.dumps(est, indent=1))
    if not DRY:
        EST_F.write_text(json.dumps(est, indent=1))


if __name__ == "__main__":
    if "--pr-mono" in sys.argv:
        # 17-nov (plan v3 §4.2 y §4.10 punto 6): `merge-auto.py --pr-mono <url del PR del monorepo>` (fuerza --dry) imprime lo
        # que diría guardia_mono() y el aviso que recibiría Juan, y sale. Solo lee GitHub (y, si toca el prompt de Nova, hace
        # fetch del PR en ~/repos/ro/Funnelchat para medirlo). No toca merge-auto.json.
        resto = [a for a in sys.argv[sys.argv.index("--pr-mono") + 1:] if not a.startswith("--")]
        mu = re.fullmatch(r"(?:https://github\.com/([\w.-]+/[\w.-]+)/pull/)?#?(\d+)/?", resto[0] if resto else "")
        if not mu or (mu.group(1) and not es_mono(mu.group(1))):
            sys.exit(f"uso: merge-auto.py --pr-mono https://github.com/{MONO}/pull/<n>")
        url_ = f"https://github.com/{MONO}/pull/{mu.group(2)}"
        g_ = guardia_mono(mu.group(2), url_)
        print(json.dumps(g_, ensure_ascii=False, indent=1))
        print("\n" + texto_aviso_mono(g_, "(--pr-mono)", url_))
        sys.exit(0)
    if "--repetir-qa" in sys.argv or "--qa-de" in sys.argv:
        # 7-nov (B89): `merge-auto.py [--dry] --repetir-qa <url del PR>…` (acción del operador; ver repetir_qa_cli) y
        # `merge-auto.py --dry --qa-de <url del PR>…` (solo lectura; ver qa_de_cli)
        urls = [a for a in sys.argv[1:] if re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+", a)]
        if "--qa-de" in sys.argv:
            if not DRY:
                sys.exit("--qa-de solo corre con --dry")
            qa_de_cli(urls)
        else:
            repetir_qa_cli(urls)
        sys.exit(0)
    if "--huecos" in sys.argv:
        # 21-oct: `merge-auto.py --dry --huecos <url del PR>` lista los huecos que declara el PR y la issue que crearía
        if not DRY:
            sys.exit("--huecos solo corre con --dry (las issues las crea registrar() con state/crear-huecos)")
        mu = re.search(r"github\.com/(\S+?/\S+?)/pull/(\d+)", " ".join(sys.argv))
        if not mu:
            sys.exit("uso: merge-auto.py --dry --huecos https://github.com/<org>/<repo>/pull/<n>")
        rc, b = sh("gh", "pr", "view", mu.group(2), "-R", mu.group(1), "--json", "body", "--jq", ".body")
        hs = huecos_del_body(b if rc == 0 else "")
        print(f"{len(hs)} hueco(s) en {mu.group(0)}")
        crear_huecos(mu.group(1), mu.group(2), hs)
        sys.exit(0)
    if "--conciliar" in sys.argv:
        # 26-nov: `merge-auto.py [--dry] --conciliar` corre solo la conciliación (ver conciliar()), sin el límite de 30 min, y
        # sale. Toma el mismo lock que la pasada del timer (arriba): nunca se pisan. Con --dry no escribe nada.
        est_ = json.loads(EST_F.read_text()) if EST_F.exists() else {}
        cambios_ = conciliar(est_, DRY)
        if not DRY:
            est_["_conciliar"] = {"ultimo": int(time.time()), "cambios": len(cambios_), "a_mano": True}
            EST_F.write_text(json.dumps(est_, indent=1))
        sys.exit(0)
    if "--main-rojo-borrado" in sys.argv:
        # 7-nov (B89): acción única. `merge-auto.py [--dry] --main-rojo-borrado <repo> "<parte del nombre del check>"...` hace lo
        # mismo que borrar esas líneas de state/main-rojo/<repo>.txt: para las que se borraron antes de que existiera la foto
        # (accounts, 30-oct) o para un rojo de main que nunca se anotó (communities, resolveTimezone del 4 y 5-nov).
        resto = [a for a in sys.argv[sys.argv.index("--main-rojo-borrado") + 1:] if not a.startswith("--")]
        if len(resto) < 2:
            sys.exit('uso: merge-auto.py [--dry] --main-rojo-borrado <repo> "<parte del nombre del check>"...')
        est_ = json.loads(EST_F.read_text()) if EST_F.exists() else {}
        hechas_ = actualizar_con_main(est_, resto[0], resto[1:], DRY)
        print(f"{len(hechas_)} tarjeta(s) «actualizar con main»{' (en seco)' if DRY else ''}")
        if not DRY:
            EST_F.write_text(json.dumps(est_, indent=1))
        sys.exit(0)
    main()
