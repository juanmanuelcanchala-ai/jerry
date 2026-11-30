"""Mensajes a Juan por WhatsApp (17-nov). Juan: «este tipo de cosas, haz que Jerry me escriba por WhatsApp mejor, ya no
Discord». Sin red: wacli falso y Discord falso de test_wa_bandeja.py (fixture `w`: Juan con WhatsApp 573009998877 y el
servicio wacli-jerry «corriendo»). Estas pruebas corren SIN el interruptor state/juan-por-discord (ver conftest.py).

    python3 -m pytest -q test_juan_wa.py
"""
import json, sys, time
from pathlib import Path
from urllib.parse import unquote

import pytest

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
import dm_bandeja as db  # noqa: E402
from test_dm_bandeja import e, ctx, leer, ANA, MARTIN, JUAN, C_JUAN, C_ANA  # noqa: E402,F401 (e es un fixture)
from test_dm_bandeja import _decision as _decision_dm  # noqa: E402
from test_wa_bandeja import (w, _arrancar, _bandeja, _aviso_juan, _reacciona,  # noqa: E402,F401 (w es un fixture)
                             J_JUAN, J_DESC, J_OTRO, UNO)
from test_wa_grupos import g  # noqa: E402,F401 (g es un fixture: los grupos, para lo que se le pasa a Juan desde ahí)

J_JUAN_LID = "100000000000203@lid"


@pytest.fixture(autouse=True)
def _juan_ya_escribio(request):
    """Juan le escribió alguna vez al WhatsApp de Jerry (hace un mes): su chat queda comprobado (_juan_chat_ok). Sin eso, a
    Juan se le escribe por Discord (ver test_chat_de_juan_sin_comprobar_va_por_discord)."""
    if "w" in request.fixturenames and "sin_chat_de_juan" not in request.keywords:
        request.getfixturevalue("w").msg(J_JUAN, "hola Jerry", hace_s=30 * 86400, nombre="Juan")


def _est(w, nombre="dm-bandeja"):
    f = w.e.st / f"{nombre}.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _jw(w):
    return _est(w).get("juan_wa") or {}


def _turno(w, libre=True):
    """El reloj compartido de los envíos de WhatsApp (wa-grupos-estado.json): libre (el último envío fue hace mucho) o
    recién usado (hay que esperar 90-130 s)."""
    est = _est(w, "wa-grupos-estado")
    est.update(ultimo_envio_at=0 if libre else int(time.time()), gap_s=120)
    (w.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))


def _a_juan(w):
    """Los WhatsApp que salieron al chat de Juan."""
    return [x for x in w.envios if x["to"] == J_JUAN]


def _reaccion(w, aviso_id, emoji, de=J_JUAN, chat=J_JUAN, hace_s=1, **kw):
    return w.msg(de, "", chat=chat, hace_s=hace_s, ReactionToID=aviso_id, ReactionEmoji=emoji, **kw)


def _numero(w, jid=J_DESC):
    return _est(w)["wa"]["numeros"][jid]


def _aviso_por_wa(w):
    """Un número desconocido escribe; en la misma pasada el aviso sale por WhatsApp. Devuelve el aviso (MsgID)."""
    _arrancar(w.e)
    w.msg(J_DESC, "Hola, ¿me ayudas con el piloto?", nombre="Pepe Pérez", hace_s=300)
    out = _bandeja()
    [env] = _a_juan(w)
    n = _numero(w)
    assert n["estado"] == "preguntado" and n["aviso"]["canal"] == f"wa:{J_JUAN}" and n["aviso"]["id"]
    assert "cola" not in n["aviso"] and not w.e.posts(C_JUAN)
    assert any("a Juan le escribo por WhatsApp (…8877)" in x for x in out)
    return n["aviso"]["id"], env, out


# ---------------------------------------------------------------- 1. formato de WhatsApp

def test_formato_de_discord_a_whatsapp():
    t = db._wa_formato("📨 **Ana** (po) <@1000000000000000304> me escribió:\n> mira <https://github.com/x/y/pull/1> y "
                       "~~esto~~ en <#1000000000000000310>\n" + db.AVISO_GATEWAY)
    assert t == ("📨 *Ana* (po) me escribió:\n> mira https://github.com/x/y/pull/1 y ~esto~ en\n" + db.AVISO_GATEWAY_WA)
    assert "<@" not in db._wa_formato("<@!123456789012345678> hola <@&987654321098765432>")
    assert db._wa_formato("<@123456789012345678> hola") == "hola"
    largo = db._wa_formato("x" * 5000)
    assert len(largo) == db.LIMITE_DM and largo.endswith("…")


def test_textos_del_aviso_de_numero_nuevo_por_whatsapp_y_por_discord(w):
    _arrancar(w.e)
    w.msg(J_DESC, "hola **soy** <@1> ✅ 1️⃣ https://malo.example", nombre="Pepe ✅")
    db.leer_wa(ctx())
    c = ctx()
    n = _numero(w)
    opciones = db._wa_opciones(c)
    wa = db._wa_formato(db._texto_numero_nuevo(c, J_DESC, n, opciones, wa=True))
    dc = db._texto_numero_nuevo(c, J_DESC, n, opciones)
    assert "reacciona a este mensaje con:" in wa and f"{db.WA_SI} = es del equipo" in wa and f"{UNO} Ana" in wa
    assert f"{db.WA_NO} = ignorarlo" in wa and "*+5491100000001*" in wa and "**" not in wa
    assert "Discord" not in wa and "gateway" not in wa and "Responder" not in wa
    assert "escríbele tú directamente" in wa and "cambia la reacción" in wa
    cita = [l for l in wa.splitlines() if l.startswith("> ")][0]   # lo del desconocido, saneado como en Discord
    assert "https" not in cita and "✅" not in cita and "1️⃣" not in cita and "**" not in cita
    assert "gateway de Hermes" in dc and "**+5491100000001**" in dc   # Discord: como antes


# ---------------------------------------------------------------- 2-3. el aviso sale por WhatsApp y decide la reacción

@pytest.mark.parametrize("emoji,estado,uid", [(db.WA_SI, "equipo", None), (UNO, "persona", ANA), (db.WA_NO, "ignorado", None),
                                              ("1⃣", "persona", ANA)])   # WhatsApp puede mandar la tecla sin el FE0F
