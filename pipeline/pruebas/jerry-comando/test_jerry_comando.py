"""Pruebas de jerry-comando.py (29-nov): comandos jerry:* de lista blanca en producción. Sin red, git ni gh de verdad.

    PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/jerry-comando/test_jerry_comando.py
"""
import importlib.util
import json
import os
from pathlib import Path

import pytest

_AQUI = Path(__file__).resolve()
SCRIPT = Path(os.environ.get("JERRY_COMANDO_PY") or next(
    (x for x in (_AQUI.parents[2] / "jerry-comando.py", _AQUI.parent / "jerry-comando.py") if x.exists()),
    _AQUI.parents[2] / "jerry-comando.py"))

CODIGO = """<?php
class ArreglarEnvios extends Command
{
    protected $signature = 'jerry:arreglar-envios {ids*} {--si : aplica; sin esto corre en seco}';
}
"""
ARCHIVO = "apps/communities/back/app/Console/Commands/Jerry/ArreglarEnvios.php"
LOG = (f"ejecutar\tEjecutar\t2026-11-29T21:00:00.0000000Z === jerry-comando: salida ===\n"
       f"ejecutar\tEjecutar\t2026-11-29T21:00:01.0000000Z Status Code: 0\n"
       f"ejecutar\tEjecutar\t2026-11-29T21:00:01.0000000Z En seco: 11 envíos pasarían a SUCCESS\n"
       f"ejecutar\tEjecutar\t2026-11-29T21:00:02.0000000Z === jerry-comando: fin ===\n")


