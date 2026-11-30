"""30-nov (optimizador, Juan: «usa de fallback claude mientras tanto»): el respaldo con Claude del atacante (atacar-pr.py)
cuando Kiro no tiene cupo. Sin red ni modelo: claude-tarea (sh), `caben --kiro` y spec_doble.llamar_claude son dobles.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_atacante_respaldo.py
(ATACAR_PR=<ruta> para probar otra copia)
"""
import importlib.util
import json
import os
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
PY = Path(os.environ.get("ATACAR_PR") or next((x for x in (AQUI / "atacar-pr.py", Path.home() / "pipeline" / "atacar-pr.py")
                                               if x.exists()), AQUI / "atacar-pr.py"))

FALSO_SD = '''
import json
LLAMADAS = []
RESPUESTA = {"r": '{"hallazgos": []}'}
class SinCupo(Exception):
    pass
def extraer_json(raw):
    s = (raw or "").strip()
    try:
        return json.loads(s[s.find("{"):s.rfind("}") + 1])
    except Exception:
        return None
def llamar_claude(prompt, timeout, herramientas, desc, cwd=None, dirs=(), tipo="jerry-spec"):
    LLAMADAS.append({"prompt": prompt, "timeout": timeout, "cwd": str(cwd), "dirs": [str(d) for d in dirs], "tipo": tipo})
    r = RESPUESTA["r"]
    if r == "SINCUPO":
        raise SinCupo("ninguna cuenta de Claude disponible")
    return r
'''


@pytest.fixture
def m(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("atacar_pr_respaldo", PY)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    st = tmp_path / "state"
    st.mkdir()
    (tmp_path / "pipe").mkdir()
    (tmp_path / "pipe" / "spec_doble.py").write_text(FALSO_SD)
    monkeypatch.setattr(mod, "ST", st)
    monkeypatch.setattr(mod, "PIPE", tmp_path / "pipe")
    mod.SH = []

    def sh(cmd, cwd=None, env=None, timeout=600, entrada=None):
        mod.SH.append(cmd)
        return mod.RC_KIRO, "salida de kiro"
    monkeypatch.setattr(mod, "sh", sh)
    mod.RC_KIRO = 75
    return mod


def test_sin_cupo_de_kiro_va_directo_a_claude_sin_lanzar_kiro(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    c = tmp_path / "c"
    c.mkdir()
    d, modelo, _ = m.llamar_modelo(c, "HALLAZGOS.json", 14)
    assert d == {"hallazgos": []} and "claude" in modelo and "respaldo" in modelo
    assert m.SH == []                                                          # nunca lanzó Kiro
    assert json.loads((c / "HALLAZGOS.json").read_text()) == {"hallazgos": []}  # el JSON queda donde lo espera principal()


def test_kiro_sale_con_75_y_cae_a_claude(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: False)
    c = tmp_path / "c"
    c.mkdir()
    d, modelo, _ = m.llamar_modelo(c, "PRUEBA.json", 14)
    assert len(m.SH) == 1 and "gpt-5.6-sol" in m.SH[0]                          # probó Kiro una vez, no el segundo modelo
    assert d == {"hallazgos": []} and "claude" in modelo


def test_claude_corre_en_la_carpeta_con_el_worktree_y_su_tipo(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    (m.PIPE / "spec_doble.py").write_text(FALSO_SD.replace("    LLAMADAS.append(", "    open(%r, 'w').write(json.dumps("
                                                           "{'cwd': str(cwd), 'dirs': [str(d) for d in dirs], 'tipo': tipo, "
                                                           "'timeout': timeout}))\n    LLAMADAS.append(" % str(tmp_path / "args.json")))
    c = tmp_path / "c"
    c.mkdir()
    m.llamar_modelo(c, "HALLAZGOS.json", 14)
    a = json.loads((tmp_path / "args.json").read_text())
    assert a == {"cwd": str(c), "dirs": [str(m.WTS)], "tipo": "jerry-atacante", "timeout": 14 * 60}


def test_sin_cupo_de_claude_no_se_pudo(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    (m.PIPE / "spec_doble.py").write_text(FALSO_SD.replace('{"r": \'{"hallazgos": []}\'}', '{"r": "SINCUPO"}'))
    c = tmp_path / "c"
    c.mkdir()
    d, modelo, salida = m.llamar_modelo(c, "HALLAZGOS.json", 14)
    assert d is None and modelo is None and "SinCupo" in salida


def test_interruptor_apaga_el_respaldo(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: True)
    (m.ST / "atacante-respaldo-off").write_text("")
    c = tmp_path / "c"
    c.mkdir()
    d, modelo, _ = m.llamar_modelo(c, "HALLAZGOS.json", 14)
    assert d is None and len(m.SH) == 1                                        # como antes: Kiro, sale 75, nada más


def test_con_cupo_de_kiro_no_toca_claude(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: False)
    c = tmp_path / "c"
    c.mkdir()

    def sh(cmd, cwd=None, env=None, timeout=600, entrada=None):
        (Path(cwd) / "HALLAZGOS.json").write_text('{"hallazgos": [1]}')
        return 0, "ok"
    monkeypatch.setattr(m, "sh", sh)
    d, modelo, _ = m.llamar_modelo(c, "HALLAZGOS.json", 14)
    assert d == {"hallazgos": [1]} and modelo == "gpt-5.6-sol"
