"""Pruebas de grupo-ideas.py (26-nov): ideas de producto de los grupos de WhatsApp (Comité tech) al tablero de
requerimientos de la Torre, por la misma vía que las reuniones (reuniones/<id>/requerimientos.json)."""
import importlib.util
import json
import time
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
JID = "120363000000000305@g.us"


def _cargar(nombre, archivo):
    f = AQUI / archivo
    sp = importlib.util.spec_from_file_location(nombre, f)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


@pytest.fixture
def gi(tmp_path, monkeypatch):
    m = _cargar("grupo_ideas", "grupo-ideas.py")
    st = tmp_path / "state"
    st.mkdir()
    for k, v in {"STATE": st, "GRUPOS_F": st / "wa-grupos.json", "EST_F": st / "grupo-ideas.json",
                 "LOCK_F": st / "grupo-ideas.lock", "OFF_F": st / "grupo-ideas-off",
                 "TABLERO_F": st / "requerimientos-tablero.json", "REUNIONES": tmp_path / "reuniones"}.items():
        monkeypatch.setattr(m, k, v)
    monkeypatch.setattr(m, "SECO", False)
    monkeypatch.setattr(m, "contexto", lambda: {"roadmap": [], "issues": ["Funnelchat#1 algo"]})
    m.REUNIONES.mkdir()
    return m


def _msg(i, ts, texto="", medio="", nombre="Francisco Funnelchat"):
    return {"id": f"M{i}", "ts": ts, "nombre": nombre, "texto": texto, "medio": medio, "mime": "", "local": "",
            "archivo": "", "reenviado": False}


def _po_ok(llamadas):
    def po(prompt):
        llamadas.append(prompt)
        return {"titulo": "Plan gratis", "resumen": "Se habló del plan gratis.", "decisiones": [],
                "requerimientos": [
                    {"titulo": "Plan gratis con topes bajos", "problema": "x", "pedido_por": "Francisco", "prioridad": "Media",
                     "citas": ["[25-nov 06:42] probar"], "falta_definir": "topes", "estado": "pendiente", "evidencia": "",
                     "propuesta": "aclarar", "app": "accounts", "tipo": "feature"},
                    {"titulo": "Algo que ya existe", "problema": "y", "pedido_por": "Juan", "prioridad": "Baja", "citas": [],
                     "falta_definir": "", "estado": "resuelto", "evidencia": "apps/accounts/x.php", "propuesta": "anotar",
                     "app": "accounts", "tipo": "mejora"}]}
    return po


def test_grupos_solo_los_de_ideas(gi):
    gi.GRUPOS_F.write_text(json.dumps({"grupos": {
        JID: {"nombre": "Comité tech", "modo": "contexto", "ideas": True},
        "120363000000000306@g.us": {"nombre": "Equipo", "modo": "equipo"},
        "120363000000000001@g.us": {"nombre": "Apagado", "modo": "contexto", "ideas": True, "apagado": True},
        "120363000000000002@g.us": {"nombre": "Texto", "modo": "contexto", "ideas": "sí"},
        "5491111111111@s.whatsapp.net": {"nombre": "Un DM", "modo": "contexto", "ideas": True}}}))
    assert gi.grupos() == {JID: "Comité tech"}


def test_a_msg(gi):
    assert gi.a_msg({"MsgID": "A", "Timestamp": "2026-11-25T17:08:00Z", "ReactionEmoji": "👍", "Text": "x"}) is None
    assert gi.a_msg({"MsgID": "A", "Timestamp": "2026-11-25T17:08:00Z", "Revoked": True, "Text": "x"}) is None
    assert gi.a_msg({"MsgID": "A", "Timestamp": "2026-11-25T17:08:00Z", "Text": ""}) is None
    m = gi.a_msg({"MsgID": "A", "Timestamp": "2026-11-25T17:08:00Z", "MediaType": "image", "MediaCaption": "mira esto",
                  "SenderName": "Francisco Funnelchat"})
    assert m["texto"] == "mira esto" and m["medio"] == "image" and m["nombre"] == "Francisco Funnelchat"
    assert gi.a_msg({"MsgID": "B", "Timestamp": "2026-11-25T17:08:00Z", "Text": "hola", "FromMe": True})["nombre"] == "Jerry"


