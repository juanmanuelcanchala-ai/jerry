#!/usr/bin/env python3
"""Baja un documento de Google (Docs, Sheets o Slides) para un encargo de Jerry 2.0 (25-nov).

Francisco mandó la especificación de Agencias como link de Google Docs y Jerry no la pudo leer («el documento está
privado y me pide iniciar sesión»). Con esto:

    gdoc.py <link> [--carpeta DIR]

- Docs -> .md (o .txt si Google no da Markdown); Sheets -> .xlsx; Slides -> .pdf.
- Primero sin sesión (los compartidos con «cualquier persona con el enlace»). Si no alcanza, con la sesión PROPIA de Jerry
  (jerry@funnelchat.com, ~/.hermes/meet-sesion-jerry.json, la misma de notas_doc.py y agenda-jerry.py): ve lo que se le
  compartió a Jerry o a toda la organización.
- Solo GETs de lectura a https://docs.google.com (las cookies nunca van a otro host; reuniones/notas_doc.py). Nada se
  escribe en Google. Nunca imprime cookies.

Salida: una línea JSON {"estado": "ok", "archivo": …, "formato": …, "con_sesion": …} o
{"estado": "sin_acceso" | "sin_sesion" | "sesion_vencida" | "no_existe" | "no_soportado" | "error", "que_hacer": …}.
"""
import html
import json
import re
import sys
from html.parser import HTMLParser
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path.home()
sys.path.insert(0, str(HOME / "pipeline" / "reuniones"))
import notas_doc as nd  # noqa: E402

SESION = HOME / ".hermes" / "meet-sesion-jerry.json"
TIMEOUT = 60
MAX_BYTES = 40 << 20
LINK_RE = re.compile(r"https://docs\.google\.com/(document|spreadsheets|presentation)/d/([A-Za-z0-9_-]{20,100})")
# qué se pide de cada tipo, en orden: (ruta de exportación, extensión, cómo se reconoce que llegó bien)
EXPORTS = {
    # 26-nov: si el dueño desactivó la descarga para lectores, export responde 404 aunque Jerry vea el documento; la
    # versión simple (mobilebasic) sí responde y se pasa a texto.
    "document": [("export?format=md", ".md", "texto"), ("export?format=txt", ".txt", "texto"),
                 ("mobilebasic", ".txt", "html_doc")],
    "spreadsheets": [("export?format=xlsx", ".xlsx", b"PK\x03\x04")],
    "presentation": [("export/pdf", ".pdf", b"%PDF-")],
}
COMPARTIR = ("Pídele a quien lo mandó que lo comparta con jerry@funnelchat.com (como lector) o que lo mande como archivo "
             "por WhatsApp (PDF, Word, .md o .html llegan).")
SIN_SESION = ("No es público y la cuenta de Google de Jerry todavía no tiene sesión en hermes. Pide que lo compartan con "
              "«cualquier persona con el enlace» o que lo manden como archivo por WhatsApp (PDF, Word, .md o .html llegan).")


def _fetch(sesion):
    """fetch(url) -> (status, content_type, url_final, bytes). Sin sesión, sin cookies. Solo https://docs.google.com."""
    abridor = urllib.request.build_opener(nd._Redireccion())

    def fetch(url):
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or (u.hostname or "").lower() != "docs.google.com":
            raise ValueError(f"solo docs.google.com: {u.hostname}")
        h = {"User-Agent": nd.UA}
        if sesion:
            h["Cookie"] = nd.cookies_para(sesion, "docs.google.com", u.path or "/")
        try:
            with abridor.open(urllib.request.Request(url, method="GET", headers=h), timeout=TIMEOUT) as r:
                return r.status, r.headers.get("Content-Type") or "", r.geturl(), r.read(MAX_BYTES)
        except urllib.error.HTTPError as e:
            return e.code, (e.headers.get("Content-Type") if e.headers else "") or "", url, b""
    return fetch


