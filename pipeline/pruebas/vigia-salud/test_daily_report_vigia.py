"""23-nov (alarmas): el reporte diario suma la sección de vigia-salud.py (fotos de los VPS y vigilantes que fallan en
silencio). Sin kanban, GitHub ni Discord: todo falso y en una carpeta temporal; corre en --dry (imprime, no manda)."""
import importlib.util
import json
import shutil
import time
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent


@pytest.fixture
def rep(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "pipeline" / "state" / "flota").mkdir(parents=True)
    (tmp_path / "pipeline" / "logs").mkdir()
    (tmp_path / "pipeline" / "kiro-runner.log").write_text("")
    shutil.copy(AQUI / "vigia-salud.py", tmp_path / "pipeline" / "vigia-salud.py")
    sp = importlib.util.spec_from_file_location("daily_report_prueba", AQUI / "daily-report.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m.HOME, m.STATE, m.OUTDIR = tmp_path, tmp_path / "pipeline" / "state", tmp_path / "pipeline" / "reportes"
    m.DRY = True
    monkeypatch.setattr(m, "kb_json", lambda *a: [])
    monkeypatch.setattr(m, "sh", lambda *a, **k: "Filesystem Size Used Avail Use% Mounted\n/dev/x 100G 50G 50G 50% /\n"
                        if a[0] == "df" else "[]")
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="", returncode=0))
    return m


def foto(home, host, edad):
    (home / "pipeline" / "state" / "flota" / f"{host}.json").write_text(json.dumps({"ts": int(time.time() - edad)}))


def test_reporte_con_vigilante_fallando_y_vps_sin_foto(rep, capsys):
    st = rep.HOME / "pipeline" / "state"
    (st / "reparto.json").write_text(json.dumps({"principal": "jerry-2", "repos": {"a": "jerry-3", "c": "jerry-4"}}))
    foto(rep.HOME, "jerry-2", 20)
    foto(rep.HOME, "jerry-3", 20)
    foto(rep.HOME, "jerry-4", 3 * 3600)
    desde = time.strftime("%Y-%m-%dT%H:%M+00:00", time.gmtime(time.time() - 30 * 3600))
    (st / "salud-mensajeria.json").write_text(json.dumps({"_falla": {"desde": desde, "n": 60}}))
    rep.main()
    out = capsys.readouterr().out
    assert "**Vigilancia de Jerry** (vigia-salud)" in out
    assert "vps3 **sin foto hace 3 h 0 min**" in out and "hermes al día" in out
    assert "salud-mensajeria: hace 30 h" in out
    assert "vigilante(s) fallan hace más de 24 h aunque su unidad sale bien: salud-mensajeria" in out
    assert "VPS sin foto de estado: jerry-4" in out
    assert "**Servidor**" in out


def test_reporte_sin_vigia_instalado_sigue(rep, capsys):
    (rep.HOME / "pipeline" / "vigia-salud.py").unlink()
    rep.main()
    out = capsys.readouterr().out
    assert "(vigilancia de Jerry no disponible" in out and "**Servidor**" in out
