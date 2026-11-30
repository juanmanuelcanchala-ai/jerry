"""25-nov (Juan: «ya hay un grupo llamado Jerry <> Alexa; ahí Jerry puede arrobar a Alexa y pedirle lo que necesita»):
alexa.py (pedir y reenviar lo que contesta), el paso «para_alexa» de encargo.py y las reglas de la bandeja.
    ~/pipeline/pruebas/correr.sh [<alexa.py> <encargo.py> <dm_bandeja.py>] -- -q test_alexa.py
Sin red: wacli, WhatsApp y wa_medios falsos; wacli.db es un sqlite de prueba.
"""
import importlib.util
import json
import sqlite3
import time
import types
from pathlib import Path

import pytest

import dm_bandeja as db
from test_revision_encargos import en  # noqa: F401 (en es un fixture)

AQUI = Path(__file__).parent
GRUPO = "120363000000000303@g.us"
ALEXA_LID = "100000000000201@lid"
ALEXA_NUM = "573000000103@s.whatsapp.net"
JUAN = "573000000101@s.whatsapp.net"
FRAN = "56900000108@s.whatsapp.net"
GRUPO_ERR = "120363000000000311@g.us"
pytestmark = pytest.mark.skipif(not (AQUI / "alexa.py").is_file(), reason="alexa.py no está (ni vivo ni candidato)")


