"""Revisión R10 (17-nov): los avisos de correo-jerry.py a Juan (tope, reintentos agotados, direcciones no anotadas) van a la
cola de WhatsApp de la bandeja (dm_bandeja.dm_juan), que solo vacía la pasada de la bandeja. Con state/dm-bandeja-off salen
directo, como los de encargo.py. Archivo aparte porque usa los fixtures automáticos de test_juan_wa.py.

    uv run -q --no-project --with pytest --with pyyaml python -m pytest -q -p no:cacheprovider test_correo_aviso_juan.py
"""
import importlib.util
import shutil
import time
from pathlib import Path

import dm_bandeja as db
from test_juan_wa import _juan_ya_escribio, _a_juan, _turno, _jw  # noqa: F401 (autouse: el chat de Juan está comprobado)
from test_dm_bandeja import e, C_JUAN  # noqa: F401
from test_wa_bandeja import w, _arrancar, _bandeja  # noqa: F401 (w es un fixture)

AQUI = Path(__file__).resolve().parent


def _cj(w, monkeypatch):
    """correo-jerry.py con HOME en la carpeta de la prueba (su state es el de la bandeja, como en hermes)."""
    monkeypatch.setenv("HOME", str(w.e.st.parent.parent))
    shutil.copy(AQUI / "encargo.py", w.e.st.parent / "encargo.py")   # ~/pipeline/encargo.py: lo usa para avisar directo
    sp = importlib.util.spec_from_file_location("correo_jerry_aviso", AQUI / "correo-jerry.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    assert m.STATE == w.e.st
    return m


def test_R10_sin_bandeja_el_aviso_del_correo_igual_le_llega_a_juan(w, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)   # la espera entre envíos de WhatsApp
    _arrancar(w.e)
    _turno(w)
    assert db._juan_via(db.Ctx([]))[0] == "wa"
    (w.e.st / "dm-bandeja-off").write_text("")          # la bandeja apagada (interruptor de siempre)
    cj = _cj(w, monkeypatch)
    st = {}
    assert cj.avisar_juan("Jerry 2.0: me llegó un correo de Francisco que no lancé: tope del día.", "correo:<x@y>", st)
    _bandeja()                                           # la pasada del cron: con dm-bandeja-off no hace nada
    assert not (_jw(w).get("cola") or []), "no quedó en la cola de la bandeja"
    assert _a_juan(w) or w.e.posts(C_JUAN), "le llegó a Juan (WhatsApp o Discord)"
    antes = len(_a_juan(w)) + len(w.e.posts(C_JUAN))
    assert cj.avisar_juan("Jerry 2.0: otra vez lo mismo", "correo:<x@y>", st)   # misma clave: una sola vez
    assert len(_a_juan(w)) + len(w.e.posts(C_JUAN)) == antes and "correo:<x@y>" in st["equipo"]["avisos"]


def test_R10_control_con_la_bandeja_prendida_el_aviso_sale_por_la_cola(w, monkeypatch):
    _arrancar(w.e)
    _turno(w)
    assert _cj(w, monkeypatch).avisar_juan("Jerry 2.0: me llegó un correo de Francisco que no lancé: tope del día.", "correo:<x@y>")
    _bandeja()
    assert any("tope del día" in x.get("texto", "") for x in _a_juan(w)), _a_juan(w)
