"""28-nov: atacar-pr.py (el atacante del camino rápido). Sin red ni modelo: GitHub, git, el worktree, el modelo (claude-tarea)
y los corredores de tests son dobles; la caja (unshare) se prueba de verdad si la máquina la deja armar.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_atacar_pr.py
(ATACAR_PR=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
PY = Path(os.environ.get("ATACAR_PR") or next((x for x in (AQUI / "atacar-pr.py", Path.home() / "pipeline" / "atacar-pr.py")
                                               if x.exists()), AQUI / "atacar-pr.py"))
SHA = "ab" * 20
APP = "apps/conversations"
CODIGO = f"{APP}/back/app/Http/Controllers/ContactoController.php"


@pytest.fixture
def m(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("atacar_pr_prueba", PY)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    st = tmp_path / "state"
    for k, v in {"ST": st, "OUT": st / "atacante-pr", "VER": st / "veredictos", "AUD": st / "auditor-pr"}.items():
        monkeypatch.setattr(mod, k, v)
    return mod


# ---------------------------------------------------------------- clasificar

@pytest.mark.parametrize("leng,rc,salida,clase", [
    ("php", 0, "Tests: 1 passed", "pasa"),
    ("php", 1, "FAILED Tests\\Feature\\Atacante\\AtacanteXTest\nFailed asserting that 200 is identical to 403.", "falla"),
    ("php", 1, "Expected response status code [403] but received 200.", "falla"),
    ("php", 255, "PHP Parse error: syntax error, unexpected token \"}\" in tests/Feature/Atacante/AtacanteXTest.php", "error_test"),
    ("php", 1, "Error: Class \"App\\Models\\Nada\" not found", "error_test"),
    ("php", 1, "SQLSTATE[HY000] [2002] Connection refused", "entorno"),
    ("php", 1, "Failed asserting that false is true.\nSQLSTATE[HY000] [1049] Unknown database 'x_testing'", "entorno"),
    ("py", 1, "E       assert 200 == 403\nFAILED tests/test_atacante_x.py::test_x - AssertionError", "falla"),
    ("py", 2, "ERROR collecting tests/test_atacante_x.py\nModuleNotFoundError: No module named 'nada'", "error_test"),
    ("py", 5, "collected 0 items\nno tests ran in 0.01s", "error_test"),
    ("js", 1, "AssertionError: expected 200 to be 403 // Object.is equality", "falla"),
    ("js", 1, "Error: Failed to resolve import \"./nada\" from \"src/X.atacante.test.tsx\"", "error_test"),
    ("js", 124, "[atacante] entorno: se cortó a los 600 s", "entorno"),
    ("js", 1, "algo raro pasó", "indeterminado"),
])
def test_clasificar(m, leng, rc, salida, clase):
    assert m.clasificar(leng, rc, salida) == clase


# ---------------------------------------------------------------- qué se ataca y dónde van los tests

def test_atacable(m):
    assert m.atacable([CODIGO, f"{APP}/back/tests/Feature/XTest.php"]) is None
    assert m.atacable([f"{APP}/front/chat/src/hooks/useX.ts"]) is None
    assert m.atacable([f"{APP}/back/tests/Feature/XTest.php", f"{APP}/docs/x.md", f"{APP}/front/chat/src/locales/es.json"])
    assert m.atacable([f"{APP}/front/chat/src/x.css", f"{APP}/front/chat/src/types.d.ts", "apps/nova/README.md"])


def test_ruta_valida(m, tmp_path):
    wt = tmp_path / "wt"
    (wt / APP / "back" / "tests" / "Feature").mkdir(parents=True)
    (wt / APP / "back" / "tests" / "Feature" / "AtacanteYaTest.php").write_text("<?php")
    ok = f"{APP}/back/tests/Feature/Atacante/AtacanteContactoTest.php"
    assert m.ruta_valida(wt, APP, ok, set()) == (ok, "")
    assert m.ruta_valida(wt, APP, "/" + ok, set())[0] == ok
    assert m.ruta_valida(wt, APP, ok, {ok})[0] is None                                     # dos hallazgos, un archivo
    assert m.ruta_valida(wt, APP, f"{APP}/back/tests/Feature/AtacanteYaTest.php", set())[0] is None   # no pisa tests
    assert m.ruta_valida(wt, APP, f"{APP}/back/tests/Feature/ContactoTest.php", set())[0] is None     # sin «atacante»
    assert m.ruta_valida(wt, APP, f"{APP}/back/app/AtacanteX.php", set())[0] is None                 # no es un test
    assert m.ruta_valida(wt, APP, f"apps/accounts/back/tests/AtacanteXTest.php", set())[0] is None   # otra app
    assert m.ruta_valida(wt, APP, f"{APP}/back/tests/../../../../etc/AtacanteXTest.php", set())[0] is None


# ---------------------------------------------------------------- el aval de los hallazgos del revisor

def _h(grav, que, arreglo="arreglar"):
    return {"gravedad": grav, "archivo": CODIGO, "que": que, "arreglo": arreglo}


def test_aval_cuando_nada_se_pudo_demostrar(m):
    hs = [_h("media", "podría faltar un índice"), _h("baja", "nombre poco claro")]
    aval, est = m.decidir_aval(hs, [{"indice": 0, "estado": "no_demostrado", "evidencia": "la consulta ya filtra por id"}])
    assert aval and [e["estado"] for e in est] == ["no_demostrado"]          # lo bajo ni se mira


def test_sin_aval_si_un_test_lo_demuestra_o_se_ve_en_el_codigo(m):
    hs = [_h("media", "no valida el límite"), _h("alta", "rompe el envío")]
    aval, est = m.decidir_aval(hs, [{"indice": 0, "estado": "real", "clase": "falla"},
                                    {"indice": 1, "estado": "real", "clase": None, "evidencia": "X.php:40"}])
    assert not aval and [e["estado"] for e in est] == ["confirmado", "real"]


def test_real_cuyo_test_pasa_no_se_sostiene(m):
    aval, est = m.decidir_aval([_h("media", "no valida el límite")], [{"indice": 0, "estado": "real", "clase": "pasa"}])
    assert aval and est[0]["estado"] == "no_demostrado"


def test_sin_respuesta_no_da_aval(m):
    aval, est = m.decidir_aval([_h("media", "a"), _h("media", "b")], [{"indice": 0, "estado": "refutado"}])
    assert not aval and [e["estado"] for e in est] == ["refutado", "sin_respuesta"]


def test_seguridad_alta_sin_refutar_bloquea_aunque_no_haya_test(m):
    hs = [_h("alta", "un usuario de otro workspace puede leer los contactos")]
    assert not m.decidir_aval(hs, [{"indice": 0, "estado": "no_demostrado"}])[0]
    assert m.decidir_aval(hs, [{"indice": 0, "estado": "refutado", "evidencia": "la policy filtra por workspace_id"}])[0]
    assert not m.decidir_aval([_h("alta", "x")], [{"indice": 0, "estado": "no_demostrado", "seguridad": True}])[0]


# ---------------------------------------------------------------- probar_tests: un archivo por hallazgo y un reintento

def test_probar_tests_corre_cada_uno_reintenta_los_rotos_y_no_deja_nada_en_el_worktree(m, tmp_path, monkeypatch):
    wt, carpeta, guardar = tmp_path / "wt", tmp_path / "carpeta", tmp_path / "guardar"
    (wt / APP / "back" / "tests").mkdir(parents=True)
    carpeta.mkdir()
    corridas, llamadas = [], []

    def correr_prueba(w, ruta):
        codigo = (Path(w) / ruta).read_text()
        corridas.append((ruta, codigo))
        clase = "error_test" if "ROTO" in codigo else "falla" if "FALLA" in codigo else "pasa"
        return {"clase": clase, "rc": 0 if clase == "pasa" else 1, "salida": f"salida de {codigo}", "corredor": "pest", "seg": 1.0}

    def llamar_modelo(c, salida, minutos):
        llamadas.append((salida, (Path(c) / "TAREA.md").read_text()))
        (Path(c) / salida).write_text(json.dumps({"tests": [{"id": "t1", "test_codigo": "FALLA arreglado"}]}))
        return json.loads((Path(c) / salida).read_text()), "gpt-5.6-sol", ""

    monkeypatch.setattr(m, "correr_prueba", correr_prueba)
    monkeypatch.setattr(m, "llamar_modelo", llamar_modelo)
    r = lambda nombre: f"{APP}/back/tests/Feature/Atacante/{nombre}"
    items = [{"test_ruta": r("AtacanteATest.php"), "test_codigo": "FALLA a"},
             {"test_ruta": r("AtacanteBTest.php"), "test_codigo": "ROTO b", "que": "b"},
             {"test_ruta": r("AtacanteCTest.php"), "test_codigo": "pasa c"},
             {"test_ruta": r("AtacanteATest.php"), "test_codigo": "FALLA repetido"},
             {"test_ruta": r("CTest.php"), "test_codigo": "FALLA sin nombre"},
             {"test_ruta": r("AtacanteDTest.php"), "test_codigo": ""}]
    m.probar_tests(wt, APP, items, carpeta, guardar)
    assert [h["clase"] for h in items] == ["falla", "falla", "pasa", "ruta_invalida", "ruta_invalida", "sin_test"]
    assert items[1]["intentos"] == 2 and items[0]["intentos"] == 1
    assert len(llamadas) == 1 and llamadas[0][0] == "ARREGLOS.json" and "ROTO b" in llamadas[0][1]   # una sola sesión
    assert len(corridas) == 4
    assert Path(items[1]["test_guardado"]).read_text() == "FALLA arreglado"
    assert not list((wt / APP / "back" / "tests").rglob("*.php"))                                    # el worktree queda limpio


# ---------------------------------------------------------------- de punta a punta (con dobles)

DIFF = f"""diff --git a/{CODIGO} b/{CODIGO}
--- a/{CODIGO}
+++ b/{CODIGO}
@@ -1 +1 @@
-<?php // viejo
+<?php // nuevo
"""


@pytest.fixture
def e2e(m, tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    (wt / APP / "back" / "tests").mkdir(parents=True)
    m.QUITADOS, m.MODELO, m.PRS, m.SPEC = [], {}, {}, {}

    def gh_json(*a, timeout=120):
        if a[:2] == ("pr", "view"):
            return m.PRS[int(a[2])]
        raise AssertionError(f"gh inesperado: {a}")

    def git(*a, cwd=None, timeout=300, check=True):
        if a[0] == "merge-base":
            return "mb" * 20 + "\n"
        if "diff" in a:
            return DIFF
        raise AssertionError(f"git inesperado: {a}")

    def llamar_modelo(c, salida, minutos):
        tarea = (Path(c) / "TAREA.md").read_text()
        assert (Path(c) / "PR.md").exists() and (Path(c) / "DIFF.patch").read_text() == DIFF
        m.MODELO.setdefault("tareas", []).append((salida, tarea))
        d = m.MODELO.get(salida)
        if d is None:
            return None, None, "sin cupo"
        return d, "gpt-5.6-sol", ""

    def correr_prueba(w, ruta):
        codigo = (Path(w) / ruta).read_text()
        clase = "falla" if "FALLA" in codigo else "pasa"
        return {"clase": clase, "rc": 1, "salida": "Failed asserting that 200 is identical to 403.", "corredor": "pest", "seg": 2.0}

    monkeypatch.setattr(m, "gh_json", gh_json)
    monkeypatch.setattr(m, "git", git)
    monkeypatch.setattr(m, "traer", lambda n, sha: None)
    monkeypatch.setattr(m, "crear_wt", lambda nombre, sha, app_dir: wt)
    monkeypatch.setattr(m, "quitar_wt", lambda d: m.QUITADOS.append(d))
    monkeypatch.setattr(m, "llamar_modelo", llamar_modelo)
    monkeypatch.setattr(m, "correr_prueba", correr_prueba)
    monkeypatch.setattr(m, "spec_de", lambda n: m.SPEC.get(n, ""))
    return m


def _pr(n, archivos=(CODIGO,)):
    return {"number": n, "title": f"PR {n}", "body": "", "headRefOid": SHA, "headRefName": f"hermes/conversations-{n}",
            "url": f"https://github.com/x/pull/{n}", "labels": [], "closingIssuesReferences": [],
            "files": [{"path": f, "additions": 1, "deletions": 1} for f in archivos]}


def _hallazgo(titulo, archivo, codigo, ruta):
    return {"titulo": titulo, "categoria": "permisos", "gravedad": "alta", "archivo": archivo, "linea": 10, "que": titulo,
            "arreglo": "filtrar por workspace", "test_ruta": f"{APP}/back/tests/Feature/Atacante/{ruta}", "test_codigo": codigo}


def test_ataque_confirma_solo_lo_que_falla_y_esta_en_el_diff(e2e):
    m = e2e
    m.PRS[5] = _pr(5)
    m.SPEC[5] = "## Spec de Jerry\n- **CA1** solo ve sus contactos"
    (m.AUD).mkdir(parents=True)
    (m.AUD / f"pr-5-{SHA[:12]}.json").write_text(json.dumps({"resumen": "ok", "bloqueantes": [],
                                                             "avisos": [{"archivo": CODIGO, "motivo": "sin pruebas"}]}))
    m.MODELO["HALLAZGOS.json"] = {"revisado": [CODIGO], "no_revisado": [], "hallazgos": [
        _hallazgo("otro workspace lee contactos", CODIGO, "FALLA 1", "AtacanteUnoTest.php"),
        _hallazgo("algo fuera del PR", f"{APP}/back/app/Otro.php", "FALLA 2", "AtacanteDosTest.php"),
        _hallazgo("sospecha que no se sostiene", CODIGO, "pasa 3", "AtacanteTresTest.php")]}
    assert m.principal(5, False, False, False, False) == 1
    d = json.loads((m.OUT / f"pr-5-{SHA[:12]}.json").read_text())
    assert d["estado"] == "hecho" and [h["titulo"] for h in d["confirmados"]] == ["otro workspace lee contactos"]
    assert sorted(h["titulo"] for h in d["no_confirmados"]) == ["algo fuera del PR", "sospecha que no se sostiene"]
    assert all("test_codigo" not in h for h in d["confirmados"] + d["no_confirmados"])
    assert Path(d["confirmados"][0]["test_guardado"]).read_text() == "FALLA 1"
    (_, tarea), = m.MODELO["tareas"]
    assert "AUDITOR.md" in tarea and "SPEC.md" in tarea and m.QUITADOS                                     # leyó al auditor; quitó el worktree
    # ya hecho para ese head: no se vuelve a gastar el modelo
    assert m.principal(5, False, False, False, False) == 1 and len(m.MODELO["tareas"]) == 1


def test_spec_de_quita_las_issues_sin_spec(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "PIPE", tmp_path)
    (tmp_path / "spec_doble.py").write_text("x")
    salida = {"t": "# Issue #1546: sin spec doble\n"}
    monkeypatch.setattr(m, "sh", lambda cmd, timeout=600: (0, salida["t"]))
    assert m.spec_de(1549) == ""
    salida["t"] = "# Issue #1: sin spec doble\n## Spec de Jerry: doble\n- **CA1** algo\n"
    assert m.spec_de(1549) == "## Spec de Jerry: doble\n- **CA1** algo"


def test_una_falla_baja_demostrada_no_frena(e2e):
    m = e2e
    m.PRS[14] = _pr(14)
    baja = _hallazgo("atajo con el modificador equivocado", CODIGO, "FALLA baja", "AtacanteBajaTest.php")
    baja["gravedad"] = "baja"
    m.MODELO["HALLAZGOS.json"] = {"hallazgos": [baja]}
    assert m.principal(14, False, False, False, False) == 0
    d = json.loads((m.OUT / f"pr-14-{SHA[:12]}.json").read_text())
    assert d["confirmados"] == [] and d["no_confirmados"][0]["menor"] is True and "1 menor" in d["resumen"]


def test_sin_codigo_que_se_despliega_se_omite_sin_modelo(e2e):
    m = e2e
    m.PRS[6] = _pr(6, [f"{APP}/back/tests/Feature/XTest.php", f"{APP}/docs/notas.md"])
    assert m.principal(6, False, False, False, False) == 0
    d = json.loads((m.OUT / f"pr-6-{SHA[:12]}.json").read_text())
    assert d["estado"] == "omitido" and not m.MODELO.get("tareas")


def test_modelo_sin_respuesta_deja_error_y_no_frena(e2e):
    m = e2e
    m.PRS[7] = _pr(7)
    assert m.principal(7, False, False, False, False) == 2
    d = json.loads((m.OUT / f"pr-7-{SHA[:12]}.json").read_text())
    assert d["estado"] == "error" and d["confirmados"] == []


def test_seco_no_toca_los_veredictos_de_verdad(e2e):
    m = e2e
    m.PRS[8] = _pr(8)
    m.MODELO["HALLAZGOS.json"] = {"hallazgos": []}
    assert m.principal(8, False, False, True, False) == 0
    assert (m.OUT / "seco" / f"pr-8-{SHA[:12]}.json").exists() and not (m.OUT / f"pr-8-{SHA[:12]}.json").exists()


def _revisor(m, n, hallazgos, veredicto="cambios"):
    m.VER.mkdir(parents=True, exist_ok=True)
    (m.VER / f"pr-{n}-{SHA[:12]}.json").write_text(json.dumps({"veredicto": veredicto, "modelo": "gpt-5.6-sol", "resumen": "r",
                                                                "hallazgos": hallazgos}))


def test_revisor_sin_nada_demostrable_deja_el_aval_de_ese_sha(e2e):
    m = e2e
    m.PRS[9] = _pr(9)
    _revisor(m, 9, [_h("media", "podría faltar un índice"), _h("media", "manejo de errores flojo")])
    m.MODELO["PRUEBA.json"] = {"hallazgos": [
        {"indice": 0, "estado": "no_demostrado", "evidencia": "la tabla ya tiene índice en esa columna"},
        {"indice": 1, "estado": "refutado", "evidencia": "el try/catch de X.php:30 lo maneja",
         "test_ruta": f"{APP}/back/tests/Feature/Atacante/AtacanteNoTest.php", "test_codigo": "FALLA no debe correr"}]}
    assert m.principal(9, True, False, False, False) == 0
    aval = json.loads((m.VER / f"aval-pr-9-{SHA[:12]}.json").read_text())
    assert aval["aval"] is True and aval["sha"] == SHA and aval["veredicto_revisor"] == "cambios"
    d = json.loads((m.OUT / f"pr-9-{SHA[:12]}-revisor.json").read_text())
    assert [h["estado"] for h in d["hallazgos"]] == ["no_demostrado", "refutado"]
    assert d["hallazgos"][1]["clase"] == "sin_test"                    # solo se corren los tests de lo que dice «real»


def test_revisor_con_un_hallazgo_demostrado_no_da_aval(e2e):
    m = e2e
    m.PRS[11] = _pr(11)
    _revisor(m, 11, [_h("media", "no valida el límite de 100")])
    m.MODELO["PRUEBA.json"] = {"hallazgos": [{"indice": 0, "estado": "real", "evidencia": "X.php:12",
                                              "test_ruta": f"{APP}/back/tests/Feature/Atacante/AtacanteLimiteTest.php",
                                              "test_codigo": "FALLA límite"}]}
    assert m.principal(11, True, False, False, False) == 1
    assert not (m.VER / f"aval-pr-11-{SHA[:12]}.json").exists()
    d = json.loads((m.OUT / f"pr-11-{SHA[:12]}-revisor.json").read_text())
    assert d["hallazgos"][0]["estado"] == "confirmado" and Path(d["hallazgos"][0]["test_guardado"]).exists()


def test_revisor_en_seco_no_deja_aval(e2e):
    m = e2e
    m.PRS[12] = _pr(12)
    _revisor(m, 12, [_h("media", "a")])
    m.MODELO["PRUEBA.json"] = {"hallazgos": [{"indice": 0, "estado": "no_demostrado"}]}
    assert m.principal(12, True, False, True, False) == 0
    assert not (m.VER / f"aval-pr-12-{SHA[:12]}.json").exists()


def test_revisor_que_aprobo_no_se_pone_a_prueba(e2e):
    m = e2e
    m.PRS[13] = _pr(13)
    _revisor(m, 13, [], "aprobado")
    assert m.principal(13, True, False, False, False) == 2 and not m.MODELO.get("tareas")


# ---------------------------------------------------------------- la caja de verdad (si se puede armar)

def _caja_posible():
    return shutil.which("unshare") and subprocess.run(["unshare", "-rmn", "true"], capture_output=True).returncode == 0


@pytest.mark.skipif(not _caja_posible(), reason="sin espacios de nombres de usuario")
def test_la_caja_no_ve_el_home_ni_tiene_red(m):
    d = Path.home() / ".cache" / f"atacante-caja-prueba-{os.getpid()}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        (d / "hola.txt").write_text("hola caja")
        rc, out = m.en_caja(["sh", "-c", "cat hola.txt; echo; ls -A \"$HOME\"; ls \"$HOME/pipeline\" 2>&1; ls /tmp | wc -l; "
                             "python3 -c 'import socket; socket.create_connection((\"1.1.1.1\", 53), 3)' 2>&1 | tail -1"],
                            d, [d], timeout=60)
        assert rc != 96, out
        assert "hola caja" in out
        assert "No such file" in out                                   # ~/pipeline no existe adentro
        assert "OSError" in out or "unreachable" in out.lower()          # sin red
    finally:
        shutil.rmtree(d, ignore_errors=True)
