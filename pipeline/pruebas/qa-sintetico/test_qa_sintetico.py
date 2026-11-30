"""Pruebas del corredor del QA sintético (~/pipeline/qa/qa-sintetico.py, 28-nov) sin navegador ni red: qa-prod.sh es falso
(escribe el resultado.json que se le pide), los avisos van a una lista y todo el estado vive en una carpeta temporal.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/qa-sintetico
(QA_SINTETICO=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline/qa)
"""
import importlib.util
import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("QA_SINTETICO") or next(
    (x for x in (AQUI / "qa-sintetico.py", Path.home() / "pipeline" / "qa" / "qa-sintetico.py") if x.exists()),
    AQUI / "qa-sintetico.py"))
T0 = 1795860000.0   # 28-11-2026 10:00 UTC

GUION = """// flujo: {f}
// nombre: Flujo {f}
// apps: {apps}
// url: https://x.funnelchat.app/{f}
// escribe: /v1/{f}
// crea: algo «QA Jerry sint {f}» que
//   se borra al final.
await paso("uno", async () => {{}});
"""


@pytest.fixture
def m(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("qa_sintetico_prueba", str(SCRIPT))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    st = tmp_path / "state"
    st.mkdir()
    g = tmp_path / "sintetico"
    g.mkdir()
    (g / "_comun.js").write_text("const QA_PREFIJO = 'QA Jerry sint';\n")
    for f, apps in (("login", "accounts"), ("chat", "conversations"), ("etiquetas", "conversations"),
                    ("whalinks", "conversations, whalinks"), ("nova", "nova")):
        (g / f"{f}.js").write_text(GUION.format(f=f, apps=apps))
    mod.GUIONES, mod.ST, mod.D = g, st, st / "qa-sintetico"
    mod.OFF, mod.STOP, mod.LOCK = st / "qa-sintetico-off", st / "stop-all", st / "qa-sintetico.lock"
    mod.LEDGER, mod.INCIDENTES = st / "deploy-ledger.jsonl", st / "incidentes.jsonl"
    mod.avisos = []

    def avisar(texto, imagen=None):
        mod.avisos.append((texto, imagen))
        return "falso"
    monkeypatch.setattr(mod, "avisar_juan", avisar)
    return mod


class FalsoQA:
    """qa-prod.sh falso: por flujo, una lista de lo que devuelve cada intento: "ok", "falla", "login", "nocorre" o
    ("falla", "texto que imprime")."""

    def __init__(self, plan):
        self.plan = {k: list(v) for k, v in plan.items()}
        self.llamadas = []

    def __call__(self, guion, salida, url):
        f = Path(url).name
        self.llamadas.append(f)
        g = Path(guion).read_text()
        assert "const QA_SELLO" in g and "QA_PREFIJO" in g and f"// flujo: {f}" in g   # sello + _comun + guion
        que = (self.plan.get(f) or ["ok"]).pop(0) if self.plan.get(f) else "ok"
        imprime = ""
        if isinstance(que, tuple):
            que, imprime = que
        salida = Path(salida)
        if que == "nocorre":
            return 2, "QA prod: otro QA ocupa la cuenta hace 15 min"
        if que == "login":
            (salida / "resultado.json").write_text(json.dumps({"pasos": [], "entorno": "no pude entrar con la cuenta de QA"}))
            return 3, ""
        pasos = [{"nombre": "uno", "ok": True, "captura": "paso-1.png"},
                 {"nombre": "dos", "ok": que == "ok", "captura": "paso-2.png", **({} if que == "ok" else {"error": "no apareció la fila"})},
                 {"nombre": "borra", "ok": True, "captura": "paso-3.png"}]
        for p in pasos:
            (salida / p["captura"]).write_bytes(b"png")
        (salida / "demo.mp4").write_bytes(b"mp4")
        (salida / "resultado.json").write_text(json.dumps({
            "pasos": pasos, "errores": ["503 https://conversations-api.funnelchat.app/api/v1/tags"] if que != "ok" else [],
            "escrituras": ["POST https://assistant.funnelchat.app/api/presencia", f"POST https://api.funnelchat.app/api/v1/{f}",
                           "POST https://conversations-api.funnelchat.app/api/v1/raro"]}))
        return (0 if que == "ok" else 1), imprime


def correr(m, monkeypatch, plan, argv, t=T0):
    falso = FalsoQA(plan)
    monkeypatch.setattr(m, "correr_qa_prod", falso)
    monkeypatch.setattr(m, "ahora", lambda: t)
    rc = m.main(argv)
    return rc, falso


def estado(m):
    return json.loads((m.D / "estado.json").read_text())


def incidentes(m):
    return [json.loads(l) for l in m.INCIDENTES.read_text().splitlines()] if m.INCIDENTES.exists() else []


# ---------------------------------------------------------------- guiones y elección

def test_cabecera_y_flujos(m):
    fl = m.flujos_disponibles()
    assert set(fl) == {"login", "chat", "etiquetas", "whalinks", "nova"}   # _comun.js no es un flujo
    w = fl["whalinks"]
    assert w["apps"] == ["conversations", "whalinks"] and w["url"].endswith("/whalinks")
    assert w["crea"] == "algo «QA Jerry sint whalinks» que se borra al final."
    assert w["escribe"] == ["/v1/whalinks"]


def test_elegir_por_app_orden_y_nombres_del_registro(m):
    fl = m.flujos_disponibles()
    assert m.elegir(fl, todos=True) == ["login", "chat", "etiquetas", "whalinks", "nova"]
    assert m.elegir(fl, app="Funnelchat:conversations") == ["chat", "etiquetas", "whalinks"]
    assert m.elegir(fl, app="whalinks") == ["whalinks"]
    assert m.elegir(fl, nombres=["nova", "login"]) == ["login", "nova"]
    with pytest.raises(SystemExit):
        m.elegir(fl, app="pay")
    with pytest.raises(SystemExit):
        m.elegir(fl, nombres=["nada"])


@pytest.mark.skipif(not shutil.which("node"), reason="sin node")
def test_seco_compila_y_no_corre(m, monkeypatch, capsys):
    rc, falso = correr(m, monkeypatch, {}, ["--todos", "--seco"])
    assert rc == 0 and falso.llamadas == []
    assert "en seco: 5 flujo(s), 0 con errores" in capsys.readouterr().out
    (m.GUIONES / "chat.js").write_text(GUION.format(f="chat", apps="conversations") + "await paso(\"roto\", async () => {\n")
    rc, _ = correr(m, monkeypatch, {}, ["--flujo", "chat", "--seco"])
    assert rc == 1 and "no compila" in capsys.readouterr().out
    assert not m.D.joinpath("estado.json").exists()


def test_interruptor_y_freno(m, monkeypatch):
    m.OFF.touch()
    rc, falso = correr(m, monkeypatch, {}, ["--todos"])
    assert rc == 0 and falso.llamadas == []
    rc, falso = correr(m, monkeypatch, {}, ["--todos", "--forzar"])
    assert falso.llamadas == ["login", "chat", "etiquetas", "whalinks", "nova"]
    m.OFF.unlink()
    m.STOP.touch()
    rc, falso = correr(m, monkeypatch, {}, ["--todos"])
    assert falso.llamadas == []


# ---------------------------------------------------------------- reintento y evidencia

def test_ok_al_primer_intento_no_deja_evidencia(m, monkeypatch):
    rc, falso = correr(m, monkeypatch, {}, ["--todos"])
    assert rc == 0 and falso.llamadas == ["login", "chat", "etiquetas", "whalinks", "nova"]
    e = estado(m)["flujos"]
    assert all(x["estado"] == "ok" and x["anduvo"] for x in e.values())
    assert not any(p.is_file() for p in (m.D / "corridas").rglob("*"))   # lo que pasó se borra
    u = json.loads((m.D / "ultima.json").read_text())
    assert u["cuenta"] == {"ok": 5} and u["evidencia"] is None
    assert len((m.D / "historial.jsonl").read_text().splitlines()) == 5
    assert m.avisos == [] and incidentes(m) == []


def test_falla_y_pasa_es_intermitente_y_guarda_solo_lo_que_fallo(m, monkeypatch):
    rc, falso = correr(m, monkeypatch, {"etiquetas": ["falla", "ok"]}, ["--flujo", "etiquetas"])
    assert rc == 0 and falso.llamadas == ["etiquetas", "etiquetas"]
    u = json.loads((m.D / "ultima.json").read_text())
    r = u["flujos"][0]
    assert r["estado"] == "intermitente" and r["intentos"] == 2 and r["paso"] == "dos"
    corr = next((m.D / "corridas").iterdir())
    i1, i2 = corr / "etiquetas" / "intento-1", corr / "etiquetas" / "intento-2"
    assert not i2.exists()                                          # el intento que pasó no deja nada
    assert sorted(p.name for p in i1.iterdir()) == ["demo.mp4", "guion.js", "paso-2.png", "resultado.json"]
    assert m.avisos == []


def test_reintento_que_tambien_falla(m, monkeypatch):
    rc, falso = correr(m, monkeypatch, {"chat": [("falla", "rechazo: POST conversations-api.funnelchat.app/api/v1/x → 422\n"),
                                                 "falla"]}, ["--flujo", "chat"])
    assert rc == 1 and falso.llamadas == ["chat", "chat"]
    r = json.loads((m.D / "ultima.json").read_text())["flujos"][0]
    assert r["estado"] == "falla" and r["fallas_al_final"] == 2 and r["paso"] == "dos"
    assert r["captura"].endswith("intento-2/paso-2.png") and Path(r["captura"]).exists()
    assert r["errores_5xx"] == ["503 https://conversations-api.funnelchat.app/api/v1/tags"]
    assert r["raras"] == ["POST https://conversations-api.funnelchat.app/api/v1/raro"]   # presencia y /v1/chat no cuentan
    # el rechazo del servidor del primer intento queda en su detalle
    hist = [json.loads(l) for l in (m.D / "historial.jsonl").read_text().splitlines()]
    assert hist[-1]["estado"] == "falla" and hist[-1]["a_mano"] is True


def test_rechazo_del_servidor_se_suma_al_error(m, tmp_path):
    fl = m.flujos_disponibles()
    falso = FalsoQA({"chat": [("falla", "x\nrechazo: POST conversations-api.funnelchat.app/api/v1/contacts-sync → 422\n")]})
    it = m.intento(fl["chat"], tmp_path / "i", "281040", "40", falso)
    assert it["veredicto"] == "falla" and "el servidor rechazó: POST conversations-api" in it["error"]


def test_no_corre_queda_sin_dato_y_no_cuenta(m, monkeypatch):
    correr(m, monkeypatch, {}, ["--flujo", "chat"])
    rc, falso = correr(m, monkeypatch, {"chat": ["nocorre", "nocorre"]}, ["--flujo", "chat"], T0 + 86400)
    e = estado(m)["flujos"]["chat"]
    assert e["estado"] == "ok" and e["fallas_seguidas"] == 0 and e["ultima"]["estado"] == "sin_dato"
    assert m.avisos == []


def test_login_caido_corta_el_resto_y_se_atribuye_al_login(m, monkeypatch):
    correr(m, monkeypatch, {}, ["--todos"])
    rc, falso = correr(m, monkeypatch, {"chat": ["login", "login"]}, ["--flujo", "chat,etiquetas"], T0 + 86400)
    assert falso.llamadas == ["chat", "chat"]                       # etiquetas no se corre: no hay sesión
    e = estado(m)["flujos"]
    assert e["login"]["estado"] == "falla" and e["login"]["avisado"]
    assert e["chat"]["estado"] == "ok" and e["chat"]["ultima"]["estado"] == "sin_dato"
    assert e["etiquetas"]["ultima"]["estado"] == "sin_dato"
    assert len(m.avisos) == 1 and "«Flujo login» dejó de andar" in m.avisos[0][0]
    assert "Entrar con la cuenta de QA" in m.avisos[0][0]
    inc = incidentes(m)
    assert len(inc) == 1 and inc[0]["flujo"] == "login" and inc[0]["repo"] == "accounts"


# ---------------------------------------------------------------- avisos

def test_cae_una_vez_con_captura_deploy_e_incidente(m, monkeypatch):
    m.LEDGER.write_text("\n".join(json.dumps(d) for d in [
        {"repo": "Funnelchat:conversations", "ambiente": "produccion", "conclusion": "success", "sha": "a" * 40,
         "fin": "2026-11-27T09:00:00Z", "run_id": 1, "workflow": "conversations · Deploy"},
        {"repo": "Funnelchat:conversations", "ambiente": "produccion", "conclusion": "success", "sha": "b" * 40,
         "fin": "2026-11-29T08:00:00Z", "run_id": 2, "workflow": "conversations · Deploy"},
        {"repo": "Funnelchat:conversations", "ambiente": "produccion", "conclusion": "failure", "sha": "c" * 40,
         "fin": "2026-11-29T09:00:00Z", "run_id": 3},
        {"repo": "Funnelchat:accounts", "ambiente": "produccion", "conclusion": "success", "sha": "d" * 40,
         "fin": "2026-11-29T09:30:00Z", "run_id": 4}]) + "\n")
    correr(m, monkeypatch, {}, ["--todos"])                                  # anduvo
    rc, _ = correr(m, monkeypatch, {"etiquetas": ["falla", "falla"]}, ["--todos"], T0 + 86400)
    assert rc == 0                                                          # --todos: el timer no queda caído
    assert len(m.avisos) == 1
    texto, imagen = m.avisos[0]
    assert "«Flujo etiquetas» dejó de andar" in texto and "Falló 2 veces seguidas" in texto and "«dos»" in texto
    assert "no apareció la fila" in texto and "bbbbbbbbb" in texto and "1 deploy(s) después del último OK" in texto
    assert imagen.endswith("intento-2/paso-2.png")
    inc = incidentes(m)
    assert len(inc) == 1
    i = inc[0]
    for k in ("ts", "fuente", "issue", "proyecto", "repo", "titulo", "eventos", "usuarios", "link", "razon"):
        assert k in i                                                       # las claves del Centinela
    assert i["fuente"] == "qa-sintetico" and i["estado"] == "falla" and i["repo"] == "conversations"
    assert i["deploy"]["sha"] == "b" * 9 and i["paso"] == "dos" and re.fullmatch(r"qa-sintetico-etiquetas-\d{8}-\d{4}", i["issue"])
    # sigue fallando: nada nuevo
    correr(m, monkeypatch, {"etiquetas": ["falla", "falla"]}, ["--todos"], T0 + 2 * 86400)
    assert len(m.avisos) == 1 and len(incidentes(m)) == 1
    # vuelve: una línea «normalizado» con el mismo issue y un aviso corto
    correr(m, monkeypatch, {}, ["--todos"], T0 + 3 * 86400)
    inc = incidentes(m)
    assert len(inc) == 2 and inc[1]["estado"] == "normalizado" and inc[1]["issue"] == i["issue"]
    assert len(m.avisos) == 2 and m.avisos[1][0].startswith("✅ QA sintético: volvió a andar «Flujo etiquetas»")
    assert m.avisos[1][1] is None
    e = estado(m)["flujos"]["etiquetas"]
    assert not e["avisado"] and e["fallas_seguidas"] == 0
    # y si vuelve a caer, avisa de nuevo (otro episodio, otro issue)
    correr(m, monkeypatch, {"etiquetas": ["falla", "falla"]}, ["--todos"], T0 + 4 * 86400)
    inc = incidentes(m)
    assert len(m.avisos) == 3 and len(inc) == 3 and inc[2]["issue"] != i["issue"]


def test_nunca_anduvo_no_avisa(m, monkeypatch, capsys):
    correr(m, monkeypatch, {"nova": ["falla", "falla"]}, ["--todos"])
    assert m.avisos == [] and incidentes(m) == []
    assert json.loads((m.D / "ultima.json").read_text())["nunca_anduvieron"] == ["nova"]
    assert "nunca anduvieron (revisar el guion): ['nova']" in capsys.readouterr().out


def test_intermitente_no_avisa_y_reinicia_la_cuenta(m, monkeypatch):
    correr(m, monkeypatch, {}, ["--todos"])
    for d in range(1, 4):
        correr(m, monkeypatch, {"chat": ["falla", "ok"]}, ["--todos"], T0 + d * 86400)
    e = estado(m)["flujos"]["chat"]
    assert m.avisos == [] and e["estado"] == "intermitente" and e["fallas_seguidas"] == 0 and e["intermitencias"] == 3


def test_dos_seguidas_entre_corridas(m):
    """Con un solo intento por corrida (fallas_al_final=1), avisa en la segunda corrida seguida que falla."""
    est = {"flujos": {}}
    ok = {"flujo": "chat", "nombre": "Chat", "apps": ["conversations"], "estado": "ok"}
    malo = {**ok, "estado": "falla", "fallas_al_final": 1, "paso": "dos", "error": "x"}
    assert m.procesar([ok], est, T0, "/c") == []
    assert m.procesar([malo], est, T0 + 10, "/c") == []
    assert m.procesar([{**malo, "estado": "sin_dato"}], est, T0 + 20, "/c") == []   # sin dato no corta ni suma
    assert m.procesar([malo], est, T0 + 30, "/c") == [("cae", "chat")]
    assert m.procesar([malo], est, T0 + 40, "/c") == []


def test_muchas_caidas_juntas_tres_con_imagen_y_un_resumen(m, monkeypatch):
    for f in ("a1", "a2", "a3", "a4", "a5"):
        (m.GUIONES / f"{f}.js").write_text(GUION.format(f=f, apps="conversations"))
    correr(m, monkeypatch, {}, ["--todos"])
    plan = {f: ["falla", "falla"] for f in ("a1", "a2", "a3", "a4", "a5")}
    correr(m, monkeypatch, plan, ["--todos"], T0 + 86400)
    assert len(m.avisos) == 4
    assert all(img for _, img in m.avisos[:3]) and m.avisos[3][1] is None
    assert "además dejaron de andar" in m.avisos[3][0] and "«Flujo a4»" in m.avisos[3][0] and "«Flujo a5»" in m.avisos[3][0]
    assert len(incidentes(m)) == 5


def test_sin_avisos_no_toca_el_estado_de_los_avisos(m, monkeypatch):
    correr(m, monkeypatch, {}, ["--todos"])
    correr(m, monkeypatch, {"chat": ["falla", "falla"]}, ["--flujo", "chat", "--sin-avisos"], T0 + 100)
    assert m.avisos == [] and incidentes(m) == []
    assert estado(m)["flujos"]["chat"]["estado"] == "ok"
    correr(m, monkeypatch, {"chat": ["falla", "falla"]}, ["--todos"], T0 + 200)   # la corrida real sí avisa
    assert len(m.avisos) == 1


def test_un_aviso_que_falla_no_rompe_la_corrida(m, monkeypatch):
    correr(m, monkeypatch, {}, ["--todos"])

    def roto(texto, imagen=None):
        raise RuntimeError("wacli caído")
    monkeypatch.setattr(m, "avisar_juan", roto)
    rc, _ = correr(m, monkeypatch, {"chat": ["falla", "falla"]}, ["--todos"], T0 + 100)
    assert rc == 0 and estado(m)["flujos"]["chat"]["avisado"] and len(incidentes(m)) == 1


# ---------------------------------------------------------------- limpieza

def test_limpia_corridas_viejas_e_historial(m, monkeypatch):
    viejo = m.D / "corridas" / "20261101-103000" / "chat" / "intento-1"
    nuevo = m.D / "corridas" / "20261127-103000" / "chat" / "intento-1"
    for c in (viejo, nuevo):
        c.mkdir(parents=True)
        (c / "paso-2.png").write_bytes(b"x")
    hace = time.time() - 20 * 86400
    os.utime(viejo.parent.parent, (hace, hace))
    (m.D / "historial.jsonl").write_text("".join(f'{{"n": {i}}}\n' for i in range(30)))
    m.limpiar_viejo(maximo=10)
    assert not viejo.parent.parent.exists() and nuevo.exists()
    lineas = (m.D / "historial.jsonl").read_text().splitlines()
    assert len(lineas) == 10 and lineas[-1] == '{"n": 29}'


def test_ultimo_deploy_por_app(m):
    m.LEDGER.write_text("\n".join(json.dumps(d) for d in [
        {"repo": "communities", "ambiente": "produccion", "conclusion": "success", "sha": "1" * 40, "fin": "2026-11-20T10:00:00Z", "run_id": 1},
        {"repo": "Funnelchat:communities", "ambiente": "produccion", "conclusion": "success", "sha": "2" * 40, "fin": "2026-11-28T16:04:59Z", "run_id": 2},
        {"repo": "Funnelchat:communities", "ambiente": "staging", "conclusion": "success", "sha": "3" * 40, "fin": "2026-11-28T17:00:00Z", "run_id": 3},
    ]) + "\nbasura\n")
    d = m.ultimo_deploy("Funnelchat:communities", desde=1795392000)   # 21-nov
    assert d["sha"] == "2" * 9 and d["run_id"] == 2 and d["desde_ultimo_ok"] == 1
    assert m.ultimo_deploy("stats") is None
