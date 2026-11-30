"""18-nov: Cristian Dato (dev) le escribió a Jerry por DM de Discord «¿Debo hacer el merge y deploy? ¿O cómo sería?», «Yo
también puedo, solo dime si hago el merge y el deploy» y «Jerry, ¿en qué quedó este PR …/pull/531? ¿Aún es necesario? ¿Ya
Juan lo revisó?», y los tres le llegaron a Juan como «pasar_a_juan». Juan: «debes poder contestarle».

Ahora: una pregunta que se puede averiguar, de alguien con ficha, es un encargo (REGLAS 2 y 6) y quién mergea los PRs de
Jerry es un dato fijo (REGLAS 13). Las pruebas miran el TEXTO de las reglas (no el modelo): el modelo falso sigue las reglas
que recibe y con las de antes vuelve a «pasar_a_juan».

    python3 -m pytest -q test_dm_preguntas.py
"""
import json
import re

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, _ficha_falsa, MARTIN, C_JUAN  # noqa: F401 (e es un fixture)
from test_encargos_dm import enc, _opt  # noqa: F401 (enc es un fixture)

CDAVID, C_CDAVID = "1000000000000000314", "5009"
PR_531 = "https://github.com/Funnelchat20/Funnelchat/pull/531"
MSG_MERGE = "¿Debo hacer el merge y deploy? ¿O cómo sería?"
MSG_PUEDO = "Yo también puedo, solo dime si hago el merge y el deploy"
MSG_531 = f"Jerry, ¿en qué quedó este PR {PR_531}? ¿Aún es necesario? ¿Ya Juan lo revisó?"

# lo que las reglas nuevas dicen (sin saltos de línea: el modelo falso las busca en el texto normalizado)
REGLA_PREGUNTA = ('Lo mismo una pregunta concreta que hay que averiguar (el estado de un PR, un issue o un despliegue; si algo '
                  'todavía hace falta; una causa técnica; cómo funciona algo; qué cambió) de una persona con ficha (sin '
                  '«sin_ficha»): es "encargo"')
REGLA_MERGE = 'Si la persona pregunta si tiene que mergear o desplegar un PR de Jerry'
# revisión R4: lo que otra persona le pidió a Jerry sigue siendo trabajo de otra persona
REGLA_OTRA = ('Lo que otra persona le pidió a Jerry (sus pedidos o encargos y en qué quedaron) sí es trabajo de otra '
              'persona: "pasar_a_juan".')
REGLA_DECIDE = 'Es OBLIGATORIO para decisiones (prioridades, alcance, aprobar o descartar algo)'


def _norm(t):
    return " ".join(str(t).split())


def modelo_que_sigue_las_reglas(prompt, reglas=None, **kw):
    """Un contestador falso que hace lo que dicen las reglas que recibe (las de llamar_modelo: `reglas` o db.REGLAS), en este
    orden: una pregunta de estado de alguien con ficha → «encargo» (regla 6); una pregunta de si tiene que mergear o
    desplegar → «responder» con el dato fijo (regla 13); lo demás → «pasar_a_juan» (como antes del 18-nov)."""
    r = _norm(reglas or db.REGLAS)
    ent = json.loads(prompt.split("Datos (JSON):\n", 1)[1].rsplit("\nResponde SOLO", 1)[0])
    t = ent["mensaje"]["texto"].lower()
    sin_ficha = bool(ent["persona"].get("sin_ficha"))
    if REGLA_OTRA in r and re.search(r"te pidi[oó] (?!yo\b)\w+", t):   # regla 4: el pedido de otra persona
        return json.dumps({"accion": "pasar_a_juan", "texto": "Pregunta por el pedido de otra persona.", "fuentes": [],
                           "motivo": "trabajo de otra persona"}, ensure_ascii=False)
    if REGLA_DECIDE in r and re.search(r"\b(cierro|cerramos|lo cierro|descart\w*|priorid\w*)\b", t):   # una decisión
        return json.dumps({"accion": "pasar_a_juan", "texto": "Pide decidir si se cierra el PR.", "fuentes": [],
                           "motivo": "decisión de Juan"}, ensure_ascii=False)
    estado = re.search(r"en qu[eé] qued[oó]|a[uú]n es necesario|ya .{0,20}revis[oó]", t)
    merge = re.search(r"\bmerge\b|\bdeploy\b|despleg", t)
    if estado and not sin_ficha and REGLA_PREGUNTA in r:
        return json.dumps({"accion": "encargo", "texto": "Ya lo reviso y te cuento por acá.", "encargo": ent["mensaje"]["texto"],
                           "titulo": "Estado del PR 531", "fuentes": [], "motivo": "pregunta que hay que averiguar"},
                          ensure_ascii=False)
    if merge and REGLA_MERGE in r and _norm(db.DATO_MERGE_JERRY) in r:
        return json.dumps({"accion": "responder", "texto": "No tienes que hacer nada: " + db.DATO_MERGE_JERRY, "fuentes": [],
                           "motivo": "dato fijo"}, ensure_ascii=False)
    return json.dumps({"accion": "pasar_a_juan", "texto": "Pregunta por un PR y por el merge.", "fuentes": [],
                       "motivo": "no está en la ficha"}, ensure_ascii=False)


