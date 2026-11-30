"""26-nov: lo que pasa de los 100 MiB de wacli se baja directo del CDN de WhatsApp (wa_medios._bajar_directo), con la ruta
y la llave del mensaje que guarda wacli.db, y se verifica con sus hashes y su HMAC."""
import hashlib
import hmac
import io
import os
import sqlite3
import sys
import urllib.error
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wa_medios as wm  # noqa: E402

JID = "120363000000000305@g.us"
RUTA = "/v/t62.7119-24/10000000_1_n.enc?ccb=11-4&oh=01_Q5Aa&oe=69A0&_nc_sid=5e03e0"
PLANO = b"%PDF-1.4\n" + os.urandom(300_000) + b"\n%%EOF\n"


def cifrar(plano, llave, info=b"WhatsApp Document Keys"):
    exp = HKDF(algorithm=hashes.SHA256(), length=112, salt=None, info=info).derive(llave)
    iv, ck, mk = exp[:16], exp[16:48], exp[48:80]
    pad = padding.PKCS7(128).padder()
    datos = pad.update(plano) + pad.finalize()
    enc = Cipher(algorithms.AES(ck), modes.CBC(iv)).encryptor()
    ct = enc.update(datos) + enc.finalize()
    return ct + hmac.new(mk, iv + ct, hashlib.sha256).digest()[:10]


@pytest.fixture
def cdn(tmp_path, monkeypatch):
    """Un almacén de wacli con el mensaje GRANDE (un PDF reenviado) y un CDN falso que devuelve `cuerpo`."""
    store = tmp_path / "wacli-jerry"
    almacen = store / "media"
    almacen.mkdir(parents=True)
    llave = os.urandom(32)
    cifrado = cifrar(PLANO, llave)
    estado = {"cuerpo": cifrado, "pedidos": [], "error": None}

    def base(file_length=len(PLANO), ruta=RUTA, sha_enc=None, tipo="document"):
        con = sqlite3.connect(store / "wacli.db")
        con.execute("drop table if exists messages")
        con.execute("create table messages (chat_jid text, msg_id text, file_length integer, direct_path text, "
                    "media_key blob, file_sha256 blob, file_enc_sha256 blob, media_type text)")
        con.execute("insert into messages values (?, ?, ?, ?, ?, ?, ?, ?)",
                    (JID, "GRANDE", file_length, ruta, llave, hashlib.sha256(PLANO).digest(),
                     sha_enc or hashlib.sha256(estado["cuerpo"]).digest(), tipo))
        con.commit()
        con.close()

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    def abrir(req, timeout=None):
        estado["pedidos"].append(req)
        if estado["error"]:
            raise estado["error"]
        return Resp(estado["cuerpo"])
    monkeypatch.setattr(wm.urllib.request, "urlopen", abrir)
    monkeypatch.setattr(wm, "WACLI_MAX", 100_000)   # el PDF de prueba (300 KB) «pasa» del tope de wacli
    base()
    return {"almacen": almacen, "base": base, "estado": estado, "llave": llave, "cifrado": cifrado, "carpeta": tmp_path / "c"}


def _sin_wacli(args, escribe=False, timeout=60):
    raise AssertionError("no tenía que llamar a wacli")


def _msg():
    return {"id": "GRANDE", "medio": "document", "mime": "application/pdf"}


def test_lo_grande_va_directo_al_cdn_y_se_descifra(cdn):
    f = wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])
    assert f.read_bytes() == PLANO
    req = cdn["estado"]["pedidos"][0]
    assert req.full_url == "https://mmg.whatsapp.net" + RUTA and req.get_header("Origin") == "https://web.whatsapp.com"
    assert sorted(p.name for p in cdn["carpeta"].iterdir()) == ["GRANDE.pdf"]   # sin .cifrado ni .parcial


