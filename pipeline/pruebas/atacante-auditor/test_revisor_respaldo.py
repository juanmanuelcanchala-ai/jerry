"""30-nov (Juan: «pon de fallback revisión con claude en otra sesión mientras vuelven los créditos de kiro o usa también
claude-tarea con codex»): revisar-pr.py sin cupo de Kiro revisa primero con Codex (claude-tarea --proveedor codex) y, si no
puede, Claude. Sin cupo de Kiro (claude-tarea caben --kiro = 0, o claude-tarea sale con 75) revisa con Claude Opus por la reserva en una
sesión aparte (motor_segundo, solo lectura). Interruptor state/revisor-claude-off. Sin red: gh, claude-tarea y el modelo
son dobles.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_revisor_respaldo.py
(REVISAR_PR=<ruta> para probar otra copia)
"""
import importlib.util
import json
from pathlib import Path

import pytest

from test_segundo_revisor_pr import PY, PR, DIFF, SHA

APROBADO = {"veredicto": "aprobado", "resumen": "filtra por workspace", "hallazgos": [], "critico": [], "requiere_aprobacion": None}


@pytest.fixture
def rv(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("revisar_pr_respaldo", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    st = tmp_path / "state"
    monkeypatch.setattr(m, "ST", st)
    monkeypatch.setattr(m, "VER", st / "veredictos")
    monkeypatch.setattr(m, "SPECS", st / "specs-doble")
    m.KIRO, m.PEDIDOS, m.CODEX = [], [], []
    m.KIRO_RC = 75                  # claude-tarea en Kiro: 75 = sin cupo; "ok" = escribe VEREDICTO.json
    m.CODEX_RC = 75                 # claude-tarea --proveedor codex: 75 = lleno; "ok" = escribe CODEX_VER
    m.CODEX_VER = {"veredicto": "aprobado", "resumen": "codex", "hallazgos": [], "critico": [], "requiere_aprobacion": None}
    m.CABEN_CERO = True             # claude-tarea caben --kiro
    m.RESP = json.dumps({"veredicto": "aprobado", "resumen": "ok", "hallazgos": [], "critico": [], "requiere_aprobacion": None})

    def sh(*cmd, timeout=180, cwd=None, env=None):
        if str(cmd[0]).endswith("claude-tarea") and "codex" in cmd:
            m.CODEX.append(cmd)
            if m.CODEX_RC == "ok":
                (Path(cwd) / "VEREDICTO.json").write_text(json.dumps(m.CODEX_VER))
                assert (Path(cwd) / "REVISION.md").exists() and (Path(cwd) / "DIFF.patch").exists()
                return 0, "", ""
            return m.CODEX_RC, "", "Codex lleno"
        if str(cmd[0]).endswith("claude-tarea"):
            m.KIRO.append(cmd)
            if m.KIRO_RC == "ok":
                (Path(cwd) / "VEREDICTO.json").write_text(json.dumps(APROBADO))
                return 0, "", ""
            return m.KIRO_RC, "", "sin cupo de Kiro"
        if cmd[:3] == ("gh", "pr", "view"):
            return 0, json.dumps(PR), ""
        if cmd[:3] == ("gh", "pr", "diff"):
            return 0, DIFF, ""
        if cmd[:3] == ("gh", "issue", "view"):
            return 0, json.dumps({"number": 5, "title": "Agregar por @usuario", "body": "pedido de Ana", "comments": []}), ""
        raise AssertionError(f"sh inesperado: {cmd}")

    def motor(tarea_f, carpeta, hasta):
        m.PEDIDOS.append({"claude": tarea_f("claude"), "kiro": tarea_f("kiro")})
        if isinstance(m.RESP, Exception):
            raise m.RESP
        return m.RESP, "claude-opus"

    monkeypatch.setattr(m, "sh", sh)
    monkeypatch.setattr(m, "motor_claude", motor)   # el respaldo es solo Claude (sin caer a Kiro)
    monkeypatch.setattr(m, "motor_segundo", lambda *a: (_ for _ in ()).throw(AssertionError("el respaldo no usa motor_segundo")))
    monkeypatch.setattr(m, "kiro_sin_cupo", lambda: m.CABEN_CERO)
    monkeypatch.setattr("sys.argv", ["revisar-pr.py", "12"])
    return m


def guardado(m):
    f = m.VER / f"pr-12-{SHA[:12]}.json"
    return json.loads(f.read_text()) if f.exists() else None


def test_sin_cupo_de_kiro_revisa_claude_en_una_sesion_aparte_y_guarda_el_veredicto(rv):
    assert rv.main() == 0
    assert rv.KIRO == []   # ni intenta Kiro
    [c] = rv.CODEX         # Codex primero (lleno: 75)
    assert c[1:3] == ("--proveedor", "codex") and "--no-esperar" in c and rv.PEDIDO in c and "--modelo" not in c
    [p] = rv.PEDIDOS
    t = p["claude"]
    assert "con Claude, como tú" in t and "desconfía el doble" in t and "Tu respuesta es el veredicto" in t
    assert "VEREDICTO.json" not in t and "Responde solo con ese JSON" in t
    assert "# PR.md" in t and "Contacto por @usuario" in t and "# DIFF.patch" in t and "workspace_id" in t
    v = guardado(rv)
    assert v["veredicto"] == "aprobado" and v["respaldo"] is True and v["sha"] == SHA and v["pr"] == 12
    assert v["modelo"] == "claude-opus (respaldo: Kiro sin cupo)"


def test_kiro_dice_que_hay_cupo_pero_claude_tarea_sale_con_75_y_va_el_respaldo(rv):
    rv.CABEN_CERO = False
    rv.RESP = json.dumps({"veredicto": "cambios", "resumen": "falta un test", "hallazgos": [
        {"gravedad": "media", "archivo": "X.php", "que": "sin test", "arreglo": "agregar"}], "critico": [], "requiere_aprobacion": None})
    assert rv.main() == 1
    assert len(rv.KIRO) == 1   # 75: no prueba el otro modelo de Kiro
    assert guardado(rv)["veredicto"] == "cambios" and guardado(rv)["respaldo"] is True


def test_con_kiro_no_se_usa_claude(rv):
    rv.CABEN_CERO, rv.KIRO_RC = False, "ok"
    assert rv.main() == 0
    assert len(rv.KIRO) == 1 and rv.PEDIDOS == []
    v = guardado(rv)
    assert v["modelo"] == "gpt-5.6-sol" and "respaldo" not in v


def test_kiro_que_falla_por_otra_cosa_no_cae_a_claude(rv):
    rv.CABEN_CERO, rv.KIRO_RC = False, 1
    assert rv.main() == 2
    assert len(rv.KIRO) == 2 and rv.PEDIDOS == [] and guardado(rv) is None


def test_con_el_interruptor_no_hay_respaldo(rv):
    rv.ST.mkdir(parents=True, exist_ok=True)
    (rv.ST / "revisor-respaldo-off").touch()
    assert rv.main() == 2
    assert len(rv.KIRO) == 1 and rv.CODEX == [] and rv.PEDIDOS == [] and guardado(rv) is None   # intenta Kiro como antes


def test_sin_kiro_revisa_codex_y_no_hace_falta_claude(rv):
    rv.CODEX_RC = "ok"
    assert rv.main() == 0
    assert rv.KIRO == [] and len(rv.CODEX) == 1 and rv.PEDIDOS == []
    v = guardado(rv)
    assert v["resumen"] == "codex" and v["modelo"] == "codex (respaldo: Kiro sin cupo)" and v["respaldo"] is True


def test_codex_con_un_veredicto_que_no_sirve_pasa_a_claude(rv):
    rv.CODEX_RC, rv.CODEX_VER = "ok", {"veredicto": "quizás"}
    assert rv.main() == 0
    assert len(rv.CODEX) == 1 and len(rv.PEDIDOS) == 1
    assert guardado(rv)["modelo"] == "claude-opus (respaldo: Kiro sin cupo)"


def test_interruptores_por_paso(rv):
    rv.ST.mkdir(parents=True, exist_ok=True)
    (rv.ST / "revisor-codex-off").touch()
    assert rv.main() == 0
    assert rv.CODEX == [] and len(rv.PEDIDOS) == 1   # sin Codex, directo a Claude
    (rv.VER / f"pr-12-{SHA[:12]}.json").unlink()
    (rv.ST / "revisor-claude-off").touch()
    assert rv.main() == 2 and len(rv.PEDIDOS) == 1 and guardado(rv) is None   # ni Codex ni Claude


@pytest.mark.parametrize("resp", [RuntimeError("SinCupo: claude-tarea 75"), "no sé", json.dumps({"veredicto": "quizás"})])
def test_si_claude_tampoco_puede_no_queda_veredicto(rv, resp):
    rv.RESP = resp
    assert rv.main() == 2
    assert guardado(rv) is None
