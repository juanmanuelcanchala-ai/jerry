"""28-nov: el aval del atacante en mergear-pr.sh. Un «cambios» del revisor cuenta como aprobado solo con el aval de ESE sha
(atacar-pr.py --revisor no pudo demostrar ningún hallazgo); nunca para «bloqueo» ni con state/atacante-off. gh es un doble.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_mergear_aval.py
(MERGEAR_PR=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SH = Path(os.environ.get("MERGEAR_PR") or next((x for x in (AQUI / "mergear-pr.sh", Path.home() / "pipeline" / "mergear-pr.sh")
                                               if x.exists()), AQUI / "mergear-pr.sh"))
SHA = "cd" * 20
GH = """#!/bin/sh
echo "$*" >> "$HOME/gh.log"
case "$*" in
  *"--json headRefOid"*) echo "%s" ;;
  *"--json files"*) echo "apps/conversations/back/app/X.php" ;;
  "pr merge"*) echo "mergeado" ;;
esac
exit 0
""" % SHA


@pytest.fixture
def casa(tmp_path):
    home = tmp_path / "home"
    (home / "pipeline" / "state" / "veredictos").mkdir(parents=True)
    (home / "pipeline" / "revisar-pr.py").write_text("print('revisor doble')\n")
    b = tmp_path / "bin"
    b.mkdir()
    (b / "gh").write_text(GH)
    (b / "gh").chmod(0o755)
    return home


def correr(home):
    env = {"HOME": str(home), "PATH": f"{home.parent / 'bin'}:/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    r = subprocess.run(["bash", str(SH), "21"], env=env, capture_output=True, text=True, timeout=60)
    merge = any(l.startswith("pr merge") for l in (home / "gh.log").read_text().splitlines())
    return r.returncode, r.stdout + r.stderr, merge


def veredicto(home, v, aval=None, sha=SHA):
    d = home / "pipeline" / "state" / "veredictos"
    (d / f"pr-21-{SHA[:12]}.json").write_text(json.dumps({"veredicto": v}))
    if aval is not None:
        (d / f"aval-pr-21-{SHA[:12]}.json").write_text(json.dumps({"aval": aval, "sha": sha, "veredicto_revisor": "cambios"}))


def test_cambios_con_aval_de_ese_sha_mergea(casa):
    veredicto(casa, "cambios", aval=True)
    rc, out, merge = correr(casa)
    assert rc == 0 and merge and "no pudo demostrar" in out


def test_cambios_sin_aval_no_mergea(casa):
    veredicto(casa, "cambios")
    rc, out, merge = correr(casa)
    assert rc == 3 and not merge


def test_aval_de_otro_sha_o_negativo_no_vale(casa):
    veredicto(casa, "cambios", aval=True, sha="ef" * 20)
    assert correr(casa)[0] == 3
    veredicto(casa, "cambios", aval=False)
    assert correr(casa)[0] == 3


def test_bloqueo_nunca_se_avala(casa):
    veredicto(casa, "bloqueo", aval=True)
    rc, _, merge = correr(casa)
    assert rc == 3 and not merge


def test_con_atacante_off_no_se_mira_el_aval(casa):
    veredicto(casa, "cambios", aval=True)
    (casa / "pipeline" / "state" / "atacante-off").touch()
    assert correr(casa)[0] == 3


def test_aprobado_sigue_como_siempre(casa):
    veredicto(casa, "aprobado")
    rc, _, merge = correr(casa)
    assert rc == 0 and merge
