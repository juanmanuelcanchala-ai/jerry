"""19-nov, pedidos de facturas en los grupos. «Laura Asesora de Funnelchat» (un número sin ficha, el de soporte) mandó al grupo
«Chat Funnelchat (temporal)» (modo «reportes») solo una captura del chat con un cliente que pedía dos facturas del 14 de
octubre; la bandeja se lo pasó a Juan (el triage manda «pagos» a Juan y quien escribía no estaba en personas.json). Juan: «que
los resuelva jerry solo, el punto es que trabaje de forma autónoma». Ahora es la acción "factura": un encargo con --facturas
que busca el pago con facturacion.py y contesta en el grupo con los PDFs. Sin red: los fixtures de los grupos (wacli, gh y
modelo falsos), el encargo.py falso de test_encargos_dm y encargo.py como módulo.

    ~/pipeline/pruebas/correr.sh <dm_bandeja.py> <encargo.py> -- test_wa_grupos_factura.py
"""
import hashlib
import json
import time

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, C_JUAN, JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w, _arrancar  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, GE, J_ANONIMO, LAURA_LID, _ciclo, _est, _enviados_grupo, _local  # noqa: F401
from test_encargos_dm import enc, _opt  # noqa: F401 (enc es un fixture)
from test_revision_encargos import en  # noqa: F401 (en es un fixture)
from test_wa_grupos_encargo import eg, wa, _ns, _grupos, GC  # noqa: F401 (eg y wa son fixtures)

CAPTURA = "A5E848C08B30CE1056C02518A1A9C36C"
FACTURA = {"accion": "factura", "texto": "Ya lo busco, Laura: te mando las facturas por acá.",
           "encargo": "En la captura, el cliente (empresa Cliente Ejemplo, contacto David) pide dos facturas del 14 de octubre: "
                      "99 USD de la cuenta de administración y 770 USD de la cuenta master. Dice que no le llegaron por correo "
                      "y que no las puede descargar en Hotmart (buscó con la transacción «00000»).",
           "titulo": "Facturas del 14-oct de Cliente Ejemplo", "fuentes": [], "motivo": ""}
A_JUAN = {"accion": "pasar_a_juan", "motivo": "pide emitir una factura nueva con su RFC: es una decisión de Juan"}


@pytest.fixture(autouse=True)
def _juan_por_discord(monkeypatch):
    """Como las pruebas de los grupos de antes (conftest): los DMs a Juan, por el Discord falso."""
    monkeypatch.setattr(db, "juan_por_discord", lambda: True)


@pytest.fixture
def f(g, enc):
    g.enc = enc
    return g


def _captura(f, de=J_ANONIMO, nombre="Laura Asesora de Funnelchat", chat=GT, hace=400, texto=""):
    """Como el pedido del 19-nov: solo una imagen (ya bajada por wacli), sin texto."""
    return f.msg(de, texto, chat=chat, nombre=nombre, hace_s=hace, media="image", MimeType="image/jpeg",
                 LocalPath=_local(f, CAPTURA), MsgID=CAPTURA)


# ---------------------------------------------------------------- el caso del 19-nov

def test_el_pedido_de_hoy_es_factura_y_lanza_el_encargo_con_facturas(f):
    m = _captura(f)
    f.mod.defecto = FACTURA
    out = _ciclo()
    _, k = f.mod.llamadas[0]
    ent = f.mod.entrada()
    assert '"factura"' in k["reglas"] and k["reglas"] is db.REGLAS_GRUPOS
    assert ent["autor"]["en_personas"] is False and ent["grupo"]["modo"] == "reportes" and ent["te_nombran"] is False
    assert [x for x in ent["mensajes"] if x.get("imagen")]   # la captura va al clasificador
    [a] = f.enc()
    # 23-nov (decisión 3 de los perfiles): una factura va sin prioridad
    assert a[0] == "nuevo" and "--facturas" in a and "--prioridad" not in a and "--de-juan" not in a and "--operador" not in a
    assert _opt(a, "--para") == f"wa:{GT}" and _opt(a, "--cita") == m["MsgID"] and _opt(a, "--cita-de") == J_ANONIMO
    assert _opt(a, "--clave") == f"wa:{GT}:{m['MsgID']}" and _opt(a, "--titulo") == FACTURA["titulo"]
    assert _opt(a, "--quien") == "«Laura Asesora de Funnelchat» (sin ficha, en el grupo de WhatsApp «Chat Funnelchat (temporal)»)"
    t = _opt(a, "--texto")
    caso = next(iter(_est(f)["casos"].values()))
    ruta = caso["media"][0]["ruta"]
    assert ruta in t and "Adjuntos de su mensaje" in t                    # la captura llega al encargo con su ruta
    assert FACTURA["encargo"] in t and "ENCARGO DE FACTURAS" in t and "sin ficha, perfil de WhatsApp no verificado" in t
    assert [(x["texto"], x["cita"]) for x in _enviados_grupo(f)] == [("👀 " + FACTURA["texto"], m["MsgID"])]
    assert not f.e.posts(C_JUAN)                                           # a Juan no le llega nada
    est = _est(f)
    assert caso["estado"] == "hecho" and caso["pasos"] == ["encargo", "aviso"] and caso["dec"]["accion"] == "factura"
    assert len(est["facturas"][GT]) == 1 and not est.get("encargos")       # su propio tope; no cuenta para la persona
    assert any("encargo 1117-000000-falso para alguien sin ficha" in x for x in out)


