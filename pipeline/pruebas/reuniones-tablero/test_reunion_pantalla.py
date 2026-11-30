"""Pruebas de la pantalla compartida en reunion.py (28-nov, Juan: «apenas alguien arranque a presentar jerry tiene que
ver lo que está haciendo para tener contexto junto a la transcripción»). ojo.py deja en pantalla.jsonl qué se veía y
reunion.py lo intercala en transcripcion.txt en su minuto, como líneas PANTALLA. Sin red ni Discord.
REUNION_PY=<ruta> para probar otra copia."""
import importlib.util
import json
import os
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("REUNION_PY") or AQUI / "reunion.py")
T0 = datetime(2026, 11, 28, 15, 0, 0, tzinfo=timezone.utc).timestamp()  # cuando arrancó la grabación del audio
TR = "[00:00:05] A: Hola, arrancamos.\n[00:01:00] B: Les muestro el tablero.\n[00:03:00] A: Listo, gracias.\n"


@pytest.fixture
def r(monkeypatch):
    monkeypatch.setitem(sys.modules, "fischer_discord",
                        types.SimpleNamespace(post=lambda *a, **k: None, post_file=lambda *a, **k: None))
    monkeypatch.setitem(sys.modules, "notion_ro", types.SimpleNamespace(consultar=lambda *a, **k: []))
    spec = importlib.util.spec_from_file_location("reunion_pantalla", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def iso(seg):
    """La hora (ISO, como la escriben meet-bot.js y ojo.py) de un momento a <seg> s del inicio del audio."""
    return datetime.fromtimestamp(T0 + seg, timezone.utc).isoformat().replace("+00:00", "Z")


def escribir(d, eventos, extra=""):
    (d / "pantalla.jsonl").write_text(extra + "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in eventos))


def test_intercala_cada_pantalla_en_su_minuto(r, tmp_path):
    (tmp_path / "transcripcion.txt").write_text(TR)
    escribir(tmp_path, [
        {"t": iso(62), "evento": "inicio", "presentador": "Sebastian Cid"},
        {"t": iso(64), "archivo": "0001.jpg", "presentador": "Sebastian Cid",
         "texto": "El panel de Funnelchat con 1.240 leads en noviembre."},
        {"t": iso(170), "evento": "fin", "presentador": "Sebastian Cid"},
    ])
    assert r.intercalar_pantalla(tmp_path, T0) == 1
    l = (tmp_path / "transcripcion.txt").read_text().splitlines()
    assert l[0] == "[00:00:05] A: Hola, arrancamos."
    assert l[1] == "[00:01:00] B: Les muestro el tablero."
    assert l[2].startswith("[00:01:02] PANTALLA") and "Sebastian Cid" in l[2] and "empieza" in l[2]
    assert l[3].startswith("[00:01:04] PANTALLA") and "1.240 leads" in l[3] and "Sebastian Cid" in l[3]
    assert l[4].startswith("[00:02:50] PANTALLA") and "deja de" in l[4]
    assert l[5] == "[00:03:00] A: Listo, gracias."
    assert len(l) == 6


def test_sin_nada_descrito_no_toca_la_transcripcion(r, tmp_path):
    (tmp_path / "transcripcion.txt").write_text(TR)
    assert r.intercalar_pantalla(tmp_path, T0) == 0  # no hay pantalla.jsonl
    escribir(tmp_path, [{"t": iso(10), "evento": "inicio", "presentador": "Ana"}])
    assert r.intercalar_pantalla(tmp_path, T0) == 0  # empezó a presentar pero no alcanzó a describirse nada
    assert (tmp_path / "transcripcion.txt").read_text() == TR


def test_antes_del_audio_va_al_comienzo_y_despues_al_final(r, tmp_path):
    (tmp_path / "transcripcion.txt").write_text(TR)
    escribir(tmp_path, [{"t": iso(-30), "texto": "Una diapositiva de portada.", "presentador": None},
                        {"t": iso(400), "texto": "Un flujo con tres bloques.", "presentador": "Ana"}],
             extra="esto no es json\n")
    assert r.intercalar_pantalla(tmp_path, T0) == 2
    l = (tmp_path / "transcripcion.txt").read_text().splitlines()
    assert l[0].startswith("[00:00:00] PANTALLA") and "portada" in l[0] and "alguien" in l[0]
    assert l[-1].startswith("[00:06:40] PANTALLA") and "Ana" in l[-1] and "tres bloques" in l[-1]
    assert len(l) == 5


def test_inicio_del_audio(r, tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"entro_at": iso(8)}))
    (tmp_path / "audio-t0").write_text(f"{T0}\n")
    # sistema.ogg arranca cuando arrancó parec (audio-t0); las pistas WebRTC, más o menos cuando el bot entró
    assert r.inicio_audio(tmp_path, [str(tmp_path / "sistema.ogg")]) == pytest.approx(T0)
    assert r.inicio_audio(tmp_path, []) == pytest.approx(T0 + 8)
    (tmp_path / "audio-t0").unlink()
    assert r.inicio_audio(tmp_path, [str(tmp_path / "sistema.ogg")]) == pytest.approx(T0 + 8)
    (tmp_path / "meta.json").write_text("{}")
    assert r.inicio_audio(tmp_path, []) is None


def test_borra_las_imagenes_y_deja_los_textos(r, tmp_path):
    p = tmp_path / "pantalla"
    p.mkdir()
    for n in ("0001.jpg", "0002.jpg", "actual.jpg"):
        (p / n).write_bytes(b"\xff\xd8")
    (p / "indice.jsonl").write_text("{}\n")
    (tmp_path / "pantalla.jsonl").write_text("{}\n")
    assert r.borrar_capturas(tmp_path) == 3
    assert not list(p.glob("*.jpg"))
    assert (p / "indice.jsonl").exists() and (tmp_path / "pantalla.jsonl").exists()
    assert r.borrar_capturas(tmp_path / "no-existe") == 0


def test_transcribe_las_pistas_antes_que_el_altavoz(r, tmp_path, monkeypatch):
    """28-nov: desde la voz de Jerry (26-nov), sistema.ogg grababa la voz de Jerry en vez de la llamada (PulseAudio le
    pasaba la grabación al micrófono virtual) y las transcripciones quedaban solo con lo que dijo Jerry."""
    vol = {"pista-0.webm": -10.0, "pista-1.webm": -91.0, "sistema.ogg": -4.5}
    monkeypatch.setattr(r, "volumen_max", lambda f: vol[Path(f).name])
    for n in vol:
        (tmp_path / n).write_bytes(b"x")
    assert r.elegir_audio(tmp_path) == []  # [] = las pistas WebRTC (transcribir.py las mezcla)
    vol["pista-0.webm"] = -91.0
    assert r.elegir_audio(tmp_path) == [str(tmp_path / "sistema.ogg")]
    vol["sistema.ogg"] = -91.0
    assert r.elegir_audio(tmp_path) is None
