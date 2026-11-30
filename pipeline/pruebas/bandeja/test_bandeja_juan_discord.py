"""23-nov (decisiones de Juan sobre los perfiles de Jerry 2.0): Fischer sin chat y prioridad por clases.
(2) Los DMs de Discord de Juan los atiende la bandeja en modo operador, como su WhatsApp, cuando el gateway de Hermes ya no lo
    atiende (DISCORD_ALLOWED_USERS vacío + unauthorized_dm_behavior: ignore). Nunca se le «pasa a Juan» lo suyo.
(3) --prioridad solo para Juan en directo (también en modo operador), quien tiene "sin_topes" y soporte con criticidad alta
    (--soporte-alto); el resto del equipo, sin prioridad. Sin red: los fixtures de la bandeja y un encargo.py falso.
    ~/pipeline/pruebas/correr.sh <dm_bandeja.py> test_bandeja_juan_discord.py -- -k juan_discord
"""
import json
import time

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, canales, _ficha_falsa, JUAN, ANA, MARTIN, C_ANA, C_JUAN, C_MARTIN  # noqa: F401
from test_wa_bandeja import w, _arrancar, _decision, J_JUAN  # noqa: F401 (w es un fixture)
from test_encargos_dm import enc, _opt, _dec_encargo  # noqa: F401 (enc es un fixture)

LAURA, C_LAURA = "1300000000000000001", "5009"        # soporte, con Discord
FRANCISCO, C_FRANCISCO = "100000000000000313", "5010"  # cmo, con «privilegios» (17-nov)
ENC = {"accion": "encargo", "texto": "Listo, me pongo.", "encargo": "Agregar a Pedro a la lista de confianza.",
       "titulo": "Agregar a Pedro", "fuentes": []}


def _sin_gateway(e):
    """El paso (c) de la instalación: DISCORD_ALLOWED_USERS vacío (el gateway ya no atiende a Juan)."""
    (e.st.parent.parent / ".hermes" / ".env").write_text("DISCORD_BOT_TOKEN=x\nDISCORD_ALLOWED_USERS=\n")


def _con_gateway(e):
    (e.st.parent.parent / ".hermes" / ".env").write_text(f"DISCORD_BOT_TOKEN=x\nDISCORD_ALLOWED_USERS={JUAN}\n")


def _personas(e, **extra):
    pe = leer(e, "personas")
    pe[LAURA] = {"nombre": "Laura", "github": [], "rol": "soporte"}
    pe[FRANCISCO] = {"nombre": "Francisco", "github": [], "rol": "cmo", "privilegios": True}
    for uid, cambios in extra.items():
        pe[uid] = {**pe.get(uid, {}), **cambios}
    (e.st / "personas.json").write_text(json.dumps(pe))
    e.dm_de(LAURA, C_LAURA)
    e.dm_de(FRANCISCO, C_FRANCISCO)


def _tomar_a_juan(e):
    """Juan ya no está en la lista del gateway y la bandeja ya tomó su canal (primera pasada, sin historia)."""
    _sin_gateway(e)
    canales(e)
    db.leer_dms(ctx())
    assert leer(e, "dm-canales")[JUAN].get("bandeja_juan")


def _dc_decision(e, uid, canal, ms, **dec):
    st = leer(e, "dm-bandeja") if (e.st / "dm-bandeja.json").exists() else {}
    (st.get("pendientes") or {}).pop(uid, None)
    st.setdefault("decisiones", {})[uid] = {"ids": [m["id"] for m in ms], "canal": canal, "texto_original": ms[-1]["content"],
                                           "adjuntos": [], "pasos": [], "intentos": 0, "texto": "", "fuentes": [],
                                           "motivo": "", **dec}
    (e.st / "dm-bandeja.json").write_text(json.dumps(st))