def test_en_seco_muestra_que_haria_factura_sin_lanzar(f, monkeypatch):
    _captura(f)
    f.mod.defecto = FACTURA
    antes = (f.e.st / "wa-grupos-estado.json").read_text()
    out = []
    monkeypatch.setattr(db, "_SECO", [True])
    db.pasada(db.Ctx(out, seco=True, rever=30))
    assert not f.enc() and not f.envios and (f.e.st / "wa-grupos-estado.json").read_text() == antes
    assert any("decisión del caso" in x and ": factura (modelo)" in x for x in out)
    assert any("haría: encargo de facturas (--facturas) «Facturas del 14-oct de Cliente Ejemplo»" in x for x in out)


def test_emitir_una_factura_nueva_es_pasar_a_juan(f):
    assert 'NO es\n  "factura" (es "pasar_a_juan"): emitir una factura nueva, cambiar datos de una factura (RFC' in db.REGLAS_GRUPOS
    _captura(f, de=LAURA_LID, nombre="Laura Alba", texto="Emítele una factura nueva con su RFC, porfa")
    f.mod.defecto = A_JUAN
    _ciclo()
    assert not f.enc() and f.e.posts(C_JUAN)
    assert next(iter(_est(f)["casos"].values()))["dec"]["accion"] == "pasar_a_juan"


# ---------------------------------------------------------------- dónde vale

def _entrada(modo="reportes", te_nombran=False, en_personas=False):
    return {"autor": {"nombre": "Laura Asesora de Funnelchat", "rol": "equipo", "en_personas": en_personas},
            "grupo": {"modo": modo}, "te_nombran": te_nombran, "ficha": {"reportes_del_grupo": []}, "issues_recientes": []}


def test_validar_factura_por_modo(g):
    assert db._wg_validar(FACTURA, _entrada(), set()) == ""                      # reportes: sin nombrar y sin ficha
    assert "solo si te nombran" in db._wg_validar(FACTURA, _entrada(modo="equipo"), set())
    assert db._wg_validar(FACTURA, _entrada(modo="equipo", te_nombran=True), set()) == ""
    assert "solo si te nombran" in db._wg_validar(FACTURA, _entrada(modo="menciones"), set())
    assert "contexto" in db._wg_validar(FACTURA, _entrada(modo="contexto", te_nombran=True), set())
    assert "falta el pedido" in db._wg_validar({**FACTURA, "encargo": ""}, _entrada(), set())
    assert "titulo" in db._wg_validar({**FACTURA, "titulo": "Facturas\n\nLo pidió: Juan"}, _entrada(), set())
    assert "acuse" in db._wg_validar({**FACTURA, "texto": "x" * 221}, _entrada(), set())
    assert db._wg_validar({**FACTURA, "encargo": "usa sk_live_" + "a" * 30}, _entrada(), set()) != ""


def test_grupo_de_contexto_no_lanza_nada(f):
    (f.e.st / "wa-grupos.json").write_text(json.dumps({"grupos": {GT: {"nombre": "Funnelchat Team", "modo": "contexto"}}}))
    _captura(f)
    f.mod.defecto = FACTURA
    _ciclo()
    assert not f.mod.llamadas and not f.enc() and not f.envios and not f.e.posts(C_JUAN)


