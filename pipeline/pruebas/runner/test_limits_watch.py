"""23-nov (perfiles, carril runner, etapa 1; decisión 8 de Juan): limits-watch deja de medir cuentas locales de Claude
(claude-cuentas.json, ~/.claude-cuentaN, ~/.claude) y borra sus lecturas viejas de limits.json. Kiro sigue igual.
Necesita limits-watch.py junto a esta prueba (correr.sh lo copia o va como candidato); si no está, se salta.

    ~/pipeline/pruebas/correr.sh ~/.hermes/scripts/kiro-runner.py ~/.hermes/scripts/limits-watch.py \
        ~/jerry-console/agente/estado-flota.py ~/pipeline/autoreparar.py ~/pipeline/pruebas/runner/test_*.py \
        -- test_runner_cuentas_locales.py test_limits_watch.py test_estado_flota_cuentas.py
(con una copia en prueba, se pasa la copia en lugar del vivo)."""
import importlib.util
import json
import subprocess
import urllib.request
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent


@pytest.fixture
def lw(tmp_path, monkeypatch):
    p = AQUI / "limits-watch.py"
    if not p.exists():
        pytest.skip("limits-watch.py no está junto a las pruebas")
    sp = importlib.util.spec_from_file_location("limits_watch", p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    st = tmp_path / "pipeline" / "state"
    st.mkdir(parents=True)
    monkeypatch.setattr(m, "HOME", tmp_path)
    monkeypatch.setattr(m, "STATE_F", st / "limits.json")
    monkeypatch.setattr(m, "cuentas_kiro", lambda: [("principal", "")])
    monkeypatch.setattr(m, "kiro_usage", lambda xdg="": (100.0, 1000.0, 10.0, "2026-12-01"))

    def prohibido(*a, **k):
        raise AssertionError(f"limits-watch no debe lanzar procesos ni pedir nada a la red: {a[:1]}")
    monkeypatch.setattr(subprocess, "run", prohibido)
    monkeypatch.setattr(urllib.request, "urlopen", prohibido)
    m._st = st
    return m


def cuentas_y_lecturas_viejas(lw):
    """Lo que había en hermes el 23-nov: claude-cuentas.json con cuenta4 (y su carpeta con sesión) y las lecturas en limits.json."""
    d = lw.HOME / ".claude-cuenta4"
    d.mkdir()
    (d / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "x", "expiresAt": 0}}))
    (lw._st / "claude-cuentas.json").write_text(json.dumps([{"alias": "cuenta4", "dir": str(d)}]))
    lw.STATE_F.write_text(json.dumps({
        "claude_cuentas": {"cuenta4": {"five_hour": {"pct": 38}, "seven_day": {"pct": 43}}}, "claude_activa": "cuenta4",
        "claude_five_hour": {"pct": 38}, "claude_seven_day": {"pct": 43}, "claude_error": "x", "mode": "claude",
        "kiro_cuentas": {}, "kiro_activa": {"alias": "principal", "xdg": ""}}))


def test_no_mide_cuentas_locales_y_borra_las_lecturas_viejas(lw, capsys):
    cuentas_y_lecturas_viejas(lw)
    lw.main()
    st = json.loads(lw.STATE_F.read_text())
    assert not [k for k in st if k.startswith("claude_")], st.keys()
    assert st["mode"] == "kiro"
    assert st["kiro_activa"] == {"alias": "principal", "xdg": ""}
    assert "Claude" not in capsys.readouterr().out
    for viejo in ("claude_usage", "cuentas_claude", "CUENTAS_F", "unblock_rate_limited"):
        assert not hasattr(lw, viejo), viejo


def test_sin_archivos_no_falla(lw, capsys):
    lw.main()                                            # sin limits.json ni claude-cuentas.json
    st = json.loads(lw.STATE_F.read_text())
    assert st["mode"] == "kiro" and st["kiro"]["last"]["pct"] == 10.0
    assert "Claude" not in capsys.readouterr().out       # el primer tick solo anuncia la cuenta de Kiro
    lw.main()
    assert capsys.readouterr().out == ""                 # después, tick silencioso


@pytest.mark.parametrize("forzado,esperado", [(None, "kiro"), ("auto", "kiro"), ("kiro", "kiro"), ("claude", "claude")])
def test_modo_sigue_a_force_mode(lw, forzado, esperado):
    if forzado:
        (lw._st / "force-mode").write_text(forzado + "\n")
    lw.main()
    assert json.loads(lw.STATE_F.read_text())["mode"] == esperado


def test_kiro_sigue_avisando_umbrales(lw, monkeypatch, capsys):
    lw.main()                                            # 10 %: primera lectura
    capsys.readouterr()
    monkeypatch.setattr(lw, "kiro_usage", lambda xdg="": (950.0, 1000.0, 95.0, "2026-12-01"))
    lw.main()
    out = capsys.readouterr().out
    assert "Kiro · créditos" in out and "95%" in out
