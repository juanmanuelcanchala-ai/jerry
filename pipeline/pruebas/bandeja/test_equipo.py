"""29-nov (Juan, decisión 4 del PDF Jerry_Bloqueos_29nov: «Sí, con límites»): equipo.py (pedidos a personas del equipo,
correos nuevos a @funnelchat.com y avisos «cuando cambie»), los pasos «para_equipo», «correos» y «avisar_cuando» de
encargo.py y lo que la bandeja hace con la respuesta («pedidos_de_jerry» / «responde_pedido»).
    ~/pipeline/pruebas/correr.sh [<equipo.py> <encargo.py> <dm_bandeja.py>] -- -q test_equipo.py
Sin red: WhatsApp, Discord, SMTP y GitHub falsos.
"""
import importlib.util
import json
import time
import types
from pathlib import Path

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, _ficha_falsa, ANA, JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w, _arrancar, _decision, J_ANA  # noqa: F401 (w es un fixture)
from test_revision_encargos import en  # noqa: F401 (en es un fixture)

AQUI = Path(__file__).parent
pytestmark = pytest.mark.skipif(not (AQUI / "equipo.py").is_file(), reason="equipo.py no está (ni vivo ni candidato)")

J_ALE = "5490000000104@s.whatsapp.net"
J_FRAN = "56900000108@s.whatsapp.net"
G_ERR = "120363000000000311@g.us"
HORACIO_ID = "100000000000000312"
PERSONAS = {
    "1000000000000000304": {"nombre": "Juan", "rol": "approver", "whatsapp": ["573000000101"]},
    "wa-alejandro": {"nombre": "Alejandro", "rol": "dev", "whatsapp": ["+54 9 000 000-0104"]},
    "wa-francisco": {"nombre": "Francisco", "rol": "cmo", "whatsapp": ["+56900000108"],
                     "email": ["persona.francisco2@funnelchat.com"]},
    HORACIO_ID: {"nombre": "Horacio", "rol": "cto"},
    "wa-cristian-r": {"nombre": "Cristian Ruiz", "rol": "dev", "whatsapp": ["+573001110001"]},
    "wa-cristian-d": {"nombre": "Cristian Dato", "rol": "dev", "whatsapp": ["+573001110002"]},
    "wa-laura": {"nombre": "Laura Alba", "rol": "soporte", "whatsapp": ["+5490000000105"],
                 "email": ["persona.laura@funnelchat.com"]},
    "wa-laura-asesora": {"nombre": "Laura Alba", "rol": "soporte", "whatsapp": ["+5493624000000"]},
    "wa-juan-diego": {"nombre": "Juan Diego Roca", "rol": "dev", "whatsapp": ["+573001110003"]},
    "mail-anamilena": {"nombre": "Ana Milena Vela", "rol": "equipo", "email": ["persona.anamilena@funnelchat.com"]},
}


class _Store:
    def __init__(self):
        self.d = {}

    def leer(self):
        return self.d

    def mutar(self, fn):
        return fn(self.d)


