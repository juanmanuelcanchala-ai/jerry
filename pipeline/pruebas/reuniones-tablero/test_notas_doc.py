"""Pruebas de notas_doc.py (transcripción completa desde el documento de notas de Gemini), sin red: el fetch es falso.
NOTAS_DOC=<ruta> para probar otra copia; por defecto, la de esta carpeta. Los textos de reunión son inventados."""
import importlib.util
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("NOTAS_DOC") or AQUI / "notas_doc.py")
DID = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0U1v2"
DOC = f"https://docs.google.com/document/d/{DID}"
BASE = f"https://docs.google.com/document/d/{DID}"
NOTAS = ("📝 Notas\nResumen\nSe revisaron las métricas de la semana.\n\nDetalles\nInforme de ventas: subieron.\n\n"
         "Próximos pasos sugeridos\n[Persona A] Revisar el informe.\n")
TRANS = ("📖 Transcripción\n00:00:00\n\nPersona A: Arrancamos con el tablero.\nPersona B: Falta el botón de exportar.\n\n"
         "00:05:12\n\nPersona A: Entonces lo pedimos para la próxima semana.\nPersona B: Listo.\n")


@pytest.fixture
def nd():
    spec = importlib.util.spec_from_file_location("notas_doc_bajo_prueba", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.log = lambda s: None
    return m


class Fetch:
    def __init__(self, rutas):
        self.rutas = rutas
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        v = self.rutas.get(url.replace(BASE, ""))
        if isinstance(v, Exception):
            raise v
        if v is None:
            return 404, "text/html", url, b""
        if isinstance(v, tuple):
            return v
        return 200, "text/plain; charset=utf-8", url, v.encode()


def html_tabs(*tabs, escapado=False):
    partes = []
    for tid, titulo in tabs:
        x = {"tabId": tid, "title": titulo} if titulo else {"tabId": tid}
        partes.append(json.dumps(x, ensure_ascii=False))
    js = "[" + ",".join(partes) + "]"
    if escapado:
        js = js.replace('"', '\\"')
    return 200, "text/html", BASE + "/edit", f"<html><script>var m = '{js}';</script></html>".encode()


def test_cookies_solo_de_google_vigentes_y_del_path(nd):
    ahora = time.time()
    s = {"cookies": [
        {"name": "SID", "value": "a", "domain": ".google.com", "path": "/", "expires": -1},
        {"name": "DOCS", "value": "b", "domain": "docs.google.com", "path": "/", "expires": ahora + 3600},
        {"name": "DOCP", "value": "c", "domain": "docs.google.com", "path": "/document", "expires": -1},
        {"name": "OTRO", "value": "d", "domain": "docs.google.com", "path": "/spreadsheets", "expires": -1},
        {"name": "ACC", "value": "e", "domain": "accounts.google.com", "path": "/", "expires": -1},
        {"name": "MALO", "value": "f", "domain": ".evil.com", "path": "/", "expires": -1},
        {"name": "VIEJA", "value": "g", "domain": ".google.com", "path": "/", "expires": ahora - 10},
    ]}
    h = nd.cookies_para(s, "docs.google.com", "/document/d/x/edit", ahora)
    assert sorted(x.split("=")[0] for x in h.split("; ")) == ["DOCP", "DOCS", "SID"]


def test_pestanas_ids_y_titulos(nd):
    _, _, _, html = html_tabs(("t.0", "Notas"), ("t.abc123", "Transcripción"), ("t.0", "Notas"))
    assert nd.pestanas(html.decode()) == [("t.0", "Notas"), ("t.abc123", "Transcripción")]
    _, _, _, html = html_tabs(("t.0", None), ("t.zz9", "Transcript"), escapado=True)
    assert nd.pestanas(html.decode()) == [("t.0", None), ("t.zz9", "Transcript")]


def test_elige_la_pestana_de_transcripcion(nd):
    f = Fetch({"/edit": html_tabs(("t.0", "Notas"), ("t.abc", "Transcripción")),
               "/export?format=txt&tab=t.0": NOTAS, "/export?format=txt&tab=t.abc": TRANS})
    r = nd.transcripcion_del_doc(DOC, fetch=f)
    assert r["estado"] == "ok" and r["pestana"] == "Transcripción" and r["pestanas"] == 2
    assert "Falta el botón de exportar" in r["texto"] and "Próximos pasos" not in r["texto"]
    assert r["palabras"] == len(r["texto"].split())
    assert all(u.startswith("https://docs.google.com/") for u in f.urls)


def test_sin_titulos_reconoce_la_transcripcion_por_las_marcas_de_tiempo(nd):
    f = Fetch({"/edit": html_tabs(("t.0", None), ("t.k", None)),
               "/export?format=txt&tab=t.0": NOTAS, "/export?format=txt&tab=t.k": TRANS.replace("📖 Transcripción\n", "")})
    r = nd.transcripcion_del_doc(DOC, fetch=f)
    assert r["estado"] == "ok" and r["pestana"] == "t.k"


def test_pestanas_repetidas_por_un_export_que_ignora_tab_y_seccion_del_export_entero(nd):
    entero = NOTAS + "\n" + TRANS
    f = Fetch({"/edit": html_tabs(("t.0", "Notas")), "/export?format=txt&tab=t.0": NOTAS, "/export?format=txt": entero})
    r = nd.transcripcion_del_doc(DOC, fetch=f)
    assert r["estado"] == "ok" and r["texto"].startswith("📖 Transcripción") and "Resumen" not in r["texto"]


def test_sin_editor_igual_prueba_el_export_entero(nd):
    f = Fetch({"/edit": RuntimeError("timeout"), "/export?format=txt": NOTAS + "\n" + TRANS})
    assert nd.transcripcion_del_doc(DOC, fetch=f)["estado"] == "ok"


def test_solo_notas_es_sin_pestana(nd):
    f = Fetch({"/edit": html_tabs(("t.0", "Notas")), "/export?format=txt&tab=t.0": NOTAS, "/export?format=txt": NOTAS})
    r = nd.transcripcion_del_doc(DOC, fetch=f)
    assert r["estado"] == "sin_pestana" and "texto" not in r


def test_un_titulo_transcripcion_en_las_notas_sin_marcas_no_engana(nd):
    notas = "Transcripción\nNo se grabó la transcripción de esta reunión.\n" + NOTAS
    f = Fetch({"/edit": html_tabs(("t.0", None)), "/export?format=txt&tab=t.0": notas, "/export?format=txt": notas})
    assert nd.transcripcion_del_doc(DOC, fetch=f)["estado"] == "sin_pestana"


def test_sesion_vencida_y_sin_acceso(nd):
    f = Fetch({"/edit": (200, "text/html", "https://accounts.google.com/ServiceLogin?continue=x", b"login")})
    assert nd.transcripcion_del_doc(DOC, fetch=f)["estado"] == "sesion_vencida"
    f = Fetch({"/edit": (403, "text/html", BASE + "/edit", b"")})
    assert nd.transcripcion_del_doc(DOC, fetch=f)["estado"] == "sin_acceso"
    f = Fetch({"/edit": html_tabs(("t.0", None)), "/export?format=txt&tab=t.0": (200, "text/html", BASE, b"<html>")})
    assert nd.transcripcion_del_doc(DOC, fetch=f)["estado"] == "sin_acceso"

    def vencida(url):
        raise nd.SesionVencida("accounts.google.com")
    assert nd.transcripcion_del_doc(DOC, fetch=vencida)["estado"] == "sesion_vencida"


def test_sin_sesion_sin_link_y_errores_no_levantan(nd, tmp_path):
    r = nd.transcripcion_del_doc(DOC, sesion_f=tmp_path / "no-existe.json")
    assert r["estado"] == "sin_sesion"
    assert nd.transcripcion_del_doc("https://example.com/x", fetch=lambda u: pytest.fail("no debía pedir nada"))["estado"] == "error"

    def roto(url):
        if url.endswith("/edit"):
            return html_tabs(("t.0", None))
        raise ValueError("algo raro")
    assert nd.transcripcion_del_doc(DOC, fetch=roto)["estado"] == "error"


def test_redireccion_no_lleva_cookies_fuera_de_docs(nd):
    h = nd._Redireccion()
    req = urllib.request.Request(BASE + "/export?format=txt", headers={"Cookie": "SID=secreto", "User-Agent": "x"})
    otro = h.redirect_request(req, None, 307, "Temporary", {}, "https://doc-0s-1a.googleusercontent.com/export/abc?token=1")
    assert otro.get_header("Cookie") is None and otro.get_header("User-agent") == "x"
    mismo = h.redirect_request(req, None, 302, "Found", {}, BASE + "/export?format=txt&id=1")
    assert mismo.get_header("Cookie") == "SID=secreto"
    with pytest.raises(nd.SesionVencida):
        h.redirect_request(req, None, 302, "Found", {}, "https://accounts.google.com/ServiceLogin?continue=x")
    for mala in ("https://evil.example.com/x", "http://docs.google.com/x"):
        with pytest.raises(urllib.error.HTTPError):
            h.redirect_request(req, None, 302, "Found", {}, mala)


def test_fetch_solo_a_docs_google(nd, tmp_path):
    s = tmp_path / "sesion.json"
    s.write_text(json.dumps({"cookies": [{"name": "SID", "value": "a", "domain": ".google.com", "path": "/"}]}))
    fetch = nd.fetch_con_sesion(s)
    for url in ("https://evil.example.com/document/d/x", "http://docs.google.com/document/d/x"):
        with pytest.raises(ValueError):
            fetch(url)


def test_probar_no_muestra_el_contenido(nd, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(nd, "REUNIONES", tmp_path)
    (tmp_path / "r1").mkdir()
    (tmp_path / "r1" / "notas-gemini.txt").write_text(f"Notas de Gemini de la reunión «X» (18 nov 2026).\nDocumento: {DOC}\n")
    monkeypatch.setattr(nd, "transcripcion_del_doc", lambda url: {"estado": "ok", "texto": "CONTENIDO-PRIVADO", "palabras": 1,
                                                                   "pestanas": 2, "pestana": "Transcripción"})
    assert nd._probar("r1") == 0
    out = capsys.readouterr().out
    assert "CONTENIDO-PRIVADO" not in out and '"palabras": 1' in out
