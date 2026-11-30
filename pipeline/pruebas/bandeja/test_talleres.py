"""30-nov (Juan: «tenemos 5 servidores kvm8 distribuye todo para que los 5 estén cargados trabajando»): los talleres de
encargos. hermes ofrece los encargos de código (encargo.py: taller_elegible, esperar_turno, esperar_taller), el taller los
toma, late y devuelve por kanban-remoto → talleres.py (cola en state/talleres-cola.json), y del lado del satélite
taller-encargos.py los corre con claude-tarea. Sin red, sin systemd ni Docker: todo falso.
    ~/pipeline/pruebas/correr.sh [encargo.py talleres.py taller-encargos.py] -- -q test_talleres.py
"""
import base64
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from time import sleep as _DORMIR   # el de verdad (las pruebas cambian time.sleep, que es global)

import pytest

from test_revision_encargos import en  # noqa: F401 (en es un fixture)

AQUI = Path(__file__).parent


def _modulo(nombre, archivo):
    sp = importlib.util.spec_from_file_location(nombre, AQUI / archivo)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


@pytest.fixture
def tl(en):
    m = _modulo("talleres_prueba", "talleres.py")
    m.STATE, m.BASE = en.STATE, en.BASE
    en.BASE.mkdir(parents=True, exist_ok=True)
    en.TALLERES_PY = AQUI / "talleres.py"
    return m


def _config(tl, **talleres):
    (tl.STATE / "talleres.json").write_text(json.dumps(talleres))


def _encargo(en, eid="1130-020000-issue-1-de-accounts", **st):
    d = en.BASE / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "ENCARGO.md").write_text(st.pop("texto", "Arregla la issue #1 de accounts."))
    (d / "AGENTS.md").write_text("reglas del repo")
    base = {"id": eid, "titulo": "Issue #1 de accounts: algo", "estado": "en_cola", "intentos": [], "para": "",
            "app": "accounts", "prioridad": False}
    base.update(st)
    (d / "estado.json").write_text(json.dumps(base))
    return eid, d, base


# ---------------------------------------------------------------- talleres.py: configuración y cola

def test_config_acepta_los_dos_formatos_y_los_apagados(tl):
    _config(tl, **{"jerry-3": {"max": 2}, "jerry-4": {"max": 0}, "jerry-5": {"max": 3, "activo": False},
                   "malo": {"max": 3}, "jerry-6": {"max": "x"}})
    assert tl.config() == {"jerry-3": {"max": 2, "apps": ["*"], "qa": False, "solo_lectura": False}}
    (tl.STATE / "talleres.json").write_text(json.dumps({"talleres": {"jerry-4": {"max": 1, "apps": ["nova"], "qa": True}}}))
    assert tl.config() == {"jerry-4": {"max": 1, "apps": ["nova"], "qa": True, "solo_lectura": False}}
    (tl.STATE / "taller-off-jerry-4").write_text("")
    assert tl.config() == {}
    (tl.STATE / "taller-off-jerry-4").unlink()
    (tl.STATE / "talleres-off").write_text("")
    assert tl.config() == {} and not tl.alguno_acepta("nova")


def test_tomar_respeta_prioridad_apps_qa_y_tope(tl, en):
    _config(tl, **{"jerry-3": {"max": 2, "apps": ["accounts", "nova"]}})
    a, da, _ = _encargo(en, "1130-020001-a")
    b, db_, _ = _encargo(en, "1130-020002-b")
    c, dc, _ = _encargo(en, "1130-020003-c", app="conversations")
    q, dq, _ = _encargo(en, "1130-020004-q")
    for x in (da, db_, dc, dq):
        (x / "PROMPT-taller.md").write_text("prompt")
    tl.ofrecer(a, "accounts", False, False, {"claude": True}, "enc1", "A")
    tl.ofrecer(b, "accounts", True, False, {"claude": True}, "enc2", "B")
    tl.ofrecer(c, "conversations", True, False, {}, "enc3", "C")
    tl.ofrecer(q, "accounts", True, True, {}, "enc4", "Q")
    assert tl.hay_lugar("accounts") and not tl.hay_lugar("conversations") and not tl.hay_lugar("accounts", qa=True)
    j = tl.tomar("jerry-3")
    assert j["id"] == b and j["proyecto"] == "enc2" and j["modo"] == {"claude": True}   # la de prioridad primero
    assert set(j["archivos"]) == {"ENCARGO.md", "AGENTS.md", "PROMPT-taller.md"}   # ni estado.json ni encargo.log
    assert tl.tomar("jerry-3")["id"] == a
    assert tl.tomar("jerry-3") == {}   # tope 2
    assert tl.tomar("jerry-4") == {}   # no está en la config
    assert tl.estado(c)[0] == "ofrecido" and tl.estado(q)[0] == "ofrecido" and tl.estado(a)[0] == "tomado"


def test_tomar_descarta_ofertas_de_encargos_que_ya_no_esperan(tl, en):
    _config(tl, **{"jerry-3": {"max": 3}})
    a, da, _ = _encargo(en, "1130-020005-a", estado="cancelado")
    (da / "PROMPT-taller.md").write_text("p")
    tl.ofrecer(a, "accounts", False, False, {}, "enc", "")
    assert tl.tomar("jerry-3") == {} and tl.estado(a)[0] is None


