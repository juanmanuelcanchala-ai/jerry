"""30-nov (optimizador, Juan: «usa de fallback claude mientras tanto»): la mitad GPT de la spec doble con respaldo de Claude
cuando Kiro no tiene cupo. Sin red ni modelos: llamar_kiro, llamar_claude y `caben --kiro` son dobles.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/specs/test_spec_doble_respaldo.py
(SPEC_DOBLE=<ruta> para probar otra copia)
"""
import importlib.util
import os
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("SPEC_DOBLE") or next((x for x in (AQUI / "spec_doble.py", Path.home() / "pipeline" / "spec_doble.py")
                                                   if x.exists()), AQUI / "spec_doble.py"))


@pytest.fixture
def m(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("spec_doble_respaldo_prueba", SCRIPT)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    st = tmp_path / "state"
    st.mkdir()
    for k, v in {"HOME": tmp_path, "STATE": st, "DIR": st / "specs-doble", "LOG": tmp_path / "spec-doble.log"}.items():
        monkeypatch.setattr(mod, k, v)
    mod.logs, mod.kiro, mod.claude = [], [], []
    monkeypatch.setattr(mod, "log", lambda s: mod.logs.append(s))

    def kiro(modelo, tarea, carpeta, timeout, desc):
        mod.kiro.append(modelo)
        raise mod.SinCupo(f"{modelo}: Kiro sin cupo")

    def claude(prompt, timeout, herramientas, desc, **k):
        mod.claude.append({"prompt": prompt, "herramientas": herramientas, "k": k})
        return '{"spec": "de claude"}'
    monkeypatch.setattr(mod, "llamar_kiro", kiro)
    monkeypatch.setattr(mod, "llamar_claude", claude)
    return mod


def test_el_motor_de_la_mitad_gpt_es_el_del_respaldo(m):
    assert m.MOTORES["gpt"] is m.motor_gpt_respaldo and m.MOTORES["opus"] is m.motor_opus


def test_sin_cupo_de_kiro_va_directo_a_claude(m, monkeypatch):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    raw, modelo = m.motor_gpt_respaldo(lambda motor: f"tarea {motor}", m.DIR / "gpt", time.time() + 300)
    assert m.kiro == [] and raw == '{"spec": "de claude"}' and "claude" in modelo and "respaldo" in modelo
    assert m.claude[0]["prompt"] == "tarea claude" and m.claude[0]["k"] == {}      # mismo llamar_claude que la mitad Opus


def test_kiro_sale_sin_cupo_y_cae_a_claude(m, monkeypatch):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: False)
    raw, modelo = m.motor_gpt_respaldo(lambda motor: f"tarea {motor}", m.DIR / "gpt", time.time() + 300)
    assert m.kiro == ["gpt-5.6-sol"] and "claude" in modelo


def test_el_reintento_de_formato_va_sin_herramientas(m, monkeypatch):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    m.motor_gpt_respaldo(lambda motor: "x", m.DIR / "gpt", time.time() + 300, herramientas=False)
    assert m.claude[0]["herramientas"] is False


def test_interruptor_deja_todo_como_antes(m, monkeypatch):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    (m.STATE / "spec-doble-respaldo-off").write_text("")
    with pytest.raises(m.SinCupo):
        m.motor_gpt_respaldo(lambda motor: "x", m.DIR / "gpt", time.time() + 300)
    assert m.claude == [] and m.kiro == ["gpt-5.6-sol"]


def test_sin_tiempo_no_lanza_claude(m, monkeypatch):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    with pytest.raises(m.MotorError):
        m.motor_gpt_respaldo(lambda motor: "x", m.DIR / "gpt", time.time() + 30)
    assert m.claude == []


def test_con_cupo_de_kiro_no_toca_claude(m, monkeypatch):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: False)
    monkeypatch.setattr(m, "llamar_kiro", lambda modelo, tarea, carpeta, timeout, desc: '{"spec": "gpt"}')
    raw, modelo = m.motor_gpt_respaldo(lambda motor: "x", m.DIR / "gpt", time.time() + 300)
    assert modelo == "gpt-5.6-sol" and m.claude == []


def test_llamar_claude_sin_argumentos_nuevos_corre_como_antes(m, monkeypatch, tmp_path):
    """La firma nueva (cwd, dirs, tipo) no cambia la llamada de siempre: cwd = RO, tipo jerry-spec, sin --add-dir."""
    sp = importlib.util.spec_from_file_location("sd_real", SCRIPT)
    real = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(real)
    vistos = []

    def correr(cmd, entrada, cwd, env, timeout):
        vistos.append((cmd, cwd))
        return 0, '{"result": "ok", "is_error": false}', ""
    monkeypatch.setattr(real, "correr", correr)
    monkeypatch.setattr(real, "_kr", lambda: None)
    assert real.llamar_claude("p", 100, True, "d") == "ok"
    cmd, cwd = vistos[0]
    assert cwd == real.RO and "--add-dir" not in cmd and cmd[cmd.index("--tipo") + 1] == "jerry-spec"
    vistos.clear()
    real.llamar_claude("p", 100, True, "d", cwd=tmp_path, dirs=(tmp_path / "wt",), tipo="jerry-atacante")
    cmd, cwd = vistos[0]
    assert cwd == tmp_path and cmd[cmd.index("--add-dir") + 1] == str(tmp_path / "wt")
    assert cmd[cmd.index("--tipo") + 1] == "jerry-atacante"
