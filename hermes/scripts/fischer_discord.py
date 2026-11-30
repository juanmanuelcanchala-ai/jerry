"""Discord y estado compartido de #pedidos-fischer y #specs-fischer (lo usan pedidos-watch.py, github-watch.py y
kiro-runner.py).

Specs (Product Owner) en ~/pipeline/state/specs.json, mismo lock por archivo:
  {"channel": id, "approver": id, "specs": {"repo#N": {"status", "title", "body", "workspace", "key", "url", "repo", "n",
   "card", "spec", "decision", "version", "thread", "approval_msg", "visto", "notas", "impl_card", ...}}}
Estados de una spec: po -> (aprobar | aclarar | descartada_po | trabada) -> (aprobada | descartada); una respuesta de Juan
en el hilo la devuelve a po.

Estado en ~/pipeline/state/pedidos.json, protegido con flock porque lo escriben dos procesos:
  {"channel": id, "approver": id, "users": {discord_id: nombre}, "last_id": id, "seq": N,
   "pedidos": {"N": {"msg", "thread", "user", "text", "status", "card", "repo", "pr", "sha", "approval_msg", ...}}}
Estados: triaje -> (aclarar | rechazado | implementando) -> (aprobar | trabado | grande) -> (mergeado | descartado).

26-nov (Juan: «vamos a salirnos de discord por completo»; contrato en torre-control/docs/SIN-DISCORD.md §1): cada post,
hilo, post_file y dm queda además en el DIARIO DE NOVEDADES (~/pipeline/state/novedades.jsonl, una línea JSON por mensaje,
solo se agrega al final), que el puente sube a la Torre. Con la bandera state/discord-solo-github (paso 2) solo va a Discord
lo de GitHub (github-watch.py, merge-auto.py o #revisiones-prs); lo demás va solo al diario y estas funciones devuelven
objetos con la misma forma (ids locales que empiezan con letras). Ver el bloque «Diario de novedades» más abajo.
"""
import fcntl, hashlib, json, mimetypes, re, sys, threading, time, urllib.error, urllib.request, uuid
from urllib.parse import quote
from contextlib import contextmanager
from pathlib import Path

import os, pwd
HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)  # no Path.home(): el cron puede cambiar HOME
STATE_DIR = HOME / "pipeline" / "state"
STATE_F = STATE_DIR / "pedidos.json"
LOCK_F = STATE_DIR / "pedidos.lock"
DEFAULTS = {"pedidos": {"users": {}, "pedidos": {}, "seq": 0}, "specs": {"specs": {}}}
API = "https://discord.com/api/v10"


# ---------------------------------------------------------------- Diario de novedades (26-nov)
# Línea (contrato §1): {"v": 1, "id", "ts", "emisor", "tema", "canal", "hilo", "hilo_titulo"? (solo la que abre el hilo),
# "texto" (hasta 8000), "severidad" (info|p2|p1), "mencion", "archivo"? ({nombre, tipo, bytes, ruta}), "discord"}.
# - El lock del diario es state/novedades.jsonl.lock y NO state/novedades.lock: ese lo toma novedades.py (las novedades de
#   los grupos de WhatsApp) durante toda su pasada y un post esperaría minutos.
# - Sin la bandera (paso 1) Discord sigue igual y, si la publicación salió, se agrega la línea con "discord": true. Un error
#   del diario nunca rompe la publicación (queda en stderr). Un post a un id local (un hilo «reunion:<id>», «spec:<clave>»…)
#   va solo al diario.
# - Con la bandera (paso 2) lo que no es de GitHub va solo al diario: si el diario falla, la función lanza (como lanzaría
#   Discord). api() con ids locales, o de algo que no es de GitHub, devuelve vacío ([] o {}) sin tocar Discord, y
#   reaccionar/reaccionaron no hacen nada (False).
# - Hilos: state/novedades-hilos.json ({id: {canal, hilo, titulo, at}}) guarda de qué canal es cada hilo (un hilo hereda el
#   canal del mensaje que lo abrió) y su clave (spec:<clave>, reunion:<carpeta>, pedido:<n>, encargo:<id>; sin clave,
#   h_<id de Discord> o h_<uuid>). Un hilo de Discord que no está ahí se busca en specs.json, pedidos.json, reuniones.json y
#   dm-canales.json y, sin la bandera, en la API de Discord (una vez; queda anotado).
# - NOVEDADES_RUTA=<archivo> (pruebas): el diario y su archivo de hilos van ahí (<archivo sin .jsonl>-hilos.json).
#   NOVEDADES_EMISOR=<nombre>: el emisor (jerry-aviso lo pone con el script que lo llamó).
BANDERA = STATE_DIR / "discord-solo-github"
EMISORES_GITHUB = ("github-watch.py", "merge-auto.py")
CANAL_GITHUB = "revisiones-prs"
TEMAS = {"specs": "specs", "reuniones": "reuniones", "infra": "servidor", "listos": "listos", "bloqueados": "bloqueados",
         "en-curso": "en-curso", "revisiones-prs": "prs", "impacto-nova": "nova", "reporte-diario": "reporte",
         "feedback": "feedback", "vigilante": "vigilante", "pedidos-fischer": "pedidos", "requerimientos": "requerimientos",
         "dm": "mensajes"}
