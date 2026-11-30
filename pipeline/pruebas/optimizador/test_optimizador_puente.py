"""Pruebas del puente hermes ↔ optimizador de jerry 5 (sin ssh, GitHub, encargos ni WhatsApp de verdad)."""
import importlib.util
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest

_AQUI = Path(__file__).resolve()
SCRIPT = Path(os.environ.get("OPT_PUENTE") or next((x for x in (_AQUI.parents[2] / "optimizador-puente.py",
                                                                 _AQUI.parents[1] / "optimizador-puente.py") if x.exists()),
                                                    _AQUI.parents[2] / "optimizador-puente.py"))


@pytest.fixture
def p(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("optimizador_puente_prueba", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "ST", tmp_path / "state")
    monkeypatch.setattr(mod, "D", tmp_path / "state" / "optimizador")
    monkeypatch.setattr(mod, "LOG", tmp_path / "puente.log")
    mod.llamadas = []
    monkeypatch.setattr(mod, "crear_issue", lambda h: mod.llamadas.append(("issue", h["clave"])) or 77)
    monkeypatch.setattr(mod, "lanzar_encargo", lambda h, n: mod.llamadas.append(("encargo", n)) or "1129-enc")
    monkeypatch.setattr(mod, "avisar_juan", lambda t: mod.llamadas.append(("aviso", t)))
    return mod


H = {"_id": "t-0", "clave": "vapor-arm64-accounts", "titulo": "accounts en arm64", "area": "lambda", "tipo": "costo",
     "accion": "codigo", "app": "accounts", "archivos": ["apps/accounts/back/vapor.yml"], "evidencia": ["x"],
     "cambio": "architecture: arm64", "ahorro_usd_mes": 120.0, "confianza": "alta", "urgente": False}


def test_codigo_lanza_issue_y_encargo(p):
    reg = {}
    p.procesar(dict(H), reg)
    assert p.llamadas == [("issue", "vapor-arm64-accounts"), ("encargo", 77)]
    assert reg["t-0"]["estado"] == "issue #77 · encargo en curso" and reg["t-0"]["encargo"] == "1129-enc"


@pytest.mark.parametrize("cambio", [{"app": "wapi-go"}, {"archivos": ["packages/platform-gate/x.php"]}, {"confianza": "baja"},
                                    {"ahorro_usd_mes": 10.0}, {"app": None}, {"accion": "infra"}])
def test_no_lanzable_va_al_informe(p, cambio):
    reg = {}
    p.procesar({**H, **cambio}, reg)
    assert p.llamadas == [] and reg["t-0"]["estado"] == "para el informe"


def test_latencia_se_lanza_sin_ahorro(p):
    assert p.lanzable({**H, "ahorro_usd_mes": None, "tipo": "latencia"})


def test_infra_grande_avisa_y_tope(p):
    reg = {}
    for i in range(p.AVISOS_DIA + 2):
        p.procesar({**H, "_id": f"t-{i}", "accion": "infra", "ahorro_usd_mes": 900.0}, reg)
    avisos = [x for x in p.llamadas if x[0] == "aviso"]
    assert len(avisos) == p.AVISOS_DIA and "900 USD/mes" in avisos[0][1] and "yo solo leo" in avisos[0][1]
    assert reg[f"t-{p.AVISOS_DIA}"]["estado"] == "para el informe"


def test_tope_de_encargos_y_apagado(p):
    reg = {}
    for i in range(p.ENCARGOS_DIA + 1):
        p.procesar({**H, "_id": f"t-{i}", "clave": f"c{i}"}, reg)
    assert sum(1 for x in p.llamadas if x[0] == "encargo") == p.ENCARGOS_DIA
    p.llamadas.clear()
    (p.ST).mkdir(parents=True, exist_ok=True)
    (p.ST / "optimizador-encargos-off").touch()
    reg2 = {}
    p.procesar({**H, "_id": "z", "ahorro_usd_mes": 500.0}, reg2)
    assert [x[0] for x in p.llamadas] == ["aviso"]


def test_urgente_de_codigo_tambien_avisa(p):
    reg = {}
    p.procesar({**H, "urgente": True}, reg)
    assert [x[0] for x in p.llamadas] == ["issue", "encargo", "aviso"] and "🚨" in p.llamadas[2][1]


def test_error_al_crear_issue_queda_anotado(p, monkeypatch):
    def falla(h):
        raise RuntimeError("sin red")
    monkeypatch.setattr(p, "crear_issue", falla)
    reg = {}
    p.procesar(dict(H), reg)
    assert reg["t-0"]["estado"].startswith("error: sin red")


def test_traer_filtra_lo_que_no_es_suyo(p, monkeypatch):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for nombre, datos in (("hallazgos/a.json", b"{}"), ("hallazgos/../../x.json", b"mal"), ("informes/O.pdf", b"%PDF"),
                              ("otra/cosa.sh", b"rm"), ("investigaciones/r.md", b"ok")):
            i = tarfile.TarInfo(nombre)
            i.size = len(datos)
            t.addfile(i, io.BytesIO(datos))
    monkeypatch.setattr(p, "ssh", lambda args, **k: buf.getvalue())
    dest = p.traer()
    hechos = sorted(str(x.relative_to(dest)) for x in dest.rglob("*") if x.is_file())
    assert hechos == ["hallazgos/a.json", "informes/O.pdf", "investigaciones/r.md"]


def test_estado_para_j5(p):
    reg = {"a": {"estado": "hecho (issue #3 cerrada)", "issue": 3}, "b": {"estado": "para el informe"},
           "c": {"estado": "descartado (#4)", "issue": 4}}
    assert p.estado_para_j5(reg) == {"a": {"estado": "hecho", "issue": 3}, "b": {"estado": "para el informe", "issue": None},
                                     "c": {"estado": "descartado", "issue": 4}}


def test_cuerpo_issue_tiene_marca(p):
    c = p.cuerpo_issue(dict(H))
    assert "optimizador:t-0" in c and "~120 USD/mes" in c and "architecture: arm64" in c
