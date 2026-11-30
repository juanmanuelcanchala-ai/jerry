"""26-nov (Juan, sobre Yas de marketing de Chile: «a ella déjale que reporte errores, pero si pide algo fuera de eso, dime a
mí»): la marca "solo_errores": true en la ficha de personas.json. Por su 1:1, el contestador suma la regla 17 y un «encargo»
suyo solo vale con "es_error": true (si no, «pasar_a_juan»); el ENCARGO.md le dice al trabajador que lo demás va a
«para_juan». En los grupos, de ella solo se anotan errores: nada de «encargo» ni «factura», y «reporte_nuevo» solo de tipo
bug. Sin la marca, todo sigue igual. Sin red: los fixtures de las pruebas de la bandeja y de los grupos.

    ~/pipeline/pruebas/correr.sh <dm_bandeja.py> test_solo_errores.py -- -k solo_errores
"""
import json

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, _ficha_falsa, MARTIN, JUAN, C_JUAN  # noqa: F401
from test_wa_bandeja import w, _arrancar, J_MARTIN_TEL, J_JUAN  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, REPORTE, _ciclo  # noqa: F401
from test_wa_grupos_encargo import ENCARGO  # noqa: F401

YAS = "wa-yas"
J_YAS = "56911112222@s.whatsapp.net"


@pytest.fixture(autouse=True)
def _juan_por_discord(monkeypatch):
    monkeypatch.setattr(db, "juan_por_discord", lambda: True)


def _alta(e, valor=True):
    pe = leer(e, "personas")
    pe[YAS] = {"nombre": "Yas", "github": [], "rol": "marketing", "whatsapp": ["+56 9 1111 2222"], "avisos": False,
               "solo_errores": valor}
    (e.st / "personas.json").write_text(json.dumps(pe))


def _contestar(w, monkeypatch, uid_wa, texto, resp):
    _arrancar(w.e)
    w.msg(uid_wa, texto, nombre="Yas")
    db.leer_wa(ctx())
    pend = leer(w.e, "dm-bandeja")["pendientes"]
    llamadas = []
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **k: (llamadas.append((p, k)), json.dumps(resp))[1])
    return db.contestar(ctx(), f"wa:{uid_wa}", pend[f"wa:{uid_wa}"]), llamadas


ERROR = {"accion": "encargo", "texto": "Listo, lo reviso y te cuento por acá.", "titulo": "No carga el tablero de stats",
         "encargo": "El tablero de estadísticas no carga desde esta mañana.", "fuentes": []}


def test_solo_errores_la_marca_sale_de_la_ficha_y_nunca_vale_para_juan(w):
    _alta(w.e)
    pe = leer(w.e, "personas")
    pe[MARTIN]["solo_errores"] = "true"   # un texto no vale: solo true
    pe[JUAN]["solo_errores"] = True        # Juan sigue con sus reglas
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    x = ctx()
    assert db.solo_errores_uid(x, YAS)
    assert not db.solo_errores_uid(x, MARTIN) and not db.solo_errores_uid(x, JUAN) and not db.solo_errores_uid(x, None)
    assert x.wa_identidad(J_YAS) == ("persona", YAS)
    assert db.ROLES["marketing"] == "Marketing"


def test_solo_errores_un_error_suyo_es_encargo_con_la_regla_17(w, monkeypatch):
    _alta(w.e)
    dec, llamadas = _contestar(w, monkeypatch, J_YAS, "Jerry, el tablero de estadísticas no carga desde esta mañana",
                               {**ERROR, "es_error": True})
    p, k = llamadas[-1]
    assert dec["accion"] == "encargo" and "es_juan" not in dec and "operador" not in dec
    assert k["reglas"].endswith(db.REGLAS_SOLO_ERRORES) and '"solo_errores": true' in p


def test_solo_errores_otro_pedido_sin_es_error_termina_en_pasar_a_juan(w, monkeypatch):
    _alta(w.e)
    dec, llamadas = _contestar(w, monkeypatch, J_YAS, "Jerry, ¿me sacas cuántos clientes nuevos hubo en Chile este mes?",
                               {**ERROR, "titulo": "Clientes nuevos en Chile", "encargo": "Cuántos clientes nuevos hubo."})
    assert len(llamadas) == 2   # la validación rechazó las dos respuestas
    assert dec["accion"] == "pasar_a_juan" and dec["por"] != "modelo"


