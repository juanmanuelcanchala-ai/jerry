"""28-nov (Centinela, rollback automático): tras un rollback, main todavía trae el cambio que se sacó de producción, así que
la app queda frenada (state/rollback-frenos/<app>.json): el camino rápido no mergea sus PRs salvo los «permitidos» (el
arreglo o el revert) y la pasada con agente tampoco entra. Usa los dobles de test_camino_rapido.py.
    ~/pipeline/pruebas/correr.sh [<pasada-prs.py>] -- -q test_camino_rapido_freno.py
"""
import json

from test_camino_rapido import _pr, cr, fase, veredicto  # noqa: F401  (cr es el fixture)


def _freno(m, app, permitidos=()):
    d = m.STATE / "rollback-frenos"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{app}.json").write_text(json.dumps({"app": app, "deploy": 999, "sha_malo": "a" * 40,
                                               "permitidos": list(permitidos)}))


def test_app_frenada_solo_deja_salir_el_arreglo(cr):
    _freno(cr, "conversations", permitidos=[11])
    cr.PRS = [_pr(10), _pr(11)]
    cr.una_vuelta()
    veredicto(cr, 10)
    veredicto(cr, 11)
    cr.una_vuelta()
    assert cr.MERGES == [11]
    assert cr.DISPAROS == [("conversations", "conversations-deploy.yml", ["backend"])]
    assert fase(cr, 10) == "listo"          # sigue listo: sale cuando se levante el freno


def test_app_frenada_sin_permitidos_no_mergea_nada(cr):
    _freno(cr, "conversations")
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    cr.una_vuelta()
    assert cr.MERGES == [] and cr.DISPAROS == []


def test_al_levantar_el_freno_sale_lo_que_esperaba(cr):
    _freno(cr, "conversations")
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    assert cr.MERGES == []
    (cr.STATE / "rollback-frenos" / "conversations.json").unlink()
    cr.una_vuelta()
    assert cr.MERGES == [10]


def test_el_freno_de_una_app_no_frena_a_las_demas(cr):
    _freno(cr, "accounts")
    cr.PRS = [_pr(10), _pr(20, app="accounts")]
    cr.una_vuelta()
    veredicto(cr, 10)
    veredicto(cr, 20)
    cr.una_vuelta()
    assert cr.MERGES == [10]


def test_un_freno_ilegible_frena_igual(cr):
    d = cr.STATE / "rollback-frenos"
    d.mkdir(parents=True)
    (d / "conversations.json").write_text("{no es json")
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    assert cr.MERGES == []


def test_app_frenada_no_va_por_la_pasada_con_agente(cr):
    _freno(cr, "stats")
    cr.PRS = [_pr(40, app="stats")]
    cr.una_vuelta()
    assert cr.LANZADAS == []
