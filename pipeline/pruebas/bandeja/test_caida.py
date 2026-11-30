"""28-nov (Juan: «cuando Francisco ayer preguntó si FunnelChat estaba caído no debería haber contestado que se demoraba 11
horas; en caso de sospecha de caída debe ser la prioridad máxima y validar que todo esté bien en la plataforma»).

El 28-nov 00:31 UTC Francisco escribió en ERRORES «@Jerry se cayó la plataforma?» con una captura de ERR_NAME_NOT_RESOLVED;
el clasificador lo tomó como reporte_nuevo (issue + «te aviso cuando esté en producción, unas 12 h»). Ahora una sospecha de
caída (el clasificador la marca con "caida": true o la delata el texto) no abre issue ni da plazos: salud-plataforma.py
revisa todo en el acto, el acuse dice lo que encontró, un encargo con la prioridad más alta sigue y contesta en el grupo, y
si algo falla Juan lo sabe en el momento. Sin red: los fixtures de los grupos y la revisión falsa.

    ~/pipeline/pruebas/correr.sh <dm_bandeja.py> test_caida.py -- test_caida.py
"""
import time

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, leer, C_JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, J_ANONIMO, REPORTE, _ciclo, _est, _enviados_grupo  # noqa: F401 (g es un fixture)
from test_wa_grupos_encargo import c, CRIS_LID, ENCARGO  # noqa: F401 (c es un fixture)
from test_encargos_dm import enc, _opt  # noqa: F401 (enc es un fixture)
from test_revision_encargos import en  # noqa: F401

BIEN = {"ok": True, "sin_red": False, "at": 1795825950, "seg": 0.9, "otras_alarmas": [], "caidas_vigia": [], "deploys": [],
        "resumen": "las 20 partes de la plataforma responden bien (chat web, panel…) y los 20 dominios resuelven en 3 DNS"}
MAL = {**BIEN, "ok": False, "resumen": "no responde bien: chat web (HTTP 502); panel de conversaciones (HTTP 502)",
       "fallas": [{"parte": "chat", "legible": "chat web", "motivo": "HTTP 502"}]}
CAIDA = {"accion": "encargo", "caida": True, "titulo": "Posible caída: chat web", "texto": "",
         "encargo": "Francisco pregunta si se cayó la plataforma; la captura muestra ERR_NAME_NOT_RESOLVED en difusiones.",
         "fuentes": [], "motivo": "pregunta si está caída"}


@pytest.fixture(autouse=True)
def _juan_por_discord(monkeypatch):
    monkeypatch.setattr(db, "juan_por_discord", lambda: True)


@pytest.fixture
def salud(monkeypatch):
    """La revisión en el acto, falsa: salud.r es lo que devuelve; salud.hosts, con qué dominios se llamó."""
    class S:
        r = BIEN
        hosts = []
    s = S()

    def revisar(hosts=()):
        s.hosts.append(list(hosts))
        return s.r
    monkeypatch.setattr(db, "revisar_plataforma", revisar)
    return s


def test_caida_la_pregunta_de_francisco_ya_no_es_un_reporte(c, salud):
    """Mismo caso del 28-nov: el modelo dice reporte_nuevo, el texto delata la caída. Sin issue, sin plazo, con revisión."""
    m = c.msg(J_ANONIMO, "@Jerry se cayó la plataforma? conversations.funnelchat.app/broadcasts no abre", chat=GT,
              nombre="Francisco", hace_s=400)
    c.mod.defecto = {**REPORTE, "titulo": "Chat web no carga: ERR_NAME_NOT_RESOLVED"}
    _ciclo()
    assert not c.gh.creadas()                                           # nada de issue
    assert salud.hosts == [["conversations.funnelchat.app"]]
    [a] = c.enc()
    assert "--prioridad" in a and "--soporte-alto" in a and _opt(a, "--para") == f"wa:{GT}" and _opt(a, "--cita") == m["MsgID"]
    t = _opt(a, "--texto")
    assert "POSIBLE CAÍDA, PRIORIDAD MÁXIMA" in t and "salud-plataforma.py" in t and "(ok)" in t
    [env] = _enviados_grupo(c)
    assert env["cita"] == m["MsgID"] and env["texto"].startswith("👀 Revisé ahora") and "la plataforma no está caída" in env["texto"]
    assert "Estimado" not in env["texto"] and "producción" not in env["texto"]
    assert not c.e.posts(C_JUAN)                                        # todo bien: a Juan no le llega nada
    caso = next(iter(_est(c)["casos"].values()))
    assert caso["dec"]["caida"] is True and caso["dec"]["por"] == "texto" and caso["pasos"] == ["encargo", "aviso"]


def test_caida_marcada_por_el_modelo_y_algo_falla_juan_lo_sabe_ya(c, salud):
    salud.r = MAL
    c.msg(CRIS_LID, "Jerry, ¿está caído el chat? no me abre", chat=GT, nombre="Cristian Ruiz", hace_s=400)
    c.mod.defecto = CAIDA
    _ciclo()
    [env] = _enviados_grupo(c)
    assert env["texto"].startswith("🔴 Revisé ahora") and "sí hay un problema" in env["texto"] and "HTTP 502" in env["texto"]
    assert "Posible caída" in str(c.e.posts(C_JUAN)) and "HTTP 502" in str(c.e.posts(C_JUAN))
    caso = next(iter(_est(c)["casos"].values()))
    assert caso["dec"]["por"] == "modelo" and caso["dec"]["salud"]["ok"] is False
    [a] = c.enc()
    assert "(FALLA)" in _opt(a, "--texto")