NOMBRE_CANAL = {"specs": "specs-fischer", "feedback": "feedback-fischer"}   # el resto se llama como su clave
CANAL_DE_CLAVE = {"spec": "specs", "reunion": "reuniones", "pedido": "pedidos-fischer", "encargo": "dm"}
TEXTO_MAX = 8000
SEVERIDADES = ("info", "p2", "p1")
_permiso = threading.local()   # publicación a Discord ya decidida por post/hilo/post_file/dm (api no la vuelve a frenar)
_CACHE = {}
_INDICE = []


def solo_github():
    """¿Está la bandera state/discord-solo-github (paso 2: a Discord solo lo de GitHub)?"""
    try:
        return BANDERA.exists()
    except Exception:
        return False


def _diario_f():
    r = os.environ.get("NOVEDADES_RUTA")
    return Path(r) if r else STATE_DIR / "novedades.jsonl"


def _hilos_f():
    f = _diario_f()
    return f.with_name(f.stem + "-hilos.json")


def _nombre_proceso(cmd):
    """El script de una línea de comando (lista): «python3 x.py» → x.py, «bash y.sh a» → y.sh, «z» → z."""
    cmd = [c for c in cmd if c]
    if not cmd:
        return ""
    base = Path(cmd[0]).name
    if re.fullmatch(r"(python[\d.]*|bash|sh|dash|zsh|env|flock|timeout|nice|systemd-run)", base):
        for c in cmd[1:]:
            if not c.startswith("-") and "/" in c or c.endswith((".py", ".sh")):
                return Path(c).name
        return ""
    return base


def emisor():
    """Quién publica: NOVEDADES_EMISOR, el script (sys.argv[0]) o, si es un «python3 -c» dentro de un .sh, el script padre."""
    e = os.environ.get("NOVEDADES_EMISOR")
    if e:
        return e
    a = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else ""
    if a and a not in ("-c", "-m", "-") and not a.startswith("python"):
        return a
    try:
        cmd = Path(f"/proc/{os.getppid()}/cmdline").read_bytes().decode(errors="replace").split("\0")
        return _nombre_proceso(cmd) or a or "desconocido"
    except Exception:
        return a or "desconocido"


def _de_github(canal=None):
    return emisor() in EMISORES_GITHUB or canal == CANAL_GITHUB


def _a_discord(canal):
    """¿Esta publicación va a Discord? Sin la bandera, todo; con ella, solo lo de GitHub."""
    return not solo_github() or _de_github(canal)


def es_local(x):
    """Un id que no es de Discord (los de Discord son solo dígitos): «spec:…», «reunion:…», «h_…», «m_…»."""
    return x is not None and str(x) != "" and not str(x).isdigit()


def _id_local(pref):
    return f"{pref}_{uuid.uuid4().hex}"


def _json(f, defecto):
    try:
        return json.loads(Path(f).read_text())
    except Exception:
        return defecto


