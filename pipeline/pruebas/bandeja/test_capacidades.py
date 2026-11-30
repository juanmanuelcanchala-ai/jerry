"""Tests de lo que Jerry no podía hacer y ahora sí (25-nov, Juan: «revisa qué le han escrito a Jerry, mira qué no puede
hacer todavía y démosle la habilidad»):
- documentos de WhatsApp además del PDF (.html, .md, .docx…): Francisco mandó los mockups de Agencias y no se bajaron;
- tiempo estimado hasta producción (Francisco: «cada issue que tomes tenga tiempo estimado»);
- preguntas de cómo funcionan cobros y cancelaciones = encargo (Mayra);
- bd-ro.py: lectura de las bases de producción para los encargos (sin red: conexión falsa);
- gdoc.py: Google Docs, Sheets y Slides (sin red: fetch falso);
- las reglas del encargo que lo cuentan.
    ~/pipeline/pruebas/correr.sh <candidatos> -- -k capacidades
"""
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
import dm_bandeja as db  # noqa: E402
import wa_medios as wm  # noqa: E402
import sqlro  # noqa: E402


def _modulo(nombre, archivo):
    spec = importlib.util.spec_from_file_location(nombre, str(AQUI / archivo))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


bdro = _modulo("bd_ro", "bd-ro.py")
gdoc = _modulo("gdoc", "gdoc.py")
enc = _modulo("encargo_capac", "encargo.py")


# ---------------------------------------------------------------- documentos de WhatsApp
@pytest.mark.parametrize("mime,ext", [
    ("text/html", ".html"), ("text/markdown", ".md"), ("text/plain; charset=utf-8", ".txt"), ("text/csv", ".csv"),
    ("application/json", ".json"), ("application/pdf", ".pdf"), ("text/x-python", ".txt"),
    ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
])
def test_capacidades_documentos_que_se_bajan(mime, ext):
    assert wm.clase("document", mime) == "documento"
    assert wm._ext("documento", mime) == ext


@pytest.mark.parametrize("mime", ["application/zip", "application/x-msdownload", "application/octet-stream", ""])
def test_capacidades_documentos_que_no(mime):
    assert wm.clase("document", mime) is None


def test_capacidades_doc_ok(tmp_path):
    html = tmp_path / "a.html"
    html.write_text("<!doctype html><title>Agencias — Mockups</title>", encoding="utf-8")
    binario = tmp_path / "b.md"
    binario.write_bytes(b"MZ\x00\x00\x90")
    docx = tmp_path / "c.docx"
    docx.write_bytes(b"PK\x03\x04resto")
    falso = tmp_path / "d.docx"
    falso.write_text("no soy un zip")
    pdf = tmp_path / "e.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")
    assert wm._medio_ok(html, "documento")
    assert not wm._medio_ok(binario, "documento")
    assert wm._medio_ok(docx, "documento")
    assert not wm._medio_ok(falso, "documento")
    assert wm._medio_ok(pdf, "documento")
    grande = tmp_path / "f.txt"
    grande.write_bytes(b"a" * (wm.DOC_MAX + 1))
    assert not wm._medio_ok(grande, "documento")


def test_capacidades_bajar_html_de_la_copia_de_wacli(tmp_path):
    almacen = tmp_path / "media"
    src = almacen / "chat" / "ID1" / "document" / "Agencias — Mockups.html"
    src.parent.mkdir(parents=True)
    src.write_text("<html><body>Clientes</body></html>", encoding="utf-8")

    def wacli(*a, **k):
        raise AssertionError("no debería pedir la descarga: la copia ya está")
    f = wm.bajar("x@s.whatsapp.net", {"id": "ID1", "medio": "document", "mime": "text/html", "local": str(src)},
                 tmp_path / "out", wacli, almacen=almacen)
    assert f.suffix == ".html" and "Clientes" in f.read_text()


