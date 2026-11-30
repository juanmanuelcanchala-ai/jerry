"""29-nov (Juan, decisión 1: «Segundo revisor»): en mergear-pr.sh, un «cambios» del revisor cuenta como aprobado si el segundo
revisor (revisar-pr.py --segundo) aprobó ESE sha sin dejar nada para Juan. Nunca para «bloqueo» ni con state/segundo-revisor-off.
Usa los dobles de test_mergear_aval.py (gh falso).

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/atacante-auditor/test_mergear_segundo.py
"""
import json

from test_mergear_aval import SHA, casa, correr, veredicto  # noqa: F401  (casa es el fixture)


def segundo(home, v="aprobado", sha=SHA, solo_juan=None, revisor="cambios"):
    d = home / "pipeline" / "state" / "veredictos"
    (d / f"segundo-pr-21-{SHA[:12]}.json").write_text(json.dumps({"veredicto": v, "sha": sha, "solo_juan": solo_juan,
                                                                  "veredicto_revisor": revisor}))


def test_cambios_con_el_segundo_revisor_que_aprueba_ese_sha_mergea(casa):
    veredicto(casa, "cambios")
    segundo(casa)
    rc, out, merge = correr(casa)
    assert rc == 0 and merge and "segundo revisor" in out


def test_el_segundo_que_deja_algo_para_juan_no_vale(casa):
    veredicto(casa, "cambios")
    segundo(casa, solo_juan="necesita una migración")
    rc, _, merge = correr(casa)
    assert rc == 3 and not merge


def test_el_segundo_de_otro_sha_o_que_no_aprueba_no_vale(casa):
    veredicto(casa, "cambios")
    segundo(casa, sha="ef" * 20)
    assert correr(casa)[0] == 3
    segundo(casa, v="cambios")
    assert correr(casa)[0] == 3


def test_bloqueo_no_lo_destraba_el_segundo(casa):
    veredicto(casa, "bloqueo")
    segundo(casa, revisor="bloqueo")
    rc, _, merge = correr(casa)
    assert rc == 3 and not merge


def test_con_segundo_revisor_off_no_se_mira(casa):
    veredicto(casa, "cambios")
    segundo(casa)
    (casa / "pipeline" / "state" / "segundo-revisor-off").touch()
    assert correr(casa)[0] == 3