def test_latido_avance_agregado_y_corte(tl, en):
    _config(tl, **{"jerry-3": {"max": 1}})
    a, d, _ = _encargo(en)
    (d / "PROMPT-taller.md").write_text("p")
    tl.ofrecer(a, "accounts", False, False, {}, "enc", "")
    tl.tomar("jerry-3")
    assert tl.latido("jerry-4", a) == {"seguir": False}   # otro taller no
    (d / "AGREGADO.md").write_text("un detalle más")
    r = tl.latido("jerry-3", a, b"## avance\nvoy por la mitad")
    assert r["seguir"] is True and base64.b64decode(r["agregado"]) == "un detalle más".encode()
    assert (d / "AVANCE.md").read_text() == "## avance\nvoy por la mitad"
    assert tl.cortar(a) == "jerry-3"
    assert tl.latido("jerry-3", a) == {"seguir": False}


def _entrega(archivos, estado="terminado", **extra):
    return json.dumps({"estado": estado, "motivo": "", "intentos": [{"cuenta": "reserva", "ok": True, "seg": 9}],
                       "archivos": {k: base64.b64encode(v).decode() for k, v in archivos.items()}, **extra}).encode()


def test_entregar_solo_escribe_lo_permitido(tl, en):
    _config(tl, **{"jerry-3": {"max": 1}})
    a, d, _ = _encargo(en)
    (d / "PROMPT-taller.md").write_text("p")
    tl.ofrecer(a, "accounts", False, False, {}, "enc", "")
    tl.tomar("jerry-3")
    with pytest.raises(ValueError):
        tl.entregar("jerry-4", a, _entrega({"ENTREGA.json": b"{}"}))
    escritos = tl.entregar("jerry-3", a, _entrega({
        "ENTREGA.json": b'{"texto": "listo"}', "AVANCE.md": b"hecho", "capturas/antes.png": b"png",
        ".trazas.tsv": b"i\t1\n", "estado.json": b'{"estado": "terminado"}', "encargo.log": b"x",
        "ENCARGO.md": b"otro pedido", "../fuera.txt": b"x", "a/b/c.txt": b"x", ".oculto": b"x",
        "grande.mp4": b"0" * (tl.VUELVE_MAX + 1)}))
    assert sorted(escritos) == [".trazas.tsv", "AVANCE.md", "ENTREGA.json", "capturas/antes.png"]
    assert json.loads((d / "estado.json").read_text())["estado"] == "en_cola"
    assert (d / "ENCARGO.md").read_text() == "Arregla la issue #1 de accounts."
    assert not (en.BASE / "fuera.txt").exists() and not (d / "grande.mp4").exists()
    est, r = tl.estado(a)
    assert est == "resultado" and r["estado"] == "terminado" and r["intentos"][0]["cuenta"] == "reserva"
    assert tl.consumir(a)["taller"] == "jerry-3" and tl.estado(a)[0] is None
    with pytest.raises(ValueError):   # ya entregado: no se acepta otra vez
        tl.entregar("jerry-3", a, _entrega({"ENTREGA.json": b"{}"}))


def test_retirar_y_volver_a_hermes(tl, en):
    _config(tl, **{"jerry-3": {"max": 1}})
    a, d, _ = _encargo(en)
    (d / "PROMPT-taller.md").write_text("p")
    tl.ofrecer(a, "accounts", False, False, {}, "enc", "")
    assert tl.retirar(a) is True and tl.estado(a)[0] is None
    tl.ofrecer(a, "accounts", False, False, {}, "enc", "")
    tl.tomar("jerry-3")
    assert tl.retirar(a) is False
    assert tl.volver_a_hermes(a) == "jerry-3"
    with pytest.raises(ValueError):   # el taller llega tarde: no pisa lo que corre hermes
        tl.entregar("jerry-3", a, _entrega({"ENTREGA.json": b"{}"}))
    assert not (d / "ENTREGA.json").exists()