# ---------------------------------------------------------------- tiempo estimado hasta producción
def _promesas(tmp_path, monkeypatch, horas, dias_atras=1):
    raiz = tmp_path / "wa"
    raiz.mkdir()
    monkeypatch.setattr(db, "_wg_raiz", lambda: raiz)
    db._ESTIMADO_CACHE.clear()
    ahora = datetime(2026, 11, 25, 20, 0, tzinfo=timezone.utc)
    d = {"_nota": "x"}
    for i, h in enumerate(horas):
        fin = ahora - timedelta(days=dias_atras, minutes=i)
        d[f"Funnelchat#{i}"] = {"estado": "avisado", "prometido_at": (fin - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%MZ"),
                                "avisado_at": fin.strftime("%Y-%m-%dT%H:%MZ")}
    d["Funnelchat#999"] = {"estado": "pendiente", "prometido_at": "2026-11-25T10:00Z"}
    (raiz / "avisar-en-prod.json").write_text(json.dumps(d))
    return ahora.timestamp()


def test_capacidades_estimado_con_historia(tmp_path, monkeypatch):
    # 28-nov: la pendiente (#999, 10 h) también cuenta (Kaplan-Meier): 13 casos
    ahora = _promesas(tmp_path, monkeypatch, [2, 4, 6, 8, 10, 12, 14, 20, 30, 40, 50, 60])
    est = db.estimado_prod(ahora)
    assert est["n"] == 13 and 13 <= est["p50_h"] <= 15 and 39 <= est["p75_h"] <= 41
    f = db.frase_estimado(est)
    assert f.startswith("⏱️ Estimado hasta producción: unas 14 h") and "últimos 13 arreglos" in f and "2 días" in f
    r = db.reglas_estimado(est)
    assert "Nunca contestes que no puedes dar una fecha" in r and "13 arreglos" in r and "posible caída" in r


def test_capacidades_estimado_pocos(tmp_path, monkeypatch):
    ahora = _promesas(tmp_path, monkeypatch, [3] * 6)   # 6 cumplidas + 1 pendiente < ESTIMADO_MIN
    assert db.estimado_prod(ahora) is None and db.frase_estimado(db.estimado_prod(ahora)) == ""


def test_capacidades_estimado_viejos(tmp_path, monkeypatch):
    ahora = _promesas(tmp_path, monkeypatch, [3] * 20, dias_atras=45)
    assert db.estimado_prod(ahora) is None


def test_capacidades_estimado_sin_archivo_no_lanza(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_wg_raiz", lambda: tmp_path / "no-existe")
    db._ESTIMADO_CACHE.clear()
    assert db.estimado_prod() is None and db.frase_estimado() == "" and db.reglas_estimado() == ""


def _promesas_h(tmp_path, monkeypatch, avisadas, pendientes=(), cerradas=()):
    """avisadas = [(hace cuántas horas se prometió, cuánto tardó)], pendientes y cerradas = [hace cuántas horas]."""
    raiz = tmp_path / "wa"
    raiz.mkdir()
    monkeypatch.setattr(db, "_wg_raiz", lambda: raiz)
    db._ESTIMADO_CACHE.clear()
    ahora = datetime(2026, 11, 28, 17, 0, tzinfo=timezone.utc)
    f = "%Y-%m-%dT%H:%MZ"
    d = {}
    for i, (hace, dur) in enumerate(avisadas):
        t0 = ahora - timedelta(hours=hace)
        d[f"Funnelchat#{i}"] = {"estado": "avisado", "prometido_at": t0.strftime(f),
                                "avisado_at": (t0 + timedelta(hours=dur)).strftime(f)}
    for i, hace in enumerate(pendientes):
        d[f"Funnelchat#p{i}"] = {"estado": "pendiente", "prometido_at": (ahora - timedelta(hours=hace)).strftime(f)}
    for i, hace in enumerate(cerradas):
        d[f"Funnelchat#c{i}"] = {"estado": "cerrada_sin_arreglo", "prometido_at": (ahora - timedelta(hours=hace)).strftime(f)}
    (raiz / "avisar-en-prod.json").write_text(json.dumps(d))
    return ahora.timestamp()


def test_capacidades_estimado_sigue_al_camino_rapido(tmp_path, monkeypatch):
    """28-nov (Juan: «ya no son 11 h, son mucho menos»): 40 arreglos viejos de ~11 h y los 14 de después del camino
    rápido, de ~40 min. Antes salía «unas 11 h»; ahora mandan las últimas 20 promesas."""
    viejos = [(200 + i, 11) for i in range(40)]
    nuevos = [(1 + i, 0.4 + 0.05 * i) for i in range(14)]
    ahora = _promesas_h(tmp_path, monkeypatch, viejos + nuevos, pendientes=[0.2, 2], cerradas=[3])
    est = db.estimado_prod(ahora)
    assert est["n"] == 20 and est["p50_h"] < 1
    f = db.frase_estimado(est)
    assert f.startswith("⏱️ Estimado hasta producción: unos ") and " min (la mitad de mis últimos 20 arreglos" in f
    assert not f.startswith("⏱️ Estimado hasta producción: unas 11 h")   # las 4 viejas solo pesan en el «3 de cada 4»


def test_capacidades_estimado_las_trabadas_no_desaparecen(tmp_path, monkeypatch):
    """Si la mitad sale en 30 min pero la otra mitad lleva 20 h trabada, no se puede decir que 3 de cada 4 salieron."""
    ahora = _promesas_h(tmp_path, monkeypatch, [(30 + i, 0.5) for i in range(8)], pendientes=[20] * 8)
    est = db.estimado_prod(ahora)
    assert est["n"] == 16 and est["p50_h"] == 0.5 and est["p75_h"] is None
    f = db.frase_estimado(est)
    assert f == "⏱️ Estimado hasta producción: unos 30 min (la mitad de mis últimos 16 arreglos llegó en ese tiempo o menos)."
    assert "3 de cada 4" not in db.reglas_estimado(est)


def test_capacidades_km_percentil():
    assert db._km_percentil([(1, True), (2, True), (3, True), (4, True)], 0.5) == 2
    assert db._km_percentil([(1, True), (5, False), (5, False), (5, False)], 0.5) is None
    assert db._km_percentil([], 0.5) is None


@pytest.mark.parametrize("h,txt", [(0.05, "unos 10 min"), (0.25, "unos 15 min"), (0.5, "unos 30 min"), (0.99, "1 h"),
                                   (1.2, "1 h"), (3.4, "unas 3 h"), (19, "unas 19 h"), (24, "1 día"), (50, "2 días")])
def test_capacidades_horas_txt(h, txt):
    assert db._horas_txt(h) == txt


# ---------------------------------------------------------------- reglas de la bandeja
def test_capacidades_reglas_cobros_son_encargo():
    assert "cómo se procede con cobros, planes, suscripciones o" in db.REGLAS
    assert "«en reposo»" in db.REGLAS
    assert 'explicar cómo funcionan es "encargo"' in db.REGLAS
    assert 'explicar cómo funcionan o qué opciones hay es\n  "encargo"; buscar y mandar la factura' in db.REGLAS_GRUPOS


def test_capacidades_reglas_grupos_sin_encargo(monkeypatch):
    monkeypatch.setattr(db, "wg_encargos_off", lambda: True)
    monkeypatch.setattr(db, "wg_facturas_off", lambda: False)
    r = db.reglas_grupos()
    assert "qué opciones hay es" not in r and '"pasar_a_juan"' in r


# ---------------------------------------------------------------- bd-ro.py
class _BaseFalsa:
    def __init__(self, filas, vistas):
        self.filas, self.vistas = filas, vistas

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def q(self, sql):
        sqlro.validar(sql)
        self.vistas.append(sql)
        return self.filas


@pytest.fixture
def bd(tmp_path, monkeypatch):
    monkeypatch.setattr(bdro, "LOG", tmp_path / "bd-ro.log")
    monkeypatch.setattr(bdro, "CUENTA", tmp_path / "bd-ro-dia.json")
    vistas = []

    def con(filas):
        return lambda base, ms: _BaseFalsa(filas, vistas)
    return con, vistas, tmp_path


def test_capacidades_bdro_consulta(bd):
    con, vistas, tmp = bd
    r = bdro.consultar("accounts", "SELECT id, payload FROM whatsapp_preverified_number_events WHERE number_id=43",
                       conectar=con([{"id": i, "payload": "x" * 3000} for i in range(5)]), maximo=3)
    assert r["n"] == 5 and r["truncado"] and len(r["filas"]) == 3
    assert r["filas"][0]["payload"].startswith("x" * 2000) and "…(+1000)" in r["filas"][0]["payload"]
    log = (tmp / "bd-ro.log").read_text()
    assert "accounts" in log and "5 filas" in log


@pytest.mark.parametrize("sql", [
    "UPDATE users SET name='x' WHERE id=1", "SELECT phone FROM users WHERE id=1", "SELECT text FROM messages WHERE id=1",
    "SELECT email FROM users WHERE id=1", "SELECT 1; DROP TABLE users", "SELECT password FROM users",
    "SELECT api_token FROM users", "DELETE FROM users"])
def test_capacidades_bdro_rechaza(bd, sql):
    con, vistas, _ = bd
    with pytest.raises(sqlro.SoloLectura):
        bdro.consultar("accounts", sql, conectar=con([]))
    assert not vistas


def test_capacidades_bdro_correo_en_where_si(bd):
    con, vistas, _ = bd
    bdro.consultar("accounts", "SELECT id, payment_provider FROM users WHERE email = 'info@x.com'", conectar=con([{"id": 7}]))
    assert len(vistas) == 1


def test_capacidades_bdro_literales_fuera_del_log(bd):
    con, _, tmp = bd
    bdro.consultar("accounts", "SELECT id FROM users WHERE email = 'secreto@cliente.com'", conectar=con([]))
    assert "secreto@cliente.com" not in (tmp / "bd-ro.log").read_text()


def test_capacidades_bdro_tope_dia(bd, monkeypatch):
    con, _, _ = bd
    monkeypatch.setattr(bdro, "TOPE_DIA", 2)
    bdro.consultar("flows", "SELECT 1", conectar=con([]))
    bdro.consultar("flows", "SELECT 1", conectar=con([]))
    with pytest.raises(sqlro.SoloLectura):
        bdro.consultar("flows", "SELECT 1", conectar=con([]))


def test_capacidades_bdro_cli(bd, monkeypatch, capsys):
    con, vistas, _ = bd
    monkeypatch.setattr(bdro.sqlro, "Base", lambda base, tope_ms: _BaseFalsa([{"Tables_in_vapor": "users"}], vistas))
    assert bdro.main(["users", "tablas", "user"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["base"] == "accounts" and out["filas"] == ["users"] and "LIKE '%user%'" in vistas[-1]
    with pytest.raises(SystemExit):
        bdro.main(["accounts", "tablas", "x'; drop"])
    with pytest.raises(SystemExit):
        bdro.main(["nada", "SELECT 1"])
    assert "base desconocida" in capsys.readouterr().out


def test_capacidades_sqlro_flows_usa_dominios():
    assert sqlro.CLUSTER["flows"] == "flows" and sqlro.CLUSTER["groups"] == "groups"
    src = (AQUI / "sqlro.py").read_text()
    assert 'base in ("groups", "flows")' in src and "cfg.get('port')" in src


# ---------------------------------------------------------------- gdoc.py
LINK = "https://docs.google.com/document/d/AAAAAAAAAAAAAAAAAAAA01AAAAAAAAAAAAAAAAAAAAAA/edit?usp=drivesdk"


def _f(respuestas, vistas):
    def fetch(url):
        vistas.append(url)
        for clave, r in respuestas.items():
            if clave in url:
                return r
        return 403, "text/html", url, b"<html>no</html>"
    return fetch


def test_capacidades_gdoc_publico_md(tmp_path, monkeypatch):
    monkeypatch.setattr(gdoc, "SESION", tmp_path / "no-hay")
    v = []
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({"format=md": (200, "text/markdown; charset=utf-8", "u", b"# Agencias")}, v))
    assert r["estado"] == "ok" and r["formato"] == "md" and not r["con_sesion"]
    assert Path(r["archivo"]).read_text() == "# Agencias" and v[0].endswith("/export?format=md")


def test_capacidades_gdoc_con_sesion_hoja(tmp_path):
    v = []
    link = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit#gid=0"
    r = gdoc.bajar(link, tmp_path, fetch_publico=_f({}, v),
                   fetch_sesion=_f({"format=xlsx": (200, "application/vnd.ms", "u", b"PK\x03\x04datos")}, v))
    assert r["estado"] == "ok" and r["formato"] == "xlsx" and r["con_sesion"]


def test_capacidades_gdoc_sin_sesion_y_sin_acceso(tmp_path, monkeypatch):
    monkeypatch.setattr(gdoc, "SESION", tmp_path / "no-hay")
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({}, []))
    assert r["estado"] == "sin_sesion" and "cualquier persona con el enlace" in r["que_hacer"]
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({}, []), fetch_sesion=_f({}, []))
    assert r["estado"] == "sin_acceso" and "jerry@funnelchat.com" in r["que_hacer"]


def test_capacidades_gdoc_html_no_es_texto(tmp_path, monkeypatch):
    monkeypatch.setattr(gdoc, "SESION", tmp_path / "no-hay")
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({"export": (200, "text/html", "u", b"<html>login</html>")}, []))
    assert r["estado"] == "sin_sesion" and not list(tmp_path.glob("gdoc-*"))