@pytest.fixture
def jc(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("jerry_comando_prueba", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "ST", tmp_path / "state")
    monkeypatch.setattr(m, "REGISTRO", tmp_path / "state" / "jerry-comando.jsonl")
    monkeypatch.setattr(m, "PASO_S", 0)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    m.archivos = {ARCHIVO: CODIGO}
    m.git_llamadas, m.gh_llamadas = [], []
    m.conclusion, m.log = "success", LOG

    def git(*args):
        m.git_llamadas.append(args)
        if args[0] == "fetch":
            return 0, ""
        if args[0] == "grep":
            nombre = args[2].split("(")[0][4:]   # ['"]jerry:x([[:space:]...  → jerry:x
            return 0, "".join(f"origin/main:{p}\n" for p, t in m.archivos.items()
                              if p.startswith(args[-1]) and (f"'{nombre} " in t or f"'{nombre}'" in t))
        if args[0] == "show":
            p = args[1].split(":", 1)[1]
            return (0, m.archivos[p]) if p in m.archivos else (128, "")
        return 1, ""

    def gh(*args, timeout=120):
        m.gh_llamadas.append(args)
        if args[:2] == ("workflow", "run"):
            m.id_corrida = [a for a in args if a.startswith("id=")][0][3:]
            return 0, "", ""
        if args[:2] == ("run", "list"):
            return 0, json.dumps([{"databaseId": 77, "displayTitle": f"jerry communities x en seco {m.id_corrida}",
                                   "url": "https://github.com/x/actions/runs/77"}]), ""
        if args[:2] == ("run", "view") and "--json" in args:
            return 0, json.dumps({"status": "completed", "conclusion": m.conclusion}), ""
        if args[:2] == ("run", "view") and "--log" in args:
            return 0, m.log, ""
        return 1, "", "?"

    monkeypatch.setattr(m, "_git", git)
    monkeypatch.setattr(m, "_gh", gh)
    return m


def _disparos(jc):
    return [a for a in jc.gh_llamadas if a[:2] == ("workflow", "run")]


def test_en_seco_dispara_el_workflow_en_main_y_anota(jc, capsys):
    assert jc.main(["communities", "jerry:arreglar-envios", "932378", "935862"]) == 0
    [d] = _disparos(jc)
    assert "--ref" in d and d[d.index("--ref") + 1] == "main"
    for f in ("app=communities", "comando=jerry:arreglar-envios", "args=932378 935862", "aplicar=false"):
        assert f in d, f
    out = capsys.readouterr().out
    assert "11 envíos pasarían a SUCCESS" in out and "Status Code: 0" in out and "repite con --si" in out
    [r] = [json.loads(x) for x in jc.REGISTRO.read_text().splitlines()]
    assert r["si"] is False and r["conclusion"] == "success" and r["args"] == ["932378", "935862"] and r["run"] == 77


def test_con_si_sin_haber_corrido_en_seco_no_va(jc, capsys):
    assert jc.main(["communities", "jerry:arreglar-envios", "932378", "--si"]) == 2
    assert _disparos(jc) == [] and "primero en seco" in capsys.readouterr().out


def test_con_si_despues_del_seco_aplica(jc):
    assert jc.main(["communities", "jerry:arreglar-envios", "932378"]) == 0
    assert jc.main(["communities", "jerry:arreglar-envios", "932378", "--si"]) == 0
    assert "aplicar=true" in _disparos(jc)[-1]


def test_el_seco_de_otros_args_o_fallido_no_vale(jc):
    assert jc.main(["communities", "jerry:arreglar-envios", "1"]) == 0
    assert jc.main(["communities", "jerry:arreglar-envios", "2", "--si"]) == 2
    jc.conclusion = "failure"
    assert jc.main(["communities", "jerry:arreglar-envios", "3"]) == 3
    jc.conclusion = "success"
    assert jc.main(["communities", "jerry:arreglar-envios", "3", "--si"]) == 2


def test_el_seco_vence_a_las_24_h(jc):
    jc.ST.mkdir(parents=True)
    viejo = {"ts": 1, "app": "communities", "comando": "jerry:arreglar-envios", "args": ["1"], "si": False,
             "conclusion": "success"}
    jc.REGISTRO.write_text(json.dumps(viejo) + "\n")
    assert jc.main(["communities", "jerry:arreglar-envios", "1", "--si"]) == 2


@pytest.mark.parametrize("comando", ["migrate", "tinker", "jerry:", "Jerry:x", "jerry:x;id", "db:wipe",
                                     "jerry:x$(id)"])
def test_solo_jerry(jc, comando):
    assert jc.main(["communities", comando]) == 2 and _disparos(jc) == [] and jc.git_llamadas == []


@pytest.mark.parametrize("arg", ["1;id", "$(id)", "`id`", "'a'", "a|b", "cliente@correo.com", "--env=staging",
                                 "a b\nc", "--si=1"])
def test_args_peligrosos(jc, arg):
    assert jc.main(["communities", "jerry:arreglar-envios", arg]) == 2 and _disparos(jc) == []


@pytest.mark.parametrize("app", ["stats", "nova", "../accounts", "wapi-go"])
def test_solo_tres_apps(jc, app):
    assert jc.main([app, "jerry:arreglar-envios"]) == 2 and _disparos(jc) == []


def test_que_no_esta_en_main(jc, capsys):
    jc.archivos = {}
    assert jc.main(["communities", "jerry:arreglar-envios"]) == 2
    assert "no está en origin/main" in capsys.readouterr().out and _disparos(jc) == []


def test_sin_opcion_si(jc):
    jc.archivos = {ARCHIVO: CODIGO.replace(" {--si : aplica; sin esto corre en seco}", "")}
    assert jc.main(["communities", "jerry:arreglar-envios"]) == 2 and _disparos(jc) == []


@pytest.mark.parametrize("palabra", ["Stripe", "Hotmart", "Payment", "invoices", "BillingChangeRequest", "plan_id",
                                     "Plan::find", "credits", "wallet", "Subscription", "factura", "reembolso"])
def test_plata_no(jc, palabra, capsys):
    jc.archivos = {ARCHIVO: CODIGO + f"\n// {palabra}\n"}
    assert jc.main(["communities", "jerry:arreglar-envios"]) == 2 and _disparos(jc) == []
    assert "toca plata" in capsys.readouterr().out


def test_apagado(jc):
    jc.ST.mkdir(parents=True)
    (jc.ST / "jerry-comando-off").touch()
    assert jc.main(["communities", "jerry:arreglar-envios"]) == 4 and _disparos(jc) == []


def test_workflow_fallido_sale_con_3_y_muestra_el_error(jc, capsys):
    jc.conclusion = "failure"
    jc.log = "ejecutar\tEjecutar\t2026-11-29T21:00:00.0000000Z ##[error]jerry:arreglar-envios no está desplegado\n"
    assert jc.main(["communities", "jerry:arreglar-envios"]) == 3
    assert "no está desplegado" in capsys.readouterr().out


def test_ultimas(jc, capsys):
    jc.main(["communities", "jerry:arreglar-envios", "5"])
    capsys.readouterr()
    assert jc.main(["ultimas"]) == 0
    assert "jerry:arreglar-envios 5 (en seco) → success" in capsys.readouterr().out