@pytest.fixture
def al(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("alexa_prueba", AQUI / "alexa.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m.STATE = tmp_path / "state"
    m.STATE.mkdir()
    m.MEDIA_DIR = tmp_path / "media"
    m.enviados = []   # lo que se mandó por WhatsApp: (tipo, jid, texto o ruta, cita, cita_de)
    m.wacli_args = []
    m.rc = [(0, {"success": True, "data": {"id": "PED1"}}, "")]

    def wacli(args, escribe=False, timeout=60):
        m.wacli_args.append(list(args))
        return m.rc.pop(0) if len(m.rc) > 1 else m.rc[0]

    monkeypatch.setattr(db, "_wacli", wacli)
    monkeypatch.setattr(db, "wa_vivo", lambda: True)
    monkeypatch.setattr(db, "_wa_ya_llego", lambda jid, texto, desde: None)
    monkeypatch.setattr(db, "wa_enviar", lambda jid, t, responde_a=None: m.enviados.append(("dm", jid, t, responde_a, None)))
    monkeypatch.setattr(db, "wa_enviar_grupo",
                        lambda jid, t, responde_a=None, cita_de=None: m.enviados.append(("grupo", jid, t, responde_a, cita_de)))
    monkeypatch.setattr(db, "wa_enviar_archivo",
                        lambda jid, ruta, como, caption="", responde_a=None, cita_de=None, timeout=None:
                        m.enviados.append((f"archivo:{como}", jid, caption, responde_a, cita_de, str(ruta))))
    monkeypatch.setattr(db, "wg_off", lambda: False)
    monkeypatch.setattr(db, "wg_config", lambda: {"grupos": {GRUPO_ERR: {"nombre": "ERRORES", "modo": "reportes"}},
                                                   "destinos": {}, "memoria": False})

    class Ctx:
        def __init__(self, *a, **k):
            pass

        def wa_autorizado(self, k):
            return k in (f"wa:{FRAN}", f"wa:{JUAN}")

    monkeypatch.setattr(db, "Ctx", Ctx)
    return m


def _wacli_db(path, filas):
    con = sqlite3.connect(path)
    con.execute("create table messages (chat_jid text, msg_id text, sender_jid text, sender_name text, ts integer, "
                "from_me integer, text text, display_text text, quoted_msg_id text, reaction_to_id text, media_type text, "
                "media_caption text, filename text, mime_type text, local_path text, revoked integer)")
    for f in filas:
        base = {"chat_jid": GRUPO, "sender_jid": ALEXA_NUM, "sender_name": "Alexa", "from_me": 0, "text": "",
                "display_text": "", "quoted_msg_id": "", "reaction_to_id": "", "media_type": "", "media_caption": "",
                "filename": "", "mime_type": "", "local_path": "", "revoked": 0}
        base.update(f)
        con.execute(f"insert into messages ({','.join(base)}) values ({','.join('?' * len(base))})", list(base.values()))
    con.commit()
    con.close()
    return path


# ---------------------------------------------------------------- pedir

def test_cuerpo_arroba_a_alexa_y_dice_de_quien(al):
    c = al.cuerpo_pedido("Una pieza para la landing de Agencias.", "Francisco")
    assert c.startswith("@100000000000201 Una pieza") and c.endswith("(Lo pide Francisco.)")
    assert "(Lo pide" not in al.cuerpo_pedido("Francisco necesita una pieza.", "Francisco")
    assert "(Lo pide" not in al.cuerpo_pedido("Una pieza nueva.", "Juan")
    assert "(Lo pide" not in al.cuerpo_pedido("Una pieza nueva.", "Juan Cano")
    assert al.cuerpo_pedido("Una pieza nueva.", "Juana").endswith("(Lo pide Juana.)")
    assert "ghp_" not in al.cuerpo_pedido("token ghp_" + "a" * 30, "Ana")


def test_pedir_manda_al_grupo_con_la_mencion_y_lo_anota(al):
    p = al.pedir("Una pieza para Agencias.", de="Francisco", destino=f"wa:{FRAN}", cita="WA1", encargo="1125-x",
                 titulo="Pieza de Agencias")
    a = al.wacli_args[0]
    assert a[:2] == ["send", "text"] and f"--to={GRUPO}" in a and f"--mention={ALEXA_LID}" in a
    assert next(x for x in a if x.startswith("--message=")).startswith("--message=@100000000000201 Una pieza")
    st = json.loads((al.STATE / "alexa.json").read_text())
    assert p["estado"] == "abierto" and p["msg_id"] == "PED1" and st["pedidos"][0]["destino"] == f"wa:{FRAN}"


def test_pedir_una_sola_vez_por_encargo(al):
    al.pedir("Algo.", encargo="1125-x")
    al.pedir("Algo.", encargo="1125-x")
    assert len(al.wacli_args) == 1


def test_pedir_cortado_a_medias_no_se_repite_si_ya_salio(al, monkeypatch):
    (al.STATE / "alexa.json").write_text(json.dumps({"pedidos": [
        {"id": "1125-x", "ts": int(time.time()) - 30, "estado": "enviando", "enviado_at": int(time.time()) - 20,
         "texto": "Algo.", "destino": ""}], "reenvios": {}}))
    monkeypatch.setattr(db, "_wa_ya_llego", lambda jid, texto, desde: {"id": "YA"})
    p = al.pedir("Algo.", encargo="1125-x")
    assert al.wacli_args == [] and p["msg_id"] == "YA" and p["estado"] == "abierto"


def test_pedir_falla_pasajera_queda_para_reintentar(al):
    al.rc = [(1, {"success": False, "error": "not connected"}, "")]
    with pytest.raises(ConnectionError):
        al.pedir("Algo.", encargo="1125-x")
    st = json.loads((al.STATE / "alexa.json").read_text())
    assert st["pedidos"][0]["estado"] == "enviando"


def test_pedir_apagado_no_manda(al):
    (al.STATE / "alexa-off").touch()
    with pytest.raises(RuntimeError):
        al.pedir("Algo.")
    assert al.wacli_args == []


# ---------------------------------------------------------------- pasada

def _pedido(al, ts, destino=f"wa:{FRAN}", msg_id="PED1", pid="1125-x", cita="WA1", cita_de=None):
    st = al.leer()
    st["pedidos"].append({"id": pid, "ts": ts, "de": "Francisco", "destino": destino, "cita": cita, "cita_de": cita_de,
                          "titulo": "Pieza de Agencias", "texto": "Una pieza.", "estado": "abierto", "msg_id": msg_id})
    al.guardar(st)


def test_respuesta_de_alexa_le_llega_a_quien_pidio_y_una_sola_vez(al, tmp_path):
    t = int(time.time()) - 600
    _pedido(al, t)
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "R1", "ts": t + 60, "text": "@573000000102 Listo, acá va el texto."}])
    hechos = al.pasada(ruta_db=r)
    assert hechos == [("R1", "reenviado")]
    tipo, jid, texto, cita, _ = al.enviados[0]
    assert (tipo, jid, cita) == ("dm", FRAN, "WA1")
    assert texto.startswith("🎨 Alexa respondió a tu pedido «Pieza de Agencias»") and "Listo, acá va el texto." in texto
    assert "@573000000102" not in texto
    assert al.pasada(ruta_db=r) == [] and len(al.enviados) == 1


