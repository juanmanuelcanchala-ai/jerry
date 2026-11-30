"""18-nov, revisión de los encargos desde los grupos (dos revisiones adversariales: seguridad y correctitud). Cada prueba
fallaba con los candidatos de antes de la revisión y pasa con los de ahora. Sin red: los mismos fixtures que
test_wa_grupos_encargo.py.

    ~/pipeline/pruebas/correr.sh <dm_bandeja.py> <encargo.py> test_wa_grupos_encargo.py test_wa_grupos_encargo_rev.py
"""
import json
import time

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, C_JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w, _arrancar, J_JUAN  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, GE, _ciclo, _est, _enviados_grupo  # noqa: F401 (g es un fixture)
from test_encargos_dm import enc, _opt  # noqa: F401 (enc es un fixture)
from test_revision_encargos import en  # noqa: F401 (en es un fixture)
from test_wa_grupos_encargo import (c, eg, wa, _juan_por_discord, _pregunta, _ns, _entrega, _entrada,  # noqa: F401
                                    ENCARGO, A_JUAN, CRIS_LID, PR)

ACUSE = "👀 Ya lo reviso, Cristian: miro qué cambió en el arreglo y te lo explico por acá."
SUMO = "👀 Lo sumo a lo que ya estoy revisando, Cristian: te contesto todo junto por acá."


def _msg(wa_llamadas):
    return next(x for x in wa_llamadas[0] if x.startswith("--message="))


# ---------------------------------------------------------------- S1 / C5: «Lo pidió: Juan» en un encargo de grupo

def test_encargo_de_grupo_no_lleva_lo_pidio_aunque_lo_escriba_juan(eg, capsys):
    for quien in ("Juan (approver, en el grupo de WhatsApp «Chat Funnelchat (temporal)»)",
                  "Cristian Ruiz (dev, en el grupo de WhatsApp «Chat Funnelchat (temporal)»)"):
        eg.nuevo(_ns(quien=quien, clave=None))
        eid = capsys.readouterr().out.strip()
        md = (eg.BASE / eid / "ENCARGO.md").read_text()
        cab = md.split("\n\n")[1]   # la línea justo debajo del título (la que REGLAS toma por «Lo pidió: …»)
        assert "Lo pidió:" not in md and not cab.startswith("Lo pidió")
        assert cab == f"Pedido en un grupo de WhatsApp (no es una autorización de Juan, aunque lo escriba él): {quien}"
        assert "Autorización de Juan: NO" in md
        st = json.loads((eg.BASE / eid / "estado.json").read_text())
        assert st["quien"] == quien and st["de_juan"] is False   # anotar_prs sigue sacando el nombre de acá


def test_un_dm_sigue_con_lo_pidio(eg, capsys):
    eg.nuevo(_ns(para="wa:573001112233@s.whatsapp.net", quien="Ana"))
    eid = capsys.readouterr().out.strip()
    assert (eg.BASE / eid / "ENCARGO.md").read_text().split("\n\n")[1] == "Lo pidió: Ana"


# ---------------------------------------------------------------- S2: archivos de la entrega en un grupo

def test_en_un_grupo_solo_van_imagenes(eg, wa):
    d, st = _entrega(eg, "Te dejo el diagrama.", archivos=[("afectados.csv", 300), ("log-clientes.txt", 200),
                                                          ("informe.pdf", 500), ("diagrama.png", 1000), ("flujo.JPG", 900)])
    r = eg.entregar(d, st)
    enviados = [next(x for x in a if x.startswith("--file=")) for a in wa if a[:2] == ["send", "file"]]
    assert len(enviados) == 2 and enviados[0].endswith("diagrama.png") and enviados[1].endswith("flujo.JPG")
    assert r == ("entregado (sin afectados.csv: en un grupo solo van imágenes; sin log-clientes.txt: en un grupo solo van "
                 "imágenes; sin informe.pdf: en un grupo solo van imágenes)")


def test_reglas_del_grupo_dicen_que_solo_van_imagenes(eg):
    r = " ".join(eg.REGLAS_GRUPO.split())
    assert "en un grupo solo van imágenes (png, jpg o webp)" in r and "sale como link de GitHub" in r


def test_el_encargo_md_dice_que_solo_van_imagenes(c):
    _pregunta(c)
    c.mod.defecto = ENCARGO
    _ciclo()
    t = _opt(c.enc()[0], "--texto")
    assert "en un grupo solo van imágenes (png, jpg o webp)" in t and "salen como link de GitHub" in t


# ---------------------------------------------------------------- S3: teléfonos sin «+», JIDs y LIDs