def test_remoto_bd_ro_pasa_los_argumentos_sin_shell(tl, monkeypatch):
    vistos = []
    monkeypatch.setattr(tl.os, "execv", lambda exe, args: vistos.append(args) or (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        tl.remoto("jerry-3", ["bd-ro", "accounts", "SELECT id FROM users WHERE id = 1; rm -rf /"])
    assert vistos[0][1:] == [str(tl.BD_RO), "accounts", "SELECT id FROM users WHERE id = 1; rm -rf /"]
    with pytest.raises(SystemExit):
        tl.remoto("jerry-3", ["encargo", "borrar", "x"])
    with pytest.raises(SystemExit):
        tl.remoto("hermes; rm", ["encargo", "tomar"])


# ---------------------------------------------------------------- encargo.py: quién va a un taller

def test_taller_elegible(en, tl):
    _, d, st = _encargo(en)
    assert en.taller_elegible(d, st) == {"app": "accounts", "qa": False, "lectura": False}
    assert en.taller_elegible(d, {**st, "app": None}) == {"app": None, "qa": False, "lectura": False}   # 2.ª tanda
    assert en.taller_elegible(d, {**st, "app": "wapi-go"}) is None
    assert en.taller_elegible(d, {**st, "via_libre": True}) is None
    assert en.taller_elegible(d, {**st, "planes": True}) is None
    assert en.taller_elegible(d, {**st, "de_juan": True}) is None
    assert en.taller_elegible(d, {**st, "de_juan": True, "clave": "correccion-pr-12-abc"}) == \
        {"app": "accounts", "qa": False, "lectura": False}
    assert en.taller_elegible(d, {**st, "de_juan": True, "clave": "adelante-pr-12-abc"})
    v = en.taller_elegible(d, {**st, "de_juan": True, "titulo": "En producción (accounts): #12",
                               "clave": "verificacion-prod-accounts-1"})
    assert v == {"app": "accounts", "qa": True, "lectura": False}
    for texto in ("Corre ~/pipeline/jerry-comando.py accounts jerry:arreglar", "Mira /home/hermes/whatsapp-jerry/media/x.jpg",
                  "El adjunto está en ~/entrada/correo/123/a.pdf", "Lee /home/hermes/entrada/instabox/x.md",
                  "Lo que hizo /home/hermes/encargos/1129-000000-otro/ENTREGA.json"):
        (d / "ENCARGO.md").write_text(texto)
        assert en.taller_elegible(d, st) is None, texto
    (d / "ENCARGO.md").write_text(f"Lee /home/hermes/encargos/{d.name}/conversacion.txt y ~/repos/Funnelchat")
    assert en.taller_elegible(d, st)
    (d / "ENCARGO.md").write_text("Hay un ejemplo de conversations en ~/entrada/laura-a-hermes/infra-wst.sh y test-wst.sh")
    assert en.taller_elegible(d, st), "los ejemplos de laura-a-hermes están en los talleres"


def test_corriendo_ahora_no_cuenta_lo_de_los_talleres(en, tl):
    _encargo(en, "1130-020010-a", estado="corriendo")
    _encargo(en, "1130-020011-b", estado="corriendo", taller="jerry-3")
    assert en.corriendo_ahora("otro") == 1


# ---------------------------------------------------------------- encargo.py: de punta a punta (taller falso)

def _sin_post(en, monkeypatch):
    for f in ("anotar_prs", "anotar_ya_en_produccion", "anotar_evidencia_prod", "limpiar_docker", "anotar_tiempos",
              "entregar_para_juan", "entregar_para_alexa", "entregar_equipo"):
        monkeypatch.setattr(en, f, lambda *a, **k: [] if f.startswith("anotar") or f == "limpiar_docker" else None)
    avisos = []
    monkeypatch.setattr(en, "avisar_juan", lambda t, espera=0: avisos.append(t))
    return avisos


def _claude_local(en, monkeypatch, d, usados):
    def correr_en_grupo(cmd, **kw):
        usados.append("hermes")
        (d / "ENTREGA.json").write_text(json.dumps({"texto": "hecho en hermes"}))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "ok"}), "")
    monkeypatch.setattr(en, "kr", lambda: types.SimpleNamespace(
        cuentas_disponibles=lambda: [{"alias": "reserva", "dir": "/x", "reserva": True}],
        claude_cmd=lambda c, cmd, desc, tipo: ["claude-tarea", *cmd[1:]], claude_env=lambda c: {},
        correr_en_grupo=correr_en_grupo, claude_falla_cuenta=lambda *a: False))


def _taller_falso(en, monkeypatch, tl, eid, guion):
    """Cada time.sleep de encargo.py es un «paso» del taller: guion es la lista de lo que hace en cada uno."""
    pasos = list(guion)

    def dormir(s):
        if pasos:
            pasos.pop(0)()
    monkeypatch.setattr(en.time, "sleep", dormir)
    return pasos


def test_corre_en_un_taller_y_entrega_desde_hermes(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1}})
    eid, d, _ = _encargo(en, sin_entrega=True)
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    avisos = _sin_post(en, monkeypatch)
    vistos = {}

    def tomar():
        vistos["j"] = tl.tomar("jerry-3")

    def entregar():
        tl.entregar("jerry-3", eid, _entrega({"ENTREGA.json": b'{"texto": "hecho en el taller"}', "AVANCE.md": b"ok"}))
    _taller_falso(en, monkeypatch, tl, eid, [tomar, entregar])
    en._correr(eid)
    st = json.loads((d / "estado.json").read_text())
    assert usados == [] and st["estado"] == "terminado" and st["taller"] == "jerry-3"
    assert st["taller_hecho"] == "jerry-3: terminado" and st["intentos"][0]["cuenta"] == "jerry-3:reserva"
    assert json.loads((d / "ENTREGA.json").read_text())["texto"] == "hecho en el taller"
    p = vistos["j"]["archivos"]
    prompt = base64.b64decode(p["PROMPT-taller.md"]).decode()
    assert "TALLER <<TALLER>>" in prompt and prompt.index("DÓNDE CORRES") < prompt.rindex("\n=== ENCARGO ===\n")
    assert prompt.endswith("Arregla la issue #1 de accounts.")
    assert "PROMPT-kiro.md" in p and vistos["j"]["proyecto"] == en.proyecto_compose(eid)
    log = (d / "encargo.log").read_text()
    assert "ofrecido a los talleres" in log and "arranco en el taller jerry-3" in log and "terminó: terminado" in log
    assert avisos == [] and tl.estado(eid)[0] is None


def test_si_el_taller_lo_devuelve_corre_en_hermes(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1}})
    eid, d, _ = _encargo(en, sin_entrega=True)
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)
    _taller_falso(en, monkeypatch, tl, eid, [lambda: tl.tomar("jerry-3"),
                                             lambda: tl.entregar("jerry-3", eid, _entrega({}, "devuelto"))])
    en._correr(eid)
    st = json.loads((d / "estado.json").read_text())
    assert usados == ["hermes"] and st["estado"] == "terminado" and "taller" not in st
    assert st["taller_falla"] == "jerry-3: devuelto"