@pytest.fixture
def eq(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("equipo_prueba", AQUI / "equipo.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m.STATE = tmp_path / "state"
    m.STATE.mkdir()
    m.LOGF = tmp_path / "equipo.log"
    m.AVISOS_PROD = tmp_path / "avisar-en-prod.json"
    (m.STATE / "personas.json").write_text(json.dumps(PERSONAS))
    m.enviados, m.correos, m.espera, m.bloqueados = [], [], [False], set()

    class Ctx:
        def __init__(self, *a, **k):
            self.grupos = _Store()

        def wa_identidad(self, jid):
            if jid in m.bloqueados:
                return ("bloqueado", None)
            for k, v in PERSONAS.items():
                if jid in {db._wa_norm(x) for x in v.get("whatsapp") or []}:
                    return ("juan" if v.get("rol") == "approver" else "persona", k)
            return ("desconocido", None)

    monkeypatch.setattr(db, "Ctx", Ctx)
    monkeypatch.setattr(db, "wa_off", lambda: False)
    monkeypatch.setattr(db, "_wg_espera_grupo", lambda c: m.espera[0])
    monkeypatch.setattr(db, "enviar_dm", lambda c, uid, t, responde_a=None: m.enviados.append(("dm", uid, t, responde_a)))
    monkeypatch.setattr(db, "wa_enviar_grupo",
                        lambda jid, t, responde_a=None, cita_de=None: m.enviados.append(("grupo", jid, t, responde_a)))

    conocidos = {db._wa_norm(x) for v in PERSONAS.values() for x in v.get("whatsapp") or []}

    def destino_ok(d):   # como alexa._destino_ok: un 1:1 del equipo o un grupo de wa-grupos.json
        jid = d[3:]
        if jid == G_ERR:
            return (jid, True)
        return (jid, False) if jid in conocidos else None

    real = importlib.util.spec_from_file_location("encargo_equipo_prueba", AQUI / "encargo.py")
    enm = importlib.util.module_from_spec(real)
    real.loader.exec_module(enm)

    def enviar_correo(msg, dest):
        m.correos.append((dest, msg))

    m._MODS["alexa_equipo"] = types.SimpleNamespace(_destino_ok=destino_ok)
    m._MODS["encargo_equipo"] = types.SimpleNamespace(
        correo_autorizado=lambda d: d.endswith("@funnelchat.com") and not d.startswith(("soporte@", "jerry@")),
        armar_correo=enm.armar_correo, enviar_correo=enviar_correo, texto_para_grupo=lambda t: "[grupo] " + t)
    return m


def _st(eq):
    return json.loads((eq.STATE / "equipo.json").read_text())


# ---------------------------------------------------------------- personas

def test_buscar_por_nombre_comienzo_y_clave(eq):
    assert eq.buscar("Alejandro")[0] == "wa-alejandro"
    assert eq.buscar("alejandro ")[0] == "wa-alejandro"
    assert eq.buscar("Juan Diego")[0] == "wa-juan-diego"
    assert eq.buscar("Juan")[0] == "1000000000000000304"   # el nombre exacto gana sobre «Juan Diego…»
    assert eq.buscar("Laura")[0] == "wa-laura"             # dos números de la misma persona: vale el primero
    assert eq.buscar(HORACIO_ID)[0] == HORACIO_ID
    with pytest.raises(ValueError, match="nombre completo"):
        eq.buscar("Cristian")
    with pytest.raises(ValueError, match="no está en personas"):
        eq.buscar("Pedro el cliente")


def test_canal_whatsapp_discord_o_correo(eq):
    assert eq.canal_de(*eq.buscar("Alejandro")) == ("wa", f"wa:{J_ALE}")
    assert eq.canal_de(*eq.buscar("Horacio")) == ("discord", HORACIO_ID)
    assert eq.canal_de(*eq.buscar("Ana Milena")) == ("mail", "mail:persona.anamilena@funnelchat.com")


# ---------------------------------------------------------------- pedir: límites

@pytest.mark.parametrize("a,texto,motivo", [
    ("Juan", "Que apruebe Agencias.", "para_juan"),
    ("Alejandro", "Que le haga el reembolso al cliente 112.", "plata o accesos"),
    ("Alejandro", "Que le dé acceso al workspace a Laura.", "plata o accesos"),
    ("Alejandro", "Pásale la contraseña de la cuenta demo a Emma.", "plata o accesos"),
    ("Alejandro", "Que cambie el precio del plan Growth.", "plata o accesos"),
    ("cliente@gmail.com", "Hola.", "no está en personas"),
    ("Alejandro", "   ", "vacío"),
])
def test_pedir_rechaza_lo_que_no_corresponde(eq, a, texto, motivo):
    with pytest.raises(ValueError, match=motivo):
        eq.pedir(a, texto, de="Francisco", destino=f"wa:{J_FRAN}")
    assert not (eq.STATE / "equipo.json").exists()


def test_pedir_sin_destino_valido_o_apagado(eq):
    with pytest.raises(ValueError, match="pasarle la respuesta"):
        eq.pedir("Alejandro", "¿Aprobás la spec?", de="Francisco", destino="wa:5491100000009@s.whatsapp.net")
    with pytest.raises(ValueError, match="pasarle la respuesta"):
        eq.pedir("Alejandro", "¿Aprobás la spec?", de="Francisco", destino="mail:fran@gmail.com")
    (eq.STATE / "equipo-pedidos-off").touch()
    with pytest.raises(ValueError, match="apagados"):
        eq.pedir("Alejandro", "¿Aprobás la spec?", de="Francisco", destino=f"wa:{J_FRAN}")


def test_pedir_no_se_duplica(eq):
    p1 = eq.pedir("Alejandro", "¿Aprobás la spec del Club?", de="Francisco", destino=f"wa:{J_FRAN}")
    p2 = eq.pedir("Alejandro", "¿Aprobás  la spec del club?", de="Francisco", destino=f"wa:{J_FRAN}")
    p3 = eq.pedir("Alejandro", "Otra cosa", de="Francisco", destino=f"wa:{J_FRAN}", encargo="E#p0")
    p4 = eq.pedir("Alejandro", "Otra cosa distinta", de="Francisco", destino=f"wa:{J_FRAN}", encargo="E#p0")
    assert p1["id"] == p2["id"] and p3["id"] == p4["id"] == "E#p0" and len(_st(eq)["pedidos"]) == 2


# ---------------------------------------------------------------- pasada: envío, respuesta, recordatorios

def test_pedido_sale_por_whatsapp_uno_por_pasada_y_con_la_espera(eq):
    eq.pedir("Alejandro", "¿Aprobás la spec de Agencias?", de="Francisco", destino=f"wa:{J_FRAN}", titulo="Agencias")
    eq.pedir("Juan Diego", "Recuerda el plazo de App Store (5-dic).", de="Francisco", destino=f"wa:{J_FRAN}",
             tipo="recordatorio")
    eq.espera[0] = True
    eq.pasada()
    assert eq.enviados == [] and {p["estado"] for p in _st(eq)["pedidos"]} == {"por_enviar"}
    eq.espera[0] = False
    eq.pasada()
    assert len(eq.enviados) == 1
    tipo, uid, texto, _ = eq.enviados[0]
    assert uid == f"wa:{J_ALE}" and texto.startswith("Hola, Alejandro. Francisco me pidió consultarte esto:")
    assert "¿Aprobás la spec de Agencias?" in texto and "respóndeme por acá" in texto
    eq.pasada()
    assert eq.enviados[1][1] == "wa:573001110003@s.whatsapp.net"
    assert "de parte de Francisco para recordarte" in eq.enviados[1][2]


def test_discord_y_correo_no_esperan_el_turno_de_whatsapp(eq):
    eq.pedir("Horacio", "¿Apruebas el gasto de Sentry?", de="Ana", destino=f"wa:{J_FRAN}")
    eq.pedir("Ana Milena", "¿Tienes los 10 beneficios para el 10-dic?", de="Francisco", destino=f"wa:{J_FRAN}")
    eq.espera[0] = True
    eq.pasada()
    assert [x[1] for x in eq.enviados] == [HORACIO_ID]
    assert eq.correos and eq.correos[0][0] == "persona.anamilena@funnelchat.com"
    assert eq.correos[0][1]["Subject"].startswith("Pedido de Francisco") and "Re:" not in eq.correos[0][1]["Subject"]
    # por correo no hay seguimiento: le pide contestarle directo a quien lo pidió y el pedido se cierra
    assert "Respóndele directo a Francisco" in eq.correos[0][1].get_content()
    p = next(x for x in _st(eq)["pedidos"] if x["canal"] == "mail")
    assert p["estado"] == "cerrado" and p["cierre"] == "por correo, sin seguimiento"
    assert eq.abiertos_de("mail-anamilena") == []


def test_respuesta_le_llega_a_quien_pidio_y_se_cierra(eq):
    p = eq.pedir("Alejandro", "¿Aprobás la spec?", de="Francisco", destino=f"wa:{J_FRAN}", cita="WA1")
    eq.pasada()
    assert eq.abiertos_de("wa-alejandro")[0]["id"] == p["id"]
    assert eq.anotar_respuesta(p["id"], "Sí, apruebo. Que salga como beta.", "Alejandro")
    assert not eq.anotar_respuesta(p["id"], "otra vez", "Alejandro")   # ya no espera respuesta
    assert eq.abiertos_de("wa-alejandro") == []
    eq.pasada()
    tipo, uid, texto, cita = eq.enviados[-1]
    assert uid == f"wa:{J_FRAN}" and cita == "WA1"
    assert texto.startswith("📨 Alejandro respondió a tu pedido") and "Sí, apruebo. Que salga como beta." in texto
    q = _st(eq)["pedidos"][0]
    assert q["estado"] == "cerrado" and q["cierre"] == "respondió"


def test_respuesta_a_un_grupo_va_con_los_filtros_de_grupo(eq):
    p = eq.pedir("Alejandro", "¿Aprobás la spec?", de="Laura", destino=f"wa:{G_ERR}", cita="G1", cita_de="X@lid")
    eq.pasada()
    eq.anotar_respuesta(p["id"], "Sí.", "Alejandro")
    eq.pasada()
    assert eq.enviados[-1][0] == "grupo" and eq.enviados[-1][2].startswith("[grupo] 📨 Alejandro respondió")


def test_respuesta_por_discord_si_el_encargo_vino_por_discord(eq):
    p = eq.pedir("Alejandro", "¿Aprobás la spec?", de="Horacio", destino=f"dc:{HORACIO_ID}:123456789012345678")
    eq.pasada()
    eq.anotar_respuesta(p["id"], "Sí.", "Alejandro")
    eq.pasada()
    assert eq.enviados[-1][:2] == ("dm", HORACIO_ID) and eq.enviados[-1][2].startswith("📨 Alejandro respondió")
    with pytest.raises(ValueError, match="pasarle la respuesta"):
        eq.pedir("Alejandro", "Otra", de="X", destino="dc:999999999999999999:1")   # no está en personas.json


def test_respuesta_por_correo_si_lo_pidio_por_correo(eq):
    p = eq.pedir("Alejandro", "¿Aprobás la spec?", de="Laura", destino="mail:persona.laura@funnelchat.com")
    eq.pasada()
    eq.anotar_respuesta(p["id"], "Sí.", "Alejandro")
    eq.pasada()
    assert eq.correos[-1][0] == "persona.laura@funnelchat.com"
    assert eq.correos[-1][1]["Subject"].startswith("Respuesta de Alejandro")


def test_recordatorios_cada_24h_y_despues_se_avisa_que_no_contesto(eq):
    p = eq.pedir("Alejandro", "¿Aprobás la spec?", de="Francisco", destino=f"wa:{J_FRAN}")
    t0 = time.time()
    eq.pasada(ahora=t0)
    eq.pasada(ahora=t0 + 3600)   # antes de 24 h no hay recordatorio
    assert len(eq.enviados) == 1
    eq.pasada(ahora=t0 + 86400 + 5)
    assert len(eq.enviados) == 2 and "te lo recuerdo: Francisco sigue esperando" in eq.enviados[-1][2]
    eq.pasada(ahora=t0 + 2 * 86400 + 10)
    assert len(eq.enviados) == 3 and _st(eq)["pedidos"][0]["recordatorios"] == 2
    eq.pasada(ahora=t0 + 3 * 86400 + 20)   # 24 h después del último: sin respuesta
    eq.pasada(ahora=t0 + 3 * 86400 + 30)
    assert eq.enviados[-1][1] == f"wa:{J_FRAN}" and "Alejandro no contestó tu pedido" in eq.enviados[-1][2]
    assert "se lo recordé 2 veces" in eq.enviados[-1][2]
    assert _st(eq)["pedidos"][0]["cierre"] == "no contestó" and eq.abiertos_de("wa-alejandro") == []
    assert p["id"] == _st(eq)["pedidos"][0]["id"]


def test_tope_por_persona_por_dia(eq, monkeypatch):
    monkeypatch.setattr(eq, "TOPE_PERSONA_DIA", 2)
    for i in range(3):
        eq.pedir("Horacio", f"Pedido número {i}", de="Ana", destino=f"wa:{J_FRAN}")
    eq.pasada()
    assert len(eq.enviados) == 2 and sum(p["estado"] == "por_enviar" for p in _st(eq)["pedidos"]) == 1


def test_numero_bloqueado_no_se_le_escribe(eq):
    eq.bloqueados.add(J_ALE)
    eq.pedir("Alejandro", "¿Aprobás la spec?", de="Francisco", destino=f"wa:{J_FRAN}")
    eq.pasada()
    assert eq.enviados == [] and _st(eq)["pedidos"][0]["estado"] == "error"


def test_apagado_no_manda_nada(eq):
    eq.pedir("Alejandro", "¿Aprobás la spec?", de="Francisco", destino=f"wa:{J_FRAN}")
    (eq.STATE / "equipo-pedidos-off").touch()
    eq.pasada()
    assert eq.enviados == []


# ---------------------------------------------------------------- correo nuevo

def test_correo_solo_a_funnelchat_sin_re_y_con_registro(eq):
    assert eq.correo("persona.anamilena@funnelchat.com", "Beneficios para el 10-dic", "Hola Ana Milena, …",
                     de="Francisco", encargo="E1") == "enviado"
    assert eq.correo("persona.anamilena@funnelchat.com", "Beneficios para el 10-dic", "Hola Ana Milena, …",
                     de="Francisco", encargo="E1") == "ya enviado"
    dest, msg = eq.correos[0]
    assert msg["Subject"] == "Beneficios para el 10-dic" and msg["Auto-Submitted"] == "auto-generated"
    assert msg["To"] == "persona.anamilena@funnelchat.com" and "Cc" not in msg and msg["X-Jerry-Encargo"] == "E1"
    assert "(Te escribo de parte de Francisco.)" in msg.get_content()
    assert len(eq.correos) == 1 and "persona.anamilena@funnelchat.com" in eq.LOGF.read_text()


@pytest.mark.parametrize("para", ["cliente@gmail.com", "ana@funnelchat.com.evil.io", "soporte@funnelchat.com",
                                  "jerry@funnelchat.com", ""])
def test_correo_rechaza_fuera_del_dominio(eq, para):
    with pytest.raises(ValueError, match="funnelchat.com"):
        eq.correo(para, "Hola", "Texto", de="Francisco")
    assert eq.correos == []


def test_correo_sin_claves_con_tope_y_apagado(eq, monkeypatch):
    with pytest.raises(ValueError, match="claves o contraseñas"):
        eq.correo("persona.anamilena@funnelchat.com", "Acceso", "La contraseña es x", de="Francisco")
    monkeypatch.setattr(eq, "CORREOS_DEST_DIA", 1)
    eq.correo("persona.anamilena@funnelchat.com", "Uno", "Texto", de="Francisco")
    with pytest.raises(ValueError, match="tope"):
        eq.correo("persona.anamilena@funnelchat.com", "Dos", "Texto", de="Francisco")
    (eq.STATE / "equipo-correo-off").touch()
    with pytest.raises(ValueError, match="apagados"):
        eq.correo("persona.francisco2@funnelchat.com", "Tres", "Texto")


# ---------------------------------------------------------------- avisos «cuando cambie»

@pytest.mark.parametrize("x,clave", [("#1405", "Funnelchat#1405"), ("Funnelchat20/Funnelchat#1405", "Funnelchat#1405"),
                                     ("Funnelchat20/funnelchat#1405", "Funnelchat#1405"), ("ads#18", "ads#18"),
                                     ("https://github.com/Funnelchat20/Funnelchat/issues/1406", "Funnelchat#1406"),
                                     ("https://github.com/otra/cosa/issues/1", ""), ("1405", ""), ("#x", "")])
def test_clave_issue(eq, x, clave):
    assert eq.clave_issue(x) == clave


def test_aviso_de_cambio_por_correo(eq):
    a = eq.avisar("#1405", "mail:persona.laura@funnelchat.com", "cambio", de="Laura", nombre="Laura")
    assert eq.avisar("Funnelchat#1405", "mail:persona.laura@funnelchat.com", "cambio")["id"] == a["id"]
    estado = {"estado": "OPEN", "razon": None, "titulo": "Feedback Virtualmall: filtros"}
    t0 = time.time()
    eq.pasada(ahora=t0, estado_issue=lambda k: estado)   # la primera vez solo mira
    eq.pasada(ahora=t0 + 60, estado_issue=lambda k: pytest.fail("antes de AVISOS_CADA_S no mira GitHub"))
    assert eq.correos == []
    estado.update(estado="CLOSED", razon="COMPLETED")
    eq.pasada(ahora=t0 + 700, estado_issue=lambda k: estado)
    dest, msg = eq.correos[0]
    assert dest == "persona.laura@funnelchat.com" and msg["Subject"].startswith("Aviso: #1405")
    cuerpo = msg.get_content()
    assert "Laura, la issue #1405 «Feedback Virtualmall: filtros» se cerró como resuelta" in cuerpo
    assert "https://github.com/Funnelchat20/Funnelchat/issues/1405" in cuerpo
    estado.update(estado="OPEN", razon="REOPENED")
    eq.pasada(ahora=t0 + 1400, estado_issue=lambda k: estado)
    assert "se reabrió" in eq.correos[-1][1].get_content() and _st(eq)["avisos"][0]["estado"] == "activo"


def test_aviso_de_produccion_por_whatsapp_una_vez(eq):
    eq.avisar("#1405", f"wa:{J_FRAN}", "produccion", de="Francisco", nombre="Francisco")
    (eq.STATE / "produccion.jsonl").write_text(json.dumps(
        {"ts": 1, "evento": "produccion", "titulo": "[Funnelchat#1405] Filtros de grupos", "issues": ["Funnelchat#1405"]})
        + "\n")
    eq.pasada(estado_issue=lambda k: None)
    assert eq.enviados[-1][1] == f"wa:{J_FRAN}"
    assert eq.enviados[-1][2].startswith("✅ Francisco, lo de #1405 «Filtros de grupos» ya está en producción.")
    eq.pasada(ahora=time.time() + 700, estado_issue=lambda k: None)
    assert len(eq.enviados) == 1 and _st(eq)["avisos"][0]["estado"] == "hecho"


def test_aviso_de_produccion_que_ya_promete_la_bandeja_no_se_repite(eq):
    eq.AVISOS_PROD.write_text(json.dumps({"Funnelchat#1405": {"jid": J_FRAN, "estado": "pendiente"}}))
    eq.avisar("#1405", f"wa:{J_FRAN}", "produccion", de="Francisco")
    (eq.STATE / "produccion.jsonl").write_text(json.dumps(
        {"ts": 1, "evento": "produccion", "titulo": "x", "issues": ["Funnelchat#1405"]}) + "\n")
    eq.pasada(estado_issue=lambda k: None)
    assert eq.enviados == [] and _st(eq)["avisos"][0]["estado"] == "hecho"


def test_aviso_rechaza_destino_o_issue_que_no_valen(eq):
    with pytest.raises(ValueError, match="no entiendo"):
        eq.avisar("la de ayer", f"wa:{J_FRAN}")
    with pytest.raises(ValueError, match="destino"):
        eq.avisar("#1405", "mail:laura@gmail.com")
    with pytest.raises(ValueError, match="cuando"):
        eq.avisar("#1405", f"wa:{J_FRAN}", "mañana")


def test_aviso_vence(eq):
    eq.avisar("#1405", f"wa:{J_FRAN}", "cambio")
    eq.pasada(ahora=time.time() + 31 * 86400, estado_issue=lambda k: {"estado": "CLOSED"})
    assert _st(eq)["avisos"][0]["estado"] == "vencido" and eq.enviados == []


# ---------------------------------------------------------------- encargo.py: los pasos nuevos

def _encargo(en, entrega, **st):
    d = en.BASE / "1129-200000-agencias"
    d.mkdir(parents=True)
    (d / "ENTREGA.json").write_text(json.dumps(entrega))
    base = {"id": d.name, "titulo": "Decisiones de Agencias", "para": f"wa:{J_FRAN}", "cita": "WA1",
            "quien": "Francisco", "entregado": ["texto"]}
    base.update(st)
    (d / "estado.json").write_text(json.dumps(base))
    return d, en.leer(d)


class _EqFalso:
    def __init__(self):
        self.llamadas = []

    def buscar(self, a):
        if a == "Juan":
            return "J", {"nombre": "Juan", "rol": "approver"}
        if a == "Pedro":
            raise ValueError("«Pedro» no está en personas.json")
        return f"k-{a}", {"nombre": a}

    def es_juan(self, k, f):
        return f.get("rol") == "approver"

    def pedir(self, a, texto, **k):
        if "reembolso" in texto:
            raise ValueError("toca plata o accesos")
        self.llamadas.append(("pedir", a, texto, k))

    def correo(self, para, asunto, texto, **k):
        if not str(para).endswith("@funnelchat.com"):
            raise ValueError("solo escribo a direcciones @funnelchat.com")
        if para == "caido@funnelchat.com":
            raise RuntimeError("SMTP caído")
        self.llamadas.append(("correo", para, asunto, k))

    def avisar(self, issue, destino, cuando, **k):
        self.llamadas.append(("avisar", issue, destino, cuando, k))


def test_encargo_entrega_lo_del_equipo_una_vez_y_lo_que_no_va_a_juan(en, monkeypatch):
    falso, a_juan = _EqFalso(), []
    monkeypatch.setattr(en, "_equipo", lambda: falso)
    monkeypatch.setattr(en, "avisar_juan", lambda t, espera=0: a_juan.append(t))
    d, st = _encargo(en, {"texto": "Listo, ya se lo pedí.", "para_equipo": [
        {"a": "Alejandro", "tipo": "decision", "texto": "¿Agencias va como beta?"},
        {"a": "Juan", "texto": "Que apruebe Agencias."},
        {"a": "Alejandro", "texto": "Que haga el reembolso."},
        {"a": "Pedro", "texto": "Hola."}],
        "correos": [{"para": "persona.anamilena@funnelchat.com", "asunto": "Beneficios", "texto": "Hola"},
                    {"para": "ana@gmail.com", "asunto": "X", "texto": "Y"},
                    {"para": "caido@funnelchat.com", "asunto": "Z", "texto": "W"}],
        "avisar_cuando": [{"issue": "#1405", "cuando": "cambio"}]})
    r = en.entregar_equipo(d, st)
    assert "pedido a Alejandro" in r and "correo a persona.anamilena@funnelchat.com" in r and "aviso de #1405" in r
    p = [x for x in falso.llamadas if x[0] == "pedir"]
    assert len(p) == 1 and p[0][3]["destino"] == f"wa:{J_FRAN}" and p[0][3]["de"] == "Francisco"
    assert p[0][3]["encargo"] == f"{d.name}#p0" and p[0][3]["cita"] == "WA1"
    assert [x[3] for x in falso.llamadas if x[0] == "avisar"] == ["cambio"]
    assert len(a_juan) == 1 and "me bloquea esto" in a_juan[0] and "Francisco te pide esto: Que apruebe Agencias." in a_juan[0]
    assert "reembolso" in a_juan[0] and "Pedro" in a_juan[0] and "ana@gmail.com" in a_juan[0]
    hechos = en.leer(d)["entregado"]
    assert "equipo:correo:2" not in hechos and "equipo:correo:0" in hechos   # el que falló por la red, se reintenta
    n = len(falso.llamadas)
    en.entregar_equipo(d, en.leer(d))   # reentrega: solo el correo que no salió
    assert [x for x in falso.llamadas[n:] if x[0] != "correo"] == [] and len(a_juan) == 1


@pytest.mark.parametrize("st", [{"quien": "<revisión activa de Sentry>"}, {"quien": ""}, {"para": None}])
def test_encargo_automatico_o_sin_chat_no_le_escribe_a_nadie(en, monkeypatch, st):
    monkeypatch.setattr(en, "_equipo", lambda: pytest.fail("no debía usar equipo.py"))
    d, s = _encargo(en, {"texto": "x", "para_equipo": [{"a": "Alejandro", "texto": "Hola"}]}, **st)
    assert en.entregar_equipo(d, s) == ""


def test_encargo_sin_campos_no_hace_nada(en, monkeypatch):
    monkeypatch.setattr(en, "_equipo", lambda: pytest.fail("no debía usar equipo.py"))
    d, s = _encargo(en, {"texto": "Listo."})
    assert en.entregar_equipo(d, s) == ""


def test_reglas_del_encargo_hablan_de_los_campos_nuevos(en):
    for x in ("«para_equipo»", "«correos»", "«avisar_cuando»", "@funnelchat.com", "nunca plata"):
        assert x in en.REGLAS, x


# ---------------------------------------------------------------- la bandeja

def _equipo_json(e, **p):
    base = {"id": "P1", "a": ANA, "nombre": "Ana", "estado": "enviado", "de": "Francisco", "tipo": "decision",
            "texto": "¿Aprobás la spec del Club de Beneficios?", "enviado_at": int(time.time()) - 600}
    base.update(p)
    (e.st / "equipo.json").write_text(json.dumps({"pedidos": [base], "correos": [], "avisos": [], "dia": {}}))


def test_bandeja_reglas_pedir_a_otro_es_encargo():
    r = " ".join(db.REGLAS.split())
    assert "le pida una decisión o un dato a otra persona del equipo" in r and "«pedidos_de_jerry»" in r
    assert '"responde_pedido": null' in r
    assert "le pida una decisión o un dato a otra persona" in " ".join(db.REGLAS_GRUPOS.split())


def test_bandeja_sin_encargos_en_grupos_no_ofrece_pedidos_al_equipo(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "_st", lambda n: tmp_path / n)
    assert "otra persona del equipo, que le recuerde" in " ".join(db.reglas_grupos().split())
    (tmp_path / "facturas-off").touch()   # sin facturas, lo del equipo sigue
    assert "otra persona del equipo, que le recuerde" in " ".join(db.reglas_grupos().split())
    (tmp_path / "wa-grupos-encargos-off").touch()
    assert "otra persona del equipo, que le recuerde" not in " ".join(db.reglas_grupos().split())


def test_bandeja_contestador_ve_el_pedido_y_marca_la_respuesta(w, monkeypatch):
    _equipo_json(w.e)
    _arrancar(w.e)
    w.msg(J_ANA, "Sí, la apruebo. Que salga el 15-dic.", nombre="Ana")
    db.leer_wa(ctx())
    pend = leer(w.e, "dm-bandeja")["pendientes"]
    llamadas = []
    resp = [json.dumps({"accion": "responder", "texto": "Gracias, se lo paso a Francisco.", "fuentes": [],
                        "responde_pedido": "P1"})]
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **k: (llamadas.append(p), resp[0])[1])
    dec = db.contestar(ctx(), f"wa:{J_ANA}", pend[f"wa:{J_ANA}"])
    assert dec["accion"] == "responder" and dec["responde_pedido"] == "P1"
    assert '"pedidos_de_jerry"' in llamadas[-1] and "¿Aprobás la spec del Club de Beneficios?" in llamadas[-1]
    resp[0] = json.dumps({"accion": "responder", "texto": "Gracias.", "fuentes": [], "responde_pedido": "P9"})
    dec = db.contestar(ctx(), f"wa:{J_ANA}", pend[f"wa:{J_ANA}"])
    assert dec["accion"] == "pasar_a_juan" and "responde_pedido" not in dec   # dos veces inválido


def test_bandeja_sin_pedidos_no_hay_campo(w, monkeypatch):
    _arrancar(w.e)
    w.msg(J_ANA, "Hola, ¿cómo va lo mío?", nombre="Ana")
    db.leer_wa(ctx())
    pend = leer(w.e, "dm-bandeja")["pendientes"]
    llamadas = []
    monkeypatch.setattr(db, "armar_ficha", _ficha_falsa)
    monkeypatch.setattr(db, "llamar_modelo", lambda p, **k: (llamadas.append(p), json.dumps(
        {"accion": "responder", "texto": "Hola, Ana.", "fuentes": []}))[1])
    db.contestar(ctx(), f"wa:{J_ANA}", pend[f"wa:{J_ANA}"])
    assert '"pedidos_de_jerry"' not in llamadas[-1]


def test_bandeja_ejecuta_la_respuesta_una_vez(w):
    _equipo_json(w.e)
    _arrancar(w.e)
    m = w.msg(J_ANA, "Sí, la apruebo.", nombre="Ana")
    _decision(w.e, f"wa:{J_ANA}", [m], accion="ignorar", responde_pedido="P1")
    db.ejecutar(ctx())
    p = leer(w.e, "equipo")["pedidos"][0]
    assert p["estado"] == "respondido" and p["respuesta"]["texto"] == "Sí, la apruebo." and p["respuesta"]["nombre"] == "Ana"


def test_bandeja_un_ok_con_pedido_abierto_lo_decide_el_modelo(w):
    _arrancar(w.e)
    st = leer(w.e, "dm-bandeja")
    assert db._acuse_ignorable(ctx(), f"wa:{J_ANA}", [{"texto": "ok", "adjuntos": []}], st)
    _equipo_json(w.e)
    assert not db._acuse_ignorable(ctx(), f"wa:{J_ANA}", [{"texto": "ok", "adjuntos": []}], st)
    _equipo_json(w.e, estado="cerrado")
    assert db._acuse_ignorable(ctx(), f"wa:{J_ANA}", [{"texto": "ok", "adjuntos": []}], st)


def test_bandeja_a_juan_nunca_le_muestra_pedidos(e):
    _equipo_json(e, a=JUAN)
    assert db._pedidos_de_jerry(ctx(), JUAN) == []
    _equipo_json(e)
    assert [x["id"] for x in db._pedidos_de_jerry(ctx(), ANA)] == ["P1"]   # por Discord, la misma persona
