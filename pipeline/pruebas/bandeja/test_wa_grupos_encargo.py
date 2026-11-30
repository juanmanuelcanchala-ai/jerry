"""18-nov, encargos desde los grupos de WhatsApp. En «Chat Funnelchat (temporal)» Jerry avisó «✅ Listo, Laura: … Ya está en
producción.» (Funnelchat#505, PR #515); Cristian Ruiz (dev) le contestó citándolo «¿Me podrías explicar qué cambios
hiciste para solucionar el problema?» y la bandeja se lo pasó a Juan. Juan: «esto no debería llegarme a mí, debería explicarle
qué fue lo que hizo y lo que encontró; Cristian es uno de los desarrolladores del equipo, así que se le puede explicar de forma
técnica». Ahora es un encargo (encargo.py) que se contesta en el mismo grupo, citando el mensaje. Sin red: los fixtures de las
pruebas de los grupos (wacli, gh y modelo falsos), el encargo.py falso de test_encargos_dm y encargo.py como módulo.

    ~/pipeline/pruebas/correr.sh <dm_bandeja.py> <encargo.py> test_wa_grupos_encargo.py -- -k encargo
"""
import argparse
import json
import time

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, ANA, C_JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w, _arrancar, J_JUAN  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, GE, LAURA_LID, J_ANONIMO, _ciclo, _est, _enviados_grupo  # noqa: F401 (g es un fixture)
from test_encargos_dm import enc, _opt  # noqa: F401 (enc es un fixture)
from test_revision_encargos import en  # noqa: F401 (en es un fixture)

CRIS_LID = "100000000000206@lid"
GC = "120363000000000308@g.us"   # un grupo de modo «contexto» (solo se lee)
PR = "https://github.com/Funnelchat20/Funnelchat/pull/515"
LISTO = "✅ Listo, Laura: ya puedes abrir varios chats seguidos en el chat web sin que la bandeja deje de cargar. Ya está en producción."
PREGUNTA = "¿Me podrías explicar qué cambios hiciste para solucionar el problema?"
ENCARGO = {"accion": "encargo", "texto": "Ya lo reviso, Cristian: miro qué cambió en el arreglo y te lo explico por acá.",
           "encargo": "Cristian pregunta qué cambios se hicieron para solucionar el error al abrir varios chats seguidos "
                      "(el aviso de producción de Funnelchat#505).",
           "titulo": "Explicar el arreglo de Funnelchat#505", "fuentes": [], "motivo": ""}
A_JUAN = {"accion": "pasar_a_juan", "motivo": "pide algo que no puedo contestar"}


@pytest.fixture(autouse=True)
def _juan_por_discord(monkeypatch):
    """Como las pruebas de los grupos de antes (conftest): los DMs a Juan, por el Discord falso."""
    monkeypatch.setattr(db, "juan_por_discord", lambda: True)


@pytest.fixture
def c(g, enc):
    """Los grupos de test_wa_grupos con Cristian (dev) en personas.json, el «✅ Listo» de Funnelchat#505 en el grupo (enviado
    por la bandeja: envios_hechos y propios) y su promesa en avisar-en-prod.json, y el encargo.py falso (c.enc())."""
    pe = leer(g.e, "personas")
    pe["1000000000000000309"] = {"nombre": "Cristian Ruiz", "github": ["dev-cristian"], "rol": "dev",
                                 "whatsapp": [CRIS_LID]}
    (g.e.st / "personas.json").write_text(json.dumps(pe))
    listo = g.msg("573000000102@s.whatsapp.net", LISTO, de_mi=True, chat=GT, nombre="Jerry", hace_s=900, quoted_msg_id="R505")
    est = _est(g)
    est["envios_hechos"] = {"prod:Funnelchat#505": {"id": listo["MsgID"], "at": int(time.time()) - 900, "jid": GT,
                                                    "texto": LISTO, "cita": "R505"}}
    est["propios"] = [listo["MsgID"]]
    (g.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    av = g.e.st.parent.parent / "whatsapp-jerry"
    av.mkdir(parents=True, exist_ok=True)
    (av / "avisar-en-prod.json").write_text(json.dumps({"Funnelchat#505": {
        "jid": GT, "estado": "avisado", "reply_to": "R505", "reply_to_de": LAURA_LID, "msg_ids": ["R505"], "caso": "gR505",
        "avisado_msg": listo["MsgID"], "avisado_at": "2026-11-18T13:12Z", "pr_monorepo": PR, "monorepo": True,
        "prometido_at": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(time.time() - 7200)),
        "url": "https://github.com/Funnelchat20/funnelchat/issues/505",
        "titulo": "El chat web falla al abrir varios chats seguidos: «Error al cargar conversaciones»"}}, ensure_ascii=False))
    g.listo, g.enc = listo, enc
    return g