def _encargo_que_rechaza(e, rechaza):
    """encargo.py falso que, como el de hoy, rechaza --operador fuera del WhatsApp de Juan (sys.exit con «--operador: …») y,
    como argparse, una opción que no conoce («unrecognized arguments»). Anota cada llamada."""
    f, reg = e.st.parent / "encargo.py", e.st.parent / "encargo-llamadas.jsonl"
    f.write_text("import json, sys\n"
                 f"open({str(reg)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                 f"rechaza = {list(rechaza)!r}\n"
                 "a = sys.argv[1:]\n"
                 "raras = [o for o in rechaza if o in a and o != '--operador']\n"
                 "if raras:\n"
                 "    sys.stderr.write('usage: encargo.py [-h] {nuevo} ... [--prioridad] [--de-juan] [--operador]\\n')\n"
                 "    sys.stderr.write('encargo.py: error: unrecognized arguments: ' + ' '.join(raras) + '\\n')\n"
                 "    sys.exit(2)\n"
                 "if '--operador' in rechaza and '--operador' in a:\n"
                 "    sys.exit('--operador: solo un encargo de Juan con --para wa:<el WhatsApp de Juan>')\n"
                 "print('1123-000000-falso')\n")

    def llamadas():
        return [json.loads(x) for x in reg.read_text().splitlines()] if reg.exists() else []
    return llamadas


# ---------------------------------------------------------------- (a) lectura del DM de Juan

def test_juan_discord_mientras_lo_atiende_el_gateway_ni_se_lee(e):
    e.msg(C_JUAN, JUAN, "hola jerry")
    canales(e)
    x = ctx()
    assert not db.juan_por_bandeja(x) and db.leer_dms(x) == 0
    assert not any(f"/{C_JUAN}/" in p for _, p, _ in e.llamadas)


def test_juan_discord_sin_gateway_la_primera_vez_arranca_en_el_ultimo_mensaje(e):
    e.msg(C_JUAN, JUAN, "esto era para el chat de Fischer", hace_s=9000)
    ult = e.msg(C_JUAN, "bot", "aviso de otro paso", hace_s=8000, bot=True)
    _sin_gateway(e)
    canales(e)   # visto "1": lo viejo no se procesa
    x = ctx()
    assert db.juan_por_bandeja(x) and db.leer_dms(x) == 0
    reg = leer(e, "dm-canales")[JUAN]
    assert reg["visto"] == ult["id"] and reg["bandeja_juan"] > 0
    assert JUAN not in (leer(e, "dm-bandeja") if (e.st / "dm-bandeja.json").exists() else {}).get("pendientes", {})
    m = e.msg(C_JUAN, JUAN, "agrega a Pedro a la lista de confianza", hace_s=60)
    out = []
    assert db.leer_dms(ctx(out)) == 1
    assert [p["id"] for p in leer(e, "dm-bandeja")["pendientes"][JUAN]] == [m["id"]]
    assert out == ["bandeja: 1 DM nuevo(s) de Juan"]


def test_juan_discord_si_vuelve_al_gateway_y_sale_otra_vez_no_trae_historia(e):
    _tomar_a_juan(e)
    _con_gateway(e)
    db.leer_dms(ctx())
    assert "bandeja_juan" not in leer(e, "dm-canales")[JUAN]   # el gateway lo atiende: se borra la marca
    e.msg(C_JUAN, JUAN, "esto lo contestó el gateway")
    _sin_gateway(e)
    assert db.leer_dms(ctx()) == 0   # arranca de nuevo en el último mensaje
    assert leer(e, "dm-canales")[JUAN].get("bandeja_juan")
    assert JUAN not in (leer(e, "dm-bandeja") if (e.st / "dm-bandeja.json").exists() else {}).get("pendientes", {})


def test_juan_discord_con_encargos_apagados_no_se_procesa(e):
    _tomar_a_juan(e)
    (e.st / "encargos-dm-off").write_text("")
    m = e.msg(C_JUAN, JUAN, "hazme un informe")
    out = []
    assert db.leer_dms(ctx(out)) == 0
    assert leer(e, "dm-canales")[JUAN]["visto"] == m["id"]   # avanza: no se procesa después
    assert any("con los encargos apagados" in x for x in out)


def test_juan_discord_los_demas_se_leen_igual(e):
    _sin_gateway(e)
    a = e.msg(C_ANA, ANA, "¿cómo va lo mío?")
    canales(e)
    assert db.leer_dms(ctx()) == 1 and leer(e, "dm-bandeja")["pendientes"][ANA][0]["id"] == a["id"]


# ---------------------------------------------------------------- contestar y decidir