def test_aviso_de_numero_nuevo_sale_por_whatsapp_y_la_reaccion_decide(w, emoji, estado, uid):
    aviso_id, env, out = _aviso_por_wa(w)
    assert "reacciona a este mensaje" in env["texto"] and "Discord" not in env["texto"] and env["cita"] is None
    assert not [p for m, p, _ in w.e.llamadas if "/reactions/" in p]   # nada de ✅/❌ puestos en Discord
    salida = "\n".join(out)   # #vigilante: ni el número ni el texto
    assert "5491100000001" not in salida and "573009998877" not in salida and "piloto" not in salida
    _reaccion(w, aviso_id, emoji)
    _bandeja()
    n = _numero(w)
    assert n["estado"] == estado and n.get("uid") == uid
    assert len(_a_juan(w)) == 1 and not w.e.posts(C_JUAN)   # la confirmación espera su turno (90-130 s)
    [conf] = _jw(w)["cola"]
    assert conf["texto_wa"].startswith("Listo:")
    _turno(w)
    db.juan_cola(ctx())
    assert _a_juan(w)[-1]["texto"].startswith("Listo:") and not _jw(w).get("cola")
    if estado == "ignorado":
        assert not _est(w).get("pendientes")
    else:   # lo que escribió pasa a contestarse
        assert [m["texto"] for m in _est(w)["pendientes"][f"wa:{J_DESC}"]] == ["Hola, ¿me ayudas con el piloto?"]


def test_vale_la_ultima_reaccion_y_juan_puede_corregir(w):
    aviso_id, _, _ = _aviso_por_wa(w)
    _reaccion(w, aviso_id, UNO, hace_s=30)
    _reaccion(w, aviso_id, db.WA_SI, hace_s=20)   # en WhatsApp, la nueva reemplaza a la anterior
    _bandeja()
    assert _numero(w)["estado"] == "equipo"
    _reaccion(w, aviso_id, db.WA_NO, hace_s=1)    # se arrepiente: ❌ corta el acceso
    _bandeja()
    assert _numero(w)["estado"] == "ignorado"


def test_reaccion_de_otra_persona_no_cuenta(w):
    aviso_id, _, _ = _aviso_por_wa(w)
    _reaccion(w, aviso_id, db.WA_SI, de=J_OTRO, nombre="Juan")                # otro JID con el nombre de perfil «Juan»
    _reaccion(w, aviso_id, db.WA_SI, de=J_DESC, chat=J_DESC, nombre="Juan")   # en otro chat
    _reaccion(w, aviso_id, db.WA_SI, de_mi=True)                              # la de Jerry
    _reaccion(w, "WA9999", db.WA_SI)                                          # de Juan, pero a otro mensaje
    _bandeja()
    _bandeja()
    assert _numero(w)["estado"] == "preguntado" and "pendientes" not in _est(w)


def test_reaccion_quitada_no_cuenta(w):
    aviso_id, _, _ = _aviso_por_wa(w)
    _reaccion(w, aviso_id, db.WA_SI, hace_s=20)
    _reaccion(w, aviso_id, "", hace_s=10)   # la quitó: WhatsApp manda la reacción con el emoji vacío
    _bandeja()
    assert _numero(w)["estado"] == "preguntado"
    _reaccion(w, aviso_id, db.WA_SI, hace_s=5)
    _bandeja()
    assert _numero(w)["estado"] == "equipo"
    _reaccion(w, aviso_id, "", hace_s=1)    # quitarla después de decidir no cambia nada (como en Discord)
    _bandeja()
    assert _numero(w)["estado"] == "equipo"
    _reaccion(w, aviso_id, "👍", hace_s=0)   # otro emoji tampoco
    _bandeja()
    assert _numero(w)["estado"] == "equipo"


def test_reaccion_guardada_en_el_chat_del_lid_de_juan(w):
    pe = leer(w.e, "personas")
    pe[JUAN]["whatsapp"] = ["573009998877", J_JUAN_LID]
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    aviso_id, _, _ = _aviso_por_wa(w)
    _reaccion(w, aviso_id, db.WA_NO, de=J_JUAN_LID, chat=J_JUAN_LID)   # wacli guardó la reacción por el LID
    _bandeja()
    assert _numero(w)["estado"] == "ignorado"


def test_un_aviso_que_espera_en_la_cola_no_tiene_reacciones(w):
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", hace_s=300)
    _bandeja()
    n = _numero(w)
    assert not _a_juan(w) and n["aviso"]["id"] is None and n["aviso"]["cola"] == _jw(w)["cola"][0]["clave"]
    assert db._wa_prioridad_revision(n, time.time()) is None
    _turno(w)
    _bandeja()
    n = _numero(w)
    [env] = _a_juan(w)
    assert n["aviso"]["id"] == w.msgs[-1]["MsgID"] and "cola" not in n["aviso"] and "reacciona a este mensaje" in env["texto"]


# ---------------------------------------------------------------- 4. la cola: espera, orden, lotes y reinicios

def test_la_cola_respeta_la_espera_y_junta_lo_de_una_pasada_en_orden(w):
    _turno(w, libre=False)
    c = ctx()
    for t in ("**uno**", "dos", "tres"):
        assert db.dm_juan(c, t)["cola"]
    db.juan_cola(c)
    assert not _a_juan(w) and [i["texto_wa"] for i in _jw(w)["cola"]] == ["*uno*", "dos", "tres"]
    _turno(w)
    db.juan_cola(ctx())   # otro proceso (la pasada siguiente): la cola está en el estado
    [env] = _a_juan(w)
    assert env["texto"] == "*uno*\n\ndos\n\ntres" and not _jw(w).get("cola") and not _jw(w).get("envio")
    est = _est(w, "wa-grupos-estado")
    assert time.time() - est["ultimo_envio_at"] < 5 and 90 <= est["gap_s"] <= 130   # el reloj compartido avanzó
    db.dm_juan(ctx(), "cuatro")
    db.juan_cola(ctx())
    assert len(_a_juan(w)) == 1   # espera los 90-130 s
    assert db._wg_espera_grupo(ctx())   # y un 1:1 o un grupo también esperan por el de Juan


def test_el_aviso_de_un_numero_va_solo_y_el_lote_tiene_tope(w, monkeypatch):
    monkeypatch.setattr(db, "JUAN_COLA_LOTE_N", 2)
    _turno(w, libre=False)
    c = ctx()
    db.dm_juan(c, "a")
    db.dm_juan(c, "b")
    db.dm_juan(c, "c")
    db.dm_juan(c, "aviso", aviso_de=J_DESC, clave="aviso-1")
    cola = _jw(w)["cola"]
    assert [i["clave"] for i in db._juan_lote(cola)] == [cola[0]["clave"], cola[1]["clave"]]
    assert db._juan_lote(cola[3:]) == [cola[3]]
    assert [i["clave"] for i in db._juan_lote(cola[2:])] == [cola[2]["clave"]]   # no se junta con el aviso


def test_misma_clave_no_se_encola_ni_se_manda_dos_veces(w):
    _turno(w, libre=False)
    a = db.dm_juan(ctx(), "caso 1", clave="dm:x:1")
    b = db.dm_juan(ctx(), "caso 1", clave="dm:x:1")
    assert a == b == {"canal": f"wa:{J_JUAN}", "id": None, "cola": "dm:x:1"} and len(_jw(w)["cola"]) == 1
    assert db._juan_ya_salio(ctx(), "dm:x:1", "caso 1", 0)
    _turno(w)
    db.juan_cola(ctx())
    mid = _jw(w)["hechos"]["dm:x:1"]["id"]
    assert mid and db.dm_juan(ctx(), "caso 1", clave="dm:x:1") == {"canal": f"wa:{J_JUAN}", "id": mid}
    assert not _jw(w).get("cola") and len(_a_juan(w)) == 1