def test_sin_latido_vuelve_a_hermes(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1}})
    eid, d, _ = _encargo(en, sin_entrega=True)
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)

    def tomar_y_callar():
        tl.tomar("jerry-3")
        with tl._lock():
            c = tl._cola()
            c["tomados"][eid]["latido"] -= en.TALLER_LATIDO_MAX_S + 60
            tl._guardar(c)
    _taller_falso(en, monkeypatch, tl, eid, [tomar_y_callar])
    en._correr(eid)
    assert usados == ["hermes"] and "no late hace" in (d / "encargo.log").read_text()
    assert tl.latido("jerry-3", eid) == {"seguir": False}


def test_nadie_lo_toma_y_hay_lugar_en_hermes(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1}})
    eid, d, _ = _encargo(en, sin_entrega=True)
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)
    t = [1000.0]
    monkeypatch.setattr(en.time, "time", lambda: t[0])
    monkeypatch.setattr(en.time, "sleep", lambda s: t.__setitem__(0, t[0] + s))
    en._correr(eid)
    assert usados == ["hermes"] and "ningún taller lo tomó" in (d / "encargo.log").read_text()
    assert tl.estado(eid)[0] is None


def test_no_elegible_corre_en_hermes_sin_ofrecerse(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1}})
    eid, d, _ = _encargo(en, sin_entrega=True, app=None, texto="Revisa en los logs de AWS por qué falla")
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)
    en._correr(eid)
    assert usados == ["hermes"] and "ofrecido" not in (d / "encargo.log").read_text()


def test_solo_taller_espera_aunque_no_haya_talleres(en, tl, monkeypatch):
    eid, d, _ = _encargo(en, sin_entrega=True, solo_taller=True, clave="backlog:1")
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)
    guion = [lambda: None, lambda: None, lambda: _config(tl, **{"jerry-3": {"max": 1}}), lambda: None,
             lambda: tl.tomar("jerry-3"),
             lambda: tl.entregar("jerry-3", eid, _entrega({"ENTREGA.json": b'{"texto": "ok"}'}))]
    _taller_falso(en, monkeypatch, tl, eid, guion)
    en._correr(eid)
    st = json.loads((d / "estado.json").read_text())
    assert usados == [] and st["estado"] == "terminado" and st["taller"] == "jerry-3"
    assert "espera un taller" in (d / "encargo.log").read_text()


def test_solo_taller_no_elegible_no_corre(en, tl, monkeypatch):
    eid, d, _ = _encargo(en, sin_entrega=True, solo_taller=True, app="wapi-go")
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)
    en._correr(eid)
    assert usados == [] and json.loads((d / "estado.json").read_text())["estado"] == "sin_taller"


def test_solo_taller_que_falla_se_vuelve_a_ofrecer_y_despues_avisa(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1}})
    eid, d, _ = _encargo(en, sin_entrega=True, solo_taller=True, clave="backlog:2")
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    avisos = _sin_post(en, monkeypatch)
    guion = []
    for _ in range(en.TALLER_TANDAS_SOLO):
        guion += [lambda: tl.tomar("jerry-3"), lambda: tl.entregar("jerry-3", eid, _entrega({}, "error"))]
    _taller_falso(en, monkeypatch, tl, eid, guion)
    en._correr(eid)
    st = json.loads((d / "estado.json").read_text())
    assert usados == [] and st["estado"] == "sin_terminar" and len(avisos) == 1 and "talleres" in avisos[0]


def test_backlog_con_pr_no_le_avisa_a_juan(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1, "apps": ["accounts"]}})   # sin app: corre en hermes (acá no hay quien lo tome)
    for clave, esperados in (("backlog:7", 0), ("otra", 1)):
        eid, d, _ = _encargo(en, f"1130-03000{esperados}-x", sin_entrega=True, clave=clave)
        usados = []
        _claude_local(en, monkeypatch, d, usados)
        avisos = _sin_post(en, monkeypatch)
        monkeypatch.setattr(en, "anotar_prs", lambda *a, **k: ["Funnelchat#7 → PR #99"])
        (d / "ENCARGO.md").write_text("x")
        st = json.loads((d / "estado.json").read_text())
        st["app"] = None
        (d / "estado.json").write_text(json.dumps(st))
        en._correr(eid)
        assert len(avisos) == esperados, clave


def test_cortar_suelta_el_taller(en, tl, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 1}})
    eid, d, _ = _encargo(en)
    (d / "PROMPT-taller.md").write_text("p")
    tl.ofrecer(eid, "accounts", False, False, {}, "enc", "")
    tl.tomar("jerry-3")
    en.soltar_taller(eid)
    assert tl.latido("jerry-3", eid) == {"seguir": False}


def test_nuevo_solo_taller(en, capsys):
    import argparse
    ns = argparse.Namespace(titulo="Issue #5", texto="Arregla #5.", archivo=None, para=None, cita=None, quien="backlog",
                            prioridad=False, de_juan=False, clave="backlog:5", sin_entrega=True, solo_taller=True,
                            app="accounts")
    en.nuevo(ns)
    eid = capsys.readouterr().out.strip().splitlines()[-1]
    assert json.loads((en.BASE / eid / "estado.json").read_text())["solo_taller"] is True


# ---------------------------------------------------------------- taller-encargos.py (el satélite)