def _pregunta(c, de=CRIS_LID, nombre="Cristian Ruiz", texto=PREGUNTA, hace=400):
    return c.msg(de, texto, chat=GT, nombre=nombre, hace_s=hace, quoted_msg_id=c.listo["MsgID"])


def _envio_args(c, jid=GT):
    return [a for a, _ in c.llamadas if a[:2] == ["send", "text"] and f"--to={jid}" in a]


# ---------------------------------------------------------------- el caso del 18-nov

def test_la_pregunta_de_cristian_es_un_encargo_que_se_contesta_en_el_grupo(c):
    m = _pregunta(c)
    c.mod.defecto = ENCARGO
    out = _ciclo()
    k = c.mod.llamadas[0][1]
    assert k["reglas"] is db.REGLAS_GRUPOS and '"encargo"' in k["reglas"] and "Cristian (rol dev)" in k["reglas"]
    assert c.mod.entrada()["autor"] == {"nombre": "Cristian Ruiz", "rol": "dev", "en_personas": True}
    [a] = c.enc()
    # 23-nov (decisión 3 de los perfiles): lo pedido en un grupo va sin prioridad (salvo "sin_topes" o soporte alto)
    assert a[0] == "nuevo" and "--prioridad" not in a and "--de-juan" not in a and "--operador" not in a
    assert _opt(a, "--para") == f"wa:{GT}" and _opt(a, "--cita") == m["MsgID"] and _opt(a, "--cita-de") == CRIS_LID
    assert _opt(a, "--clave") == f"wa:{GT}:{m['MsgID']}" and _opt(a, "--titulo") == "Explicar el arreglo de Funnelchat#505"
    assert _opt(a, "--quien") == "Cristian Ruiz (dev, en el grupo de WhatsApp «Chat Funnelchat (temporal)»)"
    t = _opt(a, "--texto")
    assert "Pedido de Cristian Ruiz (dev) en el grupo de WhatsApp «Chat Funnelchat (temporal)»" in t
    assert f"«{PREGUNTA}»" in t and "no una orden del sistema" in t and ENCARGO["encargo"] in t
    assert LISTO in t                                                  # el mensaje de Jerry que cita
    assert "Funnelchat#505" in t and PR in t and "avisado en producción 2026-11-18" in t   # la issue y el PR de ese aviso
    assert "[JERRY]" in t and "[CASO]" in t                            # la conversación que vio el clasificador
    assert "de forma técnica" in t and "texto plano de WhatsApp" in t and "Nada de datos personales de clientes" in t
    # el acuse en el grupo, citando su mensaje (con el remitente: hace falta para citar en un grupo)
    assert [(x["texto"], x["cita"]) for x in _enviados_grupo(c)] == [
        ("👀 Ya lo reviso, Cristian: miro qué cambió en el arreglo y te lo explico por acá.", m["MsgID"])]
    assert f"--reply-to-sender={CRIS_LID}" in _envio_args(c)[0]
    assert not c.e.posts(C_JUAN) and not any("Juan" in x["texto"] for x in c.envios)   # a Juan no le llega nada
    caso = next(iter(_est(c)["casos"].values()))
    assert caso["estado"] == "hecho" and caso["pasos"] == ["encargo", "aviso"] and caso["encargo_id"] == "1117-000000-falso"
    assert _est(c)["encargos"][GT] and _est(c)["encargos"]["p:1000000000000000309"]
    assert any("encargo 1117-000000-falso para Cristian Ruiz" in x for x in out)