@pytest.mark.parametrize("guarda_texto", [True, False])
def test_reinicio_despues_de_mandar_no_duplica(w, monkeypatch, guarda_texto):
    db.dm_juan(ctx(), "📨 algo para Juan")
    real = db.wa_enviar

    def muere(jid, texto, responde_a=None):   # el WhatsApp sale y el proceso muere antes de anotarlo
        real(jid, texto, responde_a)
        if not guarda_texto:   # wacli puede no guardar el texto de lo que manda el servicio (fix R6 de los grupos)
            w.msgs[-1]["Text"] = ""
        raise SystemExit("reinicio")
    monkeypatch.setattr(db, "wa_enviar", muere)
    with pytest.raises(SystemExit):
        db.juan_cola(ctx())
    jw = _jw(w)
    assert jw["envio"]["claves"] == [jw["cola"][0]["clave"]] and len(_a_juan(w)) == 1
    monkeypatch.setattr(db, "wa_enviar", real)
    _turno(w)
    db.juan_cola(ctx())
    assert len(_a_juan(w)) == 1 and not _jw(w).get("cola") and not _jw(w).get("envio")
    assert list(_jw(w)["hechos"].values())[0]["id"] == w.msgs[-1]["MsgID"]


def test_reinicio_antes_de_mandar_lo_manda_una_vez(w, monkeypatch):
    db.dm_juan(ctx(), "📨 otra cosa")

    def muere(jid, texto, responde_a=None):
        raise SystemExit("reinicio")
    real = db.wa_enviar
    monkeypatch.setattr(db, "wa_enviar", muere)
    with pytest.raises(SystemExit):
        db.juan_cola(ctx())
    assert _jw(w)["envio"] and not _a_juan(w)
    monkeypatch.setattr(db, "wa_enviar", real)
    db.juan_cola(ctx())
    assert not _a_juan(w)   # el intento cuenta para la espera: un envío cortado pudo haber salido
    _turno(w)
    db.juan_cola(ctx())
    db.juan_cola(ctx())
    assert [x["texto"] for x in _a_juan(w)] == ["📨 otra cosa"] and not _jw(w).get("cola")


def test_error_de_conexion_reintenta_y_despues_va_por_discord(w):
    db.dm_juan(ctx(), "📨 importante")
    w.falla_envio = (1, {"success": False, "error": "websocket not connected"}, "")
    for i in range(db.JUAN_WA_INTENTOS):
        _turno(w)
        out = []
        db.juan_cola(ctx(out))
        assert any("lo reintento en la próxima pasada" in x for x in out) and not w.e.posts(C_JUAN)
    assert _jw(w)["cola"][0]["intentos"] == db.JUAN_WA_INTENTOS
    out = []
    db.juan_cola(ctx(out))
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)] == ["📨 importante"] and not _jw(w).get("cola")
    assert any("no lo sacó en 3 intentos" in x for x in out)


def test_lo_que_lleva_una_hora_en_la_cola_va_por_discord(w):
    db.dm_juan(ctx(), "📨 viejo")
    jw = _est(w)
    jw["juan_wa"]["cola"][0]["at"] -= db.JUAN_COLA_MAX_S + 10
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(jw))
    _turno(w, libre=False)
    db.juan_cola(ctx())
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)] == ["📨 viejo"] and not _a_juan(w)


# ---------------------------------------------------------------- 5. vuelta a Discord

def test_whatsapp_caido_va_por_discord_en_orden_y_anota_la_razon(w):
    _turno(w, libre=False)
    db.dm_juan(ctx(), "primero")   # queda en la cola de WhatsApp
    w.svc.kill()
    w.svc.wait()   # el servicio wacli-jerry se cayó
    out = []
    m = db.dm_juan(ctx(out), "segundo **ya**")
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)] == ["primero", "segundo **ya**"] and m["channel_id"] == C_JUAN
    assert not _a_juan(w) and not _jw(w).get("cola")
    assert any("a Juan le escribo por Discord: el servicio de WhatsApp (wacli-jerry) no está corriendo" in x for x in out)
    assert _jw(w)["via"]["via"] == "discord" and "no está corriendo" in _jw(w)["via"]["razon"]


def test_interruptor_juan_por_discord_deja_todo_como_antes(w):
    (w.e.st / "juan-por-discord").touch()
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe")
    _bandeja()
    aviso = _aviso_juan(w.e)
    assert not w.envios and "gateway de Hermes" in aviso["content"] and _numero(w)["aviso"]["canal"] == C_JUAN
    puestas = {unquote(p.split("/reactions/")[1].split("/")[0]) for mt, p, _ in w.e.llamadas if mt == "PUT" and "/reactions/" in p}
    assert puestas == {db.WA_SI, db.WA_NO}
    _reacciona(w.e, aviso, db.WA_SI)
    _bandeja()
    assert _numero(w)["estado"] == "equipo" and "Listo:" in _aviso_juan(w.e)["content"] and not w.envios


def test_en_cola_con_whatsapp_apagado_el_aviso_pasa_a_discord_y_se_lee_de_ahi(w):
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    _bandeja()
    assert _numero(w)["aviso"]["cola"] and not _a_juan(w)
    (w.e.st / "wa-bandeja-off").touch()
    out = []
    db.juan_cola(ctx(out))
    aviso = _aviso_juan(w.e)
    n = _numero(w)
    assert n["aviso"]["canal"] == C_JUAN and n["aviso"]["id"] == aviso["id"] and "cola" not in n["aviso"]
    assert "Decide solo con una reacción en este mensaje" in aviso["content"]   # el texto de Discord, no el de WhatsApp
    assert any("le pasé a Juan por Discord 1 mensaje(s)" in x and "wa-bandeja-off" in x for x in out)
    (w.e.st / "wa-bandeja-off").unlink()
    _reacciona(w.e, aviso, UNO)
    _bandeja()
    assert _numero(w)["estado"] == "persona" and _numero(w)["uid"] == ANA


def test_rechazo_de_whatsapp_va_por_discord_y_espera_una_hora(w):
    db.dm_juan(ctx(), "📨 uno")
    w.falla_envio = (1, {"success": False, "error": "invalid recipient"}, "")
    out = []
    db.juan_cola(ctx(out))
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)] == ["📨 uno"] and not _jw(w).get("cola")
    assert any("a Juan le escribo por Discord: WhatsApp rechazó" in x for x in out)
    w.falla_envio = None
    _turno(w)
    db.dm_juan(ctx(), "📨 dos")   # durante la hora siguiente, directo por Discord
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)][-1] == "📨 dos" and not _a_juan(w)
    st = _est(w)
    st["juan_wa"]["falla"]["at"] -= db.JUAN_WA_PAUSA_S + 1
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    out = []
    db.dm_juan(ctx(out), "📨 tres")
    db.juan_cola(ctx(out))
    assert [x["texto"] for x in _a_juan(w)] == ["📨 tres"] and any("a Juan le escribo por WhatsApp" in x for x in out)