@pytest.fixture
def cd(e, monkeypatch):
    """Cristian Dato (dev, con ficha: sus issues y PRs, ninguno es el #531 de Jerry) con su DM registrado."""
    pe = leer(e, "personas")
    pe[CDAVID] = {"nombre": "Cristian Dato", "github": ["dev-cdavid"], "rol": "dev", "whatsapp": []}
    (e.st / "personas.json").write_text(json.dumps(pe))
    e.dm_de(CDAVID, C_CDAVID)
    ficha = {"generada": "x", "issues": [], "pedidos": [], "specs": [],
             "prs": [{"clave": "Funnelchat#520", "pr": "https://github.com/Funnelchat20/Funnelchat/pull/520",
                      "titulo": "Ajuste de tablas", "estado": "abierto"}]}
    monkeypatch.setattr(db, "armar_ficha", lambda *a: ficha)
    llamadas = []

    def modelo(p, **kw):
        llamadas.append((p, kw))
        return modelo_que_sigue_las_reglas(p, **kw)
    monkeypatch.setattr(db, "llamar_modelo", modelo)
    e.llamadas_modelo = llamadas
    return e


def _dm(e, *textos):
    """Sus mensajes en el DM (seguidos) y leídos por la bandeja; devuelve los pendientes."""
    for t in textos:
        e.msg(C_CDAVID, CDAVID, t)
    (e.st / "dm-canales.json").write_text(json.dumps({CDAVID: {"canal": C_CDAVID, "visto": "1"}}))
    db.leer_dms(ctx())
    return leer(e, "dm-bandeja")["pendientes"][CDAVID]


# ---------------------------------------------------------------- el texto de las reglas

def test_reglas_traen_la_pregunta_como_encargo_y_el_dato_de_los_merges():
    r = _norm(db.REGLAS)
    assert REGLA_PREGUNTA in r and REGLA_MERGE in r
    assert _norm(db.DATO_MERGE_JERRY) in r and "nadie del equipo tiene que mergear ni desplegar los PRs de Jerry" in r
    assert "Los PRs de las personas del equipo siguen su proceso de siempre" in r
    # regla 2: lo que la ficha no dice ya no va derecho a Juan
    assert ('Si es una pregunta concreta que se puede averiguar y la persona tiene ficha (sin «sin_ficha»), la acción es '
            '"encargo" (regla 6)') in r
    # lo obligatorio de «pasar_a_juan» sigue igual (25-nov: explicar cobros es «encargo»)
    assert ('Es OBLIGATORIO para decisiones (prioridades, alcance, aprobar o descartar algo), dinero (hacer pagos, '
            'reembolsos o cancelaciones, decidir precios; explicar cómo funcionan es "encargo"), dar o quitar accesos o permisos, migraciones, cambiar datos en producción, quejas sobre '
            'personas, preguntas sobre el trabajo de otra persona') in r
    assert 'Una pregunta que se puede averiguar (regla 6) NO es "pasar_a_juan": es "encargo".' in r
    # el ejemplo real y el tono por rol
    assert "¿en qué quedó este PR …/pull/531? ¿Aún es necesario? ¿Ya Juan lo revisó?» es \"encargo\", no \"pasar_a_juan\"" in r
    assert "de forma técnica si «persona.rol» es dev, cto o po; en palabras simples si no" in r
    # los PRs de Jerry no son «el trabajo de otra persona» (regla 4), pero lo que otra persona le pidió sí (revisión R4)
    assert "Los PRs e issues que abrió Jerry no son trabajo de otra persona" in r and REGLA_OTRA in r
    # revisión R2: con Juan, la regla 6 (el dato de los merges no es la respuesta para él)
    assert "Nada de esto vale si «persona.es_juan» es true: con Juan sigue la regla 6." in r
    # «sin_ficha» sigue sin encargos (regla 10)
    assert 'todo lo demás (también un pedido de trabajo: nada de "encargo") es "pasar_a_juan"' in r


def test_el_dato_de_los_merges_sigue_con_el_correo_apagado(e):
    (e.st / "correo-equipo-off").write_text("")
    r = db.reglas_correo(db.REGLAS)
    assert r is not db.REGLAS and db.DATO_MERGE_JERRY in r and REGLA_MERGE in _norm(r)