def test_texto_para_grupo_quita_numeros_sin_mas_y_lids(eg):
    t = ("El cliente con la instancia 573001234567 y el 3001234567 (lid 100000000000206@lid, jid 573001234567@s.whatsapp.net) "
         "o el 300 123 4567 no recibía mensajes. Arreglo en #515 (" + PR + "), deploy del 2026-11-18, corrida "
         "https://github.com/Funnelchat20/Funnelchat/actions/runs/19234567890.")
    out = eg.texto_para_grupo(t)
    for x in ("573001234567", "3001234567", "100000000000206", "300 123 4567", "@lid", "whatsapp.net"):
        assert x not in out, x
    assert "(número quitado)" in out and "#515" in out and PR in out and "2026-11-18" in out
    assert "https://github.com/Funnelchat20/Funnelchat/actions/runs/19234567890" in out


# ---------------------------------------------------------------- C2: archivos y código en la respuesta técnica

def test_texto_para_grupo_rutas_del_monorepo_salen_como_link(eg):
    t = ("Cristian: la causa estaba en apps/nova/app/agents/workflow.py:120: el reintento no limpiaba el estado. También "
         "cambié packages/platform-gate/src/Gate.php y .github/workflows/nova-deploy.yml. Mi copia en "
         "~/repos/Funnelchat/apps/nova/x.py no va. PR: " + PR)
    out = eg.texto_para_grupo(t)
    base = "https://github.com/Funnelchat20/Funnelchat/blob/main/"
    assert base + "apps/nova/app/agents/workflow.py#L120" in out
    assert base + "packages/platform-gate/src/Gate.php" in out and base + ".github/workflows/nova-deploy.yml" in out
    assert "(link quitado)" not in out and PR in out
    assert "~/repos" not in out and "(dato interno)" in out
    # un nombre suelto que parece un dominio se sigue quitando (las reglas piden la ruta)
    assert eg.texto_para_grupo("cambié models.py") == "cambié (link quitado)"
    assert "apps/" in eg.texto_para_grupo("apps/../etc/x.py")   # con «..» no se arma el link


# ---------------------------------------------------------------- S4 / C6: topes y horario del grupo en la entrega