@pytest.fixture
def sat(tmp_path, monkeypatch):
    m = _modulo("taller_satelite", "taller-encargos.py")
    m.HOME = tmp_path
    m.BASE = tmp_path / "encargos"
    m.STATE = tmp_path / "state"
    m.STATE.mkdir()
    m.LOG_F = tmp_path / "taller.log"
    m.REPO = tmp_path / "repo"
    m.CONFIG_RESERVA = tmp_path / ".claude-reserva"
    m.CRONO_SH = tmp_path / "no-hay.sh"
    m.CONOCIMIENTO = tmp_path / "pipeline" / "conocimiento"
    m.RESERVAS_ENV = tmp_path / "env"
    m.RESERVAS_ENV.write_text("")
    m.llamadas = []

    def principal(cmd, entrada=b"", timeout=300):
        m.llamadas.append((cmd, entrada))
        out = m.respuestas.pop(0) if m.respuestas else b"{}"
        return subprocess.CompletedProcess(cmd, 0, out, b"")
    m.respuestas = []
    m.principal = principal
    monkeypatch.setattr(m, "limpiar_docker", lambda d, p: None)
    monkeypatch.setattr(m, "git_fetch", lambda d: None)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    monkeypatch.setattr(m, "nombre_taller", lambda: "jerry-3")
    return m


def _agente_falso(sat, tmp_path, cuerpo):
    f = tmp_path / "claude-tarea"
    f.write_text("#!/bin/sh\n" + cuerpo)
    f.chmod(0o755)
    sat.CLAUDE_TAREA = f


def _carpeta_sat(sat, eid="1130-040000-issue-9", modo=None):
    d = sat.BASE / eid
    d.mkdir(parents=True)
    (d / "PROMPT-taller.md").write_text("Corres en el TALLER <<TALLER>>.\n=== ENCARGO ===\nArregla #9")
    (d / "PROMPT-kiro.md").write_text("kiro: TALLER <<TALLER>>")
    sat.guardar(d, {"id": eid, "estado": "en_cola", "tomado_at": int(sat.time.time()), "taller": "jerry-3",
                    "modo": modo or {"claude": True}, "proyecto": "enc11300400abcd"})
    return eid, d


def test_sat_archivos_que_vuelven(sat, tmp_path):
    d = tmp_path / "x"
    (d / "capturas").mkdir(parents=True)
    for n in ("ENTREGA.json", "AVANCE.md", "estado.json", "ENCARGO.md", "PROMPT-taller.md", "taller-estado.json",
              ".trazas.tsv", ".oculto", "informe.pdf"):
        (d / n).write_text(n)
    (d / "capturas" / "antes.png").write_bytes(b"png")
    (d / "enlace.txt").symlink_to(d / "informe.pdf")
    a = sat.archivos_que_vuelven(d)
    assert list(a)[:2] == ["ENTREGA.json", "AVANCE.md"]
    assert set(a) == {"ENTREGA.json", "AVANCE.md", ".trazas.tsv", "informe.pdf", "capturas/antes.png"}


def test_sat_correr_con_claude_y_entrega(sat, tmp_path):
    _agente_falso(sat, tmp_path, 'cat > prompt-visto.txt\necho "{\\"texto\\": \\"listo\\"}" > ENTREGA.json\n'
                                 'echo "{\\"result\\": \\"ok\\", \\"total_cost_usd\\": 1.5}"\n')
    eid, d = _carpeta_sat(sat)
    sat.correr(eid)
    assert "TALLER jerry-3" in (d / "prompt-visto.txt").read_text()
    cmd, cuerpo = sat.llamadas[-1]
    assert cmd == f"encargo entregar {eid}"
    j = json.loads(cuerpo)
    assert j["estado"] == "terminado" and "ENTREGA.json" in j["archivos"] and j["intentos"][0]["usd"] == 1.5
    assert sat.leer(d)["estado"] == "entregado"


def test_sat_kiro_sin_cupo_pasa_a_claude(sat, tmp_path):
    _agente_falso(sat, tmp_path, 'if [ "$1" = "--proveedor" ]; then exit 75; fi\ncat > /dev/null\n'
                                 'echo "{}" > ENTREGA.json\necho "{\\"result\\": \\"ok\\"}"\n')
    eid, d = _carpeta_sat(sat, modo={"kiro": ["opus", "xhigh"]})
    sat.correr(eid)
    st = sat.leer(d)
    assert [i["cuenta"] for i in st["intentos"]] == ["kiro-opus", "reserva"] and st["resultado"] == "terminado"
    assert "TALLER jerry-3" in (d / "PROMPT-kiro.md").read_text()


def test_sat_si_hermes_dice_que_no_siga_corta(sat, tmp_path, monkeypatch):
    _agente_falso(sat, tmp_path, "cat > /dev/null\nsleep 30\n")
    eid, d = _carpeta_sat(sat)
    monkeypatch.setattr(sat, "LATIDO_S", 0.2)
    sat.respuestas = [json.dumps({"seguir": False}).encode()]
    monkeypatch.setattr(sat.time, "sleep", lambda s: _DORMIR(min(s, 0.3)))
    sat.correr(eid)
    assert sat.leer(d)["estado"] == "cortado"
    assert not any(c.startswith("encargo entregar") for c, _ in sat.llamadas)