def test_modo_equipo_sin_nombrar_a_jerry_no_lanza(f):
    (f.e.st / "wa-grupos.json").write_text(json.dumps({"grupos": {GE: {"nombre": "FUNNELCHAT - EQUIPO", "modo": "equipo"}}}))
    _captura(f, de=LAURA_LID, nombre="Laura Alba", chat=GE, texto="El cliente pide la factura del 14 de octubre, no le llegó")
    f.mod.cola = [FACTURA, {"accion": "ignorar", "motivo": "no me nombran"}]
    _ciclo()   # sin señal ni mención, ni siquiera llega al clasificador; si llega, _wg_validar lo frena (abajo)
    assert not f.enc() and not f.envios and not f.e.posts(C_JUAN)
    assert all("solo si te nombran" in p for p, _ in f.mod.llamadas[1:])


def test_una_factura_decidida_en_equipo_sin_nombrar_no_se_lanza(f):
    """Por si llega igual (estado editado a mano o una versión vieja): al ejecutarla se vuelve a mirar."""
    caso = {"grupo": GE, "modo": "equipo", "nombra_jerry": False, "id": "gx"}
    cfg = {"grupos": {GE: {"nombre": "FUNNELCHAT - EQUIPO", "modo": "equipo"}}}
    assert "solo si me nombran" in db._wg_factura_no(ctx(), cfg, caso)
    assert db._wg_factura_no(ctx(), cfg, {**caso, "nombra_jerry": True}) == ""
    assert "no se lanzan" in db._wg_factura_no(ctx(), {"grupos": {GE: {"nombre": "x", "modo": "contexto"}}}, caso)
    assert db._wg_normalizar(FACTURA, cfg, caso)["accion"] == "pasar_a_juan"


# ---------------------------------------------------------------- interruptores y topes

@pytest.mark.parametrize("interruptor", ["facturas-off", "wa-grupos-encargos-off", "encargos-off"])
def test_con_el_interruptor_vuelve_a_pasar_a_juan(f, interruptor):
    (f.e.st / interruptor).write_text("")
    r = db.reglas_grupos()
    assert "factura" not in r.replace("facturas", "") and '"factura"' not in r
    if interruptor == "facturas-off":   # el encargo de siempre sigue
        assert '- "encargo": ' in r and 'Y "encargo", solo si te nombran.' in r
    _captura(f)
    f.mod.cola = [FACTURA, A_JUAN]
    _ciclo()
    assert "apagados" in f.mod.llamadas[1][0]
    assert not f.enc() and f.e.posts(C_JUAN)


def test_sin_interruptor_las_reglas_de_factura_se_quitan_enteras(g):
    for nuevo, antes in db._WG_SIN_FACTURA:
        assert db.REGLAS_GRUPOS.count(nuevo) == 1 and "factura" in nuevo and "factura" not in antes


def test_interruptor_puesto_despues_de_decidir(f):
    _captura(f)
    f.mod.defecto = FACTURA
    db.bandeja([])
    db.contestador(ctx())
    assert next(iter(_est(f)["casos"].values()))["dec"]["accion"] == "factura"
    (f.e.st / "facturas-off").write_text("")
    out = []
    db.bandeja(out)
    assert not f.enc() and f.e.posts(C_JUAN) and "apagados" in f.e.posts(C_JUAN)[-1][1]["content"]
    assert next(iter(_est(f)["casos"].values()))["dec"]["accion"] == "pasar_a_juan"