def _canales():
    """{id de canal: clave} de discord-channels.json, #pedidos-fischer de pedidos.json y el aprobador (60 s de caché)."""
    c = _CACHE.get("canales")
    if c and time.time() - c[0] < 60:
        return c[1], c[2]
    m = {}
    for k, v in (_json(STATE_DIR / "discord-channels.json", {}) or {}).items():
        if isinstance(v, (str, int)):
            m[str(v)] = k
    p = _json(STATE_F, {}) or {}
    if p.get("channel"):
        m.setdefault(str(p["channel"]), "pedidos-fischer")
    ap = str(p.get("approver") or "")
    _CACHE["canales"] = (time.time(), m, ap)
    return m, ap


def _aprobador():
    return _canales()[1]


def _hilos():
    f = _hilos_f()
    try:
        mt = f.stat().st_mtime
    except OSError:
        return {}
    c = _CACHE.get("hilos")
    if c and c[0] == (str(f), mt):
        return c[1]
    d = _json(f, {}) or {}
    _CACHE["hilos"] = ((str(f), mt), d)
    return d


@contextmanager
def _lock(lk, espera=5.0):
    """flock exclusivo con espera acotada: si no se consigue en `espera` s, se sigue sin él (una línea escrita con O_APPEND
    en una sola llamada no se mezcla con otra)."""
    lk.parent.mkdir(parents=True, exist_ok=True)
    with open(lk, "a") as lf:
        fin, tengo = time.time() + espera, False
        while True:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                tengo = True
                break
            except OSError:
                if time.time() > fin:
                    break
                time.sleep(0.05)
        try:
            yield tengo
        finally:
            if tengo:
                fcntl.flock(lf, fcntl.LOCK_UN)


def registrar_hilo(hid, canal, hilo, titulo=None):
    """Anota de qué canal es el hilo `hid` y su clave en el diario (novedades-hilos.json)."""
    if not hid:
        return
    f = _hilos_f()
    with _lock(f.with_name(f.name + ".lock")):
        d = _json(f, {}) or {}
        ant = d.get(str(hid)) or {}
        if ant.get("canal") == canal and ant.get("hilo") == hilo and (not titulo or ant.get("titulo") == titulo):
            return
        d[str(hid)] = {"canal": canal, "hilo": hilo, "titulo": titulo or ant.get("titulo"), "at": int(time.time())}
        tmp = f.with_name(f.name + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=0))
        tmp.replace(f)
    _CACHE.pop("hilos", None)


REUNIONES_DIR = STATE_DIR.parent / "reuniones"
_MEET_COD = re.compile(r"[a-z]{3}-[a-z]{4}-[a-z]{3}")


def reunion_privada(rid):
    """¿La reunión <rid> es privada (1:1, RR. HH.)? Lo mismo que mira el puente: fuente.json con privada u omitida, u
    omitida.json con privada o motivo «privada» (los deja reunion.py)."""
    d = REUNIONES_DIR / str(rid)
    f, o = (_json(d / "fuente.json", {}) or {}), (_json(d / "omitida.json", {}) or {})
    f, o = (f if isinstance(f, dict) else {}), (o if isinstance(o, dict) else {})
    return any((f.get("privada") is True, f.get("omitida") is True, o.get("privada") is True, o.get("motivo") == "privada"))


def clave_reunion(rid, privada=None):
    """Clave del hilo de una reunión en el diario: reunion:<carpeta>. 26-nov: la carpeta de unas notas de Gemini lleva el
    título («…-notas-1-1-persona-desempeno»): de una privada la clave es reunion:<MMDD-HHMMSS>-privada-<hash8>, el mismo id
    que le da el puente (la Torre la ve todo el equipo). `privada` None: se mira la carpeta."""
    rid = str(rid)
    if _MEET_COD.fullmatch(rid[-12:]):
        return f"reunion:{rid}"
    if privada is None:
        privada = reunion_privada(rid)
    if privada:
        return f"reunion:{rid[:11]}-privada-{hashlib.sha1(rid.encode('utf-8')).hexdigest()[:8]}"
    return f"reunion:{rid}"