def test_solo_errores_los_demas_siguen_con_las_reglas_de_siempre(w, monkeypatch):
    _alta(w.e)
    dec, llamadas = _contestar(w, monkeypatch, J_MARTIN_TEL, "¿Me haces un informe de los errores de esta semana?", ERROR)
    p, k = llamadas[-1]
    assert dec["accion"] == "encargo" and k["reglas"] is None and "solo_errores" not in p
    assert "solo_errores" not in db.REGLAS and "solo_errores" not in db.REGLAS_GRUPOS


def test_solo_errores_validar():
    ent = {"persona": {"nombre": "Yas", "solo_errores": True}, "ficha": db._ficha_vacia(), "aclaraciones_pendientes": []}
    assert "solo puede reportar errores" in db.validar(ERROR, ent, set())
    assert db.validar({**ERROR, "es_error": "true"}, ent, set()) != ""
    assert db.validar({**ERROR, "es_error": True}, ent, set()) == ""
    assert db.validar({"accion": "pasar_a_juan", "texto": "Listo, ya lo anoté.", "fuentes": []}, ent, set()) == ""
    assert db.validar({"accion": "responder", "texto": "¡Hola, Yas! ¿En qué te ayudo?", "fuentes": []}, ent, set()) == ""
    otro = {**ent, "persona": {"nombre": "Martín"}}
    assert db.validar(ERROR, otro, set()) == ""   # sin la marca, un encargo no necesita es_error
    r = " ".join(db.REGLAS_SOLO_ERRORES.split())
    for x in ('"es_error": true', '"pasar_a_juan"', "marketing, diseño o la landing", "Además pidió"):
        assert x in r, x


def test_solo_errores_el_encargo_le_dice_al_trabajador_que_lo_demas_va_a_para_juan(w):
    _alta(w.e)
    dec = {**ERROR, "texto_original": "el tablero no carga, y hazme una pieza para Instagram"}
    t = db._texto_encargo(ctx(), f"wa:{J_YAS}", dec)
    assert "Pedido de Yas (marketing) por WhatsApp" in t and "solo puede pedirle a Jerry que revise o arregle errores" in t
    assert "«para_juan»" in t and "no es del equipo técnico" in t
    assert "solo puede pedirle a Jerry" not in db._texto_encargo(ctx(), f"wa:{J_MARTIN_TEL}", dec)
    assert "solo puede pedirle a Jerry" not in db._texto_encargo(ctx(), f"wa:{J_JUAN}", {**dec, "es_juan": True})


def test_solo_errores_en_grupo_solo_reportes_de_errores():
    ent = {"autor": {"nombre": "Yas", "rol": "marketing", "en_personas": True, "solo_errores": True},
           "grupo": {"modo": "reportes"}, "te_nombran": True, "ficha": {"reportes_del_grupo": []}, "issues_recientes": []}
    assert db._wg_validar(REPORTE, ent, set()) == ""
    assert "solo con" in db._wg_validar({**REPORTE, "tipo": "mejora"}, ent, set())
    assert "nada de" in db._wg_validar(ENCARGO, ent, set())
    assert "nada de" in db._wg_validar({**ENCARGO, "accion": "factura"}, ent, set())
    assert db._wg_validar({"accion": "pasar_a_juan", "motivo": "pide una pieza"}, ent, set()) == ""
    sin = {**ent, "autor": {**ent["autor"], "solo_errores": False}}
    assert db._wg_validar({**REPORTE, "tipo": "mejora"}, sin, set()) == ""


def test_solo_errores_en_grupo_la_entrada_y_las_reglas_la_marcan(g):
    _alta(g.e)
    g.msg(J_YAS, "Jerry, en la app no se ven los mensajes de un contacto", chat=GT, nombre="Yas✨", hace_s=400)
    g.mod.defecto = {**REPORTE, "titulo": "No se ven los mensajes de un contacto"}
    _ciclo()
    assert g.mod.entrada()["autor"]["solo_errores"] is True and g.mod.entrada()["autor"]["rol"] == "marketing"
    assert g.mod.llamadas[0][1]["reglas"].endswith(db.REGLAS_GRUPOS_SOLO_ERRORES)


def test_solo_errores_en_grupo_sin_la_marca_las_reglas_de_siempre(g):
    _alta(g.e, valor=False)
    g.msg(J_YAS, "Jerry, en la app no se ven los mensajes de un contacto", chat=GT, nombre="Yas✨", hace_s=400)
    g.mod.defecto = {**REPORTE, "titulo": "No se ven los mensajes de un contacto"}
    _ciclo()
    assert "solo_errores" not in g.mod.entrada()["autor"]
    assert not g.mod.llamadas[0][1]["reglas"].endswith(db.REGLAS_GRUPOS_SOLO_ERRORES)
