"""17-nov (Juan: «haz que las procese para todos los del equipo»): los pedidos de trabajo por DM se vuelven un encargo en
hermes (encargo.py). Sin red: Discord falso, wacli falso y un encargo.py falso que anota con qué lo llamaron.

    python3 -m pytest -q test_encargos_dm.py
"""
import json
import time

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, _pendiente, _ficha_falsa, JUAN, ANA, C_ANA, C_JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w, _arrancar, _bandeja, _decision, J_ANA, J_JUAN  # noqa: F401 (w es un fixture)


@pytest.fixture
def enc(e):
    """encargo.py falso en HOME/pipeline: anota sus argumentos (uno por línea, JSON) e imprime un id."""
    f = e.st.parent / "encargo.py"
    reg = e.st.parent / "encargo-llamadas.jsonl"
    f.write_text("import json, sys\n"
                 f"open({str(reg)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                 "print('1117-000000-falso')\n")

    def llamadas():
        return [json.loads(l) for l in reg.read_text().splitlines()] if reg.exists() else []
    return llamadas


def _opt(args, k):
    if k in args:
        return args[args.index(k) + 1]
    return next((x.split("=", 1)[1] for x in args if x.startswith(k + "=")), None)


def _dec_encargo(**kw):
    return dict(accion="encargo", texto="¡Con gusto! Ya me pongo con eso y te mando el resultado por acá.",
                encargo="Un informe de los errores de conexión de esta semana, en PDF.", titulo="Informe de errores de conexión", **kw)


# ---------------------------------------------------------------- ejecutar

def test_encargo_por_whatsapp_lanza_y_acusa_citando(w, enc):
    _arrancar(w.e)
    m = w.msg(J_ANA, "¿me haces un informe de los errores de conexión de esta semana en PDF?")
    k = f"wa:{J_ANA}"
    _decision(w.e, k, [m], **_dec_encargo())
    out = []
    db.ejecutar(ctx(out))
    [a] = enc()
    # 23-nov (decisión 3 de los perfiles): con ficha pero sin "sin_topes" ni criticidad alta de soporte, espera turno
    assert a[0] == "nuevo" and "--prioridad" not in a and "--de-juan" not in a
    assert _opt(a, "--para") == k and _opt(a, "--cita") == m["MsgID"] and _opt(a, "--clave") == f"{k}:{m['MsgID']}"
    assert _opt(a, "--quien") == "Ana" and _opt(a, "--titulo") == "Informe de errores de conexión"
    t = _opt(a, "--texto")
    assert "Pedido de Ana (po) por WhatsApp" in t and "Un informe de los errores" in t and m["Text"] in t
    assert [(x["to"], x["cita"]) for x in w.envios] == [(J_ANA, m["MsgID"])] and "Ya me pongo" in w.envios[0]["texto"]
    st = leer(w.e, "dm-bandeja")
    assert k not in (st.get("decisiones") or {}) and len(st["encargos"][k]) == 1
    assert not w.e.posts(C_JUAN) and any("encargo 1117-000000-falso para Ana" in x for x in out)


def test_lanzado_y_caido_antes_del_acuse_no_se_relanza(w, enc):
    _arrancar(w.e)
    m = w.msg(J_ANA, "hazme el informe")
    k = f"wa:{J_ANA}"
    _decision(w.e, k, [m], **_dec_encargo(), pasos=["encargo"])
    db.ejecutar(ctx())
    assert not enc() and len(w.envios) == 1   # solo el acuse


def test_tope_diario_pasa_a_juan(w, enc):
    _arrancar(w.e)
    m = w.msg(J_ANA, "otro informe más")
    k = f"wa:{J_ANA}"
    _decision(w.e, k, [m], **_dec_encargo())
    st = leer(w.e, "dm-bandeja")
    st["encargos"] = {k: [time.strftime("%Y-%m-%d %H:%M")] * db.ENCARGOS_DIA}
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    db.ejecutar(ctx())
    assert not enc()
    assert "encargos hoy" in w.e.posts(C_JUAN)[-1][1]["content"]
    assert [x["texto"] for x in w.envios] == ["Gracias por escribir. Listo, ya lo anoté."]


def test_interruptor_apagado_pasa_a_juan(w, enc):
    (w.e.st / "encargos-dm-off").write_text("")
    _arrancar(w.e)
    m = w.msg(J_ANA, "hazme el informe")
    _decision(w.e, f"wa:{J_ANA}", [m], **_dec_encargo())
    db.ejecutar(ctx())
    assert not enc() and w.e.posts(C_JUAN)


def test_encargo_de_juan_por_whatsapp(w, enc):
    _arrancar(w.e)
    m = w.msg(J_JUAN, "revisa los PRs de Laura y mergea el 505 si está verde")
    db.leer_wa(ctx())
    k = f"wa:{J_JUAN}"
    assert k in leer(w.e, "dm-bandeja")["pendientes"]   # antes solo se contaba
    _decision(w.e, k, [m], **_dec_encargo(es_juan=True))
    db.ejecutar(ctx())
    [a] = enc()
    assert "--de-juan" in a and _opt(a, "--quien") == "Juan" and "Pedido de Juan por WhatsApp" in _opt(a, "--texto")
    assert [x["to"] for x in w.envios] == [J_JUAN]


def test_juan_por_whatsapp_con_el_interruptor_vuelve_a_lo_de_antes(w):
    (w.e.st / "encargos-dm-off").write_text("")
    _arrancar(w.e)
    w.msg(J_JUAN, "probando")
    db.leer_wa(ctx())
    assert not leer(w.e, "dm-bandeja").get("pendientes")   # (P5: su chat sigue autorizado para una decisión ya tomada)


def test_encargo_por_discord_entrega_por_el_dm(e, enc):
    m = _pendiente(e, texto="¿me armas un resumen de los bugs abiertos de accounts?")
    st = leer(e, "dm-bandeja")
    ms = st["pendientes"].pop(ANA)
    st.setdefault("decisiones", {})[ANA] = {"ids": [x["id"] for x in ms], "canal": C_ANA, "texto_original": ms[-1]["texto"],
                                           "adjuntos": [], "pasos": [], "intentos": 0, "fuentes": [], "motivo": "",
                                           **_dec_encargo()}
    (e.st / "dm-bandeja.json").write_text(json.dumps(st))
    db.ejecutar(ctx())
    [a] = enc()
    assert _opt(a, "--para") == f"dc:{ANA}:{C_ANA}" and _opt(a, "--cita") is None and "por Discord (DM)" in _opt(a, "--texto")
    assert "Ya me pongo" in e.posts(C_ANA)[-1][1]["content"] and m


def test_falla_al_lanzar_se_reintenta_sin_acusar(w, e, monkeypatch):
    _arrancar(w.e)
    m = w.msg(J_ANA, "hazme el informe")
    _decision(w.e, f"wa:{J_ANA}", [m], **_dec_encargo())
    monkeypatch.setattr(db, "_lanzar_encargo", lambda *a: (_ for _ in ()).throw(RuntimeError("encargo.py: roto")))
    db.ejecutar(ctx())
    d = leer(w.e, "dm-bandeja")["decisiones"][f"wa:{J_ANA}"]
    assert d["intentos"] == 1 and "encargo" not in d["pasos"] and not w.envios


# ---------------------------------------------------------------- contestador y validación

def _entrada(es_juan=False):
    return {"persona": {"nombre": "Juan" if es_juan else "Ana", **({"es_juan": True} if es_juan else {})},
            "ficha": db._ficha_vacia(), "aclaraciones_pendientes": []}


def test_validar_encargo():
    ok = {"accion": "encargo", "texto": "Con gusto, ya empiezo.", "encargo": "Un informe.", "titulo": "Informe"}
    assert db.validar(ok, _entrada(), set()) == ""
    assert "falta el pedido" in db.validar({**ok, "encargo": ""}, _entrada(), set())
    assert "titulo" in db.validar({**ok, "titulo": "x" * 81}, _entrada(), set())
    assert "datos internos" in db.validar({**ok, "texto": "Lo dejo en ~/encargos"}, _entrada(), set())
    assert "es Juan" in db.validar({"accion": "pasar_a_juan", "texto": "a Juan"}, _entrada(es_juan=True), set())


def test_contestar_juan_va_marcado_y_sin_ficha(w, monkeypatch):
    _arrancar(w.e)
    w.msg(J_JUAN, "arma un informe del estado de los VPS")
    db.leer_wa(ctx())
    k = f"wa:{J_JUAN}"
    ms = leer(w.e, "dm-bandeja")["pendientes"][k]
    llamadas = []
    resp = json.dumps({"accion": "encargo", "texto": "Listo, me pongo con eso.", "encargo": "Informe del estado de los VPS.",
                       "titulo": "Informe de los VPS", "fuentes": []})
    monkeypatch.setattr(db, "armar_ficha", lambda *a: pytest.fail("Juan va sin ficha"))
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **kw: (llamadas.append(p), resp)[1])
    dec = db.contestar(ctx(), k, ms)
    assert dec["accion"] == "encargo" and dec["es_juan"] is True and dec["titulo"] == "Informe de los VPS"
    assert '"es_juan": true' in llamadas[0]