def _indice(rehacer=False):
    """{id de Discord: (canal, clave, título)} de los hilos que ya conoce el estado (specs.json pesa ~10 MB: se arma una vez
    por proceso y se rehace, a lo sumo cada 10 min, cuando un id no está)."""
    if _INDICE and not (rehacer and time.time() - _INDICE[0][0] > 600):
        return _INDICE[0][1]
    ix = {}
    sp = _json(STATE_DIR / "specs.json", {}) or {}
    for k, s in (sp.get("specs") or {}).items():
        if isinstance(s, dict) and s.get("thread") and not es_local(s["thread"]):
            ix[str(s["thread"])] = ("specs", f"spec:{k}", str(s.get("title") or k)[:200])
    for n, p in ((_json(STATE_F, {}) or {}).get("pedidos") or {}).items():
        if isinstance(p, dict) and p.get("thread") and not es_local(p["thread"]):
            ix.setdefault(str(p["thread"]), ("pedidos-fischer", f"pedido:{n}", f"Pedido {n}"))
    for rid, r in ((_json(STATE_DIR / "reuniones.json", {}) or {}).get("reuniones") or {}).items():
        if isinstance(r, dict) and r.get("thread") and not es_local(r["thread"]):
            cl = clave_reunion(rid)
            ix.setdefault(str(r["thread"]), ("reuniones", cl, "Reunión privada" if "-privada-" in cl else f"Reunión {rid}"))
    for uid, c in (_json(STATE_DIR / "dm-canales.json", {}) or {}).items():
        if isinstance(c, dict) and c.get("canal"):
            ix.setdefault(str(c["canal"]), ("dm", None, None))
    _INDICE[:] = [(time.time(), ix)]
    return ix


def _destino(cid):
    """(clave del canal | None, hilo | None) de un id de canal, hilo o clave local."""
    cid = str(cid)
    canales, _ = _canales()
    if cid in canales:
        return canales[cid], None
    h = _hilos().get(cid)
    if h:
        return h.get("canal"), h.get("hilo")
    if es_local(cid):
        pre = cid.split(":", 1)[0] if ":" in cid else ""
        if cid.startswith("dm_"):
            return "dm", None
        return CANAL_DE_CLAVE.get(pre), cid
    x = _indice().get(cid) or _indice(rehacer=True).get(cid)
    if x:
        if x[1]:
            _registrar_quieto(cid, x[0], x[1], x[2])
        return x[0], x[1]
    canal, titulo = None, None
    if not solo_github():   # un hilo de Discord que el estado no conoce: se pregunta una vez
        try:
            info = api("GET", f"/channels/{cid}") or {}
            if info.get("type") in (1, 3):
                _registrar_quieto(cid, "dm", None)
                return "dm", None
            canal = canales.get(str(info.get("parent_id") or ""))
            titulo = info.get("name")
        except Exception:
            pass
    _registrar_quieto(cid, canal, f"h_{cid}", titulo)
    return canal, f"h_{cid}"


def _registrar_quieto(*a):
    try:
        registrar_hilo(*a)
    except Exception:
        pass


def _texto(t):
    t = str(t or "")
    if len(t) > TEXTO_MAX:
        marca = f"\n…(cortado: {len(t)} caracteres)"
        t = t[:TEXTO_MAX - len(marca)] + marca
    return t


def _tipo_archivo(p):
    m = mimetypes.guess_type(p.name)[0] or ""
    for pre, tipo in (("video/", "video"), ("image/", "imagen"), ("audio/", "audio"), ("text/", "texto")):
        if m.startswith(pre):
            return tipo
    return "documento" if m in ("application/pdf",) else "archivo"


def _meta_archivo(path):
    p = Path(path)
    try:
        tam = p.stat().st_size
    except OSError:
        tam = None
    try:
        ruta = str(p.resolve())
    except Exception:
        ruta = str(p)
    return {"nombre": p.name, "tipo": _tipo_archivo(p), "bytes": tam, "ruta": ruta}


def _linea(texto, canal, hilo, *, hilo_titulo=None, severidad="info", mencion=False, archivo=None, discord=False, emisor_=None):
    sev = severidad if severidad in SEVERIDADES else "info"
    lin = {"v": 1, "id": uuid.uuid4().hex, "ts": round(time.time(), 2), "emisor": emisor_ or emisor(),
           "tema": TEMAS.get(canal or "", "otros"), "canal": NOMBRE_CANAL.get(canal, canal) if canal else "otro",
           "hilo": hilo or None}
    if hilo_titulo:
        lin["hilo_titulo"] = re.sub(r"\s+", " ", str(hilo_titulo)).strip()[:200]
    lin.update(texto=_texto(texto), severidad=sev, mencion=bool(mencion))
    if archivo:
        lin["archivo"] = archivo
    lin["discord"] = bool(discord)
    return lin