def test_capacidades_gdoc_vencida_y_404(tmp_path):
    def vencida(url):
        raise gdoc.nd.SesionVencida("accounts.google.com")
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({}, []), fetch_sesion=vencida)
    assert r["estado"] == "sesion_vencida"
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({"/d/": (404, "text/html", "u", b"")}, []),
                   fetch_sesion=_f({"/d/": (404, "text/html", "u", b"")}, []))
    assert r["estado"] == "no_existe"
    # un 404 de la exportación (descarga desactivada para lectores) no corta: sigue con los demás formatos
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({}, []), fetch_sesion=_f({"export": (404, "text/html", "u", b"")}, []))
    assert r["estado"] == "sin_acceso"


MOBILEBASIC = ("<html><head><title>REQ</title><style>p{color:red}</style><script>var x=1</script></head><body>"
               "<div class='doc-content'><h1>Agencias v1</h1><p>Ver a todos mis clientes&nbsp;y entrar.</p>"
               "<ul><li>Logo</li><li>Clientes</li></ul><table><tr><td>Rol</td><td>Cliente</td></tr></table>"
               "</div></body></html>").encode()


def test_capacidades_gdoc_mobilebasic_si_la_descarga_esta_desactivada(tmp_path):
    v = []
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({}, v),
                   fetch_sesion=_f({"export": (404, "text/html", "u", b""),
                                    "mobilebasic": (200, "text/html; charset=utf-8", "u", MOBILEBASIC)}, v))
    assert r["estado"] == "ok" and r["formato"] == "txt" and r["con_sesion"]
    t = Path(r["archivo"]).read_text()
    assert "# Agencias v1" in t and "- Logo" in t and "Ver a todos mis clientes y entrar." in t and "| Rol" in t
    assert "color:red" not in t and "var x" not in t and "REQ" not in t
    assert any(u.endswith("/mobilebasic") for u in v)


