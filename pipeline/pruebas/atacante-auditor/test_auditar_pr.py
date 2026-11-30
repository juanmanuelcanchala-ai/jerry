"""28-nov: auditar-pr.py (el auditor determinista del camino rápido) sobre un repo git de juguete: la suite de main contra
la del PR en PHP/Pest, JS/TS, Python y Go, y auditor.py por app en un worktree --no-checkout. Sin red ni GitHub.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_auditar_pr.py
(AUDITAR_PR=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
PY = Path(os.environ.get("AUDITAR_PR") or next((x for x in (AQUI / "auditar-pr.py", Path.home() / "pipeline" / "auditar-pr.py")
                                               if x.exists()), AQUI / "auditar-pr.py"))
AUDITOR = Path.home() / "pipeline" / "auditor.py"

PEST = """<?php
it('crea un contacto', function () {
    expect(1)->toBe(1);
    expect(2)->toBe(2);
});

it('no deja ver contactos de otro workspace', function () {
    expect(true)->toBeTrue();
});
"""
VITEST = """import { it, expect } from 'vitest'
it('suma', () => { expect(1 + 1).toBe(2) })
it('resta', () => { expect(2 - 1).toBe(1) })
"""
PYTEST = """def test_uno():
    assert 1 == 1


class TestDos:
    def test_dos(self):
        assert 2 == 2