def _diario(linea):
    """Agrega la línea al diario (flock sobre <diario>.lock; una sola escritura con O_APPEND). Lanza si no se puede."""
    f = _diario_f()
    datos = (json.dumps(linea, ensure_ascii=False) + "\n").encode()
    with _lock(f.with_name(f.name + ".lock")):
        fd_ = os.open(f, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o664)
        try:
            os.write(fd_, datos)
        finally:
            os.close(fd_)
    return linea


def _anotar(*a, **k):
    """La línea de algo que ya salió por Discord (paso 1): nunca rompe la publicación."""
    try:
        return _diario(_linea(*a, **k))
    except Exception as e:
        try:
            print(f"fischer_discord: no pude anotar en el diario de novedades: {str(e)[:200]}", file=sys.stderr)
        except Exception:
            pass


def novedad(texto, canal=None, hilo=None, *, hilo_titulo=None, severidad="info", mencion=False, archivo=None,
            discord=False, emisor_=None):
    """Solo el diario (no Discord): lo usan jerry-orden.py y lo que quiera dejar constancia en la Torre. `canal` es la clave
    del canal («specs», «infra», «dm»…) y `hilo`, la clave del hilo. Lanza si no se puede escribir."""
    if canal is None and hilo:
        canal = _destino_seguro(hilo)[0]
    return _diario(_linea(texto, canal, hilo, hilo_titulo=hilo_titulo, severidad=severidad, mencion=mencion,
                          archivo=archivo, discord=discord, emisor_=emisor_))


@contextmanager
def _discord_permitido():
    antes = getattr(_permiso, "ok", False)
    _permiso.ok = True
    try:
        yield
    finally:
        _permiso.ok = antes


def _ruta_local(path):
    """¿La ruta de la API nombra un id local (canal, mensaje, o after/before de la consulta)?"""
    p, _, q = str(path).partition("?")
    ids = re.findall(r"/(?:channels|messages|guilds)/([^/]+)", p)
    ids += re.findall(r"(?:^|&)(?:after|before|around)=([^&]*)", q)
    return any(es_local(i) for i in ids)


def _vacio(method, path):
    if method.upper() == "GET" and re.search(r"/messages$|/reactions/|/members/search$|/threads(/|$)",
                                             str(path).partition("?")[0]):
        return []
    return {}


def _token():
    env = (HOME / ".hermes" / ".env").read_text()
    m = re.search(r"^DISCORD_BOT_TOKEN=(.+)$", env, re.M)
    return m.group(1).strip().strip('"') if m else ""


def api(method, path, body=None):
    """Llamada a la API de Discord. Reintenta los 429 respetando retry_after.
    26-nov: con ids locales, o con la bandera y algo que no es de GitHub, devuelve vacío sin tocar Discord."""
    if _ruta_local(path) or (solo_github() and not getattr(_permiso, "ok", False) and not _de_github()):
        return _vacio(method, path)
    for _ in range(4):
        req = urllib.request.Request(API + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bot " + _token(), "User-Agent": "fischer-pedidos (hermes, 1.0)",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                txt = r.read().decode()
                return json.loads(txt) if txt else {}
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(json.loads(e.read().decode() or "{}").get("retry_after", 2)) + 0.5)
                continue
            raise RuntimeError(f"discord {method} {path}: {e.code} {e.read().decode()[:300]}")
    raise RuntimeError(f"discord {method} {path}: rate limit persistente")


def _destino_seguro(cid):
    try:
        return _destino(cid)
    except Exception as e:
        try:
            print(f"fischer_discord: no pude ubicar {str(cid)[:40]} para el diario: {str(e)[:150]}", file=sys.stderr)
        except Exception:
            pass
        return None, (None if not es_local(cid) else str(cid))