def test_sat_tomar_escribe_solo_nombres_simples(sat, monkeypatch):
    lanzadas = []

    def run(cmd, **kw):
        if cmd[0] == "systemd-run":
            lanzadas.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(sat.subprocess, "run", run)
    monkeypatch.setattr(sat, "frenado", lambda: None)
    monkeypatch.setattr(sat, "hay_aire", lambda: (True, ""))
    archivos = {"PROMPT-taller.md": base64.b64encode(b"p").decode(), "../escape.txt": base64.b64encode(b"x").decode(),
                "sub/x.md": base64.b64encode(b"x").decode(), "a/b/c.md": base64.b64encode(b"x").decode(),
                "../sub/y.md": base64.b64encode(b"x").decode()}
    sat.respuestas = [json.dumps({"id": "1130-050000-issue-3", "titulo": "T", "app": "accounts", "modo": {"claude": True},
                                  "proyecto": "enc1", "archivos": archivos}).encode(), b"{}"]
    sat.tomar()
    d = sat.BASE / "1130-050000-issue-3"
    assert (d / "PROMPT-taller.md").read_text() == "p" and not (sat.BASE / "escape.txt").exists()
    assert (d / "sub" / "x.md").read_text() == "x" and not (d / "a").exists() and not (sat.BASE / "sub").exists()
    assert len(lanzadas) == 1 and "--unit=taller-1130-050000-issue-3" in lanzadas[0]
    assert sat.leer(d)["taller"] == "jerry-3"


# ---------------------------------------------------------------- 2.ª tanda (30-nov): sin app, adjuntos, lectura, liviano

