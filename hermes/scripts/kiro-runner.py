#!/usr/bin/env python3
"""Ejecutor del pipeline 24/7 de Hermes (servicio sin LLM). Kiro hace el trabajo; este script orquesta.

  - Toma las tarjetas listas de kiro-coder / kiro-revisor (las crea el vigilante github-watch.py).
  - Implementar: Kiro claude-opus-5.5 programa (kiro-delegate.mjs). Gates, commit y cierre: este script.
  - Revisar: Kiro gpt-5.6-terra (otra familia de modelo) en solo lectura. Máximo 3 rondas.
  - Checkouts compartidos (conversations, accounts, communities: el contenedor monta una sola copia):
    nunca dos tareas a la vez en el mismo checkout. La tarjeta trae "PREPARAR: shared <repo> <rama>" y
    aquí se deja el checkout limpio en esa rama, desde la base del día (con su línea base de tests).
  - Sin push si existe ~/pipeline/state/no-push: el arreglo queda en la rama local + un .patch en
    ~/pipeline/entregas/. Las revisiones de PRs de compañeros sí se publican (son comentarios, no código).
  - Avisa por Discord (hermes send): cuando empieza una tarea, en cada ronda y al terminar o bloquearse.
Modo: echo kiro|claude|auto > ~/pipeline/state/force-mode (kiro, también sin el archivo = Kiro ejecuta todo; claude = no
toma tarjetas nuevas). 23-nov: coder y revisor se jubilaron (nadie los despacha): ninguna tarjeta vuelve a ellos.
Una sola tarjeta: kiro-runner.py --once <id>.
"""
import sys
import hashlib, inspect, json, os, re, signal, socket, subprocess, threading, time, traceback
from pathlib import Path

HOME = Path.home()
STATE = HOME / "pipeline" / "state"
LIMITS = STATE / "limits.json"
LOG = HOME / "pipeline" / "kiro-runner.log"
ENTREGAS = HOME / "pipeline" / "entregas"
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin", "HERMES_PROFILE": "kiro-runner"}
if (HOME / ".fc_secrets").exists():
    for l in (HOME / ".fc_secrets").read_text().splitlines():
        m = re.match(r"export (\w+)=(.*)", l)
        if m:
            ENV[m.group(1)] = m.group(2)
# 17-nov (plan v3 §2.3): los hooks de husky del monorepo no corren en los commits del runner ni del agente.
ENV["HUSKY"] = "0"
# 17-nov (plan v3 §2.1): apps_mono.py (igual en los 3 VPS) dice qué reglas están cortadas y si se pueden trabajar. Se importa
# como módulo (aquí o desde merge-auto, que pone ~/.hermes/scripts en sys.path) o, si no, desde la carpeta de este archivo.
# Sin el módulo, toda regla cortada (CORTADAS_RESPALDO) es pausa: nada del monorepo se trabaja y los clones viejos no se tocan.
try:
    import apps_mono as am
except Exception:
    try:
        import importlib.util as _ilu_am
        _spec_am = _ilu_am.spec_from_file_location("apps_mono", Path(__file__).with_name("apps_mono.py"))
        am = _ilu_am.module_from_spec(_spec_am)
        _spec_am.loader.exec_module(am)
        sys.modules.setdefault("apps_mono", am)
    except Exception:
        am = None
MONO = "Funnelchat20/Funnelchat"
CORTADAS_RESPALDO = {"accounts", "conversations", "communities", "super-agents", "nova", "stats", "wha-link", "wapi-go",
                     "webhook-service", "frontend-library", "platform-gate", "wapi-gateway"}   # 17-nov: solo si falta apps_mono; las 12 de repos.json (ac20247d15)
DELEGATE = HOME / "claude-model-gateway" / "kiro-delegate.mjs"
FC = HOME / "Funnelchat"
SHARED = {"conversations": FC / "conversations", "accounts": FC / "accounts", "communities": FC / "communities"}
MAP = {"coder": "kiro-coder", "revisor": "kiro-revisor"}
BACK = {v: k for k, v in MAP.items()}
CONCURRENCY = 5   # KVM 8 con créditos de CPU de Hostinger: base 60% = 4,8 vCPU sostenidas (16-oct)
FIVE_H_LIMIT, WEEK_LIMIT = 80, 95
MAX_ROUNDS = 3
MAX_HEAVY = 7   # tareas a la vez en repos fcdev (una por slot); la CPU la cuida suite-regression.sh (SUITE_MAX=2 suites a la vez)
SLOTS_F = HOME / "pipeline" / "slots.json"   # slots de conversations/accounts (~/pipeline/slot.py, 16-oct)
SHARED_POR_RUTA = {str(v): k for k, v in SHARED.items()}
PRIORIDAD_F = HOME / "pipeline" / "state" / "prioridad-repos.json"   # ["accounts"]: esos repos se toman primero (Juan, 28-oct)


def repo_prioritario(t):
    """1 si la tarjeta es de un repo prioritario: implementación en su checkout o spec/pedido con «repo#N» en el título."""
    try:
        repos = set(json.loads(PRIORIDAD_F.read_text()))
    except Exception:
        return 0
    titulo = t.get("title") or ""
    if titulo.startswith("[impacto"):   # análisis de Nova sobre un PR de ese repo: no es trabajo del repo
        return 0
    ws = SHARED_POR_RUTA.get(str(t.get("workspace_path") or "").rstrip("/"))
    return int(ws in repos or any(re.search(rf"\b{re.escape(r)}#\d+", titulo) for r in repos))


# Reparto entre VPS (Juan, 28-oct): una sola cola (el kanban del principal) y cada VPS programa sus repos.
# state/reparto.json, igual en todos: {"principal": "jerry-3", "repos": {"accounts": "jerry-3", "conversations": "jerry-4"},
# "resto": "jerry-2"}. En los satélites `hermes kanban` va por ssh al principal (envoltorio en ~/.local/bin/hermes).
# Sin el archivo, este runner es el único y toma todo, como antes.
REPARTO_F = HOME / "pipeline" / "state" / "reparto.json"
SATELITE_F = HOME / "pipeline" / "state" / "satelite"   # lo pone preparar-satelite.sh: sin reparto legible, no toma nada
HOST = socket.gethostname()
WT_REPO = {"nova-wt": "nova", "sa-wt": "super-agents", "fl-wt": "frontend-library", "frontend-library-wt": "frontend-library",
           "wapi-wt": "wapi", "wapi-gateway-wt": "wapi-gateway", "wha-link-wt": "wha-link",
           "funnelchat-mobile-wt": "funnelchat-mobile"}   # 6-nov (B88): la app móvil entra al alcance
# Specs, pedidos, impacto en Nova, revisiones, feedback y reuniones usan specs.json, pedidos.json y los hilos del principal.
DEL_PRINCIPAL = ("[spec", "[pedido-", "[impacto", "[revisar", "[feedback", "[reunion")


_reparto_aviso = [0.0]


def reparto():
    """None: no hay reparto (una sola máquina, como antes). "roto": el archivo existe pero no se entiende; entonces nadie
    toma tarjetas nuevas ni reclama huérfanas, para no pisar a otra máquina."""
    if not REPARTO_F.exists():
        return None
    try:
        d = json.loads(REPARTO_F.read_text())
        if isinstance(d, dict) and d.get("principal"):
            hosts = {d["principal"], d.get("resto"), *(d.get("repos") or {}).values()}
            for c in d.get("compartir") or []:
                for v in (c.get("repos") or {}).values():
                    hosts.update(v if isinstance(v, list) else [v])
            if HOST not in hosts and time.time() - _reparto_aviso[0] > 3600:
                _reparto_aviso[0] = time.time()
                log(f"reparto.json no le asigna nada a {HOST}: no tomo tarjetas")
            return d
    except Exception:
        pass
    if time.time() - _reparto_aviso[0] > 3600:
        _reparto_aviso[0] = time.time()
        log("reparto.json ilegible: no tomo tarjetas nuevas hasta que se arregle")
    return "roto"


def es_principal():
    r = reparto()
    if isinstance(r, dict):
        return r["principal"] == HOST
    return not SATELITE_F.exists()


def repo_de(t):
    """Repo de la tarjeta según su workspace en el kanban (~/Funnelchat/<repo>, ~/repos/<repo>-wt/...); None si no es de un repo."""
    try:
        partes = Path(str(t.get("workspace_path") or "").rstrip("/")).relative_to(HOME).parts
    except ValueError:
        return None
    # 17-nov (plan v3 §4.6): en el monorepo el «repo» es la regla (el repo viejo de la app): worktrees
    # ~/repos/Funnelchat-wt/<regla>/<nombre>/<destino> y, desde la etapa 2, ~/Funnelchat/mono-wt/<app>[-slot<k>]/…
    if len(partes) >= 3 and partes[0] == "repos" and partes[1] == "Funnelchat-wt":
        return partes[2]
    if len(partes) >= 3 and partes[0] == "Funnelchat" and partes[1] == "mono-wt":
        return regla_de_app(partes[2].split("-slot")[0])
    if len(partes) >= 2 and partes[0] == "Funnelchat":
        return partes[1].removesuffix("-worktrees")
    if len(partes) >= 2 and partes[0] == "repos" and partes[1] != "ro":
        return WT_REPO.get(partes[1], partes[1].removesuffix("-wt"))
    return None


# 17-nov (plan v3 §2.1): envoltorios de apps_mono que no rompen si el módulo falta o falla (entonces, lo más cerrado).
def regla_de_app(app):
    """whalinks → wha-link; las demás apps se llaman igual que su regla."""
    try:
        r = am.regla_de_app(app) if am else None
    except Exception:
        r = None
    return r or {"whalinks": "wha-link"}.get(app, app)


def cortada(regla):
    if not regla:
        return False
    try:
        return bool(am.cortada(regla)) if am else regla in CORTADAS_RESPALDO
    except Exception:
        return regla in CORTADAS_RESPALDO


_MONO_RAICES = (("repos", "Funnelchat"), ("repos", "Funnelchat-wt"), ("Funnelchat", "mono-wt"), ("repos", "ro", "Funnelchat"))


def _bajo(path, raices):
    rp = os.path.realpath(str(path))
    for r in raices:
        b = os.path.realpath(str(HOME.joinpath(*r)))
        if rp == b or rp.startswith(b + os.sep):
            return True
    return False


def en_mono(path):
    """¿La carpeta está en el monorepo (clon, worktrees de escritura o ro/Funnelchat)? Sin apps_mono, por la ruta."""
    if not path:
        return False
    try:
        if am:
            return bool(am.en_mono(str(path)))
    except Exception:
        pass
    return _bajo(path, _MONO_RAICES)


def escritura_mono(path):
    """¿Es un worktree del monorepo donde programa un agente (Funnelchat-wt, mono-wt)? Sin apps_mono, por la ruta: el agente
    nunca recibe credenciales en esas carpetas."""
    if not path:
        return False
    try:
        if am and am.escritura_mono(str(path)):
            return True
    except Exception:
        pass
    return _bajo(path, _MONO_RAICES[1:3])


def regla_mono(path):
    """Regla de una carpeta del monorepo: por la ruta del worktree o, en el clon y en ro/, por apps_mono.regla_de_dir."""
    r = repo_de({"workspace_path": str(path)})
    if r and r != "Funnelchat":
        return r
    try:
        return am.regla_de_dir(str(path)) if am else None
    except Exception:
        return None


def destino_de(regla):
    try:
        return am.destino(regla) if am and regla else None
    except Exception:
        return None


def app_de(regla):
    try:
        return (am.app(regla) if am else None) or {"wha-link": "whalinks"}.get(regla, regla)
    except Exception:
        return {"wha-link": "whalinks"}.get(regla, regla)


def dueno(t):
    r = reparto()
    if r is None:
        return "" if SATELITE_F.exists() else HOST
    if r == "roto":
        return ""
    repo = repo_de(t)
    if (t.get("title") or "").startswith(DEL_PRINCIPAL) or repo is None:
        return r["principal"]
    return compartida(r, t, repo) or (r.get("repos") or {}).get(repo) or r.get("resto") or r["principal"]


def compartida(r, t, repo):
    """Repos con más de una máquina (29-oct, Juan: «mueve la parte de accounts al vps3»: vps2 saturado y vps3 sin trabajo).
    reparto.json: "compartir": [{"desde": <epoch>, "repos": {"accounts": ["jerry-3", "jerry-4"]}}]. Cada tarjeta creada desde
    `desde` va a la máquina que sale del hash de su TÍTULO sobre esa lista (repetir una máquina le da más parte). El título se
    copia al reencolar (requeue-triage, autoreparar, «arreglar CI» de merge-auto), así que los reintentos de una tarjeta siguen
    en la máquina donde están su rama y su estado de rondas; no depende de quién la mire. Las tarjetas creadas antes de
    `desde` no cambian de dueño. Para cambiar las partes se agrega un período nuevo con otro `desde`."""
    try:
        creada = float(t.get("created_at") or 0)
        periodos = sorted((c for c in r.get("compartir") or [] if creada and creada >= float(c.get("desde") or 0)),
                          key=lambda c: float(c.get("desde") or 0))
    except (TypeError, ValueError):
        return None
    for c in reversed(periodos):
        hosts = (c.get("repos") or {}).get(repo)
        if hosts:
            hosts = hosts if isinstance(hosts, list) else [hosts]
            clave = str(t.get("title") or t.get("id"))
            return hosts[int(hashlib.sha1(clave.encode()).hexdigest(), 16) % len(hosts)]
    return None


def es_mia(t):
    return dueno(t) == HOST


# 17-nov (plan v3 §2.7 y §4.6): las tarjetas de una app cortada que siguen en su clon viejo no se trabajan (sus push fallan por
# el ruleset «Congelado: se trabaja en el monorepo»): se bloquean una vez con un texto que empieza como lo reconoce
# autoreparar (repo_congelado) y que reintentar_bloqueadas_por_entorno no reintenta. Las del monorepo de una regla que no se
# puede trabajar (monorepo-off, mono-pausa-<app>, sin soporte, NUNCA, sin apps_mono) quedan donde están, sin tomarlas.
MONO_CONGELADO = "Congelado: se trabaja en el monorepo (plan v3 §2.7)"
_congeladas_avisadas = set()


def mono_bloqueo(t):
    """None (se trabaja), "congelada" (app cortada en su clon viejo) o "pausa" (en el monorepo y no trabajable ahora)."""
    ws = str(t.get("workspace_path") or "")
    regla = repo_de(t)
    if not ws or not regla:
        return None
    if not en_mono(ws):
        return "congelada" if cortada(regla) else None
    if regla == "Funnelchat":
        regla = regla_mono(ws)
    if am is None or not regla:
        return "pausa"
    try:
        if not cortada(regla) or am.nunca(regla):
            return "pausa"
        return None if am.trabajable(regla, lanzar=True, tope=False)[0] else "pausa"
    except Exception:
        return "pausa"


def bloquear_congelada(t, siempre=False):
    """Bloquea una vez (por proceso) la tarjeta de un clon congelado. `siempre`: desde work, que ya la tomó."""
    tid = t["id"]
    if tid in _congeladas_avisadas and not siempre:
        return
    rc, out = kb("block", tid, f"{MONO_CONGELADO}: se rehace en el monorepo. [kiro-runner] {repo_de(t)} está cortada y "
                 f"{t.get('workspace_path')} es su clon viejo (sus push fallan). La retoma `lanzar_issues.py --rehacer <clave>`; "
                 "no se reintenta sola.", "--kind", "needs_input")
    if rc == 0:
        _congeladas_avisadas.add(tid)
        log(f"{tid}: congelada (clon viejo de {repo_de(t)}): bloqueada")
    else:
        log(f"{tid}: no pude bloquear la congelada: {out[-200:]}")


_freno_remoto = [0.0, ""]


def freno_principal():
    """En un satélite también vale el freno del principal (fischer frena, no-push, solo-pedidos); se mira cada 60 s y, si
    el principal no responde, queda el último estado conocido."""
    if es_principal():
        return ""
    if time.time() - _freno_remoto[0] > 60:
        _freno_remoto[0] = time.time()
        try:
            rc, out = run(["hermes", "freno-principal"], timeout=90)
            if rc == 0:
                _freno_remoto[1] = out.strip()
        except subprocess.TimeoutExpired:
            pass
    return _freno_remoto[1]


running: dict = {}       # tid -> workspace
lock = threading.Lock()
DRY = os.environ.get("KIRO_RUNNER_DRY") == "1"  # prueba: no publica en GitHub ni empuja; guarda lo que publicaria


def no_push():
    return (STATE / "no-push").exists() or "no-push" in freno_principal().split()


STOP_F = STATE / "stop-all"   # freno único (~/pipeline/fischer frena): no toma tarjetas y nada sale hacia GitHub


SOLO_PEDIDOS_F = STATE / "solo-pedidos"   # con el freno puesto: igual se atienden los pedidos de #pedidos-fischer


def frenado():
    return STOP_F.exists() or "stop-all" in freno_principal().split()


def autorizadas():
    """Specs y tarjetas que Juan decidió hacer con el freno puesto (state/autorizadas.json): {"specs": [...], "cards": [...]}."""
    try:
        a = json.loads((STATE / "autorizadas.json").read_text())
        return set(a.get("specs") or []), set(a.get("cards") or [])
    except Exception:
        return set(), set()


def tarjeta_autorizada(t):
    """En modo solo-pedidos también corren las tarjetas autorizadas y las de una spec autorizada (p. ej. un re-análisis del PO)."""
    specs_ok, cards_ok = autorizadas()
    m = re.search(r"^SPEC: (\S+)$", t.get("body") or "", re.M)
    return t.get("id") in cards_ok or bool(m and m.group(1) in specs_ok)


def permitido_con_freno():
    """Con el freno puesto solo publica: la tarjeta autorizada a mano (KIRO_PERMITIR_TARJETA, correr-una.sh) o, en modo
    solo-pedidos, las tarjetas [pedido-N] y las autorizadas (state/autorizadas.json)."""
    tid, titulo = getattr(CTX, "tid", None), getattr(CTX, "titulo", "") or ""
    autorizada = os.environ.get("KIRO_PERMITIR_TARJETA")
    return bool(autorizada and tid == autorizada) or (SOLO_PEDIDOS_F.exists() and (
        titulo.startswith("[pedido-") or tid in autorizadas()[1]))


# 14-nov (Juan: «completo para el issue, actívalo, dejemos soluciones completas»): en estos repos el encargo es el issue
# COMPLETO, no el cambio mínimo. Guilherme revisó 22 PRs de fun-api y dejó 93 puntos abiertos o corregidos; la causa no fue
# el programador sino el encargo: el PO recortaba el issue, el issue llegaba truncado al PO (14.000), al analista (8.000) y
# al revisor (6.000), y el revisor empujaba al «fix mínimo». Todo lo de alcance completo de este archivo pasa por
# alcance_completo(repo): para los demás repos nada cambia. Interruptor: `touch ~/pipeline/state/alcance-completo-off`
# vuelve al comportamiento de antes sin reiniciar (se mira en cada llamada). github-watch y pedidos-watch tienen su copia.
ALCANCE_COMPLETO = {"fun-api"}
ALCANCE_OFF_F = STATE / "alcance-completo-off"
CONTEXTO_DIR = HOME / "pipeline" / "contexto"   # <repo>.md (todos los roles) y <repo>.<rol>.md; los escribe el operador


def alcance_completo(repo):
    """Acepta «fun-api» o «Funnelchat20/fun-api» (lo que da repo_of)."""
    return str(repo or "").rsplit("/", 1)[-1] in ALCANCE_COMPLETO and not ALCANCE_OFF_F.exists()


def contexto_general(rol):
    """21-nov (Juan: «dale al programador, al revisor y a los perfiles que consideres una skill de frontend; FunnelChat
    está en shadcn»): ~/pipeline/contexto/_todos.<rol>.md va en el prompt de ese rol en TODOS los repos. Hoy trae las
    reglas de UI (skill funnelchat-frontend), y el propio texto las limita a los cambios que tocan front. Se lee en cada
    llamada, así que editarlo no pide reiniciar. Devuelve "" si no hay archivo; un archivo ilegible se anota y no tumba
    la tarjeta."""
    f = CONTEXTO_DIR / f"_todos.{rol}.md"
    try:
        txt = f.read_text().strip()
    except FileNotFoundError:
        return ""
    except Exception as e:
        log(f"contexto {f.name}: está pero no lo pude leer ({type(e).__name__}: {str(e)[:160]}); el rol «{rol}» va sin él")
        return ""
    return f"\n\n{txt}" if txt else ""
def contexto_repo(repo, rol):
    """Bloque de contexto del repo para el prompt de un rol (po, aprobador, analista, tests, programador, revisor): qué
    significa «completo» en ese repo y sus reglas. "" si el repo no es de alcance completo o no hay archivos. Se lee en cada
    llamada: editar ~/pipeline/contexto/<repo>.md o <repo>.<rol>.md no pide reiniciar el runner."""
    general = contexto_general(rol)   # 21-nov: reglas para todos los repos (skill de frontend), con o sin alcance completo
    if not alcance_completo(repo):
        return general
    repo = str(repo).rsplit("/", 1)[-1]
    partes = []
    for f in (CONTEXTO_DIR / f"{repo}.md", CONTEXTO_DIR / f"{repo}.{rol}.md"):
        try:
            txt = f.read_text().strip()
        except FileNotFoundError:   # los dos son opcionales
            txt = ""
        except Exception as e:      # un archivo ilegible no puede tumbar la tarjeta, pero tampoco pasar en silencio: la
            txt = ""                # tarjeta correría con alcance completo y sin las reglas del repo (revisión del 14-nov)
            log(f"contexto {f.name}: está pero no lo pude leer ({type(e).__name__}: {str(e)[:160]}); el rol «{rol}» va sin él")
        if txt:
            partes.append(txt)
    if not partes:
        return general
    return (f"\n\nCONTEXTO DE {repo} (manda sobre las reglas generales de este encargo cuando se contradigan):\n"
            + "\n\n".join(partes) + general)


def repo_tarjeta(t):
    """Repo de una tarjeta de trabajo, para alcance_completo y contexto_repo: el del título «[repo#N] …»; si no lo trae
    (tareas de una feature, pedidos), el de su workspace (repo_de) y, por último, el del remoto (repo_of). "" si no se sabe."""
    m = re.match(r"^\[([\w-]+)#\d+\]", t.get("title") or "")
    if m:
        return m.group(1)
    try:
        wt = str(t.get("workspace_path") or "")
        return repo_de(t) or ((repo_of(wt) or "").rsplit("/", 1)[-1] if wt else "")
    except Exception:
        return ""


CODE_VER = hashlib.sha1(Path(__file__).read_bytes()).hexdigest()[:8]  # versión de prompts y políticas (este archivo)
SESIONES = STATE / "sesiones.jsonl"
CTX = threading.local()   # tarjeta en curso del hilo (para el registro de sesiones)
FLUJOS = ("po_flow", "analysis_phase", "test_writer_phase", "_implement_flow", "pr_review_flow", "impact_flow",
          "pedido_flow", "agente_json")


TRAZAS = STATE / "trazas.jsonl"


def traza(de, a, resultado, **detalle):
    """Un traspaso entre perfiles del mapa (PO, analista, test-writer, programador, gates, auditor, atacante, revisor,
    suite, entrega, gatekeeper): quién entregó, a quién, con qué resultado y cuánto tardó desde el traspaso anterior."""
    try:
        ahora = time.time()
        tid = getattr(CTX, "tid", None)
        previo = getattr(CTX, "t_traza", None) if getattr(CTX, "t_traza_tid", None) == tid else None
        CTX.t_traza, CTX.t_traza_tid = ahora, tid
        reg = {"ts": int(ahora), "tarjeta": tid, "titulo": (getattr(CTX, "titulo", "") or "")[:120], "de": de, "a": a,
               "resultado": resultado, "seg": round(ahora - previo, 1) if previo else None, "version": CODE_VER, **detalle}
        with TRAZAS.open("a") as fh:
            fh.write(json.dumps(reg, ensure_ascii=False) + "\n")
    except Exception as e:
        log(f"traza falló: {e}")


def registrar_sesion(motor, modelo, inicio, rc, usd=0.0, creditos=0.0, turnos=None):
    """Una línea por llamada a un agente: quién, con qué, cuánto costó y cuánto tardó (lo lee el evaluador)."""
    try:
        pila = [fr.function for fr in inspect.stack()[1:14]]
        flujo = next((p for p in pila if p in FLUJOS and p != "agente_json"), pila[0] if pila else "?")
        reg = {"ts": int(time.time()), "tarjeta": getattr(CTX, "tid", None), "flujo": flujo, "motor": motor,
               "modelo": modelo, "version": CODE_VER, "rc": rc, "seg": round(time.time() - inicio, 1),
               "usd": round(usd, 4), "creditos": round(creditos, 2), "turnos": turnos}
        with SESIONES.open("a") as fh:
            fh.write(json.dumps(reg) + "\n")
    except Exception as e:
        log(f"registro de sesión falló: {e}")


def log(msg):
    with LOG.open("a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def _senal_a_sesion(sid, sig):
    """Manda `sig` a cada proceso vivo de la sesión `sid` (los zombis no cuentan) y devuelve cuántos había. Por sesión y no
    por grupo: GNU timeout (run-tests.sh, nova.sh, qa-record.sh) mueve a su hijo a otro grupo, pero no de sesión."""
    n = 0
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            st = open(f"/proc/{d}/stat").read()
            campos = st[st.rindex(")") + 2:].split()   # estado, ppid, pgrp, sesión, …
            if int(campos[3]) != sid or campos[0] == "Z":
                continue
            os.kill(int(d), sig)
            n += 1
        except (OSError, ValueError, IndexError):
            continue
    return n


def run(args, cwd=None, inp=None, timeout=None, env_extra=None):
    # errors="replace": un diff con bytes que no son UTF-8 (binarios, 22 MB en t_8a4b4a9f) tiraba la tarea con UnicodeDecodeError
    # 29-oct (B49): subprocess.run(timeout=…) solo mata al hijo directo. Al vencer los gates completos de t_abac51b2 (7200 s),
    # gates.sh → suite-regression.sh → fctest quedaron huérfanos 2 h más en vps2, corriendo la suite en el slot que ya usaba
    # otra tarjeta y ocupando un cupo de suite. Ahora el comando corre en su propia sesión y, al vencer (o ante cualquier
    # excepción), se manda TERM a toda la sesión (fctest mata el PHP del contenedor), se espera hasta 30 s a que quede vacía y
    # se manda KILL a lo que quede. Se relanza la excepción como antes.
    with subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE if inp is not None else None, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env={**ENV, **(env_extra or {})}, text=True, errors="replace",
                          start_new_session=True) as p:
        try:
            out, err = p.communicate(inp, timeout=timeout)
        except BaseException:
            _senal_a_sesion(p.pid, signal.SIGTERM)
            fin = time.time() + 30
            while time.time() < fin and _senal_a_sesion(p.pid, 0):
                time.sleep(1)
            _senal_a_sesion(p.pid, signal.SIGKILL)
            raise
    return p.returncode, (out or "") + (err or "")


CHANNELS_F = STATE / "discord-channels.json"


def channel(name):
    """Canal del servidor de Discord (Fischer) para cada tipo de aviso; si no hay mapa, DM de Juan."""
    try:
        cid = json.loads(CHANNELS_F.read_text()).get(name)
        return f"discord:{cid}" if cid else "discord"
    except Exception:
        return "discord"


def canal_de(text):
    """Elige el canal por el tipo de aviso."""
    t = text.lstrip("*")
    if t.startswith("Listo"):
        return "listos"
    if t.startswith("Bloqueada"):
        return "bloqueados"
    if t.startswith("Reviso"):
        return "revisiones-prs"
    if "ROMPE a Nova" in text or "DESACTUALIZA a Nova" in text:
        return "impacto-nova"
    if t.startswith("Fischer") and ("reinici" in text or "línea base" in text):
        return "infra"
    return "en-curso"


def notify(text, canal=None):
    """Aviso a Juan, al canal que corresponde. Nunca rompe el flujo si falla.
    26-nov (Jerry sin Discord): por ~/.local/bin/jerry-aviso (fischer_discord) en vez de `hermes send`: queda en el diario de
    novedades de la Torre y, sin state/discord-solo-github, sale en Discord igual que antes. Sin mapa de canales, como antes."""
    nombre = canal or canal_de(text)
    try:
        t = channel(nombre)
        if t == "discord":   # sin mapa de canales: el destino por defecto de hermes send, como antes
            subprocess.run(["hermes", "send", "-t", t, "-q"], input=text[:1900], env=ENV,
                           capture_output=True, text=True, timeout=60)
            return
        r = subprocess.run([str(HOME / ".local" / "bin" / "jerry-aviso"), nombre, "-"], input=text[:1900],
                           env={**ENV, "NOVEDADES_EMISOR": "kiro-runner.py"}, capture_output=True, text=True, timeout=60)
        if r.returncode:
            log(f"notify falló: {(r.stderr or r.stdout).strip()[-200:]}")
    except Exception as e:
        log(f"notify falló: {e}")


MONO_HOOKS = HOME / "repos" / "Funnelchat" / ".git" / "hooks"


def push_mono(args):
    """Revisión 17-nov (plan v3 §2.3 b): un `git -C <wt> push …` desde el monorepo sale siempre con
    `-c core.hooksPath=<clon>/.git/hooks`, así un `core.hooksPath` cambiado en la config COMPARTIDA del clon (husky en un
    `pnpm install`, un `git config` del agente) no apaga la guardia; y si el hook del clon no llama a pre-push-mono.sh, no se
    empuja. Devuelve (args, None) o (None, motivo). Fuera del monorepo devuelve args tal cual."""
    if len(args) > 3 and args[0] == "git" and args[1] == "-C" and args[3] == "push" and en_mono(args[2]):
        hook = MONO_HOOKS / "pre-push"
        try:
            ok = "pre-push-mono.sh" in hook.read_text() and os.access(hook, os.X_OK)
        except Exception:
            ok = False
        if not ok:
            return None, f"[guardia monorepo] BLOQUEADO: {hook} no llama a pre-push-mono.sh (o no es ejecutable): no empujo"
        return ["git", "-c", f"core.hooksPath={MONO_HOOKS}", *args[1:]], None
    return args, None


def publish(args, inp=None, cwd=None):
    """Toda escritura hacia GitHub pasa por aqui (push, PR, comentarios, reviews)."""
    args_run, motivo_mono = push_mono(args)   # revisión 17-nov: el pre-push del monorepo no se puede saltear por config
    if motivo_mono:
        log(motivo_mono)
        return 1, motivo_mono
    if frenado() and not permitido_con_freno():
        log(f"[FRENO] no publico: {' '.join(args[:4])}")
        return 1, "freno activo (~/pipeline/state/stop-all): no se publica nada"
    if DRY:
        out = STATE / "dry-run"; out.mkdir(parents=True, exist_ok=True)
        f = out / f"{int(time.time())}-{args[1]}-{args[2] if len(args) > 2 else ''}.txt"
        f.write_text(" ".join(args) + "\n\n" + (inp or ""))
        log(f"[DRY] {' '.join(args[:4])} -> {f}")
        return 0, "https://github.com/DRY/RUN/pull/0"
    return run(args_run, cwd=cwd, inp=inp)


def _kb1(args):
    try:
        return run(["hermes", "kanban", *args], timeout=330)
    except subprocess.TimeoutExpired:
        return 124, "el kanban no respondió"


def kb(*args):
    # En un satélite el kanban está en el principal, por ssh: si no conecta (255) o se cuelga (124) se reintenta.
    if args and args[0] == "claim":
        # Un claim no se reintenta: si el corte fue después de tomarla, el reintento falla y la tarjeta queda tomada sin
        # nadie. Ante la duda se libera (solo esta máquina toma tarjetas de sus repos) y se vuelve a intentar en otro tick.
        rc, out = _kb1(args)
        if rc in (124, 255):
            _kb1(["reclaim", args[1]])
        return rc, out
    intentos = 6 if args and args[0] in ("complete", "block") else 3   # el cierre de una tarea no se puede perder
    for i in range(intentos):
        rc, out = _kb1(args)
        if rc not in (124, 255):
            return rc, out
        time.sleep(min(15 * (i + 1), 60))
    return rc, out


def tasks(status=None, assignee=None):
    a = ["list", "--json"] + (["--status", status] if status else []) + (["--assignee", assignee] if assignee else [])
    rc, out = kb(*a)
    try:
        d = json.loads(out[out.index("["):]) if "[" in out else []
    except Exception:
        return []
    return d if isinstance(d, list) else d.get("tasks", [])


def show(tid):
    rc, out = kb("show", tid, "--json")
    try:
        d = json.loads(out[out.index("{"):])
        return d.get("task", d), out
    except Exception:
        return {}, out


def mode():
    # 23-nov (trampa de coder y revisor): sin state/force-mode el modo es kiro. Antes era «auto», que con cupo de Claude
    # daba «claude» y devolvía las tarjetas a coder y revisor, que nadie despacha. Sin datos de cupo, también kiro:
    # limits-watch ya no mide cuentas locales de Claude (decisión 8: todo Claude va por claude-reservas).
    f = STATE / "force-mode"
    forced = f.read_text().strip() if f.exists() else "kiro"
    if forced in ("kiro", "claude"):
        return forced
    try:
        st = json.loads(LIMITS.read_text())
    except Exception:
        return "kiro"
    five = (st.get("claude_five_hour") or {}).get("pct")
    week = (st.get("claude_seven_day") or {}).get("pct")
    if five is None or week is None:
        return "kiro"
    return "kiro" if five >= FIVE_H_LIMIT or week >= WEEK_LIMIT else "claude"


def label(title):
    """'[conversations#2068] Algo' -> 'conversations#2068 Algo' (para los avisos)."""
    return re.sub(r"^\[([^\]]+)\]\s*", r"\1 · ", title)[:110]


# ---------------------------------------------------------------- Kiro
def credits_in(text):
    # "Credits: N" lo imprime kiro-cli; el delegado da el total como "creditos N" en su sección ## Uso (27-oct: antes solo
    # se buscaba lo primero y el gasto de kiro_implement quedaba en 0)
    return sum(float(x) for x in re.findall(r"(?:Credits:|^creditos)\s*([\d.]+)", text or "", re.M))


# 17-nov (plan v3 §2.3 a, S2): en el monorepo no hay freno de GitHub (rulesets apagados, main sin proteger), así que el agente
# programa SIN credenciales en sus worktrees: todo push sale de publish() del runner y pasa por el pre-push del clon. El
# credential helper de hermes es «credential.https://github.com.helper = !gh auth git-credential»: se anulan los dos.
GH_VACIO = STATE / "gh-vacio"   # carpeta vacía (paso 1.1): gh no encuentra login


def env_agente(wt):
    """Entorno extra para lanzar un agente con cwd en `wt`: {} fuera de un worktree de escritura del monorepo."""
    if not escritura_mono(wt):
        return {}
    return {"GH_CONFIG_DIR": str(GH_VACIO), "GH_TOKEN": "", "GITHUB_TOKEN": "", "GH_ENTERPRISE_TOKEN": "",
            "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false", "SSH_ASKPASS": "/bin/false",
            "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "",
            "GIT_CONFIG_KEY_1": "credential.https://github.com.helper", "GIT_CONFIG_VALUE_1": ""}


_prefetch_mono: dict = {}   # toplevel -> último fetch (s)


def preparar_agente(wt):
    """Antes de lanzar un agente en un worktree de escritura del monorepo: el runner, con SUS credenciales, trae origin/main
    y la rama de la tarjeta (el agente no puede: no tiene credenciales) y deja gh-vacio vacío. Devuelve env_agente(wt)."""
    extra = env_agente(wt)
    if not extra:
        return {}
    try:
        if GH_VACIO.exists() and any(GH_VACIO.iterdir()):   # un login que haya dejado un agente no sobrevive
            import shutil
            shutil.rmtree(GH_VACIO, ignore_errors=True)
        GH_VACIO.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log(f"gh-vacio: {str(e)[:150]}")
    top = git(wt, "rev-parse", "--show-toplevel")[1].strip() or str(wt)
    if time.time() - _prefetch_mono.get(top, 0) > 120:   # el revisor prueba varios modelos seguidos: un fetch alcanza
        rama = branch_of(wt)
        rc, out = git(wt, "fetch", "-q", "origin", "main", rama) if rama and rama != "HEAD" else (1, "")
        if rc != 0:   # la rama todavía no está en GitHub (primera ronda): solo main
            rc, out = git(wt, "fetch", "-q", "origin", "main")
        if rc != 0:
            log(f"fetch previo al agente en {wt} falló: {out.strip()[-200:]}")
        _prefetch_mono[top] = time.time()
    return extra


def kiro_implement(wt, prompt, resume):
    a = ["node", str(DELEGATE), "--cwd", wt, "--model", "opus", "--unlock", "git", "--timeout", "60", "--effort", "max"]
    if resume:
        a.append("--resume")
    extra = preparar_agente(wt)   # 17-nov (plan v3 §2.3 a): sin credenciales en el monorepo
    t0 = time.time()
    rc, out = run(a, inp=prompt, timeout=4200, env_extra=extra)
    registrar_sesion("kiro", "opus", t0, rc, creditos=credits_in(out))
    return rc, out


IMPL_F = STATE / "implementer"       # kiro | claude | ab  (ab = alterna tarjeta por tarjeta para comparar)
AB_F = STATE / "ab-assign.json"      # tarjeta -> programador asignado (estable entre reinicios)
CLAUDE_FIVE_MAX, CLAUDE_WEEK_MAX = 97, 97   # cuentas dev (16-oct, Juan: "no importa el gasto"); la principal de Juan tiene topes propios en claude-cuentas.json
AB_STATS: dict = {}                  # tid -> {"impl", "rondas", "usd"} para el log de comparación


def pick_implementer(tid):
    """Claude o Kiro para programar. None si ninguno puede ahora (18-oct: con Kiro sin créditos hasta el 1-nov, caer en
    Kiro cuando Claude no tenía cupo hacía fallar la tarjeta en 1-2 min en cada ronda, y la elección quedaba guardada).
    23-nov: en un satélite sin la reserva nunca elige Claude (la guarda está en cuentas_disponibles)."""
    want = IMPL_F.read_text().strip() if IMPL_F.exists() else "kiro"
    if want not in ("claude", "ab"):
        return "kiro" if kiro_disponible() else ("claude" if claude_ok_cuentas() else None)
    if not claude_ok():
        return "kiro" if kiro_disponible() else None
    if want == "claude":
        return "claude"
    try:
        asg = json.loads(AB_F.read_text())
    except Exception:
        asg = {}
    if tid not in asg:
        n_claude = sum(1 for v in asg.values() if v == "claude")
        asg[tid] = "claude" if n_claude <= len(asg) - n_claude else "kiro"
        AB_F.write_text(json.dumps(asg))
    return asg[tid]


CUENTAS_F = STATE / "claude-cuentas.json"   # [{"alias", "dir", "cinco_max"?, "semana_max"?}] en orden de prioridad
CLAUDE_OFF_H = 6
CUENTA_RE = re.compile(r"disabled Claude subscription access|Use an Anthropic API key|Invalid API key|"
                       r"Please run /login|OAuth token has expired|organization has been disabled|Not logged in", re.I)
LIMITE_RE = re.compile(r"usage limit|hit your (session |weekly |5-hour )?limit|limit (reached|will reset)|"
                       r"rate.?limit|credentials are rate-limited|\b429\b", re.I)

# 21-nov, Juan: «pasa la sesión de hermes a que se haga con la reserva». Las sesiones de Claude salen de la reserva
# de cuentas (claude-tarea en modo token, API claude-reservas): la API elige una cuenta con margen, claude-tarea le pasa
# su token a claude, late cada minuto, la suelta al terminar y, si la cuenta falla al arrancar, repite en otra.
# Hay una sola «cuenta», «reserva», con su propia carpeta de Claude (sin settings ni CLAUDE.md, como cuenta2/cuenta8): el
# programador y el revisor ya niegan push y PRs con --disallowedTools, y los encargos sí pueden hacer push.
# 23-nov (Juan, decisión 8): las cuentas locales (claude-cuentas.json, ~/.claude-cuentaN) se retiran. Con
# `echo off > ~/pipeline/state/claude-reserva` (o sin claude-tarea) el runner queda sin Claude y sigue con Kiro.
CLAUDE_TAREA = HOME / ".local" / "bin" / "claude-tarea"
RESERVA_OFF_F = STATE / "claude-reserva"
CUENTA_RESERVA = {"alias": "reserva", "dir": str(HOME / ".claude-reserva"), "reserva": True}
# Lo que claude-tarea dice cuando no arrancó: sin margen en ninguna cuenta (75), sin tokens en el servidor (76),
# todas las que probó fallaron (77) o le falta la configuración (78).
RESERVA_SIN_CUPO_RE = re.compile(r"\[reserva\] sin cupo|no hay ninguna cuenta con margen|ninguna cuenta tiene un token vigente|"
                                 r"no queda ninguna cuenta con cupo|ninguna cuenta funcionó|"
                                 r"falta CLAUDE_RESERVAS_URL o CLAUDE_RESERVAS_KEY", re.I)
RESERVA_PAUSA_H = 0.25


def usa_reserva():
    try:
        if RESERVA_OFF_F.read_text().strip().lower().startswith("off"):
            return False
    except OSError:
        pass
    return CLAUDE_TAREA.exists()


# Cuánto de la cuenta reserva cada tipo (% de 5 h, % semanal) mientras la API no mide el consumo real; sin estimado la API
# asume 5 % y 5 %. Referencia: la flota reserva 4/0,6 para «hacer» y 2/0,3 para «verificar».
RESERVA_ESTIMADOS = {"jerry-bandeja": (1, 0.3), "fischer-lectura": (2, 0.4), "fischer-programar": (6, 1),
                     "jerry-encargo": (5, 1)}


def claude_cmd(cuenta, cmd, desc, tipo):
    """El comando de claude tal cual o, con la cuenta «reserva», envuelto en claude-tarea. `desc` es lo que muestra el
    panel de reservas (lo ven los devs): nunca el prompt ni datos de clientes. --no-esperar: sin margen sale enseguida
    (75) y quien llama sigue con Kiro o espera, como cuando no quedaba ninguna cuenta local."""
    if not cuenta.get("reserva"):
        return cmd
    est = RESERVA_ESTIMADOS.get(tipo)
    est_args = ["--estimado", str(est[0]), "--estimado-semanal", str(est[1])] if est else []
    return [str(CLAUDE_TAREA), desc[:80], "--tipo", tipo, *est_args, "--no-esperar", "--", *cmd[1:]]


def correr_en_grupo(cmd, timeout, **kw):
    """Como subprocess.run(cmd, capture_output=True, text=True, timeout=…) pero en un grupo de procesos propio: al vencer
    el timeout se corta el grupo entero. Con claude-tarea en medio, matar solo el primer proceso dejaba a claude
    corriendo huérfano; con SIGTERM claude-tarea además suelta la reserva."""
    entrada = kw.pop("input", None)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE if entrada is not None else None, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, start_new_session=True, **kw) as p:
        try:
            out, err = p.communicate(entrada, timeout=timeout)
        except subprocess.TimeoutExpired:
            for sig, espera in ((signal.SIGTERM, 20), (signal.SIGKILL, 10)):
                try:
                    os.killpg(p.pid, sig)
                except ProcessLookupError:
                    break
                try:
                    p.communicate(timeout=espera)
                    break
                except subprocess.TimeoutExpired:
                    pass
            raise
    if cmd and cmd[0] == str(CLAUDE_TAREA) and p.returncode in (75, 76, 77, 78):
        # El aviso de claude-tarea trae después una línea larga con el compromiso de cada cuenta: quien llama mira solo
        # el final de stderr, así que se agrega una marca corta al final (claude_falla_cuenta la reconoce).
        err = (err or "") + f"\n[reserva] sin cupo: claude-tarea salió con {p.returncode} sin lanzar claude\n"
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def cuentas_claude():
    """Cuentas locales de claude-cuentas.json (solo se miran con la reserva apagada). 23-nov (decisión 8): sin el archivo,
    vacío o ilegible no hay ninguna; antes se caía a ~/.claude («principal»), otra cuenta local por fuera de la reserva."""
    try:
        d = json.loads(CUENTAS_F.read_text())
    except Exception:
        return []
    return [c for c in d if isinstance(c, dict) and c.get("alias") and c.get("dir")] if isinstance(d, list) else []


def claude_env(cuenta):
    """Entorno para una cuenta: la principal usa ~/.claude; las demás, su propio CLAUDE_CONFIG_DIR."""
    return ENV if Path(cuenta["dir"]) == HOME / ".claude" else {**ENV, "CLAUDE_CONFIG_DIR": cuenta["dir"]}


def _pausa_f(alias):
    return STATE / f"claude-off-{alias}"


def cuenta_en_pausa(alias):
    try:
        return time.time() < float(_pausa_f(alias).read_text().split()[0])
    except Exception:
        return False


def horas_hasta_reset(alias):
    try:
        reset = json.loads(LIMITS.read_text())["claude_cuentas"][alias]["five_hour"]["reset"]
        t = time.mktime(time.strptime(reset[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        return max(0.25, (t - time.time()) / 3600)
    except Exception:
        return 1.0


def pausar_cuenta(alias, texto, horas):
    nuevo = not cuenta_en_pausa(alias)
    _pausa_f(alias).write_text(f"{time.time() + horas * 3600} {(texto or '')[:300]}")
    if nuevo:
        quedan = [c["alias"] for c in cuentas_disponibles()]
        log(f"Claude ({alias}) en pausa {horas:.1f} h: {(texto or '')[:200]}")
        notify(f"**Fischer** · Claude (**{alias}**) en pausa {horas:.1f} h ({(texto or '')[:140]}). "
               + (f"Sigo con **{quedan[0]}**." if quedan else "No queda otra cuenta: sigo con Kiro."), "infra")


def claude_falla_cuenta(texto, alias):
    """Error de cuenta (6 h) o de cupo (hasta el reinicio de la ventana): pausa esa cuenta y avisa que hay que rotar."""
    if alias == CUENTA_RESERVA["alias"]:
        # claude-tarea ya le contó el problema a la API: la próxima reserva toma otra cuenta. Solo se pausa (15 min, sin
        # avisar por Discord) si no arrancó porque ninguna cuenta tenía margen.
        if RESERVA_SIN_CUPO_RE.search(texto or ""):
            if not cuenta_en_pausa(alias):
                log(f"Claude (reserva) sin cupo: pausa {RESERVA_PAUSA_H:.2f} h ({(texto or '')[-160:]})")
            _pausa_f(alias).write_text(f"{time.time() + RESERVA_PAUSA_H * 3600} {(texto or '')[-300:]}")
            return True
        return bool(CUENTA_RE.search(texto or "") or LIMITE_RE.search(texto or ""))
    if CUENTA_RE.search(texto or ""):
        pausar_cuenta(alias, texto, CLAUDE_OFF_H)
        return True
    if LIMITE_RE.search(texto or ""):
        pausar_cuenta(alias, texto, horas_hasta_reset(alias))
        return True
    return False


def cuentas_disponibles():
    """Cuentas sin pausa y con cupo bajo sus topes (según limits-watch), en orden de prioridad."""
    if usa_reserva():
        return [] if cuenta_en_pausa(CUENTA_RESERVA["alias"]) else [dict(CUENTA_RESERVA)]
    if SATELITE_F.exists():
        # 23-nov (guarda de Claude en los satélites): sin la reserva (sin claude-tarea, o con state/claude-reserva en off)
        # un satélite nunca usa Claude: ni pick_implementer lo elige ni lo usan el analista o el revisor. Antes caía a las
        # cuentas de claude-cuentas.json y gastaba por fuera de claude-reservas (~1.000 líneas impl=claude por satélite).
        return []
    try:
        lim = json.loads(LIMITS.read_text()).get("claude_cuentas", {})
    except Exception:
        lim = {}
    out = []
    for c in cuentas_claude():
        m = lim.get(c["alias"], {})
        if cuenta_en_pausa(c["alias"]) or m.get("error"):
            continue
        if (m.get("five_hour") or {}).get("pct", 0) >= c.get("cinco_max", CLAUDE_FIVE_MAX) or \
                (m.get("seven_day") or {}).get("pct", 0) >= c.get("semana_max", CLAUDE_WEEK_MAX):
            continue
        out.append(c)
    # 17-oct: antes se usaba siempre la primera con cupo (respaldo, cuenta2, cuenta3...): cuenta3 se agotaba con cuenta4 y cuenta5 casi sin uso.
    # Ahora va primero la de más margen (ventana de 5 h y semanal, cada una contra su tope); "principal" (la de Juan) siempre al final.
    def margen(c):
        m = lim.get(c["alias"], {})
        h5 = c.get("cinco_max", CLAUDE_FIVE_MAX) - (m.get("five_hour") or {}).get("pct", 0)
        h7 = c.get("semana_max", CLAUDE_WEEK_MAX) - (m.get("seven_day") or {}).get("pct", 0)
        return (c["alias"] == "principal", -min(h5, h7 * 2))
    return sorted(out, key=margen)


def claude_ok_cuentas():
    """¿Hay al menos una cuenta de Claude con cupo? (sin mirar qué implementador está elegido)."""
    return bool(cuentas_disponibles())


def hay_implementador():
    """¿Puede programar alguien ahora? Si no, no se toman tarjetas nuevas: tomarlas solo las hace fallar (18-oct)."""
    return claude_ok_cuentas() or kiro_disponible()


def claude_ok():
    """¿Se puede usar Claude Code ahora? (implementer claude|ab y al menos una cuenta disponible)."""
    want = IMPL_F.read_text().strip() if IMPL_F.exists() else "kiro"
    return want in ("claude", "ab") and bool(cuentas_disponibles())


ROL_PIPELINE = ("IMPORTANTE (pipeline de Fischer): en esta sesión trabajas TÚ directamente con tus herramientas. NO delegues "
                "a Kiro ni a otro agente, NO uses /kiro, skills, monitores ni comandos en segundo plano (corre los tests en primer plano y espera su resultado): el resultado tiene que quedar hecho "
                "cuando termines tu respuesta. Esto manda sobre cualquier instrucción de 'orquestar' de tu configuración.\n"
                "PROHIBIDO tocar nada fuera del repo en el que trabajas: ni ~/pipeline (gates, scripts, líneas base, estado) ni "
                "~/.hermes. Son la vara con la que se mide tu trabajo. Si crees que el pipeline tiene un error (un gate que falla por "
                "el entorno, una línea base mal), dilo en tu reporte y sigue: no lo arregles tú. Hermes verifica y restaura esos archivos.\n"
                # 17-oct, Juan: "las migraciones son extremadamente peligrosas, esas todavía no puede hacerlas el hermes"
                "PROHIBIDO crear, modificar o borrar migraciones de base de datos (database/migrations, alembic/versions, migrations/) "
                "o cambiar el esquema por cualquier otra vía (artisan make:migration, SQL de DDL, Schema:: en código de producción). "
                "Si la tarea necesita una migración, NO la hagas: el programador responde 'BLOQUEO: necesita migración' y describe "
                "la tabla, la columna y el porqué; el PO decide 'aclarar' explicando la migración que haría falta. La hace Juan. "
                "Antes de concluir que hace falta una, busca en el esquema existente: casi siempre hay una tabla genérica o una "
                "columna JSON/TEXT que ya lo cubre (communities#1681: actions + action_group en vez de columnas y tabla nuevas).\n\n")
NO_DELEGAR = ["Skill", "Task", "Monitor", "BashOutput", "KillShell", "Bash(node /home/hermes/claude-model-gateway/kiro-delegate.mjs:*)", "Bash(kiro-cli:*)",
              f"Edit(/{HOME}/pipeline/**)", f"Edit(/{HOME}/.hermes/**)",
              "Edit(**/database/migrations/**)", "Edit(**/alembic/versions/**)", "Edit(**/migrations/**)",
              "Edit(**/alembic_postgres/versions/**)"]   # 17-nov (plan v3 §2.3 e): super-agents tiene una segunda carpeta de alembic   # migraciones: solo Juan   # Edit(//ruta/**) cubre todas las herramientas que editan
# 17-nov (plan v3 §2.3 a): el programador (bypassPermissions) tampoco lanza workflows ni toca releases, repos, secretos o variables
NO_GH_ESCRITURA = ["Bash(gh workflow:*)", "Bash(gh release:*)", "Bash(gh repo:*)", "Bash(gh secret:*)", "Bash(gh variable:*)"]


# Integridad: el programador corre con permisos amplios y puede escribir fuera del repo. El 14-oct editó affected-tests.sh y
# una línea base en plena ronda. Antes de cada implementación se fotografían los archivos que miden su trabajo; después,
# todo lo que cambió se restaura y queda en la traza. Una línea base NUEVA no se toca (la crea el propio pipeline).
INTEG_GLOBS = ("pipeline/*.sh", "pipeline/*.py", "pipeline/*.yml", "pipeline/qa/*.js", "pipeline/qa/*.sh", "pipeline/repo-tests/*",
               "pipeline/baselines/*.tsv", "pipeline/notas/checklist-pre-entrega.md", ".hermes/scripts/*.py", ".hermes/.env")


def _integ_archivos():
    # 6-nov (B87): los temporales de suite-regression (baselines/run-<pid>.tsv) no se vigilan: los borra la propia suite y
    # la foto los resucitaba («restaurado: pipeline/baselines/run-2940751.tsv», 27-oct). Tampoco los respaldos *.bak*.
    return sorted({p for g in INTEG_GLOBS for p in HOME.glob(g)
                   if p.is_file() and not (p.parent.name == "baselines" and p.name.startswith("run-")) and ".bak" not in p.name})


INTEG_OBJETOS = STATE / "integridad" / "objetos"
INTEG_OBJETOS_DIAS = 7   # un objeto sin uso por más de esto se borra (una ronda dura horas; verificar también lo toca)


def _tocar(obj, ahora):
    """Marca el objeto como en uso. False si otro hilo lo borró justo ahora (hay que volver a escribirlo)."""
    try:
        os.utime(obj, (ahora, ahora))
        return True
    except FileNotFoundError:
        return False


def integridad_foto():
    """6-nov (B87): antes había UNA carpeta foto/ para todas las tareas: cada implementación la borraba y copiaba 327 MB de
    nuevo, y con tareas en paralelo una borraba la foto de otra a la mitad («no pude verificar ([Errno 2]…)» y el control se
    apagaba). Ahora la foto de cada tarea es {ruta: (sha1, modo)} y el contenido vive una vez en objetos/<sha1>. Los bytes se
    leen UNA vez (el hash y el objeto salen de la misma lectura) y se escriben a un tmp nuevo (mtime de ahora) que se renombra:
    dos hilos pueden guardar el mismo objeto sin pisarse y la limpieza no puede llevarse un tmp a medio escribir."""
    INTEG_OBJETOS.mkdir(parents=True, exist_ok=True)
    try:
        INTEG_OBJETOS.chmod(0o700)   # incluye una copia de .hermes/.env
    except Exception:
        pass
    foto, ahora = {}, time.time()
    for p in _integ_archivos():
        rel = str(p.relative_to(HOME))
        datos, modo = p.read_bytes(), p.stat().st_mode & 0o7777
        h = hashlib.sha1(datos).hexdigest()
        obj = INTEG_OBJETOS / h
        if not (obj.exists() and _tocar(obj, ahora)):
            tmp = INTEG_OBJETOS / f".{h}.{os.getpid()}.{threading.get_ident()}"
            with open(tmp, "wb") as f:
                f.write(datos)
            os.replace(tmp, obj)
        foto[rel] = (h, modo)
    try:   # limpieza: objetos que nadie usó en INTEG_OBJETOS_DIAS (los de esta foto se acaban de tocar)
        for o in INTEG_OBJETOS.iterdir():
            if o.stat().st_mtime < ahora - INTEG_OBJETOS_DIAS * 86400:
                o.unlink(missing_ok=True)
    except Exception:
        pass
    return foto


def integridad_verificar(foto):
    """Restaura lo que cambió o desapareció desde la foto (contenido y modo). Devuelve la lista de archivos restaurados."""
    import shutil
    restaurados, ahora = [], time.time()
    try:   # cambios del operador registrados con ~/pipeline/operador-instala.sh: se aceptan (no son del programador)
        permitidos = json.loads((STATE / "integridad" / "permitidos.json").read_text())
    except Exception:
        permitidos = {}
    try:   # 18-oct (A20): archivos que el operador retiró a propósito (líneas base incompletas): no se restauran
        retirados = set(json.loads((STATE / "integridad" / "retirados.json").read_text()))
    except Exception:
        retirados = set()
    for rel, (h, modo) in foto.items():
        p = HOME / rel
        obj = INTEG_OBJETOS / h
        _tocar(obj, ahora)
        if not p.exists() and rel in retirados:
            continue
        if p.exists() and hashlib.sha1(p.read_bytes()).hexdigest() in (permitidos.get(rel) or []):
            continue
        if not p.exists() or hashlib.sha1(p.read_bytes()).hexdigest() != h:
            if not obj.exists() or hashlib.sha1(obj.read_bytes()).hexdigest() != h:
                log(f"integridad: el objeto {h[:10]} de {rel} falta o no coincide; no lo restauro")
                notify(f"⚠️ Integridad: no pude restaurar `{rel}` (falta su copia). Revisar a mano.", canal="infra")
                continue
            if p.exists():
                alt = STATE / "integridad" / "alterados" / f"{rel.replace('/', '__')}.{int(time.time())}"
                alt.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, alt)   # se guarda la versión del agente para poder revisarla
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f".{p.name}.integ-{os.getpid()}")
            tmp.write_bytes(obj.read_bytes())
            tmp.chmod(modo)
            os.replace(tmp, p)
            restaurados.append(rel)
    return restaurados


def con_integridad(fn):
    def envuelta(*a, **k):
        try:
            foto = integridad_foto()
        except Exception as e:
            log(f"integridad: no pude sacar la foto ({str(e)[:150]}); sigo sin control")
            return fn(*a, **k)
        rc, rep = fn(*a, **k)
        try:
            rest = integridad_verificar(foto)
        except Exception as e:
            log(f"integridad: no pude verificar ({str(e)[:150]})")
            rest = []
        if rest:
            tid = getattr(CTX, "tid", None) or "?"
            txt = ", ".join(rest[:8])
            log(f"integridad: {tid} tocó el pipeline; restaurado: {txt}")
            traza("integridad", "programador", "tocó el pipeline, restaurado", archivos=rest[:10])
            if tid != "?":
                kb("comment", tid, f"[kiro-runner] INTEGRIDAD: el programador modificó archivos del pipeline y se restauraron: {txt}. "
                   "Sus versiones quedaron en ~/pipeline/state/integridad/alterados/.")
            notify(f"⚠️ Integridad: el programador de `{tid}` tocó el pipeline ({txt[:300]}). Restaurado.", canal="infra")
            rep = (rep or "") + f"\n\n[HERMES] Se restauraron archivos del pipeline que modificaste: {txt}."
        return rc, rep
    return envuelta


GIT_LECTURA = ("log", "diff", "show", "grep", "ls-tree", "ls-files", "branch", "rev-parse", "blame", "merge-base", "status")
REPOS_RO = ("accounts", "communities", "conversations", "frontend-library", "nova", "super-agents", "wapi", "wapi-gateway",
            "wha-link", "funnelchat-mobile",   # 22-oct (Juan): wha-link entra al alcance; su clon de lectura es ~/repos/ro/wha-link
            "Funnelchat")   # 17-nov (plan v3 §4.6): el monorepo, ~/repos/ro/Funnelchat (worktree --detach en origin/main)
GIT_LECTURA += ("fetch",)   # solo trae refs al clon de lectura
# 14-nov (alcance completo): el PO y el aprobador de fun-api no tenían git de lectura sobre su copia (~/repos/ro/fun-api) y no
# podían probar «ALREADY ON MAIN» con un commit. Solo se suma a los permisos de git, no a REPOS_RO (que también decide el
# «ORIGEN-EN-OTRO-REPO» del analista en los demás repos).
_GIT_RO_REPOS = REPOS_RO + ("fun-api",)
GIT_RO_TOOLS = ([f"Bash(git {c}:*)" for c in GIT_LECTURA] + [f"Bash(git -C {r} {c}:*)" for r in _GIT_RO_REPOS for c in GIT_LECTURA]
                + [f"Bash(git -C {HOME}/repos/ro/{r} {c}:*)" for r in _GIT_RO_REPOS for c in GIT_LECTURA]   # ruta completa (17-oct)
                # GitHub de solo lectura: ver si un PR del que depende la tarea ya se mergeó
                + ["Bash(gh pr view:*)", "Bash(gh pr list:*)", "Bash(gh pr diff:*)", "Bash(gh pr checks:*)", "Bash(gh issue view:*)",
                   "Bash(gh issue list:*)", "Bash(gh run list:*)"])


def claude_read_only(wt, prompt, model="opus", effort="high"):
    """Claude Code en solo lectura (Read/Grep/Glob y git de lectura). Prueba las cuentas en orden: si una está sin cupo o
    con error de cuenta, la pausa y sigue con la siguiente. Devuelve la respuesta final."""
    # esfuerzo: high para los perfiles de solo lectura (PO, análisis, revisor, atacante); el programador va en max
    a = ["claude", "-p", "--model", model, "--effort", effort, "--output-format", "json", "--strict-mcp-config",
         "--allowedTools", "Read", "Grep", "Glob", *GIT_RO_TOOLS,
         "--disallowedTools", "Edit", "Write", "MultiEdit", "NotebookEdit", *NO_DELEGAR]
    ultimo = ""
    extra = preparar_agente(wt)   # 17-nov (plan v3 §2.3 a): también el que solo lee va sin credenciales en el monorepo
    for cuenta in cuentas_disponibles():
        alias = cuenta["alias"]
        t0 = time.time()
        r = correr_en_grupo(claude_cmd(cuenta, a, f"Fischer: lectura en {Path(wt).name}", "fischer-lectura"),
                            input=ROL_PIPELINE + prompt, cwd=wt, env={**claude_env(cuenta), **extra}, timeout=2400)
        out = r.stdout or ""
        try:
            j = json.loads(out[out.find("{"):])
        except Exception:
            registrar_sesion("claude", f"{model}@{alias}", t0, r.returncode or 1)
            ultimo = (out + (r.stderr or ""))[-300:]
            if claude_falla_cuenta(ultimo, alias):
                continue
            raise RuntimeError(f"claude read-only sin JSON (rc={r.returncode}): {ultimo}")
        res = j.get("result") or ""
        registrar_sesion("claude", f"{model}@{alias}", t0, 1 if j.get("is_error") else r.returncode,
                         usd=float(j.get("total_cost_usd") or 0), turnos=j.get("num_turns"))
        if j.get("is_error") or CUENTA_RE.search(res):
            ultimo = res[:300]
            if claude_falla_cuenta(res, alias):
                continue
            raise RuntimeError(f"claude read-only con error: {res[:200]}")
        log(f"claude {model}@{alias} (solo lectura): {float(j.get('total_cost_usd') or 0):.2f} usd equiv")
        return res
    raise RuntimeError("ninguna cuenta de Claude disponible" + (f" (última: {ultimo[:160]})" if ultimo else ""))


def agente_json(llamar, prompt, requeridos, validar=None):
    """Llama a un agente que debe responder un JSON. Si la salida no es un JSON válido con los campos pedidos (o
    `validar` devuelve un error), reintenta UNA vez diciéndole qué estuvo mal. Devuelve (dict | None, salida cruda);
    None = salida inválida dos veces: el que llama la trata como bloqueo."""
    raw, err = "", ""
    for intento in (1, 2):
        p = prompt if intento == 1 else (prompt + f"\n\nTu respuesta anterior no sirvió ({err}). Responde SOLO con el "
                                         "JSON pedido, con todos sus campos, sin texto antes ni después.")
        raw = llamar(p)
        js = re.findall(r"\{.*\}", raw or "", re.S)
        try:
            d = json.loads(js[-1]) if js else None
            err = "" if js else "no encontré un JSON"
        except Exception as e:
            d, err = None, f"JSON inválido: {str(e)[:120]}"
        if isinstance(d, dict):
            faltan = [k for k in requeridos if k not in d]
            err = f"faltan los campos {faltan}" if faltan else (validar(d) if validar else "") or ""
            if not err:
                return d, raw
        log(f"salida de agente inválida (intento {intento}): {err}")
    return None, raw


KIRO_TOPE_PCT = 98.5        # por encima, el revisor pasa a Claude Sonnet (Kiro se reserva lo que queda)
KIRO_ERR_RE = re.compile(r"credit|quota|usage limit|limit reached|insufficient|unauthori[sz]ed|expired|throttl", re.I)
# 16-nov (B105): gpt-5.6-terra rechaza por filtro de contenido (CONTENT_FILTERED en ~/run/user/<uid>/kiro-log/kiro-chat.log)
# casi solo el encargo del atacante (69 % de 736 llamadas; revisor y gatekeeper ~0 %). kiro-cli lo dice en stderr.
KIRO_RECHAZO_RE = re.compile(r"refused to respond|cannot continue this conversation", re.I)
KIRO_FALLA_RE = re.compile(r"refused to respond|cannot continue this conversation|Failed to receive the next message|"
                           r"Improperly formed request|ModelTemporarilyUnavailable|Kiro is having trouble responding", re.I)
REVISOR_MODELOS = ("gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna")   # 23-nov (Juan): el mejor GPT para el revisor
ATACANTE_MODELOS = ("gpt-5.6-luna", "claude-sonnet-5.5")   # 16-nov (B105, Juan: «míralo con otro modelo de GPT»)


_KIRO_ACTIVA = {"alias": "principal", "xdg": ""}   # la última leída: si limits.json no se puede leer, se sigue con esta


def kiro_activa():
    """Cuenta de Kiro que eligió limits-watch: {"alias", "xdg"} o None si ninguna tiene créditos.
    27-oct: hay varias cuentas, cada una con su login en $XDG_DATA_HOME/kiro-cli ("" = la sesión por defecto)."""
    global _KIRO_ACTIVA
    try:
        lim = json.loads(LIMITS.read_text())
    except Exception:
        return _KIRO_ACTIVA
    if "kiro_activa" in lim:
        _KIRO_ACTIVA = lim["kiro_activa"]
    else:   # limits-watch de antes del 27-oct: solo la sesión por defecto
        pct = float(((lim.get("kiro") or {}).get("last") or {}).get("pct", 0))
        _KIRO_ACTIVA = {"alias": "principal", "xdg": ""} if pct < KIRO_TOPE_PCT else None
    return _KIRO_ACTIVA


def kiro_disponible():
    return kiro_activa() is not None


def kiro_env():
    """Entorno de kiro-cli con la cuenta activa (kiro_implement no lo usa: el delegado elige y rota cuentas solo)."""
    xdg = (kiro_activa() or {}).get("xdg")
    return {**ENV, "XDG_DATA_HOME": xdg} if xdg else ENV


def revisor(wt, prompt, modelos=REVISOR_MODELOS):
    """Revisión de solo lectura con un modelo distinto al del programador (Opus): Kiro GPT mientras tenga cupo; si no tiene o
    falla, Claude Sonnet. 16-nov (B105): prueba los modelos de Kiro en orden (un rechazo o una falla devuelve "" y pasa al
    siguiente). El atacante usa ATACANTE_MODELOS: gpt-5.6-terra le rechazaba el 69 % de los encargos."""
    if kiro_disponible():
        for m in modelos:
            out = kiro_read_only(wt, prompt, model=m)
            if out.strip() and not (len(out) < 400 and KIRO_ERR_RE.search(out)):
                return out
            log(f"revisor: Kiro {m} no respondió bien ({out.strip()[:120]!r}), sigo con el siguiente")
    return claude_read_only(wt, prompt, model="sonnet")


def analista(wt, prompt):
    """Análisis (previo a programar y de impacto en Nova): Claude Code si hay cupo; si no, Kiro con el mismo modelo.
    20-oct: con Kiro sin créditos devolvía vacío con rc=0 y 37 análisis de impacto se cerraron como «Sin impacto en Nova».
    Ahora una respuesta vacía o de error de Kiro es un error, para que la tarjeta se reintente y no siga con un vacío."""
    if claude_ok():
        try:
            return claude_read_only(wt, prompt)
        except Exception as e:
            log(f"analista: Claude falló ({str(e)[:120]}), sigo con Kiro")
    if not kiro_disponible():
        raise RuntimeError("analista: Claude sin cupo o con error y Kiro sin créditos: no hay quién analice")
    out = kiro_read_only(wt, prompt, model="claude-opus-5.5")
    if not out.strip() or (len(out) < 400 and KIRO_ERR_RE.search(out)):
        raise RuntimeError(f"analista: Kiro no respondió bien ({out.strip()[:120]!r})")
    return out


def claude_implement(wt, prompt, resume, tid):
    """Claude Code (Opus, suscripción) programa en el worktree con el mismo encargo que Kiro. Sin push ni PRs."""
    sf = STATE / "claude-sessions" / f"{tid}.txt"   # "alias session_id" (la sesión solo se retoma en la misma cuenta)
    sf.parent.mkdir(parents=True, exist_ok=True)
    try:
        prev_alias, prev_sid = (sf.read_text().split() + [""])[:2] if sf.exists() else ("", "")
        if not prev_sid:   # formato viejo: solo el id, de la cuenta principal
            prev_alias, prev_sid = cuentas_claude()[0]["alias"], prev_alias
    except Exception:
        prev_alias, prev_sid = "", ""
    j, r, alias, ultimo = None, None, "", ""
    extra = preparar_agente(wt)   # 17-nov (plan v3 §2.3 a): sin credenciales en el monorepo (fetch previo del runner)
    for cuenta in cuentas_disponibles():
        alias = cuenta["alias"]
        a = ["claude", "-p", "--model", "opus", "--effort", "max", "--permission-mode", "bypassPermissions", "--output-format", "json", "--strict-mcp-config"]
        if resume and prev_sid and prev_alias == alias:
            a += ["--resume", prev_sid]
        a += ["--disallowedTools", "Bash(git push:*)", "Bash(gh pr:*)", "Bash(gh api:*)", *NO_GH_ESCRITURA, *NO_DELEGAR]
        t0 = time.time()
        r = correr_en_grupo(claude_cmd(cuenta, a, f"Fischer: programar {tid}", "fischer-programar"),
                            input=ROL_PIPELINE + prompt + "\n\nNo hagas push ni abras PRs: deja el commit hecho en la rama actual.",
                            cwd=wt, env={**claude_env(cuenta), **extra}, timeout=4200)
        out = r.stdout or ""
        try:
            j = json.loads(out[out.find("{"):])
        except Exception:
            registrar_sesion("claude", f"opus@{alias}", t0, r.returncode or 1)
            ultimo, j = (out + (r.stderr or ""))[-6000:], None
            if claude_falla_cuenta(ultimo, alias):
                continue
            return r.returncode, ultimo
        registrar_sesion("claude", f"opus@{alias}", t0, 1 if j.get("is_error") else r.returncode,
                         usd=float(j.get("total_cost_usd") or 0), turnos=j.get("num_turns"))
        if j.get("is_error") and claude_falla_cuenta(j.get("result") or "", alias):
            ultimo, j = (j.get("result") or "")[:300], None
            continue
        break
    if j is None:
        return 1, f"[claude-code] ninguna cuenta disponible: {ultimo[:300]}"
    if j.get("session_id"):
        sf.write_text(f"{alias} {j['session_id']}")
    usd = float(j.get("total_cost_usd") or 0)
    AB_STATS.setdefault(tid, {}).setdefault("usd", 0.0)
    AB_STATS[tid]["usd"] += usd
    rc = 1 if j.get("is_error") else r.returncode
    return rc, f"{j.get('result') or ''}\n[claude-code] turnos={j.get('num_turns')} costo_equiv_usd={usd:.2f}"


def kiro_read_only(wt, prompt, model="gpt-5.6-sol"):
    """Kiro en solo lectura. Devuelve SOLO su respuesta final (sin traza de herramientas ni spinners).
    En el motor v1 sin TTY la respuesta va a stdout y las herramientas a stderr; ademas la
    respuesta final es el ultimo bloque que empieza con '> '."""
    if len(prompt.encode()) > 100_000:
        # Linux limita cada argumento a 128 KB (E2BIG): el encargo completo va a un archivo
        pf = Path.home() / "pipeline" / "state" / "prompts" / f"ro-{os.getpid()}-{int(time.time())}.md"
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(prompt)
        prompt = (f"Tu encargo completo está en {pf} (es largo: léelo entero con la herramienta de lectura, "
                  "por partes si hace falta, antes de responder). Sigue esas instrucciones al pie de la letra, "
                  "incluido el formato de respuesta que piden.")
    extra = preparar_agente(wt)   # 17-nov (plan v3 §2.3 a): sin credenciales en el monorepo
    t0 = time.time()
    r = subprocess.run(["kiro-cli", "chat", "--no-interactive", "--wrap", "never", "--agent-engine", "v1",
                        "--model", model, "--trust-tools=read,grep,glob,code", prompt],
                       cwd=wt, env={**kiro_env(), **extra}, capture_output=True, text=True, timeout=2400)
    registrar_sesion("kiro", model, t0, r.returncode, creditos=credits_in((r.stdout or "") + (r.stderr or "")))
    out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout or "").replace("\r", "")
    blocks = re.split(r"(?m)^> ", out)
    final = blocks[-1] if len(blocks) > 1 else out
    keep = [l for l in final.splitlines()
            if not re.match(r"^\s*[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]|^\s*▸ Credits:|^Command \w+ is rejected|^\s*- non-interactive mode", l)]
    credits = re.search(r"Credits:\s*([\d.]+)", (r.stdout or "") + (r.stderr or ""))
    if credits:
        log(f"kiro {model}: {credits.group(1)} creditos")
    # 16-nov (B105): con un rechazo en el primer turno kiro-cli sale con rc=0 y stdout vacío; después de usar herramientas,
    # con rc=1 y la traza sin el bloque «> ». Antes eso volvía como «respuesta» (vacía o basura). Ahora vuelve "" y el que
    # llama prueba el siguiente modelo. Una salida con rc=0 que ya trae su bloque final no se descarta.
    err = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stderr or "").replace("\r", "")
    falla, final = KIRO_FALLA_RE.search(err), len(blocks) > 1
    if (falla and not (r.returncode == 0 and final)) or (r.returncode != 0 and not final):
        motivo = ("rechazo por filtro de contenido" if KIRO_RECHAZO_RE.search(err) else
                  (falla.group(0)[:80] if falla else f"rc={r.returncode} sin respuesta final"))
        log(f"kiro {model}: sin respuesta ({motivo})")
        return ""
    return "\n".join(keep).strip()


# Fallos de los gates que NO son del código del cambio: el entorno de pruebas no pudo correr. No se le pasan al
# programador (gastaría una ronda "arreglando" algo que no es suyo): se repiten una vez y, si siguen, se bloquea.
INFRA_RE = re.compile(r"can not be used\. The folder .* already uses the test case|No hay acceso al contenedor|"
                      r"no pude preparar las bases de test|la migración de las bases de test FALLÓ|Cannot connect to the Docker daemon|"
                      r"SQLSTATE\[HY000\] \[2002\]|SQLSTATE\[HY000\] \[1049\]|Unknown database '|ERR_IPC_CHANNEL_CLOSED|Channel closed|ENOSPC|No space left on device|"
                      r"otro proceso reconstruye las bases|Allowed memory size of|Out of memory|Cannot allocate memory|"
                      r"MySQL server has gone away|Lost connection to (?:MySQL|server)|SQLSTATE\[HY000\] \[20(?:02|06|13)\]|"
                      r"Too many connections|Connection refused \[tcp://|Redis.*(?:connection|went away)|Resource temporarily unavailable|"
                      r"fork: retry|^Killed$|exit code 137|signal 9|sin linea base para", re.I | re.M)   # sin línea base: entorno (17-oct, A15)
# 14-nov (revisión del entorno de fun-api): líneas de repo-tests/fun-api.sh que citan tests o su salida («FAIL  <paquete>::<test>»,
# «FAIL> …» con la salida o el error de compilación, «FAIL lint …», «aviso> <test>»). INFRA_RE no se busca ahí: un test nuevo
# TestRedisConnection… en rojo o un «undefined: redisConnectionPool» pasaban por «entorno» (lo de B92 otra vez). Las fallas del
# entorno de ese hook salen en líneas «[fun-api] …». Ningún otro hook imprime líneas así (0 de 529 gate-logs de hermes).
FUNAPI_NO_INFRA_RE = re.compile(r"(?m)^(?:FAIL(?:[ \t]+\S+::|> | lint )|aviso> ).*$")


def gates_infra(out):
    """Línea que delata un fallo del entorno (no del cambio), o None.
    7-nov (B92): sin la línea «[afectados] backend: <lista de tests>» de affected-tests.sh: con re.I, «Redis.*connection» calzaba
    en los NOMBRES de tests (ProxyFailu«reDis»cordAlertTest … QueueGateway«Connection»HandlingTest) y accounts#1625 pasó 12
    corridas como «entorno» sin que el programador viera las 2 regresiones reales (t_9e0c70b7)."""
    out = re.sub(r"(?m)^\[afectados\] backend: .*$", "", out or "")
    # 14-nov: tampoco las líneas «[no-verificado] …» de un hook: son avisos de lo que no se pudo comprobar (p. ej. «el lint no
    # corrió: Cannot connect to the Docker daemon»), no la causa de un rojo; con un test fallando de verdad lo taparían.
    out = re.sub(r"(?m)^\[no-verificado\].*$", "", out)
    out = FUNAPI_NO_INFRA_RE.sub("", out)   # 14-nov (revisión): ni las líneas de fun-api.sh que citan tests o su salida
    m = INFRA_RE.search(out)
    return m.group(0)[:160] if m else None


def suite_fallo(fout):
    """Qué hacer con una suite completa (GATES_SCOPE=full) en rojo. 21-oct (auditoría de Horacio, mejora 3 de tests): se
    repetía entera SIEMPRE, y 29 de 43 repeticiones fueron inútiles (15 a 48 min cada una; 6 corridas full en t_c004f4ac).
      'sin_base'     suite-regression.sh salió 3: no hay línea base ni una cercana; repetir da lo mismo (es del entorno).
      'infra'        gates_infra(): problema del entorno; se repite una vez y, si sigue, la tarjeta espera (transient).
      'regresiones'  falló la suite backend: el paso [aislar] de suite-regression.sh ya volvió a correr SOLOS los archivos
                     que fallaron, con las bases reconstruidas. No se repite, salvo en la última ronda (ver _implement_flow).
      'sin_aislar'   falló la suite de un hook de repo-tests (nova, super-agents) que no tiene aislar, o los tests de front
                     (front afectado / vitest): se repite una vez, como antes.
      'fijo'         falló otro gate del cierre (gitleaks, osv, semgrep): determinista, no se repite.
    21-oct (revisión de g2): «front afectado» NO es determinista: en 3 de 4 suites full1 que fallaron solo por él, la
    repetición pasó y salió el PR (conversations#2436, #2431, #2407; t_434d2a52, t_ef56b92f, t_552826c9). Como «fijo»
    esas tarjetas habrían vuelto al programador por un vitest inestable."""
    res = gates_summary(fout)
    if re.search(r"^FAIL\s+suite backend completa.*\(exit 3\)", res, re.M) or "ni ninguna que la rama contenga" in (fout or ""):
        return "sin_base"
    # «sin linea base para X: comparo contra Y» es el aviso normal de suite-regression.sh (usa la más cercana), no un fallo
    if gates_infra(re.sub(r"(?m)^.*sin linea base para \S+: comparo contra.*$", "", fout or "")):
        return "infra"
    fails = re.findall(r"^FAIL\s+(.+)$", res, re.M)
    if any(f.startswith("suite backend completa") for f in fails):
        return "regresiones"
    if any(re.match(r"tests\b|front afectado|vitest\b", f) for f in fails):
        # 14-nov (revisión del entorno de fun-api): si el hook de fun-api solo marcó rojos deterministas (hallazgo de lint
        # nuevo, saltado nuevo, testdb que no migra) y ningún test en rojo, repetir la suite (23-25 min) da lo mismo.
        # Esas líneas solo las imprime repo-tests/fun-api.sh: para los demás repos no cambia nada.
        if (re.search(r"(?m)^FAIL lint |^FAIL[ \t]+\S+::.*\[saltado|^FAIL  scripts/testing/testdb no pudo migrar", fout or "")
                and not re.search(r"(?m)^FAIL[ \t]+\S+::(?!.*\[saltado)", fout or "")
                and not any(re.match(r"front afectado|vitest\b", f) for f in fails)):
            return "fijo"
        return "sin_aislar"
    return "fijo" if fails else "regresiones"


def gates(wt, base, full=False):
    rc, out = run([str(HOME / "pipeline" / "gates.sh"), wt, base], timeout=7200 if full else 5400,
                  env_extra={"GATES_SCOPE": "full"} if full else None)
    return rc, out


def gates_summary(out):
    return out[out.find("===== RESUMEN"):] if "===== RESUMEN" in out else out[-800:]


def no_verificado(out):
    """14-nov: líneas «[no-verificado] <texto>» que imprime un hook de tests (repo-tests/<repo>.sh) en la salida de gates: lo
    que el entorno NO pudo comprobar (tests saltados, lint que no corrió, suite sin -race). Sin repetir y en orden."""
    limpio = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out or "")
    return list(dict.fromkeys(x.strip()[:300] for x in re.findall(r"(?m)\[no-verificado\][ \t]*(\S.*)$", limpio)))[:12]


def gates_digest(out, tid="", tag=""):
    """Lo útil de una salida de gates para el feedback: resumen + líneas de fallo (no el final con los puntos de pytest).
    La salida completa queda en ~/pipeline/state/gate-logs/ para diagnosticar."""
    if tid:
        d = STATE / "gate-logs"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{tid}-{tag or int(time.time())}.log").write_text(out)
    clean = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)
    pat = (r"^(FAIL|FAILED|ERROR)\b|REGRESION|regresiones|Error:|error TS\d+|AssertionError|Traceback|exit code|"
           r"Tests:\s+\d+ failed|✗|⨯|failed asserting|No se pudieron|Killed|Timeout|timed out|ERR_")
    hits = [l for l in clean.splitlines() if re.search(pat, l)]
    return (gates_summary(clean) + "\n\nLÍNEAS DE FALLO:\n" + "\n".join(dict.fromkeys(hits))[:3500]
            + (f"\n\n(log completo: ~/pipeline/state/gate-logs/{tid}-{tag}.log)" if tid else ""))


def gates_short(out):
    """Una línea para el aviso: qué gates fallaron."""
    fails = re.findall(r"^FAIL\s+(.+?)(?: \(exit \d+\))?$", gates_summary(out), re.M)
    reg = re.search(r"(\d+) regresiones", out)
    return ", ".join(fails) + (f" ({reg.group(1)} regresiones)" if reg and reg.group(1) != "0" else "")


# ---------------------------------------------------------------- git / GitHub
def git(wt, *a):
    return run(["git", "-C", str(wt), *a])


def commit_all(wt, title):
    git(wt, "add", "-A")
    rc, _ = git(wt, "diff", "--cached", "--quiet")
    if rc != 0:
        git(wt, "commit", "-q", "-m", title[:72])


def branch_of(wt):
    return git(wt, "rev-parse", "--abbrev-ref", "HEAD")[1].strip()


def repo_of(wt):
    url = git(wt, "config", "--get", "remote.origin.url")[1].strip()
    m = re.search(r"github\.com[:/](.+?)(\.git)?$", url)
    return m.group(1) if m else None


def verificar_pr(repo, url, wt):
    """Hermes no le cree al flujo: comprueba en GitHub que el PR existe, está abierto, es borrador y su head es
    el commit local. Devuelve la lista de problemas (vacía = verificado)."""
    if DRY:
        return []
    num = url.rsplit("/", 1)[-1]
    local = git(wt, "rev-parse", "HEAD")[1].strip()
    # GitHub tarda unos segundos en mover el head del PR después de un push a una rama que ya tenía PR: se reintenta
    # antes de declarar que no coincide (14-oct: #2292 quedó bloqueado por leerlo un instante antes).
    # 21-oct: tres PRs de Nova (#827, #836, #731) quedaron bloqueados con el head ya correcto: 40 s no alcanzaron. Ahora 2 min.
    for intento in range(24):
        rc, out = run(["gh", "pr", "view", num, "-R", repo, "--json", "state,isDraft,headRefOid,headRefName"])
        try:
            d = json.loads(out)
        except Exception:
            return [f"no pude leer el PR #{num}: {out[-200:]}"]
        if d.get("headRefOid") == local:
            break
        time.sleep(5)
    probs = []
    if d.get("state") != "OPEN":
        probs.append(f"el PR está {d.get('state')}")
    if not d.get("isDraft"):   # 18-oct (nova#692): un PR que ya existía puede estar listo (merge-auto o una persona lo pasó); no frena
        log(f"verificación: el PR #{num} no es borrador (se reutilizó uno existente); sigo")
    if d.get("headRefOid") != local:
        probs.append(f"head del PR {str(d.get('headRefOid'))[:9]} ≠ commit local {local[:9]}")
    if d.get("headRefName") != branch_of(wt):
        probs.append(f"rama del PR {d.get('headRefName')} ≠ rama local {branch_of(wt)}")
    return probs


def rama_base(path):
    """Rama principal remota de un clon (origin/main en casi todos; frontend-library usa origin/production)."""
    rc, out = git(path, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    return out.strip() if rc == 0 and out.strip().startswith("origin/") else "origin/main"


def base_efectiva(wt, base):
    """Base para los diffs (revisor, QA, tamaño, fail-to-pass). 17-oct (#2378, lección A10): si la rama ya mergeó un main
    más nuevo que `base`, el diff contra `base` incluye todo lo que entró a main desde entonces: el QA grabó la feature de
    otro PR y el revisor veía cambios ajenos. Los gates reciben la base original (gates.sh avanza la suya y su línea base
    está cacheada por sha)."""
    rc, mb2 = git(wt, "merge-base", rama_base(wt), "HEAD")
    mb2 = mb2.strip()
    if rc == 0 and mb2 and mb2 != base and git(wt, "merge-base", "--is-ancestor", base, mb2)[0] == 0:
        return mb2
    return base


def ensure_pr(wt, repo, title, body):
    br = branch_of(wt)
    # 17-oct (nova#692, dos veces): si la rama remota del PR tiene commits que la copia local no, el push se rechaza
    # (non-fast-forward). Se traen antes de subir; si chocan, se aborta y se reporta en vez de forzar.
    git(wt, "fetch", "-q", "origin", br)
    if git(wt, "rev-parse", "--verify", "-q", f"origin/{br}")[0] == 0 and git(wt, "merge-base", "--is-ancestor", f"origin/{br}", "HEAD")[0] != 0:
        mrc, mout = git(wt, "merge", "--no-edit", f"origin/{br}")
        if mrc != 0:
            git(wt, "merge", "--abort")
            return None, f"push falló: la rama remota {br} tiene cambios que chocan con los locales: {mout[-300:]}"
    etiqueta = []
    if str(repo or "").lower() == MONO.lower():
        # 17-nov (plan v3 §4.6): en el monorepo, nada fuera de <destino>/ (ni en <destino>/.github/) sale en el PR; el pre-push
        # del clon lo vuelve a mirar. El PR lleva la etiqueta app:<app> (la usan merge-auto, issue_obsolete y conflict_radar).
        regla = regla_mono(wt)
        dest = destino_de(regla)
        if am is None or not regla or not dest:
            return None, f"alcance: no sé de qué app del monorepo es {wt} (regla {regla}, apps_mono {'sí' if am else 'no'})"
        try:
            fuera = am.fuera_de_alcance(str(wt), rama_base(wt))
        except Exception as e:
            return None, f"alcance: no pude comprobar los archivos ({str(e)[:200]})"
        if fuera:
            return None, f"alcance: archivos fuera de {dest}/: {', '.join(list(fuera)[:10])}"
        etiqueta = ["--label", f"app:{app_de(regla)}"]
    rc, out = publish(["git", "-C", wt, "push", "-u", "origin", br])
    if rc != 0:
        return None, f"push falló: {out[-500:]}"
    rc, out = run(["gh", "pr", "list", "-R", repo, "--head", br, "--state", "open", "--json", "url", "--jq", ".[0].url"])
    if out.strip().startswith("http"):
        return out.strip().splitlines()[0], None
    rc, out = publish(["gh", "pr", "create", "--draft", "-R", repo, "--base", rama_base(wt).split("/", 1)[1], "--head", br, "--title", title[:120],
                   *etiqueta, "--body-file", "-"], inp=body)
    url = re.search(r"https://github\.com/\S+/pull/\d+", out)
    return (url.group(0), None) if url else (None, f"gh pr create falló: {out[-500:]}")


# ---------------------------------------------------------------- checkouts compartidos
def slots_de(repo):
    """Checkouts de un repo fcdev en orden: el de siempre (slot 0) y los worktrees de slot.py (cada uno con su
    contenedor y su MySQL/Redis de test)."""
    try:
        cfg = json.loads(SLOTS_F.read_text()).get(repo) or []
    except Exception:
        cfg = []
    return [str(SHARED[repo])] + [x["path"] for x in sorted(cfg, key=lambda x: x.get("k", 0)) if x.get("k") and x.get("path")]


def slot_info(path):
    """FC_* del slot que contiene `path` (contenedor, MySQL de test...)."""
    out = run(["python3", str(HOME / "pipeline" / "slot.py"), "env", str(path)])[1]
    return dict(re.findall(r"(FC_\w+)=('[^']*'|\S+)", out)) if out else {}


def slot_contenedor(path, repo):
    c = slot_info(path).get("FC_CONTAINER", "").strip("'")
    return c or f"fc-{repo}"


def soltar_slot(d):
    """Al terminar una tarea: el checkout queda limpio y suelto (detached) para que su rama pueda usarse en otro slot."""
    try:
        clean(d)
        git(d, "checkout", "-q", "--detach")
    except Exception as e:
        log(f"slot {d}: no pude soltarlo ({str(e)[:120]})")


def base_of(repo):
    """Base del día para un checkout compartido: la fija sync-repos.py cada mañana (origin/main de ese momento),
    así la línea base de la suite se calcula una vez al día y no por issue."""
    f = STATE / f"base-{repo}.sha"
    sha = f.read_text().strip() if f.exists() else ""
    vieja = f.exists() and time.time() - f.stat().st_mtime > 24 * 3600   # el pull diario puede estar pausado
    if not sha or vieja or git(SHARED[repo], "cat-file", "-e", sha)[0] != 0:
        git(SHARED[repo], "fetch", "-q", "origin")
        sha = git(SHARED[repo], "rev-parse", "origin/main")[1].strip()
        f.write_text(sha)
    return sha


def clean(d):
    # 17-nov (plan v3 §4.6, C16): los -e de git clean son relativos a la raíz del repo; en el monorepo la app está en
    # <prefijo> (apps/<app>/). En un repo viejo el prefijo es vacío y queda como antes.
    rc, pre = git(d, "rev-parse", "--show-prefix")
    pre = pre.strip() if rc == 0 and "\n" not in pre.strip() else ""
    git(d, "reset", "-q", "--hard")
    git(d, "clean", "-qfd", "-e", f"{pre}back/.env", "-e", f"{pre}back/compose.yml", "-e", "node_modules", "-e", "vendor",
        "-e", ".claude")


def prepare_shared(t, repo, branch):
    """Deja el checkout compartido limpio en `branch` (nueva desde la base del día, o la existente si es
    una ronda posterior) y garantiza la línea base de tests de esa base. Devuelve la base (sha)."""
    d = t.get("workspace_path") or str(SHARED[repo])   # el slot que le tocó a la tarea (slots_de)
    if cortada(repo) and not en_mono(d):   # 17-nov (plan v3 §2.7): el clon viejo de una app cortada no se prepara
        raise RuntimeError(f"Congelado: se trabaja en el monorepo: {repo} está cortada y {d} es su clon viejo (plan v3 §2.7)")
    base = base_of(repo)
    bl = HOME / "pipeline" / "baselines" / f"{repo}-{base}.tsv"
    clean(d)
    sync_deps(repo, d, base)
    import fcntl
    blf = open(STATE / f"baseline-{repo}.lock", "w")
    fcntl.flock(blf, fcntl.LOCK_EX)   # si otro slot está calculando la misma línea base, espera y la reusa   # ANTES de la línea base: con vendor/migraciones viejas la suite no arranca (13-oct)
    if not bl.exists():
        mins = {"conversations": 30, "accounts": 80, "communities": 10}.get(repo, 30)
        notify(f"**Fischer** · preparo la línea base de tests de **{repo}** en `{base[:9]}` (~{mins} min) antes de empezar {label(t['title'])}")
        git(d, "checkout", "-q", "--detach", base)
        rc, out = run([str(HOME / "pipeline" / "suite-regression.sh"), str(d), base, "--baseline"], timeout=3 * 3600)
        log(f"línea base {repo}@{base[:9]}: {out.strip()[-200:]}")
        clean(d)
        if re.search(r"\b0 pasan, 0 fallan", out) or not bl.exists():
            bl.unlink(missing_ok=True)   # una línea base vacía haría que toda falla previa cuente como regresión
            # si main avanzó desde la base del día (p. ej. se mergeó el arreglo de la suite), el reintento usa main:
            # el 21-oct accounts#1223 arregló la suite a las 14 h y 17 tarjetas siguieron fallando sobre la base de la mañana
            git(SHARED[repo], "fetch", "-q", "origin")
            nueva = git(SHARED[repo], "rev-parse", "origin/main")[1].strip()
            if nueva and nueva != base:
                (STATE / f"base-{repo}.sha").write_text(nueva)
                log(f"base del día de {repo}: {base[:9]} -> {nueva[:9]} porque la línea base no arrancó")
            raise RuntimeError(f"la línea base de {repo}@{base[:9]} salió vacía (la suite no arrancó): {out.strip()[-300:]}")
    blf.close()
    exists = git(d, "rev-parse", "--verify", "-q", branch)[0] == 0
    resp = respaldo_de(branch)
    if not exists and resp and git(d, "ls-remote", "--heads", "origin", resp)[1].strip():
        # la rama local se perdió (slot limpiado) pero quedó su respaldo de cuando se trabó: se retoma desde ahí
        git(d, "fetch", "-q", "origin", f"+refs/heads/{resp}:refs/remotes/origin/{resp}")
        exists = git(d, "branch", branch, f"origin/{resp}")[0] == 0
        log(f"{t['id']}: retomo {branch} desde el respaldo {resp}")
    if not exists and git(d, "ls-remote", "--heads", "origin", branch)[1].strip():
        # 29-oct (B56): la rama no está en este VPS pero su PR sí está en GitHub. Pasa con los PRs que se hicieron en otra
        # máquina (hermes antes del 28-oct, o vps2/vps3 desde que accounts se reparte) y vuelven por CI, conflicto o para
        # actualizarlos: antes se creaba una rama NUEVA desde la base y el programador trabajaba sin el código del PR.
        git(d, "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        exists = git(d, "branch", branch, f"origin/{branch}")[0] == 0
        log(f"{t['id']}: retomo {branch} desde la cabeza del PR en GitHub")
    rc, out = git(d, "checkout", "-q", branch) if exists else git(d, "checkout", "-q", "-B", branch, base)
    otro = re.search(r"(?:already (?:checked out|used by worktree) at|ya .*? en) '([^']+)'", out or "")
    if rc != 0 and otro:   # la rama quedó tomada en otro slot: si ese slot está libre, se suelta y se reintenta
        with lock:
            ocupado = otro.group(1) in running.values()
        if not ocupado:
            soltar_slot(otro.group(1))
            rc, out = git(d, "checkout", "-q", branch) if exists else git(d, "checkout", "-q", "-B", branch, base)
    if rc != 0:
        raise RuntimeError(f"no pude preparar {repo} en {branch}: {out[-300:]}")
    if exists:  # ronda posterior: la base real es el merge-base de la rama
        base = git(d, "merge-base", branch, base)[1].strip() or base
    return base


def sync_deps(repo, d, base):
    """Si la base cambió desde la última tarea en este checkout: composer install y migraciones nuevas
    (desarrollo y test). El pull diario no puede hacerlo porque el checkout casi nunca está en main."""
    k = slot_info(d).get("FC_SLOT", "0").strip("'")
    f = STATE / (f"prepared-{repo}.sha" if k == "0" else f"prepared-{repo}-s{k}.sha")
    prev = f.read_text().strip() if f.exists() else ""
    if prev == base:
        return
    files = git(d, "diff", "--name-only", prev, base)[1] if prev else ""
    c = slot_contenedor(d, repo)
    if not prev or "back/composer.lock" in files or "back/composer.json" in files:
        rc, out = run(["docker", "exec", c, "composer", "install", "-q", "--no-interaction"], timeout=1800)
        if rc and re.search(r"lock file|does not satisfy|not up to date", out, re.I):
            # el composer.lock no se versiona en algunos repos y queda viejo cuando main cambia composer.json (16-oct:
            # platform-gate ^0.7 rompió accounts y communities): se actualizan los paquetes propios
            rc, out = run(["docker", "exec", c, "composer", "update", "funnelchat20/*", "-W", "-q", "--no-interaction"], timeout=1800)
        log(f"{repo}: composer install rc={rc} {out.strip()[-200:] if rc else ''}")
    if not prev or "back/database/migrations/" in files:
        git(d, "checkout", "-q", "--detach", base)
        rc1, _ = run(["docker", "exec", c, "php", "artisan", "migrate", "--force"], timeout=1800)
        rc2, _ = run(["fctest", repo, "--artisan", "migrate", "--force"], timeout=1800,
                     env_extra={"FCTEST_DIR": str(d)}) if repo != "accounts" else (0, "")
        log(f"{repo}: migraciones dev rc={rc1} test rc={rc2}")
        clean(d)
    f.write_text(base)


def deliver_local(wt, base, slug):
    """Sin push: deja el arreglo como .patch para revisarlo/aplicarlo, y comprueba si aplica sobre main actual."""
    ENTREGAS.mkdir(parents=True, exist_ok=True)
    p = ENTREGAS / f"{slug}.patch"
    rc, out = git(wt, "format-patch", "--stdout", f"{base}..HEAD")
    p.write_text(out)
    git(wt, "fetch", "-q", "origin")
    rc, out = git(wt, "merge-tree", "--write-tree", "--name-only", rama_base(wt), "HEAD")
    if rc == 0:
        note = "aplica limpio sobre main actual"
    else:
        files = [l for l in out.splitlines()[1:] if l.strip() and not l.startswith(("Auto-merging", "CONFLICT"))][:8]
        note = "CHOCA con main actual (" + ", ".join(files) + "): revisar si main ya trae un arreglo equivalente"
    return f"{p} · {note}"


def notas_mantenedor(rep):
    """14-nov (alcance completo): la sección «## NOTES FOR THE MAINTAINER» de la respuesta del programador (lo que el diff no
    resuelve y decide el mantenedor: preguntas exactas, datos de producción, alertas como texto). Va hasta el siguiente
    encabezado del mismo nivel o hasta «VERIFICACIÓN PRE-ENTREGA»; si la sección viene más de una vez, la última no vacía.
    Se recorre línea por línea (revisión del 14-nov): dentro de una cerca ``` o ~~~ nada corta (las notas traen el comando de
    solo lectura y la regla de alerta como texto, y un «# comentario» de shell o de YAML se tomaba por encabezado y se perdía
    el resto sin aviso); «VERIFICACIÓN PRE-ENTREGA» corta solo si la línea EMPIEZA con ese título (no si una frase lo
    nombra), y la cola «[claude-code] turnos=…» que agrega claude_implement no entra al archivo ni al cuerpo del PR."""
    rep, ult = rep or "", ""
    for m in re.finditer(r"(?im)^[ \t]*(#{1,4})[ \t]*NOTES FOR THE MAINTAINER\b[^\n]*\n", rep):
        nivel, cerca, pos = len(m.group(1)), False, m.end()
        for l in rep[m.end():].splitlines(keepends=True):
            if l.startswith("[claude-code] turnos="):   # también con una cerca sin cerrar
                break
            if re.match(r"[ \t]*(```|~~~)", l):
                cerca = not cerca
            elif not cerca and (re.match(rf"[ \t]*#{{1,{nivel}}}[ \t]+\S", l)
                                or re.match(r"(?i)[ \t]*[#*_>\"«]*[ \t]*VERIFICACI[OÓ]N PRE-ENTREGA", l)):
                break
            pos += len(l)
        ult = rep[m.end():pos].strip() or ult
    return ult[:20000]


def guardar_notas(wt, notas):
    """Deja las notas para el mantenedor en entregas/<slug>.notes.md (el mismo slug que el .patch de la entrega local).
    Sin notas (revisión del 14-nov): si quedó un .notes.md de una entrega anterior de la misma rama, se aparta como
    <slug>.notes.anterior.md para que no pase por las notas del .patch nuevo, y devuelve None."""
    ENTREGAS.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^\w.-]+", "-", branch_of(wt).split("/", 1)[-1])
    p = ENTREGAS / f"{slug}.notes.md"
    if not (notas or "").strip():
        if p.exists():
            p.replace(ENTREGAS / f"{slug}.notes.anterior.md")
        return None
    p.write_text(notas.strip() + "\n")
    return p


def notas_al_bloquear(wt, repo, notas, tid=""):
    """14-nov (revisión): al bloquear por «no converge» o «sin mejora neta» la rama conserva el trabajo y la puede rescatar
    una persona, pero las notas del programador vivían solo en el estado de rondas: se dejan igual en entregas/. Devuelve
    la línea para el motivo del bloqueo ("" si no hay notas o el repo no es de alcance completo)."""
    if not (notas and alcance_completo(repo)):
        return ""
    try:
        return f"\nNotas del programador para el mantenedor: {guardar_notas(wt, notas)}"
    except Exception as e:   # el bloqueo no se pierde por no poder escribir las notas
        log(f"{tid}: no pude guardar las notas para el mantenedor: {str(e)[:160]}")
        return ""


def resumen_listo(res):
    """29-oct (B51, Juan): el aviso «Listo» de Discord es el link del PR y UN párrafo con lo que se hizo y por qué, sin rutas
    de archivos. Los PR con los que puede chocar van por número y autor. El detalle completo queda en el resultado de la
    tarjeta. Los resultados sin ese formato (obsoleta, sin cambios, impacto sin PR) salen como antes."""
    campo = lambda n: ((re.search(rf"^{n}:[ \t]*(.+)$", res, re.M) or [None, ""])[1]).strip()
    que, por = campo("De qué trata"), campo("Por qué mergear")
    if not (que or por):
        return res[:1500]
    texto = " ".join(x if x.endswith((".", "!", "?")) else x + "." for x in (que, por) if x)
    texto = re.sub(r"\s*\(?`?(?:[\w.-]+/)+[\w.-]+\.(?:php|py|tsx?|jsx?|go|vue|json|ya?ml|sql|blade\.php)(?::\d+)?`?\)?", "", texto)
    prs = list(dict.fromkeys(re.findall(r"PR #(\d+) de ([\w.-]+)", campo("Conflictos posibles"))))
    if prs:
        texto += " Puede chocar con " + ", ".join(f"#{n} ({a})" for n, a in prs[:6]) + (" y otros" if len(prs) > 6 else "") + "."
    pr = campo("PR")
    return (f"PR: {pr}\n" if pr else "") + texto[:900]


# ---------------------------------------------------------------- flujos
REVIEW_FMT = """Termina con estas líneas EXACTAS (rellenas):
VEREDICTO: APROBADO  (o)  VEREDICTO: CAMBIOS
De qué trata: <1-2 frases>
Por qué mergear: <1-2 frases: qué arregla o qué evita>
Riesgo: <bajo/medio/alto y por qué; menciona si toca auth, pagos, migraciones, contratos de API o datos de otros tenants>
No verificado: <qué NO se pudo comprobar (p. ej. "no se probó contra la API real de conversations", "sin test de UI"); "nada" si todo quedó cubierto>
Si pides CAMBIOS, antes lista cada uno con archivo:línea y qué hacer. Nada de estilo.
PIDE CAMBIOS SOLO por defectos del código del diff que el implementador pueda corregir dentro del repo (bug, hueco de seguridad, test que no reproduce el problema, regresión). NO pidas como condición para aprobar: evidencia de producción o staging (trazas, conteos, consultas a bases reales), auditorías de otros repositorios o de archivos fuera del worktree, ejecutar scripts con --apply, decisiones de producto, ni reejecutar gates o comandos que tu modo solo lectura no puede correr. Todo eso va en 'No verificado' o como seguimiento operativo y NO impide el VEREDICTO: APROBADO. Si en una ronda anterior ya pediste algo y se corrigió, no inventes exigencias nuevas de mayor alcance."""


REVIEW_JSON = """
CONTRATO DE SALIDA (obligatorio): después de las líneas anteriores, termina con un bloque ```json así:
{"veredicto": "APROBADO" o "CAMBIOS",
 "bloqueantes": [{"archivo": "ruta/del/archivo", "linea": 123, "fallo": "qué falla en concreto (bug, seguridad, datos de otro tenant, regresión, test que no reproduce el problema)", "arreglo": "qué hacer"}],
 "menores": ["mejoras opcionales, estilo, nombres, docs"]}
"CAMBIOS" SOLO si hay al menos un bloqueante con archivo, línea y un fallo concreto de correctitud, seguridad o datos. Lo opinable, de estilo o de alcance mayor va en "menores" y NO bloquea."""


def parse_review(review):
    """(veredicto, bloqueantes válidos, menores). Si el revisor pide CAMBIOS sin un bloqueante concreto, cuenta
    como APROBADO (los menores pasan al resumen). Sin JSON: se cae al regex VEREDICTO de siempre."""
    # El JSON puede venir cercado (```json ... ```) o suelto: Kiro imprime "json\n{...}" sin las comillas invertidas.
    # Hasta el 14-oct solo se aceptaba el cercado: TODAS las revisiones con CAMBIOS se leyeron sin bloqueantes.
    d = None
    for m in reversed(list(re.finditer(r'\{\s*"veredicto"', review or ""))):
        try:
            cand, _ = json.JSONDecoder().raw_decode(review[m.start():])
        except Exception:
            continue
        if isinstance(cand, dict):
            d = cand
            break
    if d is not None:
        try:
            bl = [b for b in d.get("bloqueantes") or [] if isinstance(b, dict) and b.get("archivo") and b.get("fallo")]
            men = [str(m) for m in d.get("menores") or []]
            v = "CAMBIOS" if str(d.get("veredicto", "")).upper().startswith("CAMBIOS") and bl else "APROBADO"
            return v, bl, men
        except Exception:
            pass
    m = re.search(r"VEREDICTO:\s*(APROBADO|CAMBIOS)", review)
    return (m.group(1) if m else None), [], []


def bloqueantes_de_otro_repo(wt, bl):
    """7-nov (B92): bloqueantes del revisor sobre archivos de OTRO repo (una ruta absoluta de ~/Funnelchat/<otro repo>/…, o
    «<otro repo>/…» relativa que no existe en el worktree). El programador no los puede corregir desde esta rama: #2676
    (t_14d71313) gastó 3 rondas en un lock de super-agents/…/ai_assistant_activity.py que la spec dejaba fuera. Un archivo del
    MISMO repo fuera del diff sigue bloqueando (puede ser un llamador que el cambio rompió), y también lo que no se pueda ubicar."""
    if en_mono(wt):
        return bloqueantes_de_otra_app(wt, bl)   # 17-nov (plan v3 §4.6, C13)
    base_repos = os.path.realpath(Path.home() / "Funnelchat")
    try:
        hermanos = {d.name for d in Path(base_repos).iterdir() if d.is_dir() and (d / ".git").exists()}
    except Exception:
        return []

    def repo_de(ruta):   # ~/Funnelchat/accounts-worktrees/fischer-slot1/... -> accounts
        rel = os.path.relpath(os.path.realpath(ruta), base_repos)
        if rel == "." or rel.startswith(".."):
            return None
        r = rel.split(os.sep, 1)[0]
        return r[:-len("-worktrees")] if r.endswith("-worktrees") else r

    mio = repo_de(wt)
    if not mio:
        return []
    fuera = []
    for b in bl:
        a = str(b.get("archivo") or "").strip().strip("`").split(":")[0]
        if not a:
            continue
        if os.path.isabs(a):
            r = repo_de(a)
            if r and r != mio and r in hermanos:
                fuera.append(b)
            continue
        a = a[2:] if a.startswith("./") else a
        primero = a.split("/", 1)[0]
        if primero != mio and primero in hermanos and not os.path.exists(os.path.join(wt, primero)):
            fuera.append(b)
    return fuera


def bloqueantes_de_otra_app(wt, bl):
    """17-nov (plan v3 §4.6, C13): B92 en el monorepo. «Otro repo» = un archivo bajo apps/<otra>/ o packages/<otro>/ (ruta
    absoluta en cualquier copia del monorepo, o relativa a la raíz del worktree) que no sea la carpeta de la regla de la
    tarjeta. Lo que está dentro de la propia app, o no se puede ubicar, sigue bloqueando."""
    dest = destino_de(regla_mono(wt))
    if not dest:
        return []
    top = git(wt, "rev-parse", "--show-toplevel")[1].strip()
    raices = [os.path.realpath(x) for x in (top, str(HOME / "repos" / "Funnelchat"), str(HOME / "repos" / "ro" / "Funnelchat")) if x]
    otra = re.compile(r"^(apps|packages)/[\w.-]+(/|$)")
    fuera = []
    for b in bl:
        a = str(b.get("archivo") or "").strip().strip("`").split(":")[0]
        if not a:
            continue
        if os.path.isabs(a):
            ra = os.path.realpath(a)
            rel = next((os.path.relpath(ra, r) for r in raices if ra == r or ra.startswith(r + os.sep)), None)
            if rel is None and _bajo(ra, _MONO_RAICES):   # otro worktree del monorepo: ~/repos/Funnelchat-wt/<regla>/<n>/apps/…
                m = re.search(r"/((?:apps|packages)/[\w.-]+(?:/.*)?)$", ra)
                rel = m.group(1) if m else None
        elif a.startswith("../"):   # relativa a la carpeta de la app (el cwd del revisor): ../<otra>/… → apps/<otra>/…
            ra = os.path.realpath(os.path.join(wt, a))
            rel = next((os.path.relpath(ra, r) for r in raices if ra.startswith(r + os.sep)), None)
        else:
            a = a[2:] if a.startswith("./") else a
            rel = a if otra.match(a) and not os.path.exists(os.path.join(wt, a)) else None
        if rel and otra.match(rel) and not (rel == dest or rel.startswith(dest + "/")):
            fuera.append(b)
    return fuera


def blockers_text(bl):
    return "\n".join(f"- {b.get('archivo')}:{b.get('linea', '?')} — {b.get('fallo')} → {b.get('arreglo', '')}" for b in bl)


TEST_RE = re.compile(r"((^|/)tests?/.*(Test\.php|test_[^/]*\.py)$)|(\.(test|spec)\.[jt]sx?$)")
# 14-nov (alcance completo): los tests de Go. El test-writer BORRABA los _test.go de fun-api (para él no eran tests) y nunca
# congelaba ninguno. Van aparte y solo los usa test_writer_phase con alcance_completo: TEST_RE queda como estaba porque
# también decide el nivel de la revisión (risk_tier) y ahí un _test.go tiene que seguir contando (revisión del 14-nov: con
# _test.go en TEST_RE una entrega de 10 líneas de código + 240 de test bajaba de «completa» a «liviana» y el atacante no
# corría si la única ruta sensible era la del test). TEST_APOYO_RE: lo que un test de Go necesita y no termina en _test.go.
TEST_GO_RE = re.compile(r"_test\.go$")
TEST_APOYO_RE = re.compile(r"(^|/)(testdata|testutil)/")
SENSITIVE_RE = re.compile(r"auth|login|token|password|secret|crypt|bearer|sanctum|permission|polic|gate|middleware|"
                          r"tenant|workspace|payment|billing|stripe|hotmart|wallet|webhook|migration|credential", re.I)


def changed_files(wt, base):
    return [f for f in git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].splitlines() if f.strip()]


def test_writer_phase(t, spec, base):
    """Fase TEST-WRITER (separar quién escribe los tests de quién implementa): Kiro escribe SOLO tests que reproducen el
    bug y deben FALLAR con el código actual. Se congelan con un hash: el implementador no los puede modificar.
    Devuelve (frozen {ruta: sha256}, commit de los tests, nota)."""
    import hashlib
    wt, tid = t["workspace_path"], t["id"]
    before = git(wt, "rev-parse", "HEAD")[1].strip()
    completo = alcance_completo(repo_tarjeta(t))   # 14-nov: solo ahí cuentan los _test.go; en los demás repos, como estaba
    es_test = lambda f: bool(TEST_RE.search(f) or (completo and TEST_GO_RE.search(f)))
    prompt = (spec + "\n\nFASE TEST-WRITER (NO implementes el arreglo): escribe SOLO tests (archivos de test del repo, en el estilo "
              "del archivo vecino) que reproduzcan el problema del issue y cubran los escenarios del ANÁLISIS PREVIO. "
              "Deben FALLAR con el código actual por la razón correcta (el bug), no por errores de sintaxis o imports. "
              "Recorre el camino real (entrada pública → resultado observable). No toques código de producción. "
              "Córrelos con `fctest <repo> <archivo>` o `uv run pytest <archivo>` para confirmar que fallan. Deja el commit hecho."
              + contexto_repo(repo_tarjeta(t), "tests"))   # 14-nov: alcance completo (cómo se prueba ese repo); "" en los demás
    for intento in (1, 2):
        rc, rep = (claude_implement(wt, prompt, intento > 1, f"{t['id']}-tw") if claude_ok()
                   else kiro_implement(wt, prompt, intento > 1))
        # Fuera todo lo que no sea test (el test-writer no implementa)
        for f in changed_files(wt, before):
            if not es_test(f):
                if git(wt, "cat-file", "-e", f"{before}:./{f}")[0] == 0:   # 17-nov (plan v3 §4.6): ./ = desde la carpeta de la app
                    git(wt, "checkout", before, "--", f)
                # 14-nov (alcance completo): un fixture o helper NUEVO del test (testdata/, testutil/) se queda; sin él el
                # test no compila y se congelaba «fallando» por la razón equivocada. Uno que ya existía se revierte igual.
                elif not (completo and TEST_APOYO_RE.search(f)):
                    (Path(wt) / f).unlink(missing_ok=True)
        commit_all(wt, "test: reproducir el problema del issue (tests congelados)")
        tests = [f for f in changed_files(wt, before) if es_test(f)]
        if not tests:
            prompt += "\n\nNo quedó ningún archivo de test en el commit. Escribe al menos un test del bug."
            continue
        trc, tout = run([str(HOME / "pipeline" / "run-tests.sh"), wt, *tests], timeout=2400)
        # 14-nov (alcance completo): solo 1 es «los tests fallan»; 2, 124 o 137 (entorno, tiempo, memoria) no congelan nada
        if trc == 3 or (completo and trc not in (0, 1)):
            return {}, "", "no se pudo correr los tests de este repo (sin congelar)"
        if trc != 0:
            frozen = {f: hashlib.sha256((Path(wt) / f).read_bytes()).hexdigest() for f in tests if (Path(wt) / f).exists()}
            commit = git(wt, "rev-parse", "HEAD")[1].strip()
            kb("comment", tid, f"[kiro-runner] test-writer: {len(frozen)} test(s) congelado(s) que FALLAN con el código actual:\n"
                               + "\n".join(frozen) + f"\n{tout[-800:]}")
            traza("test-writer", "programador", "tests que fallan", tests=len(frozen))
            return frozen, commit, f"{len(frozen)} test(s) congelados"
        prompt += ("\n\nTus tests PASAN con el código actual: no reproducen el bug. Reescríbelos para que fallen por el "
                   f"problema del issue.\n{tout[-1200:]}")
    kb("comment", tid, "[kiro-runner] test-writer: no logró tests que fallen con el código actual; sigue sin tests congelados.")
    return {}, "", "sin tests congelados (no se logró un test que falle con el código actual)"


def enforce_frozen(wt, frozen, frozen_commit):
    """Si el implementador tocó/borró un test congelado, se restaura desde el commit del test-writer. Devuelve la lista."""
    import hashlib
    touched = []
    for f, h in frozen.items():
        fp = Path(wt) / f
        if not fp.exists() or hashlib.sha256(fp.read_bytes()).hexdigest() != h:
            git(wt, "checkout", frozen_commit, "--", f)
            touched.append(f)
    if touched:
        commit_all(wt, "test: restaurar tests congelados")
    return touched


def conflict_radar(wt, base):
    """Archivos que este cambio comparte con PRs abiertos de OTRAS personas (riesgo de conflicto/duplicado)."""
    repo = repo_of(wt)
    filtro = []
    if str(repo or "").lower() == MONO.lower():
        # 17-nov (plan v3 §4.6, C13): los archivos de un PR vienen desde la raíz del monorepo: el diff propio también
        # (--no-relative; el clon tiene diff.relative=true), y solo los PRs de la misma app
        mine = {f for f in git(wt, "diff", "--no-relative", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].splitlines()
                if f.strip()}
        regla = regla_mono(wt)
        filtro = ["--label", f"app:{app_de(regla)}"] if regla else []
    else:
        mine = set(changed_files(wt, base))
    if not repo or not mine:
        return ""
    rc, out = run(["gh", "pr", "list", "-R", repo, "--state", "open", "--limit", "100", *filtro,
                   "--json", "number,author,title,files,headRefName"])
    try:
        prs = json.loads(out) if rc == 0 else []
    except Exception:
        return ""
    hits = []
    for pr in prs:
        if pr_de_jerry(pr):   # 17-nov (cuenta propia): antes, cualquier PR de juanmanuelcanchala-ai
            continue
        both = mine & {f["path"] for f in pr.get("files") or []}
        if both:
            hits.append(f"PR #{pr['number']} de {pr['author']['login']} ({pr['title'][:50]}): {', '.join(sorted(both)[:4])}")
    return "; ".join(hits[:5])


def risk_tier(wt, base):
    """trivial / lite / full según tamaño (sin tests) y rutas o contenido sensible (al estilo de la revisión de Cloudflare)."""
    lines, files, sensitive = 0, 0, False
    for l in git(wt, "diff", "--numstat", f"{base_efectiva(wt, base)}...HEAD")[1].splitlines():
        parts = l.split("\t")
        if len(parts) != 3 or TEST_RE.search(parts[2]):
            continue
        files += 1
        lines += sum(int(x) for x in parts[:2] if x.isdigit())
        sensitive = sensitive or bool(SENSITIVE_RE.search(parts[2]))
    body = git(wt, "diff", f"{base_efectiva(wt, base)}...HEAD")[1]
    sensitive = sensitive or bool(re.search(r"^\+.*(" + SENSITIVE_RE.pattern + ")", body, re.M | re.I))
    if sensitive or lines > 100 or files > 10:
        return "full", f"{lines} líneas en {files} archivos" + (", toca rutas/datos sensibles" if sensitive else "")
    if lines <= 10 and files <= 2:
        return "trivial", f"{lines} líneas en {files} archivos"
    return "lite", f"{lines} líneas en {files} archivos"


NO_MARCAR = """
QUÉ NO MARCAR (no son bloqueantes ni motivo de otra ronda): estilo, nombres, formato, comentarios, docs, refactors opcionales,
casos fuera del alcance del issue, preferencias de arquitectura, más cobertura de la necesaria, exigencias operativas
(producción, otros repos, regenerar índices/corpus RAG, decisiones de producto: van a "No verificado").
TÚ NO PUEDES EJECUTAR COMANDOS: los tests ya los corrió el pipeline y su resultado está en GATES (es la fuente de verdad).
No pidas otra ronda ni bloquees por "no pude ejecutar/verificar"; si algo no se puede comprobar leyendo código, va a
"No verificado". PREFIERE EL FIX MÍNIMO: si un helper o abstracción nueva no hace falta para resolver el issue, es Menor."""
# 14-nov (alcance completo): sin la frase del fix mínimo; el revisor empujaba a recortar lo que el issue pedía entero.
NO_MARCAR_COMPLETO = NO_MARCAR.replace(" PREFIERE EL FIX MÍNIMO: si un helper o abstracción nueva no hace falta para "
                                       "resolver el issue, es Menor.", "")

TIER_GUIDE = {
    "trivial": "REVISIÓN LIVIANA (cambio trivial): bloquea SOLO por un bug evidente o un test que no prueba nada.",
    "lite": "REVISIÓN NORMAL.",
    "full": ("REVISIÓN COMPLETA DE SEGURIDAD (toca rutas/datos sensibles o es grande): revisa autorización y aislamiento entre "
             "tenants, manejo de secretos/tokens, inyección, migraciones y contratos con otros servicios."),
}


def respaldo_de(br):
    """agent/X → hermes/X: respaldo en GitHub del trabajo de una tarea trabada (17-oct, decisión de Juan). Sin PR."""
    return "hermes/" + br.split("/", 1)[1] if br.startswith("agent/") else None


def respaldar_rama(t):
    """Tarea bloqueada o en triage: sube su rama local a hermes/X para que el trabajo no viva solo en el slot (se perdió
    t_de6f85d2 al limpiarse) y el equipo pueda verlo. Force: hermes/X es un espejo de la rama local, nunca tiene PR."""
    wt = t.get("workspace_path") or ""
    if not wt or not Path(wt).exists():
        return
    br = branch_of(wt)
    resp = respaldo_de(br)
    if not resp or git(wt, "rev-list", "--count", f"{rama_base(wt)}..{br}")[1].strip() in ("", "0"):
        return
    rc, out = publish(["git", "-C", wt, "push", "-f", "origin", f"refs/heads/{br}:refs/heads/{resp}"])
    if rc != 0:
        log(f"{t['id']}: no pude respaldar {br} en {resp}: {out[-200:]}")
    elif "up-to-date" not in out:
        kb("comment", t["id"], f"[kiro-runner] Respaldo del trabajo (sin PR): https://github.com/{repo_of(wt)}/tree/{resp} . "
           "Si el slot se limpia, la tarea se retoma desde ahí.")


def borrar_respaldo(t):
    """La tarea terminó (PR abierto o resuelta): el respaldo hermes/X ya no hace falta."""
    wt = t.get("workspace_path") or ""
    resp = respaldo_de(branch_of(wt)) if wt and Path(wt).exists() else None
    if resp and git(wt, "ls-remote", "--heads", "origin", resp)[1].strip():
        publish(["git", "-C", wt, "push", "-q", "origin", "--delete", resp])


# 6-nov (nova#1115, pedido de Juan): el prompt de Nova se partió por dominio en nova/backend/app/agent/prompt/. Todo trabajo
# en un worktree de nova que ya tiene esa carpeta (sync-<app>, nova-<n>, pedidos, roadmap) lleva estas reglas. merge-auto mide
# el crecimiento (total, núcleo y topes del test) y lo que crece va a Juan.
NOVA_PROMPT_REGLAS = """

REGLAS DEL PROMPT DE NOVA (desde nova#1115; solo si tu cambio toca el texto del prompt):
- El prompt vive en nova/backend/app/agent/prompt/ (más system_prompt.py y app/lib/hechos_del_producto.py). NO puede crecer: el
  neto de esos archivos tiene que ser <= 0 y los gates lo miden (~/pipeline/prompt-nova-neto.py, la misma cuenta de merge-auto).
- Lo nuevo NO va al prompt. Va a una nota en el resultado de la tool (tools/core/) si es cómo leer lo que devuelve; a su
  descripción (tools/registry.py, tools/schemas/) si es cómo llamarla; o al corpus de buscar_en_ayuda
  (app/support/corpus/aprendido-de-los-chats.md + reindexar con scripts/indexar_soporte.py) si es cómo funciona el producto.
- En el prompt solo se corrige lo que quedó falso, en su lugar y sin alargarlo: una entrada del corpus no le gana a lo que dice
  el prompt. Las guías por dominio son conversations.py (difusiones, flujos, chat, contactos), communities.py (grupos,
  campañas, programados), accounts.py (plan, números, workspaces, alertas), superagentes.py, whalink.py (enlaces y reglas de
  redes), formularios.py, conectores.py (integraciones y MCP), ads.py. system_prompt.py no recibe texto nuevo.
- Al núcleo (fragmentos con dominio "nucleo") solo va lo que hace falta en CUALQUIER turno: una barrera de seguridad o
  anti-invención, o un formato que parsea el cliente. Si dudas, fuera del prompt. Todo crecimiento del núcleo lo revisa Juan.
- Una sección nueva es un Fragmento(orden, dominios, TEXTO) nuevo: su orden es un número entre los vecinos (p. ej. 17.5) y sus
  dominios son los del router donde se usa (si la usan varios, ponlos todos).
- Antes de agregar, busca si la regla ya está: se corrige en su lugar, no se repite. Si es el detalle de una tool, va en la
  descripción de esa tool, no en el prompt.
- En el TEXTO no van números de PR, fechas, incidentes ni «antes pasaba X». Las fuentes (archivo:línea, #PR) van en comentarios
  de Python arriba de la frase.
- Un «(ver «Título»)» solo puede apuntar a una sección que viaje en los mismos turnos (mismo dominio o núcleo).
- Español neutro de tú, nunca voseo.
- Antes del PR, desde nova/backend: ANTHROPIC_API_KEY=dummy uv run --extra dev pytest -q tests/test_prompt_por_dominio.py
  Si una guía pasa su tope, condensa lo que hay. NUNCA cambies TOPE_NUCLEO, TOPE_GUIA ni TOPE_TOTAL: subir un tope es decisión
  de Juan."""


def reglas_prompt_nova(wt, spec):
    """Las reglas del prompt para un worktree de nova que ya tiene la carpeta prompt/ (y que la spec no las traiga ya)."""
    try:
        if wt and "REGLAS DEL PROMPT DE NOVA" not in spec \
                and (Path(wt) / "nova" / "backend" / "app" / "agent" / "prompt" / "nucleo.py").exists():
            return NOVA_PROMPT_REGLAS
    except Exception:
        pass
    return ""


def implement_flow(t, *a, **kw):
    """Envoltorio: deja en el log una línea 'ab' por tarea para comparar Claude Code vs Kiro como programador."""
    tid, t0 = t["id"], time.time()
    try:
        return _implement_flow(t, *a, **kw)
    finally:
        ab = AB_STATS.pop(tid, {})
        try:
            fin = json.loads(kb("show", tid, "--json")[1]).get("task", {})
            estado = fin.get("status")
            if estado == "done" and re.match(r"\s*(Obsoleta|Sin revisar)", fin.get("result") or ""):
                estado = "obsoleta"
        except Exception:
            estado = "?"
        try:
            if estado in ("blocked", "triage"):
                respaldar_rama(t)
            elif estado == "done":
                borrar_respaldo(t)
        except Exception as e:
            log(f"{tid}: respaldo de rama falló: {str(e)[:160]}")
        log(f"ab {tid} impl={ab.get('impl', '?')} estado={estado} rondas={ab.get('rondas', 0)} "
            f"min={int((time.time() - t0) / 60)} claude_usd={ab.get('usd', 0):.2f} {label(t['title'])}")


QA_PROMPT = """Eres QA de Funnelchat. Tu trabajo: DEMOSTRAR en video, en el navegador, que este cambio funciona.
Escribe un guion de Playwright en JavaScript. El guion es el CUERPO de una función async que recibe:
- page: la página de Playwright, ya con la sesión iniciada como el usuario de prueba.
- base: la URL del front levantado (p. ej. http://127.0.0.1:5190). Navega con page.goto(base + '/ruta').
- paso(nombre, async () => {{...}}): un paso del video; al terminar se toma una captura. Si algo adentro lanza un error,
  el paso queda en NO.
- ver(texto): espera a que ese texto aparezca en pantalla (lanza error si no aparece en 15 s).
Reglas:
- Un paso por cada criterio de aceptación que se pueda ver en la interfaz, con un nombre corto en español que diga qué
  se comprueba.
- Busca en el código del front (rutas del router, textos de los componentes y de los es.json) la ruta y los textos o roles
  REALES: no inventes selectores. Prefiere getByRole, getByText y getByPlaceholder.
- La base local empieza casi vacía: si hacen falta datos para mostrar el cambio, créalos por la propia interfaz dentro del
  guion, con nombres que empiecen con "QA ".
- Nada de peticiones a servicios externos ni a producción: solo el front local.
- Si el cambio es solo de textos, abre las pantallas donde se ven y usa ver('texto nuevo') para cada uno (máximo 6).
- Máximo 8 pasos y unos 60 s de recorrido.
USUARIOS DE PRUEBA (la sesión ya está puesta, no hace falta contraseña): pago@test.com (dueño con plan pago, por defecto),
admin@test.com (superadmin: úsalo para backoffice), trial@test.com, agente@test.com.
FRONTS TOCADOS (elige UNO, el que mejor muestre el cambio): {apps}
LO PEDIDO:
{spec}
DIFF DEL FRONT:
{diff}
Responde SOLO un JSON: {{"app": "<uno de FRONTS TOCADOS, tal cual>", "email": "pago@test.com", "ui": true, "guion": "<cuerpo JS>", "que_muestra": "una frase"}}
Si el cambio no se ve en ninguna pantalla: {{"app": "", "email": "", "ui": false, "guion": "", "que_muestra": "por qué no hay nada visible"}}."""


def apps_tocadas(wt, archivos):
    """Fronts que toca el diff: por cada archivo bajo front/, la carpeta con package.json más cercana subiendo desde el
    archivo (la misma regla que front_grupos() de fail-to-pass.sh). 21-oct (auditoría de Horacio): antes solo se miraba
    front/<carpeta>/package.json, y en communities el package.json está en front/ (front/src/...): la lista quedaba vacía,
    el QA decía «el cambio no toca ninguna pantalla» y 10 PRs con .tsx salieron así (communities#1701, #1696…)."""
    apps = set()
    for f in archivos:
        if not f.startswith("front/"):
            continue
        d = Path(f).parent
        while str(d) not in ("", ".") and not (Path(wt) / d / "package.json").exists():
            d = d.parent
        if str(d) not in ("", "."):
            apps.add(str(d))
    return sorted(apps)


QA_ESTADOS = ("ok", "fallo", "no_corrio", "sin_ui")
# 21-oct (auditoría de Horacio): la descripción del PR contradecía el diff. communities#1701 y #1696 decían «QA: el cambio no
# toca ninguna pantalla» con CampaignForm.tsx / ScheduledMessagesModal.tsx en el diff; en conversations#2454 el programador
# escribió «Para el usuario no cambia nada» con 45 archivos de front.
NO_VISIBLE_RE = re.compile(r"(?i)no cambia nada|no toca (ninguna )?pantalla|\bsin UI\b|nada visible|no (hay|tiene) cambios? visibles?|"
                           r"no cambia (la|ninguna) (interfaz|pantalla)")


def pantallas_ui(archivos):
    """Archivos del diff que se ven en una pantalla: componentes .tsx/.jsx/.vue y textos de locales, sin tests ni stories."""
    return [f for f in archivos
            if re.search(r"\.(tsx|jsx|vue)$|(^|/)(locales?|i18n|lang)/[^/]*\.json$", f)
            and not (TEST_RE.search(f) or re.search(r"(^|/)(tests?|__tests__|__mocks__)/|\.stories\.[jt]sx?$", f))]


def qa_phase(wt, base, spec, tid, title, pista=""):
    """Envoltorio de _qa_phase. 21-oct (auditoría de Horacio): el estado del QA no quedaba en ningún lado que leyera
    merge-auto, y un QA que no corrió salía como «0/0 pasos OK» (#2454, #2457: 'QA: sin puerto libre'). Ahora en TODAS
    las salidas queda state/qa/<tid>/estado.json = {estado: ok|fallo|no_corrio|sin_ui, apps, pasos, ok, motivo, at}, y
    con 0 pasos el resumen dice «QA NO CORRIÓ: <motivo>». Devuelve lo mismo que antes (dict, o None con state/qa-off)."""
    try:
        qa = _qa_phase(wt, base, spec, tid, title, pista)
    except Exception as e:   # _qa_phase ya atrapa lo suyo; esto es la red por si falla antes del try
        qa = {"estado": "no_corrio", "resumen": f"QA: no se pudo correr ({str(e)[:150]})."}
    reg = ({"estado": "no_corrio", "motivo": "QA apagado (state/qa-off)", "apps": [], "pasos": 0, "ok": 0} if qa is None else
           {"estado": qa.get("estado") if qa.get("estado") in QA_ESTADOS else "no_corrio", "apps": qa.get("apps") or [],
            "pasos": int(qa.get("pasos") or 0), "ok": int(qa.get("ok") or 0), "motivo": str(qa.get("motivo") or "")[:300]})
    if qa is not None and reg["pasos"] == 0 and reg["estado"] != "sin_ui":
        reg["estado"] = "no_corrio"
        motivo = reg["motivo"] or re.sub(r"^QA[^:]*:\s*", "", qa.get("resumen") or "").strip()[:300] or "sin pasos"
        qa = {**qa, "estado": "no_corrio", "resumen": f"QA NO CORRIÓ: {motivo}"}
    try:
        d = STATE / "qa" / tid
        d.mkdir(parents=True, exist_ok=True)
        (d / "estado.json").write_text(json.dumps({**reg, "at": int(time.time())}, ensure_ascii=False))
    except Exception as e:
        log(f"{tid}: no pude guardar el estado del QA: {str(e)[:160]}")
    return qa


# qa-record.sh sale 2 también cuando el entorno no deja ni empezar (antes de correr el guion): reescribir el guion no sirve.
QA_ENTORNO_RE = re.compile(r"QA: (sin puerto libre|otro QA ocupa el entorno|no pude iniciar sesión|no pude instalar las "
                           r"dependencias|el front no levantó)")


def _qa_phase(wt, base, spec, tid, title, pista=""):
    """QA con video (informa, no bloquea): un agente escribe el guion desde la spec y el diff, y qa-record.sh levanta el
    front de la rama contra los backends locales y lo graba. Devuelve un dict, o None si el QA está apagado (state/qa-off)."""
    if (STATE / "qa-off").exists():
        return None
    try:
        names = git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split()
        apps = apps_tocadas(wt, names)
        if not apps:
            traza("qa", "entrega", "sin UI")
            return {"estado": "sin_ui", "resumen": "QA: el cambio no toca ninguna pantalla; no hay video.", "apps": []}
        out = STATE / "qa" / tid
        out.mkdir(parents=True, exist_ok=True)
        diff = git(wt, "diff", f"{base_efectiva(wt, base)}...HEAD", "--", *apps)[1][:50000]
        prompt = QA_PROMPT.format(apps=", ".join(apps), spec=spec[:5000], diff=diff) + (pista or "")
        valido = lambda d: "" if not d.get("ui") or (d.get("app") in apps and d.get("guion")) else \
            f"app debe ser una de {apps} y guion no puede estar vacío"
        nota, r, d, t0 = "", {}, None, time.time()
        for intento in (1, 2):
            d, _ = agente_json(lambda p: analista(wt, p), prompt + nota, ["app", "ui", "guion"], valido)
            if not d:
                traza("qa", "entrega", "sin guion")
                return {"estado": "no_corrio", "resumen": "QA: el agente no devolvió un guion válido.", "apps": apps,
                        "motivo": "el agente no devolvió un guion válido"}
            if not d.get("ui"):
                traza("qa", "entrega", "sin UI")
                return {"estado": "sin_ui", "resumen": f"QA: nada visible que grabar ({str(d.get('que_muestra', ''))[:200]}).",
                        "apps": apps}
            (out / "guion.js").write_text(d["guion"])
            rc, o = run([str(HOME / "pipeline" / "qa" / "qa-record.sh"), str(Path(wt) / d["app"]), str(out / "guion.js"),
                         str(out), d.get("email") or "pago@test.com"], timeout=1800)
            try:
                r = json.loads((out / "resultado.json").read_text())
            except Exception:
                r = {"pasos": [], "errores": [o.strip()[-300:]]}
            if rc == 0:
                break
            m_ent = QA_ENTORNO_RE.search(o or "") if rc == 2 and not r.get("pasos") else None
            if rc == 3 or r.get("entorno") or m_ent:   # el front no compila en el entorno: reescribir el guion no sirve (17-oct, #2378)
                # 21-oct (auditoría de Horacio): 'sin puerto libre' y compañía (exit 2, antes de correr el guion) tampoco se
                # arreglan con otro guion: antes se gastaba un segundo intento del agente y el PR decía «0/0 pasos OK».
                ent = str(r.get("entorno") or ((o or "")[m_ent.start():].splitlines()[0] if m_ent else "")
                          or f"qa-record.sh salió {rc}")[:250]
                traza("qa", "entrega", "entorno")
                kb("comment", tid, f"[kiro-runner] QA no corrió: {ent[:300]}")
                return {"estado": "no_corrio", "resumen": f"QA: no se pudo grabar, {ent} (problema del entorno de QA, no del cambio).",
                        "apps": apps, "motivo": f"{ent} (problema del entorno de QA, no del cambio)"}
            fallos = [f"{p['nombre']}: {p.get('error', '')}" for p in r.get("pasos", []) if not p.get("ok")] + r.get("errores", [])[:4]
            nota = ("\n\nINTENTO ANTERIOR: tu guion falló así:\n" + "\n".join(f"- {x}" for x in fallos[:8]) +
                    "\nSi el fallo es del guion (selector o ruta equivocados), corrígelo leyendo el código. Si la pantalla de "
                    "verdad no cumple el criterio, deja ese paso igual: el QA lo informa.")
        pasos = r.get("pasos", [])
        okn = sum(1 for p in pasos if p.get("ok"))
        estado = "ok" if pasos and okn == len(pasos) else ("fallo" if pasos else "no_corrio")
        lineas = [f"{'✅' if p.get('ok') else '❌'} {p['nombre']}" + ("" if p.get("ok") else f" — {p.get('error', '')[:140]}")
                  for p in pasos]
        resumen = (f"QA con video ({d['app']}, usuario {d.get('email') or 'pago@test.com'}): {okn}/{len(pasos)} pasos OK. "
                   f"{str(d.get('que_muestra', ''))[:200]}\n" + "\n".join(lineas)
                   + (("\nErrores del navegador: " + "; ".join(r.get("errores", [])[:3])) if r.get("errores") else ""))
        motivo = "" if pasos else ("; ".join(str(x) for x in r.get("errores", [])[:2]) or f"qa-record.sh salió {rc} sin pasos")[:300]
        if not pasos:   # 21-oct (auditoría de Horacio): nunca más «0/0 pasos OK»
            resumen = f"QA NO CORRIÓ: {motivo}"
        traza("qa", "entrega", estado, pasos=len(pasos), ok=okn, app=d["app"], seg=round(time.time() - t0, 1))
        kb("comment", tid, f"[kiro-runner] {resumen[:2500]}")
        video = out / "demo.mp4"
        return {"estado": estado, "resumen": resumen, "video": str(video) if video.exists() else None, "apps": apps,
                "pasos": len(pasos), "ok": okn, "motivo": motivo}
    except Exception as e:
        log(f"{tid}: QA falló: {str(e)[:200]}")
        return {"estado": "no_corrio", "resumen": f"QA: no se pudo correr ({str(e)[:150]}).", "motivo": str(e)[:150]}


def qa_publicar(qa, title, where):
    """Sube el video del QA a #listos (y al hilo del pedido si la tarea viene de uno). Nunca rompe la entrega."""
    if not qa or not qa.get("video"):
        return
    try:
        fd.post_file(json.loads(CHANNELS_F.read_text())["listos"], qa["video"],
                     f"**{label(title)}** · {qa['resumen'][:1500]}\n{where}")
        m = re.match(r"^\[pedido-(\d+)", title)
        hilo = ((fd.leer("pedidos").get("pedidos") or {}).get(m.group(1)) or {}).get("thread") if m else None
        if hilo:
            fd.post_file(hilo, qa["video"], "Así se ve el cambio funcionando:\n" + "\n".join(qa["resumen"].splitlines()[:9])[:1500])
    except Exception as e:
        log(f"QA: no pude subir el video: {str(e)[:200]}")


# 7-nov (B89): repetir SOLO el QA con video de un PR ya entregado. Lo pide merge-auto (hermes) con una tarjeta de la cola
# central con el mismo título, responsable y workspace que la original y el cuerpo «MODO QA-REPETIR»: la toma el runner dueño
# (reparto.json, es_mia) en un slot libre, como cualquier tarjeta. No programa, no revisa y no publica en GitHub. Siempre
# completa la tarjeta (nunca la bloquea), con la línea «QA: …» que lee merge-auto, para que el PR no espere de más.
QA_REPETIR_MARCA = "MODO QA-REPETIR"
QA_REPETIR_EXCLUIDOS = ("fun-api", "wapi", "wapi-gateway")


def qa_repetir_flow(t, body):
    tid, title, wt = t["id"], t["title"], str(t.get("workspace_path") or "")
    campo = lambda k: (re.search(rf"^{k}: (\S+)$", body, re.M) or [None, ""])[1]
    rama, pr, orig = campo("RAMA"), campo("PR"), campo("TARJETA")
    spec = body.split("LO PEDIDO (de la tarjeta original):", 1)[-1].strip()
    # 7-nov (B89, revisión): la repetición tiene que volver a comprobar lo que dio rojo; sin esto el agente escribía un guion
    # nuevo desde cero y una aserción que falla de verdad podía salir verde si el guion nuevo no la miraba
    m_rojos = re.search(r"^PASOS EN ROJO[^\n]*\n(.*?)(?:\n\n|\Z)", body, re.S | re.M)
    pista = ("\n\nREPETICIÓN DE UN QA EN ROJO: el QA anterior de este mismo PR falló en los pasos de abajo. Tu guion TIENE que "
             "volver a comprobar cada uno, con la misma exigencia: no lo saltees ni aflojes la comprobación. Si el fallo fue del "
             "guion (selector, ruta o espera), corrígelo leyendo el código; si la pantalla de verdad no cumple, deja el paso "
             "igual: el QA lo informa.\n" + m_rojos.group(1).strip()[:3000]) if m_rojos else ""
    repo, qa, sha, antes = repo_de(t), None, "", ""
    try:
        if repo in QA_REPETIR_EXCLUIDOS:
            raise RuntimeError(f"{repo} no recibe acciones automáticas")
        if not re.fullmatch(r"[\w./-]+", rama) or rama.startswith("-"):
            raise RuntimeError("la tarjeta no trae la rama del PR")
        if not (Path(wt) / ".git").exists():
            raise RuntimeError(f"el workspace {wt} ya no existe")
        if time.time() - float(t.get("created_at") or time.time()) > 6 * 3600:   # 7-nov (B89, rev2): merge-auto ya no la espera
            raise RuntimeError("la repetición venció (más de 6 h en cola): merge-auto ya no la espera")
        if not t.get("_slot") and git(wt, "status", "--porcelain", "--untracked-files=no")[1].strip():
            # 7-nov (B89, rev2): worktree propio con trabajo sin commitear de otra tarjeta del PR (p. ej. bloqueada a mitad de
            # ronda): clean() lo borraría
            raise RuntimeError(f"el worktree {wt} tiene cambios sin commitear de otra tarjeta: no lo toco")
        notify(f"**Repito el QA** {label(title)} · {pr}: dio rojo y merge-auto lo repite una vez antes de dejarlo para Juan")
        antes = "" if t.get("_slot") else branch_of(wt)   # worktree propio de la tarjeta original: se le devuelve su rama
        if antes == "HEAD" and not t.get("_slot") and git(wt, "rev-parse", "--verify", "-q", f"refs/heads/{rama}")[0] == 0:
            antes = rama   # 7-nov (B89, rev2): quedó suelto (un runner muerto a mitad del QA): su rama es la del PR
        clean(wt)
        rb = rama_base(wt)   # origin/main (frontend-library: origin/production)
        for _i in range(3):   # 7-nov (B89, rev2): otro fetch del mismo .git da «cannot lock ref»; la repetición es una sola
            rc, out = git(wt, "fetch", "-q", "origin", f"+refs/heads/{rama}:refs/remotes/origin/{rama}",
                          f"+refs/heads/{rb.split('/', 1)[1]}:refs/remotes/{rb}")
            if rc == 0:
                break
            time.sleep(15)
        if rc != 0:
            raise RuntimeError(f"no pude traer {rama}: {out.strip()[-200:]}")
        rc, out = git(wt, "checkout", "-q", "--detach", f"origin/{rama}")
        if rc != 0:
            raise RuntimeError(f"no pude preparar {rama}: {out.strip()[-200:]}")
        sha = git(wt, "rev-parse", "HEAD")[1].strip()
        qa = qa_phase(wt, git(wt, "merge-base", rb, "HEAD")[1].strip() or rb, spec, tid, title, pista=pista)
        if qa and qa.get("video"):   # solo a #listos: el hilo de un pedido ya recibió su video
            try:
                fd.post_file(json.loads(CHANNELS_F.read_text())["listos"], qa["video"],
                             f"**{label(title)}** · QA repetido de {pr} ({sha[:9]}) · {qa['resumen'][:1400]}")
            except Exception as e:
                log(f"QA repetido: no pude subir el video: {str(e)[:200]}")
    except Exception as e:
        log(f"{tid}: QA repetido falló: {str(e)[:200]}")
        qa = {"resumen": f"QA NO CORRIÓ: {str(e)[:200]}"}
    finally:
        if antes and antes != "HEAD":   # qa-record.sh puede reescribir package-lock.json (npm install): se limpia antes de volver
            try:
                clean(wt)
                rc, out = git(wt, "checkout", "-q", antes)
                if rc != 0:
                    log(f"{tid}: QA repetido: no pude devolver {wt} a {antes}: {out.strip()[-200:]}")
            except Exception as e:
                log(f"{tid}: QA repetido: no pude devolver {wt} a {antes}: {str(e)[:200]}")
    linea = qa["resumen"].splitlines()[0][:200] if qa and qa.get("resumen") else "QA NO CORRIÓ: QA apagado (state/qa-off)"
    traza("qa", "merge-auto", "repetido", pr=pr, tarjeta_original=orig, cabeza=sha[:12])
    kb("complete", tid, "--result", f"QA repetido (B89) del PR {pr}, cabeza {sha[:9] or '?'}, tarjeta original {orig}. "
       f"Sin cambios de código.\nQA: {linea}")


claude_implement = con_integridad(claude_implement)
kiro_implement = con_integridad(kiro_implement)


def _implement_flow(t, spec, push, base, closes="", full=None, feedback="", f2p=False, frozen=None, frozen_commit="",
                    force_push=False):
    full = push if full is None else full
    spec = spec + reglas_prompt_nova(t.get("workspace_path") or "", spec)
    push = push and (force_push or not no_push())
    tid, wt, title = t["id"], t["workspace_path"], t["title"]
    resume, started, credits = False, time.time(), 0.0
    # Estado de rondas en disco: si el runner se reinicia a mitad de tarea, retoma en la misma ronda con su
    # feedback en vez de volver a la ronda 1 (cada ronda perdida son creditos).
    rstate = STATE / "rounds" / f"{tid}.json"
    first, prev_bl, reviewed_sha, stale, flagged_files = 1, [], "", 0, set()
    impl = None
    ui_devuelto = False   # 21-oct: la ronda de «el diff toca pantallas» se hace una sola vez (sobrevive a un reinicio)
    repo_t = repo_tarjeta(t)   # 14-nov: alcance completo (fun-api); con otro repo todo lo de abajo queda como estaba
    notas_mant = ""            # «## NOTES FOR THE MAINTAINER» del programador: la última no vacía (sobrevive a un reinicio)
    try:
        sv = json.loads(rstate.read_text())
        impl = sv.get("impl")
        first, feedback, resume = int(sv["rnd"]), sv.get("feedback", ""), bool(sv.get("resume"))
        prev_bl, reviewed_sha = sv.get("prev_bl") or [], sv.get("reviewed_sha") or ""
        flagged_files = set(sv.get("flagged_files") or [])
        ui_devuelto = bool(sv.get("ui_devuelto"))
        notas_mant = str(sv.get("notas_mant") or "")   # un estado guardado por la versión anterior no trae la clave
        credits, started = float(sv.get("credits", 0)), float(sv.get("started", started))
        log(f"retomo {label(title)} en la ronda {first} (estado guardado)")
    except Exception:
        pass
    if impl == "kiro" and not kiro_disponible():
        impl = None   # 18-oct: la elección guardada era Kiro y ya no tiene créditos: se vuelve a elegir
    impl = impl or pick_implementer(tid)
    if impl is None:
        # el texto lo reconoce autoreparar.py (sin_cuentas_claude) y la retoma cuando vuelva el cupo
        raise RuntimeError("ninguna cuenta de Claude disponible y Kiro sin créditos: no hay quien programe")
    impacto = ""
    AB_STATS.setdefault(tid, {})["impl"] = impl
    notify(f"**{label(title)}** · programa: {'Claude Code (Opus)' if impl == 'claude' else 'Kiro (Opus)'}")
    snap = issue_snapshot(title)
    atk_pendiente = True   # el atacante corre la primera vez y vuelve solo si confirmó algo (para verificar el arreglo)
    if push and first == 1 and not resume:
        # 17-oct (lección A18, nova 1037/908/2175): una tarjeta reencolada arrancaba su rama desde main mientras la rama remota
        # del PR tenía los commits de antes; el choque aparecía recién en el push final, cuando ya no había quién lo resolviera.
        # Se trae la rama remota ANTES de programar; si hay conflictos, quedan marcados y el programador los resuelve primero.
        br = branch_of(wt)
        git(wt, "fetch", "-q", "origin", br)
        if br.startswith("agent/") and git(wt, "rev-parse", "--verify", "-q", f"origin/{br}")[0] == 0 \
                and git(wt, "merge-base", "--is-ancestor", f"origin/{br}", "HEAD")[0] != 0:
            mrc, _ = git(wt, "merge", "--no-edit", f"origin/{br}")
            if mrc != 0:
                conflictos = git(wt, "diff", "--name-only", "--diff-filter=U")[1].split()
                log(f"{tid}: traje origin/{br} y quedaron conflictos en {', '.join(conflictos)[:200]}: los resuelve el programador")
                feedback = (f"ANTES DE NADA: la rama remota {br} (la del PR) tenía commits que esta copia no; hay un merge en curso con "
                            f"conflictos en: {', '.join(conflictos)}. Resuélvelos conservando lo de las dos partes (son agregados de "
                            "tareas distintas); en nova, quédate con el system_prompt.py de main: lo que la rama había agregado ahí no vuelve al prompt, va a la tool (nota en su resultado o su descripción) o al corpus de buscar_en_ayuda; soporte.index.json no se resuelve a mano: se regenera con "
                            "`python scripts/indexar_soporte.py` desde nova/backend. No quedes con marcadores <<<<<<<. Después sigue "
                            "con la tarea.\n\n" + (feedback or ""))
            else:
                log(f"{tid}: traje origin/{br} antes de programar (la rama remota tenía commits que la local no)")
    for rnd in range(first, MAX_ROUNDS + 1):
        if rnd > 1 and re.match(r"^\[[\w-]+#\d+\]", title):
            why = issue_obsolete(title)
            if why:
                rstate.unlink(missing_ok=True)
                kb("complete", tid, "--result", f"Obsoleta a mitad de trabajo: {why}. Se cortó en la ronda {rnd}.")
                notify(f"**{label(title)}** · cortada en la ronda {rnd}: {why}.")
                return
            cur = issue_snapshot(title)
            cambio = issue_changed(snap, cur)
            snap = cur or snap
            if cambio:
                feedback = ("LA ISSUE CAMBIÓ DESDE QUE EMPEZASTE (lo nuevo manda sobre el título y el texto original; "
                            "revisa si tu causa raíz sigue siendo la correcta):\n" + cambio + "\n" + (feedback or ""))
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: la issue cambió; se pasa lo nuevo a Kiro.")
        rstate.parent.mkdir(parents=True, exist_ok=True)
        rstate.write_text(json.dumps({"rnd": rnd, "feedback": feedback, "resume": resume, "credits": credits, "started": started,
                                      "prev_bl": prev_bl, "reviewed_sha": reviewed_sha, "impl": impl,
                                      "flagged_files": sorted(flagged_files), "ui_devuelto": ui_devuelto,
                                      "notas_mant": notas_mant}))
        AB_STATS[tid]["rondas"] = rnd
        completo = alcance_completo(repo_t)   # 14-nov: se mira en cada ronda (el interruptor no pide reiniciar)
        prompt = (spec + contexto_repo(repo_t, "programador")
                  + (f"\n\nRONDA {rnd}: corrige SOLO esto (feedback de gates/revisión):\n{feedback}" if feedback else "")
                  + "\n\nIMPORTANTE: NO corras ~/pipeline/gates.sh ni la suite completa (tardan hasta 80 min y los corre el "
                    "pipeline después de tu entrega). Prueba solo lo que tocas: `fctest <repo> tests/.../XTest.php` en Laravel, "
                    "`uv run pytest <archivo>` en Python. Deja el commit hecho y termina."
                  + (("\n\nTESTS CONGELADOS (escritos por el test-writer; NO los modifiques ni los borres, haz que pasen con el "
                      "arreglo; puedes agregar tests nuevos). Si crees que uno está mal, escribe TEST_DISPUTE: <motivo> en tu "
                      "resumen:\n" + "\n".join(frozen)) if frozen else "")
                  + "\n\nLECCIONES DE ENTREGAS ANTERIORES (aplícalas):\n" + lecciones()
                  + "\n\n" + checklist()
                  + "\nAl final de tu respuesta incluye una sección \"VERIFICACIÓN PRE-ENTREGA\" con cada ítem de la checklist: "
                    "cumplido (cómo) / no aplica / handoff (lo que no se puede resolver en el diff: producción, otros repos, "
                    "decisiones de producto). Lo marcado como handoff va al resumen para Juan, no se intenta forzar en el código."
                  + "\nAntes de esa sección incluye \"## IMPACTO\" (máx. 8 líneas): qué cambia para el usuario, archivos y "
                    "contratos tocados (endpoints, eventos, jobs, tablas, textos compartidos), otros repos o apps que lo consumen y "
                    "riesgos. Si algo era ambiguo o un test existente parecía incorrecto, NO lo cambies: dilo ahí.")
        rc, rep = claude_implement(wt, prompt, resume, tid) if impl == "claude" else kiro_implement(wt, prompt, resume)
        if impl == "claude" and (rep or "").startswith("[claude-code] ninguna cuenta disponible"):
            # 29-oct (B60, t_ebba3e2f): sin cupo de Claude en ninguna cuenta la ronda seguía igual (commit, gates, revisión) sin
            # que nadie programara, y se perdieron 2 de 3 rondas. Sigue Kiro desde esta ronda, sin retomar sesión (la de Kiro
            # sería la de solo lectura del análisis, B40/B43). Sin Kiro se corta sin gastar la ronda: el archivo de rondas queda
            # y autoreparar (sin_cuentas_claude) la retoma en la misma ronda.
            if not kiro_disponible():
                raise RuntimeError("ninguna cuenta de Claude disponible y Kiro sin créditos: no hay quien programe")
            impl, resume = "kiro", False
            AB_STATS[tid]["impl"] = impl
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: Claude sin cupo en todas las cuentas; programa Kiro (Opus) desde esta ronda.")
            rc, rep = kiro_implement(wt, prompt, False)
        if re.search(r"BLOQUEO:\s*necesita migraci", rep or "", re.I):
            if tid not in DESAFIADAS_MIG:
                DESAFIADAS_MIG.add(tid)
                kb("comment", tid, "[kiro-runner] el programador dice que necesita una migración: le insisto una vez (regla de Juan).")
                traza("programador", "programador", "insisto: ¿de verdad hace falta una migración?", ronda=rnd)
                desafio = DESAFIO_MIGRACION + "\n\nLo que respondiste:\n" + (rep or "")[-3000:]
                rc, rep = claude_implement(wt, desafio, True, tid) if impl == "claude" else kiro_implement(wt, desafio, True)
            if re.search(r"BLOQUEO:\s*necesita migraci", rep or "", re.I):
                busq = (rep or "")[(rep or "").upper().find("BLOQUEO"):][:1500]
                kb("block", tid, f"[kiro-runner] necesita una migración (confirmado después de insistir). La decide Juan:\n{busq}",
                   "--kind", "needs_input")
                notify(f"🗄️ **{label(title)}** necesita una migración, confirmado después de insistir y buscar en el esquema. "
                       f"La decide Juan (ver la tarjeta `{tid}`).", canal="bloqueados")
                return
        m_imp = re.search(r"##\s*IMPACTO\s*\n(.*?)(?=\n##\s|\nVERIFICACI|\Z)", rep or "", re.S | re.I)
        if m_imp:
            impacto = m_imp.group(1).strip()[:1500]
        if completo:
            notas_mant = notas_mantenedor(rep) or notas_mant
        credits += credits_in(rep)
        resume = True
        kb("comment", tid, f"[kiro-runner] ronda {rnd}: {'Claude Code' if impl == 'claude' else 'Kiro'} implementó (exit {rc}).\n{rep[-1500:]}")
        traza("programador", "gates", "ok" if rc == 0 else f"rc={rc}", ronda=rnd, motor=impl)
        commit_all(wt, re.sub(r"^\[[^\]]+\]\s*", "", title))
        if frozen:
            touched = enforce_frozen(wt, frozen, frozen_commit)
            if touched:
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: el implementador modificó tests congelados; restaurados: {', '.join(touched)}")
                if "TEST_DISPUTE" in rep:
                    kb("comment", tid, "[kiro-runner] el implementador disputa un test congelado:\n" + rep[rep.find("TEST_DISPUTE"):][:800])
        grc, gout = gates(wt, base)
        if grc != 0 and gates_infra(gout):
            # Fallo del entorno, no del código: una repetición antes de molestar al programador
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: gates en rojo por el ENTORNO ({gates_infra(gout)}); los repito sin gastar ronda.")
            traza("gates", "gates", "infra, repito", ronda=rnd, fallo=gates_infra(gout))
            grc, gout = gates(wt, base)
            if grc != 0 and gates_infra(gout):
                why = gates_infra(gout)
                rstate.write_text(json.dumps({"rnd": rnd, "feedback": feedback, "resume": True, "credits": credits, "started": started,
                                              "prev_bl": prev_bl, "reviewed_sha": reviewed_sha, "impl": impl,
                                              "flagged_files": sorted(flagged_files), "ui_devuelto": ui_devuelto,
                                              "notas_mant": notas_mant}))
                traza("gates", "persona", "infra", ronda=rnd, fallo=why)
                kb("block", tid, f"[kiro-runner] los gates no pueden correr por un problema del entorno de pruebas, no del código: {why}. "
                   "Se retoma en esta misma ronda cuando se arregle.", "--kind", "transient")
                notify(f"**{label(title)}** · ronda {rnd}: el entorno de pruebas falla ({why}). La tarjeta espera; no es culpa del cambio.")
                return
        summary_gates = gates_summary(gout)
        nv_hook = no_verificado(gout) if completo else []   # 14-nov: lo que el hook de tests avisa que NO pudo comprobar
        summary_gates += "".join(f"\n[no-verificado] {x}" for x in nv_hook if f"[no-verificado] {x}" not in summary_gates)
        if grc != 0:
            feedback = f"Los gates fallaron:\n{gates_digest(gout, tid, f'r{rnd}')}"
            traza("gates", "programador", "rojo", ronda=rnd, fallo=(gates_short(gout) or "")[:120])
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: gates en rojo.\n{summary_gates}")
            notify(f"**{label(title)}** · ronda {rnd}/{MAX_ROUNDS}: gates en rojo ({gates_short(gout) or 'ver tarjeta'}). Kiro corrige.")
            continue
        if f2p:
            # 6-nov (B88, communities#1919): con la base cruda, después de mergear main los tests que trajo main entraban como
            # «nuevos» y fallaban en la base («Class … not found»): la tarjeta se bloqueó en la ronda 3 con el arreglo bien hecho.
            prc, pout = run([str(HOME / "pipeline" / "fail-to-pass.sh"), wt, base_efectiva(wt, base)], timeout=3600)
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: fail-to-pass rc={prc}\n{pout[-800:]}")
            for x in (no_verificado(pout) if completo else []):   # 14-nov: si fail-to-pass avisa que no pudo comprobarlo
                if x not in nv_hook:
                    nv_hook.append(x)
                    summary_gates += f"\n[no-verificado] {x}"
            solo_front = all(re.search(r"(^|/)front(end)?/|\.(css|scss|vue|tsx|jsx)$", f)
                             for f in git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split())
            cambiados = git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split()
            if prc == 1 and cambiados and all(re.search(r"\.md$|(^|/)(docs?|openspec)/", f) for f in cambiados):
                summary_gates += "\nFail-to-pass: no aplica (cambio solo de documentación/OpenSpec)."   # 17-oct: archivar changes
                prc = 2
            if prc == 1 and solo_front and rnd >= 2:
                summary_gates += "\nFail-to-pass: NO (cambio solo de front; bug visual sin test automatizable, va a No verificado)."
                prc = 2
            if prc == 1:
                feedback = ("Tus tests no demuestran el bug: con el código de la base (sin tu arreglo) también pasan, o no hay "
                            "tests nuevos. Escribe un test que reproduzca el problema del issue (debe FALLAR sin el arreglo y "
                            f"pasar con él).\n{pout[-1500:]}")
                notify(f"**{label(title)}** · ronda {rnd}/{MAX_ROUNDS}: los tests no detectan el bug sin el arreglo. Kiro los rehace.")
                continue
            if prc == 0:
                summary_gates += "\nFail-to-pass: los tests fallan sin el arreglo (detectan el bug)."
        if title.startswith("[impacto"):
            # 21-oct (auditoría de Horacio): nova#725 (impacto de accounts#983) salió a producción con solo 2 tests que buscan
            # frases en el prompt y ningún cambio de código. Si el ajuste de Nova quedó en tests o docs, Nova ya estaba al
            # día: no se abre PR (ni se gastan auditor, revisor, suite y QA) y la tarjeta se cierra explicándolo.
            cambiados = git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split()
            # docs = carpetas docs/ u openspec/ y README: los .md de nova/backend/app/support/corpus y novedades SON conocimiento
            if cambiados and all(TEST_RE.search(f) or re.search(r"(^|/)(tests?|__tests__)/|(^|/)(docs?|openspec)/|(^|/)README[^/]*$", f)
                                 for f in cambiados):
                ver = (re.search(r"veredicto ([ABC])\)", spec) or [None, "?"])[1]
                rstate.unlink(missing_ok=True)
                traza("pipeline", "fin", "impacto solo tests/docs, sin PR", ronda=rnd)
                kb("complete", tid, "--result", f"Sin PR: el ajuste solo tocó tests o docs ({', '.join(cambiados[:6])}), así que Nova "
                   f"ya estaba al día con el cambio de origen (veredicto {ver} del análisis). El test de guarda queda en la rama "
                   f"local `{branch_of(wt)}`.")
                notify(f"**{label(title)}** · sin PR: el ajuste solo tocó tests/docs (veredicto {ver}); Nova ya estaba al día.")
                return
        # Auditor de regresión determinista: lo que no se discute bloquea sin gastar una revisión
        aud = auditoria(wt, base, tid, rnd)
        traza("auditor", "programador" if aud["bloqueantes"] else "atacante/revisor", "bloquea" if aud["bloqueantes"] else "ok",
              ronda=rnd, bloqueantes=len(aud["bloqueantes"]), avisos=len(aud["avisos"]))
        if aud["bloqueantes"]:
            feedback = ("El AUDITOR DE REGRESIÓN encontró problemas que bloquean (verificados por script, no son opinión):\n"
                        + "\n".join(f"- {b['archivo']}: {b['motivo']}" for b in aud["bloqueantes"])
                        + "\nCorrígelos sin saltear, borrar ni editar tests o migraciones existentes.")
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: auditor de regresión\n{json.dumps(aud, ensure_ascii=False)[:2500]}")
            notify(f"**{label(title)}** · ronda {rnd}/{MAX_ROUNDS}: el auditor bloqueó ({aud['resumen']}). Se corrige.")
            continue
        summary_gates += f"\nAuditor de regresión: {aud['resumen']}."
        # Atacante: solo si el cambio toca rutas o datos sensibles, y de nuevo solo si la ronda anterior confirmó algo
        aviso_atacante = ""
        if atk_pendiente and "sensibles" in risk_tier(wt, base)[1]:
            atk = atacante(wt, base, spec, tid, rnd)
            traza("atacante", "programador" if atk["confirmados"] else "revisor",
                  "vulnerabilidades confirmadas" if atk["confirmados"] else "ok", ronda=rnd,
                  confirmados=len(atk["confirmados"]), sin_confirmar=len(atk["no_confirmados"]))
            atk_pendiente = bool(atk["confirmados"])
            summary_gates += f"\nAtacante: {atk['resumen']}."
            if atk["confirmados"]:
                feedback = ("El ATACANTE encontró vulnerabilidades CONFIRMADAS: cada test de abajo FALLA con tu código actual. "
                            "Agrega cada test tal cual en su ruta y corrige el código para que pase (no cambies lo que el test "
                            "comprueba):\n" + "\n\n".join(
                                f"- [{h.get('categoria')}] {h.get('archivo')}:{h.get('linea', '?')} — {h.get('descripcion')}\n"
                                f"  Test ({h['test_ruta']}):\n```\n{h['test_codigo'][:4000]}\n```" for h in atk["confirmados"]))
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: atacante\n{atk['resumen']}\n" +
                   "\n".join(f"- {h.get('categoria')}: {h.get('descripcion', '')[:200]}" for h in atk["confirmados"]))
                notify(f"**{label(title)}** · ronda {rnd}/{MAX_ROUNDS}: el atacante confirmó {len(atk['confirmados'])} "
                       "vulnerabilidad(es) con test. Se corrige.")
                continue
            if atk["no_confirmados"]:
                aviso_atacante = ("\nATACANTE (hallazgos que su test NO pudo demostrar; verifícalos leyendo el código):\n"
                                  + "\n".join(f"- [{h.get('severidad')}|{h.get('categoria')}] {h.get('archivo')}:"
                                               f"{h.get('linea', '?')} — {h.get('descripcion', '')[:300]}" for h in atk["no_confirmados"]))
        diff = git(wt, "diff", f"{base_efectiva(wt, base)}...HEAD")[1][:120000]
        head = git(wt, "rev-parse", "HEAD")[1].strip()
        incremental = ""
        if prev_bl and reviewed_sha:
            delta = git(wt, "diff", f"{reviewed_sha}..HEAD")[1][:60000]
            incremental = f"""
RE-REVISIÓN INCREMENTAL (ronda {rnd}). Tus bloqueantes de la ronda anterior fueron:
{blockers_text(prev_bl)}
Cambios desde tu revisión anterior (lo único nuevo):
{delta or "(sin cambios de código)"}
Para cada bloqueante anterior di si quedó RESUELTO o NO.
Un bloqueante NUEVO en esta ronda SOLO es válido si es una REGRESIÓN (algo que ya funcionaba y este delta lo rompe) o un hueco
de seguridad o de pérdida de datos que abre el delta. Un caso borde o matiz más fino del MISMO mecanismo que cambiaste para
resolver un bloqueante anterior (p. ej. ya se compara el texto exacto y ahora pides además tildes, mayúsculas o espacios) NO es
un bloqueante: va en \"menores\". No subas la exigencia ronda a ronda ni revises de cero lo ya aprobado. Si tus bloqueantes
anteriores quedaron resueltos y no hay regresión, el veredicto es APROBADO."""
        tier, tier_why = risk_tier(wt, base)
        tocados = existing_tests_touched(wt, base)
        aviso_tests = (f"\nTESTS EXISTENTES MODIFICADOS (con líneas borradas): {', '.join(tocados[:8])}. Bloquea si el cambio "
                       "solo sirve para que pase un gate y no refleja un cambio de comportamiento pedido por el issue.") if tocados else ""
        names = git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split()
        cfg = [f for f in names if re.search(r"(^|/)(phpunit\.xml|\.env[^/]*|composer\.(json|lock)|package\.json|pnpm-lock\.yaml|"
                                             r"pyproject\.toml|uv\.lock|Dockerfile[^/]*|docker-compose[^/]*)$|(^|/)\.github/", f)]
        if cfg:
            aviso_tests += (f"\nARCHIVOS DE CONFIGURACIÓN TOCADOS: {', '.join(cfg[:8])}. Si el issue no lo pide, es Importante "
                            "(se revierte en la próxima ronda).")
        src_lines = sum(int(a) for a, _, f in (l.split("\t") for l in git(wt, "diff", "--numstat", f"{base_efectiva(wt, base)}...HEAD")[1].splitlines()
                                               if l.count("\t") == 2) if a.isdigit() and not re.search(r"(^|/)tests?/|Test\.php$|test_", f))
        if src_lines > 300 and not completo:   # 14-nov: con alcance completo un diff grande es lo pedido, no una alarma
            aviso_tests += (f"\nDIFF GRANDE: {src_lines} líneas nuevas de código fuera de tests. Exige que cada archivo sea necesario "
                            "para el issue; lo que no, es Importante (fix mínimo).")
        aviso_tests += aviso_atacante
        if aud["avisos"]:
            aviso_tests += ("\nAUDITOR DE REGRESIÓN (hechos verificados por script): cada aviso es Bloqueante salvo que el issue o "
                            "la SPEC APROBADA pidan ese cambio explícitamente; dilo para cada uno.\n"
                            + "\n".join(f"- {a['archivo']}: {a['motivo']}" for a in aud["avisos"]))
        # 14-nov (alcance completo): LO PEDIDO entra hasta 40.000 (con 6.000 el revisor no veía el issue entero ni el
        # análisis), NO_MARCAR va sin «prefiere el fix mínimo» y se suma el contexto del repo; en los demás repos, igual.
        # Eran 20.000 en el primer corte; la revisión midió que no alcanza: LO PEDIDO es tarjeta + análisis (que va al
        # final, hasta 16.000) y la tarjeta de fun-api ya mide hasta 17.481, así que el revisor perdía el análisis que su
        # prompt le manda comprobar. Tamaño: Claude lo recibe por stdin y kiro_read_only lo pasa a un archivo desde 100 KB.
        pedido_max, no_marcar = (40000, NO_MARCAR_COMPLETO) if completo else (6000, NO_MARCAR)
        ctx_rev = contexto_repo(repo_t, "revisor")
        rprompt = f"""Eres revisor senior (QA + seguridad) de Funnelchat. Revisa este cambio contra lo pedido.{aviso_tests}
{TIER_GUIDE[tier]} ({tier_why})
LO PEDIDO:
{spec[:pedido_max]}
RESULTADO DE GATES (tests afectados + seguridad): {summary_gates}
DIFF COMPLETO vs {base} (contexto):
{diff}
{incremental}
Si LO PEDIDO trae SPEC APROBADA, verifica cada uno de sus criterios de aceptación: es el alcance acordado con Juan, y lo que
esté fuera de esa spec no es Bloqueante (como mucho Menor), salvo bugs, regresiones o seguridad.
Comprueba que cumple cada criterio y los escenarios del ANÁLISIS PREVIO (si lo hay), que no rompe nada (lee el código alrededor si hace falta) y que no tiene problemas de seguridad.
LECCIONES DE REVISIONES ANTERIORES (aplícalas): {lecciones()}
Tests: deben reproducir el problema del issue. Si es un bug de seguridad o de filtración (tokens, secretos, datos de otro tenant), el test debe recorrer el camino real (cabecera/token reales, no actingAs que se salta la autenticación) y comprobar que el dato sensible no aparece en ninguna parte (p. ej. serialize del job, logs, respuesta).{" Los tests congelados ya prueban el bug: no pidas reescribirlos salvo que el código los haga pasar sin arreglar nada." if frozen else ""}
{no_marcar}{ctx_rev}
{REVIEW_FMT}{REVIEW_JSON}"""
        review = revisor(wt, rprompt)
        v, bl, menores = parse_review(review)
        if v is None:  # salida sin veredicto: un reintento antes de gastar una ronda del programador
            log(f"{tid}: revisión sin veredicto, reintento")
            review = revisor(wt, rprompt + "\n\nIMPORTANTE: tu respuesta anterior no traía el veredicto ni el bloque "
                                    "JSON pedido. Responde con el formato exacto de arriba.")
            v, bl, menores = parse_review(review)
        kb("comment", tid, f"[kiro-runner] ronda {rnd}: revisión de Kiro (gpt-5.6-terra, nivel {tier}){' incremental' if incremental else ''}:\n{review[-2500:]}")
        otro_repo = bloqueantes_de_otro_repo(wt, bl)   # 7-nov (B92): lo de otro repo no se corrige desde esta rama
        if otro_repo:
            bl = [b for b in bl if b not in otro_repo]
            menores = (menores or []) + [f"(revisor, otro repo: seguimiento aparte) {b.get('archivo')}:{b.get('linea', '?')} "
                                         f"{b.get('fallo')}" for b in otro_repo]
            if v == "CAMBIOS" and not bl:
                v = "APROBADO"
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: {len(otro_repo)} bloqueante(s) del revisor apuntan a otro repo "
               f"({', '.join(sorted({str(b.get('archivo'))[:90] for b in otro_repo}))}): pasan a notas para la persona "
               "(seguimiento aparte), no a esta rama.")
        traza("revisor", "programador" if v != "APROBADO" else "suite", v or "sin veredicto", ronda=rnd,
              bloqueantes=len(bl), nivel=tier)
        reviewed_sha = head
        if v is None:
            feedback = "La revisión no devolvió veredicto; revisa tú mismo los criterios y corrige lo que falte."
            notify(f"**{label(title)}** · ronda {rnd}/{MAX_ROUNDS}: la revisión no dio veredicto. Kiro revisa los criterios.")
            continue
        if v == "CAMBIOS" and rnd > 1:
            # Red anti-escalada: un bloqueante NUEVO sobre un archivo ya revisado en una ronda previa es casi siempre
            # "afinar" el mismo mecanismo (texto -> tildes -> espacio final), no una regresión. No gasta otra ronda:
            # va al PR como nota para la persona. Solo bloquean los pendientes reales (mismo archivo+fallo ya pedido)
            # y las regresiones en archivos no observados antes.
            prev_keys = {(b.get("archivo"), str(b.get("fallo"))[:80]) for b in prev_bl}
            carry = [b for b in bl if (b.get("archivo"), str(b.get("fallo"))[:80]) in prev_keys]
            escalado = [b for b in bl if b not in carry and b.get("archivo") in flagged_files]
            fresco = [b for b in bl if b not in carry and b not in escalado]
            if escalado:
                menores = (menores or []) + [f"(revisor) {b.get('archivo')}:{b.get('linea', '?')} {b.get('fallo')}" for b in escalado]
            if escalado and not carry and not fresco:
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: el revisor solo plantea matices nuevos sobre archivos ya "
                   f"revisados ({', '.join(sorted({b.get('archivo') for b in escalado}))}), no regresiones. Se aprueban como "
                   "notas para la revisión humana; no se gasta otra ronda.")
                traza("revisor", "suite", "afinamientos -> nota, aprobado", ronda=rnd, bloqueantes=0, nivel=tier)
                v, bl = "APROBADO", []
            else:
                bl = carry + fresco
        if v == "CAMBIOS":
            flagged_files |= {b.get("archivo") for b in bl if b.get("archivo")}
            keys = {(b.get("archivo"), str(b.get("fallo"))[:80]) for b in bl}
            stale = stale + 1 if keys and keys == {(b.get("archivo"), str(b.get("fallo"))[:80]) for b in prev_bl} else 0
            prev_bl = bl
            if stale >= 1 and rnd >= 2:
                # Dos rondas seguidas con los mismos bloqueantes: no hay mejora neta, no se gasta otra ronda.
                kb("block", tid, f"[kiro-runner] sin mejora neta: los mismos bloqueantes siguen abiertos tras la ronda {rnd}:\n{blockers_text(bl)}"
                   + notas_al_bloquear(wt, repo_t, notas_mant, tid), "--kind", "needs_input")
                return
            feedback = "Bloqueantes del revisor (corrige SOLO esto):\n" + blockers_text(bl) if bl else review[-4000:]
            notify(f"**{label(title)}** · ronda {rnd}/{MAX_ROUNDS}: la revisión pide {len(bl) or 'algunos'} cambio(s) concretos. Kiro corrige.")
            continue
        prev_bl = []
        if menores:
            review += "\n\nMenores (no bloquean): " + "; ".join(menores[:8])
        if full:
            # Cierre: suite completa una sola vez (solo cuentan regresiones vs la base)
            notify(f"**{label(title)}** · ronda {rnd}: gates y revisión OK. Corro la suite completa antes de cerrar.")
            frc, fout = gates(wt, base, full=True)
            tipo = suite_fallo(fout) if frc != 0 else ""
            # 21-oct (auditoría de Horacio): solo se repite si es el entorno (o una suite sin paso aislar); las regresiones ya
            # las reintentó aislar archivo por archivo, y un gate fijo o la falta de línea base dan lo mismo al repetir.
            # Excepción medida: en los últimos 30 gate-logs *-full1, 5 de 12 suites con regresiones pasaron al repetirlas
            # (t_6e1a56e9, t_78a74d93, t_c895007a, t_d41b09f9, t_ff7b2df4), aunque aislar las había dejado en rojo. En la
            # última ronda una regresión falsa bloquea la tarjeta («no converge»: t_d41b09f9 iba en la ronda 3), así que ahí
            # se repite una vez; state/suite-repetir-regresiones vuelve a la regla de antes (repetir siempre).
            repetir = tipo in ("infra", "sin_aislar") or (tipo == "regresiones" and (
                rnd >= MAX_ROUNDS or (STATE / "suite-repetir-regresiones").exists()))
            if repetir:
                d1 = gates_digest(fout, tid, f"r{rnd}-full1")
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: suite completa en rojo ({'entorno: ' + str(gates_infra(fout)) if tipo == 'infra' else tipo}); "
                   f"la repito una vez.\n{d1[:1500]}")
                traza("suite", "suite", f"{tipo}, repito", ronda=rnd)
                frc, fout = gates(wt, base, full=True)
                if frc == 0:
                    summary_gates += "\nSuite completa: falló una vez y pasó al repetirla (posible test inestable o entorno; ver gate-logs)."
                tipo = suite_fallo(fout) if frc != 0 else ""
            elif frc != 0:
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: suite completa en rojo ({tipo}); no la repito entera "
                   + ("(las regresiones ya se reintentaron solas en el paso aislar)." if tipo == "regresiones" else
                      "(falló un gate determinista del cierre)." if tipo == "fijo" else "(sin línea base: es del entorno)."))
                traza("suite", "suite", f"{tipo}, sin repetir", ronda=rnd)
            if frc != 0 and tipo in ("infra", "sin_base"):
                # Del entorno, no del código: igual que los gates de la ronda, la tarjeta espera en esta misma ronda
                # (reintentar_bloqueadas_por_entorno la retoma) en vez de mandarle al programador algo que no es suyo.
                why = gates_infra(fout) if tipo == "infra" else "sin linea base para la base de la suite ni ninguna que la rama contenga"
                gates_digest(fout, tid, f"r{rnd}-full-entorno")
                rstate.write_text(json.dumps({"rnd": rnd, "feedback": feedback, "resume": True, "credits": credits, "started": started,
                                              "prev_bl": prev_bl, "reviewed_sha": reviewed_sha, "impl": impl,
                                              "flagged_files": sorted(flagged_files), "ui_devuelto": ui_devuelto,
                                              "notas_mant": notas_mant}))
                traza("suite", "persona", "infra", ronda=rnd, fallo=why)
                kb("block", tid, f"[kiro-runner] la suite completa no puede correr por un problema del entorno de pruebas, no del "
                   f"código: {why}. Se retoma en esta misma ronda cuando se arregle.", "--kind", "transient")
                notify(f"**{label(title)}** · ronda {rnd}: la suite completa falla por el entorno ({why[:120]}). La tarjeta espera; "
                       "no es culpa del cambio.")
                return
            if frc != 0:
                dg = gates_digest(fout, tid, f"r{rnd}-full2")
                feedback = (f"La suite completa encontró regresiones:\n{dg}" + (
                    "\nOjo: la suite no se repitió (las regresiones ya se reintentaron solas). Si un test que falla no tiene "
                    "relación con tu cambio, no lo toques: dilo en tu resumen (puede ser inestable)." if tipo == "regresiones" and not repetir else ""))
                traza("suite", "programador", "regresiones", ronda=rnd, fallo=(gates_short(fout) or "")[:120])
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: suite completa en rojo.\n{dg[:2000]}")
                notify(f"**{label(title)}** · ronda {rnd}/{MAX_ROUNDS}: la suite completa encontró regresiones ({gates_short(fout) or 'ver tarjeta'}). Kiro corrige.")
                continue
            summary_gates += "\nSuite completa: sin regresiones."
            for x in (no_verificado(fout) if completo else []):   # 14-nov: lo que la suite completa tampoco pudo comprobar
                if x not in nv_hook:
                    nv_hook.append(x)
                    summary_gates += f"\n[no-verificado] {x}"
            traza("suite", "entrega", "ok", ronda=rnd)
        qa = qa_phase(wt, base, spec, tid, title)
        field = lambda k: (re.search(rf"{k}:\s*(.+)", review) or [None, "-"])[1].strip()
        no_verif = field('No verificado')
        if nv_hook:   # 14-nov: lo que avisó el hook de tests se suma; con algún aviso ya no puede quedar solo «nada»
            no_verif = "; ".join(([] if re.fullmatch(r"(?i)\W*(nada|ninguno|n/?a)?\W*", no_verif) else [no_verif]) + nv_hook)
        stat = git(wt, "diff", "--shortstat", f"{base_efectiva(wt, base)}...HEAD")[1].strip()
        if not stat:
            rstate.unlink(missing_ok=True)
            kb("block", tid, "[kiro-runner] diagnóstico sin cambios de código (no cuenta como resuelta). "
               f"Conclusión del revisor: {field('De qué trata')} · Handoff: {field('No verificado')}", "--kind", "needs_input")
            notify(f"**{label(title)}** · terminó como diagnóstico sin código; queda para revisión humana.")
            return
        # 21-oct (auditoría de Horacio): descripción vs diff. Si el diff toca pantallas y la descripción (impacto del programador
        # o «De qué trata» del revisor) dice que no cambia nada visible, o el QA dio sin_ui, el programador corrige la
        # descripción UNA vez, sin código (no se repiten gates ni suite), y el QA se rehace con la lista de pantallas. Si sigue
        # contradiciendo, el body lo dice arriba de todo y el gatekeeper lo marca (ui_contradice) para merge-auto.
        pantallas = pantallas_ui(git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split())
        lista_ui = ", ".join(pantallas[:12]) + (f" y {len(pantallas) - 12} más" if len(pantallas) > 12 else "")
        contradice = lambda: bool(pantallas) and ((qa or {}).get("estado") == "sin_ui"
                                                  or bool(NO_VISIBLE_RE.search(f"{impacto}\n{field('De qué trata')}")))
        if contradice() and not ui_devuelto and push:   # solo cuando sale un PR (en la entrega local alcanza con el aviso)
            ui_devuelto = True
            sv = json.loads(rstate.read_text()) if rstate.exists() else {}
            rstate.write_text(json.dumps({**sv, "ui_devuelto": True}))
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: la descripción o el QA dicen que no cambia nada visible y el diff toca "
               f"{len(pantallas)} pantalla(s): {lista_ui}. Vuelve al programador para corregir la descripción (sin código).")
            traza("descripcion", "programador", "contradice el diff", ronda=rnd, pantallas=len(pantallas))
            head0 = git(wt, "rev-parse", "HEAD")[1].strip()
            pedido = (f"REVISIÓN DE LA DESCRIPCIÓN, NO DEL CÓDIGO: el diff toca {len(pantallas)} pantalla(s) o textos de interfaz: "
                      f"{lista_ui}. Tu ## IMPACTO (o el QA) dice que para el usuario no cambia nada visible, y eso contradice el "
                      "diff. NO cambies código ni hagas commits. Responde solo con una sección \"## IMPACTO\" corregida (máx. 8 "
                      "líneas) que diga, pantalla por pantalla, qué ve distinto el usuario (aunque sea un texto o un estilo), o por "
                      "qué ese archivo no aparece en ninguna pantalla.")
            _, rep2 = claude_implement(wt, pedido, True, tid) if impl == "claude" else kiro_implement(wt, pedido, True)
            credits += credits_in(rep2 or "")
            if git(wt, "rev-parse", "HEAD")[1].strip() != head0 or git(wt, "status", "--porcelain", "-uno")[1].strip():
                # se le pidió no tocar código: lo verificado (gates, revisión, suite) es head0 y es lo que sale
                git(wt, "reset", "-q", "--hard", head0)
                kb("comment", tid, f"[kiro-runner] ronda {rnd}: el programador tocó código al corregir la descripción; lo deshice "
                   f"(sale lo verificado, {head0[:9]}).")
            m_imp = re.search(r"##\s*IMPACTO\s*\n(.*?)(?=\n##\s|\nVERIFICACI|\Z)", rep2 or "", re.S | re.I)
            if m_imp:
                impacto = m_imp.group(1).strip()[:1500]
            if (qa or {}).get("estado") == "sin_ui":
                qa = qa_phase(wt, base, spec, tid, title, pista=(
                    f"\n\nOJO: el diff toca estas pantallas o textos: {lista_ui}. Antes se dijo que no había nada visible: "
                    "búscalas en el código (rutas del router y componentes que las usan) y graba la que mejor muestre el cambio. "
                    "Solo si de verdad ninguna se ve, responde ui=false diciendo por qué para cada archivo."))
        aviso_ui = f"⚠️ El diff toca pantallas: {lista_ui}" if contradice() else ""
        if aviso_ui:
            kb("comment", tid, f"[kiro-runner] ronda {rnd}: la descripción sigue diciendo que no cambia nada visible; el PR lo avisa. {aviso_ui}")
            traza("descripcion", "entrega", "sigue contradiciendo el diff", ronda=rnd, pantallas=len(pantallas))
        why = issue_obsolete(title) if re.match(r"^\[[\w-]+#\d+\]", title) else None
        if why:
            rstate.unlink(missing_ok=True)
            kb("complete", tid, "--result", f"Obsoleta al entregar: {why}. Rama local `{branch_of(wt)}` conservada por si sirve.")
            notify(f"**{label(title)}** · terminada pero obsoleta: {why}.")
            return
        notas_ruta = None   # 14-nov (alcance completo): notas del programador para el mantenedor, al lado del .patch
        if completo:        # sin notas en esta entrega, guardar_notas aparta las de una entrega anterior de la rama
            try:
                notas_ruta = guardar_notas(wt, notas_mant)
            except Exception as e:   # la entrega no se pierde por no poder escribir las notas
                log(f"{tid}: no pude guardar las notas para el mantenedor: {str(e)[:160]}")
        if push:
            repo = repo_of(wt)
            fstat = git(wt, "diff", "--stat", f"{base_efectiva(wt, base)}...HEAD")[1].strip()[-1500:]
            # 21-oct (auditoría de Horacio): «Origen del defecto» (causa raíz del análisis: repo y archivo:línea, y si nace en
            # otro repo) y «Decisión de producto» (spec aprobada, roadmap o la issue) para que quien revisa vea de dónde sale
            # el cambio y quién lo decidió. verificar_pr() no mira el body: estas secciones no la afectan.
            body = ((f"{aviso_ui}\n\n" if aviso_ui else "") +
                    f"## Qué pasaba\n{spec[:1500]}\n\n## Origen del defecto\n{origen_defecto(spec, title)}\n\n"
                    f"## Decisión de producto\n{decision_producto(title, spec, tid)}\n\n## Qué se hizo\n{field('De qué trata')}\n\n"
                    f"## Cómo se probó\n```\n{summary_gates[:1500]}\n```\nRevisión: Kiro gpt-5.6-terra (aprobado en la ronda {rnd}).\n\n"
                    + (f"## QA con video\n{qa['resumen'][:1500]}\n_El video está en Discord (#listos)._\n\n"
                       if qa and qa.get("video") else (f"## QA\n{qa['resumen'][:300]}\n\n" if qa else ""))
                    + (f"## Impacto (del programador)\n{impacto}\n\n" if impacto else "")
                    + (f"## Notes for the maintainer\n{notas_mant}\n\n" if completo and notas_mant else "") +
                    f"## Paquete de revisión\n- **Archivos tocados:**\n```\n{fstat}\n```\n"
                    f"- **Riesgo:** {field('Riesgo')}\n- **No verificado:** {no_verif}\n\n{closes}\n\n"
                    "_Borrador abierto por Fischer (pipeline de Hermes). Necesita revisión de una persona antes de mergear._")
            where, err = ensure_pr(wt, repo, re.sub(r"^\[[^\]]+\]\s*", "", title), body)
            if err:
                kb("block", tid, err, "--kind", "transient")
                return
            probs = verificar_pr(repo, where, wt)
            traza("entrega", "github", "pr borrador verificado" if not probs else "pr no coincide", pr=where, problemas=probs[:3])
            if probs:
                kb("block", tid, f"[kiro-runner] el PR {where} no pasó la verificación de Hermes: {'; '.join(probs)}", "--kind", "needs_input")
                notify(f"**{label(title)}** · el PR {where} no coincide con lo esperado: {'; '.join(probs)}")
                return
            num = where.rsplit("/", 1)[1]
            publish(["gh", "pr", "comment", num, "-R", repo, "--body-file", "-"],
                inp=f"**Revisión automática (Hermes · modo Kiro)**\n\n{review[-6000:]}")
        else:
            slug = re.sub(r"[^\w.-]+", "-", branch_of(wt).split("/", 1)[-1])
            patch = deliver_local(wt, base, slug)
            where = f"rama local `{branch_of(wt)}` en {wt} (sin subir) · parche {patch}"  # incluye si aplica sobre main
        gk_txt = ""
        try:
            gk = gatekeeper(wt, base, tid, rnd)
            gk["checklist_humano"] = checklist_humano(wt, spec, gk, base)
            if aviso_ui:
                gk["ui_contradice"] = True   # 21-oct: la descripción dice «nada visible» y el diff toca pantallas (merge-auto)
            (STATE / "gatekeeper" / f"{tid}.json").write_text(json.dumps(gk, ensure_ascii=False, indent=1))
            pr_url = where if push and str(where).startswith("http") else None
            registrar_gk(tarjeta=tid, origen="fischer", repo=repo_of(wt), pr=pr_url, sha=git(wt, "rev-parse", "HEAD")[1].strip(),
                         nivel=gk["nivel"], decision=gk["decision"])
            traza("gatekeeper", "persona" if gk["decision"] != "auto" else "auto", gk["decision"], nivel=gk["nivel"],
                  checklist=len(gk.get("checklist_humano") or []), pr=pr_url)
            if pr_url:
                publish(["gh", "pr", "comment", pr_url.rsplit("/", 1)[1], "-R", repo_of(wt), "--body-file", "-"], inp=gk_comentario(gk))
            gk_txt = f"Gatekeeper (sombra): nivel {gk['nivel']} -> {gk['decision']}\n"
        except Exception as e:
            log(f"{tid}: gatekeeper falló: {str(e)[:200]}")
        qa_publicar(qa, title, where)
        gk_txt += (f"QA: {qa['resumen'].splitlines()[0][:200]}\n" if qa else "")
        mins = int((time.time() - started) / 60)
        radar = conflict_radar(wt, base)   # 29-oct (B51): va en el resultado y, resumido, en el aviso «Listo»; sin aviso aparte
        result = (f"PR: {where}\nDe qué trata: {field('De qué trata')}\nPor qué mergear: {field('Por qué mergear')}\n"
                  + (f"Conflictos posibles: {radar}\n" if radar else "") + (f"{aviso_ui}\n" if aviso_ui else "")
                  + (f"Tests congelados: {len(frozen)} (escritos antes del arreglo)\n" if frozen else "")
                  + (f"Notas para el mantenedor: {notas_ruta}\n" if notas_ruta else "")
                  + f"Verificado: gates OK{' + suite completa sin regresiones' if full else ''} + revisión Kiro gpt-5.6-terra (ronda {rnd})\n"
                  f"Riesgo: {field('Riesgo')}\nNo verificado: {no_verif}\nCambios: {stat}\nTiempo: {mins} min\n" + gk_txt +
                  f"Programó: {'Claude Code (Opus)' if impl == 'claude' else 'Kiro (Opus)'}")
        traza("pipeline", "fin", "entregada", rondas=rnd, minutos=mins)
        kb("complete", tid, "--result", result)
        rstate.unlink(missing_ok=True)
        return
    rstate.unlink(missing_ok=True)
    traza("pipeline", "fin", "no converge", rondas=MAX_ROUNDS, ultimo=feedback[-200:])
    # 14-nov (revisión): la línea de las notas va al final y se le descuenta a la cola del feedback, para que el motivo no
    # crezca (reintentar_bloqueadas_por_entorno busca «no converge» en los últimos 1.500 caracteres de la tarjeta).
    linea_notas = notas_al_bloquear(wt, repo_t, notas_mant, tid)
    try:
        motivo = motivo_no_converge(feedback, MAX_ROUNDS, f2p, cola=max(200, 500 - len(linea_notas))) + linea_notas
    except Exception as e:   # 7-nov (B89): el bloqueo no se puede perder por el formato del motivo
        log(f"{tid}: no pude armar el motivo de no converge: {e}")
        motivo = f"[kiro-runner] no converge tras {MAX_ROUNDS} rondas. Último feedback:\n{feedback[-1500:]}"
    kb("block", tid, motivo, "--kind", "needs_input")


# 7-nov (B89): el motivo de «no converge» era feedback[-1500:]: 18 de 64 empezaban a mitad de texto (código, listas de
# archivos) y no se sabía qué etapa falló. Ahora la primera línea es fija y la lee autoreparar:
# «[kiro-runner] no converge tras 3 rondas [causa=revisor ronda=3 ok=gates,fail-to-pass,auditor]». La causa sale de la
# cabecera del feedback de la última ronda; ok son las etapas que esa ronda pasó seguro (el atacante no, porque no
# siempre corre). El feedback se recorta por el medio, nunca por el principio, y queda más corto que antes (≤ ~1.400
# caracteres): reintentar_bloqueadas_por_entorno busca «no converge» en el final del JSON de la tarjeta.
_CAUSA_FEEDBACK = (("Los gates fallaron", "gates"), ("Tus tests no demuestran", "fail-to-pass"),
                   ("El AUDITOR DE REGRESIÓN", "auditor"), ("El ATACANTE", "atacante"), ("Bloqueantes del revisor", "revisor"),
                   ("La revisión no devolvió veredicto", "revisor"), ("La suite completa encontró", "suite"))
_ETAPAS_RONDA = ("gates", "fail-to-pass", "auditor", "atacante", "revisor", "suite")


def motivo_no_converge(feedback, rondas, f2p, cabeza=700, cola=500):
    fb = (feedback or "").strip()
    causa = next((c for p, c in _CAUSA_FEEDBACK if fb.startswith(p)), "revisor" if "VEREDICTO:" in fb else "desconocida")
    ok = [e for e in _ETAPAS_RONDA[:_ETAPAS_RONDA.index(causa)] if e != "atacante" and (f2p or e != "fail-to-pass")] \
        if causa in _ETAPAS_RONDA else []
    if len(fb) > cabeza + cola + 60:
        fb = f"{fb[:cabeza]}\n[… {len(fb) - cabeza - cola} caracteres omitidos …]\n{fb[-cola:]}"
    return (f"[kiro-runner] no converge tras {rondas} rondas [causa={causa} ronda={rondas} ok={','.join(ok)}]\n"
            f"Último feedback:\n{fb}")


LECCIONES = Path(os.environ.get("KIRO_LECCIONES") or HOME / "pipeline" / "notas" / "lecciones-revision.md")
RO = HOME / "repos" / "ro"
RO_SRC = {"nova": HOME / "repos" / "nova", "conversations": FC / "conversations", "accounts": FC / "accounts",
          "communities": FC / "communities", "super-agents": FC / "super-agents",
          "frontend-library": HOME / "repos" / "frontend-library",   # componentes y textos compartidos de los fronts
          "wapi-gateway": HOME / "repos" / "wapi-gateway",   # SDK de proveedores de WhatsApp (Z-API, Z-API Lite, FunApi, Meta)
          "wapi": HOME / "repos" / "wapi",                    # servicio wapi (webhooks y puente de proveedores)
          "wha-link": HOME / "repos" / "wha-link",            # 22-oct: redirector público de enlaces de WhatsApp (Vapor)
          "funnelchat-mobile": HOME / "repos" / "funnelchat-mobile",   # 6-nov (B88): app móvil (Expo)
          "Funnelchat": HOME / "repos" / "Funnelchat"}   # 17-nov (plan v3 §4.6): monorepo; ro/Funnelchat es un worktree --detach


def checklist():
    try:
        return (HOME / "pipeline" / "notas" / "checklist-pre-entrega.md").read_text()[:4000]
    except Exception:
        return ""


def lecciones():
    try:
        return LECCIONES.read_text()[:6000]
    except Exception:
        return ""


def refresh_ro():
    """Copias de solo lectura de origin/main de cada repo (~/repos/ro/<repo>) para que el revisor pueda
    comprobar lo que un PR afirma sobre otro servicio. Los checkouts compartidos suelen estar en ramas agent/*."""
    lines = []
    for name, src in RO_SRC.items():
        if not (src / ".git").exists():
            continue
        dst = RO / name
        git(src, "fetch", "-q", "origin")
        if not dst.exists():
            RO.mkdir(parents=True, exist_ok=True)
            git(src, "worktree", "add", "-q", "--detach", str(dst), rama_base(src))
        else:
            git(dst, "checkout", "-q", "--detach", rama_base(src))
        lines.append(f"- {name}: {dst}  (origin/main {git(dst, 'rev-parse', '--short', 'HEAD')[1].strip()})")
    return "\n".join(lines)


def ro_al_dia(repo):
    """6-nov (B87): fetch y además checkout de origin/main en la copia de solo lectura. Antes solo se hacía fetch: el código en
    disco de ~/repos/ro/<repo> quedaba con 2-3 semanas de atraso y el PO y el triaje leían archivos viejos."""
    dst = RO / repo
    if not dst.exists():
        return
    git(dst, "fetch", "-q", "origin")
    git(dst, "checkout", "-q", "--detach", rama_base(dst))


def scope_overlap(repo, n):
    """Commits del PR que también están en OTROS PRs abiertos (arrastra trabajo ajeno). Hecho determinista."""
    def commits(num):
        rc, out = run(["gh", "pr", "view", str(num), "-R", repo, "--json", "commits", "--jq", "[.commits[].oid]"])
        try:
            return set(json.loads(out)) if rc == 0 else set()
        except Exception:
            return set()
    mine = commits(n)
    rc, out = run(["gh", "pr", "list", "-R", repo, "--state", "open", "--limit", "100", "--json", "number,title,author"])
    found = []
    try:
        others = json.loads(out) if rc == 0 else []
    except Exception:
        others = []
    for p in others:
        if str(p["number"]) == str(n):
            continue
        both = mine & commits(p["number"])
        if both:
            found.append(f"- trae {len(both)} commit(s) del PR abierto #{p['number']} ({p['author']['login']}: {p['title'][:70]}): "
                         + ", ".join(c[:8] for c in sorted(both)))
    return "\n".join(found)


def previous_reviews(repo, n):
    rc, out = run(["gh", "api", f"repos/{repo}/pulls/{n}/reviews", "--jq",
                   '[.[] | select(.body | test("Revisión automática \\(Hermes")) | {at: .submitted_at, commit: .commit_id, body: .body}]'])
    try:
        revs = json.loads(out) if rc == 0 else []
    except Exception:
        revs = []
    return "\n\n".join(f"### Revisión anterior de Hermes ({r['at']}, commit {r['commit'][:8]})\n{r['body'][-5000:]}" for r in revs[-2:])


def tiene_bloqueantes(review):
    """True solo si la sección Bloqueante trae algo que no sea "Sin hallazgos". El título de la sección
    está en TODAS las revisiones, así que contar líneas que empiezan con "Bloqueante" marcaba todo
    (nova#490 y #494, 05-oct)."""
    m = re.search(r"(?ims)^\W*bloqueantes?\b[^\w\n]*(.*?)(?=^\W*(?:importante|menor)s?\b|\Z)", review)
    if not m:
        return False
    sec = re.sub(r"[\W_]+", " ", m.group(1)).strip().lower()
    return bool(sec) and not sec.startswith(("sin hallazgos", "ninguno", "no hay"))


def tiene_importantes(review):
    """True si la sección Importante trae algo que no sea "Sin hallazgos"."""
    m = re.search(r"(?ims)^\W*importantes?\b[^\w\n]*(.*?)(?=^\W*(?:menor(?:es)?|no verificado)\b|\Z)", review)
    if not m:
        return False
    sec = re.sub(r"[\W_]+", " ", m.group(1)).strip().lower()
    return bool(sec) and not sec.startswith(("sin hallazgos", "ninguno", "no hay"))


# ---------------------------------------------------------------- auto-merge de PRs revisados (07-oct, pedido de Juan)
AUTOMERGE_AUTHORS_F = STATE / "automerge-authors"   # un login por línea; vacío o ausente = apagado
AUTOMERGE_OFF_F = STATE / "automerge-off"           # interruptor: si existe, no se mergea nada (lo crea un deploy fallido)
AUTOMERGE_LOG_F = STATE / "automerge.json"
AUTOMERGE_MIN_GAP_S, AUTOMERGE_MAX_DIA, AUTOMERGE_MAX_LINEAS = 30 * 60, 6, 800
# 17-nov (plan v3 §2.3 e, S3): alembic[^/]*/ también ve back/python/alembic_postgres/ de super-agents
AUTOMERGE_SENSIBLE = re.compile(r"(^|/)(\.github/|terraform/|infra/|migrations?/|alembic[^/]*/)|(^|/)(Dockerfile[^/]*|docker-compose[^/]*|"
                                r"\.env[^/]*|pyproject\.toml|uv\.lock|requirements[^/]*\.txt|package\.json|pnpm-lock\.yaml)$|\.sql$")


def automerge_check(repo, n, sha, review, gates_txt, wt, base):
    """None si el PR se puede mergear solo; si no, el motivo (texto corto)."""
    if str(repo or "").lower() == MONO.lower():   # 17-nov (plan v3 §2.3 d, S4): solo merge-auto (etapa 3) mergea el monorepo
        return "monorepo: auto-merge de revisiones apagado"
    authors = [a.strip() for a in (AUTOMERGE_AUTHORS_F.read_text().split() if AUTOMERGE_AUTHORS_F.exists() else []) if a.strip()]
    if not authors:
        return "auto-merge apagado"
    if AUTOMERGE_OFF_F.exists():
        return f"auto-merge en pausa ({AUTOMERGE_OFF_F.read_text().strip()[:120]})"
    rojos = [l for l in re.findall(r"^FAIL\s+(.+)$", gates_summary(gates_txt or ""), re.M) if not l.lower().startswith("ruff")]
    if rojos or ("GATES OK" not in (gates_txt or "") and not re.search(r"^FAIL", gates_txt or "", re.M)):
        return "gates en rojo: " + (", ".join(rojos)[:120] or "sin resumen")  # ruff solo (estilo) no frena
    if tiene_bloqueantes(review):
        return "la revisión tiene bloqueantes"
    if tiene_importantes(review):
        return "la revisión tiene hallazgos importantes"
    rc, out = run(["gh", "pr", "view", n, "-R", repo, "--json", "author,state,isDraft,headRefOid,mergeable,labels,baseRefName"])
    try:
        pr = json.loads(out)
    except Exception:
        return "no pude leer el PR"
    if pr["author"]["login"] not in authors:
        return f"autor {pr['author']['login']} fuera de la lista"
    if pr["state"] != "OPEN" or pr["isDraft"]:
        return "el PR no está abierto o es borrador"
    if pr["headRefOid"] != sha:
        return "el PR cambió después de la revisión"
    if pr["mergeable"] != "MERGEABLE":
        return f"no se puede mergear limpio ({pr['mergeable']})"
    if pr["baseRefName"] != "main":
        return "la base no es main"
    if any(l["name"] in ("no-automerge", "wip", "no-mergear") for l in pr.get("labels") or []):
        return "etiqueta no-automerge"
    rc, chk = run(["gh", "pr", "checks", n, "-R", repo, "--json", "name,bucket"])
    try:
        checks = json.loads(chk) if chk.strip().startswith("[") else []
    except Exception:
        checks = []
    if any(c.get("bucket") in ("fail", "pending") for c in checks):
        return "hay checks fallidos o pendientes"
    names = git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split()
    sens = [f for f in names if AUTOMERGE_SENSIBLE.search(f)]
    if sens:
        return "toca archivos sensibles: " + ", ".join(sens[:4])
    lines = sum(int(a) + int(d) for a, d, _ in (l.split("\t") for l in git(wt, "diff", "--numstat", f"{base_efectiva(wt, base)}...HEAD")[1].splitlines()
                                                if l.count("\t") == 2) if a.isdigit() and d.isdigit())
    if lines > AUTOMERGE_MAX_LINEAS:
        return f"diff grande ({lines} líneas): revisión humana"
    try:
        hist = json.loads(AUTOMERGE_LOG_F.read_text())
    except Exception:
        hist = []
    now = time.time()
    if hist and now - hist[-1]["at"] < AUTOMERGE_MIN_GAP_S:
        return "hubo un auto-merge hace menos de 30 min (se espera a ver su deploy)"
    if sum(1 for h in hist if now - h["at"] < 86400) >= AUTOMERGE_MAX_DIA:
        return f"tope de {AUTOMERGE_MAX_DIA} auto-merges en 24 h"
    rc, runs = run(["gh", "run", "list", "-R", repo, "--branch", "main", "--limit", "4", "--json", "status,conclusion"])
    try:
        rs = json.loads(runs)
    except Exception:
        rs = []
    if any(r["status"] != "completed" for r in rs):
        return "hay un deploy en curso en main"
    if rs and rs[0].get("conclusion") not in ("success", "skipped", None):
        return "el último deploy de main falló"
    return None


def automerge_watch(repo, n, merge_sha, title):
    """Sigue los workflows del merge; si alguno falla, pausa el auto-merge y avisa."""
    deadline = time.time() + 60 * 60
    seen_done = set()
    while time.time() < deadline:
        time.sleep(60)
        rc, out = run(["gh", "run", "list", "-R", repo, "--branch", "main", "--limit", "8",
                       "--json", "databaseId,name,status,conclusion,headSha"])
        try:
            rs = [r for r in json.loads(out) if r["headSha"] == merge_sha]
        except Exception:
            continue
        for r in rs:
            if r["status"] == "completed" and r["databaseId"] not in seen_done:
                seen_done.add(r["databaseId"])
                if r["conclusion"] not in ("success", "skipped"):
                    AUTOMERGE_OFF_F.write_text(f"falló '{r['name']}' tras el auto-merge del PR #{n} ({r['conclusion']})")
                    notify(f"**Auto-merge PR #{n}** · el deploy falló en '{r['name']}' ({r['conclusion']}). Pausé el auto-merge: "
                           f"revisa y borra ~/pipeline/state/automerge-off para reactivarlo. https://github.com/{repo}/actions/runs/{r['databaseId']}")
                    return
        if rs and all(r["status"] == "completed" for r in rs) and len(seen_done) >= 1 and time.time() > deadline - 50 * 60:
            notify(f"**Auto-merge PR #{n}** · desplegado OK ({', '.join(r['name'] for r in rs)}): {title[:80]}")
            return
    notify(f"**Auto-merge PR #{n}** · no vi terminar el deploy en 1 h: revísalo.")


def automerge(repo, n, sha, title):
    if str(repo or "").lower() == MONO.lower():   # 17-nov (plan v3 §2.3 d): defensa en profundidad, además de automerge_check
        return "monorepo: auto-merge de revisiones apagado"
    rc, out = publish(["gh", "pr", "merge", n, "-R", repo, "--merge", "--admin", "--match-head-commit", sha])
    if rc != 0:
        return f"gh pr merge falló: {out.strip()[:200]}"
    rc, mc = run(["gh", "pr", "view", n, "-R", repo, "--json", "mergeCommit", "--jq", ".mergeCommit.oid"])
    merge_sha = mc.strip()
    try:
        hist = json.loads(AUTOMERGE_LOG_F.read_text())
    except Exception:
        hist = []
    hist.append({"pr": n, "repo": repo, "sha": sha, "merge": merge_sha, "at": time.time(), "title": title})
    AUTOMERGE_LOG_F.write_text(json.dumps(hist[-200:], indent=1, ensure_ascii=False))
    publish(["gh", "pr", "comment", n, "-R", repo, "--body",
         "Mergeado automáticamente por Fischer: gates en verde, revisión sin hallazgos bloqueantes ni importantes, sin conflictos, "
         "sin archivos sensibles y sin commits nuevos desde la revisión. Si algo falla en el deploy, el auto-merge se pausa solo."])
    notify(f"**Auto-merge** · mergeé el PR #{n} de {repo} ({title[:80]}). Sigo su deploy.")
    threading.Thread(target=automerge_watch, args=(repo, n, merge_sha, title), daemon=True).start()
    return None


def pr_review_flow(t):
    tid, wt, body = t["id"], t["workspace_path"], t.get("body") or ""
    n = re.search(r"PR#(\d+)", t["title"]).group(1)
    repo = re.search(r"en ([\w-]+/[\w.-]+)", body).group(1)
    base = (re.search(r"Base: `([^`]+)`", body) or [None, "origin/main"])[1]
    # No gastar créditos si el PR ya se cerró o el autor subió otro commit (el vigilante creará la tarjeta nueva)
    rc_st, st_out = run(["gh", "pr", "view", n, "-R", repo, "--json", "state,headRefOid", "--jq", '.state + " " + .headRefOid'])
    card_sha = (re.search(r"en el commit ([0-9a-f]{7,40})", body) or [None, ""])[1]
    if rc_st == 0 and st_out.strip():
        estado, head = st_out.split()[:2]
        if estado != "OPEN":
            kb("complete", tid, "--result", f"Sin revisar: el PR #{n} ya está {estado.lower()}.")
            return
        if card_sha and not head.startswith(card_sha):
            kb("complete", tid, "--result", f"Sin revisar: el PR #{n} avanzó a {head[:9]}; se revisará la versión nueva.")
            return
    git(wt, "fetch", "-q", "origin")
    grc, gout = gates(wt, base)
    summary_gates = gates_summary(gout)
    diff = git(wt, "diff", f"{base_efectiva(wt, base)}...HEAD")[1][:150000]
    ctx = run(["gh", "pr", "view", n, "-R", repo, "--comments"])[1][:8000]
    prev = previous_reviews(repo, n)
    ro = refresh_ro()
    overlap = scope_overlap(repo, n)
    review = revisor(wt, f"""Revisa el PR #{n} de un compañero en {repo}. Contexto del PR:
{ctx}
GATES (tests afectados + seguridad, solo lo nuevo): {summary_gates}
ALCANCE (comprobado por script, comparando commits con los otros PRs abiertos): {overlap or "no comparte commits con otros PRs abiertos"}
{("RE-REVISIÓN. Revisiones anteriores de Hermes en este PR:\n" + prev + "\nVerifica CADA hallazgo anterior contra el código actual (archivo:línea). Si no puedes comprobar uno, escríbelo como \"No verificado: <cuál y por qué>\". Prohibido concluir \"Sin hallazgos\" sin haber verificado cada uno.") if prev else ""}
CÓDIGO DE LOS OTROS SERVICIOS (solo lectura, origin/main; usa rutas absolutas). Si el PR afirma algo sobre otro servicio (prompts, descripciones de tools, docs: "conversations hace X"), ábrelo aquí y compruébalo antes de aceptarlo:
{ro}
LECCIONES DE REVISIONES ANTERIORES (aplícalas siempre):
{lecciones()}
DIFF vs {base}:
{diff}
Da una revisión de código y seguridad: bugs, regresiones, seguridad, tests faltantes, afirmaciones falsas sobre el producto y patrones del repo. Solo hallazgos concretos con archivo:línea (del PR y, si aplica, del otro servicio) y por qué importan, priorizados en Bloqueante / Importante / Menor ("Sin hallazgos" si no hay) y al final una sección "No verificado" con lo que no pudiste comprobar ("nada" si todo). En español, conciso y profesional. Los gates son de Hermes, NO el CI del repo: un fallo de lint/formato (ruff, longitud de línea, estilo) va como Menor, nunca como Bloqueante. Bloqueante = bug, regresión, seguridad, información falsa al cliente o que el PR no cumple su objetivo. Si el ALCANCE muestra commits de otro PR, es Importante.""")
    publish(["gh", "pr", "review", n, "-R", repo, "--comment", "--body-file", "-"],
        inp=f"**Revisión automática (Hermes · modo Kiro)**\n\n**Gates:**\n```\n{summary_gates[:1500]}\n```\n\n{review[-12000:]}")
    bloq = tiene_bloqueantes(review)
    head_sha = git(wt, "rev-parse", "HEAD")[1].strip()
    motivo = automerge_check(repo, n, head_sha, review, gout, wt, base)
    am = ""
    if motivo is None:
        err = automerge(repo, n, head_sha, t["title"])
        am = " · MERGEADO automáticamente" if not err else f" · auto-merge falló: {err}"
    elif motivo != "auto-merge apagado":
        am = f" · sin auto-merge: {motivo}"
    log(f"automerge PR#{n}: {'mergeado' if motivo is None else motivo}")
    try:
        auditoria(wt, base, tid, 1)
        gk = gatekeeper(wt, base, tid, 1, gates_rojo=grc != 0)
        registrar_gk(tarjeta=tid, origen="revision", repo=repo, pr=f"https://github.com/{repo}/pull/{n}", sha=head_sha,
                     nivel=gk["nivel"], decision=gk["decision"], automerge="mergeado" if motivo is None else motivo)
    except Exception as e:
        log(f"{tid}: gatekeeper (sombra) falló: {str(e)[:200]}")
    kb("complete", tid, "--result", f"Revisión publicada como comentario en https://github.com/{repo}/pull/{n}" +
       (" · tiene hallazgos bloqueantes" if bloq else "") + am)


def impact_flow(t):
    tid, wt, body = t["id"], t["workspace_path"], t.get("body") or ""
    diff_f = re.search(r"Diff completo: (\S+)", body).group(1)
    if not Path(diff_f).exists() or not Path(diff_f).read_text().strip():
        kb("block", tid, f"[kiro-runner] el diff {diff_f} está vacío: no se analiza (daría un falso sin impacto)", "--kind", "needs_input")
        return
    origin = re.search(r"— (https://github\.com/\S+/pull/\d+)", body)
    analysis = analista(wt, f"""Eres analista de integración de Funnelchat. Lee el diff {diff_f} (cambio ya mergeado en otro repo) y el código de Nova en este repo (nova/backend: clientes HTTP y tools del TOOL_REGISTRY; nova-mcp-tool). Primera línea EXACTA: "VEREDICTO: A" (sin impacto), "VEREDICTO: B" (rompe a Nova) o "VEREDICTO: C" (desactualiza a Nova). Nova es el asistente IA que explica y opera la plataforma: C también aplica si el cambio agrega o modifica una funcionalidad visible para el usuario, precios, cobros, consumo de cupos o límites del plan, nombres o flujos de pantalla, y el conocimiento de Nova (primero las notas en el resultado de las tools en tools/core/, las descripciones de las tools en tools/registry.py y tools/schemas/, y el corpus de buscar_en_ayuda en app/support/corpus/; el prompt de nova/backend/app/agent/prompt/ y app/lib/hechos_del_producto.py solo si dicen algo que quedó falso) no lo refleja; en ese caso el ajuste mínimo es actualizar ese conocimiento FUERA del prompt: el prompt no puede crecer (los gates lo miden) y solo se corrige en su lugar, sin alargarlo, lo que quedó falso. A es solo si no hay nada que Nova deba saber ni consumir. Luego la evidencia con archivo:línea de ambos lados y, si es B o C, qué cambio mínimo necesita Nova (archivos y criterios de aceptación verificables).""")
    v = re.search(r"VEREDICTO:\s*([ABC])", analysis)
    kb("comment", tid, f"[kiro-runner] análisis de impacto:\n{analysis[-3000:]}")
    if not v:   # 20-oct: sin veredicto no se sabe si hay impacto; antes esto se cerraba como «Sin impacto en Nova»
        kb("block", tid, "[kiro-runner] el análisis de impacto no trajo VEREDICTO (respuesta vacía o inválida): no se cierra como "
           "«Sin impacto». Reintentar cuando haya cupo de Claude.", "--kind", "needs_input")
        return
    clone = str(HOME / "repos" / "nova")
    if "MODO SOLO ANÁLISIS" in body or v.group(1) == "A":
        br = branch_of(wt)
        run(["git", "-C", clone, "worktree", "remove", "--force", wt]); run(["git", "-C", clone, "branch", "-D", br])
        lines = analysis.strip().splitlines()
        kb("complete", tid, "--result", f"Sin impacto en Nova. {lines[1][:200] if len(lines) > 1 else ''}" if v.group(1) == "A"
           else f"Solo análisis. Veredicto {v.group(1)}:\n{analysis[:1500]}")
        return
    notify(f"**{label(t['title'])}** · {'ROMPE' if v.group(1) == 'B' else 'DESACTUALIZA'} a Nova. Kiro prepara el ajuste.")
    # 21-oct (auditoría de Horacio): los ajustes de Nova agregaban cosas que el origen no traía (nova#766, #791) y los de
    # veredicto B salían sin fail-to-pass (nova#725: 2 tests de regex sobre el prompt). Alcance estricto, el diff de origen a
    # mano para el revisor, y f2p cuando el veredicto dice que el cambio rompe a Nova.
    spec = f"""Actualiza Nova por un cambio mergeado en otro repo ({origin.group(1) if origin else 'ver diff'}).
Diff de origen (léelo; el revisor también): {diff_f}
Análisis (veredicto {v.group(1)}):
{analysis[-6000:]}
ALCANCE ESTRICTO: solo lo que cambia el diff de origen, nada más.
- Cada afirmación nueva en una nota de resultado, en una descripción de tool, en el corpus o (solo si corrige algo falso) en el prompt de Nova cita el archivo:línea del origen en origin/main que la justifica.
- Si lo nuevo está detrás de un flag, una beta o un plan, dilo así (a quién le aplica), no lo presentes como disponible para todos.
- No agregues tools, capacidades ni textos que el origen no trae.
- Si Nova ya estaba al día y no hace falta cambiar código ni conocimiento, no inventes un cambio: dilo en tu resumen.
Implementa el ajuste mínimo con tests{' que FALLEN sin el ajuste (el veredicto dice que rompe a Nova: se comprueba con fail-to-pass)' if v.group(1) == 'B' else ''}. Verificación: `~/pipeline/gates.sh "$PWD" origin/main`."""
    implement_flow(t, spec, push=True, base="origin/main", closes=f"Origen: {origin.group(1)}" if origin else "",
                   f2p=v.group(1) == "B")


# ---------------------------------------------------------------- pedidos de #pedidos-fischer (09-oct)
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("fischer_discord", Path(__file__).with_name("fischer_discord.py"))
fd = _ilu.module_from_spec(_spec); _spec.loader.exec_module(fd)

PEDIDO_REPOS = {  # repo -> (clon, carpeta de worktrees | None si es checkout compartido). 17-nov: si el repo está cortado, pedido_flow lo escala a una persona
    "nova": (HOME / "repos" / "nova", HOME / "repos" / "nova-wt"),
    "super-agents": (FC / "super-agents", HOME / "repos" / "sa-wt"),
    "conversations": (FC / "conversations", None),
    "accounts": (FC / "accounts", None),
    "communities": (FC / "communities", None),
    "frontend-library": (HOME / "repos" / "frontend-library", HOME / "repos" / "fl-wt"),
}
PEDIDO_MAX_LINEAS, PEDIDO_MAX_ARCHIVOS = 200, 10

TRIAJE_PROMPT = """Eres el triaje de pedidos de cambios de Funnelchat. Una persona del equipo (no programadora) pidió un
cambio por Discord. Las copias de solo lectura de los repos están en el directorio actual: {repos}.
Busca DÓNDE está lo que pide (grep del texto exacto que quiere cambiar, archivos de i18n, prompts, plantillas).
Antes, refresca las copias: `git -C <repo> fetch -q origin` y busca contra la rama principal (`git -C <repo> grep -n "<frase>"
origin/main`; en frontend-library es origin/production).
ADJUNTOS: si el pedido trae adjuntos (capturas, PDF, markdown, texto), ábrelos con la herramienta Read ANTES de buscar: lo que
hay que cambiar es exactamente lo que se ve o se describe ahí. Si un documento pide muchos cambios, cuenta el total para decidir
si es chico; si es grande pero legítimo, "escalar". Busca frases LITERALES de la captura en TODOS los repos (incluido frontend-library, que tiene los textos
compartidos de los fronts). Solo decide "hacer" si encontraste ese texto exacto. Nunca cambies un texto parecido.
SI DUDAS: si no encuentras el texto con certeza, o aparece en varios lugares y no sabes cuál es el que ve la persona, decide
"preguntar" y pídele el link (la URL completa del navegador) de la pantalla donde lo ve y, si no mandó, una captura.
Si el cambio es en frontend-library, el plan avisa que después hay que publicar una versión nueva y actualizarla en las apps
(eso lo hace una persona).

PEDIDO:
{pedido}

Decide:
- "hacer": se entiende qué cambiar y es CHICO (unos pocos archivos, menos de {lineas} líneas) y de bajo riesgo
  (textos, traducciones, copys, prompts, descripciones, estilos, un valor de configuración no sensible).
- "preguntar": falta un dato para hacerlo bien (qué texto exacto, en qué pantalla, en qué idioma...). Pregunta UNA cosa concreta.
- "escalar": es un cambio legítimo y claro, pero GRANDE para un pedido (muchos textos, varios repos o apps, o toca algo que
  necesita revisión: una migración, el backoffice entero). Pasa al flujo de REQ: el Product Owner arma la especificación y
  Juan la aprueba. En "mensaje" dile a la persona, en simple, que es grande y que lo pasaste a ese flujo.
- "rechazar": no es un cambio de código (configuración, soporte, dato de un cliente), o toca lógica de negocio, cobros,
  permisos o seguridad y necesita una decisión de producto. Explica por qué en una frase simple y que se lo pida a Juan.
Si el mismo texto aparece en varios idiomas o archivos, el plan los incluye todos.

Responde SOLO un JSON en una línea:
{{"decision":"hacer|preguntar|escalar|rechazar","repo":"nova|conversations|accounts|communities|super-agents|frontend-library|null",
"archivos":["ruta/relativa"],"plan":"qué cambiar exactamente (texto viejo -> texto nuevo)","titulo":"resumen corto",
"mensaje":"lo que se le dice a la persona: la pregunta, el motivo del rechazo o qué se va a hacer, en español simple"}}"""


def escalar_a_po(n, p, d, body):
    """Pedido grande -> feature-spec del PO (misma maquinaria que el roadmap): Juan la aprueba en #specs-fischer."""
    key = f"pedido:{n}"
    quien = (fd.leer().get("users") or {}).get(p.get("user"), "el equipo")
    adj = "".join(f"- {a}\n" for a in p.get("adjuntos") or [] if not str(a).startswith("("))
    texto = (f"Pedido {n} de {quien} por Discord (#pedidos-fischer), escalado por el triaje porque es grande.\n"
             f"Lo que pide (textual):\n{p.get('text', '')}\n\n"
             + (f"ADJUNTOS (ábrelos con Read: traen el detalle de lo que pide):\n{adj}\n" if adj else "")
             + f"Lo que vio el triaje: {d.get('plan') or d.get('mensaje') or '-'}\n")
    fd.actualizar_spec(key, status="po", tipo="feature", title=f"[pedido-{n}] {(d.get('titulo') or p.get('text', ''))[:90]}",
                       body=texto, url=f"Discord, hilo del pedido {n}", repo="varios", n=f"p{n}", at=int(time.time()), notas=[])
    rc, o = run(["hermes", "kanban", "create", f"[spec pedido-{n}] {(d.get('titulo') or 'pedido escalado')[:80]}", "--assignee",
                 "kiro-coder", "--workspace", f"dir:{HOME / 'repos' / 'ro'}", "--body-file", "-", "--idempotency-key",
                 f"spec-pedido-{n}", "--max-runtime", "3h", "--json"], inp=f"MODO SPEC\nSPEC: {key}\n")
    try:
        j = json.loads(o[o.find("{"):])
        fd.actualizar_spec(key, card=j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id"))
    except Exception:
        pass


def _pedido_n(title):
    m = re.match(r"^\[pedido-(\d+)\]", title)
    return m.group(1) if m else None


def release_flow(t, n, p):
    """Pedido aprobado y mergeado -> release y deploy a producción (todo con el ✅ de Juan)."""
    import release_prod as rp
    body = t.get("body") or ""
    rm, prm, tm = (re.search(rf"^{x}: (\S+)$", body, re.M) for x in ("REPO", "PR", "TAREA"))
    tarea = tm.group(1) if tm else None
    if rm:   # una tarea de un REQ escalado: su propio repo y PR (el pedido puede tener varias)
        p = {**p, "repo": rm.group(1), "repo_full": f"Funnelchat20/{rm.group(1)}", "pr": prm.group(1) if prm else p.get("pr")}
    tid, hilo, repo = t["id"], p.get("thread"), p.get("repo")
    titulo = f"pedido {n}: " + re.sub(r"\s+", " ", p.get("text", ""))[:70]
    lineas, ok = [], True
    try:
        if repo == "frontend-library":
            ver = p.get("lib_version")   # reintento: la librería ya salió, no se publica otra versión
            if not ver:
                ver = rp.release_libreria(titulo, publish)
                fd.actualizar(n, lib_version=ver)
            elif not rp.esperar_npm(ver):
                raise RuntimeError(f"npm no sirve {ver}")
            traza("release", "apps", "librería publicada", version=ver)
            fd.post(hilo, f"Publiqué la versión {ver} de la librería. Ahora la subo en las apps que la usan y las despliego.")
            for app in rp.APPS:
                bien, res = rp.actualizar_libreria_en_app(app, ver, titulo, publish)
                if not bien:
                    ok = False
                    lineas.append(f"{app}: NO se actualizó ({str(res)[:200]})")
                    traza("release", "fin", "app sin actualizar", app=app, error=str(res)[:200])
                    continue
                r = rp.release_y_deploy_app(app, res, f"frontend-library {ver} ({titulo})", publish)
                ok = ok and "→ success" in r
                lineas.append(r)
                traza("release", "produccion", "desplegada" if "→ success" in r else "deploy con problemas", app=app, detalle=r[:200])
        elif repo in rp.APPS:
            rc, o = run(["gh", "pr", "view", p["pr"].rsplit("/", 1)[1], "-R", p["repo_full"], "--json", "files", "--jq", "[.files[].path]"])
            r = rp.release_y_deploy_app(repo, json.loads(o or "[]"), titulo, publish)
            ok = "→ success" in r
            lineas.append(r)
            traza("release", "produccion", "desplegada" if ok else "deploy con problemas", app=repo, detalle=r[:200])
        else:
            lineas.append(f"{repo}: se despliega solo al mergear")
    except Exception as e:
        ok = False
        lineas.append(f"error: {str(e)[:300]}")
        traza("release", "fin", "error", error=str(e)[:200])
    resumen = "\n".join(f"- {x}" for x in lineas)
    fd.post(hilo, ("Listo: quedó en producción." if ok else "La salida a producción tuvo problemas; Juan lo revisa.") + "\n" + resumen)
    st = fd.leer()
    fd.dm(st["approver"], f"**Pedido {n} · producción** {'OK' if ok else 'con problemas'}\n{resumen}")
    if tarea:
        with fd.estado() as st2:
            st2["pedidos"][n].setdefault("tareas_req", {})[tarea] = "en_produccion" if ok else "trabada"
    else:
        fd.actualizar(n, status="en_produccion" if ok else "trabado", deploy_avisado=True, release=lineas)
    if ok:
        kb("complete", tid, "--result", f"Pedido {n} en producción:\n{resumen}")
    else:
        kb("block", tid, f"[kiro-runner] salida a producción con problemas:\n{resumen}", "--kind", "needs_input")


def pedido_flow(t):
    tid, title, body = t["id"], t["title"], t.get("body") or ""
    n = _pedido_n(title)
    st = fd.leer()
    p = st.get("pedidos", {}).get(n, {})
    thread = p.get("thread")
    if "MODO PEDIDO-RELEASE" in body:
        release_flow(t, n, p)
        return
    if "MODO PEDIDO-TRIAJE" in body:
        d, raw = agente_json(lambda p: analista(str(HOME / "repos" / "ro"), p),
                             TRIAJE_PROMPT.format(repos=", ".join(sorted(RO_SRC)), pedido=body, lineas=PEDIDO_MAX_LINEAS),
                             ("decision",),
                             lambda d: "" if d.get("decision") in ("hacer", "preguntar", "escalar", "rechazar") and
                             (d["decision"] != "hacer" or d.get("repo") in PEDIDO_REPOS)
                             else f"decision debe ser hacer|preguntar|escalar|rechazar y, con hacer, repo uno de {sorted(PEDIDO_REPOS)}")
        if d is None:
            kb("block", tid, f"[kiro-runner] el triaje no devolvió una decisión válida (2 intentos): {raw[-400:]}", "--kind", "needs_input")
            return
        dec = d["decision"]
        if dec == "escalar":
            escalar_a_po(n, p, d, body)
            fd.post(thread, (d.get("mensaje") or "Es un cambio grande para hacerlo por acá.") +
                    "\nLo pasé al flujo de REQ: armo la especificación y Juan la aprueba; te cuento acá cómo sigue.")
            fd.actualizar(n, status="escalado", spec=f"pedido:{n}")
            traza("triaje", "po", "escalado", pedido=n)
            kb("complete", tid, "--result", f"Pedido {n}: escalado al PO (spec pedido:{n}). {d.get('mensaje', '')[:300]}")
            return
        if dec != "hacer":
            fd.post(thread, d.get("mensaje") or ("¿Me das más detalle?" if dec == "preguntar" else "Esto no lo puedo hacer yo; pídeselo a Juan."))
            fd.actualizar(n, status="aclarar" if dec == "preguntar" else "rechazado")
            kb("complete", tid, "--result", f"Pedido {n}: {dec}. {d.get('mensaje', '')[:300]}")
            return
        repo = d["repo"]
        if cortada(repo):
            # 17-nov (plan v3 §4.6): PEDIDO_REPOS son clones viejos; una app cortada se trabaja en el monorepo y los pedidos
            # en apps del monorepo llegan en la etapa 4. Mientras tanto lo decide una persona (sin tarjeta ni worktree).
            approver = fd.leer().get("approver")
            fd.post(thread, f"Este cambio es en {repo}, que ya se trabaja en el monorepo: los pedidos en apps del monorepo todavía "
                    f"no los hago yo (llegan en la etapa 4). Lo dejo para una persona. Lo que vi: {d.get('plan', '')[:400]}",
                    mention=approver)
            fd.actualizar(n, status="persona", motivo="pedidos en apps del monorepo: etapa 4", repo=repo)
            traza("triaje", "persona", "monorepo: etapa 4", pedido=n, repo=repo)
            kb("complete", tid, "--result", f"Pedido {n}: {repo} está en el monorepo (pedidos en apps del monorepo: etapa 4). "
               f"Escalado a una persona. Plan del triaje: {d.get('plan', '')[:300]}")
            return
        clon, wts = PEDIDO_REPOS[repo]
        branch = f"agent/pedido-{n}"
        spec = (f"MODO PEDIDO (cambio chico pedido por el equipo; lo aprueba Juan antes de mergear)\n"
                f"Repo: {repo} (Funnelchat20/{repo}). Pedido {n}:\n{body.split(chr(10), 2)[-1].strip()}\n\n"
                f"Plan del triaje: {d.get('plan', '')}\nArchivos: {', '.join(d.get('archivos') or [])}\n"
                + "".join(f"Adjunto del pedido (ábrelo con Read): {c}\n" for c in p.get("adjuntos") or [] if not c.startswith("(")) + "\n" +
                "Reglas: haz SOLO lo pedido, con el cambio mínimo. No cambies lógica, nombres, tipos ni contratos salvo "
                "que el pedido lo exija. Si el texto aparece en varios idiomas o archivos, cámbialo en todos. Si hay "
                "tests que fijan el texto viejo, actualízalos. Deja el commit hecho en la rama actual.\n")
        if wts is None:
            ws = clon
            spec = f"PREPARAR: shared {repo} {branch}\n" + spec + "Verificación: `~/pipeline/gates.sh " + str(clon) + " __BASE__`\n"
        else:
            git(clon, "fetch", "-q", "origin")
            ws = wts / f"pedido-{n}"
            if not ws.exists():
                rc, o = git(clon, "worktree", "add", "-q", "-B", branch, str(ws), rama_base(clon))
                if rc != 0:
                    kb("block", tid, f"[kiro-runner] no pude crear el worktree: {o[-300:]}", "--kind", "transient")
                    return
            spec += f"Verificación: `~/pipeline/gates.sh {ws} {rama_base(clon)}`\n"
        rc, o = run(["hermes", "kanban", "create", f"[pedido-{n}] {(d.get('titulo') or title)[:90]}", "--assignee", "kiro-coder",
                     "--workspace", f"dir:{ws}", "--body-file", "-", "--idempotency-key", f"pedido-{n}-impl-{int(time.time())}",
                     "--max-runtime", "3h", "--json"], inp=spec)
        try:
            j = json.loads(o[o.find("{"):]); impl = j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
        except Exception:
            impl = None
        fd.actualizar(n, status="implementando", card=impl, repo=repo, repo_full=f"Funnelchat20/{repo}", branch=branch)
        fd.post(thread, (d.get("mensaje") or "Lo hago.") + "\nCuando esté listo te muestro el antes y el después, y Juan lo aprueba.")
        kb("complete", tid, "--result", f"Pedido {n}: a implementar en {repo} (tarjeta {impl}). Plan: {d.get('plan', '')[:300]}")
        return

    # implementación
    prep = re.search(r"^PREPARAR: shared (\S+) (\S+)$", body, re.M)
    if prep:
        base = prepare_shared(t, prep.group(1), prep.group(2))
        body = body.replace("__BASE__", base)
    else:
        base = (re.search(r"gates\.sh \S+ (\S+)`", body) or [None, "origin/main"])[1]
    implement_flow(t, body, push=True, base=base, closes="", full=True, f2p=False, force_push=True)
    _, out = run(["hermes", "kanban", "show", tid, "--json"])
    try:
        d = json.loads(out)
        fin, comentarios = d.get("task", {}), [c.get("body", "") for c in d.get("comments") or []]
    except Exception:
        return
    if fin.get("status") != "done":
        return  # bloqueada: pedidos-watch lo cuenta en el hilo
    wt = t["workspace_path"]
    pr = (re.search(r"https://github\.com/\S+/pull/\d+", fin.get("result") or "") or [None])[0]
    names = git(wt, "diff", "--name-only", f"{base_efectiva(wt, base)}...HEAD")[1].split()
    num = git(wt, "diff", "--numstat", f"{base_efectiva(wt, base)}...HEAD")[1].splitlines()
    lineas = sum(int(a) + int(b) for a, b, _ in (l.split("\t") for l in num if l.count("\t") == 2) if a.isdigit() and b.isdigit())
    sens = [f for f in names if AUTOMERGE_SENSIBLE.search(f)]
    revisiones = [c for c in comentarios if "revisión de Kiro" in c]
    importante = bool(revisiones) and tiene_importantes(revisiones[-1])
    sha = git(wt, "rev-parse", "HEAD")[1].strip()
    st = fd.leer()
    approver = st.get("approver")
    if not pr or sens or lineas > PEDIDO_MAX_LINEAS or len(names) > PEDIDO_MAX_ARCHIVOS or importante:
        motivo = ("no se pudo abrir el PR" if not pr else f"toca archivos sensibles ({', '.join(sens[:3])})" if sens
                  else f"quedó grande ({lineas} líneas en {len(names)} archivos)" if lineas > PEDIDO_MAX_LINEAS or len(names) > PEDIDO_MAX_ARCHIVOS
                  else "el revisor marcó un riesgo importante")
        fd.post(thread, f"Lo implementé, pero {motivo}: lo dejo para que Juan lo revise a mano. {pr or ''}", mention=approver)
        fd.actualizar(n, status="grande", pr=pr, sha=sha)
        return
    # antes / después: las líneas cambiadas, sin ruido
    dif = git(wt, "diff", "-U0", f"{base_efectiva(wt, base)}...HEAD")[1]
    pares = [l for l in dif.splitlines() if (l.startswith("-") or l.startswith("+")) and not l.startswith(("---", "+++"))]
    muestra = "\n".join(x[:180] for x in pares[:16]) + ("\n…" if len(pares) > 16 else "")
    resumen = (re.search(r"De qué trata:\s*(.+)", fin.get("result") or "") or [None, ""])[1]
    msg = fd.post(thread, f"Listo el pedido {n}. {resumen}\n```diff\n{muestra}\n```\nPR: {pr} · {len(names)} archivo(s), "
                          f"{lineas} líneas, gates y revisión OK.\n<@{approver}> reacciona ✅ para mergear y desplegar, o ❌ para descartar.",
                  mention=approver)
    fd.actualizar(n, status="aprobar", pr=pr, sha=sha, approval_msg=msg.get("id") if msg else None)
    try:  # el mensaje mismo trae las dos reacciones para que sea un clic
        fd.api("PUT", f"/channels/{thread}/messages/{msg['id']}/reactions/%E2%9C%85/@me")
        fd.api("PUT", f"/channels/{thread}/messages/{msg['id']}/reactions/%E2%9D%8C/@me")
    except Exception:
        pass


def issue_snapshot(title):
    """Título, cuerpo y comentarios actuales de la issue ('[repo#N] ...'); None si no aplica o falla."""
    m = re.match(r"^\[(?:verificar\] \[)?([\w-]+)#(\d+)\]", title)
    if not m:
        return None
    rc, out = run(["gh", "issue", "view", m.group(2), "-R", f"Funnelchat20/{m.group(1)}", "--json", "title,body,comments"])
    try:
        d = json.loads(out) if rc == 0 else None
    except Exception:
        return None
    return d and {"title": d.get("title") or "", "body": d.get("body") or "",
                  "comments": [{"by": (c.get("author") or {}).get("login"), "body": c.get("body") or ""} for c in d.get("comments") or []]}


def issue_changed(prev, cur):
    """Texto con lo que cambió entre dos fotos de la issue; None si nada."""
    if not prev or not cur:
        return None
    txt = ""
    if cur["title"] != prev["title"]:
        txt += f"TÍTULO NUEVO: {cur['title']}\n"
    if cur["body"] != prev["body"]:
        txt += f"CUERPO ACTUAL (se editó):\n{cur['body'][:4000]}\n"
    for c in cur["comments"][len(prev["comments"]):][-5:]:
        txt += f"\nCOMENTARIO NUEVO de @{c['by']}:\n{c['body'][:1500]}\n"
    return txt or None


# ---------------------------------------------------------------- cierre, origen y decisión (21-oct, auditoría de Horacio)
# 21-oct (auditoría de Horacio): el «Closes #N» fijo cerraba issues que el PR solo avanzaba. conversations#2419 arregló D2 y
# cerró #2066 con sus 27 casillas sin marcar; accounts#1161 alineó un fixture y cerró #1111, que además pedía un dato en
# producción (handoff); communities#1710 cerró #1626 sin la verificación que la issue pedía «antes de dar por cerrado».
# Con «Refs #N» la issue queda abierta y la cierra una persona. github-watch no la vuelve a tomar: su clave ya está en
# state["issues"] desde que se creó la tarjeta.
CASILLA_RE = re.compile(r"^\s*[-*]\s+\[ \]", re.M)
DEFECTO_RE = re.compile(r"\bD(\d{1,3})\b")
VERIFICAR_CIERRE_RE = re.compile(r"(?i)verificar\s+antes\s+de\s+(dar\s+por\s+)?cerra")
VERIF_PROD_RE = re.compile(r"(?ims)^\s*#{1,4}\s*\**\s*verificaci[oó]n en producci[oó]n\b[^\n]*\n(.*?)(?=^\s*#{1,4}\s|\Z)")
SECCIONES_ANALISIS = ("Causa", "Mapa de consumidores", "Escenarios", "Estrategia", "Tests", "Handoff")
NINGUNO_RE = re.compile(r"(?i)^[\s\-*•>(_`]*(ningun[oa]?|nada|no aplica|n/?a|no hay|sin handoff)\b")
HANDOFF_PROD_RE = re.compile(r"(?i)\b(en|de|a) (producci[oó]n|prod)\b|despu[eé]s del deploy|al desplegar")
HANDOFF_ACCION_RE = re.compile(r"(?i)\b(cambiar|correr|ejecutar|corregir|reparar|aplicar|backfill|sembrar|actualizar|borrar|"
                               r"limpiar|migrar)\b")
HANDOFF_NO_RE = re.compile(r"(?i)no hace falta|no (se )?requiere|no necesita|se corrigen? sol[oa]s?")


def seccion_analisis(doc, num, nombre):
    """Texto de la sección «<num>. <nombre>» del documento del analista ('' si no está). Acepta '## 6. Handoff…',
    '**6. Handoff…**' y '6. Handoff para una persona: texto' en la misma línea; termina en la sección siguiente del
    ANALISIS_PROMPT o en las correcciones del revisor."""
    cab = re.compile(rf"^[#*\s]*{num}[.)]\s*\**\s*{re.escape(nombre)}", re.I)
    otra = re.compile(r"^[#*\s]*[1-9][.)]\s*\**\s*(" + "|".join(map(re.escape, SECCIONES_ANALISIS)) + r")|^CORRECCIONES DEL REVISOR", re.I)
    lineas, dentro, sale = (doc or "").splitlines(), False, []
    for l in lineas:
        if not dentro:
            m = cab.match(l)
            if m:
                dentro, resto = True, l[m.end():]
                sep = re.search(r"[:—]", resto)
                sale.append(resto[sep.end():].strip(" *") if sep else "")
            continue
        if otra.match(l):
            break
        sale.append(l)
    return "\n".join(sale).strip()


def _handoff_vacio(txt):
    """'Ninguno', 'Nada: todo se resuelve en el diff', 'No aplica'… cuentan como sin handoff. Si empieza así pero sigue
    largo y nombra producción, otro repo o una decisión, se toma como handoff (mejor un Refs de más que un cierre falso)."""
    t = (txt or "").strip()
    if not t:
        return True
    if NINGUNO_RE.match(t):
        return len(t) < 120 or not re.search(r"(?i)producci|deploy|despleg|otro repo|decisi|comando|migraci|manual|juan", t)
    return False


def ref_cierre(repo, n):
    """17-nov (plan v3 §2.1): «#N» si la issue es del monorepo o de un repo no cortado; «Funnelchat20/<repo>#N» si el repo de
    la issue está cortado (el PR va al monorepo y tiene que nombrar el repo viejo para cerrarla)."""
    try:
        if am:
            return am.ref_cierre(repo, repo, n)
    except Exception:
        pass
    return f"Funnelchat20/{repo}#{n}" if repo != "Funnelchat" and cortada(repo) else f"#{n}"


def palabra_cierre(repo, n, spec="", analisis="", cuerpo=None):
    """'Closes #N', o 'Refs #N' con el motivo cuando este PR no alcanza para dar por cumplida la issue: más de una casilla
    '- [ ]' o varios defectos numerados (D1, D2…), la issue pide «verificar antes de cerrar», hay una sección
    «Verificación en producción» que no es «ninguna», o el análisis deja un handoff para una persona."""
    if cuerpo is None:
        rc, out = run(["gh", "issue", "view", str(n), "-R", f"Funnelchat20/{repo}", "--json", "body", "--jq", ".body"])
        cuerpo = out if rc == 0 else ""
    motivos = []
    casillas = len(CASILLA_RE.findall(cuerpo or ""))
    if casillas > 1:
        motivos.append(f"la issue tiene {casillas} casillas sin marcar")
    defectos = sorted(set(DEFECTO_RE.findall(cuerpo or "")), key=int)
    if len(defectos) > 1:
        motivos.append(f"la issue enumera {len(defectos)} defectos (D{defectos[0]} a D{defectos[-1]})")
    if VERIFICAR_CIERRE_RE.search(cuerpo or ""):
        motivos.append("la issue pide verificar antes de darla por cerrada")
    for m in VERIF_PROD_RE.finditer((cuerpo or "") + "\n" + (spec or "")):
        v = m.group(1).strip()
        if v and not NINGUNO_RE.match(v):
            motivos.append("tiene una sección de verificación en producción")
            break
    # 21-oct (revisión de g2): solo cuenta el handoff que deja una ACCIÓN pendiente en producción (cambiar un dato, correr
    # un comando, backfill: accounts#1111). Con «cualquier handoff no vacío» salía Refs en 44 de 46 análisis reales: el
    # analista casi siempre deja notas («Retoma #2000 de @jerry», QA manual opcional, decisiones ya tomadas) y ninguna
    # issue se habría cerrado sola al mergear.
    handoff = seccion_analisis(analisis, 6, "Handoff")
    pend = [l.strip(" -*") for l in handoff.splitlines() if HANDOFF_PROD_RE.search(l) and HANDOFF_ACCION_RE.search(l)
            and not HANDOFF_NO_RE.search(l)] if not _handoff_vacio(handoff) else []
    if pend:
        motivos.append("el análisis deja un handoff en producción para una persona: " + pend[0][:160])
    ref = ref_cierre(repo, n)   # 17-nov (plan v3 §4.6, N5): el PR de una regla cortada va al monorepo
    if not motivos:
        return f"Closes {ref}"
    return (f"Refs {ref}\n\n_Este PR no cierra la issue al mergear: {'; '.join(motivos)}. "
            "La cierra una persona cuando lo que falta esté hecho o verificado._")


def origen_defecto(spec, title):
    """Sección «Origen del defecto» del body: la causa raíz del análisis (o el PR de origen en [impacto …])."""
    if title.startswith("[impacto"):
        m = re.search(r"https://github\.com/\S+/pull/\d+", spec or "")
        return f"Cambio ya mergeado en otro repo: {m.group(0) if m else 'ver el diff de origen'}. Nova se ajusta a ese cambio."
    i = (spec or "").find("ANÁLISIS PREVIO (hecho por el analista")
    causa = seccion_analisis(spec[i:], 1, "Causa") if i >= 0 else ""
    return causa[:900] if causa else "no aplica (sin análisis previo)"


def decision_producto(title, spec, tid=""):
    """Sección «Decisión de producto» del body: la spec aprobada (specs.json), el ítem del roadmap o la issue."""
    roadmap = re.search(r"^ROADMAP: (\S+)$", spec or "", re.M)
    if roadmap:
        return f"Feature del roadmap aprobada por Juan en Discord: {roadmap.group(1)}"
    m = re.match(r"^\[([\w-]+)#(\d+)\]", title)
    if not m:
        return "no aplica"
    url = f"https://github.com/Funnelchat20/{m.group(1)}/issues/{m.group(2)}"
    try:
        s = (fd.leer("specs").get("specs") or {}).get(f"{m.group(1)}#{m.group(2)}") or {}
    except Exception:
        s = {}
    if s.get("status") == "aprobada" or "SPEC APROBADA" in (spec or ""):
        quien = "el aprobador automático" if s.get("auto_ok") else "Juan"
        cuando = time.strftime("%d-%m %H:%M UTC", time.gmtime(s["aprobada_at"])) if s.get("aprobada_at") else ""
        return (f"Spec `{m.group(1)}#{m.group(2)}` v{s.get('version') or '?'} del Product Owner, aprobada por {quien}"
                f"{' el ' + cuando if cuando else ''} en #specs-fischer · issue {url}")
    return f"Sin spec aprobada: se programó desde la issue {url}"


# 21-oct (auditoría de Horacio): conversations#2347 se programó con el MISMO título que #2348, cerrada NOT_PLANNED el 16-oct con
# la decisión de producto; el PO no la vio y el arreglo (#2411) se revirtió (lección C12). Se le muestran al PO las issues
# cerradas de título parecido, con su motivo de cierre y los últimos comentarios. Solo lectura (gh issue list/view).
def issues_parecidas(repo, titulo, n=None, minimo=0.8, maximo=3):
    import difflib
    limpio = re.sub(r"^\[[^\]]*\]\s*", "", titulo or "").strip()
    palabras = list(dict.fromkeys(w for w in re.findall(r"[\wáéíóúñü]{4,}", limpio.lower())))
    if not palabras:
        return []
    vistos, cand = set(), []
    for k in (4, 2):   # la búsqueda de GitHub es AND: con 4 palabras largas; si no hay nada, con las 2 más largas
        clave = " ".join(sorted(palabras, key=len, reverse=True)[:k])
        rc, out = run(["gh", "issue", "list", "-R", f"Funnelchat20/{repo}", "--state", "closed", "--limit", "20",
                       "--search", f"{clave} in:title", "--json", "number,title,stateReason,closedAt"], timeout=60)
        try:
            lista = json.loads(out) if rc == 0 else []
        except Exception:
            lista = []
        for i in lista:
            if i["number"] in vistos or str(i["number"]) == str(n):
                continue
            vistos.add(i["number"])
            r = difflib.SequenceMatcher(None, limpio.lower(), (i.get("title") or "").lower()).ratio()
            if r >= minimo:
                cand.append({**i, "parecido": round(r, 2)})
        if cand:
            break
    cand = sorted(cand, key=lambda i: -i["parecido"])[:maximo]
    for i in cand:
        rc, out = run(["gh", "issue", "view", str(i["number"]), "-R", f"Funnelchat20/{repo}", "--json", "comments"], timeout=60)
        try:
            cs = json.loads(out).get("comments") or [] if rc == 0 else []
        except Exception:
            cs = []
        i["comentarios"] = [f"@{(c.get('author') or {}).get('login')}: {(c.get('body') or '').strip()[:500]}" for c in cs[-3:]]
    return cand


def bloque_parecidas(cand):
    if not cand:
        return ""
    return ("\n\nISSUES PARECIDAS CERRADAS (posible decisión previa; si alguna se cerró NOT_PLANNED o ya resolvió esto, decide "
            "«duplicado» o «aclarar» citándola en evidencia, no la vuelvas a programar):\n" + "\n".join(
                f"- #{i['number']} «{i.get('title')}» · {i.get('stateReason') or '?'} el {str(i.get('closedAt'))[:10]} "
                f"(parecido {i['parecido']})" + "".join(f"\n    {c}" for c in i.get("comentarios") or [])
                for i in cand))


AUDITOR = HOME / "pipeline" / "auditor.py"
GATEKEEPER = HOME / "pipeline" / "gatekeeper.py"
GK_LOG = STATE / "gatekeeper.jsonl"   # modo sombra: decisión del gatekeeper vs lo que después hacen las personas
CHECKLIST_PROMPT = """Eres el GATEKEEPER de Funnelchat. Una persona va a revisar este cambio antes de desplegarlo. Escribe el
checklist que debe seguir: máximo 10 puntos, los más importantes primero, cada uno ejecutable por alguien que no leyó el
código (pantalla o endpoint, datos de prueba, acción) y con un resultado esperado OBSERVABLE. Incluye los riesgos que marca
la decisión y los escenarios borde de lo pedido; nada de "revisar el código".
Si la decisión trae CONSUMIDORES QUE ESCRIBEN (otros repos que llaman a una ruta cuyo contrato cambia: códigos de respuesta,
permisos, forma del cuerpo), dedica al menos un punto a cada uno: cómo se comporta ESE cliente con la respuesta nueva
(p. ej. Nova con un sub-usuario sin admin, la app móvil ya publicada) y qué hacer si se rompe.
LO PEDIDO:
{spec}
DECISIÓN DEL GATEKEEPER (nivel y reglas que dispararon):
{decision}
ARCHIVOS TOCADOS:
{stat}
Responde SOLO con un JSON: {{"checklist": [{{"paso": "...", "como_probar": "...", "esperado": "..."}}]}}"""


def gatekeeper(wt, base, tid, rnd, gates_rojo=False):
    """release-decision.json aplicando risk-policy.yml (sin LLM) con lo que dejaron el auditor y el atacante."""
    out = STATE / "gatekeeper" / f"{tid}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    args = ["python3", str(GATEKEEPER), str(wt), base, "--salida", str(out)]
    aud_f = STATE / "auditor" / f"{tid}-r{rnd}.json"
    if aud_f.exists():
        args += ["--auditor", str(aud_f)]
    atks = sorted((STATE / "atacante").glob(f"{tid}-r*.json"), key=lambda f: f.stat().st_mtime)
    if atks:
        args += ["--atacante", str(atks[-1])]
    if gates_rojo:
        args.append("--gates-rojo")
    rc, txt = run(args, timeout=300)
    return json.loads(txt[txt.find("{"):])


def checklist_humano(wt, spec, gk, base):
    def valida(d):
        cl = d.get("checklist")
        if not isinstance(cl, list) or not cl or len(cl) > 10:
            return "checklist debe ser una lista de 1 a 10 puntos"
        if any(not all(str(x.get(k) or "").strip() for k in ("paso", "como_probar", "esperado")) for x in cl):
            return "cada punto necesita paso, como_probar y esperado"
        return ""
    dec = json.dumps({k: gk.get(k) for k in ("nivel", "decision", "reglas", "bloqueos", "rutas_cambiadas")}
                     | {"consumidores_que_escriben": [f"{c['repo']}/{c['archivo']}:{c['linea']} {c['texto'][:90]}"
                                                     for c in gk.get("consumidores") or [] if c.get("escribe") and not c.get("test")][:10]},
                     ensure_ascii=False)
    d, _ = agente_json(lambda pr: revisor(wt, pr), CHECKLIST_PROMPT.format(
        spec=spec[:5000], decision=dec, stat=git(wt, "diff", "--stat", f"{base_efectiva(wt, base)}...HEAD")[1][-2500:]), ("checklist",), valida)
    return (d or {}).get("checklist") or []


def registrar_gk(**reg):
    reg["ts"] = int(time.time())
    with GK_LOG.open("a") as fh:
        fh.write(json.dumps(reg, ensure_ascii=False) + "\n")


def gk_comentario(gk):
    n = gk.get("notas_deploy") or {}
    reglas = "\n".join(f"- {r['regla']} ({r['nivel']}): {r['por']}" for r in gk.get("reglas") or []) or "- ninguna"
    cons = [c for c in gk.get("consumidores") or [] if not c.get("test")]
    cons_txt = ("\n**Clientes en otros repos que llaman a las rutas que cambian** (no están en este PR):\n"
                + "\n".join(f"- {'✍️ ' if c.get('escribe') else ''}`{c['repo']}/{c['archivo']}:{c['linea']}` — `{c['texto'][:90]}`"
                             for c in cons[:12]) + "\n") if cons else ""
    cl = "\n".join(f"{i}. **{x['paso']}** — {x['como_probar']} → _{x['esperado']}_"
                    for i, x in enumerate(gk.get("checklist_humano") or [], 1)) or "_(sin checklist)_"
    return (f"**Gatekeeper · modo sombra** — nivel **{gk['nivel']}** → decisión **{gk['decision']}**\n\n"
            f"Reglas de `risk-policy.yml` que dispararon:\n{reglas}\n{cons_txt}\n**Checklist para la persona que revisa:**\n{cl}\n\n"
            f"**Notas de deploy**\n- Migraciones: {'; '.join(n.get('migraciones') or ['-'])}\n"
            f"- Flags: {'; '.join(n.get('flags') or ['-'])}\n- Rollback: {n.get('rollback', '-')}\n"
            f"- Vigilar: {'; '.join(n.get('vigilar') or ['-'])}\n\n"
            "_Modo sombra: esta decisión no cambia nada todavía; se compara con lo que decidan las personas._")
ATACANTE_PROMPT = """Eres el ATACANTE (red team) de Funnelchat. Tu trabajo es ROMPER este cambio, no revisarlo en general.
Busca solo vulnerabilidades explotables que el diff introduce o deja expuestas en:
- aislamiento entre cuentas (datos de otro user_id/tenant/workspace, IDs adivinables),
- autorización (rutas o acciones sin chequeo de permiso o de dueño),
- inyección (SQL, comandos, rutas de archivos, prompt injection hacia herramientas de agentes),
- webhooks (sin firma, firma mal comparada, replay),
- condiciones de carrera (doble envío, doble cobro, doble consumo de cupo),
- secretos (tokens o credenciales en logs, respuestas, errores o en la serialización de jobs),
- secretos o tokens que una tool de agente (TOOL_REGISTRY de Nova, nova-mcp-tool) devuelve AL MODELO: todo lo que entra al
  contexto queda en el historial del chat y en los logs (nova#685 hacía que rotate_alert_webhook_secret devolviera el whsec_…).
  El secreto tiene que salir por un canal fuera del modelo (la pantalla, un enlace de un solo uso), nunca en la respuesta de la tool.
Nada de estilo ni de "mejoras": si no hay un ataque concreto, no lo reportes.

LO PEDIDO (contexto):
{spec}

DIFF vs base:
{diff}

Para cada hallazgo BLOQUEANTE escribe un test que lo DEMUESTRE: debe FALLAR con el código actual y pasar cuando se
corrija. Test completo y listo para guardar, en el estilo de los tests vecinos del repo (Pest/PHPUnit en back/tests para
Laravel; pytest en back/tests o nova/backend/tests para Python), recorriendo el camino real (token/cabecera reales, no
actingAs que se salta la autenticación). Ruta NUEVA (que no exista), con nombre que empiece por "Atacante" (o
"test_atacante" en Python), UNA ruta distinta por hallazgo y con SOLO el test de ese hallazgo.
Declara qué superficie revisaste y cuál no.

Responde SOLO con un JSON:
{{"revisado": ["..."], "no_revisado": ["..."],
 "hallazgos": [{{"severidad": "bloqueante|importante|menor", "categoria": "aislamiento|autorizacion|inyeccion|webhook|carrera|secretos",
   "archivo": "...", "linea": 0, "descripcion": "ataque concreto y su impacto",
   "test_ruta": "ruta del test (solo bloqueantes)", "test_codigo": "código completo (solo bloqueantes)"}}]}}"""
FALLO_REAL_RE = re.compile(r"Failed asserting|AssertionError|\bassert\b.*\n|FAILED|Tests:.*\d+ failed|\d+ failed", re.I)
ERROR_DEL_TEST_RE = re.compile(r"Failed to spawn|No such file or directory|command not found|no tests ran|errors? during collection|ERROR collecting|"
                               r"ERROR: file or directory not found|ParseError|syntax error|SyntaxError|Class \"?[\w\\]+\"? not found|ModuleNotFoundError|"
                               r"ImportError|NameError|fixture '[\w]+' not found|Call to undefined function|"
                               r"collected 0 items|No tests found|Cannot redeclare", re.I)


def _valida_atacante(d):
    if not isinstance(d.get("hallazgos"), list):
        return "hallazgos debe ser una lista"
    rutas = [str(h.get("test_ruta")) for h in d["hallazgos"] if h.get("severidad") == "bloqueante"]
    if len(rutas) != len(set(rutas)):
        return "cada hallazgo bloqueante necesita su PROPIO archivo de test (test_ruta distinta), con solo su test"
    for i, h in enumerate(d["hallazgos"]):
        if h.get("severidad") not in ("bloqueante", "importante", "menor"):
            return f"hallazgo {i}: severidad debe ser bloqueante|importante|menor"
        if h["severidad"] == "bloqueante" and not (str(h.get("test_ruta") or "").strip() and str(h.get("test_codigo") or "").strip()):
            return f"hallazgo {i}: un bloqueante necesita test_ruta y test_codigo"
    return ""


def atacante(wt, base, spec, tid, rnd):
    """attacker-findings.json: pasa el diff al atacante (modelo distinto al del programador) y CORRE el test de cada
    bloqueante en el worktree. Confirmado = el test falla por una aserción (no por un error del propio test)."""
    diff = git(wt, "diff", f"{base_efectiva(wt, base)}...HEAD")[1][:90000]
    d, raw = agente_json(lambda pr: revisor(wt, pr, ATACANTE_MODELOS), ATACANTE_PROMPT.format(spec=spec[:5000], diff=diff),
                         ("hallazgos",), _valida_atacante)
    res = {"confirmados": [], "no_confirmados": [], "revisado": [], "no_revisado": [], "resumen": "atacante sin respuesta válida"}
    if d is None:
        log(f"{tid}: atacante sin JSON válido: {raw[-200:]}")
        return res
    res["revisado"], res["no_revisado"] = d.get("revisado") or [], d.get("no_revisado") or []
    for h in d["hallazgos"]:
        if h["severidad"] != "bloqueante":
            if h["severidad"] == "importante":
                res["no_confirmados"].append(h)
            continue
        ruta = str(h["test_ruta"]).lstrip("/")
        f = Path(wt) / ruta
        if ".." in ruta or f.exists() or not re.search(r"(^|/)tests?/", ruta):
            h["verificacion"] = "ruta de test inválida o ya existente"
            res["no_confirmados"].append(h)
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        for intento in (1, 2):
            f.write_text(h["test_codigo"])
            try:
                rc, out = run([str(HOME / "pipeline" / "run-tests.sh"), str(wt), ruta], timeout=2000)
            finally:
                f.unlink(missing_ok=True)
            if intento == 2 or rc in (0, 3) or not ERROR_DEL_TEST_RE.search(out):
                break
            # El test no llegó a correr por un error propio (sintaxis, import, fixture): un intento de corregirlo
            arreglo = revisor(wt, f"""Escribiste este test para demostrar una vulnerabilidad, pero no llegó a correr por un error
del propio test. Corrígelo sin cambiar lo que comprueba. Devuelve SOLO el código completo del test, sin markdown.
HALLAZGO: {h.get('descripcion', '')[:800]}
TEST ({ruta}):
{h['test_codigo'][:6000]}
ERROR:
{out.strip()[-2500:]}""", ATACANTE_MODELOS)
            codigo = re.sub(r"^```\w*\n|\n```\s*$", "", (arreglo or "").strip())
            if not codigo.strip():
                break
            h["test_codigo"] = codigo
        h["verificacion"] = f"rc={rc}: {out.strip()[-600:]}"
        # Confirmado solo con evidencia positiva de una aserción que falla; un error del runner o del test no cuenta
        if rc not in (0, 3) and FALLO_REAL_RE.search(out) and not ERROR_DEL_TEST_RE.search(out):
            res["confirmados"].append(h)
        else:
            res["no_confirmados"].append(h)
    res["resumen"] = (f"{len(res['confirmados'])} vulnerabilidad(es) confirmada(s) con test, "
                      f"{len(res['no_confirmados'])} sin confirmar; revisó: {', '.join(map(str, res['revisado']))[:200] or '-'}")
    out_f = STATE / "atacante" / f"{tid}-r{rnd}.json"
    out_f.parent.mkdir(parents=True, exist_ok=True)
    out_f.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def auditoria(wt, base, tid, rnd):
    """auditor-verdict.json de esta ronda (lo guarda en state/auditor/ para el gatekeeper y el evaluador)."""
    out = STATE / "auditor" / f"{tid}-r{rnd}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    rc, txt = run(["python3", str(AUDITOR), str(wt), base, str(out)], timeout=300)
    try:
        return json.loads(txt[txt.find("{"):])
    except Exception:
        log(f"auditor falló ({rc}): {txt[-200:]}")
        return {"bloqueantes": [], "avisos": [], "resumen": "auditor no disponible"}


def existing_tests_touched(wt, base):
    """Tests que ya existían en la base y el diff les borra líneas (posible 'arreglo' del test en vez del código)."""
    out = git(wt, "diff", "--numstat", "--diff-filter=M", f"{base_efectiva(wt, base)}...HEAD")[1]
    return [f for a, d, f in (l.split("\t") for l in out.splitlines() if l.count("\t") == 2)
            if d not in ("0", "-") and re.search(r"(^|/)tests?/|Test\.php$|test_[^/]*\.py$|\.test\.[jt]sx?$", f)]


_LOGIN = []


def mi_login():
    if not _LOGIN:
        _LOGIN.append(run(["gh", "api", "user", "--jq", ".login"])[1].strip())
    return _LOGIN[0]


# 17-nov (Juan: «que todo salga desde Jerry y no con mi cuenta»): Jerry 2.0 publica con jerry-funnelchat. Hasta hoy publicaba
# con la cuenta de Juan, así que sus PRs y comentarios viejos son de juanmanuelcanchala-ai; y jerry-funnelchat la usa también
# Jerry 1.0 (issues de soporte). Un PR es de Jerry 2.0 si lo abrió una de estas cuentas (o la que gh tiene hoy) en una rama
# agent/* o hermes/* (B79): los de Juan en otras ramas son de una persona y no se pisan, y los de Jerry 1.0 (fix/*, feat/*…)
# siguen siendo de Jerry 1.0. github-watch, scorecard y el puente tienen su copia de la regla; merge-auto usa esta (kr).
JERRY_LOGINS = frozenset({"jerry-funnelchat", "juanmanuelcanchala-ai"})   # la segunda, histórica (hasta el 17-nov)
RAMAS_JERRY = ("agent/", "hermes/")


def logins_jerry():
    """JERRY_LOGINS más la cuenta con la que gh publica hoy (si mañana se cambia de cuenta, sus PRs siguen siendo propios)."""
    yo = (mi_login() or "").strip().lower()
    return JERRY_LOGINS | {yo} if yo else JERRY_LOGINS


def pr_de_jerry(p, logins=None):
    """True si el PR (dict de gh con author y headRefName) es de Jerry 2.0: cuenta del pipeline Y rama agent/* o hermes/*."""
    login = str((p.get("author") or {}).get("login") or "").lower()
    return bool(login) and login in (logins or logins_jerry()) and str(p.get("headRefName") or "").startswith(RAMAS_JERRY)


def _repo_ref(x, viejo):
    """17-nov (C7): repo (en minúsculas) de una closingIssuesReference: repository.name o, si no viene, el de su url. Sin
    ninguno de los dos, solo se da por del mismo repo en el monorepo (una referencia «#N» de un PR del monorepo)."""
    r = str((x.get("repository") or {}).get("name") or "")
    if not r:
        m = re.search(r"github\.com/[^/]+/([^/]+)/issues/\d+", str(x.get("url") or ""))
        r = m.group(1) if m else ("Funnelchat" if viejo == "Funnelchat" else "")
    return r.lower()


def issue_obsolete(title):
    """'[repo#N] ...' -> motivo si la issue ya no hay que hacerla (cerrada, o con PR abierto o mergeado de otra
    persona). Evita trabajo duplicado con el equipo (y con otros Hermes)."""
    m = re.match(r"^\[(?:verificar\] \[)?([\w-]+)#(\d+)\]", title)
    if not m:
        return None
    repo, n = f"Funnelchat20/{m.group(1)}", m.group(2)
    rc, out = run(["gh", "issue", "view", n, "-R", repo, "--json", "state", "--jq", ".state"])
    if rc == 0 and out.strip() == "CLOSED":
        return f"la issue #{n} ya está cerrada"
    # 17-nov (plan v3 §2.4, C7): la issue de una regla cortada (fuente 1) la cierran PRs del MONOREPO de su app
    # («Closes Funnelchat20/<repo>#N»); «#N» suelto allí es otra issue. Las del monorepo (fuente 2) se buscan allí mismo.
    viejo = m.group(1)
    mono = viejo != "Funnelchat" and cortada(viejo)
    filtro = ["--label", f"app:{app_de(viejo)}"] if mono else []
    rc, out = run(["gh", "pr", "list", "-R", MONO if mono else repo, "--state", "all", "--search", f"{n} in:title,body",
                   "--limit", "20", *filtro,
                   "--json", "number,state,author,title,body,headRefName,closingIssuesReferences,updatedAt"])
    try:
        prs = json.loads(out) if rc == 0 else []
    except Exception:
        prs = []
    for p in prs:
        refs = {x["number"] for x in p.get("closingIssuesReferences") or []}
        text = f"{p.get('title') or ''} {p.get('body') or ''}"
        # Solo cuenta un PR que CIERRA la issue (o lo dice con Closes/Fixes/Resolves #N, o la rama es issue-N):
        # un PR que solo la menciona (p.ej. #539 de Notion Sync) no la resuelve (falsos positivos #284/#296/#330).
        if mono or viejo == "Funnelchat":   # 17-nov (C7): en el monorepo, solo las referencias a la issue de ESE repo
            refs = {x.get("number") for x in p.get("closingIssuesReferences") or [] if _repo_ref(x, viejo) == viejo.lower()}
        if mono:
            cierra = int(n) in refs or re.search(rf"(?i)\b(clos|fix|resolv)\w*:?\s+Funnelchat20/{re.escape(viejo)}#{n}\b", text)
        else:
            cierra = int(n) in refs or re.search(rf"(?i)\b(clos|fix|resolv)\w*:?\s+#{n}\b", text) \
                or re.search(rf"(^|[/-])(issue|fix|feat)-{n}\b", p.get("headRefName") or "")
        if pr_de_jerry(p):
            continue  # el PR en borrador de Fischer para esta misma issue (17-nov: por cuenta Y rama, B79; antes solo por cuenta)
        if cierra and p.get("state") == "OPEN":
            # 18-oct (Juan): los PR de Jerry (agente automático) o sin movimiento se RETOMAN, no frenan la issue.
            # 29-oct (B48): Juan bajó el plazo de 1 semana a 1 día; github-watch (RETOMAR_QUIETO_H) ya lo tenía y aquí seguía en
            # 7 días, así que el PO descartaba con «ya la trabaja el PR #N de X» las issues que github-watch acababa de retomar.
            autor = (p.get("author") or {}).get("login")
            try:
                from datetime import datetime
                quieto_h = (time.time() - datetime.fromisoformat(str(p.get("updatedAt")).replace("Z", "+00:00")).timestamp()) / 3600
            except Exception:
                quieto_h = 0
            if autor in ("jerry-funnelchat",) or quieto_h > 24:
                continue
        # 21-oct: un PR MERGEADO que «cierra» la issue no la vuelve obsoleta si la issue sigue ABIERTA: o el arreglo cubrió una
        # parte, o volvió a pasar y la reabrieron. communities#246 (#1258) y accounts#781 (#855) se descartaron así dos veces.
        if cierra and p.get("state") == "OPEN":
            return f"ya la trabaja el PR #{p['number']} de {p['author']['login']} ({p['state'].lower()})"
    return None


ANALISIS_PROMPT = """Eres el ANALISTA (fase previa a programar; NO escribas el fix). Repo en el directorio actual.
Copias de solo lectura de otros servicios en ~/repos/ro/<repo>.
ISSUE Y CRITERIOS:
{spec}

Entrega SOLO un documento markdown breve con estas secciones:
1. Causa raíz y REPO DE ORIGEN (archivo:línea; no el síntoma; en qué repo nace el defecto y, si puedes, el commit que lo
   introdujo). Si el defecto NACE EN OTRO REPO (este repo solo consume un dato o un evento que llega mal), la PRIMERA línea de
   tu respuesta es exactamente "ORIGEN-EN-OTRO-REPO: <repo> <archivo:línea>" (p. ej. "ORIGEN-EN-OTRO-REPO: wapi
   app/Jobs/X.php:120") y no propongas un parche en este repo que tape el síntoma: el arreglo va en el repo de origen.
2. Mapa de consumidores: todo lo que produce o lee lo que vas a cambiar (otros callers, rutas, jobs, frontends, otros servicios) con archivo:línea.
3. Escenarios y bordes: tabla (escenario / comportamiento esperado / cómo se prueba), incluidos datos heredados, estados previos, tenants ajenos, valores vacíos/nulos y parámetros con valor por defecto.
4. Estrategia mínima: archivos a tocar y por qué; qué NO tocar (fuera de alcance).
5. Tests necesarios: cada uno debe FALLAR sin el fix; por qué ruta real entra.
6. Handoff para una persona: lo que no se resuelve en código (producción, otros repos, decisiones de producto).
Si el issue trae SPEC APROBADA (Product Owner + Juan), sus criterios de aceptación son el alcance acordado: cúbrelos todos
y no agregues alcance fuera de ellos.
Sé concreto y corto (máx. ~60 líneas)."""


# 17-nov (plan v3 §4.6, N8): PO_PROMPT y FEATURE_PROMPT dicen cómo leer origin/main desde la carpeta de una app del monorepo.
PO_PROMPT = """Eres el PRODUCT OWNER de Funnelchat (fase previa a programar; NO escribas código). Directorio actual:
copias de solo lectura de los repos (~/repos/ro/<repo>); el repo del issue es {repo}. La copia local puede estar atrasada:
compara siempre contra origin/main (`git log origin/main`, `git show origin/main:<ruta>`, `git grep <x> origin/main`).
En el monorepo (~/repos/ro/Funnelchat), desde la carpeta de la app: `git show origin/main:./<ruta>` y `git grep <x> origin/main -- .`.
Tu trabajo: decidir si este issue está listo para que un agente lo programe y, si lo está, convertirlo en una SPEC verificable.
Los issues suelen nacer con una hipótesis equivocada: el título es una hipótesis; pesan más los comentarios recientes y el código.
Si el issue trae capturas o links a imágenes y hay copias locales listadas como "Captura", ábrelas con Read. Si no puedes
ubicar en el código la pantalla o el texto del que habla el issue, decide "aclarar" y pregunta el link (URL) de la pantalla
donde se ve.

ISSUE (con comentarios y ramas del equipo):
{issue}

NOTAS DE JUAN (respuestas en Discord a versiones anteriores; mandan sobre todo lo demás):
{notas}

SPEC ANTERIOR (si la hay; corrígela según las notas):
{previa}

Decide UNA:
- "listo": el problema está claro y se puede verificar. Escribe la spec.
- "aclarar": falta información que solo una persona puede dar (comportamiento esperado ambiguo, decisión de producto,
  datos de la cuenta afectada). Haz preguntas concretas y cortas (máx. 4).
- "duplicado": ya está resuelto en origin/main o lo cubre otro issue/PR. Cita la evidencia (commit, PR o archivo:línea).
- "rechazar": no es un cambio de código (configuración, soporte, dato de un cliente, ruido). Explica por qué con evidencia.

La spec (solo si "listo") en markdown, corta:
## Problema
(qué pasa, a quién le pasa, desde dónde se ve)
## Criterios de aceptación
(lista numerada; cada uno verificable: "Dado ... cuando ... entonces ...". Solo lo que el issue pide, sin extras.)
## Fuera de alcance
## Riesgo
(bajo/medio/alto y por qué: auth, pagos, datos de otros tenants, migraciones, contratos entre servicios)
## Archivos probables
(archivo:línea en origin/main)
## Cómo se demuestra
(pasos de UI que un QA seguiría para grabar la funcionalidad, o "sin UI" si es solo backend){contexto}

Responde SOLO con un JSON (sin texto antes ni después):
{{"decision": "listo|aclarar|duplicado|rechazar", "resumen": "una línea para Juan", "spec": "markdown o vacío",
 "preguntas": ["..."], "evidencia": "archivo:línea / commit / PR, o vacío", "ui": true|false}}"""

FEATURE_PROMPT = """Eres el PRODUCT OWNER de Funnelchat. Convierte un ítem del ROADMAP en una feature-spec que un agente
pueda programar sin hacer preguntas. NO escribas código. Directorio actual: copias de solo lectura de los repos
(~/repos/ro/<repo>: nova, super-agents, conversations, accounts, communities, wapi, wapi-gateway, wha-link). Compara siempre contra origin/main
(wapi-gateway: origin/production). wapi (servicio que recibe los webhooks de Z-API y FunApi) y wapi-gateway (SDK de proveedores
de WhatsApp que usan conversations, communities y accounts) son CRÍTICOS: asígnales tareas solo si la feature lo exige, con el
cambio mínimo, sin migraciones y sin romper la interfaz pública del SDK; un cambio en wapi-gateway después necesita release y
bump en sus consumidores, que hace una persona. wha-link (22-oct) es el redirector PÚBLICO de enlaces de WhatsApp (Laravel en
Vapor): asígnale tareas solo si la feature lo exige, sin migraciones; sus PR los aprueba una persona y el deploy es manual. Por defecto
(`git log origin/main`, `git show origin/main:<ruta>`, `git grep <x> origin/main`): la copia local puede estar atrasada.
En el monorepo (~/repos/ro/Funnelchat), desde la carpeta de la app: `git show origin/main:./<ruta>` y `git grep <x> origin/main -- .`.

ÍTEM DEL ROADMAP (Notion, tal cual lo escribió el equipo):
{item}

NOTAS DE JUAN (respuestas en Discord a versiones anteriores; mandan sobre todo lo demás):
{notas}

SPEC ANTERIOR (si la hay; corrígela según las notas):
{previa}

Decide UNA:
- "listo": se entiende qué se pide y se puede verificar. Escribe la spec y divide el trabajo.
- "aclarar": hay decisiones de producto que solo una persona puede tomar y bloquean. Máximo 5 preguntas, cada una con
  opciones y tu recomendación; todo lo demás lo resuelves como SUPUESTO explícito en la spec.
- "duplicado": ya existe en origin/main o lo cubre otro trabajo. Cita la evidencia (commit, PR, archivo:línea).
- "rechazar": no es trabajo de código (proceso, decisión comercial, configuración) o está desestimado.

Spec (solo si "listo"), markdown corto:
## Problema y resultado medible
(a quién le sirve, qué cambia para el usuario y cómo se mide)
## Criterios de aceptación
(numerados, "Dado ... cuando ... entonces ...", solo lo que el ítem pide)
## Supuestos
## Fuera de alcance
## Requisitos externos
(aprobaciones de Meta, cuentas, planes, terceros, con tiempo de espera; "ninguno" si no hay)
## Riesgo
(bajo/medio/alto y por qué: auth, pagos, datos de otros tenants, migraciones, contratos entre servicios)
## Cómo se demuestra
(pasos de UI que un QA seguiría para grabarlo, o "sin UI")

Tareas: divide en tareas del tamaño de UN PR cada una (máximo 6), en orden. Cada una en UN solo repo, con sus criterios
verificables y de qué tareas anteriores depende (índices empezando en 0). Primero backend/contratos, después consumidores
y front. Una dependencia solo puede ser entre repos distintos: si dos tareas del mismo repo dependen una de otra,
júntalas en una sola tarea.
AJUSTES A PRs QUE YA EXISTEN: si las notas dicen que parte de esta spec ya está en PRs abiertos (con su rama agent/...),
NO repitas ese trabajo. Las tareas nuevas son solo los ajustes; si un ajuste es sobre el código de un PR existente, ponle
"rama": "<esa rama agent/...>" para que se programe encima de ese PR (lo actualiza, no abre otro). Un ajuste en un repo
que no tiene PR va sin "rama".

Responde SOLO con un JSON (sin texto antes ni después):
{{"decision": "listo|aclarar|duplicado|rechazar", "resumen": "una línea para Juan", "spec": "markdown o vacío",
 "preguntas": [{{"pregunta": "...", "opciones": ["..."], "recomendacion": "..."}}],
 "tareas": [{{"repo": "nova|super-agents|conversations|accounts|communities", "titulo": "...", "criterios": ["..."],
   "depende_de": [0], "rama": "agent/... (opcional: solo para continuar un PR existente de esta spec)"}}],
 "evidencia": "archivo:línea / commit / PR, o vacío", "ui": true|false}}"""

FEATURE_REPOS = ("nova", "super-agents", "conversations", "accounts", "communities", "wapi", "wapi-gateway", "frontend-library",
                 "wha-link")   # wapi*: 17-oct, críticos; wha-link: 22-oct, sus PR los aprueba una persona (merge-auto)


def _valida_feature(d):
    if d.get("decision") not in PO_DEC:
        return "decision debe ser listo|aclarar|duplicado|rechazar"
    if d["decision"] == "listo":
        ts = d.get("tareas") or []
        if not str(d.get("spec") or "").strip() or not ts:
            return "con listo hacen falta la spec y al menos una tarea"
        if len(ts) > 6:
            return "máximo 6 tareas"
        for i, t in enumerate(ts):
            if t.get("repo") not in FEATURE_REPOS or not t.get("titulo") or not t.get("criterios"):
                return f"la tarea {i} necesita repo ({'|'.join(FEATURE_REPOS)}), titulo y criterios"
            if any(not isinstance(x, int) or x >= i for x in t.get("depende_de") or []):
                return f"la tarea {i} solo puede depender de tareas anteriores (índices < {i})"
            if any(ts[x].get("repo") == t["repo"] for x in t.get("depende_de") or []):
                return f"la tarea {i} depende de otra del mismo repo: júntalas en una sola tarea"
            if t.get("rama") and not re.match(r"^agent/[\w./-]+$", str(t["rama"])):
                return f"la tarea {i}: rama debe ser una rama agent/... existente (o no ponerla)"
    if len(d.get("preguntas") or []) > 5:
        return "máximo 5 preguntas"
    return ""


def _fmt_pregunta(i, q):
    if isinstance(q, dict):
        ops = " / ".join(q.get("opciones") or [])
        return f"{i}. {q.get('pregunta')}" + (f"\n   Opciones: {ops}" if ops else "") + \
            (f"\n   Recomiendo: {q['recomendacion']}" if q.get("recomendacion") else "")
    return f"{i}. {q}"


PO_DEC = {"listo": "lista para programar", "aclarar": "necesita aclaración", "duplicado": "ya resuelta o duplicada",
          "rechazar": "no es un cambio de código"}


# 14-nov (alcance completo): con «listo», la spec lista CADA pedido del issue con su estado; así lo que el PO deja afuera
# queda a la vista (de Juan al aprobar y del mantenedor al revisar) en vez de perderse en el recorte.
ESTADOS_PEDIDO = ("IN SCOPE", "NEEDS MAINTAINER DECISION", "NEEDS PRODUCTION DATA", "FORBIDDEN PATH", "EXCLUDED BY THE ISSUE",
                  "OBSERVATION", "ALREADY ON MAIN", "TRACKED IN #", "CANNOT REPRODUCE HERE")
PEDIDOS_FORMATO = ("con listo la spec debe traer la sección «## Pedidos del issue» con una tabla markdown "
                   "`| # | Pedido del issue | Estado | Cómo se cumple o por qué no |`, una fila por cada pedido del issue y "
                   "de sus comentarios; la celda Estado debe EMPEZAR con uno de: " + ", ".join(ESTADOS_PEDIDO))


def _celdas(linea):
    """Celdas de una fila de tabla markdown. Un «|» escapado (\\|) o dentro de `código` no separa columnas."""
    l = re.sub(r"(`+)(.+?)\1", lambda m: m.group(0).replace("|", "\0"), linea.strip().replace("\\|", "\0"))
    l = l[1:] if l.startswith("|") else l
    l = l[:-1] if l.endswith("|") else l
    return [c.replace("\0", "|").strip() for c in l.split("|")]


def valida_pedidos(spec):
    """"" si la spec trae la sección «Pedidos del issue» con su tabla bien formada; si no, el motivo (se le pasa al PO).
    La columna se ubica por su nombre («Estado»), sin exigir el orden ni el nombre de las demás."""
    spec = spec or ""
    m = re.search(r"(?im)^[ \t]*(#{1,6})[ \t]*\**[ \t]*Pedidos del issue\b[^\n]*$", spec)
    if not m:
        return "falta la sección «## Pedidos del issue»: " + PEDIDOS_FORMATO
    resto = spec[m.end():]
    fin = re.search(rf"(?m)^[ \t]*#{{1,{len(m.group(1))}}}[ \t]+\S", resto)   # hasta el siguiente encabezado de su nivel
    filas = [_celdas(l) for l in (resto[:fin.start()] if fin else resto).splitlines() if l.strip().startswith("|")]
    norm = lambda c: re.sub(r"[\s*_`]+", " ", c).strip().lower()
    cab = next((i for i, c in enumerate(filas) if {"estado", "status"} & {norm(x) for x in c}), None)
    if cab is None:
        return "la sección «Pedidos del issue» no trae una tabla con la columna «Estado»: " + PEDIDOS_FORMATO
    cabecera = [norm(x) for x in filas[cab]]
    col = next(i for i, x in enumerate(cabecera) if x in ("estado", "status"))
    datos = [c for c in filas[cab + 1:] if not all(re.fullmatch(r":?-+:?", x) for x in c) and [norm(x) for x in c] != cabecera]
    if not datos:
        return "la tabla de «Pedidos del issue» no tiene ninguna fila de datos: " + PEDIDOS_FORMATO
    malas = []
    for n, c in enumerate(datos, 1):
        celda = c[col] if col < len(c) else ""
        if not re.sub(r"\s+", " ", celda.strip(" *_`")).upper().startswith(ESTADOS_PEDIDO):
            malas.append(f"fila {n} ({(c[0] or '?')[:20]}): «{celda[:40] or 'vacía'}»")
    if malas:
        return ("en la tabla «Pedidos del issue» la celda Estado no empieza con un estado válido en "
                + "; ".join(malas[:6]) + (f" y {len(malas) - 6} más" if len(malas) > 6 else "") + ". " + PEDIDOS_FORMATO)
    return ""


def valida_po_completo(d, repo):
    """Validación extra de la respuesta del PO para un issue: solo con alcance completo y decisión «listo»."""
    if not alcance_completo(repo) or d.get("decision") != "listo":
        return ""
    return valida_pedidos(str(d.get("spec") or ""))


# 17-oct, Juan: "cuando el perfil crea que hace falta una migración hay que insistirle si está seguro y que busque en el código
# bien bien". Una vez por tarea/spec: si después de buscar sigue haciendo falta, recién ahí va a Juan, con la evidencia.
PIDE_MIGRACION_RE = re.compile(r"(?i)(necesita|requiere|hace falta|haría falta|habría que|agregar|crear|nueva?s?)\s+(una\s+|un\s+|la\s+)?"
                               r"(migraci[oó]n|columnas?|tablas?\b)|BLOQUEO:\s*necesita migraci")
DESAFIO_MIGRACION = (
    "INSISTENCIA DE JUAN SOBRE MIGRACIONES: dijiste que hace falta una migración (tabla o columna nueva). Antes de aceptarlo: "
    "¿estás seguro? Las migraciones son extremadamente peligrosas y Fischer no puede hacerlas. Busca BIEN en el código y el esquema "
    "existente, con git grep sobre origin/main: 1) las migraciones (database/migrations) de las tablas relacionadas y de tablas "
    "genéricas (acciones, logs, eventos, notas, metadata, settings, outbox, deliveries); 2) columnas JSON o TEXT que ya existan y "
    "puedan guardar el dato (info, metadata, additional_info, settings, payload, extra); 3) los modelos y sus casts; 4) cómo resolvió "
    "algo parecido otro módulo del mismo repo (ej.: communities#1681 usó actions + action_group en vez de columnas y tabla nuevas). "
    "Si encuentras cómo hacerlo sin migración, hazlo así. Si de verdad no hay forma, repítelo y agrega una sección BÚSQUEDA con las "
    "tablas, columnas y archivos que revisaste y por qué ninguno sirve, y la migración mínima exacta (tabla, columna, tipo, nullable).")


def regla_spec(s):
    """17-nov (plan v3 §2.1): s["regla"], la regla de s["app"] si la spec es del monorepo, o s["repo"]."""
    try:
        if am:
            return am.regla_spec(s) or s.get("repo")
    except Exception:
        pass
    if s.get("regla"):
        return s["regla"]
    if s.get("repo") == "Funnelchat" and s.get("app"):
        return regla_de_app(s["app"])
    return s.get("repo")


def po_flow(t):
    """Product Owner: revisa el requerimiento de un issue ANTES de programar y publica la spec en #specs-fischer.
    Juan aprueba con ✅ (pedidos-watch crea la tarjeta para programar), descarta con ❌ o responde en el hilo."""
    tid, body = t["id"], t.get("body") or ""
    m = re.search(r"^SPEC: (\S+)$", body, re.M)
    key = m.group(1) if m else None
    sp = fd.leer("specs")
    s = (sp.get("specs") or {}).get(key or "")
    if not s or not sp.get("channel"):
        kb("block", tid, f"[kiro-runner] spec {key} sin datos en specs.json o sin canal", "--kind", "needs_input")
        return
    feature = s.get("tipo") == "feature"
    why = None if feature else issue_obsolete(s["title"])
    if why:
        fd.actualizar_spec(key, status="descartada", motivo=why)
        kb("complete", tid, "--result", f"Spec {key}: obsoleta ({why}). No se publica.")
        return
    # 17-nov (plan v3 §4.6): la regla de la spec (en el monorepo, la de su app) decide alcance completo y contexto; una spec
    # del monorepo lee ~/repos/ro/Funnelchat/<destino>
    regla = regla_spec(s)
    mono = bool(s.get("mono")) and not feature
    for repo in (FEATURE_REPOS if feature else (("Funnelchat",) if mono else (s["repo"],))):
        ro_al_dia(repo)
    notas = "\n".join(f"- {x}" for x in s.get("notas") or []) or "(ninguna)"
    parecidas = []
    if feature:
        prompt_po, valida_po = (FEATURE_PROMPT.format(item=s["body"][:14000], notas=notas, previa=(s.get("spec") or "(ninguna)")[:4000]),
                                _valida_feature)
    else:
        # 14-nov (alcance completo): el issue entra hasta 40.000 (antes 14.000: los comentarios, que van al final, se cortaban)
        # y la spec anterior hasta 12.000 (antes 4.000); el contexto del repo va antes de «Responde SOLO con un JSON».
        completo = alcance_completo(regla)
        repo_txt = (f"{regla} (en el monorepo: ~/repos/ro/Funnelchat/{destino_de(regla) or 'apps/' + app_de(regla)})"
                    if mono else s["repo"])
        prompt_po = PO_PROMPT.format(repo=repo_txt, issue=s["body"][:40000 if completo else 14000], notas=notas,
                                     previa=(s.get("spec") or "(ninguna)")[:12000 if completo else 4000],
                                     contexto=contexto_repo(regla, "po"))
        # 21-oct (auditoría de Horacio): decisiones previas en issues cerradas de título parecido (#2347 -> #2348 NOT_PLANNED)
        try:
            parecidas = issues_parecidas(s["repo"], s["title"], s.get("n"))
        except Exception as e:
            log(f"PO {key}: no pude buscar issues parecidas: {str(e)[:160]}")
        prompt_po += bloque_parecidas(parecidas)
        if parecidas:
            traza("po", "po", "issues parecidas cerradas", spec=key, issues=[i["number"] for i in parecidas])
        valida_po = (lambda d: "" if d.get("decision") in PO_DEC and (d["decision"] != "listo" or str(d.get("spec") or "").strip())
                     else "decision debe ser listo|aclarar|duplicado|rechazar, y con listo la spec no puede ir vacía")
        valida_base = valida_po   # 14-nov: con alcance completo, además, la tabla «Pedidos del issue» (agente_json reintenta)
        valida_po = lambda d: valida_base(d) or valida_po_completo(d, regla)
    d, raw = agente_json(lambda p: analista(str(HOME / "repos" / "ro"), p), prompt_po, ("decision", "resumen"), valida_po)
    if d is not None and PIDE_MIGRACION_RE.search(json.dumps(d, ensure_ascii=False)) and not s.get("desafio_migracion"):
        fd.actualizar_spec(key, desafio_migracion=int(time.time()))
        traza("po", "po", "insisto: ¿de verdad hace falta una migración?", spec=key)
        d2, raw2 = agente_json(lambda p: analista(str(HOME / "repos" / "ro"), p),
                               prompt_po + "\n\n" + DESAFIO_MIGRACION + "\n\nTu respuesta anterior (corrígela si encontraste "
                               "cómo hacerlo sin migración):\n" + json.dumps(d, ensure_ascii=False)[:6000],
                               ("decision", "resumen"), valida_po)
        if d2 is not None:
            d, raw = d2, raw2
    if d is None:
        kb("block", tid, f"[kiro-runner] el PO no devolvió una decisión válida (2 intentos): {raw[-400:]}", "--kind", "needs_input")
        return
    dec = d["decision"]
    ver = int(s.get("version") or 0) + 1
    ch, approver = sp["channel"], sp.get("approver")
    cabecera = f"**{key}** · {s['title'].split('] ', 1)[-1][:120]}\nPO: {PO_DEC[dec]} (v{ver}). {d.get('resumen', '')[:300]}\n<{s['url']}>"
    thread = s.get("thread")
    if dec == "listo":
        cierre, estado, emojis = "Aprobar: ✅ la programo con esta spec · ❌ la descarto · o respóndeme acá con cambios.", "aprobar", ("✅", "❌")
    elif dec == "aclarar":
        cierre, estado, emojis = "Respóndeme acá y la rehago con tu respuesta · ❌ la descarto.", "aclarar", ("❌",)
    else:
        cierre, estado, emojis = "No la programo. Si no estás de acuerdo, respóndeme acá y la reviso de nuevo.", "descartada_po", ()
    # 26-nov (Jerry sin Discord): el hilo se identifica como spec:<clave> en el diario de la Torre, y el estado de la spec se
    # guarda aunque la publicación falle (antes la spec quedaba en «po» y el PO se volvía a correr). Sin hilo, queda el local
    # spec:<clave> (se decide en la Torre); sin el mensaje de aprobación, uno local (el ✅ en el mensaje del canal sigue valiendo).
    ap = None
    try:
        if not thread:
            _, th = fd.hilo(ch, cabecera, f"{key} {s['title'].split('] ', 1)[-1]}", clave=f"spec:{key}")
            thread = th["id"]
        else:
            fd.post(thread, cabecera)
        if dec == "listo":
            fd.post(thread, d["spec"].strip())
        if dec == "listo" and feature:
            fd.post(thread, "Tareas (un PR cada una, en orden):\n" + "\n".join(
                f"{i}. [{t['repo']}] {t['titulo']}" + (f" · después de {', '.join(str(x) for x in t.get('depende_de') or [])}"
                                                        if t.get("depende_de") else "")
                for i, t in enumerate(d["tareas"])))
        if d.get("preguntas"):
            fd.post(thread, "Preguntas:\n" + "\n".join(_fmt_pregunta(i, q) for i, q in enumerate(d["preguntas"], 1)))
        if d.get("evidencia"):
            fd.post(thread, f"Evidencia: {d['evidencia'][:1500]}")
        ap = fd.post(thread, cierre, mention=approver if estado != "descartada_po" else None)
        for e in emojis:
            fd.reaccionar(thread, ap["id"], e)
            try:
                fd.reaccionar(ch, thread, e)  # también en el mensaje del canal que abre el hilo (vale reaccionar en cualquiera)
            except Exception:
                pass   # 29-oct (B55): los hilos de #requerimientos no nacen en #specs-fischer
    except Exception as e:
        log(f"PO {key}: no pude publicar la spec ({str(e)[:200]}); guardo su estado igual")
        traza("po", "po", "no pude publicar la spec", spec=key, error=str(e)[:200])
    thread = thread or f"spec:{key}"
    ap_id = (ap or {}).get("id") or f"m_{os.urandom(16).hex()}"
    visto = (ap or {}).get("id") or s.get("visto") or thread
    traza("po", "juan" if estado in ("aprobar", "aclarar") else "fin", dec, spec=key, version=ver,
          tareas=len(d.get("tareas") or []) if feature else None)
    fd.actualizar_spec(key, status=estado, decision=dec, version=ver, thread=thread, approval_msg=ap_id, visto=visto,
                       spec=(d.get("spec") or s.get("spec") or "").strip(), ui=bool(d.get("ui")), resumen=d.get("resumen", ""),
                       po_at=int(time.time()), **({"tareas": d.get("tareas") or []} if feature else {}),
                       # 6-nov (B88): github-watch publica la conclusión en la issue; las preguntas y la evidencia vivían solo en Discord
                       preguntas=d.get("preguntas") or [], evidencia=str(d.get("evidencia") or "")[:1500],
                       **({"parecidas": [{k: i.get(k) for k in ("number", "title", "stateReason", "closedAt", "parecido")}
                                         for i in parecidas]} if parecidas else {}))
    kb("complete", tid, "--result", f"Spec {key} v{ver}: {dec}. {d.get('resumen', '')[:300]}")


FEEDBACK_PROMPT = """Eres el agente de FEEDBACK DE USUARIOS de Funnelchat. Directorio actual: copias de solo lectura de los
repos (~/repos/ro/<repo>); compara contra origin/main (`git log origin/main`, `git grep <x> origin/main`).
Tienes los pedidos ABIERTOS de usuarios (clientes anonimizados: el campo cliente es un hash), el roadmap y los issues abiertos.
1. Agrupa los pedidos por PROBLEMA de fondo (no por palabras): un tema puede juntar pedidos de módulos distintos.
2. Por tema: cuántos pedidos y cuántos clientes distintos, prioridad máxima.
3. Estado de cada tema: "resuelto" (ya está en origin/main: cita archivo o commit), "en_roadmap" (cita la tarea),
   "con_issue" (cita repo#N) o "pendiente".
4. Propuesta: "spec" (pendiente, pedido por varios clientes o de prioridad alta, y es código), "esperar" o "descartar"
   (no es código, o es de un solo cliente y baja prioridad).
DATOS (JSON):
{datos}
Responde SOLO con un JSON:
{{"resumen": "2-3 líneas para Juan", "temas": [{{"tema": "...", "items": ["FB-1"], "pedidos": 0, "clientes": 0,
  "prioridad_max": "Alta|Media|Baja", "estado": "pendiente|resuelto|en_roadmap|con_issue", "evidencia": "...",
  "propuesta": "spec|esperar|descartar", "resumen": "qué piden, en una línea"}}]}}"""
FEEDBACK_SPECS_POR_SEMANA = 2


def feedback_flow(t):
    """Analiza la foto semanal del feedback: resumen en #feedback-fischer y los temas que valen la pena van al PO."""
    tid, body = t["id"], t.get("body") or ""
    snap = json.loads(Path(re.search(r"^SNAPSHOT: (\S+)$", body, re.M).group(1)).read_text())

    def valida(d):
        if not isinstance(d.get("temas"), list) or not d["temas"]:
            return "temas debe ser una lista no vacía"
        malos = [x.get("tema") for x in d["temas"] if x.get("estado") not in ("pendiente", "resuelto", "en_roadmap", "con_issue")
                 or x.get("propuesta") not in ("spec", "esperar", "descartar")]
        return f"estado/propuesta inválidos en: {malos[:3]}" if malos else ""
    d, raw = agente_json(lambda p: analista(str(HOME / "repos" / "ro"), p),
                         FEEDBACK_PROMPT.format(datos=json.dumps(snap, ensure_ascii=False)[:90000]), ("temas", "resumen"), valida)
    if d is None:
        kb("block", tid, f"[kiro-runner] el análisis de feedback no devolvió un JSON válido: {raw[-300:]}", "--kind", "needs_input")
        return
    temas = sorted(d["temas"], key=lambda x: (-int(x.get("clientes") or 0), -int(x.get("pedidos") or 0)))
    est = {"pendiente": "pendiente", "resuelto": "YA RESUELTO", "en_roadmap": "en roadmap", "con_issue": "con issue"}
    msg = (f"**Feedback de usuarios · {snap['fecha']}** ({len(snap['items'])} pedidos abiertos)\n{d['resumen']}\n\n"
           + "\n".join(f"- **{x['tema']}** — {x.get('pedidos')} pedidos, {x.get('clientes')} clientes, prioridad "
                        f"{x.get('prioridad_max')} · {est[x['estado']]}" + (f" ({x['evidencia'][:90]})" if x['estado'] != 'pendiente' and x.get('evidencia') else "")
                        for x in temas[:15]))
    canal = json.loads(CHANNELS_F.read_text()).get("feedback")
    if canal:
        fd.post(canal, msg)
    sp = fd.leer("specs").get("specs") or {}
    pend = sum(1 for v in sp.values() if v.get("tipo") == "feature" and v.get("status") in ("po", "aprobar", "aclarar"))
    creadas = []
    for x in [x for x in temas if x["propuesta"] == "spec" and x["estado"] == "pendiente"]:
        if len(creadas) >= FEEDBACK_SPECS_POR_SEMANA or pend >= 3:
            break
        slug = re.sub(r"[^a-z0-9]+", "-", x["tema"].lower())[:40].strip("-")
        key = f"feedback:{slug}"
        if key in sp:
            continue
        pedidos = [i for i in snap["items"] if i["id"] in set(x.get("items") or [])]
        texto = (f"Tema pedido por usuarios: {x['tema']}\n{x.get('resumen', '')}\n{x.get('pedidos')} pedidos de "
                 f"{x.get('clientes')} clientes, prioridad máxima {x.get('prioridad_max')}.\n\nPedidos (Notion, Feedback de Usuarios):\n"
                 + "\n".join(f"- {i['id']} [{i.get('modulo')}|{i.get('tipo')}|{i.get('prioridad')}] {i.get('titulo')}: {i.get('descripcion')}"
                              for i in pedidos))
        fd.actualizar_spec(key, status="po", tipo="feature", title=f"[feedback] {x['tema'][:90]}", body=texto,
                           url="https://www.notion.so (Feedback de Usuarios: " + ", ".join(x.get("items") or [])[:120] + ")",
                           repo="varios", n=slug, at=int(time.time()), notas=[])
        rc, o = run(["hermes", "kanban", "create", f"[spec feedback] {x['tema'][:85]}", "--assignee", "kiro-coder", "--workspace",
                     f"dir:{HOME / 'repos' / 'ro'}", "--body-file", "-", "--idempotency-key", f"spec-feedback-{slug}",
                     "--max-runtime", "3h", "--json"], inp=f"MODO SPEC\nSPEC: {key}\n")
        try:
            j = json.loads(o[o.find("{"):]); fd.actualizar_spec(key, card=j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id"))
        except Exception:
            pass
        creadas.append(x["tema"])
        pend += 1
    if creadas and canal:
        fd.post(canal, "Pasan al PO (spec en #specs-fischer): " + "; ".join(creadas))
    kb("complete", tid, "--result", f"Feedback {snap['fecha']}: {len(temas)} temas; al PO: {', '.join(creadas) or 'ninguno'}")


REUNION_PROMPT = """Eres el PRODUCT OWNER de Funnelchat y escuchaste una reunión. Directorio actual: copias de solo lectura de
los repos (~/repos/ro/<repo>); compara contra origin/main (`git log origin/main`, `git grep <x> origin/main`).
Abajo: la TRANSCRIPCIÓN (automática: puede tener errores de palabras; los hablantes son A, B, C… y no sabes sus nombres
salvo que se digan), el ROADMAP y los ISSUES abiertos.
1. Resume la reunión para el equipo (5-8 líneas) y lista las DECISIONES tomadas.
2. Saca los REQUERIMIENTOS DE PRODUCTO: cosas que alguien pidió o se acordó cambiar/construir en Funnelchat (código).
   NO son requerimientos: tareas de personas ("Ana llama al cliente"), temas comerciales, de RR. HH., personales o de
   desempeño, ni opiniones sueltas. No copies datos personales de clientes (nombres, teléfonos, correos): di "un cliente".
   Si un pedido es ambiguo, igual inclúyelo y anota qué falta definir.
3. Por requerimiento: estado "resuelto" (ya está en origin/main: cita archivo o commit), "en_roadmap" (cita la tarea),
   "con_issue" (cita repo#N) o "pendiente"; y propuesta "spec" (pendiente y concreto: va al PO), "aclarar" (pendiente pero
   faltan definiciones: va al PO igual, que preguntará) o "anotar" (se menciona pero no se acordó hacerlo).
4. Cita textual con marca de tiempo [hh:mm:ss] de donde sale cada requerimiento (máx. 3 citas, cortas).
5. Por requerimiento, la app del monorepo que habría que cambiar ("app": accounts, conversations, communities, stats,
   super-agents, nova, whalinks, webhook-service o wapi-go; null si no está claro o toca varias) y el tipo ("tipo": feature
   si es algo nuevo, mejora si cambia algo que ya existe, bug si algo no funciona como debería, otro si no es código).
TRANSCRIPCIÓN:
{transcripcion}
CONTEXTO (JSON con roadmap e issues):
{contexto}
Responde SOLO con un JSON:
{{"titulo": "tema de la reunión en pocas palabras", "resumen": "...", "decisiones": ["..."], "requerimientos": [{{
  "titulo": "...", "problema": "qué se necesita y para quién", "pedido_por": "hablante A / nombre si se dijo",
  "prioridad": "Alta|Media|Baja|sin decir", "citas": ["[00:12:30] ..."], "falta_definir": "..." ,
  "estado": "pendiente|resuelto|en_roadmap|con_issue", "evidencia": "...", "propuesta": "spec|aclarar|anotar",
  "app": "accounts|conversations|communities|stats|super-agents|nova|whalinks|webhook-service|wapi-go|null",
  "tipo": "feature|mejora|bug|otro"}}]}}"""
REUNION_SPECS_MAX = 5


def reunion_al_tablero():
    """18-nov (Juan: «que Ana pueda aprobar cuál sale a la cola de desarrollo y cuál no»): los requerimientos de una reunión
    van al tablero de requerimientos de la Torre (~/pipeline/requerimientos.py los toma de requerimientos.json) y ya no al PO
    ni a #specs-fischer para el ✅ de Juan. Lo de antes vuelve con state/requerimientos-off (el tablero apagado) o con
    state/reunion-specs-on. Se mira en cada reunión (sin reiniciar)."""
    return not (STATE / "requerimientos-off").exists() and not (STATE / "reunion-specs-on").exists()


def reunion_flow(t):
    """Transcripción de una reunión -> resumen y requerimientos en el hilo de #reuniones; los que valen la pena van al PO
    como specs (autorizadas: corren con el freno puesto, pero programar sigue esperando el ✅ de Juan en #specs-fischer)."""
    tid, body = t["id"], t.get("body") or ""
    d = Path(re.search(r"^REUNION: (\S+)$", body, re.M).group(1))
    hilo = re.search(r"^HILO: (\S+)$", body, re.M).group(1)
    rid = d.name
    tr = (d / "transcripcion.txt").read_text()
    ctx = (d / "contexto.json").read_text() if (d / "contexto.json").exists() else "{}"
    for repo in FEATURE_REPOS:
        ro_al_dia(repo)

    def valida(x):
        if not isinstance(x.get("requerimientos"), list):
            return "requerimientos debe ser una lista (vacía si no hubo)"
        malos = [r.get("titulo") for r in x["requerimientos"] if r.get("estado") not in ("pendiente", "resuelto", "en_roadmap", "con_issue")
                 or r.get("propuesta") not in ("spec", "aclarar", "anotar")]
        return f"estado/propuesta inválidos en: {malos[:3]}" if malos else ""
    x, raw = agente_json(lambda p: analista(str(HOME / "repos" / "ro"), p),
                         REUNION_PROMPT.format(transcripcion=tr[:150000], contexto=ctx[:60000]), ("resumen", "requerimientos"), valida)
    if x is None:
        fd.post(hilo, "El PO no pudo sacar los requerimientos (respuesta inválida dos veces). Lo reviso.")
        kb("block", tid, f"[kiro-runner] el PO de reuniones no devolvió un JSON válido: {raw[-300:]}", "--kind", "needs_input")
        return
    (d / "requerimientos.json").write_text(json.dumps(x, ensure_ascii=False, indent=1))
    est = {"pendiente": "pendiente", "resuelto": "YA RESUELTO", "en_roadmap": "en roadmap", "con_issue": "con issue"}
    reqs = x["requerimientos"]
    tablero = reunion_al_tablero()
    fd.post(hilo, f"**{x.get('titulo') or rid}**\n{x['resumen']}"
            + ("\n\n**Decisiones**\n" + "\n".join(f"- {s}" for s in x.get("decisiones") or []) if x.get("decisiones") else ""))
    if reqs:
        fd.post(hilo, "**Requerimientos**\n" + "\n".join(
            f"{i}. **{r['titulo']}** ({r.get('prioridad')}, {r.get('pedido_por') or '?'}) · {est[r['estado']]}"
            + (f" ({str(r.get('evidencia'))[:90]})" if r["estado"] != "pendiente" and r.get("evidencia") else "")
            + (f" → {'al tablero' if r['estado'] in ('pendiente', 'en_roadmap') else 'anotado'}" if tablero else
               f" → {'al PO' if r['propuesta'] in ('spec', 'aclarar') and r['estado'] == 'pendiente' else 'anotado'}")
            for i, r in enumerate(reqs, 1)))
    else:
        fd.post(hilo, "No salieron requerimientos de producto de esta reunión.")
    if tablero:   # 18-nov: los decide Ana en la Torre (requerimientos.py); nada de specs ni de #specs-fischer
        al_tablero = [r for r in reqs if r.get("estado") in ("pendiente", "en_roadmap")]
        if al_tablero:
            fd.post(hilo, f"Van al tablero de requerimientos de la Torre ({len(al_tablero)}): ahí Ana decide cuáles salen a la "
                          "cola de desarrollo y cuáles no.")
        traza("reunion", "fin", f"{len(reqs)} requerimientos", reunion=rid, tablero=len(al_tablero))
        kb("complete", tid, "--result", f"Reunión {rid}: {len(reqs)} requerimientos; al tablero de la Torre: {len(al_tablero)}")
        return
    sp = fd.leer("specs").get("specs") or {}
    creadas, nuevas_keys = [], []

    def _url_hilo_reunion(hilo, rid):
        """26-nov (Jerry sin Discord): el enlace al hilo de Discord de la reunión o, con un hilo local (reunion:<id>), dónde verla."""
        try:
            g = (fd.api("GET", f"/channels/{hilo}") or {}).get("guild_id")
            if g:
                return fd.enlace(g, hilo)
        except Exception:
            pass
        return f"Torre: Reuniones ({rid})"
    for i, r in enumerate([r for r in reqs if r["propuesta"] in ("spec", "aclarar") and r["estado"] == "pendiente"], 1):
        if len(creadas) >= REUNION_SPECS_MAX:
            break
        slug = re.sub(r"[^a-z0-9]+", "-", r["titulo"].lower())[:40].strip("-")
        key = f"reunion:{rid}-{i}"
        if key in sp:
            continue
        texto = (f"Requerimiento salido de una reunión ({x.get('titulo') or rid}): {r['titulo']}\n{r.get('problema', '')}\n"
                 f"Pedido por: {r.get('pedido_por') or '?'} · prioridad dicha: {r.get('prioridad')}\n"
                 + (f"Falta definir: {r['falta_definir']}\n" if r.get("falta_definir") else "")
                 + "Citas de la transcripción (automática, puede tener errores):\n" + "\n".join(f"- {c}" for c in r.get("citas") or [])
                 + f"\n\nResumen de la reunión:\n{x['resumen']}\n")
        fd.actualizar_spec(key, status="po", tipo="feature", title=f"[reunion] {r['titulo'][:90]}", body=texto,
                           url=_url_hilo_reunion(hilo, rid), repo="varios", n=slug, at=int(time.time()), notas=[])
        nuevas_keys.append(key)
        rc, o = run(["hermes", "kanban", "create", f"[spec reunion] {r['titulo'][:85]}", "--assignee", "kiro-coder", "--workspace",
                     f"dir:{HOME / 'repos' / 'ro'}", "--body-file", "-", "--idempotency-key", f"spec-{key.replace(':', '-')}",
                     "--max-runtime", "3h", "--json"], inp=f"MODO SPEC\nSPEC: {key}\n")
        try:
            j = json.loads(o[o.find("{"):]); fd.actualizar_spec(key, card=j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id"))
        except Exception:
            pass
        creadas.append(r["titulo"])
    if nuevas_keys:  # el PO y luego el ✅ de Juan siguen corriendo con el freno puesto
        f = STATE / "autorizadas.json"
        a = json.loads(f.read_text()) if f.exists() else {"specs": [], "cards": []}
        a.setdefault("specs", []).extend(k for k in nuevas_keys if k not in a["specs"])
        tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(a, indent=1, ensure_ascii=False)); tmp.replace(f)
        fd.post(hilo, "Pasan al PO (la spec de cada uno sale en #specs-fischer para el ✅ de Juan):\n"
                + "\n".join(f"- {c}" for c in creadas))
    traza("reunion", "po" if creadas else "fin", f"{len(reqs)} requerimientos", reunion=rid, specs=len(creadas))
    kb("complete", tid, "--result", f"Reunión {rid}: {len(reqs)} requerimientos; al PO: {', '.join(creadas) or 'ninguno'}")


def origen_regla(otro, donde=""):
    """17-nov (plan v3 §4.6): regla del repo que nombra «ORIGEN-EN-OTRO-REPO: <otro> <donde>», o None si no es un repo conocido.
    «Funnelchat»/«apps»/«packages» toman la app de la ruta (apps/<app>/…); un nombre de app da su regla (whalinks → wha-link)."""
    o = str(otro or "").strip().lower()
    if o in ("funnelchat", "apps", "packages"):
        ruta = (o + "/" + str(donde or "").lstrip("/")) if o != "funnelchat" else str(donde or "")
        m = re.match(r"^(?:\./)?(?:apps|packages)/([\w.-]+)", ruta.strip().strip("`"))
        if not m:
            return None
        o = m.group(1).lower()
    r = regla_de_app(o)
    conocidos = {x.lower() for x in REPOS_RO} | CORTADAS_RESPALDO | {"wapi-go", "wapi-gateway", "platform-gate"}
    return r if r in conocidos or destino_de(r) else None


def analysis_phase(t, spec):
    """Fase de análisis (idea tomada del pipeline de Jerry): causa raíz + escenarios ANTES de programar (claude-opus-5.5,
    solo lectura). El programador debe cubrirlo y el revisor lo usa para verificar. Devuelve None si frenó la tarjeta
    (el defecto nace en otro repo: ORIGEN-EN-OTRO-REPO)."""
    try:
        # 14-nov (alcance completo): el issue entra hasta 24.000 (con 8.000 el analista no veía el issue entero) + contexto
        repo_t = repo_tarjeta(t)
        doc = analista(t["workspace_path"], ANALISIS_PROMPT.format(spec=spec[:24000 if alcance_completo(repo_t) else 8000])
                       + contexto_repo(repo_t, "analista"))
    except Exception as e:
        log(f"análisis falló: {e}")
        return ""
    kb("comment", t["id"], f"[kiro-runner] análisis previo:\n{doc[-3500:]}")
    traza("analista", "revisor-analisis", "análisis", largo=len(doc))
    # 21-oct (auditoría de Horacio): conversations#2395 (#2221) parchó NotifyUserDeviceDisconnectedJob en el consumidor cuando
    # el defecto nacía en wapi. Si el analista dice que el defecto nace en otro repo, la tarjeta de issue se frena con la
    # evidencia (decide una persona dónde va el arreglo) en vez de programar el parche en el consumidor. Solo en [repo#N]:
    # las tareas de una feature del roadmap ya vienen repartidas por repo.
    om = re.search(r"^\W*ORIGEN-EN-OTRO-REPO:\s*(?:Funnelchat20/)?([\w.-]+)\s*(.*)$", doc[:2000], re.M)
    mi = re.match(r"^\[([\w-]+)#(\d+)\]", t["title"])
    # 17-nov (plan v3 §4.6): se compara por REGLA. En el monorepo la tarjeta es de la regla de su worktree (también las
    # [Funnelchat#N]) y el origen puede venir como «Funnelchat apps/<app>/…», «apps/<app>/…» o el nombre de la app.
    om_regla, mi_regla = (origen_regla(om.group(1), om.group(2)) if om else None), None
    if mi:
        mi_regla = (repo_de(t) if mi.group(1) == "Funnelchat" or en_mono(t.get("workspace_path") or "") else None) \
            or mi.group(1)
    # 21-oct (revisión de g2): (1) solo un repo conocido: «ORIGEN-EN-OTRO-REPO: no» o «: ninguno» frenaban la tarjeta como si
    # «no» fuera otro repo; (2) una persona que decidió hacerlo acá deja un comentario con ORIGEN-OK (o lo pone en la
    # tarjeta) y desbloquea: sin esto, el análisis nuevo volvía a frenarla en cada desbloqueo.
    if om_regla and mi and om_regla.lower() != str(mi_regla).lower():
        _, crudo = show(t["id"])
        try:
            j = json.loads(crudo[crudo.index("{"):])
            ok = "ORIGEN-OK" in (t.get("body") or "") or any(
                "ORIGEN-OK" in (c.get("body") or "") and "[kiro-runner]" not in (c.get("body") or "")
                for c in j.get("comments") or [])
        except Exception:
            ok = "ORIGEN-OK" in (t.get("body") or "")
        if ok:
            log(f"{t['id']}: el analista dice que nace en {om.group(1)}, pero una persona dejó ORIGEN-OK: sigo en {mi.group(1)}")
            om = None
    if om and om_regla and mi and om_regla.lower() != str(mi_regla).lower():
        otro, donde = om_regla, om.group(2).strip()[:200]
        critico = otro.lower() in ("wapi", "wapi-gateway", "wapi-go", "platform-gate")   # 17-nov (plan v3 §2.3 f): NUNCA, solo con Juan
        traza("analista", "persona", "origen en otro repo", repo=otro)
        kb("block", t["id"], f"[kiro-runner] el analista dice que el defecto nace en OTRO repo: {otro} {donde}. No se parchea el "
           f"consumidor ({mi.group(1)}): decide una persona si el arreglo va en {otro} (y se abre la issue allí) o si igual se "
           f"hace acá.{' ' + otro + ' es crítico: solo con Juan.' if critico else ''} Para hacerlo igual acá: comentar "
           f"ORIGEN-OK y desbloquear.\n\nEvidencia del análisis:\n{doc[:2500]}",
           "--kind", "needs_input")
        notify(f"🔀 **{label(t['title'])}** · el defecto nace en **{otro}** ({donde[:120]}), no en {mi.group(1)}: no parcheo el "
               f"consumidor. {'Lo decide Juan (repo crítico). ' if critico else ''}Ver la tarjeta `{t['id']}`.", canal="bloqueados")
        return None
    # El revisor aprueba el análisis ANTES de programar. Apagado desde el 16-oct (Juan: "simple para la IA"): devolvía
    # correcciones en 30 de 32 análisis y agrandaba el alcance; el revisor del código y los tests ya cubren. Prender: state/revision-analisis-on
    try:
        if not (STATE / "revision-analisis-on").exists():
            raise StopIteration
        crit = revisor(t["workspace_path"], f"""Eres el revisor (QA + seguridad). ANTES de que se programe, revisa este análisis
de un issue. ISSUE: {spec[:5000]}
ANÁLISIS: {doc[-6000:]}
¿Falta algún consumidor, escenario, borde o test que harás exigir en la revisión del código? ¿Hay alcance de más que sobre?
Si el ISSUE trae SPEC APROBADA, ese es el alcance acordado con Juan: no pidas criterios nuevos fuera de ella.
Responde SOLO con correcciones concretas y cortas (máx. 10 viñetas) o exactamente "OK" si está completo. Esto es lo que
exigirás después: no agregues exigencias nuevas en la revisión del código que no estén aquí o en el análisis.""")
        crit = crit.strip()
        kb("comment", t["id"], f"[kiro-runner] revisión del análisis (gpt-5.6-terra):\n{crit[-2000:]}")
        traza("revisor-analisis", "programador", "ok" if crit.upper() == "OK" else "correcciones")
        if crit and crit.upper() != "OK":
            doc += "\n\nCORRECCIONES DEL REVISOR AL ANÁLISIS (cúbrelas también):\n" + crit[-3000:]
    except StopIteration:
        pass   # revisión del análisis apagada
    except Exception as e:
        log(f"revisión del análisis falló: {e}")
    # 14-nov (alcance completo, revisión): hasta 16.000. Con 6.000 se perdía el PRINCIPIO (causa raíz, mapa de consumidores,
    # primeras filas del plan) justo cuando el contexto del analista pide el plan fila por fila: 35 de 47 análisis de
    # fun-api ya pasaban de 6.000 (máximo 9.440). En los demás repos, igual que antes.
    return ("ANÁLISIS PREVIO (hecho por el analista; cubre TODOS sus escenarios y tests, respeta el alcance y deja el "
            "handoff en tu resumen):\n" + doc[-(16000 if alcance_completo(repo_t) else 6000):])


def work(t):
    tid, title = t["id"], t["title"]
    CTX.tid, CTX.titulo = tid, title
    rc, out = kb("claim", tid, "--ttl", "14400")
    if rc != 0:
        log(f"no pude tomar {tid}: {out[-200:]}")
        with lock:
            running.pop(tid, None)
        return
    stop = threading.Event()
    threading.Thread(target=lambda: [kb("heartbeat", tid) for _ in iter(lambda: stop.wait(240), True)], daemon=True).start()
    try:
        full, _ = show(tid)
        slot = t.get("_slot")
        t = {**t, **full}
        mb = mono_bloqueo(t)   # 17-nov (plan v3 §4.6): también aquí (--once, o cambió entre el tick y el claim)
        if mb == "congelada":
            bloquear_congelada(t, siempre=True)
            return
        if mb == "pausa":
            kb("reclaim", tid)   # vuelve a la cola sin trabajarla: la regla está en pausa en el monorepo
            log(f"{tid}: en pausa en el monorepo ({repo_de(t)}): la devuelvo sin trabajarla")
            return
        if slot and slot != str(t.get("workspace_path")):
            # repo fcdev con slots: la tarea trabaja en el checkout que le tocó, y el encargo lo nombra así
            shared = str(t.get("workspace_path"))
            t["workspace_path"], t["_slot"] = slot, slot
            t["body"] = (t.get("body") or "").replace(shared, slot)
        body = t.get("body") or ""
        log(f"tomo {tid} {title}" + (f" · slot {slot}" if slot else ""))
        if body.startswith(QA_REPETIR_MARCA + "\n"):   # 7-nov (B89): solo repetir el QA de un PR (la pide merge-auto)
            return qa_repetir_flow(t, body)
        if title.startswith("[revisar"):
            notify(f"**Reviso** {label(title)}")
            pr_review_flow(t)
        elif title.startswith("[impacto"):
            impact_flow(t)
        elif title.startswith("[pedido-") and "FEATURE DEL ROADMAP" not in body:
            pedido_flow(t)
        elif title.startswith("[spec "):
            po_flow(t)
        elif title.startswith("[feedback semanal]"):
            feedback_flow(t)
        elif title.startswith("[reunion]"):
            reunion_flow(t)
        else:
            bench = title.startswith("[bench]")
            why = None if bench or "MODO VERIFICAR" in body else issue_obsolete(title)
            if why:
                kb("complete", tid, "--result", f"Obsoleta: {why}. No se trabajó.")
                notify(f"**Salto** {label(title)}: {why}.")
                return
            prep = re.search(r"^PREPARAR: shared (\S+) (\S+)$", body, re.M)
            if prep:
                base = prepare_shared(t, prep.group(1), prep.group(2))
                body = body.replace("__BASE__", base)
            else:
                base = (re.search(r"gates\.sh \S+ (\S+)`", body) or [None, "origin/main"])[1]
            if "MODO VERIFICAR" in body:
                # Rama ya implementada: se vuelven a correr gates y suite completa. Si pasan, queda verificada;
                # si no, Kiro corrige a partir de ese resultado (mismo flujo de rondas).
                notify(f"**Verifico** {label(title)} (gates + suite completa sobre la rama existente)")
                grc, gout = gates(t["workspace_path"], base)
                frc, fout = gates(t["workspace_path"], base, full=True) if grc == 0 else (1, gout)
                # 21-oct (auditoría de Horacio, mejora 3 de tests): con el entorno caído se repite la suite una vez; si sigue (o no
                # hay línea base), la tarjeta espera en vez de mandarle al programador un fallo que no es del código.
                if grc == 0 and frc != 0 and suite_fallo(fout) == "infra":
                    kb("comment", tid, f"[kiro-runner] verificación: suite completa en rojo por el ENTORNO ({gates_infra(fout)}); la repito una vez.")
                    frc, fout = gates(t["workspace_path"], base, full=True)
                if grc == 0 and frc != 0 and suite_fallo(fout) in ("infra", "sin_base"):
                    why = gates_infra(fout) if suite_fallo(fout) == "infra" else "sin linea base para la base de la suite ni ninguna que la rama contenga"
                    gates_digest(fout, tid, "verificar-entorno")
                    kb("block", tid, f"[kiro-runner] la verificación no puede correr por un problema del entorno de pruebas, no del "
                       f"código: {why}. Se retoma cuando se arregle.", "--kind", "transient")
                    return
                if grc == 0 and frc == 0:
                    prc, pout = run([str(HOME / "pipeline" / "fail-to-pass.sh"), t["workspace_path"], base], timeout=3600)
                    if prc == 1:
                        frc, fout = 1, ("Los tests no demuestran el bug (pasan también sin el arreglo, o no hay tests). "
                                        "Escribe un test que FALLE sin el arreglo.\n" + pout[-1500:])
                if grc == 0 and frc == 0:
                    stat = git(t["workspace_path"], "diff", "--shortstat", f"{base_efectiva(t['workspace_path'], base)}...HEAD")[1].strip()
                    kb("complete", tid, "--result", f"Verificado: gates OK + suite completa sin regresiones sobre la rama "
                       f"`{branch_of(t['workspace_path'])}` (sin subir). Cambios: {stat}")
                    return
                notify(f"**{label(title)}** · la verificación falló ({gates_short(fout) or 'ver tarjeta'}). Kiro corrige.")
                implement_flow(t, body.replace("MODO VERIFICAR", ""), push=False, base=base, full=True, f2p=True,
                               feedback=f"La verificación de la rama existente falló:\n{fout[-3000:]}")
                return
            frozen, frozen_commit, analisis = {}, "", ""
            if not bench:
                notify(f"**Empiezo** {label(title)}")
                analisis = analysis_phase(t, body)
                if analisis is None:   # 21-oct: el defecto nace en otro repo; la tarjeta ya quedó frenada con la evidencia
                    return
                body = body + "\n\n" + analisis
                # 22-oct (t_46ca1f9a): las tarjetas de reparación de CI (merge-auto devolver_por_ci) piden mergear main y arreglar lo
                # que falla en la rama de un PR ya entregado: no son un bug nuevo. El test-writer intentaba revertir los 591 archivos del merge.
                if re.match(r"^\[[\w-]+#\d+\]", title) and "CI EN ROJO EN EL PR" not in body:
                    frozen, frozen_commit, nota = test_writer_phase(t, body, base)
                    log(f"test-writer {tid}: {nota}")
            issue = re.match(r"^\[([\w-]+)#(\d+)\]", title)
            roadmap = re.search(r"^ROADMAP: (\S+)$", body, re.M)
            closes = ""
            if issue:
                # 21-oct (auditoría de Horacio): Closes o Refs según lo que pida la issue (ver palabra_cierre)
                closes = palabra_cierre(issue.group(1), issue.group(2), spec=body, analisis=analisis)
                if closes.startswith("Refs"):
                    kb("comment", tid, f"[kiro-runner] el PR irá con Refs #{issue.group(2)} (no cierra la issue al mergear): "
                       + closes.split("\n", 1)[-1].strip(" _\n")[:600])
                    traza("cierre", "programador", "refs", issue=issue.group(2))
            elif roadmap:
                closes = f"Roadmap (Notion): {roadmap.group(1)}"
            # PR en borrador desde agent/* (decisión de Juan, 13-oct). Quedan en la rama local: "NO PR" en la tarjeta,
            # ~/pipeline/state/no-push o el freno stop-all.
            implement_flow(t, body, push=not bench and "NO PR" not in body, base=base,
                           closes=closes,
                           full=not bench,
                           f2p=bool(re.match(r"^\[[\w-]+#\d+\]", title)), frozen=frozen, frozen_commit=frozen_commit)
    except Exception:
        err = traceback.format_exc()[-1500:]
        log(f"error en {tid}: {err}")
        kb("block", tid, f"[kiro-runner] error: {err}", "--kind", "transient")
    finally:
        stop.set()
        if t.get("_slot"):
            soltar_slot(t["_slot"])
        with lock:
            running.pop(tid, None)


def rate_limited(tid):
    _, out = show(tid)
    return bool(re.search(r"rate.?limit|credentials are rate-limited|429", out[-4000:], re.I))


# ---------------------------------------------------------------- avisos de cierre
NOTIFIED = STATE / "notified.json"


def notify_transitions(all_tasks):
    """Un aviso por tarjeta cuando termina o se bloquea (también las que corrió otro proceso)."""
    try:
        seen = json.loads(NOTIFIED.read_text())
    except Exception:
        seen = {t["id"]: t.get("status") for t in all_tasks}  # primera vez: no avisar del historial
        NOTIFIED.write_text(json.dumps(seen))
        return
    changed = False
    for t in all_tasks:
        tid, st = t["id"], t.get("status")
        if t.get("assignee") not in BACK or seen.get(tid) == st:
            continue
        seen[tid] = st
        changed = True
        if st not in ("done", "blocked"):
            continue
        full, raw = show(tid)
        res = (full.get("result") or "").strip()
        if st == "done":
            if res.startswith("Sin impacto") or res.startswith("QA repetido (B89)") or t["title"].startswith("[spec "):
                # 7-nov (B89, rev2): una repetición de QA no es una entrega; el video y merge-auto ya avisan
                continue  # los "sin impacto" no interrumpen; las specs se ven en #specs-fischer
            canal = "revisiones-prs" if t["title"].startswith("[revisar") else "impacto-nova" if t["title"].startswith("[impacto") else "listos"
            notify(f"**Listo** · {label(t['title'])}\n{resumen_listo(res)}", canal)
        else:
            why = ""
            try:
                d = json.loads(raw[raw.index("{"):])
                for ev in reversed(d.get("events") or []):
                    if ev.get("kind") == "blocked":
                        p = ev.get("payload")
                        p = p if isinstance(p, dict) else json.loads(p) if str(p).startswith("{\"") else {"reason": str(p)}
                        why = str(p.get("reason") or "")
                        break
            except Exception:
                pass
            why = re.sub(r"^\[kiro-runner\]\s*", "", why)[:600]
            notify(f"**Bloqueada** · {label(t['title'])} (te necesita)\n{why or 'ver la tarjeta ' + tid}")
    if changed:
        NOTIFIED.write_text(json.dumps(seen))


MEM_MIN_MB = 2500   # MemAvailable mínima para arrancar una tarea nueva (las que corren siguen)
_mem_aviso = [0.0]


LOAD_MAX = 5   # load de 1 min: por encima no se arrancan tareas (Hostinger limita al 30% si se agotan los créditos)
TURBO_F = STATE / "cpu-turbo"   # creditos.py lo prende con créditos de sobra (>= 70%) y lo apaga antes de que se acaben (< 50%)
DRENAR_F = STATE / "drenar"     # para reiniciar el runner sin cortar tareas: no arranca nada nuevo, lo que corre termina
TURBO_CONCURRENCY, TURBO_LOAD_MAX = 10, 12   # 21-oct: /tmp liberado (16 GB) y un slot más de accounts
DESAFIADAS_MIG = set()   # tarjetas a las que ya se les insistió por una migración (ver DESAFIO_MIGRACION)
SPEC_CONCURRENCY = 3   # tarjetas [spec ...] (PO, solo lectura) en un carril aparte: no ocupan lugar del programador (17-oct)


def es_spec(t):
    return (t.get("title") or "").startswith("[spec ")


def limites():
    """(tareas a la vez, load máximo para arrancar una nueva): con turbo se usan los créditos de CPU acumulados (17-oct)."""
    turbo = TURBO_F.exists()
    lim = (TURBO_CONCURRENCY, TURBO_LOAD_MAX) if turbo else (CONCURRENCY, LOAD_MAX)
    # state/limites.json = {"turbo": [tareas, load], "normal": [tareas, load]} los cambia sin reiniciar el runner (21-oct)
    try:
        o = json.loads((STATE / "limites.json").read_text()).get("turbo" if turbo else "normal")
        if o and len(o) == 2:
            lim = (int(o[0]), float(o[1]))
    except Exception:
        pass
    return lim


def memoria_ok():
    """¿Hay recursos para arrancar una tarea nueva? Memoria disponible y carga de CPU."""
    if (STATE / "cpu-ahorro").exists() or DRENAR_F.exists():   # créditos bajos (creditos.py) o drenando: nada nuevo
        return False
    try:
        carga = float(Path("/proc/loadavg").read_text().split()[0])
    except Exception:
        carga = 0.0
    if carga > limites()[1]:
        if time.time() - _mem_aviso[0] > 1800:
            _mem_aviso[0] = time.time()
            log(f"carga alta ({carga:.1f} > {limites()[1]}): no arranco tareas nuevas hasta que baje")
        return False
    try:
        mi = dict(l.split(":", 1) for l in Path("/proc/meminfo").read_text().splitlines())
        disp = int(mi["MemAvailable"].split()[0]) // 1024
    except Exception:
        return True
    if disp >= MEM_MIN_MB:
        return True
    if time.time() - _mem_aviso[0] > 1800:
        _mem_aviso[0] = time.time()
        log(f"memoria baja ({disp} MB libres < {MEM_MIN_MB}): no arranco tareas nuevas hasta que se libere")
        notify(f"⚠️ VPS con poca memoria ({disp} MB libres): no arranco tareas nuevas hasta que bajen las que corren.", canal="infra")
    return False


# C) Reintento solo de las tarjetas bloqueadas por el entorno (una vez que pasó el problema): hasta 3 veces por tarjeta
REINTENTO_F = STATE / "reintentos-entorno.json"
REINTENTO_RE = re.compile(r"problema del entorno de pruebas|la línea base de .* salió vacía|no pude preparar|no pude crear el worktree|"
                          r"TimeoutExpired|MemoryError|ConnectionError|BrokenPipeError|OSError|Killed|push falló|gh pr create falló", re.I)
# 17-nov (plan v3 §2.7, C6): un push a un repo congelado (ruleset «Congelado: se trabaja en el monorepo») nunca va a pasar:
# no se reintenta. Y se mira solo el ÚLTIMO motivo de bloqueo (antes, txt[-3000:] del JSON: un «push falló» viejo o de un
# comentario desbloqueaba 3 veces una tarjeta que no tenía arreglo). En hermes, además, el rechazo del pre-push del monorepo
# («[guardia monorepo] BLOQUEADO: …», paquete A): con los mismos archivos vuelve a fallar igual.
REINTENTO_NO_RE = re.compile(r"(?i:congelado|repository rule violations)|Cannot (?:update|create)\b|\[guardia monorepo\]")
_ultimo_reintento = [0.0]


def ultimo_motivo_bloqueo(txt):
    """Motivo del último evento blocked/block_loop_detected de `kanban show --json` (como autoreparar.ultimo_motivo);
    si no hay eventos, el último comentario «BLOCKED: …» o last_failure_error. None si la salida no es JSON."""
    try:
        d = json.loads(txt[txt.index("{"):])
    except Exception:
        return None
    evs = sorted(enumerate(d.get("events") or []), key=lambda x: (int(x[1].get("created_at") or 0), x[0]))
    for _, e in reversed(evs):
        p = e.get("payload")
        if e.get("kind") in ("blocked", "block_loop_detected") and isinstance(p, dict) and p.get("reason"):
            return str(p["reason"])
    for c in reversed(d.get("comments") or []):
        if isinstance(c, dict) and str(c.get("body") or "").startswith("BLOCKED: "):
            return c["body"][len("BLOCKED: "):]
    return str((d.get("task") or {}).get("last_failure_error") or "")


def reintentar_bloqueadas_por_entorno():
    if time.time() - _ultimo_reintento[0] < 600 or not memoria_ok():
        return
    _ultimo_reintento[0] = time.time()
    try:
        cuenta = json.loads(REINTENTO_F.read_text())
    except Exception:
        cuenta = {}
    for prof in MAP.values():
        for t in tasks("blocked", prof):
            if not es_mia(t) or cuenta.get(t["id"], 0) >= 3:
                continue
            full, txt = show(t["id"])
            motivo = ultimo_motivo_bloqueo(txt)   # 17-nov (C6): solo el último motivo
            ult = motivo if motivo is not None else txt[-3000:]
            if REINTENTO_NO_RE.search(ult):
                continue
            if alcance_completo(repo_tarjeta(t)):
                # 14-nov (revisión del entorno de fun-api): como en gates_infra, sin las líneas que citan tests (FAIL…,
                # aviso>) ni los avisos [no-verificado]: un TestRedisConnection… en rojo desbloqueaba la tarjeta 3 veces
                # sin que el programador lo viera. El JSON de la tarjeta trae los saltos de línea escapados.
                ult = re.sub(r"(?m)^\[no-verificado\].*$", "", FUNAPI_NO_INFRA_RE.sub("", ult.replace("\\n", "\n").replace("\\t", "\t")))
            if not (REINTENTO_RE.search(ult) or INFRA_RE.search(ult)) or "no converge" in (ult if motivo is not None else ult[-1500:]):
                continue
            cuenta[t["id"]] = cuenta.get(t["id"], 0) + 1
            kb("comment", t["id"], f"[kiro-runner] se bloqueó por el entorno (servidor), no por el cambio: reintento automático "
               f"{cuenta[t['id']]}/3.")
            kb("unblock", t["id"])
            log(f"reintento por entorno {t['id']} ({cuenta[t['id']]}/3)")
            if cuenta[t["id"]] == 3:
                notify(f"⚠️ `{t['id']}` {label(t.get('title', ''))}: tercer reintento por fallas del servidor; si vuelve a fallar queda "
                       "bloqueada para revisarla a mano.", canal="infra")
    REINTENTO_F.write_text(json.dumps(cuenta))


def busy_workspaces(all_tasks):
    """Checkouts compartidos ocupados: tareas corriendo (de cualquier proceso) + benchmark/tanda nocturna."""
    with lock:
        mias = set(running)
        busy = set(running.values())
    # tarjetas corriendo en otro proceso (p. ej. --once): su ruta de kanban
    busy |= {str(t.get("workspace_path")) for t in all_tasks
             if t.get("status") == "running" and t["id"] not in mias and es_mia(t)}
    ps = run(["ps", "-eo", "args"])[1]
    if "noche.sh" in ps or "bench-run.sh" in ps:
        busy.add(str(SHARED["conversations"]))
    for name, path in SHARED.items():  # p. ej. una línea base de tests corriendo a mano sobre ese checkout
        if f"suite-regression.sh {path}" in ps or f"fctest-par.sh {name}" in ps:
            busy.add(str(path))
    return busy


def recover_orphans():
    """Si el servicio murió (p. ej. por memoria), sus tarjetas quedan 'running' sin nadie trabajándolas y
    bloquean los checkouts. Al arrancar se devuelven a la cola (salvo las que corre un --once vivo)."""
    ps = run(["ps", "-eo", "args"])[1]
    back = []
    for t in tasks("running"):
        if t.get("assignee") in BACK and es_mia(t) and f"--once {t['id']}" not in ps:
            rc, _ = kb("reclaim", t["id"])
            if rc == 0:
                back.append(label(t["title"]))
    if back:
        log(f"recuperé {len(back)} tarjetas huérfanas")
        notify("**Fischer** · me reinicié y retomo " + str(len(back)) + " tarea(s) que quedaron a medias:\n" + "\n".join(f"- {b}" for b in back))


_sin_impl_aviso = [0.0]


def tick():
    m = mode()
    (STATE / "mode").write_text(m)
    principal = es_principal()
    all_tasks = tasks() if principal else tasks("running")   # un satélite no baja todo el kanban por ssh cada minuto
    if principal:
        notify_transitions(all_tasks)   # el kanban es uno: el principal avisa también lo que terminan los satélites
    solo_pedidos = frenado() and SOLO_PEDIDOS_F.exists()
    if frenado() and not solo_pedidos:
        return  # freno único: no se toma nada nuevo (lo que corre termina pero no publica)
    if m == "kiro":
        for prof, kprof in MAP.items():
            for t in tasks("blocked", prof):
                if es_mia(t) and rate_limited(t["id"]):
                    kb("unblock", t["id"])
            if principal:
                for t in tasks("ready", prof):
                    kb("reassign", t["id"], kprof, "--reason", "modo Kiro")
        try:
            reintentar_bloqueadas_por_entorno()
        except Exception as e:
            log(f"reintentos por entorno: {str(e)[:150]}")
        busy = busy_workspaces(all_tasks)
        # 17-nov (plan v3 §4.6): fuera las congeladas (se bloquean una vez) y las del monorepo en pausa (quedan sin tomar)
        ready = []
        for t in tasks("ready"):
            if t.get("assignee") not in BACK or not es_mia(t):
                continue
            mb = mono_bloqueo(t)
            if mb == "congelada":
                bloquear_congelada(t)
            elif mb is None:
                ready.append(t)
        ready = sorted(ready, key=lambda t: (repo_prioritario(t), t.get("priority") or 0), reverse=True)
        for t in ready:
            if solo_pedidos and not t.get("title", "").startswith(("[pedido-", "[spec pedido-")) and not tarjeta_autorizada(t):
                continue
            with lock:
                specs_corriendo = sum(1 for r in running.values() if str(r).startswith("spec:"))
                if t["id"] in running:
                    continue
                if es_spec(t):
                    if specs_corriendo >= SPEC_CONCURRENCY:
                        continue
                elif len(running) - specs_corriendo >= limites()[0]:
                    continue
            if not hay_implementador():   # 18-oct: sin Claude ni Kiro, tomar tarjetas solo las hace fallar
                if time.time() - _sin_impl_aviso[0] > 1800:
                    _sin_impl_aviso[0] = time.time()
                    log("ninguna cuenta de Claude con cupo y Kiro sin créditos: no tomo tarjetas nuevas")
                break
            if not memoria_ok():
                break   # el VPS está corto de memoria: lo que corre sigue, lo nuevo espera al próximo tick
            ws = str(t.get("workspace_path"))
            slot = None
            if ws in SHARED_POR_RUTA:
                heavy = {p for r in SHARED for p in slots_de(r)}
                libres = [p for p in slots_de(SHARED_POR_RUTA[ws]) if p not in busy]
                if not libres or len(busy & heavy) >= MAX_HEAVY:
                    continue  # todos los slots de ese repo ocupados (o el tope de tareas fcdev): espera su turno
                slot = libres[0]
            elif ws in busy and not es_spec(t):
                continue  # ese checkout ya tiene una tarea: espera su turno (las specs solo leen ~/repos/ro: pueden ir juntas)
            with lock:
                running[t["id"]] = ("spec:" + ws) if es_spec(t) else (slot or ws)
            busy.add(slot or ws)
            threading.Thread(target=work, args=({**t, "_slot": slot},), daemon=True).start()
    # Modo claude: no se toma nada nuevo. 23-nov (trampa de coder y revisor): el principal ya no devuelve las tarjetas
    # listas a coder y revisor («modo Claude: cupo restablecido»): esos perfiles se jubilaron y nadie las despachaba.


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--once":
        # Ejecuta una sola tarjeta y sale (benchmark / pruebas con el pipeline en pausa)
        tid = sys.argv[2]
        full, _ = show(tid)
        running[tid] = str(full.get("workspace_path"))
        work({"id": tid, "title": full.get("title", ""), **full})
        sys.exit(0)
    log("kiro-runner iniciado")
    recover_orphans()
    while True:
        try:
            tick()
        except Exception:
            log("tick: " + traceback.format_exc()[-800:])
        time.sleep(60)