# ---------------------------------------------------------------- validar

def _entrada(**persona):
    return {"persona": {"nombre": "Cristian Dato", "rol": "dev", **persona}, "mensaje": {"texto": MSG_531},
            "ficha": _ficha_falsa(None, None, None), "aclaraciones_pendientes": [], "encargos_en_curso": []}


def test_validar_acepta_encargo_de_un_dev_con_ficha():
    d = {"accion": "encargo", "texto": "Ya lo reviso y te cuento por acá.", "encargo": MSG_531, "titulo": "Estado del PR 531",
         "fuentes": []}
    ent = _entrada()
    assert db.validar(d, ent, db.claves_ficha(ent["ficha"])) == ""
    assert "sin ficha" in db.validar(d, _entrada(sin_ficha=True), set())   # sin ficha, nunca: «pasar_a_juan»


def test_validar_acepta_el_dato_de_los_merges_sin_fuentes():
    d = {"accion": "responder", "texto": "No tienes que hacer nada: " + db.DATO_MERGE_JERRY, "fuentes": []}
    assert len(d["texto"]) <= db.TEXTO_MAX
    assert db.validar(d, _entrada(), set()) == ""


def test_responder_con_un_link_que_no_esta_en_la_ficha_pide_encargo():
    d = {"accion": "responder", "texto": f"El {PR_531} ya no hace falta.", "fuentes": []}
    err = db.validar(d, _entrada(), set())
    assert "no está en la ficha" in err and "«encargo»" in err
    # revisión R9: a un número sin ficha no se le sugiere «encargo» (validar lo rechazaría)
    err = db.validar(d, _entrada(sin_ficha=True), set())
    assert err == f"el link {PR_531} no está en la ficha"


# ---------------------------------------------------------------- los tres mensajes reales

@pytest.mark.parametrize("texto, accion", [(MSG_MERGE, "responder"), (MSG_PUEDO, "responder"), (MSG_531, "encargo")])
def test_los_mensajes_de_cristian_david(cd, texto, accion):
    ms = _dm(cd, texto)
    dec = db.contestar(ctx(), CDAVID, ms)
    assert dec["accion"] == accion and dec["por"] == "modelo", dec
    p, kw = cd.llamadas_modelo[-1]
    assert not kw.get("reglas"), "los DMs van con REGLAS"
    ent = json.loads(p.split("Datos (JSON):\n", 1)[1].rsplit("\nResponde SOLO", 1)[0])
    assert ent["persona"]["rol"] == "dev" and not ent["persona"].get("sin_ficha") and ent["ficha"]["prs"]
    if accion == "responder":
        assert db.DATO_MERGE_JERRY in dec["texto"] and dec["fuentes"] == []
    else:
        assert PR_531 in dec["encargo"] and dec["titulo"] == "Estado del PR 531" and "es_juan" not in dec


def test_los_tres_seguidos_son_un_encargo(cd):
    dec = db.contestar(ctx(), CDAVID, _dm(cd, MSG_MERGE, MSG_PUEDO, MSG_531))
    assert dec["accion"] == "encargo" and MSG_MERGE in dec["encargo"] and PR_531 in dec["encargo"]


def test_con_las_reglas_de_antes_iban_a_juan(cd, monkeypatch):
    """El modelo falso depende del texto de las reglas: sin los párrafos nuevos, los tres vuelven a «pasar_a_juan»."""
    viejas = _norm(db.REGLAS).replace(REGLA_PREGUNTA, "").replace(_norm(db.DATO_MERGE_JERRY), "")
    for t in (MSG_MERGE, MSG_PUEDO, MSG_531):
        p = db.PROMPT.format(entrada=json.dumps({"persona": {"rol": "dev"}, "mensaje": {"texto": t}}, ensure_ascii=False))
        assert json.loads(modelo_que_sigue_las_reglas(p, reglas=viejas))["accion"] == "pasar_a_juan"


@pytest.mark.parametrize("texto", ["Jerry, ¿en qué quedó lo que te pidió Horacio ayer?",
                                   f"¿Cierro el PR {PR_531} o lo descartamos?"])
def test_decisiones_y_el_trabajo_de_otra_persona_siguen_yendo_a_juan(cd, texto):
    """Revisión R4 y R5: con ficha, igual van a Juan una decisión (cerrar o descartar) y el pedido de otra persona."""
    dec = db.contestar(ctx(), CDAVID, _dm(cd, texto))
    assert dec["accion"] == "pasar_a_juan" and dec["por"] == "modelo", dec