def test_caida_sin_revision_igual_contesta_y_sigue(c, salud):
    salud.r = None
    c.msg(J_ANONIMO, "se cayó todo??", chat=GT, nombre="Francisco", hace_s=400)
    c.mod.defecto = CAIDA
    _ciclo()
    [env] = _enviados_grupo(c)
    assert env["texto"].startswith("👀 Lo reviso ya") and "prioridad máxima" in env["texto"]
    assert len(c.enc()) == 1 and not c.gh.creadas()


def test_caida_no_se_suma_a_otro_encargo_ni_cuenta_topes(c, salud, monkeypatch):
    monkeypatch.setattr(db, "_wg_encargo_en_curso", lambda *a, **k: {"id": "1128-000000-otro", "titulo": "Explicar otra cosa"})
    monkeypatch.setattr(db, "WG_ENCARGOS_DIA", 0)
    c.msg(CRIS_LID, "Jerry, ¿se cayó la plataforma?", chat=GT, nombre="Cristian Ruiz", hace_s=400)
    c.mod.defecto = CAIDA
    _ciclo()
    assert len(c.enc()) == 1 and "Lo sumo" not in _enviados_grupo(c)[0]["texto"]


@pytest.mark.parametrize("texto", ["@Jerry se cayó la plataforma?", "¿está caído?", "se nos cayó funnelchat",
                                   "no me carga la plataforma", "This site can't be reached ERR_NAME_NOT_RESOLVED",
                                   "502 Bad Gateway en el panel", "nada funciona desde hace 5 min", "Chicos, ¿está caído?",
                                   "Jerry ¿se cayó o es mi internet?", "Oigan, ¿a alguien más le pasa que está caído?"])
def test_caida_texto_si(texto):
    assert db._wg_parece_caida({"msgs": [{"texto": texto}]})


@pytest.mark.parametrize("texto", ["se cayó el número del cliente y no reconecta", "la línea de Pedro está caída",
                                   "el botón de enviar no funciona en la campaña 14218", "el cliente dice que se le cayó el celular",
                                   "Nova sigue creando enlaces en vez de usar Whalink", "Se cayó el envío de plantillas",
                                   "Se cayó el envío de plantillas, no sale nada", "se cayó el webhook de hotmart", ""])
def test_caida_texto_no(texto):
    assert not db._wg_parece_caida({"msgs": [{"texto": texto}]})


def test_caida_validar():
    ent = {"autor": {"nombre": "Francisco", "en_personas": False}, "grupo": {"modo": "reportes"}, "te_nombran": False,
           "ficha": {"reportes_del_grupo": []}, "issues_recientes": []}
    assert db._wg_validar(CAIDA, ent, set()) == ""                     # ni ficha ni te_nombran: es una caída
    assert "la acción es" in db._wg_validar({**REPORTE, "caida": True}, ent, set())
    assert "«encargo»" in db._wg_validar({**CAIDA, "encargo": ""}, ent, set())
    assert "true o false" in db._wg_validar({**CAIDA, "caida": "si"}, ent, set())
    sin = {**ent, "autor": {**ent["autor"], "solo_errores": True}}
    assert db._wg_validar(CAIDA, sin, set()) == ""


def test_caida_reglas_y_acuse():
    r = " ".join(db.REGLAS_GRUPOS.split())
    assert "POSIBLE CAÍDA, antes que todo" in r and '"caida": true' in r and '"caida": false}' in r
    assert db._caida_acuse(BIEN, "Francisco").startswith("👀 Revisé ahora, Francisco (19:32): la plataforma no está caída.")
    assert db._caida_acuse(MAL).startswith("🔴 Revisé ahora (19:32): sí hay un problema: no responde bien: chat web")
    assert db.prioridad_caso(None, {}, {"caida": True}) == (True, True)


def test_caida_de_noche_en_el_grupo_del_equipo_igual_se_contesta(monkeypatch):
    """Fuera de AVISOS_HORAS_UTC el grupo del equipo calla lo que no nombra a Jerry; una posible caída no."""
    import types
    monkeypatch.setattr(db, "AVISOS_HORAS_UTC", range(0))
    monkeypatch.setattr(db, "_wg_tope_equipo", lambda ctx, grupo: False)
    ctx, cfg = types.SimpleNamespace(seco=False), {"grupos": {"G": {"modo": "equipo"}}}
    caso = {"grupo": "G", "ts_ultimo": time.time() - 60, "nombra_jerry": False, "dec": {"accion": "encargo"}}
    assert db._wg_omitir_aviso(ctx, cfg, caso) == "fuera_de_hora"
    caso["dec"] = {"accion": "encargo", "caida": True}
    assert db._wg_omitir_aviso(ctx, cfg, caso) == ""
