"""29-nov (Juan, decisión 1: «Segundo revisor»): revisar-pr.py --segundo. Cuando el camino rápido iba a dejarle a Juan un PR
que no es crítico (el revisor pide aprobación sin nombrar a nadie, «cambios» con 2 correcciones hechas o CI en rojo después de
la corrección), lo revisa un segundo revisor de otra familia (Claude Opus por la reserva; sin cupo, Kiro claude-opus-5.5,
con el motor de spec_doble.py). Le llegan el motivo, lo que dijo el primer revisor, el log del CI que falló, la issue y el
diff; deja state/veredictos/segundo-pr-<N>-<sha12>.json. Sin red: gh y el modelo son dobles.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_segundo_revisor_pr.py
(REVISAR_PR=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
PY = Path(os.environ.get("REVISAR_PR") or next((x for x in (AQUI / "revisar-pr.py", Path.home() / "pipeline" / "revisar-pr.py")
                                               if x.exists()), AQUI / "revisar-pr.py"))
SHA = "ab" * 20
PR = {"number": 12, "title": "Contacto por @usuario", "body": "Human Review Required - Yes: public API contract",
      "headRefOid": SHA, "headRefName": "hermes/conversations-12", "baseRefName": "main", "url": "https://x/pull/12",
      "files": [{"path": "apps/conversations/back/app/X.php", "additions": 3, "deletions": 1}],
      "closingIssuesReferences": [{"number": 5}]}
DIFF = "diff --git a/apps/conversations/back/app/X.php b/apps/conversations/back/app/X.php\n+ $q->where('workspace_id', $w);\n"
CHECKS = [{"bucket": "pass", "name": "front", "link": "https://github.com/F/F/actions/runs/111/job/1", "workflow": "ci"},
          {"bucket": "fail", "name": "Back — shard 5", "link": "https://github.com/F/F/actions/runs/222/job/2", "workflow": "ci"}]


@pytest.fixture
def rv(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("revisar_pr_segundo", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    st = tmp_path / "state"
    monkeypatch.setattr(m, "ST", st)
    monkeypatch.setattr(m, "VER", st / "veredictos")
    monkeypatch.setattr(m, "SPECS", st / "specs-doble")
    m.LLAMADAS, m.PEDIDOS, m.CHECKS = [], [], list(CHECKS)
    m.RESP = json.dumps({"veredicto": "aprobado", "resumen": "el contrato es aditivo y compatible", "hallazgos": [],
                         "ci": None, "solo_juan": None})

    def sh(*cmd, timeout=180, cwd=None, env=None):
        m.LLAMADAS.append(cmd)
        if cmd[:3] == ("gh", "pr", "view"):
            return 0, json.dumps(PR), ""
        if cmd[:3] == ("gh", "pr", "diff"):
            return 0, DIFF, ""
        if cmd[:3] == ("gh", "pr", "checks"):
            return (1 if any(c["bucket"] == "fail" for c in m.CHECKS) else 0), json.dumps(m.CHECKS), ""
        if cmd[:3] == ("gh", "run", "view"):
            return 0, "Back — shard 5\tRun tests\tPHP Fatal error: PaymentTriggerRateLimitTest crashed (segfault)\n", ""
        if cmd[:3] == ("gh", "issue", "view"):
            return 0, json.dumps({"number": 5, "title": "Agregar por @usuario", "body": "pedido de Ana", "comments": []}), ""
        raise AssertionError(f"sh inesperado: {cmd}")

    def motor(tarea_f, carpeta, hasta):
        m.PEDIDOS.append({"claude": tarea_f("claude"), "kiro": tarea_f("kiro"), "carpeta": carpeta, "hasta": hasta})
        if isinstance(m.RESP, Exception):
            raise m.RESP
        return m.RESP, "claude-opus"

    monkeypatch.setattr(m, "sh", sh)
    monkeypatch.setattr(m, "motor_segundo", motor)
    return m


def primero(m, v="cambios", sha=SHA, **extra):
    m.VER.mkdir(parents=True, exist_ok=True)
    (m.VER / f"pr-12-{sha[:12]}.json").write_text(json.dumps({"veredicto": v, "resumen": "falta filtrar", "hallazgos": [
        {"gravedad": "alta", "archivo": "X.php", "que": "sin where del workspace", "arreglo": "filtrar"}], **extra}))


def guardado(m):
    return json.loads((m.VER / f"segundo-pr-12-{SHA[:12]}.json").read_text())


def test_arma_el_pedido_con_el_motivo_el_primer_revisor_y_el_ci_y_guarda_el_veredicto(rv):
    primero(rv)
    rc = rv.segundo("12", "Funnelchat20/Funnelchat", "el revisor independiente dio «cambios», y ya hubo 2 correcciones")
    assert rc == 0
    (p,) = rv.PEDIDOS
    t = p["claude"]
    for x in ("SEGUNDO revisor", "ya hubo 2 correcciones", "sin where del workspace", "PaymentTriggerRateLimitTest",
              "Back — shard 5", "where('workspace_id'", "Agregar por @usuario", "solo_juan", "Human Review Required"):
        assert x in t, x
    assert "SPEC.json" in p["kiro"] and "SPEC.json" not in t
    g = guardado(rv)
    assert g["veredicto"] == "aprobado" and g["sha"] == SHA and g["pr"] == 12 and g["modelo"] == "claude-opus"
    assert g["veredicto_revisor"] == "cambios" and "2 correcciones" in g["motivo"] and g["solo_juan"] is None
    assert any(c[:4] == ("gh", "run", "view", "222") for c in rv.LLAMADAS)
    assert not any(c[:4] == ("gh", "run", "view", "111") for c in rv.LLAMADAS)   # solo los que fallaron


def test_ci_del_pr_no_puede_quedar_aprobado(rv):
    rv.RESP = json.dumps({"veredicto": "aprobado", "resumen": "r", "hallazgos": [], "ci": "del_pr", "solo_juan": None})
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "el CI está en rojo") == 1
    assert guardado(rv)["veredicto"] == "cambios"


def test_lo_que_es_de_juan_sale_1(rv):
    rv.RESP = json.dumps({"veredicto": "aprobado", "resumen": "r", "hallazgos": [], "ci": None,
                          "solo_juan": "el PR pide aplicar a mano un parche de .github"})
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "pide aprobación") == 1
    assert "parche" in guardado(rv)["solo_juan"]


def test_la_respuesta_puede_venir_en_un_bloque_de_codigo(rv):
    rv.RESP = "Revisé todo.\n```json\n" + json.dumps({"veredicto": "cambios", "resumen": "r", "hallazgos": [
        {"gravedad": "media", "archivo": "X.php", "que": "q", "arreglo": "a"}], "ci": None, "solo_juan": None}) + "\n```\n"
    rv.CHECKS = [CHECKS[0]]
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "x") == 1
    assert guardado(rv)["veredicto"] == "cambios" and guardado(rv)["hallazgos"][0]["que"] == "q"
    assert not any(c[:3] == ("gh", "run", "view") for c in rv.LLAMADAS)    # sin checks en rojo no baja logs


def test_respuesta_invalida_o_sin_cupo_sale_2_sin_guardar(rv):
    rv.RESP = "no sé"
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "x") == 2
    rv.RESP = RuntimeError("claude-tarea 75: sin cupo")
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "x") == 2
    assert not (rv.VER / f"segundo-pr-12-{SHA[:12]}.json").exists()


def test_apagado_no_revisa(rv):
    rv.ST.mkdir(parents=True, exist_ok=True)
    (rv.ST / "segundo-revisor-off").touch()
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "x") == 2 and rv.PEDIDOS == []


def test_lo_ya_revisado_no_se_repite_y_tiene_tope_por_dia(rv):
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "x") == 0
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "x") == 0 and len(rv.PEDIDOS) == 1
    (rv.VER / f"segundo-pr-12-{SHA[:12]}.json").unlink()
    (rv.VER / f"dia-segundo-{time.strftime('%Y-%m-%d')}.json").write_text(json.dumps({"n": rv.SEGUNDAS_DIA}))
    assert rv.segundo("12", "Funnelchat20/Funnelchat", "x") == 2 and len(rv.PEDIDOS) == 1


def test_main_con_segundo(rv, monkeypatch):
    monkeypatch.setattr("sys.argv", ["revisar-pr.py", "12", "--segundo", "--motivo", "pide aprobación sin nombre"])
    assert rv.main() == 0
    assert guardado(rv)["motivo"] == "pide aprobación sin nombre"
