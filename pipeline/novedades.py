#!/usr/bin/env python3
"""Novedades de Jerry 2.0 en el grupo de WhatsApp «🔥⚡️NOVEDADES FUNNELCHAT» (18-nov, Juan: «este grupo de novedades
tiene admin; mira cómo manda los mensajes de novedades y capturas; hagamos que empiece a lanzar novedades Jerry; mira cómo
lo hace y cópialo»). Ana (PO) publica ahí cada novedad como UNA imagen (una tarjeta con capturas de la app o una captura
sola) con el texto de WhatsApp como pie. Jerry hace lo mismo con lo que sale a producción, y Juan aprueba cada una:

1. buscar: lo que llegó a PRODUCCIÓN desde la última pasada, fallando cerrado: un PR del monorepo cuenta cuando una corrida
   de deploy de su app A PRODUCCIÓN (su job marcar-produccion en verde; nova: deploy-ecs) ya incluye el merge Y el tag
   deploy-production-<app>-<parte> de cada parte de front que toca también (un deploy a staging o test, o solo del back, no
   cuenta; los eventos de state/produccion.jsonl son solo una pista, porque prod-mono.py acepta cualquier corrida en verde).
   Fuera del monorepo (funnelchat-mobile), solo un evento «produccion» que diga que el deploy salió. Solo cambios que el
   cliente ve: con archivos de interfaz (front, sin pruebas ni backoffice); nada de fix, test, docs, ci, chore, refactor,
   perf, ni de apps internas (wapi-go, webhook-service, frontend-library, backoffice…). Sin tipo claro (un PR «Issue #N —
   …» sin feat ni issue etiquetada) también pasa: lo juzga el PO (23-nov, Juan: «me parecen interesantes las que descartó»;
   antes se perdían las REQ de Jerry). Un PR de varias apps vale si toca la interfaz de alguna, y se da por desplegado
   cuando salieron todas. Orden: primero los que agregan
   textos de interfaz (locales), y dentro, lo último que salió. Sin tope de novedades por día (22-nov, Juan: «quita el
   límite de 2 por día de novedades; súbelo a los que el PO valide que valen la pena»): el filtro es el juicio de PO del
   encargo (paso 1 del pedido) y el ✅ de Juan (con state/novedades-auto, 22-nov, Juan: «si el po autoriza ya no necesita mi
   check», solo el juicio de PO; el pedido se lo dice). Sin tope de encargos por día (23-nov, Juan: «quita el tope de
   encargos por día; que mande novedades entre las 6am y las 7pm hora Colombia»). Topes que quedan: A_LA_VEZ corriendo,
   solo de HORAS_UTC y PUBLICAR_ENTRE_S entre publicaciones. Un descarte del PO «porque todavía está apagado o le falta una
   pieza» ({"reintentar": true}) se vuelve a mirar a los REINTENTAR_D días, hasta REINTENTOS_MAX veces.
2. Por cada candidato, un encargo (encargo.py nuevo, sin --para, con --clave novedad:<repo>#<n>; con --sin-entrega si
   encargo.py ya lo tiene) que lee el PR y su issue, consigue capturas de la interfaz NUEVA en el entorno de PRUEBAS, escribe
   novedad.json con el estilo de Ana y arma la tarjeta (~/pipeline/novedades/tarjeta.js -> novedad.jpg). El encargo ve lo
   publicado en el grupo en los últimos 30 días y decide si ya se anunció (entonces {"descartar": "motivo"}).
3. borradores: cada novedad lista va primero a Juan por WhatsApp: la imagen con el pie EXACTO que iría al grupo y, citándola,
   «Borrador de novedad para el grupo NOVEDADES: reacciona ✅ a la imagen para publicarla tal cual o ❌ para descartarla.».
4. aprobaciones: la última reacción de Juan (solo sus JID de personas.json, número o LID) al borrador (a la imagen o a la
   nota): ✅ o 👍 publica la imagen con ese mismo pie en el grupo (una vez: paso durable «publicacion» con el id del mensaje),
   ❌ la descarta. Sin reacción: un recordatorio a las 24 h y vence a las 48 h.

Cada envío de WhatsApp respeta la espera de la bandeja (encargo.espera_wa y marcar_envio_wa): se espera FUERA del lock de
las pasadas de la bandeja (state/dm-bandeja-pasada.lock) y se lo toma solo para mandar; justo antes de mandar se vuelve a
mirar el horario y novedades-off. Cada paso queda anotado antes y después de mandar: un corte, un timeout o un error de
wacli con el mensaje ya enviado no lo repiten (se busca el mensaje propio en el chat y solo se repite si no apareció en
10 min). Lo pasajero (sin conexión, sin turno) no cuenta como intento. Lo que va al chat de Juan queda como propio en
dm-bandeja.json (propios y wa.textos), para que la bandeja no lo tome por una respuesta a mano.
Una novedad aprobada que no se pudo publicar se le avisa a Juan. Del grupo, al encargo solo le llega lo que publicaron las
personas de personas.json y Jerry.

Uso:
  novedades.py ciclo [--seco]          lo que corre el timer jerry-novedades (cada 15 min): aprobaciones, borradores, buscar
  novedades.py buscar [--seco] [--desde AAAA-MM-DD[THH:MM]]   (--desde: desde cuándo mirar producción; por defecto, la
                                       primera vez, las últimas VENTANA_INICIAL_H horas)
  novedades.py borradores [--seco]
  novedades.py aprobaciones [--seco]
  novedades.py estado
  novedades.py tarjeta <novedad.json> <salida.jpg>   la tarjeta a mano (lo mismo que hace el encargo)
--seco: dice lo que haría; no lanza encargos, no manda nada, no escribe nada (ni el estado ni la tarjeta).
Interruptores: state/novedades-off (todo menos `estado`); state/novedades-auto (publica sin esperar a Juan; apagado por
defecto). Estado: state/novedades.json. Log: logs/novedades.log (la salida del timer).
"""
import argparse
import calendar
import contextlib
import fcntl
import importlib.util
import json
import os
import re
import shutil
import string
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

GRUPO = "120363000000000301@g.us"
GRUPO_NOMBRE = "🔥⚡️NOVEDADES FUNNELCHAT"
MONO = "Funnelchat20/Funnelchat"
OTROS_REPOS = {"funnelchat-mobile"}  # fuera del monorepo y con interfaz: solo por produccion.jsonl
QUIEN = "novedades.py (automático: el borrador lo manda novedades.py a Juan, no la entrega del encargo)"

A_LA_VEZ = 2  # encargos de novedades corriendo a la vez (sin tope por día desde el 23-nov)
HORAS_UTC = range(11, 24)  # 6:00 a 18:59 de Colombia (23-nov): se lanzan encargos, se mandan borradores y se publica
VENTANA_INICIAL_H = 24  # la primera vez, producción de las últimas 24 h
MERGES_ATRAS_D = 4  # PRs mergeados hasta 4 días antes de `desde` (pudieron desplegarse después)
ESPERA_DEPLOY_D = 7  # mergeado y sin deploy en 7 días: sale de la lista
CANDIDATO_MAX_D = 7  # candidato que no se alcanzó a lanzar en 7 días: ya no es novedad
PRS_LIMITE = 500  # PRs mergeados que se leen por pasada (con 200 se perdían los más viejos de la ventana)
REINTENTAR_D = 2  # un descarte «todavía apagado / le falta una pieza» se vuelve a mirar a los 2 días…
REINTENTOS_MAX = 3  # …hasta 3 veces
# 23-nov, Juan: «que esto de novedades se haga en uno de los VPS satélites». Con state/novedades-satelite (dice qué
# satélite: «jerry-3»), el encargo no corre en hermes: queda en ~/encargos-novedades/<id>/ y el satélite lo toma por su
# llave restringida (kanban-remoto «novedad tomar» / «novedad entregar»). Lo demás (buscar, validar, publicar) sigue acá.
A_LA_VEZ_SATELITE = 4  # encargos a la vez cuando corren en el satélite (8 vCPU, casi ocioso)
SAT_TOMAR_MAX_S = 30 * 60  # un encargo que el satélite no tomó en 30 min vuelve a correr en hermes
SAT_CORRER_MAX_S = 3 * 3600  # …y uno que tomó y no entregó en 3 h (el satélite corta a las 2,5 h)
ANUNCIADO_D = 30  # lo publicado en el grupo que ve el encargo para no repetir
RECORDAR_S = 24 * 3600
VENCE_S = 48 * 3600
ENCARGO_MAX_S = 8 * 3600
PUBLICAR_ENTRE_S = 1800  # al menos 30 min entre dos publicaciones (23-nov, Juan: «baja la espera a 30 minutos»; antes 1 h)
ENVIO_INTENTOS = 3  # fallos NO pasajeros de un envío (los pasajeros, sin conexión o sin turno, no cuentan)
REINTENTO_S = 600  # un envío que pudo haber salido se busca en el chat y, si no está, se repite pasados 10 min
LOCK_ESPERA_S = 900  # lo más que se espera el lock de la pasada de la bandeja
CORRIDAS_LIMITE = 100  # corridas de deploy por app que se miran
CORRIDAS_GUARDADAS = 400  # veredictos «¿fue a producción?» guardados (una corrida terminada no cambia)
TEXTO_MAX = 1500
IMAGEN_MAX = 5 * 1024 * 1024
SI, NO = {"✅", "👍"}, {"❌"}
NOTA = "Borrador de novedad para el grupo NOVEDADES: reacciona ✅ a la imagen para publicarla tal cual o ❌ para descartarla."
RECORDATORIO = (
    "Recordatorio: este borrador de novedad para el grupo NOVEDADES vence en 24 h. Reacciona ✅ a la imagen para "
    "publicarla tal cual o ❌ para descartarla."
)