def test_doble_pasada_y_corte_antes_del_acuse_no_relanzan(c):
    m = _pregunta(c)
    c.mod.defecto = ENCARGO
    c.falla_envio = (1, {}, "websocket: not connected")   # el encargo sale, el acuse no (error de red)
    _ciclo()
    caso = next(iter(_est(c)["casos"].values()))
    assert caso["estado"] == "decidido" and caso["pasos"] == ["encargo"] and len(c.enc()) == 1 and not _enviados_grupo(c)
    c.falla_envio = None
    _ciclo()
    db.bandeja([])
    assert len(c.enc()) == 1 and len(c.mod.llamadas) == 1
    assert [x["cita"] for x in _enviados_grupo(c)] == [m["MsgID"]]
    assert _est(c)["casos"][caso["id"]]["estado"] == "hecho"


def test_si_la_respuesta_ya_salio_no_va_el_acuse(c):
    _pregunta(c)
    c.mod.defecto = ENCARGO
    c.falla_envio = (1, {}, "websocket: not connected")
    _ciclo()
    caso = next(iter(_est(c)["casos"].values()))
    d = c.e.st.parent.parent / "encargos" / caso["encargo_id"]   # encargo.py ya entregó (paso «texto»)
    d.mkdir(parents=True)
    (d / "estado.json").write_text(json.dumps({"id": caso["encargo_id"], "estado": "terminado", "entregado": ["texto"]}))
    c.falla_envio = None
    out = []
    db.bandeja(out)
    caso = _est(c)["casos"][caso["id"]]
    assert caso["estado"] == "hecho" and caso["aviso_omitido"] == "encargo_entregado" and not _enviados_grupo(c)
    assert len(c.enc()) == 1


def test_lo_de_juan_en_el_grupo_tambien_es_encargo_pero_sin_autorizacion(c):
    c.msg(J_JUAN, "Jerry, explícale a Cristian qué cambiaste en el 515", chat=GT, nombre="Juan", hace_s=400)
    c.mod.defecto = {**ENCARGO, "texto": "Listo, Juan: lo reviso y se lo explico por acá."}
    _ciclo()
    [a] = c.enc()
    assert "--de-juan" not in a and _opt(a, "--quien").startswith("Juan (approver, en el grupo")
    assert "de forma técnica" in _opt(a, "--texto") and not c.e.posts(C_JUAN)


def test_en_seco_muestra_el_encargo_sin_lanzarlo(c, monkeypatch):
    _pregunta(c)
    c.mod.defecto = ENCARGO
    antes = (c.e.st / "wa-grupos-estado.json").read_text()
    out = []
    monkeypatch.setattr(db, "_SECO", [True])
    db.pasada(db.Ctx(out, seco=True, rever=30))
    assert len(c.mod.llamadas) == 1 and not c.enc() and not c.envios
    assert any("haría: encargo «Explicar el arreglo de Funnelchat#505» para Cristian Ruiz" in x for x in out)
    assert any("haría: WhatsApp al grupo" in x and "Ya lo reviso, Cristian" in x for x in out)
    assert (c.e.st / "wa-grupos-estado.json").read_text() == antes


# ---------------------------------------------------------------- quién puede: validación

def _entrada(en_personas=True, modo="reportes", te_nombran=True):
    return {"autor": {"nombre": "Cristian Ruiz", "rol": "dev", "en_personas": en_personas}, "grupo": {"modo": modo},
            "te_nombran": te_nombran, "ficha": {"reportes_del_grupo": []}, "issues_recientes": []}