def post(channel_id, text, mention=None, *, severidad="info", mencion=None, clave=None):
    """Publica en un canal o hilo (trozos de 1900). `mention` = id de usuario a notificar.
    26-nov: también al diario (`severidad` info|p2|p1; `mencion` vale lo que diga o, si no, si hay `mention`; `clave`, el
    hilo del diario si no es el del canal)."""
    men = bool(mention) if mencion is None else bool(mencion)
    if es_local(channel_id) or solo_github():
        canal, hilo_ = _destino_seguro(channel_id)
        if es_local(channel_id) or not _a_discord(canal):
            _diario(_linea(text, canal, clave or hilo_, severidad=severidad, mencion=men))
            return {"id": _id_local("m"), "channel_id": str(channel_id)}
    texto_orig = text
    out = None
    # Discord solo avisa si el texto trae <@id>: allowed_mentions filtra, no agrega (17-oct: los "para Juan" no sonaban)
    if mention and f"<@{mention}>" not in text:
        text = f"<@{mention}> " + text
    chunks = [text[i:i + 1900] for i in range(0, len(text), 1900)] or [""]
    with _discord_permitido():
        for i, c in enumerate(chunks):
            body = {"content": c, "allowed_mentions": {"users": [mention] if (mention and i == 0) else []}}
            out = api("POST", f"/channels/{channel_id}/messages", body)
    canal, hilo_ = _destino_seguro(channel_id)
    _anotar(texto_orig, canal, clave or hilo_, severidad=severidad, mencion=men, discord=True)
    return out


def _archivos(nombre):
    return STATE_DIR / f"{nombre}.json", STATE_DIR / f"{nombre}.lock"


@contextmanager
def estado(nombre="pedidos"):
    """Lee y guarda el estado con lock exclusivo: `with estado() as st: ...` (nombre: pedidos | specs)."""
    state_f, lock_f = _archivos(nombre)
    lock_f.touch()
    with lock_f.open("r+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        st = json.loads(state_f.read_text()) if state_f.exists() else {}
        for k, v in DEFAULTS.get(nombre, {}).items():
            st.setdefault(k, type(v)() if isinstance(v, dict) else v)
        yield st
        tmp = state_f.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False))
        tmp.replace(state_f)
        fcntl.flock(lf, fcntl.LOCK_UN)


def actualizar(n, **campos):
    with estado() as st:
        st["pedidos"].setdefault(str(n), {}).update(campos)
        return st["pedidos"][str(n)]


def actualizar_spec(_clave, **campos):  # no "key": es uno de los campos de la spec
    with estado("specs") as st:
        st["specs"].setdefault(_clave, {}).update(campos)
        return dict(st["specs"][_clave])