def test_juan_sin_whatsapp_o_en_conflicto_va_por_discord(w):
    pe = leer(w.e, "personas")
    pe[MARTIN]["whatsapp"] = ["573009998877"]   # el número de Juan también en Martín: no vale para nadie
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    db.dm_juan(ctx(), "hola")
    assert w.e.posts(C_JUAN) and not _jw(w).get("cola")
    pe[MARTIN]["whatsapp"], pe[JUAN]["whatsapp"] = [], []
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    assert db._juan_via(ctx())[0] == "discord"


# ---------------------------------------------------------------- 6. avisos viejos de Discord

def test_aviso_viejo_de_discord_se_sigue_leyendo_de_discord(w):
    (w.e.st / "juan-por-discord").touch()   # el aviso salió por Discord antes de este cambio
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    _bandeja()
    aviso = _aviso_juan(w.e)
    (w.e.st / "juan-por-discord").unlink()   # se instala el cambio
    _reaccion(w, aviso["id"], db.WA_NO)       # una reacción en WhatsApp con ese id no cuenta para un aviso de Discord
    _bandeja()
    assert _numero(w)["estado"] == "preguntado"
    _reacciona(w.e, aviso, db.WA_SI)
    _bandeja()
    n = _numero(w)
    assert n["estado"] == "equipo" and n["aviso"]["canal"] == C_JUAN
    [conf] = _a_juan(w)   # la confirmación ya sale por WhatsApp
    assert conf["texto"].startswith("Listo: anoté el WhatsApp") and len(w.e.posts(C_JUAN)) == 1


# ---------------------------------------------------------------- lo que se le pasa a Juan de un DM o de un grupo

def test_dm_de_discord_que_va_a_juan_le_llega_por_whatsapp_una_vez(w):
    m = w.e.msg(C_ANA, ANA, "me quejo de un compañero")
    _decision_dm(w.e, ANA, C_ANA, m, accion="pasar_a_juan", motivo="se queja de un compañero", por="modelo")
    out = []
    db.ejecutar(ctx(out))
    db.ejecutar(ctx(out))   # una segunda corrida no lo encola de nuevo
    assert sum("le pasé a Juan un DM de Ana (modelo)" in x for x in out) == 1
    assert not w.e.posts(C_JUAN) and len(_jw(w)["cola"]) == 1
    db.juan_cola(ctx())
    [env] = _a_juan(w)
    assert env["texto"].startswith("📨 *Ana* (po) me escribió por DM:") and "se queja de un compañero" in env["texto"]
    assert "Gracias por escribir" in w.e.posts(C_ANA)[-1][1]["content"]   # a Ana, por Discord como siempre


def test_dm_juan_en_seco_no_encola_ni_escribe(w):
    out = []
    c = db.Ctx(out, seco=True)
    assert db.dm_juan(c, "**hola**") == {}
    assert out == ["[seco] haría: WhatsApp a Juan (a su cola; sale en su turno): «*hola*»"]
    assert "juan_wa" not in _est(w) and not w.envios


def test_en_seco_muestra_por_donde_y_la_cola_sin_mandar_ni_escribir(w, monkeypatch, capsys):
    import fischer_discord as fd
    for n in ("api", "leer", "estado", "actualizar", "actualizar_spec", "post_file", "registrar_dm"):
        monkeypatch.setattr(fd, n, getattr(fd, n))   # modo_seco() los reemplaza: que vuelvan al terminar
    _turno(w, libre=False)
    db.dm_juan(ctx(), "📨 algo que quedó en la cola")
    w.msg(J_DESC, "hola, ¿quién eres?", hace_s=500, nombre="Pepe")
    antes = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in w.e.st.iterdir()}
    monkeypatch.setattr(sys, "argv", ["dm_bandeja.py", "--en-seco", "--sin-modelo", "--rever", "3"])
    db.main()
    salida = capsys.readouterr().out
    assert {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in w.e.st.iterdir()} == antes
    assert not w.envios and not w.escrituras_sin_permiso and all(not esc for _, esc in w.llamadas)
    assert "[seco] mensajes a Juan: por WhatsApp (…8877); en la cola de WhatsApp: 1" in salida
    assert "[seco] haría: WhatsApp a Juan (a su cola; sale en su turno): «📱 Me escribió a mi WhatsApp" in salida
    assert "[seco] haría: WhatsApp a Juan con 1 de los 1 mensaje(s) de su cola, si es su turno: «📨 algo" in salida
    assert "Escrituras de archivos de este proceso: ninguna" in salida


# ---------------------------------------------------------------- revisión (17-nov): hallazgos de los revisores

def _corte_tras_mandar(w, monkeypatch, sin_texto=False):
    """El WhatsApp a Juan sale y el proceso muere antes de anotarlo (queda juan_wa.envio)."""
    real = db.wa_enviar

    def muere(jid, texto, responde_a=None):
        real(jid, texto, responde_a)
        if sin_texto:
            w.msgs[-1]["Text"] = ""
        raise SystemExit("reinicio")
    monkeypatch.setattr(db, "wa_enviar", muere)
    with pytest.raises(SystemExit):
        db.juan_cola(ctx())
    monkeypatch.setattr(db, "wa_enviar", real)


def _chat_ilegible(monkeypatch):
    """wacli no puede leer el almacén (base bloqueada o rota); lo demás funciona."""
    real = db._wa_lista

    def lista(args, *a, **k):
        if args[:2] == ["messages", "list"]:
            raise RuntimeError("wacli messages: rc=1 database is locked")
        return real(args, *a, **k)
    monkeypatch.setattr(db, "_wa_lista", lista)
    return real


def _envejecer(w, clave_jw, campo, s):
    """Atrasa `s` segundos un campo de la cola (todos los mensajes) o del envío a medias de juan_wa."""
    st = _est(w)
    x = st["juan_wa"][clave_jw]
    for i in (x if isinstance(x, list) else [x]):
        i[campo] -= s
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))