class _Texto(HTMLParser):
    """El texto de la página mobilebasic de un documento: títulos con #, listas con -, celdas separadas con |."""
    BLOQUES = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes, self.saltar, self.en_body = [], 0, False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head", "title"):
            self.saltar += 1
        elif tag == "body":
            self.en_body = True
        elif tag in self.BLOQUES:
            self.partes.append("\n")
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.partes.append("#" * int(tag[1]) + " ")
            elif tag == "li":
                self.partes.append("- ")
        elif tag == "td":
            self.partes.append(" | ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "title"):
            self.saltar = max(0, self.saltar - 1)
        elif tag in self.BLOQUES:
            self.partes.append("\n")

    def handle_data(self, data):
        if not self.saltar and self.en_body:
            self.partes.append(data)


def html_a_texto(cuerpo):
    t = _Texto()
    t.feed(cuerpo.decode("utf-8", "replace"))
    texto = html.unescape("".join(t.partes)).replace("\xa0", " ")
    texto = re.sub(r"[ \t]+\n", "\n", texto)
    return re.sub(r"\n{3,}", "\n\n", texto).strip() + "\n"


def _bien(cuerpo, ct, marca):
    if marca == "html_doc":
        return "text/html" in (ct or "").lower()
    if marca == "texto":
        ct = (ct or "").lower()
        return ("text/plain" in ct or "text/markdown" in ct or "text/x-markdown" in ct) and b"\x00" not in cuerpo[:1 << 20]
    return cuerpo[:len(marca)] == marca


def bajar(link, carpeta, fetch_publico=None, fetch_sesion=None):
    m = LINK_RE.search(str(link or ""))
    if not m:
        return {"estado": "no_soportado", "que_hacer": "Solo links de docs.google.com (Docs, Sheets o Slides). Un archivo "
                                                       "de Drive o de otro sitio: pide que lo manden como archivo."}
    tipo, did = m.group(1), m.group(2)
    intentos = [("publico", fetch_publico or _fetch(None))]
    if fetch_sesion is not None:
        intentos.append(("sesion", fetch_sesion))
    elif SESION.exists():
        try:
            intentos.append(("sesion", _fetch(json.loads(SESION.read_text()))))
        except Exception:
            pass
    ultimo, estados = "sin_acceso", []
    for quien, fetch in intentos:
        for ruta, ext, marca in EXPORTS[tipo]:
            try:
                st, ct, final, cuerpo = fetch(f"https://docs.google.com/{tipo}/d/{did}/{ruta}")
            except nd.SesionVencida:
                ultimo = "sesion_vencida" if quien == "sesion" else ultimo
                break
            except Exception as e:
                ultimo = f"error: {type(e).__name__}"
                continue
            if (urllib.parse.urlsplit(final or "").hostname or "").lower() == "accounts.google.com":
                ultimo = "sesion_vencida" if quien == "sesion" else ultimo
                break
            estados.append(st)
            if st == 200 and cuerpo and _bien(cuerpo, ct, marca):
                if marca == "html_doc":   # la página simple: solo su texto (si no trae texto, no es el documento)
                    cuerpo = html_a_texto(cuerpo).encode()
                    if len(cuerpo.strip()) < 20:
                        continue
                carpeta.mkdir(parents=True, exist_ok=True)
                f = carpeta / f"gdoc-{did[:16]}{ext}"
                f.write_bytes(cuerpo)
                return {"estado": "ok", "archivo": str(f), "formato": ext.lstrip("."), "con_sesion": quien == "sesion",
                        "bytes": len(cuerpo)}
    if estados and all(x == 404 for x in estados):   # 26-nov: un 404 de un formato no corta los demás
        return {"estado": "no_existe", "que_hacer": "El link no lleva a un documento: pide el link correcto o el archivo."}
    if ultimo == "sesion_vencida":
        return {"estado": "sesion_vencida", "que_hacer": "La sesión de Google de Jerry venció. " + COMPARTIR}
    if ultimo.startswith("error"):
        return {"estado": "error", "detalle": ultimo, "que_hacer": "Reintenta en unos minutos o " + COMPARTIR[0].lower() + COMPARTIR[1:]}
    if len(intentos) == 1:
        return {"estado": "sin_sesion", "que_hacer": SIN_SESION}
    return {"estado": "sin_acceso", "que_hacer": COMPARTIR}


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    carpeta = Path.cwd()
    if "--carpeta" in argv:
        i = argv.index("--carpeta")
        carpeta = Path(argv[i + 1])
        del argv[i:i + 2]
    r = bajar(argv[0], carpeta)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["estado"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
