"""28-nov: lo que vio el auditor determinista (auditar-pr.py) llega al PR.md del revisor (revisar-pr.py auditor_de).

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_revisor_auditor.py
(REVISAR_PR=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
from pathlib import Path

AQUI = Path(__file__).resolve().parent
PY = Path(os.environ.get("REVISAR_PR") or next((x for x in (AQUI / "revisar-pr.py", Path.home() / "pipeline" / "revisar-pr.py")
                                               if x.exists()), AQUI / "revisar-pr.py"))
SHA = "12" * 20


def cargar(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("revisar_pr_auditor", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    monkeypatch.setattr(m, "ST", tmp_path / "state")
    return m


def test_sin_veredicto_del_auditor_no_agrega_nada(tmp_path, monkeypatch):
    m = cargar(tmp_path, monkeypatch)
    assert m.auditor_de(30, SHA) == ""


def test_con_bloqueantes_y_avisos_los_lista(tmp_path, monkeypatch):
    m = cargar(tmp_path, monkeypatch)
    d = tmp_path / "state" / "auditor-pr"
    d.mkdir(parents=True)
    (d / f"pr-30-{SHA[:12]}.json").write_text(json.dumps({
        "bloqueantes": [{"archivo": "apps/stats/src/a.test.ts", "motivo": "agrega 1 salto de test (it.only)"}],
        "avisos": [{"archivo": "apps/stats/src/a.ts", "motivo": "cambia código y no agrega ninguna prueba"}]}))
    t = m.auditor_de(30, SHA)
    assert "## Auditor determinista" in t and "BLOQUEA apps/stats/src/a.test.ts: agrega 1 salto" in t
    assert "aviso apps/stats/src/a.ts" in t
    assert m.auditor_de(30, "99" * 20) == ""                              # otro head: nada


def test_veredicto_limpio_no_agrega_ruido(tmp_path, monkeypatch):
    m = cargar(tmp_path, monkeypatch)
    d = tmp_path / "state" / "auditor-pr"
    d.mkdir(parents=True)
    (d / f"pr-30-{SHA[:12]}.json").write_text(json.dumps({"bloqueantes": [], "avisos": []}))
    assert m.auditor_de(30, SHA) == ""