def test_contestar_encargo_de_alguien_del_equipo(e, monkeypatch):
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    resp = json.dumps({"accion": "encargo", "texto": "¡Claro! Ya empiezo y te lo mando por acá.", "encargo": "Resumen de bugs.",
                       "titulo": "Resumen de bugs de accounts", "fuentes": []})
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **kw: resp)
    _pendiente(e, texto="¿me armas un resumen de los bugs de accounts?")
    dec = db.contestar(ctx(), ANA, leer(e, "dm-bandeja")["pendientes"][ANA])
    assert dec["accion"] == "encargo" and dec["encargo"] == "Resumen de bugs." and "es_juan" not in dec


def test_numero_sin_ficha_espera_turno(w, enc):
    _arrancar(w.e)
    st = json.loads((w.e.st / "dm-bandeja.json").read_text())
    st.setdefault("wa", {}).setdefault("numeros", {})["5491100000009@s.whatsapp.net"] = {"estado": "equipo", "decidido_at": int(time.time())}
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    j = "5491100000009@s.whatsapp.net"
    m = w.msg(j, "¿me haces un resumen de los reportes de hoy?")
    _decision(w.e, f"wa:{j}", [m], **_dec_encargo())
    db.ejecutar(ctx())
    [a] = enc()
    assert "--prioridad" not in a and _opt(a, "--quien") == "alguien del equipo sin ficha"