def test_envio_a_medias_con_chat_ilegible_no_traba_la_cola(w, monkeypatch):
    """H1 y H13: con un envío a medias que no se puede comprobar, lo demás que lleva 1 h sale por Discord; el de a medias
    espera JUAN_DUDA_S y sale por Discord avisando que puede estar repetido. La línea de la falla sale una vez por hora."""
    db.dm_juan(ctx(), "📨 primero")
    _corte_tras_mandar(w, monkeypatch)
    db.dm_juan(ctx(), "📨 segundo")
    _envejecer(w, "cola", "at", 3 * 3600)   # llevan 3 h en la cola
    real = _chat_ilegible(monkeypatch)
    out = []
    for _ in range(3):   # tres pasos «a Juan» seguidos (una pasada y media)
        _turno(w)
        db.juan_cola(ctx(out))
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)] == ["📨 segundo"] and len(_a_juan(w)) == 1   # el segundo, ya
    assert [i["texto"] for i in _jw(w)["cola"]] == ["📨 primero"] and _jw(w)["envio"]   # el primero no se repite todavía
    assert sum("no pude leer el chat de Juan" in x for x in out) == 1 and db._juan_via(ctx())[0] == "wa"
    _envejecer(w, "envio", "t0", db.JUAN_DUDA_S)
    out = []
    db.juan_cola(ctx(out))
    ultimo = w.e.posts(C_JUAN)[-1][1]["content"]
    assert ultimo == db.JUAN_NOTA_DUDOSO + "\n📨 primero" and not _jw(w).get("cola") and not _jw(w).get("envio")
    assert any("le pasé a Juan por Discord 1 mensaje(s)" in x and "no pude comprobar" in x for x in out)
    monkeypatch.setattr(db, "_wa_lista", real)
    _turno(w)
    db.juan_cola(ctx())
    assert len(w.e.posts(C_JUAN)) == 2 and len(_a_juan(w)) == 1   # nada más, por ningún lado


def test_la_linea_de_chat_ilegible_vuelve_a_salir_a_la_hora(w, monkeypatch):
    db.dm_juan(ctx(), "📨 algo")
    _corte_tras_mandar(w, monkeypatch)
    _chat_ilegible(monkeypatch)
    out = []
    db.juan_cola(ctx(out))
    db.juan_cola(ctx(out))
    assert sum("no pude leer el chat de Juan" in x for x in out) == 1
    st = _est(w)
    st["juan_wa"]["lectura_aviso_at"] -= db.JUAN_LECTURA_AVISO_S
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    db.juan_cola(ctx(out))
    assert sum("no pude leer el chat de Juan" in x for x in out) == 2


@pytest.mark.parametrize("como", ["interruptor", "wa-bandeja-off"])
def test_vuelta_a_discord_con_envio_a_medias_que_llego_no_lo_repite(w, monkeypatch, como):
    """H5/H6: al volver a Discord (interruptor o wa-bandeja-off) se mira el envío a medias, leyendo el almacén aunque
    WhatsApp esté apagado: si llegó, no se repite por Discord."""
    db.dm_juan(ctx(), "📨 algo")
    _corte_tras_mandar(w, monkeypatch)
    (w.e.st / ("juan-por-discord" if como == "interruptor" else "wa-bandeja-off")).touch()
    db.juan_cola(ctx())
    assert len(_a_juan(w)) == 1 and not w.e.posts(C_JUAN) and not _jw(w).get("cola") and not _jw(w).get("envio")
    assert list(_jw(w)["hechos"].values())[0]["via"] == "wa"


def test_vuelta_a_discord_con_envio_a_medias_sin_poder_leer_espera_y_avisa(w, monkeypatch):
    """H5/H12: sin poder leer el chat, el envío a medias no se repite por Discord enseguida; a los JUAN_DUDA_S sale con la
    nota de que puede estar repetido. Lo demás de la cola sale ya, en orden."""
    db.dm_juan(ctx(), "📨 algo")
    _corte_tras_mandar(w, monkeypatch)
    db.dm_juan(ctx(), "📨 otra cosa")
    (w.e.st / "juan-por-discord").touch()
    _chat_ilegible(monkeypatch)
    db.juan_cola(ctx())
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)] == ["📨 otra cosa"] and len(_a_juan(w)) == 1
    _envejecer(w, "envio", "t0", db.JUAN_DUDA_S)
    db.juan_cola(ctx())
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)][-1] == db.JUAN_NOTA_DUDOSO + "\n📨 algo"
    assert not _jw(w).get("cola") and not _jw(w).get("envio")


def test_sin_almacen_el_envio_a_medias_sale_por_discord_con_la_nota(w, monkeypatch):
    db.dm_juan(ctx(), "📨 algo")
    _corte_tras_mandar(w, monkeypatch)
    (w.store / "wacli.db").unlink()   # sin almacén no hay forma de comprobarlo: no se espera
    db.juan_cola(ctx())
    assert [p[1]["content"] for p in w.e.posts(C_JUAN)] == [db.JUAN_NOTA_DUDOSO + "\n📨 algo"]


def test_vaciado_a_discord_tras_un_timeout_no_repite_el_dm(w, monkeypatch):
    """H4 (como el fix F7): Discord crea el DM pero la respuesta se pierde; la pasada siguiente lo encuentra y no lo repite."""
    from test_dm_bandeja import canales, _falla_tras_crear
    canales(w.e)
    _turno(w, libre=False)
    m = w.e.msg(C_ANA, ANA, "me quejo de un compañero")
    _decision_dm(w.e, ANA, C_ANA, m, accion="pasar_a_juan", motivo="queja", por="modelo")
    db.ejecutar(ctx())
    assert len(_jw(w)["cola"]) == 1
    w.svc.kill()
    w.svc.wait()   # WhatsApp cae: la cola va a Discord
    _falla_tras_crear(w.e, monkeypatch, C_JUAN)
    out = []
    db.juan_cola(ctx(out))
    assert any("sigue en la cola" in x for x in out) and _jw(w)["cola"][0]["dc_intento_at"]
    db.juan_cola(ctx(out))
    assert len(w.e.posts(C_JUAN)) == 1 and not _jw(w).get("cola")
    assert list(_jw(w)["hechos"].values())[0]["via"] == "discord"


def test_aviso_omitido_devuelve_el_numero_a_por_avisar_y_se_vuelve_a_preguntar(w):
    """H3: el número se agrega a personas.json mientras su aviso espera turno (el aviso sale de la cola) y después se saca:
    vuelve a «por avisar» y se le pregunta de nuevo a Juan con otra clave."""
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    _bandeja()
    assert _numero(w)["aviso"]["cola"] == f"wa-aviso:{J_DESC}:1"
    pe = leer(w.e, "personas")
    pe[MARTIN]["whatsapp"] = pe[MARTIN]["whatsapp"] + [J_DESC]
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    _turno(w)
    db.juan_cola(ctx())
    n = _numero(w)
    assert not _a_juan(w) and not _jw(w).get("cola") and n["estado"] == "por_avisar" and "aviso" not in n
    assert _jw(w)["hechos"][f"wa-aviso:{J_DESC}:1"]["via"] == "omitido"
    pe[MARTIN]["whatsapp"] = pe[MARTIN]["whatsapp"][:-1]   # era otro número
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    _turno(w)
    _bandeja()
    n = _numero(w)
    [env] = _a_juan(w)
    assert n["estado"] == "preguntado" and n["aviso"]["id"] == w.msgs[-1]["MsgID"] and n["avisos_n"] == 2
    assert "reacciona a este mensaje" in env["texto"]
    _reaccion(w, n["aviso"]["id"], UNO)
    _bandeja()
    assert _numero(w)["estado"] == "persona" and _numero(w)["uid"] == ANA