def test_solo_lo_que_escribe_alexa(al, tmp_path):
    t = int(time.time()) - 600
    _pedido(al, t)
    r = _wacli_db(tmp_path / "w.db", [
        {"msg_id": "J1", "ts": t + 10, "sender_jid": JUAN, "text": "Alexa, ¿lo puedes hacer hoy?"},
        {"msg_id": "Y1", "ts": t + 20, "from_me": 1, "sender_jid": "573000000102@s.whatsapp.net", "text": "Gracias"},
        {"msg_id": "X1", "ts": t + 30, "reaction_to_id": "PED1", "text": ""},
        {"msg_id": "L1", "ts": t + 40, "sender_jid": ALEXA_LID, "text": "Hecho."}])
    assert al.pasada(ruta_db=r) == [("L1", "reenviado")]


def test_con_cita_va_al_pedido_citado_y_si_cita_otra_cosa_no_se_reenvia(al, tmp_path):
    t = int(time.time()) - 900
    _pedido(al, t, msg_id="PED1", pid="a", destino=f"wa:{FRAN}", cita="WA1")
    _pedido(al, t + 100, msg_id="PED2", pid="b", destino=f"wa:{JUAN}", cita="WA2")
    r = _wacli_db(tmp_path / "w.db", [
        {"msg_id": "R1", "ts": t + 200, "quoted_msg_id": "PED1", "text": "Para Francisco."},
        {"msg_id": "R2", "ts": t + 210, "quoted_msg_id": "J9", "text": "Juan, te respondo a ti."},
        {"msg_id": "R3", "ts": t + 220, "text": "Sin cita: al último pedido."}])
    hechos = dict(al.pasada(ruta_db=r))
    assert hechos["R1"] == "reenviado" and hechos["R3"] == "reenviado" and "sin pedido" in hechos["R2"]
    destinos = [(e[1], e[3]) for e in al.enviados]
    assert destinos == [(FRAN, "WA1"), (JUAN, "WA2")]


def test_a_un_grupo_va_citando_con_los_filtros_de_grupo(al, tmp_path):
    t = int(time.time()) - 600
    _pedido(al, t, destino=f"wa:{GRUPO_ERR}", cita="G1", cita_de="100000000000204@lid")
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "R1", "ts": t + 60, "text": "Listo: https://ejemplo-raro.xyz/x y +57 300 123 4567"}])
    assert al.pasada(ruta_db=r) == [("R1", "reenviado")]
    tipo, jid, texto, cita, cita_de = al.enviados[0]
    assert (tipo, jid, cita, cita_de) == ("grupo", GRUPO_ERR, "G1", "100000000000204@lid")
    assert "ejemplo-raro.xyz" not in texto and "300 123 4567" not in texto


def test_destino_no_autorizado_no_se_manda(al, tmp_path):
    t = int(time.time()) - 600
    _pedido(al, t, destino="wa:5491100000000@s.whatsapp.net")
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "R1", "ts": t + 60, "text": "Hecho."}])
    hechos = al.pasada(ruta_db=r)
    assert "sin destino" in hechos[0][1] and al.enviados == []


def test_error_pasajero_se_reintenta_y_despues_se_deja(al, tmp_path, monkeypatch):
    t = int(time.time()) - 600
    _pedido(al, t)
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "R1", "ts": t + 60, "text": "Hecho."}])

    def cae(*a, **k):
        raise ConnectionError("not connected")
    monkeypatch.setattr(db, "wa_enviar", cae)
    for i in range(al.REENVIO_INTENTOS):
        h = al.pasada(ruta_db=r)
        assert len(h) == 1 and "pasajero" in h[0][1]
    assert al.pasada(ruta_db=r) == []
    assert al.leer()["reenvios"]["R1"]["descartado"] == "demasiados intentos"


def test_una_imagen_se_reenvia_como_imagen_con_el_texto_al_pie(al, tmp_path):
    t = int(time.time()) - 600
    _pedido(al, t)
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "IMG1", "ts": t + 60, "media_type": "image", "mime_type": "image/png",
                                         "media_caption": "La pieza final."}])
    bajadas = []

    def bajar(jid, msg, carpeta, wacli, almacen=None, transitorio=None):
        bajadas.append((jid, msg["id"]))
        f = Path(carpeta) / "IMG1.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
        return f
    wm = types.SimpleNamespace(clase=lambda medio, mime="": "imagen" if medio == "image" else None, bajar=bajar)
    assert al.pasada(ruta_db=r, wm=wm) == [("IMG1", "reenviado con archivo")]
    assert bajadas == [(GRUPO, "IMG1")]
    tipo, jid, pie, cita, cita_de, ruta = al.enviados[0]
    assert (tipo, jid, cita) == ("archivo:image", FRAN, "WA1") and "La pieza final." in pie and ruta.endswith("IMG1.png")


