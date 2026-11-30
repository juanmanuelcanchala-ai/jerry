"""23-nov (vigilantes ciegos): un item que vuelve del registro con el Investigador como gid (str) no rompe el relanzamiento.

Antes: guardar_item hacía it["investigador"]["gid"] y el item salía con TypeError («string indices must be integers») en
cada pasada; el encargo se «lanzaba» (encargo.py devolvía el mismo id por la clave), sumaba al tope diario y no quedaba anotado.
Usa los dobles de test_sentry_activo.py (misma carpeta). SENTRY_ACTIVO=<ruta> para probar una copia.
El arreglo ya entró con el sentry-activo.py instalado el 23-nov a las 20:04 UTC (bbd834b2); estas pruebas lo cuidan.
"""
import json

from test_sentry_activo import FakeMundo, issue_sentry, reg, sa  # noqa: F401  (sa es el fixture)


def _tres(m=None):
    return FakeMundo([issue_sentry(f"ACCOUNTS-API-7{k}", 7000000070 + k, "accounts-api", count=40 - k,
                                   titulo="Error distinto " + "abcdefghijklmnop"[k] * 3) for k in range(3)])


def test_investigador_del_registro_no_rompe_ni_gasta_el_tope(sa):
    (sa.STATE / "investigador").mkdir()
    (sa.STATE / "investigador" / "7000000072.json").write_text(json.dumps({"reporte": {"tipo": "codigo", "confianza": "media"}}))
    m = _tres()
    sa.pasada(m)   # dos encargos (tope a la vez 2); el tercero queda pendiente con el Investigador
    x = reg(sa)["items"]["ACCOUNTS-API-72"]
    assert x["estado"] == "issue_encargo_pendiente" and x["investigador"] == "7000000072"
    sa._salida.clear()
    sa.pasada(m)   # sigue el tope: espera, sin TypeError, y el registro se guarda igual
    assert not [l for l in sa._salida if "no pude relanzar" in l], sa._salida
    assert reg(sa)["items"]["ACCOUNTS-API-72"]["investigador"] == "7000000072"
    m.estados[m.llamadas["encargo"][0]["id"]] = "terminado"
    sa.pasada(m)   # hay lugar: se lanza una vez y queda anotado
    assert len(m.llamadas["encargo"]) == 3
    assert "investigador/7000000072.json" in m.llamadas["encargo"][2]["texto"]
    x = reg(sa)["items"]["ACCOUNTS-API-72"]
    assert x["estado"] == "encargo" and x["encargo"] == m.llamadas["encargo"][2]["id"] and x["investigador"] == "7000000072"
    sa.pasada(m)   # no se relanza en cada pasada ni suma otra vez al tope del día
    assert len(m.llamadas["encargo"]) == 3 and reg(sa)["dia"]["encargos"] == 3
    assert not [l for l in sa._salida if "no pude relanzar" in l]


def test_item_de_registro_devuelve_el_investigador_como_dict(sa):
    m = _tres()
    sa.pasada(m)
    ctx = sa.Ctx(m, sa.cargar_registro(), True, False)
    ctx.reg["items"]["ACCOUNTS-API-72"]["investigador"] = "7000000072"
    it = sa.item_de_registro(ctx, "ACCOUNTS-API-72")
    # dict con el gid (el instalado del 23-nov, bbd834b2, lo rearma con investigacion(): {gid, hecho, reporte})
    assert isinstance(it["investigador"], dict) and it["investigador"]["gid"] == "7000000072"
    sa.guardar_item(ctx, it)   # en seco no escribe, pero arma el item
    assert ctx.reg["items"]["ACCOUNTS-API-72"]["investigador"] == "7000000072"