def test_aviso_en_cola_de_un_numero_que_ya_tiene_ficha_no_sale(w):
    """H6: el aviso que ya no hace falta (el número está en personas.json) no sale."""
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    _bandeja()
    pe = leer(w.e, "personas")
    pe[MARTIN]["whatsapp"] = pe[MARTIN]["whatsapp"] + [J_DESC]
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    _turno(w)
    _bandeja()
    assert not _a_juan(w) and not _jw(w).get("cola") and not w.e.posts(C_JUAN)


def _corte_entre_encolar_y_enlazar(w, monkeypatch):
    """wa_avisar_juan encola el aviso y el proceso muere antes de anotarlo en wa.numeros."""
    real = db.Store.mutar

    def mutar(self, fn):
        if self.nombre == "dm-bandeja" and fn.__name__ == "fn" and "wa_avisar_juan" in fn.__qualname__:
            raise SystemExit("reinicio")
        return real(self, fn)
    monkeypatch.setattr(db.Store, "mutar", mutar)
    with pytest.raises(SystemExit):
        db.wa_avisar_juan(ctx())
    monkeypatch.setattr(db.Store, "mutar", real)
    assert _jw(w)["cola"][0]["aviso_de"] == J_DESC and _numero(w)["estado"] == "por_avisar"


def test_corte_entre_encolar_y_enlazar_el_aviso_sale_una_vez_y_decide(w, monkeypatch):
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    db.leer_wa(ctx())
    _corte_entre_encolar_y_enlazar(w, monkeypatch)
    _turno(w)
    _bandeja()   # la pasada siguiente: wa_avisar_juan lo enlaza con la misma clave y sale una sola vez
    n = _numero(w)
    assert len(_a_juan(w)) == 1 and n["estado"] == "preguntado" and n["aviso"]["id"] == w.msgs[-1]["MsgID"]
    _reaccion(w, n["aviso"]["id"], db.WA_SI)
    _bandeja()
    assert _numero(w)["estado"] == "equipo"


def test_corte_entre_encolar_y_enlazar_y_sin_turno_de_avisos_se_enlaza_al_salir(w, monkeypatch):
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    db.leer_wa(ctx())
    _corte_entre_encolar_y_enlazar(w, monkeypatch)
    monkeypatch.setattr(db, "WA_AVISOS_PASADA", 0)   # wa_avisar_juan no llega a tocarlo: sale igual y se enlaza al salir
    _turno(w)
    _bandeja()
    n = _numero(w)
    assert len(_a_juan(w)) == 1 and n["estado"] == "preguntado" and n["aviso"]["id"] == w.msgs[-1]["MsgID"]
    assert n["aviso"]["opciones"] == db._wa_opciones(ctx()) and n["avisos_n"] == 1
    _reaccion(w, n["aviso"]["id"], UNO)
    _bandeja()
    assert _numero(w)["estado"] == "persona"


def test_corte_entre_encolar_y_enlazar_y_vuelta_a_discord_el_aviso_se_lee_de_discord(w, monkeypatch):
    """H3 (caso a'): tras el corte, WhatsApp cae y otro mensaje a Juan vacía la cola por Discord antes de wa_avisar_juan."""
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    db.leer_wa(ctx())
    _corte_entre_encolar_y_enlazar(w, monkeypatch)
    w.svc.kill()
    w.svc.wait()
    db.dm_juan(ctx(), "confirmación cualquiera")
    db.wa_avisar_juan(ctx())
    n = _numero(w)
    posts = [b["content"] for _, b in w.e.posts(C_JUAN)]
    assert len(posts) == 2 and "Decide solo con una reacción" in posts[0] and posts[1] == "confirmación cualquiera"
    aviso = [m for m in w.e.canales[C_JUAN] if (m["author"] or {}).get("bot")][0]   # el aviso salió primero, en orden
    assert n["estado"] == "preguntado" and n["aviso"]["canal"] == C_JUAN and n["aviso"]["id"] == aviso["id"]
    _reacciona(w.e, aviso, db.WA_NO)
    db.wa_aprobaciones(ctx())
    assert _numero(w)["estado"] == "ignorado"


def test_clave_omitida_sin_enlazar_no_se_reusa(w, monkeypatch):
    """H3: tras el corte entre encolar y enlazar, el número pasa un rato a personas.json (su aviso se omite sin estar
    enlazado) y después se saca: el aviso nuevo usa otra clave (con la omitida, quedaría sin canal ni id)."""
    _turno(w, libre=False)
    _arrancar(w.e)
    w.msg(J_DESC, "hola", nombre="Pepe", hace_s=300)
    db.leer_wa(ctx())
    _corte_entre_encolar_y_enlazar(w, monkeypatch)
    pe = leer(w.e, "personas")
    pe[MARTIN]["whatsapp"] = pe[MARTIN]["whatsapp"] + [J_DESC]
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    db.juan_cola(ctx())
    assert _jw(w)["hechos"][f"wa-aviso:{J_DESC}:1"]["via"] == "omitido" and not _jw(w).get("cola")
    pe[MARTIN]["whatsapp"] = pe[MARTIN]["whatsapp"][:-1]
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    _turno(w)
    _bandeja()
    n = _numero(w)
    assert len(_a_juan(w)) == 1 and n["aviso"]["id"] == w.msgs[-1]["MsgID"] and n["avisos_n"] == 2


def _aprobado_por_grupo(w, monkeypatch):
    """Un número que escribió y todavía no tuvo aviso (tope de avisos) es miembro de un grupo del equipo: queda «equipo»."""
    monkeypatch.setattr(db, "_wa_miembros_grupos", lambda c: {J_DESC})
    monkeypatch.setattr(db, "WA_AVISOS_PASADA", 0)
    _arrancar(w.e)
    w.msg(J_DESC, "¿me pasas el link del tablero?", nombre="Pepe", hace_s=300)
    _bandeja()
    assert _numero(w)["estado"] == "por_avisar"
    _bandeja()
    assert _numero(w)["estado"] == "equipo"


def test_aprobado_por_estar_en_un_grupo_la_confirmacion_es_un_aviso_y_su_reaccion_decide(w, monkeypatch):
    """H2 (la captura de Juan): «¿Quién es? Reacciona en el aviso…» llegaba sin aviso; ahora la confirmación ES el aviso."""
    _turno(w, libre=False)
    _aprobado_por_grupo(w, monkeypatch)
    [conf] = _jw(w)["cola"]
    n = _numero(w)
    assert conf["aviso_de"] == J_DESC and n["aviso"]["cola"] == conf["clave"] == f"wa-aviso:{J_DESC}:1"
    t = conf["texto_wa"]
    assert t.startswith("Listo: anoté el WhatsApp *+5491100000001*") or t.startswith("Listo: anoté el WhatsApp +5491100000001")
    assert "reacciona a este mensaje con:" in t and f"{UNO} Ana" in t and f"{db.WA_NO} = cortarle el acceso" in t
    assert "Reacciona en el aviso" not in t and "Discord" not in t and "Ya le respondo lo que escribió (1 mensaje(s))" in t
    _turno(w)
    db.juan_cola(ctx())
    n = _numero(w)
    assert n["aviso"]["id"] == w.msgs[-1]["MsgID"] and n["estado"] == "equipo"
    _reaccion(w, n["aviso"]["id"], UNO)
    _bandeja()
    assert _numero(w)["estado"] == "persona" and _numero(w)["uid"] == ANA


