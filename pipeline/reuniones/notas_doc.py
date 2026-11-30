#!/usr/bin/env python3
"""Transcripción completa de una reunión desde el documento de notas de Gemini (18-nov, Juan: «haz que el hermes también vea
las transcripciones de las llamadas de las reuniones y que de ahí el PO en Torre saque un tablero de requerimientos nuevos»).

Lo que llega a jerry@funnelchat.com (revisado el 18-nov con los dos correos que hubo, uid 9987 y 10058): un solo correo de
gemini-notes@google.com por reunión, sin adjuntos, con el resumen y los próximos pasos en el cuerpo y el link al documento de
notas con «?tab=t.<id>» (la pestaña de las notas; el documento tiene más de una). No llega ningún correo aparte de «Transcripción»
ni de grabación. Cuando la reunión tuvo la transcripción prendida, Meet la deja como otra pestaña («Transcripción») del mismo
documento, que se comparte con los invitados de la organización, Jerry incluido.

Con la sesión PROPIA de Jerry (~/.hermes/meet-sesion-jerry.json, la misma que usa agenda-jerry.py; nunca la de Juan) se hacen
solo GETs de lectura a docs.google.com:
  1. /document/d/<id>/edit             -> los ids (y, si se leen, los títulos) de las pestañas
  2. /document/d/<id>/export?format=txt&tab=<t.id> por pestaña (hasta MAX_PESTANAS)
  3. /document/d/<id>/export?format=txt (sin pestaña), por si Google exporta todo junto
y se elige la pestaña que es una transcripción (título «Transcripción»/«Transcript», o el texto con marcas de tiempo y
hablantes). Las cookies se mandan solo a docs.google.com (una redirección a otro host va sin cookies; una a la página de
inicio de sesión corta: la sesión venció). Nada se escribe en Google.

Estados de transcripcion_del_doc(): ok · sin_sesion · sesion_vencida · sin_acceso · no_existe · sin_pestana · error.
Uso a mano (después de iniciar la sesión de Jerry): notas_doc.py --probar <id de reunión>   (muestra solo conteos y
títulos de pestañas, nunca el contenido)."""
import hashlib
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path.home()
SESION = HOME / ".hermes" / "meet-sesion-jerry.json"
REUNIONES = HOME / "pipeline" / "reuniones"
DOC_RE = re.compile(r"https://docs\.google\.com/document/d/([A-Za-z0-9_-]{20,100})")
TAB_RE = re.compile(r"^t\.[a-z0-9]{1,24}$")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
MAX_PESTANAS = 6
MAX_BYTES = 6 * 1024 * 1024
TEXTO_MAX = 600_000            # lo que se guarda; el PO lee los primeros 150.000 caracteres de transcripcion.txt
TIMEOUT = 60
TITULO_TRANS_RE = re.compile(r"(?i)^\W{0,4}(transcripci[oó]n|transcript|transcri[cç][aã]o)\b")
MARCA_RE = re.compile(r"^\s*\[?\(?\d{1,2}:\d{2}(:\d{2})?\)?\]?\s*$")                  # «00:05:12» sola en su línea
LINEA_CON_MARCA_RE = re.compile(r"^\s*\[?\d{1,2}:\d{2}(:\d{2})?\]?\s+\S")             # «[00:05:12] Ana: …»
HABLANTE_RE = re.compile(r"^(\[?\d{1,2}:\d{2}(:\d{2})?\]?\s+)?[A-ZÁÉÍÓÚÑ][^\[\]:\n]{0,40}:\s+\S")


class SesionVencida(Exception):
    pass


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + m, flush=True)


# ---------------------------------------------------------------- sesión y GETs

def cookies_para(sesion, host, path="/", ahora=None):
    """Header Cookie con las cookies de la sesión (formato storageState de Playwright) que valen para host y path: dominio
    igual o padre («.google.com» vale para docs.google.com), path prefijo, sin vencer. Nunca de otros dominios."""
    ahora = ahora or time.time()
    host = host.lower()
    partes = {}
    for c in (sesion or {}).get("cookies") or []:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        dom = str(c.get("domain") or "").lower().lstrip(".")
        if not dom or not (host == dom or host.endswith("." + dom)):
            continue
        cp = str(c.get("path") or "/")
        if not (path == cp or path.startswith(cp.rstrip("/") + "/") or cp == "/"):
            continue
        exp = c.get("expires")
        if isinstance(exp, (int, float)) and 0 < exp < ahora:
            continue
        partes[c["name"]] = str(c.get("value") or "")
    return "; ".join(f"{k}={v}" for k, v in partes.items())


def _host_google(h):
    h = (h or "").lower()
    return h == "google.com" or h.endswith(".google.com")


