"""17-nov: Francisco preguntó por WhatsApp «¿Tienes un correo al cual pueda enviarte dudas?» y la bandeja no supo responder.
El correo de Jerry (jerry@funnelchat.com) es un dato fijo: el contestador lo dice con «responder» (DMs) o «pregunta»
(grupos), y nada del saneo lo rechaza ni lo cambia. Sin red: los fixtures de las pruebas de la bandeja y de los grupos.

    uv run -q --no-project --with pytest --with pyyaml python -m pytest -q test_bandeja_correo.py
"""
import json

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, _pendiente, _ficha_falsa, ANA, C_ANA  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w, _arrancar, _decision, J_ANA  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, _ciclo, _enviados_grupo, GT, LAURA_LID  # noqa: F401 (g es un fixture)

PREGUNTA = "¿Tienes un correo al cual pueda enviarte dudas?"
RESPUESTA = "¡Claro! " + db.DATO_CORREO


def _entrada(**persona):
    return {"persona": persona, "ficha": db._ficha_vacia(), "aclaraciones_pendientes": [], "encargos_en_curso": []}


def test_el_dato_esta_en_las_reglas_de_dms_y_de_grupos():
    assert db.CORREO_JERRY == "jerry@funnelchat.com"
    assert db.DATO_CORREO == ("El correo de Jerry es jerry@funnelchat.com: el equipo puede escribirle ahí dudas o pedidos y "
                              "Jerry contesta por correo.")
    assert db.DATO_CORREO in db.REGLAS and "13. Datos fijos de Jerry" in db.REGLAS
    assert 'la acción es "responder" con ese dato' in db.REGLAS and "(y los datos fijos de la regla 13)" in db.REGLAS
    assert db.DATO_CORREO in db.REGLAS_GRUPOS and "También es \"pregunta\" si alguien pregunta por el correo de Jerry" in db.REGLAS_GRUPOS
    assert "No inventes otras direcciones" in db.REGLAS_GRUPOS


def test_validar_acepta_el_correo_en_una_respuesta():
    d = {"accion": "responder", "texto": RESPUESTA, "fuentes": []}
    assert db.validar(d, _entrada(nombre="Francisco"), set()) == ""
    assert db.validar(d, _entrada(sin_ficha=True), set()) == "", "es una duda general sobre cómo trabajar con Jerry"
    assert db.validar(d, _entrada(es_juan=True), set()) == ""


def test_francisco_por_whatsapp_recibe_la_direccion_tal_cual(w, monkeypatch):
    _arrancar(w.e)
    m = w.msg(J_ANA, PREGUNTA)
    db.leer_wa(ctx())
    k = f"wa:{J_ANA}"
    ms = leer(w.e, "dm-bandeja")["pendientes"][k]
    llamadas = []
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **kw: (llamadas.append(kw), json.dumps(
        {"accion": "responder", "texto": RESPUESTA, "fuentes": []}))[1])
    dec = db.contestar(ctx(), k, ms)
    assert dec["accion"] == "responder" and dec["texto"] == RESPUESTA
    assert not llamadas[0].get("reglas"), "los DMs van con REGLAS (que traen el dato)"
    _decision(w.e, k, [m], **dec)
    db.ejecutar(ctx())
    assert [x["texto"] for x in w.envios] == [RESPUESTA] and "jerry@funnelchat.com" in w.envios[0]["texto"]


def test_por_discord_tambien(e, monkeypatch):
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **kw: json.dumps({"accion": "responder", "texto": RESPUESTA,
                                                                         "fuentes": []}))
    _pendiente(e, texto=PREGUNTA)
    st = leer(e, "dm-bandeja")
    ms = st["pendientes"][ANA]
    dec = db.contestar(ctx(), ANA, ms)
    assert db.guardar_decision(ctx(), ANA, ms, dec)
    db.ejecutar(ctx())
    assert e.posts(C_ANA)[-1][1]["content"] == RESPUESTA


def test_grupos_el_saneo_no_rompe_la_direccion():
    assert db._wg_whatsapp(RESPUESTA, 600) == RESPUESTA
    assert db._wg_whatsapp("Escríbeme a JERRY@FUNNELCHAT.COM.", 300) == "Escríbeme a jerry@funnelchat.com."
    assert db._wg_whatsapp("y @juan o juan@funnelchat.com", 300) == "y juan o juanfunnelchat.com", "lo demás, como antes"
    assert "jerry@funnelchat.com" not in db._wg_whatsapp("a jerry@funnelchat.com.malo.com", 300)
    assert "jerry@funnelchat.com" not in db._wg_whatsapp("a xjerry@funnelchat.com", 300)
    d = {"accion": "pregunta", "texto": RESPUESTA, "fuentes": [], "motivo": ""}
    assert db._wg_validar(d, {"ficha": {}}, set()) == ""
    assert db._wg_normalizar(d, {"destinos": {}}, {})["texto"] == RESPUESTA


def test_grupos_pregunta_por_el_correo_se_contesta_en_el_grupo(g):
    g.msg(LAURA_LID, "Jerry, ¿a qué correo te mando las capturas?", chat=GT, nombre="Laura Alba", hace_s=400)
    g.mod.cola = [{"accion": "pregunta", "texto": RESPUESTA, "fuentes": []}]
    _ciclo()
    assert g.mod.llamadas[0][1].get("reglas") == db.REGLAS_GRUPOS
    assert [x["texto"] for x in _enviados_grupo(g)] == [RESPUESTA]


# ---------------------------------------------------------------- revisión R3: con correo-equipo-off no se promete el correo

def test_R3_con_correo_equipo_off_la_bandeja_no_promete_respuesta_por_correo(e, monkeypatch):
    (e.st / "correo-equipo-off").write_text("")      # el paso del equipo está apagado (instalación, vuelta atrás rápida)
    vistos = []
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **kw: (vistos.append(kw.get("reglas") or db.REGLAS), json.dumps(
        {"accion": "responder", "texto": "ok", "fuentes": []}))[1])
    _pendiente(e, texto=PREGUNTA)
    st = leer(e, "dm-bandeja")
    db.contestar(ctx(), ANA, st["pendientes"][ANA])
    assert vistos and "Jerry contesta por correo" not in vistos[0] and db.DATO_CORREO_OFF in vistos[0]
    assert db.DATO_CORREO_DESDE not in vistos[0] and "13. Datos fijos de Jerry" in vistos[0]
    (e.st / "correo-equipo-off").unlink()             # prendido: las reglas de siempre (sin «reglas», como antes)
    db.contestar(ctx(), ANA, st["pendientes"][ANA])
    assert vistos[1] is db.REGLAS


def test_R3_grupos_con_correo_equipo_off(g):
    (g.e.st / "correo-equipo-off").write_text("")
    g.msg(LAURA_LID, "Jerry, ¿a qué correo te mando las capturas?", chat=GT, nombre="Laura Alba", hace_s=400)
    g.mod.cola = [{"accion": "pregunta", "texto": db.DATO_CORREO_OFF, "fuentes": []}]
    _ciclo()
    reglas = g.mod.llamadas[0][1].get("reglas")
    assert db.DATO_CORREO not in reglas and db.DATO_CORREO_OFF in reglas and "jerry@funnelchat.com" not in reglas.split(
        "Dato fijo de Jerry")[1]
