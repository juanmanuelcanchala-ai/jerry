"""26-nov (Juan: «quita todos esos topes, no se necesita horario para despliegue; además esa pasada no debería ser un cron,
debería ser que cada que se sume un PR a la lista procesarlo y subirlo»): pasada-prs.py sin horario ni topes, una pasada
por app a la vez (las de apps distintas en paralelo) y como servicio (--vigilar).
    ~/pipeline/pruebas/correr.sh [<pasada-prs.py>] -- -q test_pasada_prs.py
Sin red: gh, los archivos del PR y el lanzamiento del encargo son dobles.
"""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).parent
PY = AQUI / "pasada-prs.py"


def _verde():
    return [{"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS", "workflowName": "ci"}]


def _rojo():
    return [{"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "FAILURE", "workflowName": "ci"}]


def _pr(n, app, checks=None, oid=None):
    return {"number": n, "title": f"PR {n}", "headRefName": f"hermes/{app}-{n}", "headRefOid": oid or f"{n:040x}",
            "author": {"login": "jerry-funnelchat"}, "isDraft": False, "mergeable": "MERGEABLE",
            "labels": [{"name": f"app:{app}"}], "statusCheckRollup": _verde() if checks is None else checks}


@pytest.fixture
def pp(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("pasada_prs_prueba", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    home = tmp_path / "home"
    st = home / "pipeline" / "state"
    st.mkdir(parents=True)
    (home / "encargos").mkdir()
    (home / "entrada" / "instabox").mkdir(parents=True)
    monkeypatch.setattr(m, "HOME", home)
    monkeypatch.setattr(m, "PIPE", home / "pipeline")
    monkeypatch.setattr(m, "STATE", st)
    monkeypatch.setattr(m, "REG", st / "pasada-prs.json")
    monkeypatch.setattr(m, "BASE", home / "encargos")
    monkeypatch.setattr(m, "ENTRADA_FLOTA", home / "entrada" / "instabox")
    (st / "merge-rapido-off").touch()   # 27-nov: estas pruebas son de la pasada con agente (el camino rápido, en test_camino_rapido)
    m.PRS = []                       # lo que devuelve «gh pr list»
    m.LANZADAS = []                  # [(app, [n…])]
    m.FALLA_LANZAR = False

    def gh_json(*a, timeout=90):
        if a[:2] == ("pr", "list"):
            return m.PRS
        if a[:2] == ("run", "list"):
            return [{"conclusion": "success"}]
        raise AssertionError(f"gh inesperado: {a}")

    def archivos_pr(n):
        pr = next(p for p in m.PRS if p["number"] == n)
        return [f"apps/{pr['labels'][0]['name'][4:]}/src/x{n}.php"]

    def lanzar(sel, para_juan):
        if m.FALLA_LANZAR:
            return None
        eid = f"1126-0000{len(m.LANZADAS):02d}-pasada"
        m.LANZADAS.append((sel[0]["app"], [p["n"] for p in sel], list(para_juan)))
        estado(m, eid, "en_cola")
        return eid

    monkeypatch.setattr(m, "gh_json", gh_json)
    monkeypatch.setattr(m, "archivos_pr", archivos_pr)
    monkeypatch.setattr(m, "lanzar", lanzar)
    return m


def estado(m, eid, est, clave=None):
    d = m.BASE / eid
    d.mkdir(exist_ok=True)
    (d / "estado.json").write_text(json.dumps({"id": eid, "clave": clave or f"pasada-prs-auto-{eid}", "estado": est,
                                               "entrega": "entregado" if est == "terminado" else None}))


def reg(m):
    return json.loads(m.REG.read_text())


# ---------------------------------------------------------------- sin topes ni horario

def test_no_quedan_ni_horario_ni_topes(pp):
    for viejo in ("HORA_UTC", "MAX_DIA", "MAX_PRS", "SIN_TOPE", "sin_tope", "pasadas_hoy"):
        assert not hasattr(pp, viejo), viejo


def test_todos_los_listos_salen_aunque_ya_hubo_muchas_pasadas_hoy(pp):
    hoy = time.strftime("%Y-%m-%d", time.gmtime())
    pp.REG.write_text(json.dumps({"pasadas": [{"encargo": f"viejo-{i}", "dia": hoy, "at": 1, "prs": [i]} for i in range(9)]}))
    pp.PRS = [_pr(n, "accounts") for n in range(100, 108)]   # 8 PRs de la misma app: antes iban 5
    assert pp.una_vuelta() == 0
    assert pp.LANZADAS == [("accounts", list(range(100, 108)), [])]


def test_una_pasada_por_app_y_las_apps_en_paralelo(pp):
    pp.PRS = [_pr(10, "accounts"), _pr(11, "conversations"), _pr(12, "accounts")]
    assert pp.una_vuelta() == 0
    assert sorted(pp.LANZADAS) == [("accounts", [10, 12], []), ("conversations", [11], [])]
    r = reg(pp)
    assert sorted(p["apps"][0] for p in r["pasadas"]) == ["accounts", "conversations"]
    assert all(r["vistos"][str(n)]["res"] == "encargo" for n in (10, 11, 12))


def test_un_pr_de_una_app_ocupada_entra_apenas_termina_su_pasada(pp):
    pp.PRS = [_pr(10, "accounts")]
    pp.una_vuelta()
    (eid,) = [p["encargo"] for p in reg(pp)["pasadas"]]
    pp.PRS.append(_pr(20, "accounts"))
    pp.PRS.append(_pr(21, "nova"))
    pp.una_vuelta()
    assert [a for a, *_ in pp.LANZADAS] == ["accounts", "nova"]   # accounts ocupada: el #20 espera
    assert "20" not in reg(pp).get("vistos", {})
    estado(pp, eid, "terminado")
    pp.una_vuelta()
    assert pp.LANZADAS[-1][:2] == ("accounts", [20])


def test_una_pasada_viva_que_no_dice_sus_apps_frena_todas(pp):
    estado(pp, "1126-manual", "corriendo", clave="pasada-prs-a-mano")
    pp.PRS = [_pr(10, "accounts"), _pr(11, "nova")]
    assert pp.una_vuelta() == 0
    assert pp.LANZADAS == []
    estado(pp, "1126-manual", "terminado", clave="pasada-prs-a-mano")
    pp.una_vuelta()
    assert len(pp.LANZADAS) == 2


def test_lo_que_el_filtro_deja_para_juan_va_en_una_sola_pasada(pp, monkeypatch):
    pp.PRS = [_pr(10, "accounts"), _pr(11, "nova"), _pr(12, "conversations")]
    orig = pp.archivos_pr
    monkeypatch.setattr(pp, "archivos_pr", lambda n: ["apps/conversations/database/migrations/x.php"] if n == 12 else orig(n))
    pp.una_vuelta()
    con = [pj for *_, pj in pp.LANZADAS if pj]
    assert con == [[(12, "trae migraciones")]]


# ---------------------------------------------------------------- CI y reintentos

def test_un_ci_rojo_que_se_pone_verde_con_el_mismo_head_vuelve(pp):
    pp.PRS = [_pr(10, "accounts", checks=_rojo())]
    pp.una_vuelta()
    assert reg(pp)["vistos"]["10"]["res"] == "ci_rojo" and pp.LANZADAS == []
    pp.una_vuelta()
    assert pp.LANZADAS == []                       # sigue rojo: no se relanza ni se vuelve a anotar
    pp.PRS = [_pr(10, "accounts", checks=_verde())]   # re-run en verde, mismo head
    pp.una_vuelta()
    assert pp.LANZADAS == [("accounts", [10], [])]


def test_reintento_a_la_hora_y_a_las_24_h_si_la_cancelaron(pp):
    pp.PRS = [_pr(10, "accounts"), _pr(11, "nova")]
    pp.una_vuelta()
    por_app = {p["apps"][0]: p["encargo"] for p in reg(pp)["pasadas"]}
    estado(pp, por_app["accounts"], "fallido")
    estado(pp, por_app["nova"], "cancelado")
    r = reg(pp)
    antes = time.time()
    pp.marcar_reintentos(r, pp.encargos_pasada())
    assert abs(r["vistos"]["10"]["reintentar_desde"] - (antes + 3600)) < 5
    assert abs(r["vistos"]["11"]["reintentar_desde"] - (antes + 24 * 3600)) < 5


def test_si_encargo_py_no_la_lanza_no_insiste_cada_minuto(pp):
    pp.PRS = [_pr(10, "accounts")]
    pp.FALLA_LANZAR = True
    assert pp.una_vuelta() == 1
    pp.FALLA_LANZAR = False
    pp.una_vuelta()
    assert pp.LANZADAS == []                       # espera LANZAR_REINTENTO_S
    pp._NO_ANTES["accounts"] = 0
    pp.una_vuelta()
    assert pp.LANZADAS == [("accounts", [10], [])]


def test_rojo_en_main_vence(pp, monkeypatch):
    llamadas = []
    monkeypatch.setattr(pp, "gh_json", lambda *a, **k: llamadas.append(a) or [{"conclusion": "failure"}])
    assert pp.rojo_en_main("ci") and pp.rojo_en_main("ci")
    assert len(llamadas) == 1
    pp._ROJO_MAIN["ci"] = (True, time.time() - pp.ROJO_MAIN_TTL_S - 1)
    pp.rojo_en_main("ci")
    assert len(llamadas) == 2


def test_interruptor_apaga(pp):
    (pp.STATE / "pasada-prs-off").touch()
    pp.PRS = [_pr(10, "accounts")]
    assert pp.una_vuelta() == 0 and pp.LANZADAS == []


def test_seco_no_lanza_ni_guarda(pp, monkeypatch):
    monkeypatch.setattr(pp, "SECO", True)
    pp.PRS = [_pr(10, "accounts")]
    assert pp.una_vuelta() == 0
    assert not pp.REG.exists()


# ---------------------------------------------------------------- plantilla

def test_la_plantilla_dice_la_app_y_que_hay_otras_en_paralelo(pp):
    t = pp.texto_encargo([{"n": 10, "oid": "a" * 40, "app": "accounts", "titulo": "X", "ci": "", "flota": None}], [])
    assert "app accounts" in t and "OTRAS apps" in t
    assert "cada 2 h" not in t


# ---------------------------------------------------------------- servicio

def test_vigilar_dice_cada_aviso_una_vez(pp, capsys, monkeypatch):
    monkeypatch.setattr(pp, "VIGILANDO", True)
    pp._DICHO_AHORA = set()
    pp.log("sin PRs nuevos listos para la pasada")
    pp._DICHO, pp._DICHO_AHORA = pp._DICHO_AHORA, set()
    pp.log("sin PRs nuevos listos para la pasada")
    pp.log("lancé la pasada x (accounts): #10")
    assert capsys.readouterr().out.count("sin PRs nuevos") == 1


def _servicio(tmp_path, script):
    home = tmp_path / "h"
    (home / "pipeline" / "state").mkdir(parents=True)
    (home / "pipeline" / "state" / "pasada-prs-off").touch()   # que no toque GitHub
    log = tmp_path / "log"
    p = subprocess.Popen([sys.executable, str(script), "--vigilar", "--cada", "1"], stdout=log.open("w"),
                         stderr=subprocess.STDOUT, env={"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    return p, log


def _esperar(log, texto, s=15, veces=1):
    fin = time.time() + s
    while time.time() < fin:
        if log.read_text().count(texto) >= veces:
            return True
        time.sleep(0.2)
    return False


def test_el_servicio_termina_limpio_con_sigterm(tmp_path):
    p, log = _servicio(tmp_path, PY)
    try:
        assert _esperar(log, "vigilando los PRs listos")
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=10) == 0
    finally:
        p.kill()
    assert log.read_text().count("pasada-prs-off: no hago nada") == 1   # el aviso repetido sale una vez


def test_el_servicio_sigue_con_la_version_nueva_si_cambia_el_archivo(tmp_path):
    copia = tmp_path / "pasada-prs.py"
    copia.write_text(PY.read_text())
    p, log = _servicio(tmp_path, copia)
    try:
        assert _esperar(log, "vigilando los PRs listos")
        time.sleep(0.05)
        copia.write_text(PY.read_text() + "\n# versión nueva\n")
        assert _esperar(log, "sigo con la versión nueva")
        assert _esperar(log, "vigilando los PRs listos", veces=2)   # el mismo proceso, ya con la versión nueva
        assert p.poll() is None
    finally:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