def test_juan_discord_es_juan_y_va_en_modo_operador(e, monkeypatch):
    _tomar_a_juan(e)
    e.msg(C_JUAN, JUAN, "agrega a Pedro +57 300 111 2233 a la lista de confianza")
    db.leer_dms(ctx())
    ms = leer(e, "dm-bandeja")["pendientes"][JUAN]
    llamadas = []
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **kw: (llamadas.append((p, kw)), json.dumps(ENC))[1])
    dec = db.contestar(ctx(), JUAN, ms)
    assert dec["accion"] == "encargo" and dec["es_juan"] is True and dec["operador"] is True
    p, kw = llamadas[0]
    ent = json.loads(p.split("(JSON):\n", 1)[1].rsplit("\nResponde", 1)[0])
    assert ent["canal"] == "discord" and ent["persona"]["es_juan"] is True and ent["persona"]["nombre"] == "Juan"
    assert ent["ficha"] == db._ficha_vacia() | {"generada": ent["ficha"]["generada"]}   # Juan: sin ficha que armar
    assert "criticidad" not in dec and kw.get("reglas") is None   # ni la regla 15 ni la 14


def test_juan_discord_sin_ficha_igual_va_al_contestador(e):
    _tomar_a_juan(e)
    pe = leer(e, "personas")
    pe.pop(JUAN)
    (e.st / "personas.json").write_text(json.dumps(pe))
    e.msg(C_JUAN, JUAN, "¿en qué quedó el PR 531?")
    db.leer_dms(ctx())
    db.decidir(ctx())
    assert e.lanzados and JUAN not in (leer(e, "dm-bandeja").get("decisiones") or {})


# ---------------------------------------------------------------- ejecutar

def test_juan_discord_un_respaldo_se_le_dice_a_el_y_no_se_le_pasa(e, monkeypatch):
    _tomar_a_juan(e)
    m = e.msg(C_JUAN, JUAN, "revisa lo de las alertas")
    a_juan = []
    monkeypatch.setattr(db, "dm_juan", lambda *a, **kw: a_juan.append(a) or {})
    _dc_decision(e, JUAN, C_JUAN, [m], **db._a_juan("el contestador no decidió en 30 min", "vencido"))
    db.ejecutar(ctx())
    textos = [b["content"] for _, b in e.posts(C_JUAN)]
    assert textos == ["No pude procesar esto (el contestador no decidió en 30 min). Si sigue en pie, mándamelo de nuevo."]
    assert not a_juan and JUAN not in (leer(e, "dm-bandeja").get("decisiones") or {})


def test_juan_discord_los_avisos_de_otros_pasos_no_son_respuesta_a_mano(e):
    _tomar_a_juan(e)
    m = e.msg(C_JUAN, JUAN, "¿ya salió lo de las alertas?")
    e.msg(C_JUAN, "bot", "Resumen del día: 3 PRs mergeados", hace_s=30, bot=True)   # otro paso le escribió por ahí
    _dc_decision(e, JUAN, C_JUAN, [m], accion="responder", texto="Sí, salió ayer.")
    db.ejecutar(ctx())
    assert e.posts(C_JUAN)[-1][1]["content"] == "Sí, salió ayer."


def test_juan_discord_encargo_con_de_juan_prioridad_y_operador(e, enc):
    _tomar_a_juan(e)
    m = e.msg(C_JUAN, JUAN, "agrega a Pedro a la lista")
    _dc_decision(e, JUAN, C_JUAN, [m], **_dec_encargo(es_juan=True, operador=True))
    db.ejecutar(ctx())
    [a] = enc()
    assert "--de-juan" in a and "--prioridad" in a and "--operador" in a and "--soporte-alto" not in a
    assert _opt(a, "--para") == f"dc:{JUAN}:{C_JUAN}" and _opt(a, "--quien") == "Juan"
    assert "Pedido de Juan por Discord (DM)" in _opt(a, "--texto")


def test_juan_discord_si_encargo_py_no_acepta_el_operador_sale_sin_el(e):
    _tomar_a_juan(e)
    llamadas = _encargo_que_rechaza(e, ["--operador"])
    m = e.msg(C_JUAN, JUAN, "agrega a Pedro a la lista")
    _dc_decision(e, JUAN, C_JUAN, [m], **_dec_encargo(es_juan=True, operador=True))
    out = []
    db.ejecutar(ctx(out))
    a1, a2 = llamadas()
    assert "--operador" in a1 and "--operador" not in a2 and "--de-juan" in a2 and "--prioridad" in a2
    assert any("todavía no acepta --operador por Discord" in x for x in out)
    st = leer(e, "dm-bandeja")
    assert JUAN not in (st.get("decisiones") or {}) and st["encargos"][JUAN]
    assert "Ya me pongo" in e.posts(C_JUAN)[-1][1]["content"]


