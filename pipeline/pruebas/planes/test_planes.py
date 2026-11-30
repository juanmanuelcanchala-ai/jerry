"""Pruebas de planes.py (29-nov): cambios de plan solo por los flujos del producto. Sin base ni API de verdad.

    python3 -m pytest -q ~/pipeline/pruebas/planes/test_planes.py
"""
import importlib.util
import json
import os
from pathlib import Path

import pytest

_AQUI = Path(__file__).resolve()
SCRIPT = Path(os.environ.get("PLANES_PY") or next((x for x in (_AQUI.parents[2] / "planes.py", _AQUI.parent / "planes.py")
                                                   if x.exists()), _AQUI.parents[2] / "planes.py"))

TRABADA = {"id": 388, "user_id": 99999, "type": "plan_change", "status": "pending", "from_provider": "hotmart",
           "from_plan_id": 330, "to_plan_id": 329, "created_at": "2026-11-20 11:04:52", "ejecutada": "2026-11-20T11:04:56",
           "plan_actual": 329, "cobro_despues": "2026-11-24 13:35:47"}


@pytest.fixture
def pl(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("planes_prueba", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "ST", tmp_path / "state")
    monkeypatch.setattr(m, "REGISTRO", tmp_path / "state" / "planes.jsonl")
    m.consultas, m.llamadas, m.filas = [], [], {}

    def bd(sql):
        m.consultas.append(sql)
        for clave, filas in m.filas.items():
            if clave in sql:
                return filas
        return []

    def api(metodo, ruta, cuerpo=None):
        m.llamadas.append((metodo, ruta, cuerpo))
        return m.respuesta

    m.respuesta = (200, {"success": True, "status": "confirmed"})
    monkeypatch.setattr(m, "bd", bd)
    monkeypatch.setattr(m, "api", api)
    return m


def test_diagnostico_de_cada_caso(pl):
    assert pl.diagnostico(TRABADA)[0] == "trabada"
    assert pl.diagnostico({**TRABADA, "cobro_despues": None})[0] == "aplicada_sin_cobro"
    assert pl.diagnostico({**TRABADA, "plan_actual": 330})[0] == "no_aplicada"
    assert pl.diagnostico({**TRABADA, "ejecutada": None, "plan_actual": 330})[0] == "en_curso"
    assert pl.diagnostico({**TRABADA, "status": "confirmed"})[0] == "cerrada"
    assert pl.diagnostico({**TRABADA, "type": "cancellation"})[0] == "otra"


def test_destrabar_en_seco_no_llama_a_la_api(pl, capsys):
    pl.filas = {"r.id = 388": [TRABADA]}
    assert pl.main(["destrabar", "388", "--nota", "Lo pidió Alejandro"]) == 0
    assert pl.llamadas == [] and "en seco" in capsys.readouterr().out and not pl.REGISTRO.exists()


def test_destrabar_con_si_confirma_y_anota(pl, capsys):
    pl.filas = {"r.id = 388": [TRABADA]}
    assert pl.main(["destrabar", "388", "--nota", "Lo pidió Alejandro", "--si"]) == 0
    assert pl.llamadas == [("POST", "admin/billing-change-requests/388/confirm", {"note": "Lo pidió Alejandro"})]
    [reg] = [json.loads(x) for x in pl.REGISTRO.read_text().splitlines()]
    assert reg["verbo"] == "destrabar" and reg["solicitud"] == 388 and reg["http"] == 200
    assert "force" not in json.dumps(pl.llamadas)   # nunca fuerza las validaciones del backoffice


def test_destrabar_sin_salida_en_el_backoffice_dice_que_lo_pase(pl, capsys):
    pl.filas = {"r.id = 388": [TRABADA]}
    pl.respuesta = (422, {"error": "BILLING_CHANGE_REQUEST_STALE_ORIGIN"})
    assert pl.main(["destrabar", "388", "--nota", "x", "--si"]) == 3
    out = capsys.readouterr().out
    assert "Me bloquea" in out and pl.ENCARGO_HOTMART in out


@pytest.mark.parametrize("cambio", [{"cobro_despues": None}, {"plan_actual": 330}, {"ejecutada": None},
                                    {"status": "confirmed"}, {"type": "cancellation"}])
def test_destrabar_solo_la_trabada(pl, cambio, capsys):
    pl.filas = {"r.id = 388": [{**TRABADA, **cambio}]}
    assert pl.main(["destrabar", "388", "--nota", "x", "--si"]) == 2 and pl.llamadas == []


def test_destrabar_pide_nota(pl):
    pl.filas = {"r.id = 388": [TRABADA]}
    assert pl.main(["destrabar", "388", "--si"]) == 2 and pl.llamadas == []


def test_fallida_no_se_usa_para_una_ejecutada(pl):
    pl.filas = {"r.id = 388": [TRABADA]}
    assert pl.main(["fallida", "388", "--si"]) == 2 and pl.llamadas == []
    pl.filas = {"r.id = 388": [{**TRABADA, "ejecutada": None, "plan_actual": 330}]}
    assert pl.main(["fallida", "388", "--nota", "no la quiere", "--si"]) == 0
    assert pl.llamadas == [("POST", "admin/billing-change-requests/388/mark-failed", {"note": "no la quiere"})]


def test_apagado_no_cambia_nada(pl, capsys):
    pl.filas = {"r.id = 388": [TRABADA]}
    pl.ST.mkdir(parents=True)
    (pl.ST / "planes-off").touch()
    assert pl.main(["destrabar", "388", "--nota", "x", "--si"]) == 4 and pl.llamadas == []


@pytest.mark.parametrize("quien", ["x' OR 1=1 --", "a@b", "cm@clienteejemplo2.es; DROP", "", "12a"])
def test_ver_rechaza_lo_que_no_es_correo_ni_id(pl, quien):
    assert pl.main(["ver", quien]) == 2 and pl.consultas == []


def test_ver_dice_si_puede_cambiar_y_que_la_bloquea(pl, capsys):
    pl.filas = {"FROM users u WHERE": [{"id": 99999, "owner_id": None, "plan_id": 329, "plan_name": "Growth IA",
                                        "payment_provider": 2, "payment_till": "2026-12-24 23:59:59", "trial": 0,
                                        "status": 0}],
                "WHERE r.user_id = 99999": [TRABADA], "FROM payments WHERE": [], "FROM plans WHERE id": []}
    assert pl.main(["ver", "CM@clienteejemplo2.es"]) == 0
    out = capsys.readouterr().out
    assert "Hotmart" in out and "NO puede pedir un cambio" in out and "planes.py destrabar 388" in out
    assert any("u.email = 'cm@clienteejemplo2.es'" in s for s in pl.consultas)
    pl.filas["WHERE r.user_id = 99999"] = [{**TRABADA, "status": "confirmed"}]
    pl.main(["ver", "99999"])
    assert "Facturación → Cambiar plan" in capsys.readouterr().out


def test_ver_un_agente_manda_al_dueno(pl):
    pl.filas = {"FROM users u WHERE": [{"id": 5, "owner_id": 8, "plan_id": 76}]}
    assert pl.main(["ver", "5"]) == 2