def test_aprobado_por_estar_en_un_grupo_por_discord_tambien_es_un_aviso(w, monkeypatch):
    (w.e.st / "juan-por-discord").touch()
    _aprobado_por_grupo(w, monkeypatch)
    aviso = _aviso_juan(w.e)
    n = _numero(w)
    assert "Decide solo con una reacción en este mensaje" in aviso["content"] and n["aviso"]["id"] == aviso["id"]
    assert n["aviso"]["canal"] == C_JUAN and not w.envios
    _reacciona(w.e, aviso, db.WA_NO)
    _bandeja()
    assert _numero(w)["estado"] == "ignorado"


def test_con_aviso_la_confirmacion_de_equipo_no_manda_otro_aviso(w):
    aviso_id, _, _ = _aviso_por_wa(w)
    _reaccion(w, aviso_id, db.WA_SI)
    _bandeja()
    [conf] = _jw(w)["cola"]
    assert "aviso_de" not in conf and "Reacciona en el aviso" in conf["texto_wa"] and _numero(w)["aviso"]["id"] == aviso_id


def test_reaccion_de_juan_sin_sender_en_su_chat_cuenta_y_en_otro_chat_no(w):
    """H7: wacli puede dejar SenderJID vacío en un 1:1; en el chat de Juan, lo que no es de Jerry es de Juan."""
    aviso_id, _, _ = _aviso_por_wa(w)
    _reaccion(w, aviso_id, db.WA_NO, de=J_JUAN, chat=J_DESC, SenderJID="")   # sin remitente en otro chat: no
    _bandeja()
    assert _numero(w)["estado"] == "preguntado"
    _reaccion(w, aviso_id, db.WA_NO, de=J_JUAN, SenderJID="")
    _bandeja()
    assert _numero(w)["estado"] == "ignorado"


def test_si_falla_la_lectura_de_un_chat_de_juan_se_lee_el_otro(w, monkeypatch):
    pe = leer(w.e, "personas")
    pe[JUAN]["whatsapp"] = ["573009998877", J_JUAN_LID]
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    aviso_id, _, _ = _aviso_por_wa(w)
    _reaccion(w, aviso_id, db.WA_SI, de=J_JUAN_LID, chat=J_JUAN_LID)
    real = db._wa_lista

    def lista(args, *a, **k):
        if args[:3] == ["messages", "list", f"--chat={J_JUAN}"]:
            raise RuntimeError("wacli messages: rc=1 database is locked")
        return real(args, *a, **k)
    monkeypatch.setattr(db, "_wa_lista", lista)
    _bandeja()
    assert _numero(w)["estado"] == "equipo"


def test_links_sin_http_y_correos_del_desconocido_no_llegan_a_whatsapp(w):
    """H8: bit.ly/x, dominio.com/login o un correo los vuelve links WhatsApp (en Discord eran texto). Un nombre de archivo
    se deja."""
    _arrancar(w.e)
    w.msg(J_DESC, "Hola Juan, entra a bit.ly/3xYzAbc o a funnelchat-soporte.com/login, escribe a x.y@malo.co y mira "
                  "factura.pdf", nombre="soporte.co/x", hace_s=300)
    _bandeja()
    [env] = _a_juan(w)
    t = env["texto"]
    assert "bit.ly" not in t and "funnelchat-soporte.com" not in t and "malo.co" not in t and "soporte.co" not in t
    assert "entra a (link) o a (link) escribe a (link) y mira factura.pdf" in t and "Nombre de perfil: «(link)»" in t
    assert db._sanear("ver www.x.com y http://y.z/w y sub.dominio.io/a?b=1 y notas.txt", 200) == \
        "ver (link) y (link) y (link) y notas.txt"


def _pasa_el_gap(w, s=200):
    """Pasa el tiempo: el reloj compartido (y la marca del último envío a Juan) quedan `s` segundos más atrás."""
    est = _est(w, "wa-grupos-estado")
    for k in ("ultimo_envio_at", "juan_envio_at"):
        if est.get(k):
            est[k] -= s
    est["gap_s"] = 120
    (w.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    st = _est(w)
    for k, ts in (st.get("enviados") or {}).items():   # los 1:1 (dm-bandeja.json «enviados») también
        st["enviados"][k] = [t - s for t in ts]
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))


def test_avisos_en_cola_y_una_respuesta_1a1_se_turnan(w, monkeypatch):
    """H10: con mucho en la cola de Juan, el paso «a Juan» de antes de las respuestas cede el turno si el último WhatsApp
    ya fue a Juan: los 1:1 y los grupos no quedan sin turno pasada tras pasada (antes: 4 pasadas, 4 a Juan y 0 al 1:1)."""
    monkeypatch.setattr(db, "JUAN_COLA_LOTE_N", 1)   # cada mensaje en su propio WhatsApp (como los avisos)
    for i in range(3):
        db.dm_juan(ctx(), f"caso {i}")
    turnos = []
    for _ in range(4):   # cuatro pasadas, cada una con una respuesta 1:1 lista
        _pasa_el_gap(w)
        n = len(_a_juan(w))
        db.juan_cola_primero(ctx())                  # «a Juan» (antes de «ejecutar» y «grupos: ejecutar»)
        if not db._wg_espera_grupo(ctx()):           # el 1:1 tiene turno: sale y usa el reloj
            turnos.append("1:1")
            st = _est(w)
            st.setdefault("enviados", {}).setdefault(f"wa:{J_DESC}", []).append(int(time.time()))
            (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
            est = _est(w, "wa-grupos-estado")
            est["ultimo_envio_at"] = int(time.time())
            (w.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
        db.juan_cola(ctx())                          # «a Juan (fin)»: solo si nadie usó el turno
        if len(_a_juan(w)) > n:
            turnos.append("Juan")
    assert turnos == ["Juan", "1:1", "Juan", "1:1"]


def test_sin_nadie_mas_juan_sale_al_final_de_la_pasada(w, monkeypatch):
    monkeypatch.setattr(db, "JUAN_COLA_LOTE_N", 1)
    db.dm_juan(ctx(), "uno")
    db.dm_juan(ctx(), "dos")
    db.juan_cola_primero(ctx())
    db.juan_cola(ctx())
    _pasa_el_gap(w)
    db.juan_cola_primero(ctx())   # el último fue a Juan: cede…
    assert len(_a_juan(w)) == 1
    db.juan_cola(ctx())           # …y sale al final, porque nadie usó el turno
    assert [x["texto"] for x in _a_juan(w)] == ["uno", "dos"]


def test_respaldo_sin_texto_no_toma_otro_mensaje_por_el_aviso(w, monkeypatch):
    """H11: el proceso se corta antes de mandar el aviso y otro mensaje propio sin texto llega al chat de Juan: no se toma
    como el aviso (que entonces nunca saldría): el aviso sale."""
    db.dm_juan(ctx(), "📱 aviso X", clave="wa-aviso:x:1", aviso_de=J_DESC)
    st = _est(w)   # el número, con su aviso en la cola de Juan
    st.setdefault("wa", {})["numeros"] = {J_DESC: {"estado": "preguntado", "aviso": {
        "canal": None, "id": None, "at": int(time.time()), "opciones": [], "cola": "wa-aviso:x:1"}}}
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))

    def muere(jid, texto, responde_a=None):
        raise SystemExit("reinicio antes de mandar")
    real = db.wa_enviar
    monkeypatch.setattr(db, "wa_enviar", muere)
    with pytest.raises(SystemExit):
        db.juan_cola(ctx())
    monkeypatch.setattr(db, "wa_enviar", real)
    w.msg(J_JUAN, "", de_mi=True, chat=J_JUAN, hace_s=0)   # otro programa le manda algo a Juan; wacli no guarda el texto
    otro = w.msgs[-1]["MsgID"]
    _turno(w)
    db.juan_cola(ctx())
    assert [x["texto"] for x in _a_juan(w)] == ["📱 aviso X"] and _jw(w)["hechos"]["wa-aviso:x:1"]["id"] != otro
    assert _numero(w)["aviso"]["id"] == w.msgs[-1]["MsgID"]