def test_juan_discord_por_whatsapp_un_operador_rechazado_sigue_siendo_error(w):
    """Por WhatsApp no cambia nada: si encargo.py rechaza --operador, es un error (se reintenta), no se saca."""
    llamadas = _encargo_que_rechaza(w.e, ["--operador"])
    _arrancar(w.e)
    m = w.msg(J_JUAN, "agrega a Pedro")
    _decision(w.e, f"wa:{J_JUAN}", [m], **_dec_encargo(es_juan=True, operador=True))
    out = []
    db.ejecutar(ctx(out))
    [a] = llamadas()
    assert "--operador" in a
    assert leer(w.e, "dm-bandeja")["decisiones"][f"wa:{J_JUAN}"]["intentos"] == 1


# ---------------------------------------------------------------- (c) prioridad por clases

@pytest.mark.parametrize("uid, marcas, dec, esperado", [
    (ANA, {}, {}, (False, False)),                                        # con ficha: ya no alcanza
    (ANA, {"sin_topes": True}, {}, (True, False)),                        # "sin_topes" (hoy Ana)
    (FRANCISCO, {}, {}, (False, False)),                                  # «privilegios» no da prioridad de encargos
    (LAURA, {}, {"criticidad": "alto"}, (True, True)),                    # soporte con criticidad alta
    (LAURA, {}, {"criticidad": "medio"}, (False, False)),
    (LAURA, {}, {}, (False, False)),
    (MARTIN, {}, {"criticidad": "alto"}, (False, False)),                 # un dev: la criticidad no vale (rol de su ficha)
    (JUAN, {}, {"es_juan": True}, (True, False)),                         # Juan en directo
    ("999999999999999999", {}, {"criticidad": "alto"}, (False, False)),   # sin ficha
])
def test_juan_discord_prioridad_por_clases(e, uid, marcas, dec, esperado):
    _personas(e, **({uid: marcas} if marcas else {}))
    assert db.prioridad_encargo(ctx(), uid, dec) == esperado


def test_juan_discord_soporte_alto_lanza_con_prioridad_y_soporte_alto(e, enc):
    _personas(e)
    m = e.msg(C_LAURA, LAURA, "a ningún cliente le cargan los chats desde esta mañana")
    _dc_decision(e, LAURA, C_LAURA, [m], **_dec_encargo(criticidad="alto"))
    db.ejecutar(ctx())
    [a] = enc()
    assert "--prioridad" in a and "--soporte-alto" in a and "--de-juan" not in a and "--operador" not in a


def test_juan_discord_si_encargo_py_no_conoce_soporte_alto_sale_con_prioridad(e):
    _personas(e)
    llamadas = _encargo_que_rechaza(e, ["--soporte-alto"])
    m = e.msg(C_LAURA, LAURA, "a ningún cliente le cargan los chats")
    _dc_decision(e, LAURA, C_LAURA, [m], **_dec_encargo(criticidad="alto"))
    out = []
    db.ejecutar(ctx(out))
    a1, a2 = llamadas()
    assert "--soporte-alto" in a1 and "--soporte-alto" not in a2 and "--prioridad" in a2
    assert any("todavía no acepta --soporte-alto; el encargo de Laura salió sin eso" in x for x in out)
    assert LAURA not in (leer(e, "dm-bandeja").get("decisiones") or {})


def test_juan_discord_correr_encargo_no_saca_lo_que_solo_sale_en_el_usage(e):
    llamadas = _encargo_que_rechaza(e, ["--otra"])
    cmd = ["python3", str(e.st.parent / "encargo.py"), "nuevo", "--operador", "--otra", "--titulo=x"]
    with pytest.raises(RuntimeError):
        db._correr_encargo(cmd, ("--operador", "--soporte-alto"))   # «--operador» está en el usage, no en el rechazo
    assert len(llamadas()) == 1