def _git_repo(p, n=2):
    subprocess.run(["git", "init", "-q", str(p)], check=True)
    shas = []
    for i in range(n):
        (p / "f.txt").write_text(str(i))
        subprocess.run(["git", "-C", str(p), "add", "."], check=True)
        subprocess.run(["git", "-C", str(p), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", f"c{i}"],
                       check=True)
        shas.append(subprocess.run(["git", "-C", str(p), "rev-parse", "HEAD"], capture_output=True,
                                   text=True).stdout.strip())
        subprocess.run(["git", "-C", str(p), "update-ref", "refs/remotes/origin/main", shas[-1]], check=True)
    return shas


def test_sin_app_lectura_y_para(tl, en):
    _config(tl, **{"jerry-3": {"max": 2, "apps": ["accounts"]}, "jerry-1": {"max": 1, "solo_lectura": True},
                   "jerry-4": {"max": 1}, "jerry-6": {"max": 3}, "jerry-5": {"max": 1, "activo": False}})
    ids = {}
    for k in "abcp":
        ids[k], d, _ = _encargo(en, f"1130-02010{'abcp'.index(k)}-{k}", app=None)
        (d / "PROMPT-taller.md").write_text("p")
    tl.ofrecer(ids["a"], None, False, False, {}, "enc", "A", lectura=True)
    tl.ofrecer(ids["b"], None, False, False, {}, "enc", "B")
    tl.ofrecer(ids["c"], "accounts", False, False, {}, "enc", "C")
    assert tl.alguno_acepta(None, lectura=True) and tl.hay_lugar(None)
    assert tl.tomar("jerry-3")["id"] == ids["c"]   # jerry-3 solo accounts: lo sin app no
    j = tl.tomar("jerry-1")
    assert j["id"] == ids["a"] and j["lectura"] is True   # el liviano solo toma lo de lectura
    assert tl.tomar("jerry-4")["id"] == ids["b"]
    tl.ofrecer(ids["p"], None, False, False, {}, "", "P", lectura=True, para="jerry-5")
    assert tl.tomar("jerry-6") == {} and tl.tomar("jerry-5") == {}   # «para» otro / apagado sin pedirla por id
    assert tl.tomar("jerry-6", ids["p"]) == {}
    assert tl.tomar("jerry-5", ids["p"])["id"] == ids["p"]   # la prueba en seco: por id, aunque esté apagado


def test_viajan_adjuntos_y_conocimiento_y_cabe(tl, en, tmp_path, monkeypatch):
    _config(tl, **{"jerry-3": {"max": 3}})
    a, d, _ = _encargo(en, "1130-020200-a", app=None)
    (d / "PROMPT-taller.md").write_text("p")
    (d / "adjuntos").mkdir()
    (d / "adjuntos" / "foto.jpg").write_bytes(b"jpg")
    monkeypatch.setattr(tl, "CONOCIMIENTO", tmp_path / "conoc")
    tl.CONOCIMIENTO.mkdir()
    (tl.CONOCIMIENTO / "README.md").write_text("notas")
    assert tl.cabe(d)
    tl.ofrecer(a, None, False, False, {}, "", "")
    j = tl.tomar("jerry-3")
    assert base64.b64decode(j["archivos"]["adjuntos/foto.jpg"]) == b"jpg" and "README.md" in j["conocimiento"]
    (d / "adjuntos" / "hondo").mkdir()
    assert not tl.cabe(d)   # carpetas más hondas: no viaja
    (d / "adjuntos" / "hondo").rmdir()
    monkeypatch.setattr(tl, "VIAJA_MAX", 2)
    assert not tl.cabe(d)   # algo más grande que el tope: no viaja


def test_monorepo_bundle_incremental(tl, tmp_path):
    repo = tmp_path / "mono"
    c0, c1 = _git_repo(repo)
    tl.REPO = repo

    def bundle(base):
        f = (tmp_path / "b.bundle").open("wb")
        viejo, sys.stdout = sys.stdout, types.SimpleNamespace(buffer=f, flush=lambda: None)
        try:
            rc = tl.monorepo(base)
        finally:
            sys.stdout = viejo
            f.close()
        return rc, (tmp_path / "b.bundle").read_bytes()
    rc, b = bundle(c0)
    assert rc == 0 and f"-{c0}".encode() in b and f"{c1} refs/remotes/origin/main".encode() in b
    rc, b = bundle("")
    assert rc == 0 and b"\n-" not in b.split(b"\n\n")[0] and c1.encode() in b   # completo
    rc, b = bundle("0" * 40)
    assert rc == 0 and b"\n-" not in b.split(b"\n\n")[0]   # base desconocida: completo
    assert bundle(c1) == (0, b"")   # al día: nada


def _caso_sin_app(en, texto, **st):
    st.setdefault("titulo", "Pregunta de Ana")
    _, d, s = _encargo(en, "1130-020300-x", app=None, texto=texto, **st)
    return en.taller_elegible(d, s)


def test_sin_app_elegible_y_lectura(en, tl, tmp_path, monkeypatch):
    monkeypatch.setattr(en, "HOME", tmp_path)
    fijo = ("Si es una pregunta (el estado de un PR, un issue o un despliegue; los logs), no inventes.\n"
            "Ana tiene vía libre (Juan: «que pregunte lo que quiera»): nada de facturas, planes ni pagos.\n"
            "La entrega le llega a Ana por este mismo chat: issue y PR que la cierre.\n")
    hist = "\n## Lo que ya se habló\nJERRY: revisé los logs de AWS y la factura de Hotmart.\n"
    ok = "Lo que pide:\n¿Qué le decimos a quien dice que lo hace con Claude?\n"
    assert _caso_sin_app(en, ok + fijo + hist) == {"app": None, "qa": False, "lectura": True}
    assert _caso_sin_app(en, "Revisa en los logs por qué falla.\n" + fijo) is None   # logs = AWS
    assert _caso_sin_app(en, ok, titulo="Optimización: pagan ~138 USD/mes de API Gateway") is None
    assert _caso_sin_app(en, "Avísame cuando Juan lo apruebe") is None
    assert _caso_sin_app(en, "Diagnóstico de la cuenta y su renovación") is None
    assert _caso_sin_app(en, "Pásalo a Notion") is None
    assert _caso_sin_app(en, "Necesito que se pueda agregar contactos por username")["lectura"] is False
    assert _caso_sin_app(en, "Analiza este reel: https://www.instagram.com/reel/x")["lectura"] is False
    assert _caso_sin_app(en, ok, clave="opt-apigw") is None
    assert _caso_sin_app(en, ok, titulo="En producción (grouplink): #1") is None
    assert _caso_sin_app(en, ok, de_juan=True) is None
    assert _caso_sin_app(en, ok, via_libre=True) is None


def test_adjuntos_del_pedido_viajan(en, tl, tmp_path, monkeypatch):
    monkeypatch.setattr(en, "HOME", tmp_path)
    media = tmp_path / "whatsapp-jerry" / "media" / "2026-11-30" / "dm-wa-ana"
    media.mkdir(parents=True)
    (media / "AB12.jpg").write_bytes(b"jpg")
    (media / "AB12.txt").write_text("ficha")
    texto = ("Lo que pide:\nMira la captura.\nAdjuntos:\n- una imagen: ~/whatsapp-jerry/media/2026-11-30/dm-wa-ana/AB12.jpg"
             "\n\n## Lo que ya se habló\nJERRY: vi ~/whatsapp-jerry/media/2026-11-01/dm-wa-ana/NOESTA.jpg\n")
    eid, d, st = _encargo(en, "1130-020400-a", app=None, titulo="Captura", texto=texto)
    assert en.taller_elegible(d, st) == {"app": None, "qa": False, "lectura": False}   # el del historial no frena
    en.preparar_taller(d, st, "")
    assert (d / "adjuntos" / "AB12.jpg").read_bytes() == b"jpg" and (d / "adjuntos" / "AB12.txt").read_text() == "ficha"
    p = (d / "PROMPT-taller.md").read_text()
    assert "<<CARPETA>>/adjuntos/AB12.jpg" in p and "media/2026-11-30" not in p and "<<TALLER_NOTA>>" in p
    (media / "AB12.jpg").unlink()
    assert en.taller_elegible(d, st) is None   # un adjunto que ya no está: hermes
    (media / "AB12.jpg").write_bytes(b"0" * 10)
    monkeypatch.setattr(en, "ADJUNTO_MAX", 5)
    assert en.taller_elegible(d, st) is None   # muy grande: hermes


def test_sin_app_de_lectura_va_al_taller_liviano(en, tl, monkeypatch):
    _config(tl, **{"jerry-1": {"max": 1, "solo_lectura": True}})
    eid, d, _ = _encargo(en, app=None, titulo="Pregunta", sin_entrega=True,
                         texto="Lo que pide:\n¿Qué le decimos a quien dice que lo hace con Claude?")
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)
    _taller_falso(en, monkeypatch, tl, eid, [lambda: tl.tomar("jerry-1"), lambda: tl.entregar(
        "jerry-1", eid, _entrega({"ENTREGA.json": b'{"texto": "respuesta"}'}))])
    en._correr(eid)
    st = json.loads((d / "estado.json").read_text())
    assert usados == [] and st["estado"] == "terminado" and st["taller"] == "jerry-1"