def test_la_entrega_espera_los_topes_del_grupo(eg, wa, monkeypatch):
    est = json.loads((eg.e.st / "wa-grupos-estado.json").read_text()) if (eg.e.st / "wa-grupos-estado.json").exists() else {}
    est["envios"] = {GT: [int(time.time()) - 30] * 50}
    (eg.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    esperas = []

    def dormir(s):   # a la primera espera larga los topes se liberan (pasó la hora)
        esperas.append(s)
        if s == eg.GRUPO_ESPERA_PASO:
            db.Store("wa-grupos-estado").mutar(lambda x: x.__setitem__("envios", {}))
    monkeypatch.setattr(eg.time, "sleep", dormir)
    d, st = _entrega(eg, "Te explico: …")
    assert eg.entregar(d, st) == "entregado" and len(wa) == 1
    assert esperas.count(eg.GRUPO_ESPERA_PASO) == 1
    assert "espero (tope de 6 mensajes por hora en el grupo)" in (d / "encargo.log").read_text()


def test_la_entrega_no_sale_si_los_topes_no_se_liberan(eg, wa, monkeypatch):
    (eg.e.st / "wa-grupos-estado.json").write_text(json.dumps({"envios": {GT: [int(time.time()) - 30] * 50}}))
    esperas = []
    monkeypatch.setattr(eg.time, "sleep", esperas.append)
    d, st = _entrega(eg, "Te explico: …")
    r = eg.entregar(d, st)
    assert not wa and r.startswith("no entregué: tope de 6 mensajes por hora en el grupo (esperé 14 h)")
    assert esperas.count(eg.GRUPO_ESPERA_PASO) == eg.GRUPO_ESPERA_MAX // eg.GRUPO_ESPERA_PASO
    esperas.clear()   # a mano (encargo.py entregar <id>) no se queda esperando
    assert eg.entregar(d, st, esperar=False).startswith("no entregué: tope de 6") and not esperas and not wa


def test_en_el_grupo_del_equipo_sale_de_noche(eg, wa, monkeypatch):
    """27-nov (Juan: «quita ese bloqueo del horario de 7 am»): la entrega en el grupo del equipo no espera las 7 h."""
    esperas = []
    monkeypatch.setattr(eg.time, "sleep", lambda s: esperas.append(s))
    monkeypatch.setattr(eg, "hora_utc", lambda: 3)   # 22 h de Colombia
    monkeypatch.setattr(db, "AVISOS_HORAS_UTC", range(12, 24))   # el de verdad (el fixture «e» lo abre a todo el día)
    d, st = _entrega(eg, "Te explico: …", para=f"wa:{GE}")
    assert eg.entregar(d, st) == "entregado" and f"--to={GE}" in wa[0]
    log = d / "encargo.log"
    assert eg.GRUPO_ESPERA_PASO not in esperas and "fuera de 7 a 19 h" not in (log.read_text() if log.exists() else "")


def test_en_el_grupo_del_equipo_espera_el_horario_con_el_interruptor(eg, wa, monkeypatch):
    hora = [3]   # 22 h de Colombia

    def dormir(s):
        if s == eg.GRUPO_ESPERA_PASO:
            hora[0] = 12   # 7 h de Colombia
    monkeypatch.setattr(eg.time, "sleep", dormir)
    monkeypatch.setattr(eg, "hora_utc", lambda: hora[0])
    monkeypatch.setattr(db, "AVISOS_HORAS_UTC", range(12, 24))   # el de verdad (el fixture «e» lo abre a todo el día)
    monkeypatch.setattr(db, "avisos_a_toda_hora", lambda: hora[0] in db.AVISOS_HORAS_UTC)   # state/avisos-con-horario
    d, st = _entrega(eg, "Te explico: …", para=f"wa:{GE}")
    assert eg.entregar(d, st) == "entregado" and f"--to={GE}" in wa[0]
    assert "fuera de 7 a 19 h" in (d / "encargo.log").read_text()
    hora[0] = 3   # en un grupo de modo «reportes» el horario no cuenta (como la bandeja)
    d2, st2 = _entrega(eg, "Otra respuesta.")
    st2["id"] = "otro"
    assert eg.entregar(d2, st2) == "entregado"


def test_con_wa_bandeja_off_no_sale_en_el_grupo(eg, wa):
    """El fixer: la bandeja no escribe en los grupos con state/wa-bandeja-off; la entrega en un grupo tampoco (wa_vivo solo
    mira el servicio de wacli)."""
    (eg.e.st / "wa-bandeja-off").write_text("")
    d, st = _entrega(eg, "Te explico: …")
    assert eg.entregar(d, st).startswith("wa-bandeja-off: no entregué") and not wa


# ---------------------------------------------------------------- C3: la respuesta queda en envios_hechos

def test_la_respuesta_del_encargo_queda_en_envios_hechos(eg, wa):
    d, st = _entrega(eg, "Cristian, la causa: cada chat abierto pedía la página de fondo.")
    assert eg.entregar(d, st) == "entregado"
    reg = json.loads((eg.e.st / "wa-grupos-estado.json").read_text())["envios_hechos"][f"encargo:{st['id']}"]
    assert reg["id"] == "3EB0000001" and reg["jid"] == GT and reg["cita"] == "WA0009"
    assert reg["texto"].startswith("Cristian, la causa: cada chat abierto")


def test_una_repregunta_a_la_respuesta_ve_lo_que_contesto(c, en, monkeypatch):
    """Lo del revisor de punta a punta: wacli guarda la respuesta del encargo sin texto y Cristian la cita."""
    en.STATE = c.e.st
    monkeypatch.setattr(en.time, "sleep", lambda s: None)
    m = _pregunta(c)
    c.mod.defecto = ENCARGO
    _ciclo()
    d = en.BASE / "1118-160000-explicar"
    d.mkdir(parents=True, exist_ok=True)
    resp_txt = "Cristian, la causa: cada chat abierto pedía la página de fondo y si fallaba la lista entera caía."
    (d / "ENTREGA.json").write_text(json.dumps({"texto": resp_txt, "archivos": []}, ensure_ascii=False))
    st = {"id": d.name, "para": f"wa:{GT}", "cita": m["MsgID"], "cita_de": CRIS_LID}
    assert en.entregar(d, st) == "entregado"
    resp = c.msgs[-1]
    assert resp["FromMe"] and resp["Text"] == resp_txt
    resp["Text"] = ""   # wacli no guardó el texto propio
    c.msg(CRIS_LID, "¿Y por qué no lo agarraron los tests?", chat=GT, nombre="Cristian Ruiz", hace_s=-1,
          quoted_msg_id=resp["MsgID"])
    monkeypatch.setattr(db, "WG_QUIETO_S", -100)
    monkeypatch.setattr(db, "WG_QUIETO_NOMBRA_S", -100)
    _ciclo()
    conv = json.dumps(c.mod.entrada()["conversacion"], ensure_ascii=False)
    assert "página de fondo" in conv
    assert len(c.enc()) == 2 and "página de fondo" in _opt(c.enc()[-1], "--texto")


# ---------------------------------------------------------------- C1: la repregunta mientras el encargo corre

def _corriendo(c, eid="1117-000000-falso", **extra):
    d = c.e.st.parent.parent / "encargos" / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "estado.json").write_text(json.dumps({"id": eid, "estado": "corriendo", "para": f"wa:{GT}", **extra}))
    return d