def test_juan_discord_contestar_soporte_suma_la_regla_15_y_pasa_la_criticidad(e, monkeypatch):
    _personas(e)
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    e.msg(C_LAURA, LAURA, "a ningún cliente le cargan los chats desde esta mañana")
    e.msg(C_MARTIN, MARTIN, "se cayó el login para todos")
    canales(e)
    reg = leer(e, "dm-canales")
    reg[LAURA] = {"canal": C_LAURA, "visto": "1"}
    (e.st / "dm-canales.json").write_text(json.dumps(reg))
    db.leer_dms(ctx())
    pend = leer(e, "dm-bandeja")["pendientes"]
    vistas = []
    resp = json.dumps({**ENC, "criticidad": "alto"})
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **kw: (vistas.append(kw.get("reglas")), resp)[1])
    d_laura = db.contestar(ctx(), LAURA, pend[LAURA])
    d_martin = db.contestar(ctx(), MARTIN, pend[MARTIN])
    assert d_laura["criticidad"] == "alto" and "criticidad" not in d_martin   # a Martín (dev) no se le cree
    assert db.REGLAS_SOPORTE in (vistas[0] or "") and vistas[1] is None
    assert "15. Criticidad" in db.REGLAS_SOPORTE and "15." not in db.REGLAS


def test_juan_discord_grupos_sin_prioridad_salvo_sin_topes_o_soporte_alto(e, monkeypatch):
    _personas(e)
    x = ctx()
    caso = {"conocido": True, "uid": LAURA, "autor": "573000000001@s.whatsapp.net"}
    assert db.prioridad_caso(x, caso, {"accion": "encargo", "criticidad": "alto"}) == (True, True)
    assert db.prioridad_caso(x, caso, {"accion": "factura", "criticidad": "alto"}) == (False, False)
    assert db.prioridad_caso(x, {**caso, "uid": MARTIN}, {"accion": "encargo", "criticidad": "alto"}) == (False, False)
    assert db.prioridad_caso(x, {**caso, "conocido": False}, {"accion": "encargo", "criticidad": "alto"}) == (False, False)
    assert db.prioridad_caso(x, {**caso, "uid": ANA}, {"accion": "encargo"}) == (False, False)
    monkeypatch.setattr(db, "_wg_sin_topes", lambda ctx_, c: c.get("uid") == ANA)
    assert db.prioridad_caso(x, {**caso, "uid": ANA}, {"accion": "encargo"}) == (True, False)
    d = db._wg_normalizar({"accion": "encargo", "texto": "Ya lo reviso.", "titulo": "Chats caídos", "encargo": "x",
                           "criticidad": "alto"}, {"grupos": {}, "destinos": {}}, {"conocido": True})
    assert d["criticidad"] == "alto"
    d = db._wg_normalizar({"accion": "encargo", "texto": "Ya lo reviso.", "titulo": "t", "encargo": "x",
                           "criticidad": "medio"}, {"grupos": {}, "destinos": {}}, {"conocido": True})
    assert "criticidad" not in d


# ---------------------------------------------------------------- interruptor: hasta el reparto 2/2/1, la regla del 17-nov

def test_juan_discord_con_prioridad_clases_off_vuelve_la_regla_del_17nov(e, enc):
    """Juan aprobó la prioridad por clases «junto con el reparto 2/2/1»: hasta el paso 14 del juez va puesto
    state/prioridad-clases-off y todo sigue como antes (toda persona con ficha por DM y todo lo de los grupos)."""
    _personas(e)
    (e.st / "prioridad-clases-off").write_text("")
    x = ctx()
    assert db.prioridad_encargo(x, ANA, {}) == (True, False)                         # con ficha: como antes
    assert db.prioridad_encargo(x, FRANCISCO, {}) == (True, False)
    assert db.prioridad_encargo(x, "999999999999999999", {}) == (False, False)       # sin ficha: espera turno, como antes
    assert db.prioridad_encargo(x, LAURA, {"criticidad": "alto"}) == (True, True)    # --soporte-alto igual
    assert db.prioridad_encargo(x, JUAN, {"es_juan": True}) == (True, False)
    caso = {"conocido": True, "uid": MARTIN, "autor": "573000000001@s.whatsapp.net"}
    assert db.prioridad_caso(x, caso, {"accion": "factura"}) == (True, False)         # grupos: todo con prioridad
    m = e.msg(C_ANA, ANA, "hazme el informe")
    _dc_decision(e, ANA, C_ANA, [m], **_dec_encargo())
    db.ejecutar(ctx())
    [a] = enc()
    assert "--prioridad" in a and "--soporte-alto" not in a
    (e.st / "prioridad-clases-off").unlink()
    assert db.prioridad_encargo(ctx(), ANA, {}) == (False, False)                     # sin el interruptor: decisión 3