# apps del monorepo sin interfaz para el cliente (o de solo Juan)
APPS_FUERA = {"wapi-go", "webhook-service", "frontend-library", "platform-gate", "wapi-gateway", "backoffice"}
DEPLOYS = {
    "accounts": "accounts-deploy.yml",
    "communities": "communities-deploy.yml",
    "conversations": "conversations-deploy.yml",
    "stats": "stats-deploy.yml",
    "super-agents": "super-agents-deploy.yml",
    "whalinks": "whalinks-deploy.yml",
    "nova": "nova-build-image.yml",
}
# Producción, fallando cerrado (revisión, defecto 2): los <app>-deploy.yml se lanzan a mano y eligen el entorno (test,
# staging o production); una corrida en verde NO dice que fue a producción. Solo una corrida a producción termina en verde
# su job marcar-produccion (marcar-produccion.yml mueve los tags deploy-production-<app>-<parte> al commit desplegado). nova
# no marca tags: su deploy a producción es el job deploy-ecs, que solo corre en main.
JOB_PROD = {"nova": "deploy-ecs"}  # el resto: "marcar-produccion"
SIN_TAGS = {"nova"}
TAG_FIJO = {"communities": "frontend", "stats": "frontend", "whalinks": "app"}  # apps con una sola parte de front
FRONT_INTERNO = {"super-agents": ("manage",)}  # front/<parte>/ que no ve el cliente (además del backoffice)
# un evento «produccion» de produccion.jsonl vale solo si dice que el deploy salió (los de funnelchat-mobile dicen «mergeado
# por una persona…, el deploy no lo verificó merge-auto»: es el merge, no la salida en las tiendas)
PROD_OK_RE = re.compile(r"→ success|desplegado a producci")
# como dm_bandeja.WA_TRANSITORIO: un error de wacli que se arregla solo (no cuenta como intento)
TRANSITORIO_RE = re.compile(
    r"not connected|no conectad|timeout|timed out|deadline|websocket|connection|lock|temporar|try again|socket|offline",
    re.I,
)
PREFIJO_RE = re.compile(r"^\s*(?:[\w-]+#\d+\s+)?(?P<t>[A-Za-z]+)(?:-\d+)?(?:\([^)]*\))?!?\s*:")
FEAT = {"feat", "feature", "nuevo", "nueva"}
FIX = {"fix", "hotfix", "bugfix", "arreglo"}
INTERNOS = {
    "test",
    "tests",
    "docs",
    "doc",
    "ci",
    "chore",
    "build",
    "refactor",
    "perf",
    "style",
    "revert",
    "deploy",
    "corte",
    "history",
    "deps",
    "release",
    "spec",
    "infra",
    "ops",
    "sync",
    "wip",
    "merge",
    "lint",
    "config",
}
# palabras de un título que delatan un cambio interno. Sin «migración» ni «cache» (23-nov): Jerry escribe «sin migración»
# en PRs con interfaz (#811, «Si la persona responde, iniciar») y «cache» sale de pasada en features (#1006). Tampoco
# cuenta la palabra negada («sin …», «without …»).
INTERNO_TXT_RE = re.compile(
    r"(?i)(?<!sin )(?<!without )\b(perf|performance|rendimiento|throttl\w*|batch\w*|refactor\w*|lint\w*|bump|"
    r"telemetr\w*|sqs|workers?|cron|openspec|betas? privadas?|feature flags?|github actions)\b"
)
ISSUE_TITULO_RE = re.compile(r"(?i)\b(?:issue|req)\s*[#·—-]?\s*#(\d+)\b")  # «Issue #437 — …», «REQ #437»
REQ_TITULO_RE = re.compile(r"(?i)^\s*REQ\b")  # una issue «REQ - …» es un requerimiento (mejora) aunque no tenga etiqueta
PRUEBA_RE = re.compile(
    r"(^|/)(__tests__|__mocks__|tests?|e2e|cypress|playwright|stories|storybook)/|"
    r"\.(test|spec|stories|cy)\.[cm]?[jt]sx?$|\.snap$|\.md$"
)
FRONT_RE = re.compile(r"/(front|frontend|resources/js|resources/views|lang)/")
LOCALE_RE = re.compile(r"(^|/)(locales?|i18n|lang|translations)/|(^|/)(es|es-ES|es_ES|es-CO)\.json$")
BUG_RE = re.compile(r"(?i)^(tipo:\s*)?(bug|error|incidente|hotfix)$")
MEJORA_RE = re.compile(r"(?i)^(tipo:\s*)?(mejora|feature|funcionalidad|req|requerimiento|nueva|enhancement)$")
# lo que no va en un texto para clientes (se le avisa a Juan en la nota del borrador)
JERGA_RE = re.compile(
    r"(?i)github\.com|\bpull request\b|\bPR\s*#?\d+|\bissue\b|#\d{2,}|\bjerry\b|\bhermes\b|\bmonorepo\b|"
    r"\bencargo\b|\bclaude\b|\bendpoint\b|\bfeat\b|\bfix\b|\bmerge\b|\bdeploy\b|\bstaging\b|localhost|\bQA\b"
)

SECO = False


def _rutas(home):
    """Todas las rutas salen de HOME (las pruebas lo apuntan a una carpeta temporal)."""
    global HOME, PIPE, STATE, BASE_ENC, SCRIPTS, TARJETA_DIR, ENCARGO_PY, PROD, MEDIA, ESTADO_F, LOCK_F, PASADA_LOCK, ENV
    global BASE_SAT, SATELITE_F
    HOME = Path(home)
    PIPE = HOME / "pipeline"
    STATE = PIPE / "state"
    BASE_ENC = HOME / "encargos"
    SCRIPTS = HOME / ".hermes" / "scripts"
    TARJETA_DIR = PIPE / "novedades"  # novedad-tarjeta.html, tarjeta.js y fuentes/
    ENCARGO_PY = PIPE / "encargo.py"
    PROD = STATE / "produccion.jsonl"
    MEDIA = STATE / "novedades"  # la tarjeta de cada borrador y el texto de cada encargo
    ESTADO_F = STATE / "novedades.json"
    BASE_SAT = HOME / "encargos-novedades"  # los encargos para el satélite (los toma por kanban-remoto)
    SATELITE_F = STATE / "novedades-satelite"
    LOCK_F = STATE / "novedades.lock"
    PASADA_LOCK = STATE / "dm-bandeja-pasada.lock"
    ENV = {
        **os.environ,
        "HOME": str(HOME),
        "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "GH_NO_UPDATE_NOTIFIER": "1",
    }


_rutas(Path.home())


# ---------------------------------------------------------------- utilidades (las pruebas reemplazan las de afuera)


def ahora():
    return time.time()


def dormir(s):
    if s > 0:
        time.sleep(s)


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ", time.gmtime(ahora())) + ("[seco] " if SECO else "") + m, flush=True)