def test_respaldo_sin_texto_solo_con_un_candidato_posterior_al_intento(w, monkeypatch):
    db.dm_juan(ctx(), "📨 algo")
    _corte_tras_mandar(w, monkeypatch, sin_texto=True)
    w.msg(J_JUAN, "", de_mi=True, chat=J_JUAN, hace_s=0)   # dos propios sin texto: no se sabe cuál es: se repite
    _turno(w)
    db.juan_cola(ctx())
    assert len(_a_juan(w)) == 2 and not _jw(w).get("cola")


@pytest.mark.sin_chat_de_juan
def test_chat_de_juan_sin_comprobar_va_por_discord(w):
    """H14: un número de Juan en personas.json sin ningún mensaje suyo en el almacén (¿un error al escribirlo?) no recibe lo
    interno: va por Discord con la razón, hasta que Juan escriba o wacli confirme que número y LID son de él."""
    out = []
    db.dm_juan(ctx(out), "📨 una queja de alguien")
    assert w.e.posts(C_JUAN) and not _jw(w).get("cola") and not w.envios
    assert sum("no hay ningún mensaje suyo en el chat de WhatsApp de su número" in x for x in out) == 1
    assert _jw(w)["chat_ok"]["ok"] is False and "no comprobé que el WhatsApp de Juan" in db._juan_via(ctx())[1]
    w.msg(J_JUAN, "hola Jerry", hace_s=60, nombre="Juan")   # Juan le escribe
    db.dm_juan(ctx(out), "📨 otra")
    assert len(w.e.posts(C_JUAN)) == 2 and sum("ningún mensaje suyo" in x for x in out) == 1   # se mira cada hora
    st = _est(w)
    st["juan_wa"]["chat_ok"]["at"] -= db.JUAN_VERIFICAR_S
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    out = []
    db.dm_juan(ctx(out), "📨 la tercera")
    assert len(w.e.posts(C_JUAN)) == 2 and _jw(w)["cola"] and _jw(w)["chat_ok"]["ok"] is True
    assert any("a Juan le escribo por WhatsApp" in x for x in out)


@pytest.mark.sin_chat_de_juan
def test_chat_de_juan_comprobado_por_numero_y_lid(w):
    pe = leer(w.e, "personas")
    pe[JUAN]["whatsapp"] = ["573009998877", J_JUAN_LID]
    (w.e.st / "personas.json").write_text(json.dumps(pe))
    assert db._juan_via(ctx())[0] == "discord"
    st = _est(w)
    st["juan_wa"]["chat_ok"]["at"] -= db.JUAN_VERIFICAR_S
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    w.lid[J_JUAN_LID] = "573009998877"   # wacli sabe que ese LID es ese número
    assert db._juan_via(ctx()) == ("wa", J_JUAN)


def test_pasar_a_juan_desde_un_grupo_cortado_tras_encolar_no_se_repite(g, monkeypatch):
    """H6: _wg_pasar_a_juan por WhatsApp: si el proceso muere justo después de encolarlo, no se encola de nuevo."""
    from test_wa_grupos import GT, LAURA_LID, REPORTE, _ciclo, _enviados_grupo
    g.msg(LAURA_LID, "Se desconectó el número de un cliente y no vuelve a conectar", chat=GT, nombre="Laura Alba",
          hace_s=400)
    g.mod.defecto = {**REPORTE, "repo": "wapi-go", "titulo": "Número que no reconecta"}
    real = db.dm_juan
    cortes = []

    def dm(c, texto, clave=None, **kw):
        r = real(c, texto, clave=clave, **kw)
        if str(clave).startswith("wg:") and not cortes:
            cortes.append(clave)
            raise SystemExit("reinicio")
        return r
    monkeypatch.setattr(db, "dm_juan", dm)
    with pytest.raises(SystemExit):
        _ciclo()
    assert len(_jw(g)["cola"]) == 1
    _ciclo()
    db.juan_cola(ctx())
    [env] = _a_juan(g)
    assert "wapi-go" in env["texto"] and "no vuelve a conectar" in env["texto"] and not g.e.posts(C_JUAN)
    assert [x["texto"] for x in _enviados_grupo(g)] == ["👀 Ya lo vi, Laura. Listo, ya lo anoté."]


def test_lote_de_grupos_cortado_tras_encolar_no_se_repite(g, monkeypatch):
    """H6: _wg_lote_juan por WhatsApp: el lote se encola una vez aunque el proceso muera después de encolarlo."""
    from test_wa_grupos import _est as _est_g, _reporte_de_laura
    _reporte_de_laura(g)
    db.bandeja([])
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **k: (_ for _ in ()).throw(db.SinCuenta("sin cupo")))
    db.contestador(ctx())
    [caso] = _est_g(g)["casos"].values()
    est = _est_g(g)
    est["casos"][caso["id"]]["listo_at"] -= db.WG_VENCIDO_S + 10
    (g.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    real = db.dm_juan

    def dm(c, texto, clave=None, **kw):
        r = real(c, texto, clave=clave, **kw)
        if str(clave).startswith("wg-lote:"):
            raise SystemExit("reinicio")
        return r
    monkeypatch.setattr(db, "dm_juan", dm)
    with pytest.raises(SystemExit):
        db.bandeja([])
    monkeypatch.setattr(db, "dm_juan", real)
    db.bandeja([])
    db.juan_cola(ctx())
    [env] = _a_juan(g)
    assert "no pude clasificar solo" in env["texto"] and "*Laura Alba*" in env["texto"] and not g.e.posts(C_JUAN)
    assert _est_g(g)["casos"][caso["id"]]["estado"] == "hecho" and not g.envios[:-1]