def test_un_archivo_que_no_se_puede_reenviar_se_avisa(al, tmp_path):
    t = int(time.time()) - 600
    _pedido(al, t)
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "Z1", "ts": t + 60, "media_type": "document",
                                         "mime_type": "application/zip", "filename": "piezas.zip"}])
    wm = types.SimpleNamespace(clase=lambda medio, mime="": None, bajar=None)
    assert al.pasada(ruta_db=r, wm=wm) == [("Z1", "reenviado")]
    assert "piezas.zip" in al.enviados[0][2]


def test_pedido_viejo_se_cierra_y_no_recibe_respuestas(al, tmp_path):
    t = int(time.time()) - (al.DIAS_ABIERTO * 86400 + 60)
    _pedido(al, t)
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "R1", "ts": int(time.time()) - 10, "text": "Hecho."}])
    assert al.pasada(ruta_db=r) == [] and al.enviados == []
    assert al.leer()["pedidos"][0]["estado"] == "cerrado"


def test_apagado_no_reenvia(al, tmp_path):
    t = int(time.time()) - 600
    _pedido(al, t)
    (al.STATE / "alexa-off").touch()
    r = _wacli_db(tmp_path / "w.db", [{"msg_id": "R1", "ts": t + 60, "text": "Hecho."}])
    assert al.pasada(ruta_db=r) == [] and al.enviados == []


# ---------------------------------------------------------------- encargo.py: «para_alexa»

def _encargo(en, tmp_path, entrega, **st):
    d = en.BASE / "1125-200000-pieza-agencias"
    d.mkdir(parents=True)
    (d / "ENTREGA.json").write_text(json.dumps(entrega))
    base = {"id": d.name, "titulo": "Pieza de Agencias", "para": f"wa:{FRAN}", "cita": "WA1", "quien": "Francisco",
            "entregado": ["texto"]}
    base.update(st)
    (d / "estado.json").write_text(json.dumps(base))
    return d, en.leer(d)


def test_encargo_para_alexa_sale_una_vez_con_el_destino_de_la_entrega(en, tmp_path, monkeypatch):
    llamadas = []
    falso = types.SimpleNamespace(pedir=lambda texto, **k: llamadas.append((texto, k)) or {"id": k.get("encargo")})
    monkeypatch.setattr(en, "_alexa", lambda: falso)
    d, st = _encargo(en, tmp_path, {"texto": "Listo, ya se lo pedí a Alexa.", "para_alexa": "Una pieza para Agencias."})
    assert en.entregar_para_alexa(d, st) == "para_alexa"
    assert en.entregar_para_alexa(d, en.leer(d)) == ""
    assert len(llamadas) == 1
    texto, k = llamadas[0]
    assert texto == "Una pieza para Agencias." and k["destino"] == f"wa:{FRAN}" and k["de"] == "Francisco"
    assert k["encargo"] == d.name and k["cita"] == "WA1" and "para_alexa" in en.leer(d)["entregado"]


def test_encargo_sin_para_alexa_no_hace_nada(en, tmp_path, monkeypatch):
    monkeypatch.setattr(en, "_alexa", lambda: pytest.fail("no debía pedirle nada a Alexa"))
    d, st = _encargo(en, tmp_path, {"texto": "Listo."})
    assert en.entregar_para_alexa(d, st) == ""


def test_encargo_por_correo_pide_igual_pero_sin_destino(en, tmp_path, monkeypatch):
    llamadas = []
    monkeypatch.setattr(en, "_alexa", lambda: types.SimpleNamespace(pedir=lambda t, **k: llamadas.append(k)))
    d, st = _encargo(en, tmp_path, {"texto": "Hola.", "para_alexa": "Algo."}, para="mail:persona.francisco2@funnelchat.com")
    en.entregar_para_alexa(d, st)
    assert llamadas[0]["destino"] == ""


def test_reglas_del_encargo_hablan_de_para_alexa(en):
    assert "«para_alexa»" in en.REGLAS and "Alexa" in en.REGLAS


# ---------------------------------------------------------------- la bandeja

def test_bandeja_manda_marketing_y_landing_a_encargo(monkeypatch):
    assert 'nunca es "pasar_a_juan"' in db.REGLAS[db.REGLAS.index("landing pública") - 300:]
    assert "Alexa" in db.REGLAS_GRUPOS


def test_bandeja_sin_encargos_en_grupos_tampoco_ofrece_alexa(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "_st", lambda n: tmp_path / n)
    (tmp_path / "wa-grupos-encargos-off").touch()
    assert "Alexa" not in db.reglas_grupos()