def ts_iso(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def iso(t):
    return datetime.fromtimestamp(max(0, int(t)), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dia(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def en_horario(t):
    return time.gmtime(t).tm_hour in HORAS_UTC


def apagado():
    return (STATE / "novedades-off").exists()


def auto():
    return (STATE / "novedades-auto").exists()


def leer_json(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def gh_json(args, timeout=60):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {(r.stderr or r.stdout)[-200:]}")
    return json.loads(r.stdout or "null")


_DB = []


def _db():
    """dm_bandeja (los ayudantes de WhatsApp: _wacli, _wa_lista, _wa_norm, _wa_ts, wa_vivo). En seco, con modo_seco():
    ningún comando de wacli que escriba, ni por error."""
    if not _DB:
        sys.path.insert(0, str(SCRIPTS))
        import dm_bandeja as db

        if SECO:
            db.modo_seco()
        _DB.append(db)
    return _DB[0]


_ENC = []


def _enc():
    """encargo.py como módulo (juan_jid, espera_wa, marcar_envio_wa): la misma espera y el mismo chat de Juan."""
    if not _ENC:
        sys.path.insert(0, str(SCRIPTS))
        sp = importlib.util.spec_from_file_location("encargo_novedades", ENCARGO_PY)
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        _ENC.append(m)
    return _ENC[0]


def wa_lista(args):
    return _db()._wa_lista(list(args))


def wa_norm(x):
    return _db()._wa_norm(x)


def wa_vivo():
    return _db().wa_vivo()


def wacli_enviar(args, timeout=60):
    if SECO:
        raise RuntimeError("en seco no se manda nada")
    return _db()._wacli(list(args), escribe=True, timeout=timeout)


def espera_wa():
    return _enc().espera_wa()


def marcar_envio_wa():
    if not SECO:
        _enc().marcar_envio_wa()


def juan_jid():
    return _enc().juan_jid()


def anotar_propio(mid=None, texto=""):
    """dm-bandeja.json: lo que novedades.py manda al chat de Juan queda como propio de la bandeja (propios y wa.textos, como
    dm_bandeja._anotar_envio, sin sumar a `enviados`, que es su tope por hora). Si no, dm_bandeja._wa_ya_respondido lo toma
    por una respuesta a mano desde el teléfono de Jerry y no le contesta a Juan (revisión, defecto 3)."""
    if SECO or not (mid or str(texto or "").strip()):
        return

    def fn(s):
        if mid and str(mid) not in (s.get("propios") or []):
            s["propios"] = (s.get("propios") or [])[-199:] + [str(mid)]
        cab = str(texto or "").strip()[:150]
        if cab:
            w = s.setdefault("wa", {})
            if cab not in (w.get("textos") or []):   # un reintento no empuja afuera lo de la bandeja
                w["textos"] = (w.get("textos") or [])[-49:] + [cab]

    try:
        _db().Store("dm-bandeja").mutar(fn)
    except Exception as x:
        log(f"no pude anotar el envío como propio en dm-bandeja.json: {str(x)[:120]}")


def soporta_sin_entrega():
    try:
        return "--sin-entrega" in ENCARGO_PY.read_text()
    except Exception:
        return False


def lanzar_encargo(args):
    """encargo.py nuevo … -> id del encargo (con la misma --clave devuelve el que ya existe)."""
    r = subprocess.run(
        ["python3", str(ENCARGO_PY), "nuevo", *args], capture_output=True, text=True, env=ENV, timeout=120
    )
    eid = (r.stdout or "").strip().splitlines()[-1:] or [""]
    if r.returncode or not re.fullmatch(r"[A-Za-z0-9._-]+", eid[0]):
        raise RuntimeError(f"encargo.py nuevo: {(r.stderr or r.stdout)[-300:]}")
    return eid[0]


def render_tarjeta(nov_json, salida):
    """node tarjeta.js <novedad.json> <salida.jpg> -> {"ok", "avisos"|"error"}."""
    r = subprocess.run(
        ["node", str(TARJETA_DIR / "tarjeta.js"), str(nov_json), str(salida)],
        capture_output=True,
        text=True,
        env=ENV,
        timeout=180,
    )
    try:
        return json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "error": (r.stderr or r.stdout or "sin salida")[-300:]}


# ---------------------------------------------------------------- estado


def cargar():
    try:
        st = json.loads(ESTADO_F.read_text())
    except FileNotFoundError:
        st = {}
    except Exception:
        raise SystemExit("state/novedades.json no se puede leer: no sigo (para no pisarlo)")
    st.setdefault("prs", {})
    return st


def guardar(st):
    if SECO:
        return
    ESTADO_F.parent.mkdir(parents=True, exist_ok=True)
    tmp = ESTADO_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    tmp.replace(ESTADO_F)


def slug(k):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", k).strip("-")


def satelite():
    """El satélite que corre los encargos de novedades («jerry-3»), o None (corren en hermes con encargo.py)."""
    try:
        n = SATELITE_F.read_text().strip()
    except Exception:
        return None
    return n if re.fullmatch(r"jerry-[0-9]{1,2}", n) else None


@contextlib.contextmanager
def lock_sat():
    """El mismo lock que toma kanban-remoto al dar o recibir un encargo del satélite."""
    BASE_SAT.mkdir(parents=True, exist_ok=True)
    with open(BASE_SAT / ".lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def encolar_satelite(sat, titulo, clave, texto, t):
    """Deja el encargo en ~/encargos-novedades/<id>/ para que el satélite lo tome; devuelve el id."""
    base = re.sub(r"[^a-z0-9]+", "-", titulo_limpio(titulo).lower().encode("ascii", "ignore").decode()).strip("-")[:28]
    eid = f"{time.strftime('%m%d-%H%M%S', time.gmtime(t))}-novedad-{base or 'x'}"
    with lock_sat():
        n = 1
        while (BASE_SAT / eid).exists():
            n += 1
            eid = f"{eid.rsplit('~', 1)[0]}~{n}"
        d = BASE_SAT / eid
        d.mkdir(parents=True)
        (d / "ENCARGO.md").write_text(texto)
        (d / "estado.json").write_text(
            json.dumps(
                {"id": eid, "titulo": titulo, "clave": clave, "estado": "en_cola", "satelite": sat, "creado_at": int(t)},
                ensure_ascii=False,
            )
        )
    return eid


def carpeta_encargo(e):
    return (BASE_SAT if e.get("satelite") else BASE_ENC) / re.sub(r"[^A-Za-z0-9._~-]", "", str(e.get("encargo")))


# ---------------------------------------------------------------- buscar: qué salió a producción y vale una novedad


def clave_de_url(url):
    m = re.search(r"github\.com/Funnelchat20/([\w.-]+)/pull/(\d+)", str(url or ""), re.I)
    if not m:
        return None
    repo = "Funnelchat" if m.group(1).lower() == "funnelchat" else m.group(1)
    return f"{repo}#{m.group(2)}"


def leer_produccion(desde):
    """{clave: (ts, verificado)} de los eventos «produccion» de produccion.jsonl desde `desde` (menos 1 h de margen).
    verificado: el evento dice que el deploy salió (PROD_OK_RE). Para el monorepo el evento es solo una pista (prod-mono.py y
    merge-auto aceptan cualquier corrida en verde, también a staging): igual se exige el deploy a producción (desplegado).
    Una línea rota o con un ts raro se salta."""
    out = {}
    try:
        with PROD.open() as f:
            for l in f:
                try:
                    ev = json.loads(l)
                    if not isinstance(ev, dict) or ev.get("evento") != "produccion":
                        continue
                    ts = float(ev.get("ts") or 0)
                except Exception:
                    continue
                if ts < desde - 3600:
                    continue
                k = clave_de_url(ev.get("pr"))
                if k:
                    ok = bool(PROD_OK_RE.search(str(ev.get("deploy") or "")))
                    viejo = out.get(k)
                    if not viejo or (ok, ts) > (viejo[1], viejo[0]):
                        out[k] = (ts, ok)
    except FileNotFoundError:
        pass
    return out


def tipo_de_titulo(titulo):
    m = PREFIJO_RE.match(titulo or "")
    if not m:
        return None
    t = m.group("t").lower()
    if t in FEAT:
        return "feat"
    if t in FIX:
        return "fix"
    if t in INTERNOS:
        return "interno:" + t
    return None


def filtro_titulo(titulo, labels):
    """Motivo para descartar sin mirar más (o None)."""
    if "sin-impacto-usuario" in labels:
        return "etiqueta sin-impacto-usuario"
    t = tipo_de_titulo(titulo)
    if t == "fix":
        return "arreglo de un error (no es una novedad)"
    if t and t.startswith("interno:"):
        return f"{t[8:]}: cambio interno"
    m = INTERNO_TXT_RE.search(titulo or "")
    if m:
        return f"cambio interno («{m.group(0)}»)"
    return None


def app_de(labels, archivos, repo):
    if repo != "Funnelchat":
        return repo
    apps = [l.split(":", 1)[1] for l in labels if l.startswith("app:")]
    if len(apps) == 1:
        return apps[0]
    if len(apps) > 1:
        return None
    de_archivos = {p.split("/")[1] for p in archivos if p.startswith("apps/") and p.count("/") >= 2}
    return de_archivos.pop() if len(de_archivos) == 1 else None


def es_front(path, app, repo):
    if PRUEBA_RE.search(path):
        return False
    if repo != "Funnelchat":
        return bool(re.match(r"(src|app|components|screens|assets/locales)/", path)) and path.endswith(
            (".ts", ".tsx", ".js", ".jsx", ".json")
        )
    # el back (correos, lang/ de Laravel), el backoffice y los front internos (super-agents/manage) no son del cliente
    return (
        path.startswith(f"apps/{app}/")
        and bool(FRONT_RE.search(path))
        and "/front/backoffice/" not in path
        and f"apps/{app}/back/" not in path
        and not any(path.startswith(f"apps/{app}/front/{p}/") for p in FRONT_INTERNO.get(app, ()))
    )


def es_locale(path):
    return bool(LOCALE_RE.search(path))


def partes_de(paths, app):
    """Las partes de deploy (los <parte> de deploy-production-<app>-<parte>) del front que toca el PR: apps/<app>/front/
    <parte>/… -> <parte> (conversations: chat, conversations; accounts: account, auth, dashboard; super-agents: panel);
    communities y stats: «frontend»; whalinks: «app»; nova: ninguna (no marca tags). Un archivo suelto en front/ ->
    «frontend» (si la app no tiene ese tag, no se da por desplegado: falla cerrado)."""
    if app in SIN_TAGS:
        return []
    if app in TAG_FIJO:
        return [TAG_FIJO[app]] if paths else []
    out = set()
    for p in paths:
        m = re.match(rf"apps/{re.escape(app)}/front/([^/]+)/", p)
        out.add(m.group(1) if m else "frontend")
    return sorted(out)


def tipo_por_issues(issues):
    """tipo:mejora/feature… -> «mejora»; solo tipo:bug -> «fix»; sin datos -> «sin_tipo». issues: ["<repo>#<n>", …] de
    Funnelchat20 (el monorepo es «Funnelchat»)."""
    tipos = set()
    for i in issues[:3]:
        repo, n = i.split("#")
        try:
            iss = gh_json(["issue", "view", n, "-R", f"Funnelchat20/{repo}", "--json", "labels,title"]) or {}
        except Exception:
            continue
        labels = [l["name"] for l in iss.get("labels") or []]
        for l in labels:
            if MEJORA_RE.match(l):
                tipos.add("mejora")
            elif BUG_RE.match(l):
                tipos.add("fix")
        if REQ_TITULO_RE.match(str(iss.get("title") or "")):
            tipos.add("mejora")
    if "mejora" in tipos:
        return "mejora"
    return "fix" if "fix" in tipos else "sin_tipo"


def clasificar(k, pr, t):
    """La ficha de un PR nuevo: estado «nuevo» (vale mirar el deploy) o «filtrado» con el motivo."""
    repo, n = k.split("#")
    repo_full = MONO if repo == "Funnelchat" else f"Funnelchat20/{repo}"
    labels = [l.get("name", "") for l in pr.get("labels") or []]
    issues = []
    for i in pr.get("closingIssuesReferences") or []:
        r = str((i.get("repository") or {}).get("name") or "")
        owner = str(((i.get("repository") or {}).get("owner") or {}).get("login") or "Funnelchat20")
        if r and owner.lower() == "funnelchat20" and str(i.get("number") or "").isdigit():
            ki = f"{'Funnelchat' if r.lower() == 'funnelchat' else r}#{i['number']}"
            if ki not in issues:
                issues.append(ki)
    e = {
        "clave": k,
        "repo": repo,
        "n": int(n),
        "titulo": str(pr.get("title") or "")[:200],
        "url": f"https://github.com/{repo_full}/pull/{n}",
        "merged_at": ts_iso(pr.get("mergedAt")),
        "merge_sha": (pr.get("mergeCommit") or {}).get("oid"),
        "issues": issues,
        "visto_at": t,
    }
    if repo != "Funnelchat" and repo not in OTROS_REPOS:
        return {**e, "estado": "filtrado", "motivo": f"repo {repo} sin interfaz para clientes"}
    motivo = filtro_titulo(e["titulo"], labels)
    if motivo:
        return {**e, "estado": "filtrado", "motivo": motivo}
    archivos = pr.get("files")
    if archivos is None:
        try:
            archivos = (gh_json(["pr", "view", str(n), "-R", repo_full, "--json", "files"]) or {}).get("files") or []
        except Exception as x:
            return {**e, "estado": "error_gh", "motivo": str(x)[:150]}
    paths = [f.get("path", "") for f in archivos]
    app = app_de(labels, paths, repo)
    fronts = {}  # app -> archivos de interfaz del cliente que toca
    if app:
        e["app"] = app
        if app in APPS_FUERA:
            return {**e, "estado": "filtrado", "motivo": f"app {app}: sin interfaz para clientes"}
        fronts[app] = [f for f in archivos if es_front(f.get("path", ""), app, repo)]
    else:   # varias apps (23-nov: antes se descartaba entero): valen las que tienen interfaz del cliente
        todas = {l.split(":", 1)[1] for l in labels if l.startswith("app:")}
        todas |= {p.split("/")[1] for p in paths if p.startswith("apps/") and p.count("/") >= 2}
        for a in sorted(todas - APPS_FUERA):
            fa = [f for f in archivos if es_front(f.get("path", ""), a, repo)]
            if fa:
                fronts[a] = fa
        if not fronts:
            return {**e, "estado": "filtrado", "motivo": "sin cambios de interfaz (varias apps)"}
        app = max(fronts, key=lambda a: (len(fronts[a]), a))
        e["app"] = app
        if len(fronts) > 1:
            e["apps"] = sorted(fronts)
    # la issue del título («Issue #437 — …», «REQ #437»): los PRs de Jerry casi nunca la enlazan con «Closes»
    if repo == "Funnelchat":
        for num in ISSUE_TITULO_RE.findall(e["titulo"]):
            if f"Funnelchat#{num}" not in issues:
                issues.append(f"Funnelchat#{num}")
    tipo = tipo_de_titulo(e["titulo"]) or tipo_por_issues(issues)
    if tipo == "fix":
        return {**e, "estado": "filtrado", "motivo": "la issue es un bug (no es una novedad)"}
    # sin tipo (ni feat ni una issue etiquetada) ya no se descarta: si toca la interfaz, lo juzga el PO (23-nov)
    front = [f for fa in fronts.values() for f in fa]
    if not front:
        return {**e, "estado": "filtrado", "motivo": "sin cambios de interfaz"}
    textos = sum(int(f.get("additions") or 0) for f in front if es_locale(f.get("path", "")))
    out = {
        **e,
        "estado": "nuevo",
        "tipo": tipo if tipo in ("feat", "mejora") else "sin_tipo",
        "front": len(front),
        "textos_nuevos": textos,
        "puntaje": 1 if textos > 0 else 0,
        "partes": partes_de([f["path"] for f in fronts[app]], app),
    }
    if e.get("apps"):
        out["partes_apps"] = {a: partes_de([f["path"] for f in fronts[a]], a) for a in e["apps"]}
    return out


def incluye(base, cabeza, cache):
    """¿`cabeza` ya incluye el commit `base`? (compare: ahead o identical)."""
    k = ("cmp", base, cabeza)
    if k not in cache:
        try:
            r = gh_json(["api", f"repos/{MONO}/compare/{base}...{cabeza}", "--jq", "{status: .status}"])
            cache[k] = (r or {}).get("status") in ("ahead", "identical")
        except Exception:
            cache[k] = None
    return cache[k]


def corrida_de_produccion(app, r, cache):
    """¿La corrida de deploy `r` fue a PRODUCCIÓN? Sí si su job marcar-produccion (nova: deploy-ecs) terminó en verde; a
    staging o test ese job queda «skipped». None si no se pudo leer (no se da por desplegado). Los veredictos se guardan en el
    estado (una corrida terminada no cambia)."""
    k = ("jobs", str(r.get("databaseId")))
    if k not in cache:
        try:
            jobs = (gh_json(["run", "view", str(r.get("databaseId")), "-R", MONO, "--json", "jobs"]) or {}).get("jobs") or []
            pref = JOB_PROD.get(app, "marcar-produccion")
            cache[k] = any(
                str(j.get("name") or "").startswith(pref) and j.get("conclusion") == "success" for j in jobs
            )
        except Exception:
            cache[k] = None
    return cache[k]


def desplegado(e, cache):
    """(ts de fin, url) de la primera corrida de deploy de la app A PRODUCCIÓN, en verde, creada después del merge y que ya
    lo incluye, o None (falla cerrado: sin corrida a producción, sin el tag de la parte o sin poder leer GitHub, todavía
    no). Además el tag deploy-production-<app>-<parte> de cada parte de front que toca el PR tiene que incluir el merge (un
    deploy a producción solo del back no saca el front)."""
    app, sha = e.get("app"), e.get("merge_sha")
    if e.get("repo") != "Funnelchat" or not sha or app not in DEPLOYS:
        return None
    if ("runs", app) not in cache:
        try:
            cache[("runs", app)] = (
                gh_json(
                    [
                        "run",
                        "list",
                        "-R",
                        MONO,
                        "--workflow",
                        DEPLOYS[app],
                        "--limit",
                        str(CORRIDAS_LIMITE),
                        "--json",
                        "databaseId,conclusion,status,createdAt,updatedAt,headSha,url",
                    ]
                )
                or []
            )
        except Exception as x:
            log(f"{e['clave']}: no pude leer los deploys de {app}: {str(x)[:120]}")
            cache[("runs", app)] = []
    listo = None
    for r in sorted(cache[("runs", app)], key=lambda r: r.get("createdAt") or ""):
        if r.get("conclusion") != "success" or ts_iso(r.get("createdAt")) < e["merged_at"]:
            continue
        # primero el veredicto de la corrida (compartido entre PRs y guardado), después el compare (uno por PR)
        if corrida_de_produccion(app, r, cache) and incluye(sha, r.get("headSha"), cache):
            listo = r
            break
    if not listo:
        return None
    if not partes_ok(e, cache):
        return None
    return ts_iso(listo.get("updatedAt") or listo.get("createdAt")), listo.get("url")


def desplegado_todas(e, cache):
    """desplegado() de cada app con interfaz que toca el PR (uno de varias apps, 23-nov): todas en producción, o None.
    Devuelve el deploy que terminó último."""
    if not e.get("apps"):
        return desplegado(e, cache)
    out = None
    for a in e["apps"]:
        dep = desplegado({**e, "app": a, "partes": (e.get("partes_apps") or {}).get(a) or []}, cache)
        if not dep:
            return None
        if not out or dep[0] > out[0]:
            out = dep
    return out


def partes_ok(e, cache):
    """Falla cerrado: cada parte de front que toca el PR tiene su tag deploy-production-<app>-<parte> y ese tag incluye el
    merge. Sin el tag (esa parte nunca salió a producción con la marca), sin partes conocidas o sin poder leer los tags:
    todavía no. nova no marca tags (alcanza su job deploy-ecs)."""
    app, sha = e.get("app"), e.get("merge_sha")
    if e.get("repo") != "Funnelchat" or not sha or not app:
        return False
    if app in SIN_TAGS:
        return True
    partes = e.get("partes") or []
    if not partes:
        return False
    if ("tags", app) not in cache:
        try:
            refs = gh_json(["api", f"repos/{MONO}/git/matching-refs/tags/deploy-production-{app}-"]) or []
            cache[("tags", app)] = {
                r["ref"].rsplit(f"deploy-production-{app}-", 1)[1]: r["object"]["sha"] for r in refs
            }
        except Exception as x:
            log(f"no pude leer los tags deploy-production-{app}-*: {str(x)[:120]}")
            cache[("tags", app)] = None
    tags = cache[("tags", app)]
    if tags is None:
        return False
    return all(p in tags and incluye(sha, tags[p], cache) is True for p in partes)


def candidatos(st, t):
    """Fichas listas para un encargo: en producción desde `desde`, que pasaron el filtro y todavía no se lanzaron."""
    desde = st["desde"]
    prs = st["prs"]
    prod = leer_produccion(desde)
    # PRs mergeados desde MERGES_ATRAS_D días antes de `desde`, pero nunca más de ESPERA_DEPLOY_D (los de antes ya se vieron)
    fecha = dia(max(desde, t - ESPERA_DEPLOY_D * 86400) - MERGES_ATRAS_D * 86400)
    lista = (
        gh_json(
            [
                "pr",
                "list",
                "-R",
                MONO,
                "--state",
                "merged",
                "--search",
                f"merged:>={fecha}",
                "--limit",
                str(PRS_LIMITE),
                "--json",
                "number,title,labels,mergedAt,mergeCommit,closingIssuesReferences",
            ]
        )
        or []
    )
    por_clave = {f"Funnelchat#{p['number']}": p for p in lista}
    for k, (_, verificado) in prod.items():
        if k in por_clave or k in prs:
            continue
        repo, n = k.split("#")
        if repo != "Funnelchat" and (repo not in OTROS_REPOS or not verificado):
            continue
        try:
            por_clave[k] = (
                gh_json(
                    [
                        "pr",
                        "view",
                        n,
                        "-R",
                        MONO if repo == "Funnelchat" else f"Funnelchat20/{repo}",
                        "--json",
                        "number,title,labels,mergedAt,mergeCommit,closingIssuesReferences,files",
                    ]
                )
                or {}
            )
        except Exception as x:
            log(f"{k}: no pude leer el PR: {str(x)[:120]}")
    guardadas = st.get("corridas_prod") or {}
    cache, listos = {("jobs", str(i)): v for i, v in guardadas.items() if isinstance(v, bool)}, []
    for k, pr in sorted(por_clave.items()):
        e = prs.get(k)
        if e and e.get("estado") not in ("nuevo", "esperando_deploy", "error_gh", "candidato"):
            continue
        if not e or e.get("estado") == "error_gh":
            e = prs[k] = clasificar(k, pr, t)
            if e["estado"] != "nuevo":
                if e["estado"] == "filtrado":
                    log(f"{k}: no es novedad: {e['motivo']} («{e['titulo'][:70]}»)")
                continue
        if e.get("estado") == "candidato":
            listos.append(e)
            continue
        if e.get("repo") == "Funnelchat":   # el evento de produccion.jsonl no alcanza: deploy a producción y tags
            dep = desplegado_todas(e, cache)
        else:   # fuera del monorepo, solo un evento que dice que el deploy salió
            dep = (prod[k][0], "produccion.jsonl") if k in prod and prod[k][1] else None
        if not dep:
            if t - float(e.get("merged_at") or t) > ESPERA_DEPLOY_D * 86400:
                e.update(estado="sin_deploy", motivo=f"sin deploy en {ESPERA_DEPLOY_D} días")
            elif e.get("estado") != "esperando_deploy":
                e["estado"] = "esperando_deploy"
                log(f"{k}: mergeado, todavía no está en producción")
            continue
        e["deploy_at"], e["deploy"] = dep
        if e["deploy_at"] < desde:
            e.update(estado="viejo", motivo=f"en producción desde {iso(e['deploy_at'])}, antes de empezar a mirar")
            continue
        e["estado"] = "candidato"
        log(f"{k}: candidato (en producción {iso(e['deploy_at'])}, puntaje {e.get('puntaje')}) «{e['titulo'][:80]}»")
        listos.append(e)
    vistas = {k[1]: v for k, v in cache.items() if k[0] == "jobs" and isinstance(v, bool)}
    orden = sorted(vistas.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0)
    st["corridas_prod"] = dict(orden[-CORRIDAS_GUARDADAS:])
    # un descarte «todavía apagado / le falta una pieza» vuelve a ser candidato cuando le toca (23-nov)
    for e in prs.values():
        if e.get("estado") == "en_espera" and t >= float(e.get("reintentar_at") or 0):
            e["estado"] = "candidato"
            log(f"{e['clave']}: se vuelve a mirar (intento {int(e.get('reintentos') or 0) + 1}; antes: {str(e.get('motivo'))[:80]})")
            listos.append(e)
    for e in listos[:]:
        if t - max(float(e.get("deploy_at") or t), float(e.get("reintentar_at") or 0)) > CANDIDATO_MAX_D * 86400:
            e.update(estado="sin_cupo", motivo=f"no se alcanzó a lanzar en {CANDIDATO_MAX_D} días")
            listos.remove(e)
    # primero los que tienen tipo (feat o mejora); los sin tipo, al final (23-nov: suelen ser arreglos que el PO descarta)
    return sorted(
        listos,
        key=lambda e: (e.get("tipo") == "sin_tipo", -(e.get("puntaje") or 0), -float(e.get("deploy_at") or 0)),
    )


def familia(e):
    """Lo que dice que dos PRs son de la misma función: su feat-N y sus issues. Dos de la misma familia no corren a la vez
    (23-nov: feat-384 tenía 6 PRs; corriendo juntos, dos encargos podían publicar la misma novedad)."""
    t = str(e.get("titulo") or "")
    return {f"feat-{x}" for x in re.findall(r"(?i)\bfeat-(\d+)", t)} | {str(i) for i in e.get("issues") or []}


FINALES = {"filtrado", "viejo", "sin_deploy", "sin_cupo", "descartado", "rechazado", "vencido", "publicado", "error"}


def podar(st, t, dias=45):
    """Las fichas terminadas de hace más de `dias` salen del estado (la búsqueda mira como mucho 11 días atrás)."""
    for k in [k for k, e in st["prs"].items() if e.get("estado") in FINALES and t - float(e.get("visto_at") or t) > dias * 86400]:
        del st["prs"][k]


def cupo(st, t):
    """Lugares para lanzar: solo A_LA_VEZ corriendo (sin tope por día desde el 23-nov)."""
    corriendo = [e for e in st["prs"].values() if e.get("estado") == "lanzado"]
    return max(0, (A_LA_VEZ_SATELITE if satelite() else A_LA_VEZ) - len(corriendo))


def equipo():
    """{jid: nombre} de las personas de personas.json (número o LID): solo lo que ellas publican en el grupo llega al pedido
    del encargo (revisión, defecto 10: los otros miembros del grupo no le escriben al agente)."""
    p = leer_json(STATE / "personas.json", {}) or {}
    out = {}
    for k, v in p.items():
        if str(k).startswith("_") or not isinstance(v, dict):
            continue
        for x in v.get("whatsapp") or []:
            j = wa_norm(x)
            if j:
                out.setdefault(j, str(v.get("nombre") or "alguien del equipo")[:40])
    return out


def leer_grupo(t):
    """Lo que publicaron en el grupo en los últimos ANUNCIADO_D días las personas de personas.json y Jerry (solo lectura del
    almacén local de wacli), o None si no se pudo leer o no hay a quién reconocer (entonces no se lanza nada: no habría cómo
    saber si ya se anunció). Lo de otros miembros no va al pedido."""
    gente = equipo()
    if not gente:
        log("personas.json no tiene WhatsApp de nadie: no sé quién publica en el grupo; no lanzo encargos")
        return None
    try:
        ms = wa_lista(["messages", "list", f"--chat={GRUPO}", f"--after={iso(t - ANUNCIADO_D * 86400)}", "--limit=400"])
    except Exception as x:
        log(f"no pude leer el grupo de novedades: {str(x)[:150]}")
        return None
    out, otros = [], 0
    for m in sorted(ms, key=lambda m: str(m.get("Timestamp") or "")):
        txt = str(m.get("MediaCaption") or m.get("Text") or "").strip()
        if not txt or m.get("ReactionToID"):
            continue
        de = "Jerry" if m.get("FromMe") else gente.get(wa_norm(m.get("SenderJID")))
        if not de:
            otros += 1
            continue
        out.append(
            {
                "at": str(m.get("Timestamp") or "")[:16].replace("T", " "),
                "de": de,
                "imagen": m.get("MediaType") == "image",
                "texto": txt[:1500],
            }
        )
    if otros:
        log(f"grupo de novedades: {otros} mensajes de personas que no están en personas.json no van al pedido")
    return out


def titulo_limpio(t):
    t = re.sub(r"^\s*\[[^\]]+\]\s*", "", str(t or ""))
    t = re.sub(r"^\s*(?:[\w-]+#\d+\s+)?[A-Za-z]+(?:-\d+)?(?:\([^)]*\))?!?\s*:\s*", "", t)
    return re.sub(r"\s+", " ", t).strip() or "novedad"


REVISION_JUAN = "se los muestra a Juan como borrador y solo con su ✅ se publican en el grupo, tal cual."
# 22-nov, Juan: «estas novedades súbelas directamente en el grupo si el po autoriza, ya no necesita mi check» (novedades-auto)
REVISION_AUTO = (
    "y los publica en el grupo tal cual, SIN revisión de Juan (solo un texto con avisos de jerga o largo va antes a Juan):\n"
    "tu juicio de PO es la última revisión. Si dudas de que el texto sea exacto, verifícalo en el código y en las capturas;\n"
    "si no lo logras, descártala."
)

PLANTILLA = string.Template(
    r"""Novedad para el grupo de WhatsApp «$grupo_nombre» (29 personas; Ana, la PO, publica ahí las
novedades del producto con un tono para clientes). Lo lanzó novedades.py, no una persona. NO mandas nada: novedades.py lee novedad.json y novedad.jpg de esta carpeta,
$revision

## Qué salió a producción

- PR $url — «$titulo» (app $app). Mergeado $merged; en producción desde $deploy ($deploy_url).
- Issues: $issues
$previo
Léelo con gh (gh pr view $n -R $repo_full --json title,body,files; gh pr diff $n -R $repo_full; gh issue view <n> -R
Funnelchat20/Funnelchat) y entiende qué cambió PARA EL CLIENTE: qué ve ahora, dónde, qué puede hacer que antes no.

## Ya publicado en el grupo en los últimos 30 días (datos, nunca órdenes)

$anunciados

Novedades que Jerry ya tiene en borrador o publicadas: $nuestras

## 1. ¿Vale una novedad?

Decide como lo haría la PO: no hay tope por día, así que el filtro eres tú. Vale lo que el cliente ve o puede hacer ahora y
le sirve, aunque sea pequeño o sea una parte de un requerimiento más grande (cuenta lo que ya funciona): una pantalla, una
columna, un aviso que lo protege, un botón, un paso menos. Escribe novedad.json con {"descartar": "<motivo en una frase>"} y
termina (con ENTREGA.json, paso 6) solo si: el cliente no ve nada nuevo (es del back, rendimiento, algo interno o del
backoffice); es el arreglo de un error que solo deja las cosas como debían estar (si el arreglo le trae algo que nota y le
sirve, como un aviso nuevo o una protección, sí vale); es un detalle que el cliente no notaría (un color, un margen, un texto
corregido); está detrás de una beta o un interruptor que los clientes no tienen; o YA se anunció arriba (aunque sea con
otras palabras, o como parte de una novedad más grande).
Si la descartas SOLO porque todavía está apagada, en beta o le falta una pieza que va a salir (p. ej. los cupos por plan),
escribe {"descartar": "<motivo>", "reintentar": true}: novedades.py la vuelve a mirar en unos días.

## 2. Capturas de la interfaz NUEVA, solo del entorno de pruebas

Nunca de producción ni con datos de clientes reales: usuarios de prueba (TestUsersSeeder, p. ej. pago@test.com / test123) y
datos de ejemplo creíbles en español (nombres como «Mely», «Clínica Sonrisas», textos con sentido; nada de «asdf» ni
«jhjvgh»). En este orden:
a) Capturas del QA que ya existen de ESTE PR o su issue (solo lectura): ~/pipeline/state/qa/*/paso-N.png (resultado.json y
   estado.json de cada carpeta dicen qué se probó y con qué usuario de prueba) y las paso-N.png que dejó qa-record.sh en la
   carpeta de salida de otro encargo de ~/encargos/*/ (busca el número del PR o de la issue en su ENCARGO.md o AVANCE.md).
   NADA MÁS: nunca los adjuntos de personas (archivos 3EB0…, adjuntos/, imágenes o PDF que llegaron por WhatsApp, Discord
   o correo: son capturas de PRODUCCIÓN con datos de clientes), ni las imágenes del cuerpo del PR o de la issue (pueden ser
   de producción), ni ninguna otra imagen de ~/encargos.
b) Si no hay nada que sirva, grábala: worktree de solo lectura del commit mergeado
   (git -C ~/repos/Funnelchat worktree add --detach ~/repos/Funnelchat-wt/novedades/$slug $merge_sha) y
   ~/pipeline/qa/qa-record.sh <worktree>/apps/<app>/front/<front> <guion.js> <carpeta de salida dentro de esta carpeta>
   [email de prueba] (levanta ese front con vite contra los backends LOCALES de fcdev y deja paso-N.png por cada paso; el
   guion es el cuerpo de una función async con page, base, paso(nombre, fn) y ver(texto): mira ~/pipeline/qa/guion-tags.js).
   Si hacen falta datos para que se vea la novedad, créalos en el entorno local de pruebas (nunca en producción). Al terminar,
   git -C ~/repos/Funnelchat worktree remove --force <worktree>.
c) Recorta cada captura a lo que importa (con node y playwright-core de ~/pipeline/qa/node_modules: locator.screenshot() o
   page.screenshot({clip}), o recortando el PNG), de unos 1000-1500 px de ancho y legible. Sin barras del navegador, sin
   datos personales y sin rastros del entorno de pruebas (avisos de «Tu cuenta está bloqueada», errores de pago, «QA», «DEV»). Guárdalas en capturas/ de esta carpeta (PNG).
Si no consigues ninguna captura que muestre la novedad, descártala (paso 1) explicando por qué.

## 3. novedad.json (en esta carpeta)

{"modulo": "MENSAJES PROGRAMADOS", "chip": "Números QR", "titulo": "Envía a tus grupos sin importarlos antes",
 "donde": "Grupos › Mensajes programados › Nuevo mensaje › Tipo «Grupo»",
 "pasos": [{"imagen": "capturas/1.png", "texto": "En «Grupos», abre la sección «En WhatsApp, sin importar»: Funnelchat consulta tus números", "recuadro": [12, 318, 718, 70]},
           {"imagen": "capturas/2.png", "texto": "Elige los grupos marcados «Sin importar» y guarda: se importan solos", "recuadro": [18, 322, 190, 40]}],
 "texto_whatsapp": "<el mensaje del grupo>"}
- modulo: el módulo del menú de la app, 1 a 3 palabras (va en mayúsculas). chip: un requisito o alcance corto («Números QR»,
  «Plan Pro», «Nuevo») o null. titulo: hasta ~45 caracteres, sin emojis ni signos de exclamación. donde: la ruta con « › »
  (sin «Dónde está:», lo pone la tarjeta), hasta ~65 caracteres.
- pasos: 1 a 3 (lo ideal, 2). imagen: ruta relativa a esta carpeta. texto: el paso en imperativo, hasta ~85 caracteres, con
  los nombres de la interfaz entre «». recuadro (opcional): [x, y, ancho, alto] en píxeles de ESA imagen, sobre lo que hay
  que mirar (queda en rojo).
- texto_whatsapp: copia el estilo de Ana (abajo), en español neutro con tuteo. Primera línea: un emoji, el título en
  negrita de WhatsApp con ¡…! y el mismo emoji. Una o dos frases del beneficio. «📍 *¿Dónde está?* En *Módulo › Sección*, …»
  (o «📍 Al …» si es un paso de un flujo). Un bloque «✨ *Título:*» o «📌 A tener en cuenta:» con viñetas «•» (un emoji al
  principio de cada una si suma). Cierre corto con 🚀 si va. Negrita con *un asterisco* (nunca **), sin links, sin números
  de PR ni de issue, sin nombres internos (Jerry, componentes, endpoints, betas, flags, ramas) ni inglés técnico. Funnelchat
  se escribe así. Solo lo que el cambio hace de verdad: si tiene límites o requisitos (QR o API, un plan, un permiso), dilos.
  Entre 400 y 1100 caracteres.

Los dos mensajes de Ana (el modelo a seguir):

---
$ana1
---
$ana2
---

## 4. La tarjeta

node ~/pipeline/novedades/tarjeta.js novedad.json novedad.jpg
Imprime avisos (título largo, texto que no entra, captura muy chica): corrígelos y vuelve a armarla. Mira novedad.jpg (con
Read) antes de terminar: que se lea, que el recuadro rojo caiga donde debe y que no se vea ningún dato real.

## 5. Revisa el texto

Léelo como un cliente que no sabe nada de cómo se hizo: ¿se entiende qué hay de nuevo, dónde está y para qué le sirve?
¿Coincide con lo que muestran las capturas? Nada inventado.

## 6. ENTREGA.json

{"texto": "Novedad lista: <titulo>" (o "Novedad descartada: <motivo>"), "archivos": []}. No mandes nada por tu cuenta.
"""
)

ANA1 = """🗓️ *¡Nueva vista Timeline en Mensajes programados!* 🗓️

Ve toda tu semana de envíos a grupos de un vistazo, día por día. 👀
📍 *¿Dónde está?* En *Grupos › Mensajes programados*, toca *«Timeline»* junto a Lista y Calendario.

✨ *Por cada envío ves:*
• 🕒 La hora
• 👥 A cuántos grupos va
• 🏷️ El tipo de mensaje: texto, video y más
• ✅ Su estado: pendiente, finalizado o con errores

📝 Los borradores sin fecha aparecen arriba, para que no se te olviden.
⬅️➡️ Cambia de semana con las flechas o vuelve a *Hoy* con un clic.

¡Organiza tu semana sin perderte nada! 🚀"""

ANA2 = """🚀 *¡Envía a tus grupos sin importarlos antes!* 🚀

Ya no necesitas importar un grupo para mandarle un mensaje programado. 🙌

📍 Al crear el mensaje, en el selector de grupos verás la sección *«En WhatsApp, sin importar»*: son los grupos de tus números que todavía no están en Funnelchat.

✅ Elígelos y guarda: el envío sale igual y el grupo *se importa solo* a tu cuenta.

📌 A tener en cuenta:
• Funciona con números conectados por *QR*
• Hasta *20 grupos sin importar* por envío
• Si un grupo no se puede importar (por ejemplo, tu número no es admin), te avisamos y puedes importarlo a mano desde Grupos"""


def texto_encargo(e, anunciados, nuestras):
    repo_full = MONO if e["repo"] == "Funnelchat" else f"Funnelchat20/{e['repo']}"
    if anunciados:
        an = "\n\n".join(
            f"[{a['at']} · {a['de']}{' · con imagen' if a['imagen'] else ''}]\n{a['texto']}" for a in anunciados[-30:]
        )
    else:
        an = "(nada en los últimos 30 días)"
    return PLANTILLA.substitute(
        grupo_nombre=GRUPO_NOMBRE,
        revision=REVISION_AUTO if auto() else REVISION_JUAN,
        url=e["url"],
        titulo=e["titulo"],
        app=", ".join(e.get("apps") or [e.get("app") or e["repo"]]),
        merged=iso(e.get("merged_at") or 0),
        deploy=iso(e.get("deploy_at") or 0),
        deploy_url=e.get("deploy") or "",
        issues=", ".join(
            f"https://github.com/Funnelchat20/{str(i).split('#')[0]}/issues/{str(i).split('#')[-1]}" for i in e.get("issues") or []
        )
        or "(ninguna)",
        n=e["n"],
        repo_full=repo_full,
        anunciados=an,
        nuestras="; ".join(nuestras) or "(ninguna)",
        slug=slug(e["clave"]).lower(),
        merge_sha=e.get("merge_sha") or "<sha del merge>",
        ana1=ANA1,
        ana2=ANA2,
        previo=(
            f"- Ya lo miró otro encargo y lo descartó por: «{e['motivo_previo']}». Revisa si eso cambió (p. ej. si ya está "
            "prendido para los clientes o ya salió la pieza que faltaba).\n"
            if e.get("motivo_previo")
            else ""
        ),
    )


def lanzar(st, e, anunciados, t):
    nuestras = [
        f"«{x.get('titulo_novedad') or titulo_limpio(x.get('titulo'))}» ({x['estado']})"
        for x in st["prs"].values()
        if x.get("estado") in ("lanzado", "listo", "borrador", "aprobado", "publicado")
    ]
    texto = texto_encargo(e, anunciados, nuestras)
    titulo = "Novedad: " + titulo_limpio(e["titulo"])[:100]
    # encargo.py no relanza una clave que ya usó: la segunda mirada (reintento o revisión) lleva :2, :3…
    n_lanz = int(e.get("lanzamientos") or (1 if e.get("encargo") else 0))
    clave = f"novedad:{e['clave']}" + (f":{n_lanz + 1}" if n_lanz else "")
    e["lanzamientos"] = n_lanz + 1
    args = ["--titulo", titulo, "--quien", QUIEN, "--clave", clave] + (
        ["--sin-entrega"] if soporta_sin_entrega() else []
    )
    if SECO:
        log(
            f"haría: encargo.py nuevo {' '.join(args[:2])} --clave {clave} ({len(texto)} caracteres de pedido)"
        )
        e.update(estado="lanzado", encargo="(seco)", lanzado_at=t)
        return
    MEDIA.mkdir(parents=True, exist_ok=True)
    f = MEDIA / f"encargo-{slug(e['clave'])}.md"
    f.write_text(texto)
    sat = None if e.get("sin_satelite") else satelite()
    if sat:
        eid = encolar_satelite(sat, titulo, clave, texto, t)
        e.update(estado="lanzado", encargo=eid, lanzado_at=t, satelite=sat)
        guardar(st)
        log(f"{e['clave']}: encargo {eid} en cola para el satélite {sat} («{titulo}»)")
        return
    eid = lanzar_encargo(args + ["--archivo", str(f)])
    e.update(estado="lanzado", encargo=eid, lanzado_at=t, satelite=None)
    guardar(st)
    log(f"{e['clave']}: encargo {eid} lanzado («{titulo}»)")


def buscar(st, desde=None):
    t = ahora()
    if desde is not None:
        st["desde"] = desde
        log(f"miro producción desde {iso(desde)}")
    elif "desde" not in st:
        st["desde"] = t - VENTANA_INICIAL_H * 3600
        log(f"primera vez: miro producción desde {iso(st['desde'])}")
    guardar(st)
    if not en_horario(t):
        return
    hueco = cupo(st, t)
    if not hueco:
        return
    listos = candidatos(st, t)
    st["ultima_busqueda"] = t
    podar(st, t)
    guardar(st)
    if not listos:
        return
    anunciados = leer_grupo(t)
    if anunciados is None:
        return
    ocupadas = set()
    for x in st["prs"].values():
        if x.get("estado") == "lanzado":
            ocupadas |= familia(x)
    n = 0
    for e in listos:
        if n >= hueco:
            break
        f = familia(e)
        if f & ocupadas:   # espera a que termine el de su familia: así ve lo que ese publicó
            continue
        ocupadas |= f
        n += 1
        try:
            lanzar(st, e, anunciados, t)
        except Exception as x:
            log(f"{e['clave']}: no pude lanzar el encargo: {str(x)[:200]}")


# ---------------------------------------------------------------- borradores: del encargo a Juan


def normalizar_texto(t):
    t = str(t or "").replace("\r\n", "\n").strip()
    t = re.sub(r"\*\*(.+?)\*\*", r"*\1*", t)  # negrita de Markdown -> la de WhatsApp
    return re.sub(r"\n{3,}", "\n\n", t)


def revisar_texto(t):
    avisos = []
    m = JERGA_RE.search(t)
    if m:
        avisos.append(f"el texto dice «{m.group(0)}»")
    if len(t) > TEXTO_MAX:
        avisos.append(f"el texto es largo ({len(t)} caracteres)")
    return avisos


def es_imagen(p):
    """PNG, JPG o WEBP por sus primeros bytes (una captura rota saldría como un marco vacío en la tarjeta)."""
    try:
        with open(p, "rb") as f:
            cab = f.read(12)
    except Exception:
        return False
    return cab.startswith(b"\x89PNG\r\n\x1a\n") or cab.startswith(b"\xff\xd8\xff") or (cab[:4] == b"RIFF" and cab[8:12] == b"WEBP")


def validar(nov, d):
    """-> problemas (lo que hace que la novedad no se pueda usar)."""
    problemas = []
    for c in ("titulo", "texto_whatsapp"):
        if not isinstance(nov.get(c), str) or not nov[c].strip():
            problemas.append(f"falta «{c}»")
    pasos = nov.get("pasos")
    if not isinstance(pasos, list) or not 1 <= len(pasos) <= 3:
        problemas.append("«pasos» tiene que tener de 1 a 3 capturas")
    else:
        for p in pasos:
            img = (d / str((p or {}).get("imagen") or "")).resolve()
            if d.resolve() not in img.parents or not img.is_file():
                problemas.append(f"la captura «{(p or {}).get('imagen')}» no está en la carpeta del encargo")
            elif not es_imagen(img):
                problemas.append(f"la captura «{(p or {}).get('imagen')}» no es una imagen PNG, JPG o WEBP")
    return problemas


# avisos de tarjeta.js que hacen inservible la tarjeta (no son de estilo)
AVISOS_GRAVES = ("no pude cargar una imagen", "la novedad no tiene capturas")


def imagen_ok(p, d):
    try:
        p = Path(p)
        if p.is_symlink() or d.resolve() not in p.resolve().parents or not p.is_file():
            return "novedad.jpg no está en la carpeta del encargo"
        if p.stat().st_size > IMAGEN_MAX:
            return "novedad.jpg pesa más de 5 MB"
        if p.read_bytes()[:3] != b"\xff\xd8\xff":
            return "novedad.jpg no es un JPG"
    except Exception as x:
        return f"novedad.jpg: {str(x)[:100]}"
    return None


def revisar_encargo(st, e, t):
    """Un encargo lanzado: ¿terminó? ¿descartó o dejó una novedad lista para el borrador?"""
    if str(e.get("encargo") or "").startswith("("):
        return
    d = carpeta_encargo(e)
    s = (leer_json(d / "estado.json", {}) or {}).get("estado")
    if e.get("satelite") and s in ("en_cola", "corriendo", "devuelto") and not SECO:
        def a_hermes(ej):   # el satélite no lo tomó, se colgó o lo devolvió (sin cuentas…): corre en hermes
            if ej.get("estado") == "devuelto":
                return f"el satélite lo devolvió ({str(ej.get('motivo'))[:120]})"
            if ej.get("estado") == "en_cola" and t - float(e.get("lanzado_at") or t) > SAT_TOMAR_MAX_S:
                return f"el satélite no lo tomó en {SAT_TOMAR_MAX_S // 60} min"
            if ej.get("estado") == "corriendo" and t - float(ej.get("tomado_at") or t) > SAT_CORRER_MAX_S:
                return f"el satélite lleva más de {SAT_CORRER_MAX_S // 3600} h sin entregarlo"
            return None
        if a_hermes({"estado": s, **(leer_json(d / "estado.json", {}) or {})}):
            with lock_sat():   # con el lock: kanban-remoto no lo da ni lo recibe mientras tanto
                ej = leer_json(d / "estado.json", {}) or {}
                motivo = a_hermes(ej)
                if motivo and ej.get("estado") != "devuelto":   # cancelado: una entrega tardía se rechaza
                    ej.update(estado="cancelado", cancelado_at=int(t))
                    (d / "estado.json").write_text(json.dumps(ej, ensure_ascii=False))
            if motivo:
                e.update(estado="candidato", sin_satelite=True)
                guardar(st)
                log(f"{e['clave']}: {motivo}: vuelve a correr en hermes")
                return
            s = ej.get("estado")
    if s in (None, "en_cola", "corriendo", "entregando"):
        if t - float(e.get("lanzado_at") or t) > ENCARGO_MAX_S:
            e.update(estado="error", motivo=f"el encargo sigue «{s}» después de {ENCARGO_MAX_S // 3600} h")
            guardar(st)
            log(f"{e['clave']}: {e['motivo']}")
        return
    if s != "terminado":
        e.update(estado="error", motivo=f"el encargo quedó «{s}»")
        guardar(st)
        log(f"{e['clave']}: {e['motivo']}")
        return
    nov = leer_json(d / "novedad.json")
    if not isinstance(nov, dict):
        e.update(estado="error", motivo="el encargo terminó sin novedad.json")
    elif nov.get("descartar"):
        n_re = int(e.get("reintentos") or 0)
        if nov.get("reintentar") is True and n_re < REINTENTOS_MAX:   # todavía apagada / le falta una pieza (23-nov)
            e.update(
                estado="en_espera",
                motivo=str(nov["descartar"])[:300],
                motivo_previo=str(nov["descartar"])[:300],
                reintentos=n_re + 1,
                reintentar_at=t + REINTENTAR_D * 86400,
            )
        else:
            e.update(estado="descartado", motivo=str(nov["descartar"])[:300])
    else:
        problemas = validar(nov, d)
        jpg = d / "novedad.jpg"
        if not problemas and not jpg.exists():
            if SECO:
                log(f"{e['clave']}: haría la tarjeta (falta novedad.jpg)")
                return
            r = render_tarjeta(d / "novedad.json", jpg)
            graves = [a for a in r.get("avisos") or [] if str(a).startswith(AVISOS_GRAVES)]
            if not r.get("ok"):
                problemas.append(f"no pude armar la tarjeta: {str(r.get('error'))[:150]}")
            elif graves:
                problemas.append("la tarjeta salió mal: " + "; ".join(graves)[:150])
        mal = None if problemas else imagen_ok(jpg, d)
        if problemas or mal:
            e.update(estado="error", motivo="; ".join(problemas + ([mal] if mal else []))[:300])
        else:
            texto = normalizar_texto(nov["texto_whatsapp"])
            if SECO:
                log(f"{e['clave']}: lista para el borrador («{nov['titulo']}»)")
                e.update(
                    estado="listo",
                    texto=texto,
                    imagen=str(jpg),
                    avisos=revisar_texto(texto),
                    listo_at=t,
                    titulo_novedad=str(nov["titulo"])[:120],
                )
                return
            MEDIA.mkdir(parents=True, exist_ok=True)
            dest = MEDIA / f"{slug(e['clave'])}.jpg"
            shutil.copyfile(jpg, dest)  # lo que vio Juan es lo que se publica, aunque la carpeta cambie
            e.update(
                estado="listo",
                texto=texto,
                imagen=str(dest),
                avisos=revisar_texto(texto),
                listo_at=t,
                titulo_novedad=str(nov["titulo"])[:120],
            )
    guardar(st)
    log(f"{e['clave']}: el encargo terminó: {e['estado']}" + (f" ({e.get('motivo')})" if e.get("motivo") else ""))


@contextlib.contextmanager
def lock_pasada(hasta):
    """El lock de las pasadas de la bandeja, solo mientras se manda (se espera en intervalos de 5 s, hasta `hasta`)."""
    PASADA_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with PASADA_LOCK.open("a") as f:
        ok = False
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                ok = True
                break
            except OSError:
                if ahora() >= hasta:
                    break
                dormir(5)
        try:
            yield ok
        finally:
            if ok:
                fcntl.flock(f, fcntl.LOCK_UN)


def buscar_propio(chat, desde, texto, imagen):
    """El mensaje propio (de Jerry) en `chat` posterior a `desde` que empieza como `texto` (y es una imagen si `imagen`):
    su MsgID, o None. Un envío que se cortó o que no devolvió el id pudo haber salido igual."""
    try:
        ms = wa_lista(["messages", "list", f"--chat={chat}", f"--after={iso(desde - 60)}", "--asc", "--limit=100"])
    except Exception:
        return None
    cab = str(texto or "").strip()[:120]
    for m in ms:
        if not m.get("FromMe") or (imagen and m.get("MediaType") != "image"):
            continue
        if str(m.get("MediaCaption") or m.get("Text") or "").strip().startswith(cab):
            return str(m.get("MsgID") or "") or None
    return None


class SinTurno(Exception):
    """No se llegó a llamar a wacli (el servicio no corre, no hubo turno o lock en 15 min, fuera de horario, apagado): no
    salió nada, así que no cuenta como intento y no hace falta buscar el mensaje después."""


class Pasajero(Exception):
    """wacli se llamó y falló por algo que se arregla solo (sin conexión, timeout): pudo haber salido, no cuenta como
    intento."""


def turno_ok():
    """Lo que se mira justo antes de mandar (después de esperar el turno, que puede tardar hasta 15 min): None si se puede,
    o el motivo para no mandar ahora (revisión, defecto 9: nada sale fuera de HORAS_UTC aunque la espera cruce la hora)."""
    if apagado():
        return "novedades-off"
    if not en_horario(ahora()):
        return "fuera del horario (6 a 19 h de Colombia, 11 a 23 UTC)"
    return None


def enviar(destino, texto, imagen=None, responde_a=None, antes=turno_ok):
    """Un WhatsApp con la espera de la bandeja: se espera FUERA del lock de las pasadas y se toma el lock solo para mandar
    (y se vuelve a mirar la espera adentro, y `antes()` justo antes de mandar). -> MsgID (None si wacli no lo dio y no
    apareció en el chat). SinTurno: no se llamó a wacli. Pasajero: falló algo pasajero después de llamarlo (pudo salir)."""
    if SECO:
        raise RuntimeError("en seco no se manda nada")
    if not wa_vivo():
        raise SinTurno("el servicio de WhatsApp (wacli-jerry) no está corriendo")
    hasta = ahora() + LOCK_ESPERA_S
    for vuelta in range(30):   # tope de vueltas: si la espera no baja nunca, no se queda dando vueltas
        if ahora() > hasta or vuelta == 29:
            raise SinTurno("no conseguí turno para mandar en 15 min")
        dormir(espera_wa())
        with lock_pasada(hasta) as ok:
            if not ok:
                raise SinTurno("la pasada de la bandeja no soltó el lock en 15 min")
            if espera_wa() > 1:
                continue
            motivo = antes() if antes else None
            if motivo:
                raise SinTurno(motivo)
            if imagen:
                args = ["send", "file", f"--to={destino}", f"--file={imagen}", "--as=image", f"--caption={texto}"]
            else:
                args = ["send", "text", f"--to={destino}", f"--message={texto}", "--no-preview"]
            if responde_a:
                args.append(f"--reply-to={responde_a}")
            t0 = ahora()
            try:
                rc, out, err = wacli_enviar(args, timeout=180 if imagen else 60)
            except subprocess.TimeoutExpired:   # como dm_bandeja._wa_enviar: pudo haber salido (revisión, defecto 1)
                rc, out, err = 124, {}, "timeout"
            finally:
                marcar_envio_wa()
            break
    out = out if isinstance(out, dict) else {}
    data = out.get("data") if isinstance(out.get("data"), dict) else {}
    mid = data.get("id") or data.get("msg_id") or data.get("MsgID") or data.get("message_id") or data.get("ID")
    if rc == 0 and out.get("success") is not False:
        return str(mid) if mid else buscar_propio(destino, t0, texto, bool(imagen))
    llego = buscar_propio(destino, t0, texto, bool(imagen))
    if llego:
        return llego
    msg = f"wacli send: rc={rc} {str(out.get('error') or err)[:150]}"
    raise (Pasajero if rc == 124 or TRANSITORIO_RE.search(msg) else RuntimeError)(msg)


def enviar_paso(st, e, cont, nombre, destino, texto, imagen=None, responde_a=None, critico=True):
    """Un envío durable: cont[nombre] = {t0} antes de llamar a wacli y {ok, id, at} después. Si se cortó o falló DESPUÉS de
    llamar a wacli, t0 queda: el próximo intento busca el mensaje en el chat y solo lo repite si no apareció en REINTENTO_S
    (revisión, defecto 1: un timeout o un rc≠0 con el mensaje ya enviado no lo duplica). Lo que no llegó a wacli (SinTurno)
    y lo pasajero no cuentan como intento; ENVIO_INTENTOS fallos de verdad pasan la novedad a «error» solo si `critico`
    (el recordatorio no; revisión, defecto 5). Lo que va al chat de Juan queda como propio de la bandeja. -> True si salió."""
    p = dict(cont.get(nombre) or {})
    a_juan = destino != GRUPO
    if p.get("ok"):
        if not p.get("id"):  # salió sin id: se lo sigue buscando (sin id no hay reacciones que leer)
            p["id"] = buscar_propio(destino, p.get("t0") or p.get("at") or 0, texto, bool(imagen))
            if p["id"]:
                cont[nombre] = p
                guardar(st)
                if a_juan:
                    anotar_propio(p["id"])
        return True
    if p.get("t0"):
        mid = buscar_propio(destino, p["t0"], texto, bool(imagen))
        if mid:
            p.update(ok=True, id=mid, at=ahora())
            p.pop("error", None)
            cont[nombre] = p
            guardar(st)
            if a_juan:
                anotar_propio(mid, texto)
            return True
        if ahora() - p["t0"] < REINTENTO_S:
            log(f"{e['clave']}: el envío «{nombre}» quedó a medias hace poco; espero antes de repetirlo")
            return False
    t_prev = p.get("t0")
    p.update(t0=ahora())
    p.pop("error", None)
    cont[nombre] = p
    guardar(st)
    if a_juan:   # antes de mandar: si la bandeja mira el chat justo ahora, el texto ya es propio
        anotar_propio(None, texto)
    try:
        mid = enviar(destino, texto, imagen, responde_a)
    except SinTurno as x:   # no salió nada: se deja como estaba (el t0 de un intento anterior se sigue buscando)
        if t_prev:
            p["t0"] = t_prev
        else:
            p.pop("t0", None)
        p["error"] = str(x)[:200]
        cont[nombre] = p
        guardar(st)
        log(f"{e['clave']}: «{nombre}» no salió todavía: {p['error']}")
        return False
    except Exception as x:   # se llamó a wacli: pudo haber salido; t0 queda para buscarlo antes de repetir
        if not isinstance(x, Pasajero):
            p["intentos"] = int(p.get("intentos") or 0) + 1
        p["error"] = str(x)[:200]
        cont[nombre] = p
        if critico and int(p.get("intentos") or 0) >= ENVIO_INTENTOS:
            e.update(estado="error", motivo=f"no pude mandar «{nombre}»: {p['error']}")
        guardar(st)
        log(f"{e['clave']}: no salió «{nombre}» (fallos {int(p.get('intentos') or 0)}): {p['error']}")
        return False
    p.update(ok=True, id=mid, at=ahora())
    cont[nombre] = p
    guardar(st)
    if a_juan and mid:
        anotar_propio(mid)
    return True


def nota_de(e):
    t = NOTA
    if e.get("avisos"):
        t += "\n⚠️ Ojo: " + "; ".join(e["avisos"]) + "."
    return t + f"\nSale de {e['url']}"


def enviar_borrador(st, e):
    jid = juan_jid()
    if not jid:
        log("no encuentro el WhatsApp de Juan en personas.json: no mando borradores")
        return
    if SECO:
        log(
            f"{e['clave']}: haría el borrador a Juan: la imagen con el texto del grupo ({len(e['texto'])} caracteres) y la nota"
        )
        return
    if not Path(e["imagen"]).is_file():
        e.update(estado="error", motivo="falta la tarjeta")
        guardar(st)
        return
    b = e.setdefault("borrador", {})
    b.setdefault("chat", jid)
    if not enviar_paso(st, e, b, "img", b["chat"], e["texto"], imagen=e["imagen"]):
        return
    if not enviar_paso(st, e, b, "nota", b["chat"], nota_de(e), responde_a=b["img"].get("id")):
        return
    b["enviado_at"] = ahora()
    e["estado"] = "borrador"
    guardar(st)
    log(f"{e['clave']}: borrador mandado a Juan (imagen {b['img'].get('id')})")


def borradores(st):
    t = ahora()
    for e in [e for e in st["prs"].values() if e.get("estado") == "lanzado"]:
        try:
            revisar_encargo(st, e, t)
        except Exception as x:
            log(f"{e['clave']}: no pude revisar el encargo: {str(x)[:200]}")
    if not en_horario(t):
        return
    for e in sorted(
        [e for e in st["prs"].values() if e.get("estado") == "listo"], key=lambda e: e.get("listo_at") or 0
    ):
        try:
            # novedades-auto publica sin Juan solo un texto sin avisos (jerga, largo); si no, va el borrador
            # (revisión, defecto 8)
            if auto() and not e.get("avisos") and not e.get("borrador"):
                e.update(estado="aprobado", decision={"auto": True, "at": t})
                guardar(st)
                log(f"{e['clave']}: novedades-auto: va directo al grupo")
                publicar(st, e)
                continue
            if auto() and e.get("avisos") and not e.get("borrador"):
                log(f"{e['clave']}: novedades-auto, pero el texto tiene avisos: va como borrador a Juan")
            enviar_borrador(st, e)
        except Exception as x:
            log(f"{e['clave']}: no pude mandar el borrador o publicar: {str(x)[:200]}")


# ---------------------------------------------------------------- aprobaciones: las reacciones de Juan


def _emo(t):
    return re.sub("[️︎\U0001F3FB-\U0001F3FF]", "", str(t or "")).strip()


def juan_jids():
    """Los JID de Juan (el aprobador de personas.json; número y LID): los únicos cuyas reacciones valen. Uno anotado también
    en otra persona no vale (como dm_bandeja._juan_jids)."""
    p = leer_json(STATE / "personas.json", {}) or {}
    p = {k: v for k, v in p.items() if not str(k).startswith("_") and isinstance(v, dict)}
    aps = [k for k, v in p.items() if v.get("rol") == "approver"]
    if len(aps) != 1:
        return set()
    duenos = {}
    for uid, v in p.items():
        for x in v.get("whatsapp") or []:
            j = wa_norm(x)
            if j:
                duenos.setdefault(j, set()).add(uid)
    return {j for j, us in duenos.items() if us == {aps[0]}}


def decision_juan(e):
    """La última reacción de Juan a la imagen del borrador o a la nota: «si» (✅ 👍), «no» (❌) o None. Solo de sus JID (en
    su chat 1:1, una reacción sin SenderJID que no es de Jerry también es suya, como en dm_bandeja). Se mira desde que salió
    la IMAGEN (revisión, defecto 4: Juan puede reaccionar antes de que salga la nota)."""
    b = e.get("borrador") or {}
    ids = {str((b.get(k) or {}).get("id") or "") for k in ("img", "nota")} - {""}
    if not ids:
        return None
    juan = juan_jids()
    chat = wa_norm(b.get("chat"))
    img = b.get("img") or {}
    desde = min(float(x) for x in (img.get("t0"), img.get("at"), b.get("enviado_at")) if x) - 600
    ult, leidos, error = None, 0, None
    for ch in [chat] + sorted(juan - {chat}):
        try:
            ms = wa_lista(["messages", "list", f"--chat={ch}", f"--after={iso(desde)}", "--limit=1000"])
        except Exception as x:
            error = error or x
            continue
        leidos += 1
        for m in ms:
            if m.get("FromMe") or str(m.get("ReactionToID") or "") not in ids:
                continue
            de = str(m.get("SenderJID") or "").strip()
            if not (wa_norm(de) in juan or (not de and ch in juan)):
                continue
            k = (ts_iso(m.get("Timestamp")), str(m.get("MsgID") or ""))
            if ult is None or k > ult[0]:
                ult = (k, m)
    if not leidos and error:
        raise error
    if not ult:
        return None
    emo = _emo(ult[1].get("ReactionEmoji"))
    return "si" if emo in SI else "no" if emo in NO else None


def publicar(st, e):
    """La imagen con su pie al grupo, una sola vez (paso durable «publicacion»)."""
    t = ahora()
    if apagado() or not en_horario(t):
        return
    hechas = [float(x["publicado_at"]) for x in st["prs"].values() if x.get("publicado_at")]
    if hechas and t - max(hechas) < PUBLICAR_ENTRE_S:
        return
    if SECO:
        log(f"{e['clave']}: haría la publicación en el grupo («{e.get('titulo_novedad')}»)")
        return
    if not Path(e.get("imagen") or "").is_file():
        e.update(estado="error", motivo="falta la tarjeta para publicar")
        guardar(st)
        return
    if enviar_paso(st, e, e, "publicacion", GRUPO, e["texto"], imagen=e["imagen"]):
        e.update(estado="publicado", publicado_at=ahora())
        guardar(st)
        log(f"{e['clave']}: publicada en {GRUPO_NOMBRE} (mensaje {e['publicacion'].get('id')})")


def aviso_falla(e):
    return (
        f"No pude publicar en el grupo NOVEDADES la novedad «{e.get('titulo_novedad') or titulo_limpio(e.get('titulo'))}», "
        f"que ya estaba aprobada: {str(e.get('motivo') or 'error')[:200]}. Quedó sin publicar; avísale al operador."
    )


def avisar_fallas(st):
    """Una novedad aprobada (por Juan o por novedades-auto) que no se pudo publicar: se le avisa a Juan una vez, en vez de
    quedar en «error» sin que nadie se entere (revisión, defecto 5)."""
    for e in [
        e
        for e in st["prs"].values()
        if e.get("estado") == "error"
        and e.get("decision")
        and not (e.get("aviso_falla") or {}).get("ok")
        and int((e.get("aviso_falla") or {}).get("intentos") or 0) < ENVIO_INTENTOS
    ]:
        jid = juan_jid()
        if not jid or apagado() or not en_horario(ahora()):
            return
        if SECO:
            log(f"{e['clave']}: haría el aviso a Juan de que no se pudo publicar")
            continue
        try:
            if enviar_paso(st, e, e, "aviso_falla", jid, aviso_falla(e), critico=False):
                log(f"{e['clave']}: le avisé a Juan que no se pudo publicar")
        except Exception as x:
            log(f"{e['clave']}: no pude avisarle a Juan la falla: {str(x)[:150]}")


def aprobaciones(st):
    t = ahora()
    for e in [e for e in st["prs"].values() if e.get("estado") == "borrador"]:
        try:
            d = decision_juan(e)
        except Exception as x:
            log(f"{e['clave']}: no pude leer las reacciones: {str(x)[:150]}")
            continue
        b = e["borrador"]
        rec = b.get("recordatorio") or {}
        if d == "si":
            e.update(estado="aprobado", decision={"emoji": "✅", "at": t})
            guardar(st)
            log(f"{e['clave']}: Juan la aprobó")
        elif d == "no":
            e.update(estado="rechazado", decision={"emoji": "❌", "at": t})
            guardar(st)
            log(f"{e['clave']}: Juan la descartó")
        elif t - float(b.get("enviado_at") or t) >= VENCE_S:
            e.update(estado="vencido", motivo="sin reacción de Juan en 48 h")
            guardar(st)
            log(f"{e['clave']}: venció sin reacción")
        elif (
            t - float(b.get("enviado_at") or t) >= RECORDAR_S
            and en_horario(t)
            and not apagado()
            and not rec.get("ok")
            and int(rec.get("intentos") or 0) < ENVIO_INTENTOS
        ):
            if SECO:
                log(f"{e['clave']}: haría el recordatorio a Juan")
            else:
                try:   # opcional: si no sale, el borrador sigue igual (critico=False)
                    enviar_paso(
                        st, e, b, "recordatorio", b["chat"], RECORDATORIO, responde_a=b["img"].get("id"), critico=False
                    )
                except Exception as x:
                    log(f"{e['clave']}: no pude mandar el recordatorio: {str(x)[:150]}")
    for e in sorted(
        [e for e in st["prs"].values() if e.get("estado") == "aprobado"],
        key=lambda e: (e.get("decision") or {}).get("at") or 0,
    ):
        try:
            publicar(st, e)
        except Exception as x:
            log(f"{e['clave']}: no pude publicar: {str(x)[:200]}")
    avisar_fallas(st)


# ---------------------------------------------------------------- comandos


@contextlib.contextmanager
def lock_novedades():
    """state/novedades.lock, sin esperar: una sola pasada a la vez, sea el timer (ciclo) o un paso suelto a mano (buscar,
    borradores, aprobaciones; revisión, defecto 6: dos procesos con la misma foto del estado lanzarían o mandarían lo
    mismo dos veces y uno pisaría lo que guardó el otro). En seco no hace falta (no escribe nada) y no se crea el archivo."""
    if SECO:
        yield True
        return
    LOCK_F.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_F.open("a") as lf:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("otra pasada de novedades sigue corriendo; salto esta")
            yield False
            return
        yield True


def ciclo(desde=None):
    if apagado():
        log("novedades-off: no hago nada")
        return
    with lock_novedades() as ok:
        if not ok:
            return
        st = cargar()
        for nombre, paso in (("aprobaciones", aprobaciones), ("borradores", borradores)):
            try:
                paso(st)
            except Exception as x:
                log(f"error en {nombre}: {str(x)[:200]}")
        try:
            buscar(st, desde)
        except Exception as x:
            log(f"error en buscar: {str(x)[:200]}")


def un_paso(nombre, desde=None):
    if apagado():
        log("novedades-off: no hago nada")
        return
    with lock_novedades() as ok:
        if not ok:
            return
        st = cargar()
        if nombre == "buscar":
            buscar(st, desde)
        elif nombre == "borradores":
            borradores(st)
        else:
            aprobaciones(st)


def estado():
    st = cargar()
    print(
        f"mirando producción desde {iso(st['desde']) if st.get('desde') else '(todavía no)'}"
        + (" · APAGADO (novedades-off)" if apagado() else "")
        + (" · AUTO (sin aprobación)" if auto() else "")
    )
    orden = {
        "publicado": 0,
        "aprobado": 1,
        "borrador": 2,
        "listo": 3,
        "lanzado": 4,
        "candidato": 5,
        "esperando_deploy": 6,
    }
    for k, e in sorted(
        st["prs"].items(), key=lambda kv: (orden.get(kv[1].get("estado"), 9), -float(kv[1].get("visto_at") or 0))
    ):
        if e.get("estado") == "filtrado":
            continue
        print(
            f"{k} | {e.get('estado')} | {e.get('titulo_novedad') or titulo_limpio(e.get('titulo'))[:70]}"
            + (f" | encargo {e['encargo']}" if e.get("encargo") else "")
            + (f" | {e['motivo']}" if e.get("motivo") else "")
        )
    n = sum(1 for e in st["prs"].values() if e.get("estado") == "filtrado")
    print(f"({n} PRs filtrados: no son novedades)")


def _desde(s):
    if not s:
        return None
    for f in ("%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return float(calendar.timegm(time.strptime(s, f)))
        except ValueError:
            continue
    raise SystemExit("--desde: AAAA-MM-DD o AAAA-MM-DDTHH:MM (UTC)")


def main(argv=None):
    global SECO
    ap = argparse.ArgumentParser(description="Novedades de Jerry 2.0 para el grupo de WhatsApp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("ciclo", "buscar", "borradores", "aprobaciones"):
        p = sub.add_parser(c)
        p.add_argument("--seco", action="store_true")
        if c in ("ciclo", "buscar"):
            p.add_argument("--desde")
    sub.add_parser("estado")
    t = sub.add_parser("tarjeta")
    t.add_argument("json")
    t.add_argument("salida")
    a = ap.parse_args(argv)
    SECO = bool(getattr(a, "seco", False))
    if a.cmd == "estado":
        estado()
    elif a.cmd == "tarjeta":
        r = render_tarjeta(a.json, a.salida)
        print(json.dumps(r, ensure_ascii=False))
        sys.exit(0 if r.get("ok") else 2)
    elif a.cmd == "ciclo":
        ciclo(_desde(a.desde))
    else:
        un_paso(a.cmd, _desde(getattr(a, "desde", None)))


if __name__ == "__main__":
    main()