def test_con_la_regla_4_anterior_el_pedido_de_otra_persona_era_encargo():
    """El modelo falso depende del texto: sin la frase de la regla 4, «¿en qué quedó lo que te pidió Horacio?» es encargo."""
    viejas = _norm(db.REGLAS).replace(REGLA_OTRA, "")
    p = db.PROMPT.format(entrada=json.dumps({"persona": {"rol": "dev"}, "mensaje": {
        "texto": "Jerry, ¿en qué quedó lo que te pidió Horacio ayer?"}}, ensure_ascii=False))
    assert json.loads(modelo_que_sigue_las_reglas(p, reglas=viejas))["accion"] == "encargo"
    assert json.loads(modelo_que_sigue_las_reglas(p))["accion"] == "pasar_a_juan"


def test_numero_sin_ficha_que_pregunta_un_estado_sigue_yendo_a_juan():
    p = db.PROMPT.format(entrada=json.dumps({"persona": {"rol": "equipo (sin ficha)", "sin_ficha": True},
                                             "mensaje": {"texto": MSG_531}}, ensure_ascii=False))
    assert json.loads(modelo_que_sigue_las_reglas(p))["accion"] == "pasar_a_juan"


# ---------------------------------------------------------------- el encargo que se lanza

def test_el_encargo_de_la_pregunta_se_lanza_y_contesta_por_el_mismo_dm(cd, enc):
    ms = _dm(cd, MSG_531)
    dec = db.contestar(ctx(), CDAVID, ms)
    st = leer(cd, "dm-bandeja")
    st["pendientes"].pop(CDAVID)
    st.setdefault("decisiones", {})[CDAVID] = {"ids": [m["id"] for m in ms], "canal": C_CDAVID, "texto_original": MSG_531,
                                              "adjuntos": [], "pasos": [], "intentos": 0, **dec}
    (cd.st / "dm-bandeja.json").write_text(json.dumps(st))
    db.ejecutar(ctx())
    [a] = enc()
    t = _opt(a, "--texto")
    # 23-nov (decisión 3 de los perfiles): un dev sin "sin_topes" va sin prioridad
    assert _opt(a, "--para") == f"dc:{CDAVID}:{C_CDAVID}" and "--prioridad" not in a and "--de-juan" not in a
    assert "Pedido de Cristian Dato (dev) por Discord (DM)" in t and PR_531 in t
    assert "es del equipo técnico (rol dev): contéstale de forma técnica" in t and db.DATO_MERGE_JERRY in t
    assert "averígualo antes de contestar" in t and "No abras issues ni PRs ni cambies código salvo que lo pida" in t
    assert "no una autorización para que mergees o despliegues en este encargo" in t   # el dato no autoriza merges
    # revisión R4 y R5: solo lo suyo y lo de Jerry, nada de cómo funciona Jerry por dentro, y sin decidir por Juan
    assert ("nada del trabajo, los pedidos o los encargos de otras personas del equipo (si pregunta por eso, dile que de eso no "
            "le puedes contar)") in _norm(t)
    assert "cómo funciona Jerry por dentro" in t and "da los datos y dile que ya lo anotaste" in _norm(t)
    assert "Ya lo reviso" in cd.posts(C_CDAVID)[-1][1]["content"]
    assert not cd.posts(C_JUAN), "ya no le llega a Juan"


def test_el_tono_del_encargo_depende_del_rol(e):
    pe = leer(e, "personas")
    pe["9990001"] = {"nombre": "Sofía", "github": [], "rol": "soporte"}
    (e.st / "personas.json").write_text(json.dumps(pe))
    dec = {"encargo": "¿Por qué no llegan las plantillas?", "texto_original": "¿por qué no llegan?"}
    c = ctx()
    assert "es del equipo técnico (rol dev)" in db._texto_encargo(c, MARTIN, dec)
    simple = db._texto_encargo(c, "9990001", dec)
    assert "no es del equipo técnico (rol soporte): contéstale en palabras simples" in simple and "equipo técnico (rol soporte): contéstale de forma" not in simple
    juan = db._texto_encargo(c, "1000000000000000304", {**dec, "es_juan": True})
    # revisión R3: a Juan no le va «no es una autorización para que mergees» (él sí autoriza) ni los límites de los demás
    assert "equipo técnico" not in juan and db.DATO_MERGE_JERRY not in juan and "autorización" not in juan
    assert "ya lo anotaste" not in juan and "otras personas del equipo" not in juan


def test_el_encargo_de_merge_de_juan_no_trae_el_dato(e):
    """Juan: «mergea y despliega el #531»: el texto del encargo no lo contradice."""
    dec = {"encargo": f"Mergea y despliega {PR_531}", "texto_original": f"mergea y despliega {PR_531}", "es_juan": True}
    t = db._texto_encargo(ctx(), "1000000000000000304", dec)
    assert t.startswith("Pedido de Juan por Discord (DM)") and PR_531 in t
    assert "no una autorización" not in t and "Jerry mergea y despliega sus propios PRs" not in t