def leer(nombre="pedidos"):
    """Lectura con el mismo lock: el vigilante guarda recién al terminar su pasada."""
    state_f, lock_f = _archivos(nombre)
    lock_f.touch()
    with lock_f.open("r+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            return json.loads(state_f.read_text()) if state_f.exists() else {}
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _reacciones_off(channel_id, msg_id):
    return es_local(channel_id) or es_local(msg_id) or (solo_github() and not _de_github())


def reaccionar(channel_id, msg_id, emoji):
    if _reacciones_off(channel_id, msg_id):
        return False   # 26-nov: ids locales o, con la bandera, algo que no es de GitHub
    api("PUT", f"/channels/{channel_id}/messages/{msg_id}/reactions/{quote(emoji)}/@me")


def reaccionaron(channel_id, msg_id, emoji, quien):
    """¿`quien` reaccionó con `emoji` a ese mensaje? (solo cuenta el aprobador)."""
    if _reacciones_off(channel_id, msg_id):
        return False
    try:
        us = api("GET", f"/channels/{channel_id}/messages/{msg_id}/reactions/{quote(emoji)}")
    except RuntimeError:
        return False
    return any(u["id"] == quien for u in us)


def hilo(channel_id, texto, nombre, mention=None, clave=None, *, texto_diario=None, titulo_diario=None):
    """Publica `texto` en el canal y abre un hilo desde ese mensaje. Devuelve (mensaje, hilo).
    26-nov: `clave` (spec:<clave>, reunion:<carpeta>, pedido:<n>, encargo:<id>) identifica el hilo en el diario; sin ella,
    h_<id del hilo>. Con la bandera (y si no es de GitHub) el hilo es local y su id es la clave (o h_<uuid>).
    `texto_diario`/`titulo_diario`: lo que va al diario en vez del texto y el nombre (una reunión privada no lleva su
    título a la Torre); Discord sigue con `texto` y `nombre`."""
    nombre_h = re.sub(r"\s+", " ", nombre)[:95]
    tit_d = re.sub(r"\s+", " ", titulo_diario)[:95] if titulo_diario else nombre_h
    texto_d = texto_diario if texto_diario is not None else texto
    canal, _ = _destino_seguro(channel_id)
    if es_local(channel_id) or not _a_discord(canal):
        hid = str(clave or _id_local("h"))
        registrar_hilo(hid, canal, hid, tit_d)
        _diario(_linea(texto_d, canal, hid, hilo_titulo=tit_d, mencion=bool(mention)))
        return ({"id": _id_local("m"), "channel_id": str(channel_id)},
                {"id": hid, "name": nombre_h, "parent_id": str(channel_id), "local": True})
    with _discord_permitido():
        m = api("POST", f"/channels/{channel_id}/messages",
                {"content": texto[:1900], "allowed_mentions": {"users": [mention] if mention else []}})
        th = api("POST", f"/channels/{channel_id}/messages/{m['id']}/threads",
                 {"name": nombre_h, "auto_archive_duration": 10080})
    try:
        h = str(clave or f"h_{th['id']}")
        registrar_hilo(th["id"], canal, h, tit_d)
        if clave:
            registrar_hilo(str(clave), canal, h, tit_d)
    except Exception as e:
        h = str(clave or f"h_{th.get('id')}")
        print(f"fischer_discord: no pude anotar el hilo: {str(e)[:150]}", file=sys.stderr)
    _anotar(texto_d, canal, h, hilo_titulo=tit_d, mencion=bool(mention), discord=True)
    return m, th


def registrar_dm(user_id, canal, msg_id=None):
    """16-nov (B104): anota el canal de DM de la persona en state/dm-canales.json ({discord_id: {canal, visto, ...}}) para que
    la bandeja (dm_bandeja.py) lea sus respuestas: la API no deja que un bot liste sus DMs. Si la persona es nueva, `visto`
    arranca en el mensaje recién enviado (no se lee historia vieja); si ya estaba, no se toca. Nunca rompe el envío: con el
    lock ocupado más de ~2 s o cualquier error, no se registra (se registra en el próximo DM)."""
    try:
        f, lk = _archivos("dm-canales")
        try:
            if (json.loads(f.read_text()).get(str(user_id)) or {}).get("canal") == str(canal):
                return   # ya registrado: ni siquiera se toma el lock
        except Exception:
            pass
        with lk.open("a") as lf:
            for _ in range(20):
                try:
                    fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                return
            d = json.loads(f.read_text()) if f.exists() else {}
            r = d.setdefault(str(user_id), {})
            if r.get("canal") != str(canal):   # visto "" = la bandeja arranca en el último mensaje del canal
                r.update(canal=str(canal), visto=str(msg_id or r.get("visto") or ""), abierto_at=int(time.time()))
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
                tmp.replace(f)
    except Exception:
        pass


def dm(user_id, texto, *, clave=None, severidad="info", mencion=None):
    """Mensaje directo a un usuario (abre el canal de DM si hace falta). Devuelve el mensaje (con channel_id).
    26-nov: también al diario (tema «mensajes»; `clave` = hilo, p. ej. encargo:<id>; `mencion` por defecto: si es a Juan).
    Con la bandera (y si no es de GitHub) va solo al diario: {"id": m_…, "channel_id": "dm_<usuario>"}."""
    men = (str(user_id) == _aprobador() and bool(_aprobador())) if mencion is None else bool(mencion)
    if solo_github() and not _de_github():
        _diario(_linea(texto, "dm", clave, severidad=severidad, mencion=men))
        return {"id": _id_local("m"), "channel_id": f"dm_{user_id}"}
    with _discord_permitido():
        ch = api("POST", "/users/@me/channels", {"recipient_id": str(user_id)})
        m = _post_dm(ch["id"], texto)
    registrar_dm(user_id, ch["id"], (m or {}).get("id"))   # 16-nov (B104): la bandeja lee las respuestas
    _anotar(texto, "dm", clave, severidad=severidad, mencion=men, discord=True)
    return m


def _post_dm(canal, texto):
    """El post de dm(): a Discord sin pasar por el diario (dm() anota una sola línea, con tema «mensajes»)."""
    out = None
    chunks = [texto[i:i + 1900] for i in range(0, len(texto), 1900)] or [""]
    with _discord_permitido():
        for c in chunks:
            out = api("POST", f"/channels/{canal}/messages", {"content": c, "allowed_mentions": {"users": []}})
    return out


def enlace(guild_id, channel_id, msg_id=None):
    return f"https://discord.com/channels/{guild_id}/{channel_id}" + (f"/{msg_id}" if msg_id else "")


def post_file(channel_id, path, text="", *, severidad="info", clave=None):
    """Sube un archivo (video, captura) a un canal o hilo. Discord admite hasta 10 MB por archivo para bots.
    26-nov: también al diario, con los metadatos del archivo (el archivo queda en hermes)."""
    path = Path(path)
    if es_local(channel_id) or solo_github():
        canal, hilo_ = _destino_seguro(channel_id)
        if es_local(channel_id) or not _a_discord(canal):
            _diario(_linea(text, canal, clave or hilo_, severidad=severidad, archivo=_meta_archivo(path)))
            return {"id": _id_local("m"), "channel_id": str(channel_id)}
    boundary = "fischer" + uuid.uuid4().hex
    payload = json.dumps({"content": text[:1900], "allowed_mentions": {"users": []}})
    cuerpo = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
              f"Content-Type: application/json\r\n\r\n{payload}\r\n"
              f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{path.name}\"\r\n"
              f"Content-Type: {mimetypes.guess_type(path.name)[0] or 'application/octet-stream'}\r\n\r\n").encode()
    cuerpo += path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    for _ in range(4):
        req = urllib.request.Request(f"{API}/channels/{channel_id}/messages", method="POST", data=cuerpo,
                                     headers={"Authorization": "Bot " + _token(), "User-Agent": "fischer-pedidos (hermes, 1.0)",
                                              "Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                out = json.loads(r.read().decode() or "{}")
            canal, hilo_ = _destino_seguro(channel_id)
            _anotar(text, canal, clave or hilo_, severidad=severidad, archivo=_meta_archivo(path), discord=True)
            return out
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(json.loads(e.read().decode() or "{}").get("retry_after", 2)) + 0.5)
                continue
            raise RuntimeError(f"discord upload {path.name}: {e.code} {e.read().decode()[:300]}")
    raise RuntimeError("discord upload: rate limit persistente")


# ---------------------------------------------------------------- 26-nov: lo que los crons imprimían para Discord
class _Copia:
    def __init__(self, real, buf):
        self._r, self._b = real, buf

    def write(self, s):
        self._b.write(s)
        return self._r.write(s)

    def flush(self):
        self._r.flush()

    def __getattr__(self, n):
        return getattr(self._r, n)


def salida_al_diario(canal):
    """Con la bandera (paso 2), lo que el script imprime (la salida que el cron de Hermes mandaba a Discord: pedidos-watch a
    #vigilante, limits-watch y sync-repos a #infra) va también al diario, al tema de `canal`, al terminar. Sin la bandera no
    hace nada: el cron la sigue entregando como antes."""
    if not solo_github():
        return
    import atexit, io
    buf = io.StringIO()
    sys.stdout = _Copia(sys.stdout, buf)

    def fin():
        t = buf.getvalue().strip()
        if not t or t.startswith("[SILENT]"):
            return
        try:
            cid = (_json(STATE_DIR / "discord-channels.json", {}) or {}).get(canal)
            if cid:
                post(cid, t)
            else:
                novedad(t, canal)
        except Exception as e:
            print(f"fischer_discord: no pude pasar la salida al diario: {str(e)[:200]}", file=sys.stderr)
    atexit.register(fin)
