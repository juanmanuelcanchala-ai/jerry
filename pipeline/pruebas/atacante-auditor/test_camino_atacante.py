"""28-nov (Juan: «termina de completar … el atacante, auditor»): el auditor (auditar-pr.py) y el atacante (atacar-pr.py) en
el camino rápido de pasada-prs.py. Sin red: GitHub, el revisor, el auditor, el atacante, los merges y los encargos son dobles.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor
(PASADA_PRS=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
PY = Path(os.environ.get("PASADA_PRS") or next((x for x in (AQUI / "pasada-prs.py", Path.home() / "pipeline" / "pasada-prs.py")
                                               if x.exists()), AQUI / "pasada-prs.py"))
JUAN = "573000000101@s.whatsapp.net"


def _checks(estado="verde"):
    if estado == "pendiente":
        return [{"__typename": "CheckRun", "name": "tests", "status": "IN_PROGRESS", "conclusion": None, "workflowName": "ci"}]
    concl = {"verde": "SUCCESS", "rojo": "FAILURE"}[estado]
    return [{"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": concl, "workflowName": "ci"}]


def _pr(n, app="conversations", ci="verde", oid=None, mergeable="MERGEABLE"):
    return {"number": n, "title": f"Arreglo {n}", "headRefName": f"hermes/{app}-{n}", "headRefOid": oid or f"{n:040x}",
            "author": {"login": "jerry-funnelchat"}, "isDraft": False, "mergeable": mergeable, "body": "",
            "labels": [{"name": f"app:{app}"}], "statusCheckRollup": _checks(ci)}


@pytest.fixture
def cr(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("pasada_prs_atacante", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    home = tmp_path / "home"
    st = home / "pipeline" / "state"
    st.mkdir(parents=True)
    (home / "encargos").mkdir()
    (home / "entrada" / "instabox").mkdir(parents=True)
    for s in ("auditar-pr.py", "atacar-pr.py"):   # con los scripts instalados el auditor y el atacante están activos
        (home / "pipeline" / s).write_text("# doble\n")
    for k, v in {"HOME": home, "PIPE": home / "pipeline", "STATE": st, "REG": st / "pasada-prs.json", "BASE": home / "encargos",
                 "ENTRADA_FLOTA": home / "entrada" / "instabox", "VER": st / "veredictos", "AUD": st / "auditor-pr",
                 "ATQ": st / "atacante-pr"}.items():
        monkeypatch.setattr(m, k, v)
    m.PRS, m.ARCHIVOS = [], {}
    m.REVISORES, m.AUDITORES, m.ATACANTES, m.VIVOS_PID, m.MERGES, m.PIDS = [], [], [], set(), [], {}
    m.ENCARGOS, m.A_JUAN, m.DISPAROS = [], [], []
    m.PID = [20000]

    def gh_json(*a, timeout=90):
        if a[:2] == ("pr", "list"):
            return m.PRS
        if a[:2] == ("pr", "view") and "closingIssuesReferences" in a:
            return {"closingIssuesReferences": []}
        if a[:2] == ("pr", "view") and "mergeCommit,mergedAt,state" in a:
            return {"mergeCommit": {"oid": f"m{int(a[2]):039x}"}, "state": "MERGED"}
        if a[:2] == ("run", "list"):
            return [{"conclusion": "success"}] if "--branch" in a else []
        raise AssertionError(f"gh inesperado: {a}")

    def pid():
        m.PID[0] += 1
        m.VIVOS_PID.add(m.PID[0])
        return m.PID[0]

    def lanzar_revisor(n):
        m.REVISORES.append(n)
        m.PIDS[(int(n), "rev")] = pid()
        return m.PIDS[(int(n), "rev")]

    def lanzar_auditor(n, oid):
        m.AUDITORES.append(n)
        m.PIDS[(int(n), "aud")] = pid()
        return m.PIDS[(int(n), "aud")]

    def lanzar_atacante(n, oid, revisor=False):
        clase = "revisor" if revisor else "ataque"
        m.ATACANTES.append((int(n), clase))
        m.PIDS[(int(n), clase)] = pid()
        return m.PIDS[(int(n), clase)]

    def mergear(n):
        m.MERGES.append(n)
        return 0, f"mergeado #{n}"

    def nuevo_encargo(titulo, texto, clave, extra):
        eid = f"1128-{len(m.ENCARGOS):06d}-x"
        m.ENCARGOS.append({"titulo": titulo, "texto": texto, "clave": clave, "extra": extra, "id": eid})
        d = m.BASE / eid
        d.mkdir(exist_ok=True)
        (d / "estado.json").write_text(json.dumps({"id": eid, "estado": "en_cola"}))
        return eid

    monkeypatch.setattr(m, "gh_json", gh_json)
    monkeypatch.setattr(m, "gh", lambda *a, **k: "f" * 40)
    monkeypatch.setattr(m, "archivos_pr", lambda n: m.ARCHIVOS.get(n, ["apps/conversations/back/app/X.php"]))
    monkeypatch.setattr(m, "nivel_riesgo", lambda n, oid: {"nivel": "bajo", "reglas": []})
    monkeypatch.setattr(m, "prompt_nova", lambda n, oid: {"motivo": None, "espera": False, "ok": False, "medida": None})
    monkeypatch.setattr(m, "es_produccion", lambda app, run_id: False)
    monkeypatch.setattr(m, "incluye", lambda sha, run_sha: False)
    monkeypatch.setattr(m, "lanzar_revisor", lanzar_revisor)
    monkeypatch.setattr(m, "lanzar_auditor", lanzar_auditor)
    monkeypatch.setattr(m, "lanzar_atacante", lanzar_atacante)
    monkeypatch.setattr(m, "_vivo", lambda p: p in m.VIVOS_PID)
    monkeypatch.setattr(m, "mergear", mergear)
    monkeypatch.setattr(m, "disparar", lambda app, wf, comps: m.DISPAROS.append((app, wf, list(comps))))
    monkeypatch.setattr(m, "deploy_en_curso", lambda wf: [])
    monkeypatch.setattr(m, "correr_prod_mono", lambda: None)
    monkeypatch.setattr(m, "avisar_juan_fondo", lambda t: m.A_JUAN.append(t))
    monkeypatch.setattr(m, "etiquetar_espera_juan", lambda n: None)
    monkeypatch.setattr(m, "nuevo_encargo", nuevo_encargo)
    monkeypatch.setattr(m, "lanzar", lambda sel, pj: None)
    monkeypatch.setattr(m, "juan_jid", lambda: JUAN)
    return m


def _escribir(d, nombre, datos):
    d.mkdir(parents=True, exist_ok=True)
    (d / nombre).write_text(json.dumps(datos))


def revisor(m, n, v="aprobado", hallazgos=()):
    _escribir(m.VER, f"pr-{n}-{f'{n:040x}'[:12]}.json", {"veredicto": v, "resumen": "r", "modelo": "gpt-5.6-sol", "hallazgos": list(hallazgos)})


def auditor(m, n, bloqueantes=(), avisos=()):
    _escribir(m.AUD, f"pr-{n}-{f'{n:040x}'[:12]}.json", {"veredicto": "bloquea" if bloqueantes else "ok",
                                                         "bloqueantes": list(bloqueantes), "avisos": list(avisos), "resumen": "a"})


def atacante(m, n, confirmados=(), no_confirmados=(), estado="hecho"):
    _escribir(m.ATQ, f"pr-{n}-{f'{n:040x}'[:12]}.json", {"estado": estado, "confirmados": list(confirmados),
                                                         "no_confirmados": list(no_confirmados), "resumen": "x"})


def prueba(m, n, aval, hallazgos=()):
    _escribir(m.ATQ, f"pr-{n}-{f'{n:040x}'[:12]}-revisor.json", {"estado": "hecho", "aval": aval, "hallazgos": list(hallazgos),
                                                                 "resumen": "p"})


def terminan(m, *cuales):
    """Terminan los procesos de fondo: todos, o solo los dados como (n, "rev"|"aud"|"ataque"|"revisor")."""
    if not cuales:
        m.VIVOS_PID.clear()
    for c in cuales:
        m.VIVOS_PID.discard(m.PIDS[c])


def rap(m):
    return json.loads(m.REG.read_text()).get("rapido") or {}


def fase(m, n):
    return (rap(m).get("prs") or {}).get(str(n), {}).get("fase")


def editar(m, n, **campos):
    r = json.loads(m.REG.read_text())
    r["rapido"]["prs"][str(n)].update(campos)
    m.REG.write_text(json.dumps(r))


CONF = {"titulo": "otro workspace lee contactos", "categoria": "permisos", "gravedad": "alta",
        "archivo": "apps/conversations/back/app/X.php", "linea": 12, "que": "GET /contacts/{id} de otro workspace da 200",
        "arreglo": "filtrar por workspace", "test_ruta": "apps/conversations/back/tests/Feature/Atacante/AtacanteXTest.php",
        "test_guardado": "/h/state/atacante-pr/pr-10/AtacanteXTest.php", "clase": "falla", "salida": "Failed asserting that 200 is 403"}


# ---------------------------------------------------------------- arranque: auditor primero, después revisor y atacante

def test_el_auditor_arranca_primero_y_revisor_y_atacante_cuando_termina(cr):
    cr.PRS = [_pr(10, ci="pendiente")]
    cr.una_vuelta()
    assert cr.AUDITORES == [10] and cr.REVISORES == [] and cr.ATACANTES == []
    auditor(cr, 10, avisos=[{"archivo": "a", "motivo": "m"}])
    terminan(cr)
    cr.una_vuelta()
    assert cr.REVISORES == [10] and cr.ATACANTES == [(10, "ataque")] and cr.AUDITORES == [10]


def test_si_el_auditor_tarda_el_revisor_no_lo_espera_mas_de_45_s(cr):
    cr.PRS = [_pr(10, ci="pendiente")]
    cr.una_vuelta()
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["10"]["aud"]["at"] -= cr.AUDITOR_ANTES_S + 1
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    assert cr.REVISORES == [10] and cr.ATACANTES == [(10, "ataque")]


def test_apagados_no_lanza_nada_y_sale_como_antes(cr):
    (cr.STATE / "auditor-off").touch()
    (cr.STATE / "atacante-off").touch()
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    assert cr.AUDITORES == [] and cr.ATACANTES == [] and cr.REVISORES == [10]
    revisor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == [10]


def test_sin_los_scripts_instalados_es_como_apagado(cr):
    (cr.PIPE / "auditar-pr.py").unlink()
    (cr.PIPE / "atacar-pr.py").unlink()
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    revisor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == [10] and cr.AUDITORES == [] and cr.ATACANTES == []


def test_un_pr_sin_codigo_que_se_despliega_no_se_ataca(cr):
    cr.ARCHIVOS = {10: ["apps/conversations/front/chat/src/locales/es.json", "apps/conversations/front/chat/src/x.css"]}
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    auditor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    revisor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    assert cr.ATACANTES == [] and cr.MERGES == [10]


def test_tope_de_atacantes_a_la_vez(cr):
    cr.PRS = [_pr(10, ci="pendiente"), _pr(11, ci="pendiente"), _pr(12, ci="pendiente")]
    cr.una_vuelta()
    for n in (10, 11, 12):
        auditor(cr, n)
    terminan(cr)
    cr.una_vuelta()
    assert cr.ATACANTES == [(10, "ataque"), (11, "ataque")] and cr.REVISORES == [10, 11, 12]
    cr.una_vuelta()
    assert len(cr.ATACANTES) == 2                                     # el tercero espera un lugar
    atacante(cr, 10)
    terminan(cr, (10, "ataque"))
    cr.una_vuelta()
    assert cr.ATACANTES[2:] == [(12, "ataque")]


# ---------------------------------------------------------------- el merge espera (con límite)

def _hasta_atacante(cr, n=10, ci="verde"):
    cr.PRS = [_pr(n, ci=ci)]
    cr.una_vuelta()
    auditor(cr, n)
    terminan(cr)
    cr.una_vuelta()                       # revisor y atacante corriendo
    revisor(cr, n)
    terminan(cr, (n, "rev"))                  # el revisor terminó; el atacante sigue
    assert cr.VIVOS_PID == {cr.PIDS[(n, "ataque")]}


def test_el_merge_espera_al_atacante_y_sale_si_no_confirma_nada(cr):
    _hasta_atacante(cr)
    cr.una_vuelta()
    assert cr.MERGES == [] and fase(cr, 10) == "esperando_atacante"
    atacante(cr, 10, no_confirmados=[{"archivo": "a", "titulo": "sospecha", "clase": "pasa"}])
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == [10] and cr.ENCARGOS == []


def test_atacante_confirma_antes_del_merge_vuelve_a_jerry_con_el_test(cr):
    _hasta_atacante(cr)
    atacante(cr, 10, confirmados=[CONF])
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == []
    (enc,) = cr.ENCARGOS
    assert enc["clave"].startswith("correccion-pr-10-") and "atacante" in enc["titulo"]
    assert CONF["test_guardado"] in enc["texto"] and CONF["test_ruta"] in enc["texto"]
    assert "Copia cada test del atacante" in enc["texto"] and "Failed asserting" in enc["texto"]
    assert rap(cr)["prs"]["10"]["rondas"] == 1


def test_auditor_que_bloquea_vuelve_a_jerry_con_sus_bloqueantes_y_avisos(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    auditor(cr, 10, bloqueantes=[{"archivo": "apps/x/tests/a.test.ts", "motivo": "agrega 1 salto de test (it.only)"}],
            avisos=[{"archivo": "apps/x/b.php", "motivo": "cambia el constructor de un job"}])
    terminan(cr)
    cr.una_vuelta()
    revisor(cr, 10)
    atacante(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == []
    (enc,) = cr.ENCARGOS
    assert "auditor" in enc["titulo"] and "it.only" in enc["texto"] and "constructor de un job" in enc["texto"]


def test_si_el_atacante_no_termina_a_tiempo_sale_y_lo_que_confirma_va_hacia_adelante(cr):
    _hasta_atacante(cr)
    editar(cr, 10, desde=int(time.time()) - cr.ATACANTE_ESPERA_S - 5)
    cr.una_vuelta()
    assert cr.MERGES == [10]
    assert rap(cr)["post"]["10"]["oid"] == f"{10:040x}" and rap(cr)["post"]["10"]["atq"]["pid"] == cr.PIDS[(10, "ataque")]
    cr.PRS = []                                                       # ya no está abierto
    cr.una_vuelta()
    assert cr.ENCARGOS == []                                          # sigue corriendo: nada todavía
    atacante(cr, 10, confirmados=[CONF])
    terminan(cr)
    cr.una_vuelta()
    (enc,) = cr.ENCARGOS
    assert enc["clave"] == f"adelante-pr-10-{f'{10:040x}'[:12]}" and "--prioridad" in enc["extra"]
    assert "ya salió a producción" in enc["texto"] and CONF["test_guardado"] in enc["texto"]
    assert "10" not in (rap(cr).get("post") or {}) and rap(cr)["adelante"]["10"]["encargo"] == enc["id"]


def test_ataque_de_despues_del_merge_sin_confirmados_se_olvida(cr):
    _hasta_atacante(cr)
    editar(cr, 10, desde=int(time.time()) - cr.ATACANTE_ESPERA_S - 5)
    cr.una_vuelta()
    cr.PRS = []
    atacante(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    assert cr.ENCARGOS == [] and not rap(cr).get("post")


def test_ci_rojo_espera_al_atacante_para_una_sola_ronda(cr):
    _hasta_atacante(cr, ci="rojo")
    cr.una_vuelta()
    assert cr.ENCARGOS == [] and fase(cr, 10) == "esperando_atacante"
    atacante(cr, 10, confirmados=[CONF])
    terminan(cr)
    cr.una_vuelta()
    (enc,) = cr.ENCARGOS
    assert "CI está en rojo" in enc["titulo"] and CONF["test_ruta"] in enc["texto"]


def test_la_correccion_del_atacante_cuenta_como_ronda_y_la_siguiente_va_a_juan(cr):
    _hasta_atacante(cr)
    atacante(cr, 10, confirmados=[CONF])
    terminan(cr)
    cr.una_vuelta()
    assert rap(cr)["prs"]["10"]["rondas"] == 1 and fase(cr, 10) == "corrigiendo"


def test_despues_de_una_correccion_el_atacante_no_frena_y_lo_que_confirma_va_hacia_adelante(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    editar(cr, 10, rondas=1)                  # este head ya viene de una corrección
    auditor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    assert (10, "ataque") in cr.ATACANTES     # el atacante corre igual
    revisor(cr, 10)
    terminan(cr, (10, "rev"))
    cr.una_vuelta()
    assert cr.MERGES == [10] and fase(cr, 10) is None   # sin esperarlo
    assert rap(cr)["post"]["10"]["atq"]["pid"] == cr.PIDS[(10, "ataque")]
    cr.PRS = []
    atacante(cr, 10, confirmados=[CONF])
    terminan(cr)
    cr.una_vuelta()
    (enc,) = cr.ENCARGOS
    assert enc["clave"].startswith("adelante-pr-10-")


def test_si_ya_confirmo_en_un_head_corregido_sale_igual_y_va_hacia_adelante(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    editar(cr, 10, rondas=1)
    auditor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    revisor(cr, 10)
    atacante(cr, 10, confirmados=[CONF])
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == [10] and cr.ENCARGOS == []
    cr.PRS = []
    cr.una_vuelta()
    (enc,) = cr.ENCARGOS
    assert enc["clave"].startswith("adelante-pr-10-") and CONF["test_guardado"] in enc["texto"]


# ---------------------------------------------------------------- la prueba de los hallazgos del revisor

H = [{"gravedad": "media", "archivo": "apps/conversations/back/app/X.php", "que": "podría faltar un índice", "arreglo": "índice"}]


def _cambios(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    auditor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    atacante(cr, 10)
    revisor(cr, 10, "cambios", H)
    terminan(cr)
    cr.una_vuelta()
    assert (10, "revisor") in cr.ATACANTES and fase(cr, 10) == "probando_revisor" and cr.ENCARGOS == []


def test_cambios_sin_nada_demostrable_no_cuesta_una_ronda(cr):
    _cambios(cr)
    prueba(cr, 10, True, [{"indice": 0, "gravedad": "media", "estado": "no_demostrado"}])
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == [10] and cr.ENCARGOS == []


def test_cambios_demostrados_van_a_correccion_con_lo_demostrado(cr):
    _cambios(cr)
    prueba(cr, 10, False, [{"indice": 0, "gravedad": "media", "archivo": "apps/conversations/back/app/X.php",
                            "que": "podría faltar un índice", "arreglo": "índice", "estado": "real",
                            "evidencia": "X.php:40 consulta messages sin límite"}])
    terminan(cr)
    cr.una_vuelta()
    assert cr.MERGES == []
    (enc,) = cr.ENCARGOS
    assert "Demostrados" in enc["texto"] and "X.php:40" in enc["texto"]


def test_si_la_prueba_no_llega_a_tiempo_va_la_correccion_de_siempre(cr):
    _cambios(cr)
    editar(cr, 10, cambios_at=int(time.time()) - cr.PRUEBA_ESPERA_S - 5)
    cr.una_vuelta()
    (enc,) = cr.ENCARGOS
    assert "revisor" in enc["titulo"] and "podría faltar un índice" in enc["texto"]


def test_bloqueo_del_revisor_no_se_pone_a_prueba(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    auditor(cr, 10)
    terminan(cr)
    cr.una_vuelta()
    atacante(cr, 10)
    revisor(cr, 10, "bloqueo", H)
    terminan(cr)
    cr.una_vuelta()
    assert (10, "revisor") not in cr.ATACANTES and len(cr.ENCARGOS) == 1


def test_motivo_no_atacar(cr):
    f = cr.motivo_no_atacar
    assert f(["apps/a/back/app/X.php"]) is None
    assert f(["apps/a/front/src/x.tsx", "apps/a/front/src/x.test.tsx"]) is None
    assert f(["apps/a/docs/x.md", "apps/a/back/tests/Feature/XTest.php", "apps/a/front/src/locales/es.json"])
    assert f(["apps/a/front/src/estilos.css", "apps/a/front/src/types.d.ts"])
