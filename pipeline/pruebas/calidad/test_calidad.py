"""Pruebas de caracterizacion.py y del PR semanal de mantenimiento.py (28-nov, agentes de «Calidad del sistema»), sin red:
gh, encargo.py y git grep son falsos y el estado vive en tmp_path.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/calidad
(CARACTERIZACION=<ruta> o MANTENIMIENTO=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import re
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
PIPE = Path.home() / "pipeline"


def _script(env, nombre):
    return Path(os.environ.get(env) or next((x for x in (AQUI / nombre, PIPE / nombre) if x.exists()), AQUI / nombre))


def _cargar(env, nombre, alias):
    sp = importlib.util.spec_from_file_location(alias, str(_script(env, nombre)))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def aprobacion_re():
    """La expresión con la que la puerta de pasada-prs.py frena un PR que pide aprobación (del archivo vivo)."""
    pp = PIPE / "pasada-prs.py"
    if not pp.exists():
        pytest.skip("sin pasada-prs.py")
    return _cargar("PASADA_PRS", "pasada-prs.py", "pasada_prs_prueba").APROBACION_RE


AHORA = 1_764_300_000   # 28-nov-2025 (cualquier fecha fija)


# ============================================================ caracterización

def flujo(fid, app="accounts", cobertura="baja", criticidad=4, **kw):
    return {"id": fid, "nombre": f"Flujo {fid}", "app": app, "area": "cobros", "criticidad": criticidad,
            "entrada": [f"apps/{app}/back/app/X.php"], "simbolos": [f"Simbolo{fid.replace('-', '')}"],
            "pruebas_existentes": [], "cobertura": cobertura, "falta_fijar": ["algo raro"], **kw}


class GH:
    """gh falso: PRs abiertos y PRs por rama."""

    def __init__(self, abiertos=(), por_rama=None, vista=None):
        self.abiertos, self.por_rama, self.vista, self.llamadas = list(abiertos), por_rama or {}, vista or {}, []

    def __call__(self, *a, **kw):
        self.llamadas.append(a)
        if a[:2] == ("pr", "list") and "--head" in a:
            return self.por_rama.get(a[a.index("--head") + 1], [])
        if a[:2] == ("pr", "list"):
            return self.abiertos
        if a[:2] == ("pr", "view"):
            return self.vista[a[2]]
        raise AssertionError(f"llamada inesperada a gh: {a}")


@pytest.fixture
def ca(tmp_path, monkeypatch):
    m = _cargar("CARACTERIZACION", "caracterizacion.py", "caracterizacion_prueba")
    monkeypatch.setattr(m, "DIR", tmp_path / "carac")
    monkeypatch.setattr(m, "OFF", tmp_path / "caracterizacion-off")
    m._base = tmp_path / "encargos"
    m._base.mkdir()
    m._flujos = tmp_path / "carac" / "flujos.json"
    m._avance = tmp_path / "carac" / "avance.json"
    return m


def escribir_flujos(m, fl):
    m._flujos.parent.mkdir(parents=True, exist_ok=True)
    m._flujos.write_text(json.dumps({"flujos": fl}))


def encargo_estado(m, eid, estado, entrega=None):
    d = m._base / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "estado.json").write_text(json.dumps({"id": eid, "estado": estado}))
    if entrega is not None:
        (d / "ENTREGA.json").write_text(json.dumps({"texto": "x", "archivos": [], "caracterizacion": entrega}))


def correr(m, **kw):
    lanzados = []

    def lanzar(titulo, texto, app, clave):
        lanzados.append({"titulo": titulo, "texto": texto, "app": app, "clave": clave})
        return f"1128-000000-carac-{len(lanzados)}"
    kw.setdefault("gh_f", GH())
    kw.setdefault("refs_f", lambda f: 0)
    r = m.pasada(lanzar_f=lanzar, ahora=kw.pop("ahora", AHORA), flujos_path=m._flujos, avance_path=m._avance, base=m._base, **kw)
    return r, lanzados


def test_inventario_deja_afuera_lo_prohibido_lo_inactivo_y_lo_invalido(ca):
    escribir_flujos(ca, [flujo("accounts-ok"), flujo("wapi-go-x", app="wapi-go"),
                         {**flujo("accounts-ruta-prohibida"), "entrada": ["packages/wapi-gateway/src/a.go"]},
                         {**flujo("accounts-apagado"), "activo": False}, flujo("Mal Id"), flujo("accounts-ok"),
                         {**flujo("accounts-sin-entrada"), "entrada": []}])
    assert [f["id"] for f in ca.cargar_flujos(ca._flujos)] == ["accounts-ok"]


def test_elige_el_de_menos_cobertura_y_despues_el_mas_critico(ca):
    fl = [flujo("accounts-media", cobertura="media", criticidad=5), flujo("accounts-nula-3", cobertura="nula", criticidad=3),
          flujo("accounts-nula-5", cobertura="nula", criticidad=5), flujo("accounts-alta", cobertura="alta", criticidad=5)]
    f, motivo = ca.elegir(fl, {"flujos": {}}, refs_f=lambda f: 0)
    assert f["id"] == "accounts-nula-5" and "nivel 0" in motivo


def test_en_empate_gana_el_que_menos_pruebas_nombran(ca):
    fl = [flujo("accounts-a", cobertura="baja"), flujo("accounts-b", cobertura="baja")]
    f, _ = ca.elegir(fl, {"flujos": {}}, refs_f=lambda f: {"accounts-a": 7, "accounts-b": 2}[f["id"]])
    assert f["id"] == "accounts-b"


def test_un_pr_mergeado_sube_el_nivel_del_flujo(ca):
    fl = [flujo("accounts-a", cobertura="nula", criticidad=5), flujo("accounts-b", cobertura="baja", criticidad=4)]
    av = {"flujos": {"accounts-a": {"intentos": [{"estado": "mergeado"}, {"estado": "mergeado"}]}}}
    f, _ = ca.elegir(fl, av, refs_f=lambda f: 0)
    assert f["id"] == "accounts-b"


def test_trabado_y_cubierto_se_saltan_pero_flujo_pedido_no(ca):
    fl = [flujo("accounts-a", cobertura="nula"), flujo("accounts-b", cobertura="nula"), flujo("accounts-c", cobertura="alta")]
    av = {"flujos": {"accounts-a": {"intentos": [{"estado": "sin_pr"}, {"estado": "cerrado"}]},
                     "accounts-b": {"cubierto": True, "intentos": [{"estado": "sin_pr"}]}}}
    f, motivo = ca.elegir(fl, av, refs_f=lambda f: 0)
    assert f["id"] == "accounts-c" and "trabado" in motivo and "cubierto" in motivo
    f, _ = ca.elegir(fl, av, refs_f=lambda f: 0, solo="accounts-a")
    assert f["id"] == "accounts-a"
    assert ca.elegir(fl, av, refs_f=lambda f: 0, solo="no-existe")[0] is None


def test_un_mergeado_entre_fallas_destraba(ca):
    av = {"flujos": {"x": {"intentos": [{"estado": "sin_pr"}, {"estado": "mergeado"}, {"estado": "sin_pr"}]}}}
    assert not ca.trabado(av, "x")


def test_lanza_uno_con_prioridad_normal_y_anota_el_avance(ca):
    escribir_flujos(ca, [flujo("accounts-webhook-stripe", cobertura="nula", criticidad=5), flujo("accounts-b")])
    r, lz = correr(ca)
    assert r["lanzado"] and r["flujo"] == "accounts-webhook-stripe"
    assert len(lz) == 1 and lz[0]["app"] == "accounts" and lz[0]["clave"] == "caracterizacion:accounts-webhook-stripe:v1"
    av = json.loads(ca._avance.read_text())
    it = av["flujos"]["accounts-webhook-stripe"]["intentos"]
    assert it[0]["estado"] == "lanzado" and it[0]["rama"] == "hermes/accounts-carac-webhook-stripe-v1"


def test_lanzar_llama_a_encargo_py_sin_prioridad_ni_de_juan(ca, monkeypatch):
    vistos = []

    class R:
        returncode, stdout, stderr = 0, "1128-120000-caracterizacion-x\n", ""

    def run(args, **kw):
        vistos.append(list(args))
        return R()
    monkeypatch.setattr(ca.subprocess, "run", run)
    assert ca.lanzar("Caracterización: x", "texto", "accounts", "caracterizacion:x:v1") == "1128-120000-caracterizacion-x"
    a = vistos[0]
    assert a[2] == "nuevo" and "--sin-entrega" in a and a[a.index("--app") + 1] == "accounts"
    assert "--prioridad" not in a and "--de-juan" not in a and "--operador" not in a and "--para" not in a
    assert not list(ca.DIR.glob("encargo-*.md"))   # el archivo temporal no queda


def test_no_lanza_si_hay_un_encargo_vivo(ca):
    escribir_flujos(ca, [flujo("accounts-a"), flujo("accounts-b")])
    _, lz = correr(ca)
    encargo_estado(ca, "1128-000000-carac-1", "corriendo")
    r, lz2 = correr(ca, ahora=AHORA + 3 * 86400)
    assert "sigue corriendo" in r["espera"] and not lz2


def test_no_lanza_con_un_pr_de_caracterizacion_abierto(ca):
    escribir_flujos(ca, [flujo("accounts-a")])
    av = {"flujos": {"accounts-a": {"intentos": [{"estado": "pr_abierto", "pr_n": 9, "pr": "u9", "lanzado_at": 1}]}}}
    ca._avance.write_text(json.dumps(av))
    gh = GH(vista={"9": {"state": "OPEN", "files": [{"path": "apps/accounts/back/tests/Feature/XTest.php"}]}})
    r, lz = correr(ca, gh_f=gh)
    assert "sigue abierto" in r["espera"] and not lz


def test_no_lanza_con_un_pr_de_caracterizacion_abierto_que_solo_esta_en_github(ca):
    escribir_flujos(ca, [flujo("accounts-a")])
    gh = GH(abiertos=[{"number": 77, "headRefName": "hermes/accounts-carac-x-v1"}])
    r, lz = correr(ca, gh_f=gh)
    assert "#77" in r["espera"] and not lz


def test_otros_prs_abiertos_no_frenan(ca):
    escribir_flujos(ca, [flujo("accounts-a")])
    gh = GH(abiertos=[{"number": 5, "headRefName": "hermes/accounts-1234"},
                      {"number": 6, "headRefName": "hermes/accounts-dup-h1234abcd"}])
    r, lz = correr(ca, gh_f=gh)
    assert r.get("lanzado") and len(lz) == 1


def test_cadencia_y_forzar(ca):
    escribir_flujos(ca, [flujo("accounts-a"), flujo("accounts-b")])
    av = {"flujos": {"accounts-a": {"intentos": [{"estado": "mergeado", "lanzado_at": AHORA - 3600}]}}}
    ca._avance.write_text(json.dumps(av))
    r, lz = correr(ca)
    assert "cadencia" in r["espera"] and not lz
    r, lz = correr(ca, forzar=True)
    assert r["lanzado"] and lz


def test_interruptor_apaga(ca):
    escribir_flujos(ca, [flujo("accounts-a")])
    ca.OFF.write_text("")
    r, lz = correr(ca)
    assert r == {"apagado": True} and not lz


def test_seco_muestra_el_texto_completo_sin_lanzar_ni_guardar(ca, capsys):
    escribir_flujos(ca, [flujo("accounts-a", cobertura="nula")])
    ca.OFF.write_text("")   # en seco se mira igual
    r, lz = correr(ca, seco=True)
    out = capsys.readouterr().out
    assert not lz and not ca._avance.exists()
    assert "SOLO PRUEBAS" in r["seco"] and "hermes/accounts-carac-a-v1" in out and "--sin-entrega" in out


def test_ciclo_de_un_intento_pr_abierto_mergeado(ca):
    escribir_flujos(ca, [flujo("accounts-a"), flujo("accounts-b", cobertura="alta")])
    _, lz = correr(ca)
    eid = "1128-000000-carac-1"
    encargo_estado(ca, eid, "terminado", {"flujo": "accounts-a", "pr": "https://x/pull/50", "pruebas": ["t.php"],
                                          "bugs": ["un bug"], "casos": 6})
    rama = "hermes/accounts-carac-a-v1"
    gh = GH(por_rama={rama: [{"number": 50, "url": "https://x/pull/50", "state": "OPEN"}]},
            vista={"50": {"state": "OPEN", "files": [{"path": "apps/accounts/back/tests/Feature/ATest.php"},
                                                    {"path": "apps/accounts/back/database/factories/PagoFactory.php"}]}})
    av = json.loads(ca._avance.read_text())
    cambios = ca.actualizar(av, gh, ca._base, AHORA + 3600)
    i = av["flujos"]["accounts-a"]["intentos"][0]
    assert i["estado"] == "pr_abierto" and i["pr_n"] == 50 and i["bugs"] == ["un bug"] and i["casos"] == 6
    assert i["fuera_de_pruebas"] == ["apps/accounts/back/database/factories/PagoFactory.php"]
    assert any("no son pruebas" in c for c in cambios)
    gh.vista["50"]["state"] = "MERGED"
    ca.actualizar(av, gh, ca._base, AHORA + 7200)
    assert i["estado"] == "mergeado" and ca.mergeados(av, "accounts-a") == 1


def test_encargo_sin_pr_y_ya_cubierto(ca):
    av = {"flujos": {"accounts-a": {"intentos": [{"encargo": "e1", "rama": "hermes/accounts-carac-a-v1",
                                                   "estado": "lanzado", "lanzado_at": AHORA}]}}}
    encargo_estado(ca, "e1", "terminado", {"pr": None, "no_hecho": "ya lo fijan 12 pruebas", "ya_cubierto": True})
    ca.actualizar(av, GH(), ca._base, AHORA + 60)
    i = av["flujos"]["accounts-a"]["intentos"][0]
    assert i["estado"] == "sin_pr" and "12 pruebas" in i["motivo"] and ca.cubierto(av, "accounts-a")


def test_recien_lanzado_sin_estado_espera_y_despues_de_una_hora_cuenta_como_sin_pr(ca):
    av = {"flujos": {"accounts-a": {"intentos": [{"encargo": "e9", "rama": "r", "estado": "lanzado", "lanzado_at": AHORA}]}}}
    ca.actualizar(av, GH(), ca._base, AHORA + 60)
    assert av["flujos"]["accounts-a"]["intentos"][0]["estado"] == "lanzado"
    assert "no tiene estado" in ca.ocupado(av, [], ca._base)
    ca.actualizar(av, GH(), ca._base, AHORA + 7200)
    assert av["flujos"]["accounts-a"]["intentos"][0]["estado"] == "sin_pr"


def test_rama_y_worktree_los_reconoce_la_guardia_por_la_carpeta(ca):
    f = flujo("whalinks-redireccion", app="whalinks")
    titulo, texto, rama, wt = ca.armar(f, {"flujos": {"whalinks-redireccion": {"intentos": [{"estado": "sin_pr"}]}}})
    assert rama == "hermes/wha-link-carac-redireccion-v2" and ca.RAMA_RE.match(rama)
    assert "~/repos/Funnelchat-wt/wha-link/carac-redireccion-v2" in texto and "app:whalinks" in texto
    # no termina en número: regla_de_rama no la confunde con hermes/<app>-<issue>
    assert not re.fullmatch(r".+-\d+", rama.split("/", 1)[1])
    assert "intento 1 (sin_pr)" in texto


def test_el_texto_no_pide_aprobacion_para_la_puerta_de_pasada_prs(ca):
    rx = aprobacion_re()
    _, texto, _, _ = ca.armar(flujo("accounts-a"), {"flujos": {}})
    assert not rx.search(texto)


def test_un_pr_de_pruebas_de_go_no_cuenta_como_fuera_de_pruebas(ca):
    assert ca.no_prueba([{"path": "apps/webhook-service/internal/scheduler/contact_status_test.go"},
                         {"path": "apps/webhook-service/internal/scheduler/contact_status.go"}]) == \
        ["apps/webhook-service/internal/scheduler/contact_status.go"]


def test_reglas_del_encargo(ca):
    _, texto, _, _ = ca.armar(flujo("accounts-a"), {"flujos": {}})
    for frase in ("SOLO PRUEBAS", "NO lo arregles", "Posibles bugs encontrados (sin arreglar)", "Nada de red real",
                  "no lo mergees", "NO pongas «prs»", "database/factories", "ya_cubierto"):
        assert frase in texto


# ============================================================ mantenimiento (PR semanal)

@pytest.fixture
def ma(tmp_path, monkeypatch):
    m = _cargar("MANTENIMIENTO", "mantenimiento.py", "mantenimiento_prueba")
    monkeypatch.setattr(m, "ST", tmp_path)
    monkeypatch.setattr(m, "OUT_D", tmp_path / "mantenimiento")
    monkeypatch.setattr(m, "REG", tmp_path / "mantenimiento-prs.json")
    monkeypatch.setattr(m, "OFF_PRS", tmp_path / "mantenimiento-prs-off")
    monkeypatch.setattr(m, "BASE", tmp_path / "encargos")
    pol = PIPE / "risk-policy.yml"
    if not pol.exists():
        pol = tmp_path / "risk-policy.yml"
        pol.write_text("reglas:\n  - nombre: pagos\n    nivel: critico\n    rutas: '(?i)payment|stripe'\n"
                       "  - nombre: migraciones\n    nivel: critico\n    rutas: '(^|/)database/migrations/'\n")
    monkeypatch.setattr(m, "POLITICA", pol)
    return m


def cand(a, b=None, lineas=20, fmt="php", ini=(10, 50), huella=None):
    b = b or a
    h = huella or f"{abs(hash((a, b, ini))) % 16**12:012x}"
    return {"lineas": lineas, "formato": fmt, "a": {"archivo": a, "ini": ini[0], "fin": ini[0] + lineas},
            "b": {"archivo": b, "ini": ini[1], "fin": ini[1] + lineas}, "huella": h, "fragmento": "$x = 1;"}


def medicion(*cs):
    return {"repos": {"varias": {"sha": "abc123def", "candidatos": list(cs)}}}


def test_candidatos_de_jscpd_por_tamano_y_con_huella(ma):
    def dup(lines, frag):
        return {"format": "php", "lines": lines, "fragment": frag,
                "firstFile": {"name": "apps/stats/app/A.php", "start": 1, "end": lines},
                "secondFile": {"name": "./apps/stats/app/B.php", "start": 5, "end": 5 + lines}}
    cs = ma.candidatos_de([dup(5, "a"), dup(20, "  x =\n 1 "), dup(200, "c"), dup(12, "x = 1")])
    assert [c["lineas"] for c in cs] == [20, 12]
    assert cs[0]["b"]["archivo"] == "apps/stats/app/B.php"
    assert cs[0]["huella"] == cs[1]["huella"]   # misma huella con distinto espacio en blanco


@pytest.mark.parametrize("ruta", [
    "apps/accounts/back/app/Modules/Payment/Services/StripeService.php",
    "apps/accounts/back/app/Http/Middleware/Authenticate.php",
    "apps/accounts/back/database/migrations/2025_01_01_x.php",
    "apps/conversations/back/routes/api.php",
    "apps/conversations/back/config/queue.php",
    "apps/conversations/back/app/Http/Controllers/WebhookController.php",
    "apps/communities/back/app/Services/Auth/TokenService.php",
    "apps/accounts/back/app/Modules/User/Plan/PlanChange.php",
    "apps/wapi-go/internal/x.go",
    "apps/accounts/back/tests/Feature/ATest.php",
])
def test_rutas_inseguras(ma, ruta):
    assert ma.motivo_inseguro(ruta, ma.reglas_riesgo())


def test_ruta_segura(ma):
    assert ma.motivo_inseguro("apps/stats/app/Http/Controllers/ReportController.php", ma.reglas_riesgo()) is None
    assert ma.motivo_inseguro("apps/x/a.php", None) == "no pude leer risk-policy.yml"


def test_elegir_bloque_exclusiones(ma):
    reg = {"lanzados": [{"huella": "aaaaaaaaaaaa", "par": "x"},
                        {"huella": "zzz", "par": "apps/stats/app/P.php|apps/stats/app/Q.php"}]}
    cs = [cand("apps/pay/src/lib/a.ts", fmt="typescript"),
          cand("apps/webhook-service/src/a.ts", fmt="typescript"),
          cand("apps/stats/app/A.php", "apps/nova/b.py"),
          cand("apps/stats/app/S.php", ini=(10, 15)),                          # se solapa
          cand("apps/stats/app/H.php", huella="aaaaaaaaaaaa"),                  # misma huella ya intentada
          cand("apps/stats/app/Q.php", "apps/stats/app/P.php"),                 # mismo par ya intentado
          cand("apps/accounts/back/app/Modules/Wallet/W.php"),
          cand("apps/stats/app/Grande.php", lineas=90)]
    c, desc = ma.elegir_bloque(medicion(*cs), reg, ma.reglas_riesgo(), pruebas_f=lambda c, s: [])
    assert c is None
    assert desc.get("app excluida") == 2 and desc.get("cruza apps") == 1 and desc.get("se solapa") == 1
    assert desc.get("ya intentado") == 2 and desc.get("tamaño") == 1


def test_elegir_bloque_prefiere_con_pruebas_despues_mismo_archivo_despues_back(ma):
    cs = [cand("apps/stats/app/Largo.php", "apps/stats/app/Otro.php", lineas=50),
          cand("apps/stats/app/Mismo.php", lineas=15),
          cand("apps/stats/resources/js/Comp.tsx", lineas=40, fmt="tsx"),
          cand("apps/stats/app/Cubierto.php", "apps/stats/app/Gemelo.php", lineas=12)]
    sin_pruebas = lambda c, s: []
    c, _ = ma.elegir_bloque(medicion(*cs), {}, ma.reglas_riesgo(), pruebas_f=sin_pruebas)
    assert c["a"]["archivo"] == "apps/stats/app/Mismo.php"
    con = lambda c, s: ["apps/stats/tests/Feature/CubiertoTest.php"] if "Cubierto" in c["a"]["archivo"] else []
    c, _ = ma.elegir_bloque(medicion(*cs), {}, ma.reglas_riesgo(), pruebas_f=con)
    assert c["a"]["archivo"] == "apps/stats/app/Cubierto.php" and c["pruebas"] and c["app"] == "stats"
    c, _ = ma.elegir_bloque(medicion(cs[0], cs[2]), {}, ma.reglas_riesgo(), pruebas_f=sin_pruebas)
    assert c["formato"] == "php"   # back antes que front, aunque el front esté en un mismo archivo


class GHM:
    def __init__(self, abiertos=(), por_rama=None):
        self.abiertos, self.por_rama = list(abiertos), por_rama or {}

    def __call__(self, *a, **kw):
        if a[:2] == ("pr", "list") and "--head" in a:
            return self.por_rama.get(a[a.index("--head") + 1], [])
        if a[:2] == ("pr", "list"):
            return self.abiertos
        raise AssertionError(a)


def lanzador():
    lz = []

    def f(titulo, texto, app, clave):
        lz.append({"titulo": titulo, "texto": texto, "app": app, "clave": clave})
        return f"enc-{len(lz)}"
    return lz, f


def test_pr_semanal_lanza_uno_y_no_repite_en_la_semana(ma):
    lz, f = lanzador()
    med = medicion(cand("apps/stats/app/A.php"), cand("apps/stats/app/B.php"))
    r = ma.pr_semanal(med, gh_f=GHM(), lanzar_f=f, pruebas_f=lambda c, s: [], ahora=AHORA)
    assert "lancé" in r and len(lz) == 1 and lz[0]["app"] == "stats" and lz[0]["clave"].startswith("mantenimiento:")
    reg = json.loads(ma.REG.read_text())
    assert reg["lanzados"][0]["rama"].startswith("hermes/stats-dup-h") and ma.RAMA_RE.match(reg["lanzados"][0]["rama"])
    r = ma.pr_semanal(med, gh_f=GHM(), lanzar_f=f, pruebas_f=lambda c, s: [], ahora=AHORA + 86400)
    assert "uno por semana" in r and len(lz) == 1
    # a la semana siguiente, con el anterior terminado sin PR: otro bloque, nunca el mismo
    ma.BASE.mkdir(exist_ok=True)
    (ma.BASE / "enc-1").mkdir()
    (ma.BASE / "enc-1" / "estado.json").write_text(json.dumps({"estado": "terminado"}))
    r = ma.pr_semanal(med, gh_f=GHM(), lanzar_f=f, pruebas_f=lambda c, s: [], ahora=AHORA + 8 * 86400)
    assert "lancé" in r and len(lz) == 2
    reg = json.loads(ma.REG.read_text())
    assert reg["lanzados"][0]["estado"] == "sin_pr" and reg["lanzados"][0]["huella"] != reg["lanzados"][1]["huella"]


def test_pr_semanal_frenos(ma):
    lz, f = lanzador()
    med = medicion(cand("apps/stats/app/A.php"))
    ma.OFF_PRS.write_text("")
    assert "mantenimiento-prs-off" in ma.pr_semanal(med, gh_f=GHM(), lanzar_f=f, pruebas_f=lambda c, s: [], ahora=AHORA)
    ma.OFF_PRS.unlink()
    r = ma.pr_semanal(med, gh_f=GHM(abiertos=[{"number": 3, "headRefName": "hermes/stats-dup-h0123abcd"}]), lanzar_f=f,
                      pruebas_f=lambda c, s: [], ahora=AHORA)
    assert "#3" in r and not lz
    # un PR de mantenimiento todavía abierto (según el registro) frena aunque pasó la semana
    ma.REG.write_text(json.dumps({"lanzados": [{"at": AHORA - 30 * 86400, "encargo": "e0", "rama": "hermes/stats-dup-h00000000",
                                               "estado": "lanzado", "huella": "h0", "par": "p"}]}))
    gh = GHM(por_rama={"hermes/stats-dup-h00000000": [{"number": 4, "url": "u4", "state": "OPEN"}]})
    r = ma.pr_semanal(med, gh_f=gh, lanzar_f=f, pruebas_f=lambda c, s: [], ahora=AHORA)
    assert "sigue abierto" in r and not lz


def test_pr_semanal_en_seco_muestra_y_no_lanza_ni_guarda(ma, capsys):
    lz, f = lanzador()
    ma.OFF_PRS.write_text("")
    r = ma.pr_semanal(medicion(cand("apps/stats/app/A.php")), seco=True, gh_f=GHM(), lanzar_f=f,
                      pruebas_f=lambda c, s: ["apps/stats/tests/ATest.php"], ahora=AHORA)
    out = capsys.readouterr().out
    assert "en seco" in r and not lz and not ma.REG.exists()
    assert "Pruebas antes y después" in out and "apps/stats/tests/ATest.php" in out and "mantenimiento-prs-off" in out


def test_texto_del_encargo_de_mantenimiento(ma):
    c = {**cand("apps/stats/app/A.php", "apps/stats/app/B.php"), "app": "stats", "sha": "abc", "pruebas": []}
    titulo, texto, rama = ma.armar(c, "2026-11-30")
    assert rama == f"hermes/stats-dup-h{c['huella'][:8]}" and f"Funnelchat-wt/stats/dup-h{c['huella'][:8]}" in texto
    for frase in ("Mismo comportamiento", "Pruebas antes y después", "NO abras PR", "no lo mergees", "NO pongas «prs»",
                  "app:stats", "(ninguna encontrada)"):
        assert frase in texto
    assert not aprobacion_re().search(texto)