def test_hora_bogota(gi):
    assert gi.hora(gi.ts_de("2026-11-25T17:08:00Z")) == "25-nov 12:08"


def test_pasada_escribe_el_tramo_y_avanza(gi, monkeypatch):
    ahora = time.time()
    msgs = [_msg(1, ahora - 7200, "Sobre plan Gratis:"), _msg(2, ahora - 7100, "Probar topes muy bajos"),
            _msg(3, ahora - 3600, "Que Jerry lo revise!", nombre="Juan Cano")]
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: msgs)
    llamadas = []
    monkeypatch.setattr(gi, "po", _po_ok(llamadas))
    est = {}
    r = gi.pasada(JID, "Comité tech", est, ahora)
    assert "3 mensajes → 2 ideas (1 al tablero)" in r
    d = next(gi.REUNIONES.glob("*-wa-comite-tech"))
    f = json.loads((d / "fuente.json").read_text())
    assert f["fuente"] == "whatsapp" and f["titulo"] == "Comité tech (WhatsApp)" and f["grupo"] == JID
    assert f["mensajes"] == 3 and len(f["fecha"]) == 10
    x = json.loads((d / "requerimientos.json").read_text())
    assert len(x["requerimientos"]) == 2 and x["grupo"]["nombre"] == "Comité tech"
    assert "Que Jerry lo revise!" in (d / "conversacion.txt").read_text()
    assert len(llamadas) == 1 and "Probar topes muy bajos" in llamadas[0] and "(nada todavía)" in llamadas[0]
    assert "Funnelchat#1 algo" in llamadas[0]
    cur = est["grupos"][JID]
    assert cur["ts"] == msgs[-1]["ts"] and cur["ids"] == ["M3"] and cur["fallos"] == 0
    # la siguiente pasada no repite nada ni llama al PO
    assert gi.pasada(JID, "Comité tech", est, ahora + 60) == "nada nuevo"
    assert len(llamadas) == 1


def test_espera_que_se_calme_la_charla(gi, monkeypatch):
    ahora = time.time()
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: [_msg(1, ahora - 300, "idea a"), _msg(2, ahora - 60, "idea b")])
    monkeypatch.setattr(gi, "po", lambda p: pytest.fail("no debía llamar al PO"))
    est = {}
    assert "espero" in gi.pasada(JID, "Comité tech", est, ahora)
    assert not est["grupos"][JID].get("ts") and not list(gi.REUNIONES.iterdir())


def test_charla_larga_no_espera_para_siempre(gi, monkeypatch):
    ahora = time.time()
    msgs = [_msg(1, ahora - gi.ESPERA_MAX_S - 10, "idea vieja"), _msg(2, ahora - 30, "sigue la charla")]
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: msgs)
    monkeypatch.setattr(gi, "po", _po_ok([]))
    est = {}
    assert "2 mensajes" in gi.pasada(JID, "Comité tech", est, ahora)


def test_po_que_falla_reintenta_y_despues_salta(gi, monkeypatch):
    ahora = time.time()
    msgs = [_msg(1, ahora - 7200, "idea")]
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: msgs)
    monkeypatch.setattr(gi, "po", lambda p: None)
    est = {}
    for i in range(1, gi.FALLOS_MAX):
        assert "reintento" in gi.pasada(JID, "Comité tech", est, ahora + i)
        assert not est["grupos"][JID].get("ts") and est["grupos"][JID]["fallos"] == i
    assert "salto el tramo" in gi.pasada(JID, "Comité tech", est, ahora + 99)
    assert est["grupos"][JID]["ts"] == msgs[0]["ts"] and est["grupos"][JID]["fallos"] == 0
    assert not list(gi.REUNIONES.glob("*/requerimientos.json"))   # nada al tablero


def test_po_que_revienta_cuenta_como_falla(gi, monkeypatch):
    ahora = time.time()
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: [_msg(1, ahora - 7200, "idea")])

    def po(p):
        raise RuntimeError("analista: Claude sin cupo y Kiro sin créditos")
    monkeypatch.setattr(gi, "po", po)
    est = {}
    assert "sin cupo" in gi.pasada(JID, "Comité tech", est, ahora)
    assert est["grupos"][JID]["fallos"] == 1