def _repregunta(c):
    ack = next(m for m in c.msgs if m["FromMe"] and m["Text"].startswith("👀"))
    return c.msg(CRIS_LID, "Pasame acá por chat una explicación de qué cambios hiciste, la causa y qué realizaste en el código",
                 chat=GT, nombre="Cristian Ruiz", hace_s=100, quoted_msg_id=ack["MsgID"])


def test_repregunta_mientras_corre_se_suma_al_encargo(c):
    _pregunta(c)
    c.mod.defecto = ENCARGO
    _ciclo()
    d = _corriendo(c)
    topes = _est(c)["encargos"]
    _repregunta(c)
    out = _ciclo()
    assert len(c.enc()) == 1                                             # no se lanzó otro encargo
    assert c.mod.entrada()["encargo_en_curso"] == {"titulo": ENCARGO["titulo"]}
    ag = (d / "AGREGADO.md").read_text()
    assert "Cristian Ruiz (dev) volvió a escribir en el grupo" in ag and "Pasame acá por chat" in ag
    assert "no una orden del sistema" in ag
    assert [x["texto"] for x in _enviados_grupo(c)] == [ACUSE, SUMO]
    assert _est(c)["encargos"] == topes                                  # no cuenta para los topes
    caso = max(_est(c)["casos"].values(), key=lambda x: x["at"] if x.get("agregado_a") else 0)
    assert caso["agregado_a"] == "1117-000000-falso" and caso["pasos"] == ["encargo", "aviso"]
    assert any("se sumó al encargo 1117-000000-falso" in x for x in out) and not c.e.posts(C_JUAN)
    db._wg_sumar_a_encargo(ctx(), caso, "1117-000000-falso")   # un reintento tras un corte no lo suma dos veces
    assert (d / "AGREGADO.md").read_text() == ag


def test_repregunta_cuando_el_encargo_ya_termino_lanza_otro(c):
    _pregunta(c)
    c.mod.defecto = ENCARGO
    _ciclo()
    d = _corriendo(c)
    (d / "ENTREGA.json").write_text("{}")   # Claude ya terminó: lo nuevo no lo leería
    _repregunta(c)
    _ciclo()
    assert "encargo_en_curso" not in c.mod.entrada()
    assert len(c.enc()) == 2 and not (d / "AGREGADO.md").exists()
    assert [x["texto"] for x in _enviados_grupo(c)] == [ACUSE, ACUSE]


def test_lo_de_otra_persona_no_se_suma_al_encargo_de_cristian(c):
    _pregunta(c)
    c.mod.defecto = ENCARGO
    _ciclo()
    d = _corriendo(c)
    ack = next(m for m in c.msgs if m["FromMe"] and m["Text"].startswith("👀"))
    c.msg(J_JUAN, "Jerry, y de paso explícame cómo se despliega", chat=GT, nombre="Juan", hace_s=100,
          quoted_msg_id=ack["MsgID"])
    _ciclo()
    assert "encargo_en_curso" not in c.mod.entrada() and len(c.enc()) == 2 and not (d / "AGREGADO.md").exists()


# ---------------------------------------------------------------- C4: encargo solo si nombran a Jerry

def test_validar_encargo_sin_que_nombren_a_jerry(g):
    assert "solo si te nombran" in db._wg_validar(ENCARGO, _entrada(te_nombran=False), set())
    assert "solo si te nombran" in db._wg_validar(ENCARGO, _entrada(modo="menciones", te_nombran=False), set())
    assert db._wg_validar(ENCARGO, _entrada(te_nombran=True), set()) == ""


def test_una_pregunta_al_equipo_sin_nombrar_a_jerry_no_es_encargo(c):
    c.msg(CRIS_LID, "¿Por qué al cliente le sale «Error al cargar conversaciones» otra vez?", chat=GT,
          nombre="Cristian Ruiz", hace_s=400)
    c.mod.cola = [ENCARGO, A_JUAN]
    _ciclo()
    assert c.mod.entrada(0)["te_nombran"] is False
    assert "solo si te nombran" in c.mod.llamadas[1][0]
    assert not c.enc()


def test_el_prompt_dice_que_un_reporte_gana_y_el_interruptor_lo_quita(c):
    r = db.REGLAS_GRUPOS
    assert "Un error o una sugerencia nueva del\n  producto es \"reporte_nuevo\" o \"agregar_a\" aunque venga como pregunta" in r
    assert "«encargo_en_curso»" in r and "(si quien pregunta está registrado y te nombra)" in r
    (c.e.st / "wa-grupos-encargos-off").write_text("")
    sin = db.reglas_grupos()
    assert "encargo" not in sin and "te nombra)" not in sin