class _Redireccion(urllib.request.HTTPRedirectHandler):
    """Una redirección a la página de inicio de sesión corta (la sesión venció). A otro host de Google que no sea
    docs.google.com (p. ej. *.googleusercontent.com, donde Google sirve las descargas con un token en el link) se sigue SIN
    cookies. Fuera de Google, o sin https, no se sigue."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        host = (u.hostname or "").lower()
        if u.scheme != "https":
            raise urllib.error.HTTPError(newurl, code, "redirección sin https", headers, fp)
        if host == "accounts.google.com" or "/ServiceLogin" in u.path or "/signin" in u.path.lower():
            raise SesionVencida(host)
        if not (_host_google(host) or host.endswith(".googleusercontent.com")):
            raise urllib.error.HTTPError(newurl, code, f"redirección fuera de Google ({host})", headers, fp)
        nuevos = {k: v for k, v in req.header_items() if k.lower() not in ("cookie", "content-length", "content-type")}
        if host == "docs.google.com":
            ck = req.get_header("Cookie") or req.unredirected_hdrs.get("Cookie")
            if ck:
                nuevos["Cookie"] = ck
        return urllib.request.Request(newurl, headers=nuevos, method="GET")


def fetch_con_sesion(sesion_f=None):
    """-> fetch(url) -> (status, content_type, url_final, bytes). Solo GET y solo a https://docs.google.com/."""
    sesion = json.loads(Path(sesion_f or SESION).read_text())
    abridor = urllib.request.build_opener(_Redireccion())

    def fetch(url):
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or (u.hostname or "").lower() != "docs.google.com":
            raise ValueError(f"solo docs.google.com: {u.hostname}")
        req = urllib.request.Request(url, method="GET", headers={
            "User-Agent": UA, "Cookie": cookies_para(sesion, "docs.google.com", u.path or "/")})
        try:
            with abridor.open(req, timeout=TIMEOUT) as r:
                return r.status, r.headers.get("Content-Type") or "", r.geturl(), r.read(MAX_BYTES)
        except urllib.error.HTTPError as e:
            return e.code, (e.headers.get("Content-Type") if e.headers else "") or "", url, b""
    return fetch


# ---------------------------------------------------------------- lectura del documento

def doc_id(url):
    m = DOC_RE.search(str(url or ""))
    return m.group(1) if m else None


def pestanas(html):
    """[(id, título o None)] de las pestañas que nombra la página del editor, en orden y sin repetir. El título se busca
    cerca del id (las claves cambian según la versión del editor: title, tabTitle, name; con o sin comillas escapadas)."""
    out, vistos = [], set()
    html = html or ""
    ids = list(re.finditer(r'\\?"(t\.[a-z0-9]{1,24})\\?"', html))
    for i, m in enumerate(ids):
        tid = m.group(1)
        if tid in vistos or not TAB_RE.match(tid):
            continue
        vistos.add(tid)
        hasta = min(m.end() + 400, ids[i + 1].start() if i + 1 < len(ids) else len(html))
        cerca = html[m.end():hasta]   # el título de ESTA pestaña: nunca más allá del id de la siguiente
        t = re.search(r'\\?"(?:title|tabTitle|name)\\?"\s*:\s*\\?"([^"\\]{1,80})\\?"', cerca)
        out.append((tid, t.group(1) if t else None))
    return out


