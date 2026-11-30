"""Repros del revisor adversarial (18-nov). Van junto a test_sentry_activo.py (usan su fixture `sa` y FakeMundo).
Con el candidato d367dd7b los 8 fallan; cada uno debe pasar con el arreglo propuesto."""
import json
from test_sentry_activo import *   # noqa: F401,F403


def _inv(sa, gid, **rep):
    d = sa.STATE / "investigador"
    d.mkdir(exist_ok=True)
    (d / f"{gid}.json").write_text(json.dumps({"reporte": {"tipo": "codigo", "confianza": "media", "resumen": "algo",
                                                            "causa_raiz": "x", "ubicacion": [{"archivo": "apps/accounts/x.php"}],
                                                            **rep}}))


def test_R1_encargo_pendiente_con_investigador_rompe_la_pasada(sa, monkeypatch):
    _inv(sa, 7000000077)
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=50)])
    monkeypatch.setattr(sa, "SENTRY_A_LA_VEZ", 0)
    sa.pasada(m)
    x = reg(sa)["items"]["ACCOUNTS-API-77"]
    assert x["estado"] == "issue_encargo_pendiente"
    monkeypatch.setattr(sa, "SENTRY_A_LA_VEZ", 2)
    m.t += 1800
    sa.pasada(m)          # hoy: TypeError en texto_encargo (inv['gid'] sobre un str)
    assert len(m.llamadas["encargo"]) == 1


def test_R2_regresion_no_reusa_la_clave_del_encargo(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=50)])
    sa.pasada(m)
    m.estados[m.llamadas["encargo"][0]["id"]] = "terminado"
    m.propios[0]["state"] = "CLOSED"
    m.propios[0]["closedAt"] = iso(T0 + 3600)
    m.t = T0 + 3 * 86400
    m.issues = [issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=50, substatus="regressed", ultimo=m.t - 60)]
    sa.pasada(m)
    claves = [e["clave"] for e in m.llamadas["encargo"]]
    assert len(claves) == 2 and claves[0] != claves[1]   # encargo.py nuevo con la misma --clave devuelve el id viejo


def test_R3_gid_sin_url_cuenta_como_mencion(sa):
    it = {"shorts": ["DASHBOARD-2P"], "gids": ["7850676026"]}
    assert sa.menciona("rama agent/roadmap-sentry-inv-7850676026-0 (trabajo detectado en Sentry)", it)


def test_R4_mismo_error_con_dos_short_ids_un_solo_issue(sa):
    t = "Illuminate\\Database\\QueryException: SQLSTATE[HY000]: General error: 1366 Incorrect integer value"
    m = FakeMundo([issue_sentry("ACCOUNTS-API-81", 7000000081, "accounts-api", count=50, titulo=t),
                   issue_sentry("ACCOUNTS-API-82", 7000000082, "accounts-api", count=40, titulo=t)])
    sa.pasada(m)
    assert len(m.creados()) == 1 and len(m.llamadas["encargo"]) == 1


def test_R5_investigador_ya_arreglado_en_main_no_lanza(sa):
    _inv(sa, 7000000077, confianza="alta", arreglo_en_main="PR #2719 (merge 4462911a8)")
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=50)])
    sa.pasada(m)
    assert not m.llamadas["encargo"]


def test_R6_indexeddb_y_minificados_son_ruido(sa):
    r = sa.reglas_ruido()
    assert sa.es_ruido(item(sa, "CHAT-G", "chat", titulo="AbortError: Transaction aborted"), r)
    assert sa.es_ruido(item(sa, "CHAT-4Y", "chat", titulo="jS"), r)


def test_R7_consola_no_tapa_typeerror_reales(sa):
    r = sa.reglas_ruido()
    assert sa.es_ruido(item(sa, "CONVERSATIONS-HD", "conversations", logger="console",
                            titulo="TypeError: Cannot read properties of undefined (reading x)"), r) is None


def test_R8_limpio_no_tapa_rutas(sa):
    assert sa.limpio("/api/v1/user/billing/payment-method") == "/api/v1/user/billing/payment-method"