def test_lo_chico_sigue_por_wacli(cdn, monkeypatch):
    monkeypatch.setattr(wm, "WACLI_MAX", 100 << 20)
    llamadas = []

    def wacli(args, escribe=False, timeout=60):
        llamadas.append(args)
        out = next(str(a).split("=", 1)[1] for a in args if str(a).startswith("--output="))
        Path(out).write_bytes(PLANO)
        return 0, {"success": True}, ""
    assert wm.bajar(JID, _msg(), cdn["carpeta"], wacli, almacen=cdn["almacen"]).read_bytes() == PLANO
    assert len(llamadas) == 1 and not cdn["estado"]["pedidos"]


def test_si_wacli_dice_media_too_large_va_directo(cdn):
    cdn["base"](file_length=None)   # wacli.db no dice el tamaño: se entera wacli

    def wacli(args, escribe=False, timeout=60):
        return 1, {"success": False, "error": "media too large (105913904 bytes); maximum download size is 104857600 bytes"}, ""
    assert wm.bajar(JID, _msg(), cdn["carpeta"], wacli, almacen=cdn["almacen"]).read_bytes() == PLANO


def test_hmac_que_no_coincide_no_deja_nada(cdn):
    malo = bytearray(cdn["cifrado"])
    malo[-1] ^= 1
    cdn["estado"]["cuerpo"] = bytes(malo)
    cdn["base"]()   # el hash del cifrado coincide con lo que manda el CDN: lo que falla es el HMAC
    with pytest.raises(RuntimeError, match="HMAC"):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])
    assert not list(cdn["carpeta"].iterdir())


def test_hash_del_cifrado_que_no_coincide(cdn):
    cdn["base"](sha_enc=b"\x00" * 32)
    with pytest.raises(RuntimeError, match="hash del mensaje"):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])
    assert not list(cdn["carpeta"].iterdir())


def test_hash_del_descifrado_que_no_coincide(cdn):
    otro = cifrar(b"%PDF-1.4\notra cosa", cdn["llave"])
    cdn["estado"]["cuerpo"] = otro
    cdn["base"]()   # cifrado y HMAC bien, pero el plano no es el del mensaje (file_sha256)
    with pytest.raises(RuntimeError, match="descifrado no coincide"):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])
    assert not list(cdn["carpeta"].iterdir())


def test_el_cdn_ya_no_lo_tiene(cdn):
    cdn["estado"]["error"] = urllib.error.HTTPError(RUTA, 410, "Gone", {}, None)
    with pytest.raises(RuntimeError, match="410 .el archivo ya no está"):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])


def test_sin_red_es_pasajero(cdn):
    cdn["estado"]["error"] = urllib.error.URLError("Temporary failure in name resolution")
    with pytest.raises(ConnectionError):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])


@pytest.mark.parametrize("ruta", ["https://otro.example/v/x", "//otro.example/v/x", "/w/x", "/v/x y", "/v/x#f"])
def test_ruta_rara_ni_se_pide(cdn, ruta):
    cdn["base"](ruta=ruta)
    with pytest.raises(RuntimeError, match="datos del archivo"):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])
    assert not cdn["estado"]["pedidos"]


def test_pasa_del_tope_ni_se_pide(cdn, monkeypatch):
    monkeypatch.setitem(wm.TOPES, "documento", 200_000)
    with pytest.raises(wm.Grande):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])
    assert not cdn["estado"]["pedidos"]


def test_el_cdn_manda_de_mas(cdn):
    cdn["estado"]["cuerpo"] = cdn["cifrado"] + os.urandom(200_000)
    with pytest.raises(wm.Grande):
        wm.bajar(JID, _msg(), cdn["carpeta"], _sin_wacli, almacen=cdn["almacen"])
    assert not list(cdn["carpeta"].iterdir())


def test_solo_el_mensaje_de_ese_chat(cdn):
    with pytest.raises(RuntimeError, match="no está la ruta"):
        wm._bajar_directo("otro@g.us", "GRANDE", cdn["carpeta"] / "x.pdf", 1 << 30, cdn["almacen"], 30)
