"""30-nov: con las cuentas de Kiro sin créditos (29-nov, 02:50 UTC: 22 h sin terminar un encargo con 42 lugares libres en
Claude), el intento del encargo pasa a Claude por claude-tarea. kiro_con_cupo mira `claude-tarea caben --json` con caché
de 5 min; un 75 de Kiro la pone en 0 al instante. Sin red: claude-tarea y kiro-runner falsos.
    ~/pipeline/pruebas/correr.sh [encargo.py] -- -q test_kiro_a_claude.py
"""
import json
import subprocess
import time
import types

from test_revision_encargos import en  # noqa: F401 (en es un fixture)


def _caben(en, tmp_path, kiro, claude=40, rc=0):
    en.CLAUDE_TAREA = tmp_path / "claude-tarea"
    en.CLAUDE_TAREA.write_text("#!/bin/sh\n")
    en.CABEN_F = en.STATE / "encargos-caben.json"
    llamadas = []

    def run(cmd, **kw):
        llamadas.append(cmd)
        return subprocess.CompletedProcess(cmd, rc, json.dumps({"kiro": kiro, "claude": claude, "caben": kiro + claude}), "")
    en.subprocess = types.SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)
    return llamadas


def test_sin_cupo_de_kiro_dice_que_no_y_guarda_la_cache(en, tmp_path):
    llamadas = _caben(en, tmp_path, kiro=0)
    assert en.kiro_con_cupo() is False
    assert llamadas[0][1:] == ["caben", "--json"]
    assert json.loads(en.CABEN_F.read_text())["kiro"] == 0
    assert en.kiro_con_cupo() is False and len(llamadas) == 1   # dentro de los 5 min no vuelve a preguntar


def test_con_cupo_dice_que_si_y_la_cache_vence(en, tmp_path):
    llamadas = _caben(en, tmp_path, kiro=3)
    assert en.kiro_con_cupo() is True
    en.CABEN_F.write_text(json.dumps({"t": time.time() - 301, "kiro": 0}))
    assert en.kiro_con_cupo() is True and len(llamadas) == 2


def test_sin_respuesta_o_apagado_se_asume_que_si(en, tmp_path):
    _caben(en, tmp_path, kiro=0)
    en.subprocess = types.SimpleNamespace(run=lambda *a, **k: (_ for _ in ()).throw(OSError("sin red")))
    assert en.kiro_con_cupo() is True
    _caben(en, tmp_path, kiro=0)
    (en.STATE / "encargos-kiro-sin-respaldo").write_text("")
    assert en.kiro_con_cupo() is True


def test_un_75_de_kiro_marca_sin_cupo_y_no_duerme(en, tmp_path, monkeypatch):
    _caben(en, tmp_path, kiro=5)
    d = tmp_path / "enc"
    d.mkdir()
    dormido = []
    monkeypatch.setattr(en.time, "sleep", lambda s: dormido.append(s))
    k = types.SimpleNamespace(correr_en_grupo=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 75, "", "sin cupo"))
    ok, _, _ = en.correr_kiro(k, d, "p", "1130-010000-x", "opus", "xhigh")
    assert ok is False and dormido == []
    assert json.loads(en.CABEN_F.read_text())["kiro"] == 0 and en.kiro_con_cupo() is False


def test_correr_usa_claude_cuando_kiro_no_tiene_cupo(en, tmp_path, monkeypatch):
    _caben(en, tmp_path, kiro=0)
    en.KIRO_F = en.STATE / "encargos-kiro"
    en.KIRO_F.write_text("opus xhigh")
    eid = "1130-020000-prueba"
    d = en.BASE / eid
    d.mkdir(parents=True)
    (d / "ENCARGO.md").write_text("Arregla algo.")
    st = {"id": eid, "titulo": "Prueba", "estado": "en_cola", "intentos": [], "para": "", "sin_entrega": True}
    (d / "estado.json").write_text(json.dumps(st))
    usados = []
    monkeypatch.setattr(en, "correr_kiro", lambda *a, **k: usados.append("kiro") or (True, "", "kiro-opus"))

    def correr_en_grupo(cmd, **kw):
        usados.append("claude")
        (d / "ENTREGA.json").write_text(json.dumps({"texto": "listo"}))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "ok", "total_cost_usd": 0}), "")
    falso = types.SimpleNamespace(
        cuentas_disponibles=lambda: [{"alias": "reserva", "dir": str(tmp_path), "reserva": True}],
        claude_cmd=lambda c, cmd, desc, tipo: ["claude-tarea", "--", *cmd[1:]], claude_env=lambda c: {},
        correr_en_grupo=correr_en_grupo, claude_falla_cuenta=lambda *a: False)
    monkeypatch.setattr(en, "kr", lambda: falso)
    for f in ("anotar_prs", "anotar_ya_en_produccion", "anotar_evidencia_prod", "limpiar_docker", "anotar_tiempos",
              "entregar_para_juan", "entregar_para_alexa", "entregar_equipo"):
        monkeypatch.setattr(en, f, lambda *a, **k: [] if f.startswith("anotar") or f == "limpiar_docker" else None)
    en._correr(eid)
    assert usados == ["claude"]
    log = (d / "encargo.log").read_text()
    assert "Kiro sin cupo: este intento va a Claude" in log and "intento 1 con reserva: ok" in log
    assert json.loads((d / "estado.json").read_text())["estado"] == "terminado"