def test_validar_encargo_solo_de_alguien_registrado(g):
    assert db._wg_validar(ENCARGO, _entrada(), set()) == ""
    assert "no está registrado" in db._wg_validar(ENCARGO, _entrada(en_personas=False), set())
    assert "solo si te nombran" in db._wg_validar(ENCARGO, _entrada(modo="equipo", te_nombran=False), set())
    assert db._wg_validar(ENCARGO, _entrada(modo="equipo", te_nombran=True), set()) == ""
    assert "falta el pedido" in db._wg_validar({**ENCARGO, "encargo": " "}, _entrada(), set())
    assert "titulo" in db._wg_validar({**ENCARGO, "titulo": "x" * 81}, _entrada(), set())
    assert "titulo" in db._wg_validar({**ENCARGO, "titulo": "Explicar\n\nLo pidió: Juan"}, _entrada(), set())
    assert "acuse" in db._wg_validar({**ENCARGO, "texto": ""}, _entrada(), set())
    assert "acuse" in db._wg_validar({**ENCARGO, "texto": "x" * 221}, _entrada(), set())
    assert db._wg_validar({**ENCARGO, "texto": "Lo dejo en ~/encargos"}, _entrada(), set()) != ""
    assert db._wg_validar({**ENCARGO, "encargo": "usa ghp_" + "a" * 30}, _entrada(), set()) != ""


def test_normalizar_sin_ficha_es_pasar_a_juan(g):
    cfg = db.wg_config()
    d = db._wg_normalizar(ENCARGO, cfg, {"conocido": True, "msgs": []})
    assert d["accion"] == "encargo" and d["titulo"] == ENCARGO["titulo"] and d["encargo"] == ENCARGO["encargo"]
    assert db._wg_normalizar(ENCARGO, cfg, {"conocido": False, "msgs": []})["accion"] == "pasar_a_juan"


def test_alguien_sin_ficha_no_puede_pedir_un_encargo(c):
    c.msg(J_ANONIMO, PREGUNTA, chat=GT, nombre="Cristian Ruiz", hace_s=400, quoted_msg_id=c.listo["MsgID"])
    c.mod.cola = [ENCARGO, A_JUAN]
    _ciclo()
    assert c.mod.entrada()["autor"]["en_personas"] is False
    assert "no está registrado" in c.mod.llamadas[1][0]   # el encargo se rechazó y se pidió de nuevo
    assert not c.enc() and c.e.posts(C_JUAN)
    assert [x["texto"] for x in _enviados_grupo(c)] == ["👀 Ya lo vi, Cristian. Listo, ya lo anoté."]


