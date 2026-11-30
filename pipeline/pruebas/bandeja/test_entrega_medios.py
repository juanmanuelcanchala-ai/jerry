"""26-nov (Juan: «revisa por qué a mi WhatsApp me llegan así los mensajes y no el video listo para ver»): la entrega de un
encargo mandaba todo archivo como documento (backoffice-pr1293.mp4 llegaba como «MP4 · 147 kB» para bajar). Ahora un mp4
H.264 de hasta 16 MB sale como video y una captura .png/.jpg de hasta 5 MB como imagen (encargo.como_va); lo demás sigue
como documento, y si WhatsApp no lo acepta como video o imagen, sale como documento (mandar_archivo_wa).
    ~/pipeline/pruebas/correr.sh <encargo.py> test_entrega_medios.py
"""
import json
import shutil
import subprocess
import types

import pytest

import dm_bandeja as db
from test_revision_encargos import en  # noqa: F401 (en es un fixture)

J = "573001112233@s.whatsapp.net"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
SIN_FFMPEG = not shutil.which("ffmpeg") or not shutil.which("ffprobe")


def _video(tmp_path, nombre, *args):
    f = tmp_path / nombre
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=1:size=160x120:rate=10", *args,
                    str(f)], check=True, timeout=60)
    return f


@pytest.fixture
def m(en):
    en.subprocess = subprocess   # el fixture lo cambia por un systemd-run falso; ffprobe tiene que correr de verdad
    return en


@pytest.mark.skipif(SIN_FFMPEG, reason="sin ffmpeg")
def test_un_mp4_h264_va_como_video(m, tmp_path):
    f = _video(tmp_path, "backoffice-pr1293.mp4", "-c:v", "libx264", "-pix_fmt", "yuv420p")
    assert m.como_va(f) == "video"


@pytest.mark.skipif(SIN_FFMPEG, reason="sin ffmpeg")
def test_un_mp4_que_whatsapp_no_reproduce_va_como_documento(m, tmp_path):
    f = _video(tmp_path, "raro.mp4", "-c:v", "mpeg4")
    assert m.como_va(f) == "document"


@pytest.mark.skipif(SIN_FFMPEG, reason="sin ffmpeg")
def test_un_video_de_mas_de_16_mb_va_como_documento(m, tmp_path, monkeypatch):
    f = _video(tmp_path, "largo.mp4", "-c:v", "libx264", "-pix_fmt", "yuv420p")
    monkeypatch.setitem(m.EVID_EXT, ".mp4", f.stat().st_size - 1)
    assert m.como_va(f) == "document"


@pytest.mark.parametrize("nombre,datos,como", [
    ("captura.png", PNG, "image"), ("foto.jpg", JPG, "image"), ("foto.jpeg", JPG, "image"),
    ("falsa.png", b"x" * 300, "document"),            # no es una imagen de verdad
    ("captura.webp", b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 100, "document"),   # webp: WhatsApp la toma por sticker
    ("falso.mp4", b"x" * 300, "document"),             # sin «ftyp»: no es un mp4
    ("informe.pdf", b"%PDF-1.4\n" + b"x" * 300, "document"),
    ("vacio.png", b"", "document"),
])
def test_como_va_por_contenido(m, tmp_path, nombre, datos, como):
    f = tmp_path / nombre
    f.write_bytes(datos)
    assert m.como_va(f) == como


def test_una_imagen_de_mas_de_5_mb_va_como_documento(m, tmp_path):
    f = tmp_path / "grande.png"
    f.write_bytes(PNG + b"\x00" * (5 * 1024 * 1024))
    assert m.como_va(f) == "document"


def test_un_archivo_que_no_esta_va_como_documento(m, tmp_path):
    assert m.como_va(tmp_path / "no-esta.mp4") == "document"


def _db_falso(respuestas):
    llamadas = []

    def wacli(a, escribe=False, timeout=60):
        llamadas.append([str(x) for x in a])
        return respuestas.pop(0) if respuestas else (0, {"success": True, "data": {"id": "3EB0OK"}}, "")
    return types.SimpleNamespace(_wacli=wacli, WA_TRANSITORIO=db.WA_TRANSITORIO), llamadas


def test_si_whatsapp_no_lo_acepta_como_imagen_sale_como_documento(m, tmp_path):
    f = tmp_path / "captura.png"
    f.write_bytes(PNG)
    falso, llamadas = _db_falso([(1, {"success": False, "error": "server rejected media"}, "")])
    rc, out, _ = m.mandar_archivo_wa(falso, J, f)
    assert rc == 0 and out["success"]
    assert [x for x in llamadas[0] if x.startswith("--as=")] == ["--as=image"]
    assert [x for x in llamadas[1] if x.startswith("--as=")] == ["--as=document"]
    assert all(f"--to={J}" in a and "--filename=captura.png" in a for a in llamadas)


@pytest.mark.parametrize("error", ["not connected", "context deadline exceeded", "timed out waiting for upload"])
def test_si_fallo_la_conexion_o_el_tiempo_no_la_manda_de_nuevo(m, tmp_path, error):
    """Pudo haber salido (o la próxima pasada la reintenta): no se manda otra copia como documento."""
    f = tmp_path / "captura.png"
    f.write_bytes(PNG)
    falso, llamadas = _db_falso([(1, {"success": False, "error": error}, "")])
    rc, _, _ = m.mandar_archivo_wa(falso, J, f)
    assert rc == 1 and len(llamadas) == 1


def test_un_documento_que_falla_no_se_repite(m, tmp_path):
    f = tmp_path / "informe.pdf"
    f.write_bytes(b"%PDF-1.4\n")
    falso, llamadas = _db_falso([(1, {"success": False, "error": "server rejected media"}, "")])
    assert m.mandar_archivo_wa(falso, J, f)[0] == 1 and len(llamadas) == 1


@pytest.mark.skipif(SIN_FFMPEG, reason="sin ffmpeg")
def test_la_entrega_1a1_manda_el_video_como_video_y_el_pdf_como_documento(m, tmp_path, monkeypatch):
    d = m.BASE / "1126-142033-pasada-de-prs"
    d.mkdir(parents=True)
    v = _video(d, "backoffice-pr1293.mp4", "-c:v", "libx264", "-pix_fmt", "yuv420p")
    pdf = d / "informe.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "Listo, pasada de PRs terminada.", "archivos": [str(v), str(pdf)]}))
    llamadas = []

    def wacli(a, escribe=False, timeout=60):
        llamadas.append([str(x) for x in a])
        return 0, {"success": True, "data": {"id": f"3EB0{len(llamadas)}"}}, ""
    monkeypatch.setattr(db, "_wacli", wacli)
    monkeypatch.setattr(db, "wa_vivo", lambda: True)
    monkeypatch.setattr(db.Ctx, "wa_autorizado", lambda self, uid: True, raising=False)
    monkeypatch.setattr(db.Ctx, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(m, "espera_wa", lambda *a, **k: 0)
    monkeypatch.setattr(m, "marcar_envio_wa", lambda *a, **k: None)
    st = {"id": d.name, "para": f"wa:{J}"}
    assert m.entregar(d, st) == "entregado"
    [txt, vid, doc] = llamadas
    assert txt[:2] == ["send", "text"]
    assert vid[:2] == ["send", "file"] and "--as=video" in vid and "--filename=backoffice-pr1293.mp4" in vid
    assert doc[:2] == ["send", "file"] and "--as=document" in doc and "--filename=informe.pdf" in doc