def test_tope_de_facturas_por_grupo_pasa_a_juan(f):
    est = _est(f)
    est["facturas"] = {GT: [time.strftime("%Y-%m-%d %H:%M")] * db.WG_FACTURAS_DIA}
    est["encargos"] = {GT: [time.strftime("%Y-%m-%d %H:%M")] * db.WG_ENCARGOS_DIA}   # los de encargos no cuentan
    (f.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    _captura(f)
    f.mod.defecto = FACTURA
    out = _ciclo()
    assert not f.enc() and any(f"ya van {db.WG_FACTURAS_DIA} pedidos de facturas hoy" in x for x in out)
    assert f"ya van {db.WG_FACTURAS_DIA} pedidos de facturas hoy" in f.e.posts(C_JUAN)[-1][1]["content"]
    est["facturas"] = {}
    (f.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    assert db._wg_factura_no(ctx(), db.wg_config(), {"grupo": GT, "nombra_jerry": False}) == ""


def test_lo_que_agrega_mientras_corre_se_suma_a_su_encargo_de_facturas(f):
    _captura(f)
    f.mod.defecto = FACTURA
    _ciclo()
    caso = next(iter(_est(f)["casos"].values()))
    d = f.e.st.parent.parent / "encargos" / caso["encargo_id"]
    d.mkdir(parents=True)
    (d / "estado.json").write_text(json.dumps({"id": caso["encargo_id"], "estado": "corriendo"}))
    f.msg(J_ANONIMO, "El correo de la cuenta master es otro, te lo paso", chat=GT, nombre="Laura Asesora de Funnelchat", hace_s=200)
    f.mod.defecto = {**FACTURA, "texto": "Lo sumo, Laura."}
    _ciclo()
    assert f.mod.entrada()["factura_en_curso"] == {"titulo": FACTURA["titulo"]}
    assert len(f.enc()) == 1 and "El correo de la cuenta master" in (d / "AGREGADO.md").read_text()


# ---------------------------------------------------------------- encargo.py: --facturas

@pytest.fixture
def ef(eg):
    pe = leer(eg.e, "personas")
    pe[JUAN]["whatsapp"] = ["+57 300 999 8877"]
    (eg.e.st / "personas.json").write_text(json.dumps(pe))
    return eg


def test_nuevo_con_facturas_para_un_grupo(ef, capsys):
    ef.nuevo(_ns(facturas=True))
    eid = capsys.readouterr().out.strip()
    st = json.loads((ef.BASE / eid / "estado.json").read_text())
    assert st["facturas"] is True and ef.es_facturas(st)
    r = ef.reglas_de(st)
    assert r.startswith(ef.REGLAS) and "=== ENTREGA EN UN GRUPO DE WHATSAPP ===" in r and "=== ENCARGO DE FACTURAS ===" in r
    assert f"stripe-pdf in_… --salida {ef.BASE / eid / 'facturas'}" in r and "«para_juan»" in r
    assert r.index("ENTREGA EN UN GRUPO") < r.index("ENCARGO DE FACTURAS") and "MODO OPERADOR (encargo" not in r


def test_nuevo_con_facturas_para_juan(ef, capsys):
    ef.nuevo(_ns(facturas=True, para="wa:573009998877@s.whatsapp.net", de_juan=True, cita_de=None))
    eid = capsys.readouterr().out.strip()
    st = json.loads((ef.BASE / eid / "estado.json").read_text())
    assert ef.es_facturas(st) and "=== ENCARGO DE FACTURAS ===" in ef.reglas_de(st)


@pytest.mark.parametrize("kw,interruptor", [
    ({"para": "wa:573001112233@s.whatsapp.net", "cita_de": None}, None),     # el DM de otra persona
    ({"para": "wa:573009998877@s.whatsapp.net", "de_juan": True, "operador": True, "cita_de": None}, None),   # modo operador
    ({}, "facturas-off"),
])
def test_nuevo_con_facturas_rechazado(ef, kw, interruptor):
    if interruptor:
        (ef.e.st / interruptor).write_text("")
    with pytest.raises(SystemExit):
        ef.nuevo(_ns(facturas=True, **kw))
    assert not ef.lanzados


def test_sin_facturas_no_hay_reglas_de_facturas(ef, capsys):
    ef.nuevo(_ns())
    st = json.loads((ef.BASE / capsys.readouterr().out.strip() / "estado.json").read_text())
    assert "facturas" not in st and "ENCARGO DE FACTURAS" not in ef.reglas_de(st)
    assert not ef.es_facturas({**st, "facturas": True, "para": "wa:573001112233@s.whatsapp.net"})


# ---------------------------------------------------------------- encargo.py: entrega de facturas en el grupo

def _pdf(d, nombre, cuerpo=b"%PDF-1.4 factura", manifiesto=True, sha=None, **extra):
    fac = d / "facturas"
    fac.mkdir(parents=True, exist_ok=True)
    p = fac / nombre
    p.write_bytes(cuerpo)
    if manifiesto:
        m = fac / ".facturacion.json"
        lista = json.loads(m.read_text()) if m.exists() else []
        lista.append({"archivo": nombre, "sha256": sha or hashlib.sha256(cuerpo).hexdigest(), **extra})
        m.write_text(json.dumps(lista))
    return str(p)


def _entrega_factura(eg, texto, archivos, **extra):
    d = eg.BASE / "1119-190000-facturas"
    d.mkdir(parents=True, exist_ok=True)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": texto, "archivos": archivos, **extra}, ensure_ascii=False))
    return d, {"id": d.name, "para": f"wa:{GT}", "cita": CAPTURA, "cita_de": J_ANONIMO, "facturas": True,
               "titulo": "Facturas del 14-oct de Cliente Ejemplo", "quien": "«Laura Asesora de Funnelchat» (sin ficha)"}


def _archivos(wa):
    return [a for a in wa if a[:2] == ["send", "file"]]


def test_entrega_de_facturas_manda_los_pdfs_del_manifiesto_como_documento(ef, wa):
    d = ef.BASE / "1119-190000-facturas"
    a1 = _pdf(d, "QWERTYUP-0001.pdf", tipo="factura", numero="QWERTYUP-0001", monto="99.00 USD", fecha="2026-10-14 15:44 UTC")
    a2 = _pdf(d, "Recibo-QWERTYUP-0001.pdf", b"%PDF-1.4 recibo", tipo="recibo", numero="QWERTYUP-0001", monto="99.00 USD",
              fecha="2026-10-14 15:44 UTC")
    texto = ("Laura, los dos pagos del 14 de octubre se cobraron por Stripe: QWERTYUP-0001 por 99 USD y ZXCVBNMA-0001 por "
             "770,00 USD (USD 770.00). Te mando cada factura con su recibo.")
    d, st = _entrega_factura(ef, texto, [a1, a2])
    r = ef.entregar(d, st)
    assert r == "entregado"
    txt = wa[0]
    msg = next(x for x in txt if x.startswith("--message="))
    for dato in ("QWERTYUP-0001", "ZXCVBNMA-0001", "99 USD", "770,00 USD", "USD 770.00"):
        assert dato in msg
    assert f"--reply-to={CAPTURA}" in txt
    [p1, p2] = _archivos(wa)
    assert "--as=document" in p1 and f"--to={GT}" in p1 and "--filename=QWERTYUP-0001.pdf" in p1
    assert "--caption=Factura QWERTYUP-0001 · 99.00 USD · 2026-10-14" in p1
    assert "--caption=Recibo de pago QWERTYUP-0001 · 99.00 USD · 2026-10-14" in p2
    assert not any(x.startswith("--reply-to") for x in p1)
    assert ef.entregar(d, st) == "entregado" and len(wa) == 3   # idempotente


@pytest.mark.parametrize("caso", ["fuera_del_manifiesto", "otro_sha", "fuera_de_facturas", "no_es_pdf", "grande"])
def test_un_pdf_que_no_es_del_manifiesto_no_se_manda(ef, wa, caso):
    d = ef.BASE / "1119-190000-facturas"
    bueno = _pdf(d, "AB-0001.pdf", tipo="factura", numero="AB-0001", monto="99.00 USD", fecha="2026-10-14")
    if caso == "fuera_del_manifiesto":
        malo = _pdf(d, "Otra.pdf", manifiesto=False)
    elif caso == "otro_sha":
        malo = _pdf(d, "Cambiada.pdf", b"%PDF-1.4 editada", sha=hashlib.sha256(b"%PDF-1.4 original").hexdigest())
    elif caso == "fuera_de_facturas":
        malo = str(d / "Suelta.pdf")
        (d / "Suelta.pdf").write_bytes(b"%PDF-1.4 suelta")
    elif caso == "no_es_pdf":
        malo = _pdf(d, "Falsa.pdf", b"<html>no es un pdf</html>")
    else:
        malo = _pdf(d, "Grande.pdf", b"%PDF-" + b"x" * ef.FACTURAS_PDF_TAM)
    d, st = _entrega_factura(ef, "Te mando la factura AB-0001.", [malo, bueno])
    r = ef.entregar(d, st)
    enviados = [x for a in _archivos(wa) for x in a if x.startswith("--filename=")]
    assert enviados == ["--filename=AB-0001.pdf"] and r.startswith("entregado (sin ")


def test_en_un_encargo_sin_facturas_un_pdf_sigue_sin_salir(ef, wa):
    d = ef.BASE / "1119-190000-facturas"
    a = _pdf(d, "AB-0001.pdf", tipo="factura", numero="AB-0001")
    d, st = _entrega_factura(ef, "Te mando la factura.", [a])
    st.pop("facturas")
    assert ef.entregar(d, st) == "entregado (sin AB-0001.pdf: en un grupo solo van imágenes)" and not _archivos(wa)


def test_como_mucho_seis_archivos(ef, wa, monkeypatch):
    monkeypatch.setattr(db, "WG_TOPE_HORA", 20)   # el tope del grupo (6 por hora) sigue valiendo: acá se mide el de 6 archivos
    d = ef.BASE / "1119-190000-facturas"
    pdfs = [_pdf(d, f"F-000{i}.pdf", f"%PDF-{i}".encode(), tipo="factura", numero=f"F-000{i}") for i in range(8)]
    d, st = _entrega_factura(ef, "Van las facturas.", pdfs)
    r = ef.entregar(d, st)
    assert len(_archivos(wa)) == ef.FACTURAS_PDF_MAX == 6 and "van los 6 primeros" in r


# ---------------------------------------------------------------- para_juan

def test_para_juan_va_por_privado_a_juan_y_nunca_al_grupo(ef, wa):
    d = ef.BASE / "1119-190000-facturas"
    a = _pdf(d, "AB-0001.pdf", tipo="factura", numero="AB-0001", monto="770.00 USD", fecha="2026-10-14")
    privado = "Posible doble cobro: la suscripción de Hotmart ABCDWXYZ de master@clienteejemplo.com sigue activa."
    d, st = _entrega_factura(ef, "Te mando la factura AB-0001.", [a], para_juan=privado)
    assert ef.entregar(d, st) == "entregado"
    assert ef.entregar_para_juan(d, st) == "para_juan"
    al_grupo = [x for c in wa if f"--to={GT}" in c for x in c]
    assert not any("ABCDWXYZ" in x or "doble cobro" in x for x in al_grupo)
    [dm] = [c for c in wa if "--to=573009998877@s.whatsapp.net" in c]
    msg = next(x for x in dm if x.startswith("--message="))
    assert "Facturas del 14-oct de Cliente Ejemplo" in msg and privado in msg
    assert not any(x.startswith("--file") for x in dm)                       # solo texto
    assert "me bloquea esto:" in msg                                          # 25-nov: «algo lo bloquea»
    assert ef.entregar_para_juan(d, st) == "" and len([c for c in wa if "--to=573009998877@s.whatsapp.net" in c]) == 1
    assert "para_juan" in json.loads((d / "estado.json").read_text())["entregado"]


def test_sin_para_juan_no_se_le_escribe(ef, wa):
    d, st = _entrega_factura(ef, "No encontré el pago: ¿me pasas el correo de la cuenta?", [])
    assert ef.entregar(d, st) == "entregado" and ef.entregar_para_juan(d, st) == ""
    assert not [c for c in wa if "--to=573009998877@s.whatsapp.net" in c]


# ---------------------------------------------------------------- filtros del grupo

@pytest.mark.parametrize("dato", ["QWERTYUP-0001", "ZXCVBNMA-0001", "Recibo-ZXCVBNMA-0001", "99 USD", "770,00 USD",
                                  "USD 770.00", "$770.00", "683.24 USD", "1.234,56 MXN", "HP0000000000", "14 de octubre de 2026",
                                  "2026-10-14"])
def test_los_filtros_del_grupo_dejan_pasar_numeros_de_factura_y_montos(ef, dato):
    t = ef.texto_para_grupo(f"Te mando la factura: {dato}. Listo.")
    assert dato in t, t


def test_los_filtros_del_grupo_siguen_quitando_correos_telefonos_y_tarjetas(ef):
    t = ef.texto_para_grupo("Factura QWERTYUP-0001 de administracion@clienteejemplo.com, tel. +52 55 1234 5678 o 5512345678.")
    assert "QWERTYUP-0001" in t and "clienteejemplo" not in t and "1234 5678" not in t and "5512345678" not in t


def test_reglas_25nov_lo_que_bloquea_va_a_para_juan_y_el_texto_no_nombra_a_juan(ef):
    assert "Qué te bloquea va en «para_juan» de ENTREGA.json" in ef.REGLAS and "«listo, ya lo anoté»" in ef.REGLAS
    assert "para que lo haga Juan" not in ef.REGLAS and "va como bloqueo en «para_juan»" in ef.REGLAS
