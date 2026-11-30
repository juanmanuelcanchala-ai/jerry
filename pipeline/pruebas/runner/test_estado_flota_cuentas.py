"""23-nov (perfiles, carril runner, etapa 1; decisión 8 de Juan): la foto de cada VPS (estado-flota.py de la consola)
muestra la cuenta «reserva» cuando el runner usa claude-reservas, y una pausa vencida ya no apaga una cuenta.
autoreparar.margen_claude decide con esa foto si reencola tarjetas que necesitan Claude: sin la reserva en la foto,
con claude-cuentas.json retirado, hermes nunca tendría margen.
Corre contra estado-flota.py y, si está, estado-flota-satelite.py; la prueba de punta a punta usa autoreparar.py si está.

    ~/pipeline/pruebas/correr.sh ~/.hermes/scripts/kiro-runner.py ~/.hermes/scripts/limits-watch.py \
        ~/jerry-console/agente/estado-flota.py ~/pipeline/autoreparar.py ~/pipeline/pruebas/runner/test_*.py \
        -- test_runner_cuentas_locales.py test_limits_watch.py test_estado_flota_cuentas.py
(con una copia en prueba, se pasa la copia en lugar del vivo)."""
import importlib.util
import json
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent


def cargar(nombre, mod):
    p = AQUI / nombre
    if not p.exists():
        pytest.skip(f"{nombre} no está junto a las pruebas")
    sp = importlib.util.spec_from_file_location(mod, p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


@pytest.fixture(params=("estado-flota.py", "estado-flota-satelite.py"))
def ef(request, tmp_path, monkeypatch):
    m = cargar(request.param, "ef_" + request.param.replace("-", "_").replace(".py", ""))
    st = tmp_path / "pipeline" / "state"
    st.mkdir(parents=True)
    monkeypatch.setattr(m, "HOME", tmp_path)
    monkeypatch.setattr(m, "ST", st)
    return m


def claude_tarea(ef):
    p = ef.HOME / ".local" / "bin" / "claude-tarea"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("#!/bin/sh\n")


def test_con_claude_tarea_la_reserva_entra_a_la_foto(ef):
    claude_tarea(ef)
    c = ef.cuentas()
    assert c["claude"] == [{"alias": "reserva", "activa": True, "reserva": True}]
    assert c["claude_apagadas"] == []


def test_sin_claude_tarea_o_con_la_reserva_en_off_no_hay_claude(ef):
    assert ef.cuentas()["claude"] == []
    claude_tarea(ef)
    (ef.ST / "claude-reserva").write_text("off\n")
    assert ef.cuentas()["claude"] == []


def test_una_pausa_vencida_no_apaga_la_cuenta(ef):
    claude_tarea(ef)
    (ef.ST / "claude-off-reserva").write_text(f"{time.time() - 60} sin cupo")
    (ef.ST / "claude-off-cuenta4").write_text("no-es-un-numero")
    assert ef.cuentas()["claude_apagadas"] == []
    (ef.ST / "claude-off-reserva").write_text(f"{time.time() + 600} sin cupo")
    assert ef.cuentas()["claude_apagadas"] == ["reserva"]


@pytest.mark.parametrize("contenido", ["", "{}", '{"cuenta4": 1}', "[1, 2]", "{no es json"])
def test_claude_cuentas_raro_o_vacio_no_rompe_la_foto(ef, contenido):
    (ef.ST / "claude-cuentas.json").write_text(contenido)
    (ef.ST / "limits.json").write_text(json.dumps({"claude_cuentas": {"cuenta4": {"five_hour": {"pct": 1}}}}))
    assert ef.cuentas()["claude"] == []


def test_las_cuentas_locales_siguen_mientras_exista_el_archivo(ef):
    (ef.ST / "claude-cuentas.json").write_text(json.dumps([{"alias": "cuenta4", "dir": "/x"}, {"alias": "cuenta8", "dir": "/y"}]))
    (ef.ST / "limits.json").write_text(json.dumps({"claude_activa": "cuenta4", "claude_cuentas": {
        "cuenta4": {"five_hour": {"pct": 38, "reset": "r"}, "seven_day": {"pct": 43, "reset": "s"}}}}))
    claude = ef.cuentas()["claude"]
    assert [c["alias"] for c in claude] == ["cuenta4", "cuenta8"]
    assert claude[0]["pct_5h"] == 38 and claude[1].get("sin_datos")


@pytest.fixture
def ar(tmp_path, monkeypatch):
    m = cargar("autoreparar.py", "autoreparar_e2e")
    monkeypatch.setattr(m, "FLOTA_D", tmp_path / "flota")
    (tmp_path / "flota").mkdir()
    return m


def test_autoreparar_ve_margen_con_la_reserva_y_no_sin_ella(ef, ar):
    def foto():
        (ar.FLOTA_D / "jerry-2.json").write_text(json.dumps({"recibido": time.time(), "cuentas": ef.cuentas()}))
        return ar.margen_claude("jerry-2")
    ok, expl = foto()
    assert not ok, expl                                   # sin claude-tarea ni cuentas locales: no hay Claude
    claude_tarea(ef)
    ok, expl = foto()
    assert ok and "reserva" in expl, expl
    (ef.ST / "claude-off-reserva").write_text(f"{time.time() - 60} vencida")
    assert foto()[0]                                      # una pausa vencida no la apaga
    (ef.ST / "claude-off-reserva").write_text(f"{time.time() + 600} sin cupo")
    assert not foto()[0]                                  # en pausa (15 min sin cupo): espera
