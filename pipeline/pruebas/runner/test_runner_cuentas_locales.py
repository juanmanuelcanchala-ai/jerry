"""23-nov (perfiles, carril runner, etapa 1): trampa de coder y revisor, guarda de Claude en los satélites y fuera las
cuentas de Claude locales (decisión 8 de Juan: todo Claude va por claude-reservas).

Corre contra kiro-runner.py (la versión de hermes) y, si está, kiro-runner-satelite.py (el arreglo mínimo para la versión
vieja de los satélites, que no sabe usar la reserva). Los dos tienen que estar junto a esta prueba: correr.sh copia el vivo
o van como candidatos; si no están, la prueba se salta.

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
VERSIONES = ("kiro-runner.py", "kiro-runner-satelite.py")


def cargar(nombre):
    p = AQUI / nombre
    if not p.exists():
        pytest.skip(f"{nombre} no está junto a las pruebas")
    sp = importlib.util.spec_from_file_location("kr_" + p.stem.replace("-", "_"), p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


@pytest.fixture(params=VERSIONES)
def kr(request, tmp_path, monkeypatch):
    m = cargar(request.param)
    st = tmp_path / "state"
    st.mkdir()
    for nombre, valor in (("STATE", st), ("LIMITS", st / "limits.json"), ("CUENTAS_F", st / "claude-cuentas.json"),
                          ("SATELITE_F", st / "satelite"), ("IMPL_F", st / "implementer"), ("AB_F", st / "ab-assign.json"),
                          ("SOLO_PEDIDOS_F", st / "solo-pedidos")):
        monkeypatch.setattr(m, nombre, valor)
    if hasattr(m, "CLAUDE_TAREA"):
        monkeypatch.setattr(m, "CLAUDE_TAREA", tmp_path / "bin" / "claude-tarea")
        monkeypatch.setattr(m, "RESERVA_OFF_F", st / "claude-reserva")
    monkeypatch.setattr(m, "notify", lambda *a, **k: None)
    monkeypatch.setattr(m, "log", lambda *a, **k: None)
    monkeypatch.setattr(m, "kiro_disponible", lambda: True)
    m._tmp = tmp_path
    return m


def con_reserva(kr):
    return hasattr(kr, "usa_reserva")


def poner_claude_tarea(kr):
    p = kr._tmp / "bin" / "claude-tarea"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("#!/bin/sh\n")
    return p


def cuentas_locales(kr, *alias, pct=10):
    """claude-cuentas.json con esas cuentas y limits.json con cupo de sobra para todas (como lo dejaba limits-watch)."""
    kr.CUENTAS_F.write_text(json.dumps([{"alias": a, "dir": str(kr._tmp / f".claude-{a}")} for a in alias]))
    kr.LIMITS.write_text(json.dumps({"claude_cuentas": {a: {"five_hour": {"pct": pct}, "seven_day": {"pct": pct}} for a in alias}}))


# ---------------------------------------------------------------- (a) modo y trampa de coder y revisor

def test_modo_sin_force_mode_es_kiro_aunque_claude_tenga_cupo(kr):
    kr.LIMITS.write_text(json.dumps({"claude_five_hour": {"pct": 5}, "claude_seven_day": {"pct": 5}}))
    assert not (kr.STATE / "force-mode").exists()
    assert kr.mode() == "kiro"


@pytest.mark.parametrize("forzado", ["kiro", "claude"])
def test_modo_forzado_se_respeta(kr, forzado):
    (kr.STATE / "force-mode").write_text(forzado + "\n")
    assert kr.mode() == forzado


def test_modo_auto_sin_datos_de_claude_es_kiro(kr):
    (kr.STATE / "force-mode").write_text("auto")
    assert kr.mode() == "kiro"                       # sin limits.json
    kr.LIMITS.write_text("{no es json")
    assert kr.mode() == "kiro"                       # ilegible
    kr.LIMITS.write_text(json.dumps({"kiro": {"last": {"pct": 10}}}))
    assert kr.mode() == "kiro"                       # limits-watch nuevo: sin claves de Claude


def test_modo_auto_con_datos_sigue_como_antes(kr):
    (kr.STATE / "force-mode").write_text("auto")
    kr.LIMITS.write_text(json.dumps({"claude_five_hour": {"pct": 10}, "claude_seven_day": {"pct": 10}}))
    assert kr.mode() == "claude"
    kr.LIMITS.write_text(json.dumps({"claude_five_hour": {"pct": 85}, "claude_seven_day": {"pct": 10}}))
    assert kr.mode() == "kiro"


def _tick_con(kr, monkeypatch, modo, listas):
    """Corre un tick del principal con el kanban falso `listas` {(status, assignee): [tarjetas]}; devuelve las llamadas a kb."""
    llamadas = []
    monkeypatch.setattr(kr, "mode", lambda: modo)
    monkeypatch.setattr(kr, "es_principal", lambda: True)
    monkeypatch.setattr(kr, "frenado", lambda: False)
    monkeypatch.setattr(kr, "notify_transitions", lambda *a: None)
    monkeypatch.setattr(kr, "tasks", lambda status=None, assignee=None: list(listas.get((status, assignee), [])))
    monkeypatch.setattr(kr, "reintentar_bloqueadas_por_entorno", lambda: None)
    monkeypatch.setattr(kr, "busy_workspaces", lambda *a: set())
    monkeypatch.setattr(kr, "kb", lambda *a: (llamadas.append(a), (0, ""))[1])
    kr.tick()
    return llamadas


def test_modo_claude_ya_no_devuelve_tarjetas_a_coder_ni_revisor(kr, monkeypatch):
    lista = [{"id": "t_00000001", "title": "[conversations#1] algo", "assignee": "kiro-coder", "status": "ready"}]
    revisar = [{"id": "t_00000002", "title": "[revisar] algo", "assignee": "kiro-revisor", "status": "ready"}]
    llamadas = _tick_con(kr, monkeypatch, "claude", {("ready", "kiro-coder"): lista, ("ready", "kiro-revisor"): revisar,
                                                     ("ready", None): lista + revisar})
    assert not [c for c in llamadas if c and c[0] == "reassign"], llamadas
    assert (kr.STATE / "mode").read_text() == "claude"


def test_modo_kiro_sigue_pasando_las_de_coder_a_kiro_coder(kr, monkeypatch):
    """github-watch todavía crea tarjetas para «coder» (lo cambia otro workflow): el modo kiro las sigue rescatando."""
    vieja = [{"id": "t_00000003", "title": "[accounts#2] otra", "assignee": "coder", "status": "ready"}]
    llamadas = _tick_con(kr, monkeypatch, "kiro", {("ready", "coder"): vieja})
    assert ("reassign", "t_00000003", "kiro-coder", "--reason", "modo Kiro") in llamadas


# ---------------------------------------------------------------- (b) guarda de Claude en los satélites

def test_satelite_sin_claude_tarea_nunca_elige_claude(kr, monkeypatch):
    kr.SATELITE_F.write_text("")
    cuentas_locales(kr, "cuenta4", "cuenta8")
    assert kr.cuentas_disponibles() == []
    for impl in ("claude", "ab", "kiro"):
        kr.IMPL_F.write_text(impl)
        assert kr.pick_implementer("t_1") == "kiro"
        monkeypatch.setattr(kr, "kiro_disponible", lambda: False)
        assert kr.pick_implementer("t_1") is None      # sin Kiro tampoco cae a Claude: espera
        assert not kr.hay_implementador()
        monkeypatch.setattr(kr, "kiro_disponible", lambda: True)
    assert not kr.claude_ok()


def test_sin_satelite_las_cuentas_locales_siguen_mientras_exista_el_archivo(kr):
    """Contraste: la guarda es solo del satélite. Fuera de él, sin reserva, claude-cuentas.json se usa hasta retirarlo."""
    cuentas_locales(kr, "cuenta4")
    kr.IMPL_F.write_text("claude")
    assert [c["alias"] for c in kr.cuentas_disponibles()] == ["cuenta4"]
    assert kr.pick_implementer("t_1") == "claude"


def test_satelite_con_claude_tarea_usa_la_reserva(kr):
    if not con_reserva(kr):
        pytest.skip("la versión vieja de los satélites no sabe usar la reserva")
    kr.SATELITE_F.write_text("")
    cuentas_locales(kr, "cuenta4")
    poner_claude_tarea(kr)
    kr.IMPL_F.write_text("claude")
    assert [c["alias"] for c in kr.cuentas_disponibles()] == ["reserva"]
    assert kr.pick_implementer("t_1") == "claude"
    kr.RESERVA_OFF_F.write_text("off\n")                 # reserva apagada: tampoco las cuentas locales
    assert kr.cuentas_disponibles() == []
    assert kr.pick_implementer("t_1") == "kiro"


def test_satelite_version_vieja_ignora_claude_tarea(kr):
    if con_reserva(kr):
        pytest.skip("solo la versión vieja de los satélites")
    kr.SATELITE_F.write_text("")
    cuentas_locales(kr, "cuenta4")
    poner_claude_tarea(kr)
    kr.IMPL_F.write_text("claude")
    assert kr.cuentas_disponibles() == []
    assert kr.pick_implementer("t_1") == "kiro"


# ---------------------------------------------------------------- (c) sin cuentas locales

@pytest.mark.parametrize("contenido", [None, "", "[]", "{}", "{no es json", '[1, "cuenta4", {"alias": "x"}, {"dir": "/y"}]'])
def test_sin_claude_cuentas_no_hay_ninguna_cuenta_local(kr, contenido):
    if contenido is not None:
        kr.CUENTAS_F.write_text(contenido)
    kr.LIMITS.write_text(json.dumps({"claude_cuentas": {"principal": {"five_hour": {"pct": 1}, "seven_day": {"pct": 1}}}}))
    assert kr.cuentas_claude() == []                    # antes: [{"alias": "principal", "dir": ~/.claude}]
    assert kr.cuentas_disponibles() == []
    assert not kr.claude_ok_cuentas()
    kr.IMPL_F.write_text("claude")
    assert kr.pick_implementer("t_1") == "kiro"


def test_cuentas_claude_filtra_entradas_rotas(kr):
    kr.CUENTAS_F.write_text(json.dumps([{"alias": "cuenta4", "dir": "/d4"}, {"alias": "sin-dir"}, "cuenta9", {"dir": "/x"}]))
    assert kr.cuentas_claude() == [{"alias": "cuenta4", "dir": "/d4"}]


def test_hermes_con_reserva_no_mira_claude_cuentas(kr):
    if not con_reserva(kr):
        pytest.skip("la versión vieja de los satélites no sabe usar la reserva")
    poner_claude_tarea(kr)
    assert [c["alias"] for c in kr.cuentas_disponibles()] == ["reserva"]   # sin claude-cuentas.json
    cuentas_locales(kr, "cuenta4")
    assert [c["alias"] for c in kr.cuentas_disponibles()] == ["reserva"]   # con él, igual que antes
    (kr.STATE / "claude-off-reserva").write_text(f"{time.time() + 600} sin cupo")
    assert kr.cuentas_disponibles() == []                                  # en pausa: Kiro


def test_claude_implement_sin_cuentas_no_revienta(kr, monkeypatch):
    if hasattr(kr, "preparar_agente"):
        monkeypatch.setattr(kr, "preparar_agente", lambda wt: {})
    monkeypatch.setattr(kr, "correr_en_grupo", lambda *a, **k: pytest.fail("no hay cuenta: no se lanza claude"), raising=False)
    sf = kr.STATE / "claude-sessions" / "t_9.txt"
    sf.parent.mkdir(parents=True)
    sf.write_text("sesion-vieja")                       # formato viejo: el runner miraba cuentas_claude()[0]
    rc, out = kr.claude_implement(str(kr._tmp), "prompt", True, "t_9")
    assert rc == 1 and "ninguna cuenta disponible" in out


def test_claude_read_only_sin_cuentas_da_el_error_que_reconoce_autoreparar(kr, monkeypatch):
    if hasattr(kr, "preparar_agente"):
        monkeypatch.setattr(kr, "preparar_agente", lambda wt: {})
    with pytest.raises(RuntimeError, match="ninguna cuenta de Claude disponible"):
        kr.claude_read_only(str(kr._tmp), "prompt")
