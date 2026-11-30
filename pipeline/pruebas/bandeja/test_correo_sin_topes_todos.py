"""27-nov (Juan: «quítale el tope a Laura también; en realidad, quítale el tope a todos mejor»): por correo nadie tiene
topes de pedidos (TOPE_DIA, TOPE_DIA_JUAN, TOPE_DIA_TOTAL ni TOPE_DIA_SIN_FICHA). Vuelven con state/correo-sin-topes-off
(las pruebas de los topes de antes, en test_correo_equipo, test_correo_hallazgos y test_sin_topes, usan ese interruptor)."""
import time

from test_correo_equipo import cj, correo, F_DIR, J_DIR, A_DIR, FRANCISCO, _dia  # noqa: F401 (cj es un fixture)
from test_dm_bandeja import e, ANA, JUAN  # noqa: F401 (fixture)


def _hoy():
    return time.strftime("%Y-%m-%d", time.gmtime())


def test_pasado_el_tope_del_dia_igual_se_lanza_y_no_va_a_juan(cj):
    _dia(cj, cj.mod.TOPE_DIA)
    cj.buzon.correos[10002] = correo(texto="¿me haces otro informe?")
    cj.buzon.correos[10003] = correo(texto="¿y otro más?", msgid="<dos@mail.gmail.com>")
    cj.correr()
    assert len(cj.encargos()) == 2 and len(cj.lanzados()) == 2
    assert not cj.a_juan() and not cj.smtp, "ni aviso a Juan ni la respuesta del tope"
    d = cj.estado()["equipo"]["dia"][f"{_hoy()}|{FRANCISCO}"]
    assert d["n"] == cj.mod.TOPE_DIA + 2 and "a_juan" not in d and "respondido" not in d   # se sigue contando


def test_juan_pasa_de_40(cj):
    _dia(cj, cj.mod.TOPE_DIA_JUAN, quien=JUAN)
    cj.buzon.correos[10002] = correo(de=f"Juan <{J_DIR}>", dkim="funnelchat.com", msgid="<j@x>")
    cj.correr()
    [est] = cj.encargos()
    assert est["de_juan"] is True and not cj.smtp


def test_sin_tope_del_buzon(cj):
    _dia(cj, cj.mod.TOPE_DIA_TOTAL, quien="*total")
    cj.buzon.correos[10002] = correo(msgid="<f@x>")
    cj.buzon.correos[10003] = correo(de=f"Ana <{A_DIR}>", dkim="funnelchat.com", msgid="<a@x>")
    cj.correr()
    assert sorted(x["quien"] for x in cj.encargos()) == ["Ana", "Francisco"] and not cj.a_juan()


def test_cuentas_de_la_empresa_sin_ficha_sin_tope(cj):
    n = cj.mod.TOPE_DIA_SIN_FICHA + 2
    for i in range(n):
        cj.buzon.correos[10002 + i] = correo(de=f"X <persona{i}@funnelchat.com>", dkim="funnelchat.com", msgid=f"<s{i}@x>")
    cj.correr()
    assert len(cj.encargos()) == n and not cj.a_juan() and not cj.smtp
    assert all(x["prioridad"] is False for x in cj.encargos()), "sin ficha, sin prioridad (eso no cambia)"


def test_lo_que_no_es_del_equipo_sigue_fuera(cj):
    cj.buzon.correos[10002] = correo(de="Alguien <alguien@gmail.com>", dkim="gmail.com", msgid="<g@x>")
    cj.buzon.correos[10003] = correo(de="Soporte <soporte@funnelchat.com>", dkim="funnelchat.com", msgid="<r@x>")
    cj.correr()
    assert not cj.encargos() and not cj.lanzados()


def test_con_encargos_apagados_igual_no_se_lanza(cj):
    (cj.e.st / "encargos-off").touch()
    cj.buzon.correos[10002] = correo()
    cj.correr()
    assert not cj.encargos() and "los encargos están apagados" in cj.a_juan()[0]


def test_con_el_interruptor_vuelven_los_topes(cj):
    (cj.e.st / "correo-sin-topes-off").touch()
    _dia(cj, cj.mod.TOPE_DIA)
    cj.buzon.correos[10002] = correo()
    cj.correr()
    assert not cj.encargos() and "tope del día" in cj.a_juan()[0]