# ---------------------------------------------------------------- segundo parche (P1, P3, P4, P5, P7 de la revisión)

def _encargo_en_curso(e, para, eid="1117-100000-informe", estado="corriendo", **kw):
    d = e.st.parent.parent / "encargos" / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "estado.json").write_text(json.dumps({"id": eid, "titulo": "Informe de conexión", "para": para, "estado": estado,
                                               "creado_at": int(time.time()) - 600, **kw}))
    return d


def test_P3_numero_sin_ficha_no_puede_pedir_encargos():
    ok = {"accion": "encargo", "texto": "Con gusto, ya empiezo.", "encargo": "Un informe.", "titulo": "Informe"}
    assert "sin ficha" in db.validar(ok, {"persona": {"sin_ficha": True}, "ficha": db._ficha_vacia(),
                                          "aclaraciones_pendientes": []}, set())


def test_P4_la_entrada_trae_los_encargos_en_curso_de_esa_conversacion(w):
    _encargo_en_curso(w.e, f"wa:{J_ANA}")
    _encargo_en_curso(w.e, "wa:otro@s.whatsapp.net", eid="1117-100001-de-otro")
    _encargo_en_curso(w.e, f"wa:{J_ANA}", eid="1117-090000-viejo", estado="terminado", terminado_at=int(time.time()) - 8 * 3600)
    assert [x["id"] for x in db._encargos_de(f"wa:{J_ANA}")] == ["1117-100000-informe"]


def test_P4_agrega_a_valida_contra_los_que_corren():
    ent = {"persona": {}, "ficha": db._ficha_vacia(), "aclaraciones_pendientes": [],
           "encargos_en_curso": [{"id": "1117-100000-informe", "estado": "corriendo"}, {"id": "viejo", "estado": "terminado"}]}
    base = {"accion": "responder", "texto": "Listo, lo sumo a lo que estoy haciendo.", "fuentes": []}
    assert db.validar({**base, "agrega_a": "1117-100000-informe"}, ent, set()) == ""
    assert "agrega_a" in db.validar({**base, "agrega_a": "viejo"}, ent, set())
    assert "agrega_a" in db.validar({**base, "accion": "encargo", "encargo": "x", "titulo": "x", "agrega_a": "1117-100000-informe"}, ent, set())


def test_P4_un_detalle_que_llega_despues_se_suma_al_encargo_que_corre(w, enc):
    d = _encargo_en_curso(w.e, f"wa:{J_ANA}")
    _arrancar(w.e)
    m = w.msg(J_ANA, "ah, y en PDF porfa")
    _decision(w.e, f"wa:{J_ANA}", [m], accion="responder", texto="Listo, lo sumo a lo que estoy haciendo.", agrega_a=d.name)
    db.ejecutar(ctx())
    assert "ah, y en PDF porfa" in (d / "AGREGADO.md").read_text() and not enc()
    assert [x["texto"] for x in w.envios] == ["Listo, lo sumo a lo que estoy haciendo."]


def test_P5_lo_de_juan_con_tope_por_hora_espera_y_no_se_pierde(w, enc):
    (w.e.st / "encargos-dm-off").write_text("")
    _arrancar(w.e)
    m = w.msg(J_JUAN, "revisa lo de Laura")
    k = f"wa:{J_JUAN}"
    _decision(w.e, k, [m], **_dec_encargo(es_juan=True))
    st = leer(w.e, "dm-bandeja")
    st["enviados"] = {k: [int(time.time()) - 60] * db.TOPE_HORA}
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    db.ejecutar(ctx())
    assert k in leer(w.e, "dm-bandeja")["decisiones"] and not enc() and not w.envios
    st = leer(w.e, "dm-bandeja")
    st["enviados"] = {}
    (w.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    db.ejecutar(ctx())
    assert [x["texto"] for x in w.envios] == ["No lo lancé: los encargos están apagados."]


def test_P1_prompt_dice_que_lo_corto_o_reenviado_de_juan_es_ignorar():
    assert "un mensaje reenviado sin un pedido suyo" in db.REGLAS and '"agrega_a": null' in db.REGLAS