def test_sin_app_que_no_es_de_lectura_no_va_al_liviano(en, tl, monkeypatch):
    _config(tl, **{"jerry-1": {"max": 1, "solo_lectura": True}})
    eid, d, _ = _encargo(en, app=None, titulo="Pedido", sin_entrega=True, texto="Necesito que se pueda exportar")
    usados = []
    _claude_local(en, monkeypatch, d, usados)
    _sin_post(en, monkeypatch)
    _taller_falso(en, monkeypatch, tl, eid, [])
    en._correr(eid)
    assert usados == ["hermes"] and "ofrecido" not in (d / "encargo.log").read_text()


def test_sat_liviano_trae_el_monorepo_y_avisa_en_el_prompt(sat, tmp_path):
    hermes_repo = tmp_path / "hermes-mono"
    c0, c1 = _git_repo(hermes_repo)
    subprocess.run(["git", "clone", "-q", str(hermes_repo), str(sat.REPO)], check=True)
    subprocess.run(["git", "-C", str(sat.REPO), "update-ref", "refs/remotes/origin/main", c0], check=True)
    subprocess.run(["git", "-C", str(sat.REPO), "checkout", "-q", "-B", "main", c0], check=True)
    subprocess.run(["git", "-C", str(hermes_repo), "bundle", "create", "-q", str(tmp_path / "b"),
                    "refs/remotes/origin/main", f"^{c0}"], check=True)
    (sat.STATE / "taller-liviano").write_text("")
    sat.respuestas = [(tmp_path / "b").read_bytes()]
    eid, d = _carpeta_sat(sat)
    assert sat.traer_monorepo(d) is True and sat.llamadas[-1][0] == f"encargo monorepo {c0}"
    head = subprocess.run(["git", "-C", str(sat.REPO), "rev-parse", "HEAD", "refs/remotes/origin/main"],
                          capture_output=True, text=True).stdout.split()
    assert head == [c1, c1]
    sat.respuestas = [b""]   # ya al día: hermes no manda nada
    assert sat.traer_monorepo(d) is True and sat.llamadas[-1][0] == f"encargo monorepo {c1}"
    (d / "PROMPT-taller.md").write_text("TALLER <<TALLER>> en <<CARPETA>>\n<<TALLER_NOTA>>\n=== ENCARGO ===\n¿Qué?")
    _agente_falso(sat, tmp_path, 'cat > prompt-visto.txt\necho "$CLAUDE_CONFIG_DIR" > cfg.txt\n'
                                 'echo "{}" > ENTREGA.json\necho "{\\"result\\": \\"ok\\"}"\n')
    sat.respuestas = []
    sat.correr(eid)
    visto = (d / "prompt-visto.txt").read_text()
    assert f"en {d}\n" in visto and "ESTE TALLER ES LIVIANO" in visto and "<<" not in visto
    assert (d / "cfg.txt").read_text().strip() == str(sat.HOME / ".claude")


def test_sat_devolver_md_lo_devuelve(sat, tmp_path):
    _agente_falso(sat, tmp_path, 'cat > /dev/null\necho "falta AWS: los logs" > DEVOLVER.md\n'
                                 'echo "{\\"result\\": \\"ok\\"}"\n')
    eid, d = _carpeta_sat(sat)
    sat.correr(eid)
    j = json.loads(sat.llamadas[-1][1])
    assert j["estado"] == "devuelto" and "falta AWS" in j["motivo"] and "DEVOLVER.md" in j["archivos"]
    assert len(j["intentos"]) == 1


def test_sat_prueba_en_seco(sat, tmp_path, monkeypatch):
    c0, = _git_repo(sat.REPO, 1)
    real = subprocess.run
    lanzadas = []

    def run(cmd, **kw):
        if cmd[0] == "systemd-run":
            lanzadas.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real(cmd, **kw)
    monkeypatch.setattr(sat.subprocess, "run", run)
    monkeypatch.setattr(sat, "frenado", lambda: None)
    monkeypatch.setattr(sat, "hay_aire", lambda: (True, ""))
    eid = "1130-060000-prueba-seco"
    archivos = {"PROMPT-taller.md": base64.b64encode(b"p").decode(), "adjuntos/a.jpg": base64.b64encode(b"j").decode()}
    sat.respuestas = [json.dumps({"id": eid, "titulo": "T", "app": None, "modo": {"claude": True}, "proyecto": "",
                                  "archivos": archivos, "conocimiento": {"README.md": base64.b64encode(b"n").decode()},
                                  "lectura": True}).encode()]
    sat.tomar(solo=eid)
    d = sat.BASE / eid
    assert sat.llamadas[0][0] == f"encargo tomar {eid}" and sat.leer(d)["seco"] is True and len(lanzadas) == 1
    assert (sat.HOME / "pipeline" / "conocimiento" / "README.md").read_text() == "n"
    sat.respuestas = [json.dumps({"seguir": True, "agregado": ""}).encode(), b"ok ENTREGA.json"]
    sat.correr(eid)
    j = json.loads(sat.llamadas[-1][1])
    e = json.loads(base64.b64decode(j["archivos"]["ENTREGA.json"]))
    assert j["estado"] == "terminado" and e["monorepo"] == c0 and e["latido"] is True and "adjuntos/a.jpg" in e["recibidos"]
    assert sat.llamadas[1][0] == f"encargo latido {eid}"