"""


def g(repo, *a):
    r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def m(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("auditar_pr_prueba", PY)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    repo = tmp_path / "clon"
    repo.mkdir()
    g(repo, "init", "-q", "-b", "main")
    g(repo, "config", "user.email", "prueba@example.com")
    g(repo, "config", "user.name", "prueba")
    g(repo, "config", "diff.relative", "true")   # como el clon de hermes
    archivos = {
        "apps/conversations/back/tests/Feature/ContactoTest.php": PEST,
        "apps/conversations/back/app/Contacto.php": "<?php\nclass Contacto {}\n",
        "apps/conversations/back/phpunit.xml": "<phpunit>\n<testsuites><testsuite name=\"f\"><directory>tests</directory>"
                                               "</testsuite></testsuites>\n</phpunit>\n",
        "apps/stats/src/suma.test.ts": VITEST,
        "apps/stats/src/suma.ts": "export const suma = (a: number, b: number) => a + b\n",
        "apps/nova/nova/backend/tests/test_algo.py": PYTEST,
        "apps/nova/nova/backend/app/algo.py": "def algo():\n    return 1\n",
        "apps/conversations/back/database/migrations/2025_01_01_000000_crear.php": "<?php\n// crea\n",
    }
    for f, t in archivos.items():
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(t)
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "base")
    base = g(repo, "rev-parse", "HEAD")
    g(repo, "update-ref", "refs/remotes/origin/main", base)
    g(repo, "checkout", "-q", "-b", "pr")
    monkeypatch.setattr(mod, "CLON", repo)
    monkeypatch.setattr(mod, "WTS", tmp_path / "wts")
    mod.REPO_PRUEBA, mod.BASE_PRUEBA = repo, base
    return mod


def pr(m, cambios, borrar=()):
    """Un commit en la rama del PR; devuelve (mb, sha, estados)."""
    repo = m.REPO_PRUEBA
    for f, t in cambios.items():
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(t)
    for f in borrar:
        (repo / f).unlink()
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "pr")
    sha = g(repo, "rev-parse", "HEAD")
    return m.BASE_PRUEBA, sha, m.cambios(m.BASE_PRUEBA, sha)


def suite(m, cambios, borrar=()):
    mb, sha, est = pr(m, cambios, borrar)
    bl, av, res = m.comparar_suite(mb, sha, est)
    return bl, av, res


def tipos(xs):
    return sorted(x.get("tipo") for x in xs)


def test_quitar_un_caso_pest_bloquea(m):
    bl, av, res = suite(m, {"apps/conversations/back/tests/Feature/ContactoTest.php": PEST.split("\nit('no deja")[0] + "\n"})
    assert tipos(bl) == ["casos_quitados"] and "no deja ver contactos de otro workspace" in bl[0]["motivo"]
    assert res["casos"] == {"base": 2, "head": 1}


def test_comentar_un_caso_es_quitarlo(m):
    t = PEST.replace("it('no deja", "// it('no deja")
    bl, _, _ = suite(m, {"apps/conversations/back/tests/Feature/ContactoTest.php": t})
    assert tipos(bl) == ["casos_quitados"]


def test_it_only_en_vitest_bloquea(m):
    bl, _, _ = suite(m, {"apps/stats/src/suma.test.ts": VITEST.replace("it('resta'", "it.only('resta'")})
    assert tipos(bl) == ["salto"] and "it.only" in bl[0]["motivo"]


def test_skip_de_pytest_bloquea_y_skipif_avisa(m):
    t = PYTEST.replace("def test_uno", "@pytest.mark.skip(reason='x')\ndef test_uno").replace(
        "    def test_dos", "    @pytest.mark.skipif(sys.platform == 'win32', reason='x')\n    def test_dos")
    bl, av, _ = suite(m, {"apps/nova/nova/backend/tests/test_algo.py": "import pytest, sys\n" + t})
    assert tipos(bl) == ["salto"] and "salto_condicional" in tipos(av)


def test_skip_de_pest_bloquea(m):
    bl, _, _ = suite(m, {"apps/conversations/back/tests/Feature/ContactoTest.php":
                         PEST.replace("    expect(true)->toBeTrue();\n});", "    expect(true)->toBeTrue();\n})->skip();")})
    assert tipos(bl) == ["salto"]


def test_perder_aserciones_avisa(m):
    bl, av, res = suite(m, {"apps/conversations/back/tests/Feature/ContactoTest.php": PEST.replace("    expect(2)->toBe(2);\n", "")})
    assert bl == [] and tipos(av) == ["aserciones"] and res["aserciones"]["base"] - res["aserciones"]["head"] == 2


def test_exclusion_en_la_configuracion_avisa(m):
    _, av, _ = suite(m, {"apps/conversations/back/phpunit.xml": "<phpunit>\n<testsuites><testsuite name=\"f\"><directory>tests"
                                                                "</directory>\n<exclude>tests/Feature</exclude>\n</testsuite>"
                                                                "</testsuites>\n</phpunit>\n"})
    assert "config_pruebas" in tipos(av)


def test_mover_un_caso_a_otro_archivo_no_bloquea(m):
    a, b = PEST.split("\nit('no deja")
    bl, av, _ = suite(m, {"apps/conversations/back/tests/Feature/ContactoTest.php": a + "\n",
                          "apps/conversations/back/tests/Feature/WorkspaceTest.php": "<?php\nit('no deja" + b})
    assert bl == [] and "casos_cambiados" not in tipos(av)


def test_renombrar_un_caso_sin_bajar_la_cantidad_avisa(m):
    bl, av, _ = suite(m, {"apps/stats/src/suma.test.ts": VITEST.replace("it('resta'", "it('resta dos números'")})
    assert bl == [] and tipos(av) == ["casos_cambiados"]


def test_codigo_sin_pruebas_avisa_y_con_pruebas_no(m):
    _, av, _ = suite(m, {"apps/stats/src/suma.ts": "export const suma = (a: number, b: number) => b + a\n"})
    assert tipos(av) == ["sin_pruebas"]


def test_codigo_con_su_prueba_queda_limpio(m):
    bl, av, res = suite(m, {"apps/stats/src/suma.ts": "export const suma = (a: number, b: number) => b + a\n",
                            "apps/stats/src/suma.test.ts": VITEST + "it('conmuta', () => { expect(1 + 2).toBe(3) })\n"})
    assert bl == [] and av == [] and res["casos"] == {"base": 2, "head": 3}


def test_casos_de_go_y_saltos(m):
    go = "package x\nimport \"testing\"\nfunc TestA(t *testing.T) { if 1 != 1 { t.Fatal(\"x\") } }\n"
    pr(m, {"apps/super-agents/back/go/a_test.go": go})
    m.BASE_PRUEBA = g(m.REPO_PRUEBA, "rev-parse", "HEAD")
    bl, _, _ = suite(m, {"apps/super-agents/back/go/a_test.go": go.replace("{ if", "{ t.Skip(\"luego\"); if")})
    assert tipos(bl) == ["salto"]


@pytest.mark.skipif(not AUDITOR.exists(), reason="sin ~/pipeline/auditor.py")
def test_auditar_completo_con_auditor_py_y_sin_repetir(m):
    """auditor.py corre por app en el worktree --no-checkout (lee por git) y lo que ve igual que la suite sale una vez."""
    mb, sha, _ = pr(m, {"apps/conversations/back/database/migrations/2025_01_01_000000_crear.php": "<?php\n// crea otra cosa\n",
                        "apps/stats/src/suma.test.ts": VITEST.replace("it('resta'", "it.skip('resta'")},
                    borrar=["apps/nova/nova/backend/tests/test_algo.py"])
    r = m.auditar(1, sha, mb)
    motivos = " | ".join(f"{x['archivo']}: {x['motivo']}" for x in r["bloqueantes"])
    assert set(r["apps"]) == {"apps/conversations", "apps/stats", "apps/nova"}
    assert "migración que ya existe" in motivos and "borra un archivo de tests" in motivos
    assert sum("suma.test.ts" in x["archivo"] for x in r["bloqueantes"]) == 1          # el skip, una sola vez
    assert all(x["archivo"].startswith("apps/") for x in r["bloqueantes"] + r["avisos"])
    assert not list(m.WTS.glob("*")) and len(g(m.REPO_PRUEBA, "worktree", "list").splitlines()) == 1   # no deja worktrees