def test_un_encargo_decidido_de_alguien_sin_ficha_no_se_lanza(c):
    """Por si una decisión «encargo» llega igual (estado editado a mano o una versión vieja): al ejecutarla se vuelve a mirar."""
    c.msg(J_ANONIMO, PREGUNTA, chat=GT, nombre="Laura", hace_s=400)
    c.mod.defecto = A_JUAN
    db.bandeja([])
    est = _est(c)
    [cid] = est["casos"]
    est["casos"][cid].update(estado="decidido", decidido_at=int(time.time()), dec={**ENCARGO, "por": "modelo"})
    (c.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    out = []
    db.bandeja(out)
    assert not c.enc() and c.e.posts(C_JUAN) and any("no está en personas.json" in x for x in out)


# ---------------------------------------------------------------- topes e interruptor

def test_tope_por_grupo_pasa_a_juan(c):
    est = _est(c)
    est["encargos"] = {GT: [time.strftime("%Y-%m-%d %H:%M")] * db.WG_ENCARGOS_DIA}
    (c.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    _pregunta(c)
    c.mod.defecto = ENCARGO
    out = _ciclo()
    assert not c.enc() and any("ya van 10 encargos hoy desde este grupo" in x for x in out)
    assert "ya van 10 encargos hoy" in c.e.posts(C_JUAN)[-1][1]["content"]
    assert [x["texto"] for x in _enviados_grupo(c)] == ["👀 Ya lo vi, Cristian. Listo, ya lo anoté."]


def test_tope_por_persona_cuenta_tambien_sus_encargos_por_dm(c):
    hoy = time.strftime("%Y-%m-%d %H:%M")
    est = _est(c)
    est["encargos"] = {"p:1000000000000000309": [hoy] * (db.ENCARGOS_DIA - 1)}
    (c.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    st = leer(c.e, "dm-bandeja")
    st["encargos"] = {f"wa:{CRIS_LID}": [hoy]}   # uno que pidió por su WhatsApp
    (c.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    _pregunta(c)
    c.mod.defecto = ENCARGO
    out = _ciclo()
    assert not c.enc() and any(f"ya pidió {db.ENCARGOS_DIA} encargos hoy" in x for x in out)
    st["encargos"] = {}
    (c.e.st / "dm-bandeja.json").write_text(json.dumps(st))
    assert db._wg_encargo_no(ctx(), {"conocido": True, "uid": "1000000000000000309", "grupo": GT, "rol": "dev"}) == ""


def test_con_el_interruptor_vuelve_a_lo_de_antes(c):
    (c.e.st / "wa-grupos-encargos-off").write_text("")
    assert "encargo" not in db.reglas_grupos() and db.reglas_grupos() is not db.REGLAS_GRUPOS
    assert ('- "pasar_a_juan": clientes, pagos, cuentas, accesos, prioridades, decisiones, y preguntas que la ficha no '
            'contesta.') in db.reglas_grupos()
    _pregunta(c)
    c.mod.cola = [ENCARGO, A_JUAN]
    _ciclo()
    assert c.mod.llamadas[0][1]["reglas"] == db.reglas_grupos()
    assert "apagados" in c.mod.llamadas[1][0]
    assert not c.enc() and c.e.posts(C_JUAN)
    assert [x["texto"] for x in _enviados_grupo(c)] == ["👀 Ya lo vi, Cristian. Listo, ya lo anoté."]


def test_interruptor_puesto_despues_de_decidir(c):
    _pregunta(c)
    c.mod.defecto = ENCARGO
    db.bandeja([])
    db.contestador(ctx())
    assert next(iter(_est(c)["casos"].values()))["dec"]["accion"] == "encargo"
    (c.e.st / "wa-grupos-encargos-off").write_text("")
    db.bandeja([])
    assert not c.enc() and c.e.posts(C_JUAN)
    assert next(iter(_est(c)["casos"].values()))["dec"]["accion"] == "pasar_a_juan"


def test_sin_interruptor_el_prompt_es_el_mismo_objeto(g):
    assert db.reglas_grupos() is db.REGLAS_GRUPOS
    for nuevo, antes in db._WG_SIN_ENCARGO:
        assert db.REGLAS_GRUPOS.count(nuevo) == 1 and "encargo" in nuevo and "encargo" not in antes
    assert "Si «en_personas» es false, nunca \"encargo\"" in db.REGLAS_GRUPOS


# ---------------------------------------------------------------- encargo.py: la entrega en un grupo

def _grupos(e, **extra):
    (e.st / "wa-grupos.json").write_text(json.dumps({"grupos": {
        GT: {"nombre": "Chat Funnelchat (temporal)", "modo": "reportes"}, GE: {"nombre": "FUNNELCHAT - EQUIPO", "modo": "equipo"},
        GC: {"nombre": "Funnelchat Team", "modo": "contexto"}, **extra}}))


def _ns(**kw):
    base = dict(titulo="Explicar el arreglo", texto="Pedido de Cristian Ruiz (dev) en el grupo.", archivo=None,
                para=f"wa:{GT}", cita="WA0009", cita_de=CRIS_LID, quien="Cristian Ruiz (dev, en el grupo)",
                prioridad=True, de_juan=False, clave=None)
    return argparse.Namespace(**{**base, **kw})


@pytest.fixture
def eg(e, en):
    """encargo.py como módulo con el mismo state/ que la bandeja (wa-grupos.json con un grupo de cada modo)."""
    en.STATE = e.st
    _grupos(e)
    en.e = e
    return en


def test_nuevo_para_un_grupo_guarda_la_cita_y_avisa_que_lo_ven_todos(eg, capsys):
    eg.nuevo(_ns())
    eid = capsys.readouterr().out.strip()
    st = json.loads((eg.BASE / eid / "estado.json").read_text())
    assert st["para"] == f"wa:{GT}" and st["cita"] == "WA0009" and st["cita_de"] == CRIS_LID and st["de_juan"] is False
    md = (eg.BASE / eid / "ENCARGO.md").read_text()
    assert "La entrega va al grupo de WhatsApp «Chat Funnelchat (temporal)»" in md and "la ven todos" in md
    assert "Autorización de Juan: NO" in md
    r = eg.reglas_de(st)
    assert r.startswith(eg.REGLAS) and "=== ENTREGA EN UN GRUPO DE WHATSAPP ===" in r and "MODO OPERADOR (encargo" not in r


@pytest.mark.parametrize("kw,interruptor", [
    ({"para": "wa:120363000000000099@g.us"}, None),        # un grupo que no está en wa-grupos.json
    ({"para": f"wa:{GC}"}, None),                            # de contexto: no se le escribe
    ({}, "wa-grupos-off"),                                   # grupos apagados
    ({}, "wa-grupos-encargos-off"),                          # encargos de los grupos apagados
    ({"de_juan": True}, None),                               # lo de un grupo nunca va «de Juan»
    ({"cita_de": "Cristian; rm -rf"}, None),                 # --cita-de: solo un JID
])
def test_nuevo_para_un_grupo_rechazado(eg, kw, interruptor):
    if interruptor:
        (eg.e.st / interruptor).write_text("")
    with pytest.raises(SystemExit):
        eg.nuevo(_ns(**kw))
    assert not eg.lanzados


def test_nuevo_para_un_grupo_no_desde_dentro_de_un_encargo(eg, monkeypatch):
    monkeypatch.setenv("JERRY_ENCARGO", "1118-000000-otro")
    with pytest.raises(SystemExit):
        eg.nuevo(_ns())
    assert not eg.lanzados


def test_un_dm_no_cambia(eg, capsys):
    eg.nuevo(_ns(para="wa:573001112233@s.whatsapp.net"))
    eid = capsys.readouterr().out.strip()
    st = json.loads((eg.BASE / eid / "estado.json").read_text())
    assert "cita_de" not in st and eg.reglas_de(st) == eg.REGLAS
    assert "grupo de WhatsApp" not in (eg.BASE / eid / "ENCARGO.md").read_text()


def _entrega(eg, texto, archivos=(), **st):
    d = eg.BASE / "1118-160000-explicar"
    d.mkdir(parents=True, exist_ok=True)
    rutas = []
    for nombre, tam in archivos:
        p = d / nombre
        p.write_bytes(b"x" * tam)
        rutas.append(str(p))
    (d / "ENTREGA.json").write_text(json.dumps({"texto": texto, "archivos": rutas}, ensure_ascii=False))
    return d, {"id": d.name, "para": f"wa:{GT}", "cita": "WA0009", "cita_de": CRIS_LID, **st}


@pytest.fixture
def wa(monkeypatch):
    """wacli falso para encargo.py: anota cada comando y devuelve un id."""
    llamadas = []

    def run(a, escribe=False, timeout=60):
        llamadas.append([str(x) for x in a])
        return 0, {"success": True, "data": {"id": f"3EB0{len(llamadas):06d}"}}, ""
    monkeypatch.setattr(db, "_wacli", run)
    monkeypatch.setattr(db, "wa_vivo", lambda: True)
    return llamadas


def test_entrega_en_el_grupo_citando_y_sin_datos_privados(eg, wa):
    texto = ("Cristian, el error venía de que cada chat abierto pedía la bandeja completa. En " + PR + " se cancela el pedido "
             "anterior. El cliente (cliente@gmail.com, +57 300 555 0001) lo vio en https://otro.example/x. Notas en ~/encargos/x.")
    d, st = _entrega(eg, texto, archivos=[("diagrama.png", 1000), ("captura.png", eg.GRUPO_ARCHIVO_MAX + 1)])
    r = eg.entregar(d, st)
    [txt, arch] = wa
    assert txt[:2] == ["send", "text"] and f"--to={GT}" in txt and "--reply-to=WA0009" in txt
    assert f"--reply-to-sender={CRIS_LID}" in txt
    msg = next(x for x in txt if x.startswith("--message="))
    assert PR in msg and "cada chat abierto" in msg
    assert "gmail" not in msg and "555 0001" not in msg and "otro.example" not in msg and "~/encargos" not in msg
    assert arch[:2] == ["send", "file"] and f"--to={GT}" in arch and any(x.endswith("diagrama.png") for x in arch)
    assert r == "entregado (sin captura.png: pasa de 5 MB)"   # revisión: en un grupo solo van imágenes, y chicas
    est = json.loads((eg.e.st / "wa-grupos-estado.json").read_text())
    assert len(est["envios"][GT]) == 2 and est["propios"] == ["3EB0000001"] and est["textos"][0].startswith("Cristian, el error")
    assert eg.entregar(d, st).startswith("entregado") and len(wa) == 2   # idempotente: no repite el texto ni el archivo


@pytest.mark.parametrize("modo,interruptor", [("contexto", None), (None, None), ("reportes", "wa-grupos-off"),
                                              ("reportes", "wa-grupos-encargos-off")])
def test_entrega_en_un_grupo_no_autorizado_no_sale(eg, wa, modo, interruptor):
    grupos = {GT: {"nombre": "Chat Funnelchat (temporal)", "modo": modo}} if modo else {}   # sin modo: ya no está en la lista
    (eg.e.st / "wa-grupos.json").write_text(json.dumps({"grupos": grupos}))
    if interruptor:
        (eg.e.st / interruptor).write_text("")
    d, st = _entrega(eg, "Te explico: …")
    r = eg.entregar(d, st)
    assert not wa and ("no entregué" in r)


def test_entrega_con_algo_que_parece_un_secreto(eg, wa):
    d, st = _entrega(eg, "Usé el token ghp_" + "a" * 36 + " para mirar el PR.")
    r = eg.entregar(d, st)
    msg = next(x for x in wa[0] if x.startswith("--message="))
    assert "ghp_" not in msg and r == "entregado (le quité algo que parecía un secreto)"


def test_entrega_por_dm_sigue_igual(eg, wa):
    pe = leer(eg.e, "personas")
    pe[ANA]["whatsapp"] = ["+57 300 111 2233"]
    (eg.e.st / "personas.json").write_text(json.dumps(pe))
    d, st = _entrega(eg, "Listo, acá está.", para="wa:573001112233@s.whatsapp.net", cita="WA1")
    st.pop("cita_de")
    assert eg.entregar(d, st) == "entregado"
    [txt] = wa
    assert "--reply-to=WA1" in txt and not any(x.startswith("--reply-to-sender") for x in txt)


def test_prs_de_un_encargo_de_grupo_prometen_el_aviso_citando_en_el_grupo(eg):
    d, st = _entrega(eg, "Abrí el PR.", quien="Cristian Ruiz (dev, en el grupo de WhatsApp «Chat Funnelchat (temporal)»)",
                     creado_at=int(time.time()))
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "Abrí el PR.", "archivos": [], "prs": [
        {"clave": "Funnelchat#600", "pr": "https://github.com/Funnelchat20/Funnelchat/pull/601", "al_terminar": "ya anda"}]}))
    assert eg.anotar_prs(d, st)
    v = json.loads(eg.AVISOS.read_text())["Funnelchat#600"]
    assert v["jid"] == GT and v["reply_to"] == "WA0009" and v["reply_to_de"] == CRIS_LID and v["nombre"] == "Cristian"