def _sin_tildes(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


def puntaje(texto):
    """(marcas de tiempo, líneas de hablante) del texto."""
    lineas = [x for x in (texto or "").splitlines() if x.strip()]
    marcas = sum(1 for x in lineas if MARCA_RE.match(x) or LINEA_CON_MARCA_RE.match(x))
    habla = sum(1 for x in lineas if HABLANTE_RE.match(x))
    return marcas, habla


def parece_transcripcion(texto, titulo=None):
    if titulo and TITULO_TRANS_RE.match(titulo.strip()):
        return bool((texto or "").strip())
    marcas, habla = puntaje(texto)
    primeras = [x.strip() for x in (texto or "").splitlines() if x.strip()][:3]
    if marcas >= 1 and any(TITULO_TRANS_RE.match(x) or re.search(r"(?i)\s[-–]\s*(transcripci[oó]n|transcript)\s*$", x)
                           for x in primeras):
        return True   # «Transcripción» o «<reunión> - Transcripción» arriba, y alguna marca de tiempo
    return marcas >= 2 or (marcas >= 1 and habla >= 10)


def seccion_transcripcion(texto):
    """En un export con todas las pestañas juntas: desde la línea que titula la transcripción hasta el final, si lo que
    sigue tiene marcas de tiempo. None si no hay."""
    lineas = (texto or "").splitlines()
    for i, x in enumerate(lineas):
        if TITULO_TRANS_RE.match(x.strip()) and len(x.strip()) <= 80:
            resto = "\n".join(lineas[i:])
            if puntaje(resto)[0] >= 1:
                return resto.strip()
    return None


def _texto(r):
    st, ct, final, cuerpo = r
    if (urllib.parse.urlsplit(final or "").hostname or "").lower() == "accounts.google.com":
        raise SesionVencida("accounts.google.com")
    if st in (401, 403):
        return "sin_acceso", None
    if st == 404:
        return "no_existe", None
    if st != 200:
        return "error", f"HTTP {st}"
    if "text/plain" not in (ct or "").lower():
        # la descarga de un documento sin permiso (o con la sesión vencida) devuelve una página HTML, no el texto
        return ("sesion_vencida" if b"ServiceLogin" in (cuerpo or b"")[:200000] else "sin_acceso"), None
    return "ok", (cuerpo or b"").decode("utf-8", "replace").lstrip("\ufeff")


def transcripcion_del_doc(url, fetch=None, sesion_f=None):
    """-> {"estado", "texto" (solo con ok), "pestana", "pestanas", "palabras", "detalle"}. Nunca levanta: un error es un
    estado (el que llama sigue con las notas)."""
    did = doc_id(url)
    if not did:
        return {"estado": "error", "detalle": "sin link de documento", "pestanas": 0, "palabras": 0}
    if fetch is None:
        sf = Path(sesion_f or SESION)
        if not sf.exists():
            return {"estado": "sin_sesion", "detalle": f"falta {sf.name}", "pestanas": 0, "palabras": 0}
        try:
            fetch = fetch_con_sesion(sf)
        except Exception as e:
            return {"estado": "error", "detalle": f"no pude leer la sesión: {type(e).__name__}", "pestanas": 0, "palabras": 0}
    base = f"https://docs.google.com/document/d/{did}"
    try:
        tabs = []
        try:
            st, ct, final, html = fetch(base + "/edit")
            if (urllib.parse.urlsplit(final or "").hostname or "").lower() == "accounts.google.com":
                raise SesionVencida("accounts.google.com")
            if st in (401, 403, 404):
                return {"estado": "sin_acceso" if st != 404 else "no_existe", "pestanas": 0, "palabras": 0,
                        "detalle": f"HTTP {st} en el editor"}
            if st == 200:
                tabs = pestanas((html or b"").decode("utf-8", "replace"))[:MAX_PESTANAS]
        except SesionVencida:
            raise
        except Exception as e:   # sin la lista de pestañas igual se intenta el export entero
            log(f"notas_doc: no pude leer el editor ({type(e).__name__})")
        vistos, candidatos = set(), []
        for tid, titulo in tabs:
            est, tx = _texto(fetch(f"{base}/export?format=txt&tab={tid}"))
            if est != "ok":
                if est in ("sin_acceso", "sesion_vencida", "no_existe"):
                    return {"estado": est, "pestanas": len(tabs), "palabras": 0, "detalle": f"pestaña {tid}"}
                continue
            h = hashlib.sha1(tx.encode()).hexdigest()
            if h in vistos:
                continue
            vistos.add(h)
            if parece_transcripcion(tx, titulo):
                candidatos.append((puntaje(tx), titulo or tid, tx))
        if not candidatos:
            est, tx = _texto(fetch(f"{base}/export?format=txt"))
            if est != "ok":
                return {"estado": est, "pestanas": len(tabs), "palabras": 0, "detalle": "export entero"}
            sec = seccion_transcripcion(tx)
            if sec:
                candidatos.append((puntaje(sec), "Transcripción (export entero)", sec))
            elif hashlib.sha1(tx.encode()).hexdigest() not in vistos and parece_transcripcion(tx):
                candidatos.append((puntaje(tx), "documento entero", tx))
        if not candidatos:
            return {"estado": "sin_pestana", "pestanas": len(tabs), "palabras": 0,
                    "detalle": "el documento no tiene una pestaña de transcripción (¿la reunión no tuvo la transcripción prendida?)"}
        candidatos.sort(key=lambda c: c[0], reverse=True)
        _, nombre, tx = candidatos[0]
        tx = re.sub(r"\n{3,}", "\n\n", tx.replace("\r\n", "\n")).strip()
        return {"estado": "ok", "texto": tx[:TEXTO_MAX], "pestana": nombre, "pestanas": len(tabs),
                "palabras": len(tx.split()), "recortada": len(tx) > TEXTO_MAX}
    except SesionVencida:
        return {"estado": "sesion_vencida", "pestanas": 0, "palabras": 0, "detalle": "Google pidió iniciar sesión"}
    except Exception as e:
        return {"estado": "error", "pestanas": 0, "palabras": 0, "detalle": f"{type(e).__name__}: {str(e)[:120]}"}


def _probar(rid):
    d = REUNIONES / rid
    f = d / "notas-gemini.txt"
    if not f.exists():
        print(f"no hay notas-gemini.txt en {rid}")
        return 1
    m = DOC_RE.search(f.read_text())
    if not m:
        print("las notas no traen el link del documento")
        return 1
    r = transcripcion_del_doc(m.group(0))
    print(json.dumps({k: v for k, v in r.items() if k != "texto"}, ensure_ascii=False))   # nunca el contenido
    return 0 if r["estado"] == "ok" else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probar" and re.fullmatch(r"[\w.-]{1,120}", sys.argv[2]):
        sys.exit(_probar(sys.argv[2]))
    print(__doc__.split("Uso a mano")[1].strip() if "Uso a mano" in __doc__ else "uso: notas_doc.py --probar <id>")
    sys.exit(2)