def test_en_seco_no_escribe_ni_llama_al_po(gi, monkeypatch, capsys):
    ahora = time.time()
    monkeypatch.setattr(gi, "SECO", True)
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: [_msg(1, ahora - 7200, "idea", medio="audio")])
    monkeypatch.setattr(gi, "po", lambda p: pytest.fail("en seco no hay PO"))
    est = {}
    assert "en seco" in gi.pasada(JID, "Comité tech", est, ahora)
    assert not list(gi.REUNIONES.iterdir()) and not est["grupos"][JID].get("ts")
    assert "en seco no se baja" in capsys.readouterr().out


def test_no_repite_lo_del_tablero(gi, monkeypatch):
    gi.TABLERO_F.write_text(json.dumps({"version": 1, "items": {
        "a": {"titulo": "Plan gratis con topes bajos", "estado": "propuesto", "reunion": {"id": "1126-020000-wa-comite-tech"}},
        "b": {"titulo": "De una reunión", "estado": "aprobado", "reunion": {"id": "1125-daily"}}}}))
    ahora = time.time()
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: [_msg(1, ahora - 7200, "otra idea")])
    llamadas = []
    monkeypatch.setattr(gi, "po", _po_ok(llamadas))
    gi.pasada(JID, "Comité tech", {}, ahora)
    assert "- Plan gratis con topes bajos (propuesto)" in llamadas[0] and "De una reunión" not in llamadas[0]


def test_medio_con_transcripcion(gi, monkeypatch, tmp_path):
    vistos = {}

    def preparar(raiz, jid, msg, carpeta, clave, wacli, **kw):
        vistos.update(jid=jid, clave=clave, transcribir=kw.get("transcribir"))
        return {"id": msg["id"], "tipo": "una nota de voz", "ruta": "/x/a.ogg", "audio": "el plan gratis tiene que tener topes"}
    monkeypatch.setattr(gi, "_wa_medios", lambda: types.SimpleNamespace(clase=lambda m, t: "audio", preparar=preparar))
    d = gi.medio(JID, _msg(1, 1.0, medio="audio"), tmp_path)
    assert "se oye" in d and "topes" in d and "/x/a.ogg" in d
    assert vistos == {"jid": JID, "clave": JID, "transcribir": True}


def test_nunca_envia_por_whatsapp(gi):
    src = (AQUI / "grupo-ideas.py").read_text()
    for prohibido in ('"send"', "'send'", "messages edit", "wa_enviar", "alexa"):
        assert prohibido not in src


def test_requerimientos_lo_toma_como_whatsapp(gi, monkeypatch, tmp_path):
    """Integración: lo que deja grupo-ideas entra al tablero con fuente «whatsapp» y el origen dicho como grupo."""
    rq = _cargar("requerimientos_gi", "requerimientos.py")
    ahora = time.time()
    monkeypatch.setattr(gi, "mensajes", lambda jid, desde: [_msg(1, ahora - 7200, "idea")])
    monkeypatch.setattr(gi, "po", _po_ok([]))
    gi.pasada(JID, "Comité tech", {}, ahora)
    reg = {"version": 1, "items": {}}
    assert rq.ingerir(reg, int(ahora), base=gi.REUNIONES) == 1   # el «resuelto» no entra
    it = next(iter(reg["items"].values()))
    assert it["reunion"]["fuente"] == "whatsapp" and it["reunion"]["titulo"] == "Comité tech (WhatsApp)"
    assert it["estado"] == "propuesto" and it["app"] == "accounts"
    assert it["historial"][0]["detalle"].startswith("Salió del grupo «Comité tech (WhatsApp)» (")


def test_poda_los_medios_viejos(gi):
    import os
    viejo, nuevo, reunion = (gi.REUNIONES / "1101-000000-wa-comite-tech" / "medios", gi.REUNIONES / "1126-000000-wa-comite-tech" / "medios",
                             gi.REUNIONES / "1101-000000-daily" / "medios")
    for d in (viejo, nuevo, reunion):
        d.mkdir(parents=True)
        (d / "v.mp4").write_bytes(b"x")
    hace = time.time() - (gi.MEDIOS_DIAS + 1) * 86400
    for d in (viejo, reunion):
        os.utime(d, (hace, hace))
    assert gi.podar_medios(time.time()) == 1
    assert not viejo.exists() and (viejo.parent).exists() and nuevo.exists() and reunion.exists()
