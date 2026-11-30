"""Pruebas de prod-mono.py sin red: gh, hallazgo y los archivos de estado son falsos (23-nov, vigilantes ciegos).

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q test_prod_mono.py
(PROD_MONO=<ruta> para probar otra copia del script; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import sys
import time
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("PROD_MONO") or next((x for x in (AQUI / "prod-mono.py", Path.home() / "pipeline" / "prod-mono.py")
                                                 if x.exists()), AQUI / "prod-mono.py"))
MERGE = "2026-11-20T10:00:00Z"
DESPUES = "2026-11-20T10:30:00Z"


class FakeGH:
    def __init__(self):
        self.prs, self.runs, self.jobs, self.llamadas = {}, {}, {}, []

    def __call__(self, *a):
        self.llamadas.append(a)
        if a[:2] == ("pr", "view"):
            return self.prs[a[2]]
        if a[:2] == ("run", "list"):
            wf = a[a.index("--workflow") + 1]
            if wf not in self.runs:
                raise RuntimeError(f"HTTP 404: workflow {wf} not found on the default branch "
                                   f"(https://api.github.com/repos/Funnelchat20/Funnelchat/actions/workflows/{wf})")
            return self.runs[wf]
        if a[:2] == ("run", "view"):
            return {"jobs": self.jobs.get(a[2], [])}
        if a[0] == "api" and "/compare/" in a[1]:
            return {"status": "ahead"}
        raise AssertionError(f"llamada inesperada a gh: {a}")

    def run_lists(self, wf=None):
        return [c for c in self.llamadas if c[:2] == ("run", "list") and (wf is None or wf in c)]


def pr(num, labels=(), files=(), state="MERGED"):
    return {"state": state, "mergedAt": MERGE if state == "MERGED" else None, "mergeCommit": {"oid": f"sha{num}"},
            "labels": [{"name": l} for l in labels], "title": f"PR {num}", "files": [{"path": f} for f in files]}


def run(rid, job, concl="success"):
    return {"databaseId": rid, "conclusion": "success", "status": "completed", "createdAt": DESPUES, "headSha": f"h{rid}",
            "url": f"https://github.com/Funnelchat20/funnelchat/actions/runs/{rid}", "event": "push"}, \
        [{"name": job, "conclusion": concl}]


@pytest.fixture
def pm(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("prod_mono_prueba", str(SCRIPT))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    st = tmp_path / "state"
    st.mkdir()
    monkeypatch.setattr(m, "HOME", tmp_path)
    monkeypatch.setattr(m, "STATE", st)
    monkeypatch.setattr(m, "PROD", st / "produccion.jsonl")
    monkeypatch.setattr(m, "AVISOS", tmp_path / "avisar-en-prod.json")
    if hasattr(m, "EST_F"):
        monkeypatch.setattr(m, "EST_F", st / "prod-mono.json")
    monkeypatch.setattr(m, "SECO", False)
    m.salida = []
    monkeypatch.setattr(m, "log", lambda msg: m.salida.append(msg))
    m.fake = FakeGH()
    monkeypatch.setattr(m, "gh", m.fake)
    m.hallazgos = []
    monkeypatch.setitem(sys.modules, "hallazgo", types.SimpleNamespace(anotar=lambda *a: m.hallazgos.append(a)))
    return m


def promesas(pm, **prs):
    pm.AVISOS.write_text(json.dumps({f"Funnelchat#{k}": {"estado": "pendiente", "jid": "x@g.us",
                                                          "pr_monorepo": f"https://github.com/Funnelchat20/funnelchat/pull/{n}"}
                                     for k, n in prs.items()}))


def eventos(pm):
    return [json.loads(l) for l in pm.PROD.read_text().splitlines()] if pm.PROD.exists() else []


def test_nova_usa_nova_build_image_y_deploy_ecs(pm):
    promesas(pm, **{"663": "676"})
    pm.fake.prs["676"] = pr(676, ["app:nova"], ["apps/nova/nova/backend/x.py"])
    r, jobs = run(1, "deploy-ecs")
    pm.fake.runs["nova-build-image.yml"] = [r]
    pm.fake.jobs["1"] = jobs
    pm.main()
    [ev] = eventos(pm)
    assert ev["evento"] == "produccion" and ev["app"] == "nova" and ev["issues"] == ["Funnelchat#663"]
    assert "nova-build-image.yml" in ev["deploy"]
    assert not pm.fake.run_lists("nova-deploy.yml")


def test_nova_sin_deploy_ecs_no_es_produccion(pm):
    promesas(pm, **{"731": "731"})
    pm.fake.prs["731"] = pr(731, ["app:nova"], ["apps/nova/nova/backend/x.py"])
    r, jobs = run(2, "deploy-ecs", concl="skipped")   # un workflow_dispatch desde una rama no despliega
    pm.fake.runs["nova-build-image.yml"] = [r]
    pm.fake.jobs["2"] = jobs
    pm.main()
    assert eventos(pm) == []


def test_workflow_404_se_anota_una_vez_y_no_se_pide_cada_pasada(pm):
    promesas(pm, **{"900": "901"})
    pm.fake.prs["901"] = pr(901, ["app:webhook-service"], ["apps/webhook-service/cmd/x.go"])
    pm.main()
    assert len(pm.fake.run_lists()) == 1
    assert len([l for l in pm.salida if "404" in l]) == 1 and len(pm.hallazgos) == 1
    pm.main()
    pm.main()   # 20 min después: ni se pide ni se repite el log ni el hallazgo
    assert len(pm.fake.run_lists()) == 1
    assert len([l for l in pm.salida if "404" in l]) == 1 and len(pm.hallazgos) == 1
    est = json.loads(pm.EST_F.read_text())
    est["sin_workflow"]["webhook-service-deploy.yml"]["revisado"] -= 86400 + 1
    pm.EST_F.write_text(json.dumps(est))
    pm.main()   # al día siguiente se vuelve a pedir una vez, en silencio
    assert len(pm.fake.run_lists()) == 2
    assert len([l for l in pm.salida if "404" in l]) == 1 and len(pm.hallazgos) == 1


def test_workflow_que_aparece_vuelve_a_mirarse(pm):
    promesas(pm, **{"900": "901"})
    pm.fake.prs["901"] = pr(901, ["app:webhook-service"], ["apps/webhook-service/cmd/x.go"])
    pm.main()
    est = json.loads(pm.EST_F.read_text())
    est["sin_workflow"]["webhook-service-deploy.yml"]["revisado"] = 0
    pm.EST_F.write_text(json.dumps(est))
    r, jobs = run(3, "marcar-produccion / marcar")
    pm.fake.runs["webhook-service-deploy.yml"] = [r]
    pm.fake.jobs["3"] = jobs
    pm.main()
    assert len(eventos(pm)) == 1
    assert "webhook-service-deploy.yml" not in json.loads(pm.EST_F.read_text())["sin_workflow"]


def test_pr_sin_etiqueta_app_sale_de_los_archivos(pm):
    promesas(pm, **{"710": "711"})
    pm.fake.prs["711"] = pr(711, [], ["apps/super-agents/back/app/X.php", "apps/super-agents/back/tests/XTest.php"])
    pm.fake.runs["super-agents-deploy.yml"] = []
    pm.main()   # todavía sin deploy
    assert eventos(pm) == []
    notas = [l for l in pm.salida if "711" in l]
    assert len(notas) == 1 and "le falta app:super-agents" in notas[0]
    r, jobs = run(4, "marcar-produccion / marcar")
    pm.fake.runs["super-agents-deploy.yml"] = [r]
    pm.fake.jobs["4"] = jobs
    pm.main()
    [ev] = eventos(pm)
    assert ev["app"] == "super-agents" and "super-agents-deploy.yml" in ev["deploy"]
    assert len([l for l in pm.salida if "le falta" in l]) == 1   # la nota no se repite


def test_pr_de_varias_apps_sin_etiqueta_se_dice_una_vez(pm):
    promesas(pm, **{"5": "6"})
    pm.fake.prs["6"] = pr(6, [], ["apps/nova/x.py", "apps/accounts/back/y.php"])
    for _ in range(3):
        pm.main()
    assert len([l for l in pm.salida if "no sé qué deploy mirar" in l]) == 1
    assert pm.fake.run_lists() == [] and eventos(pm) == []


def test_backoffice_marca_produccion_con_el_job_marcar(pm):
    promesas(pm, **{"7": "8"})
    pm.fake.prs["8"] = pr(8, ["app:backoffice"], ["apps/backoffice/src/page.tsx"])
    r, jobs = run(5, "marcar / marcar")
    pm.fake.runs["backoffice-deploy.yml"] = [r]
    pm.fake.jobs["5"] = jobs
    pm.main()
    assert len(eventos(pm)) == 1


def test_seco_no_escribe_estado_ni_produccion(pm, monkeypatch):
    monkeypatch.setattr(pm, "SECO", True)
    promesas(pm, **{"900": "901", "663": "676"})
    pm.fake.prs["901"] = pr(901, ["app:webhook-service"], ["apps/webhook-service/cmd/x.go"])
    pm.fake.prs["676"] = pr(676, ["app:nova"], ["apps/nova/x.py"])
    r, jobs = run(1, "deploy-ecs")
    pm.fake.runs["nova-build-image.yml"] = [r]
    pm.fake.jobs["1"] = jobs
    pm.main()
    assert not pm.PROD.exists() and not pm.EST_F.exists() and pm.hallazgos == []
    assert any("anotaría producción de Funnelchat#663" in l for l in pm.salida)
    assert any("anotaría el hallazgo" in l for l in pm.salida)


def test_las_promesas_cumplidas_no_dejan_notas(pm):
    promesas(pm, **{"5": "6"})
    pm.fake.prs["6"] = pr(6, [], ["apps/nova/x.py", "apps/accounts/back/y.php"])
    pm.main()
    assert "Funnelchat#5" in json.loads(pm.EST_F.read_text())["notas"]
    pm.AVISOS.write_text(json.dumps({"Funnelchat#5": {"estado": "avisado"}}))
    pm.main()
    assert json.loads(pm.EST_F.read_text())["notas"] == {}