def test_capacidades_gdoc_mobilebasic_vacio_no_cuenta(tmp_path, monkeypatch):
    monkeypatch.setattr(gdoc, "SESION", tmp_path / "no-hay")
    r = gdoc.bajar(LINK, tmp_path, fetch_publico=_f({"mobilebasic": (200, "text/html", "u", b"<html><body> </body></html>")}, []))
    assert r["estado"] == "sin_sesion" and not list(tmp_path.glob("gdoc-*"))


def test_capacidades_gdoc_no_soportado(tmp_path):
    assert gdoc.bajar("https://drive.google.com/file/d/abc/view", tmp_path)["estado"] == "no_soportado"
    assert gdoc.bajar("https://evil.example/docs.google.com/document/d/x", tmp_path)["estado"] == "no_soportado"


# ---------------------------------------------------------------- reglas del encargo
def test_capacidades_reglas_encargo():
    r = enc.REGLAS
    assert "~/pipeline/bd-ro.py" in r and "Es la ÚNICA vía a las bases" in r and "FUNNELCHAT_BASTION_PEM_B64" in r
    assert "nada de cat, head, grep ni sed sobre esos archivos" in r
    assert "~/pipeline/gdoc.py <link>" in r and "jerry@funnelchat.com" in r
    assert ".html, .md, .txt, .csv" in r and "nunca lo abras en un navegador" in r
    assert "Artifacts de Claude" in r and "Descargar" in r
