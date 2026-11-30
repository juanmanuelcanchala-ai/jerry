"""Pruebas de backlog.py (30-nov): el alimentador de las issues abiertas que nadie trabaja, solo hacia los talleres. Sin red:
GitHub, claude-tarea, encargo.py, la spec doble y apps_mono son falsos; encargos-auto.py es el de verdad (su plantilla y sus
referencias de PR).

    python3 -m pytest -q ~/pipeline/pruebas/backlog/test_backlog.py
(BACKLOG_PY=<ruta> para probar otra copia; por defecto ~/pipeline/backlog.py o la de esta carpeta)
"""
import calendar
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

_AQUI = Path(__file__).resolve()
SCRIPT = Path(os.environ.get("BACKLOG_PY") or next((x for x in (_AQUI.parent / "backlog.py", _AQUI.parents[2] / "backlog.py")
                                                    if x.exists()), _AQUI.parents[2] / "backlog.py"))
AHORA = calendar.timegm(time.strptime("2026-11-30T12:00", "%Y-%m-%dT%H:%M"))


def _iso(dias_atras):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(AHORA - dias_atras * 86400))


class FakeAM:
    NUNCA = {"wapi-go", "wapi-gateway", "platform-gate"}
    SOPORTADAS = {"nova", "super-agents", "wha-link"}
    NATIVAS = {"backoffice": "apps/backoffice"}

    def __init__(self, **estados):
        self.estados = {"accounts": "pausa:sin soporte", "conversations": "pausa:sin soporte",
                        "communities": "pausa:sin soporte", "nova": "piloto", "super-agents": "piloto",
                        "wha-link": "piloto", "wapi-go": "fuera:solo-juan", "platform-gate": "fuera:solo-juan", **estados}

    def mapa(self):
        app = {"wha-link": "whalinks"}
        return {r: {"app": app.get(r, r), "destino": f"apps/{app.get(r, r)}"} for r in self.estados if r != "backoffice"}

    def estado(self, regla):
        return self.estados.get(regla, "pausa:sin soporte")


def _issue(n, app="accounts", dias=1, etiquetas=(), titulo=None, bug=True):
    labels = [{"name": f"app:{app}"}] if app else []
    labels += [{"name": "tipo:bug"}] if bug else [{"name": "tipo:req"}]
    labels += [{"name": x} for x in etiquetas]
    return {"number": n, "title": titulo or f"[{app}] cosa {n}", "labels": labels, "createdAt": _iso(dias),
            "author": {"login": "dev-ana"}, "url": f"https://github.com/Funnelchat20/Funnelchat/issues/{n}"}


# La interfaz de T (talleres.py y encargo.py de hermes, 30-nov), en falso: config() lee talleres.json, alguno_acepta(app, qa)
# mira «apps», y taller_elegible(d, st) deja en hermes lo que no tiene app y las verificaciones «En producción».
TALLERES_FALSO = """
import json
from pathlib import Path
STATE = BASE = None
def config():
    try:
        c = json.loads((STATE / "talleres.json").read_text())
    except Exception:
        return {}
    return {k: {"max": v["max"], "apps": v.get("apps") or ["*"], "qa": bool(v.get("qa"))} for k, v in c.items()
            if isinstance(v, dict) and v.get("max", 0) > 0 and v.get("activo") is not False}
def alguno_acepta(app, qa=False):
    return any(("*" in v["apps"] or app in v["apps"]) and (v["qa"] or not qa) for v in config().values())
"""
ENCARGO_FALSO = """
STATE = BASE = None
# n.add_argument("--solo-taller", action="store_true")
def taller_elegible(d, st):
    app = st.get("app")
    if not app:
        return None
    qa = str(st.get("titulo") or "").startswith("En producción")
    return {"app": app, "qa": qa}
"""


@pytest.fixture
def bl(tmp_path):
    sp = importlib.util.spec_from_file_location("backlog_prueba", SCRIPT)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m.STATE = tmp_path / "state"
    m.STATE.mkdir()
    m.BASE = tmp_path / "encargos"
    m.BASE.mkdir()
    m.REG = m.STATE / "backlog.json"
    m.TALLERES = m.STATE / "talleres.json"
    m.AVISOS = tmp_path / "avisar-en-prod.json"
    m.SENTRY = m.STATE / "sentry-activo.json"
    m.TABLERO = m.STATE / "requerimientos-tablero.json"
    m.DIFICULTAD = m.STATE / "dificultad.json"
    m.ENCARGO = tmp_path / "encargo.py"
    m.ENCARGO.write_text(ENCARGO_FALSO)
    m.TALLERES_PY = tmp_path / "talleres.py"
    m.TALLERES_PY.write_text(TALLERES_FALSO)
    m.CLAUDE_TAREA = tmp_path / "no-existe"
    return m


def _filtrar(bl, issues, **kw):
    base = dict(ahora=AHORA, prs_nums=set(), encargos=[], auto=set(), sentry=set(), dificultad={}, reg={}, am=FakeAM(),
                ocupada=lambda n: None)
    return bl.filtrar(issues, **{**base, **kw})


def _encargo(bl, eid, **st):
    d = bl.BASE / eid
    d.mkdir()
    (d / "estado.json").write_text(json.dumps({"id": eid, **st}))


# ---------------------------------------------------------------- candidatas

def test_orden_bugs_primero_y_la_mas_nueva_primero(bl):
    ok, fuera = _filtrar(bl, [_issue(1, dias=5, bug=False), _issue(2, dias=9), _issue(3, dias=2), _issue(4, dias=1, bug=False)])
    assert [c["n"] for c in ok] == [3, 2, 4, 1] and not fuera
    assert ok[0]["bug"] and not ok[2]["bug"] and ok[0]["regla"] == "accounts"


def test_origen_sentry_cuenta_como_bug(bl):
    i = _issue(5, bug=False, etiquetas=("origen:sentry",))
    ok, _ = _filtrar(bl, [_issue(6, dias=0.5, bug=False), i])
    assert [c["n"] for c in ok] == [5, 6]


def test_fuera_viejas_sin_app_y_solo_juan(bl):
    i_varias = _issue(3)
    i_varias["labels"].append({"name": "app:conversations"})
    ok, fuera = _filtrar(bl, [_issue(1, dias=31), _issue(2, app=None, titulo="sin app"), i_varias,
                              _issue(4, app="wapi-go"), _issue(5, app="platform-gate"), _issue(6, app="nova")])
    assert [c["n"] for c in ok] == [6]
    mot = dict(fuera)
    assert "30 días" in mot[1] and "sin una sola app" in mot[2] and "sin una sola app" in mot[3]
    assert "solo con Juan" in mot[4] and "solo con Juan" in mot[5]


def test_app_del_titulo_sin_etiqueta(bl):
    i = _issue(7, app=None, titulo="[conversations] algo roto")
    ok, _ = _filtrar(bl, [i])
    assert ok[0]["app"] == "conversations"


def test_entrada_abierta_la_toma_el_pipeline(bl):
    ok, fuera = _filtrar(bl, [_issue(1)], am=FakeAM(accounts="abierta"))
    assert not ok and "la toma el pipeline" in fuera[0][1]


def test_etiquetas_de_no_trabajo_y_no_hermes_en_whalinks(bl):
    issues = [_issue(n, etiquetas=(e,)) for n, e in enumerate(
        ("espera-juan", "no-hermes", "duplicate", "wontfix", "question", "epic", "tipo:epica", "roadmap"), start=1)]
    issues.append(_issue(20, app="whalinks", etiquetas=("no-hermes",)))
    ok, fuera = _filtrar(bl, issues)
    assert [c["n"] for c in ok] == [20] and len(fuera) == 8 and all("etiqueta" in m for _, m in fuera)


def test_decision_de_producto_por_etiqueta_o_por_la_dificultad(bl):
    dif = {"Funnelchat#2": {"dif": "dificil", "motivo": "Requiere una decisión de producto sobre los planes"}}
    ok, fuera = _filtrar(bl, [_issue(1, etiquetas=("necesita-decision",)), _issue(2), _issue(3)], dificultad=dif)
    assert [c["n"] for c in ok] == [3] and {n for n, _ in fuera} == {1, 2}


def test_pr_abierto_encargos_auto_y_sentry(bl):
    ok, fuera = _filtrar(bl, [_issue(1), _issue(2), _issue(3), _issue(4)], prs_nums={1}, auto={2}, sentry={3})
    assert [c["n"] for c in ok] == [4]
    mot = dict(fuera)
    assert "PR abierto" in mot[1] and "encargos-auto" in mot[2] and "sentry-activo" in mot[3]


def test_encargo_vivo_o_terminado_hace_menos_de_48_h(bl):
    encs = [{"id": "a", "estado": "en_cola", "titulo": "Issue #1 de accounts: x"},
            {"id": "b", "estado": "terminado", "clave": "backlog:2", "terminado_at": AHORA - 3600},
            {"id": "c", "estado": "terminado", "titulo": "Corregir el issue #3", "terminado_at": AHORA - 72 * 3600},
            {"id": "d", "estado": "corriendo", "clave": "auto:Funnelchat#4"},
            {"id": "e", "estado": "error_lanzar", "titulo": "Issue #5 de accounts: x"},
            {"id": "f", "estado": "terminado", "prs_anotados": ["Funnelchat#6 → https://github.com/x/pull/9"],
             "terminado_at": AHORA - 60}]
    ok, fuera = _filtrar(bl, [_issue(n) for n in range(1, 8)], encargos=encs)
    assert [c["n"] for c in ok] == [7, 5, 3]
    mot = dict(fuera)
    assert "vivo" in mot[1] and "48 h" in mot[2] and "vivo" in mot[4] and "48 h" in mot[6]


def test_el_numero_no_se_confunde_con_otro_mas_largo(bl):
    encs = [{"id": "a", "estado": "corriendo", "titulo": "Issue #12 de accounts: x"}]
    ok, _ = _filtrar(bl, [_issue(1), _issue(12)], encargos=encs)
    assert [c["n"] for c in ok] == [1]


def test_reintento_del_backlog(bl):
    reg = {"lanzadas": {"1": [{"ts": AHORA - 2 * 86400}], "2": [{"ts": AHORA - 8 * 86400}],
                        "3": [{"ts": AHORA - 30 * 86400}, {"ts": AHORA - 20 * 86400}]}}
    ok, fuera = _filtrar(bl, [_issue(1), _issue(2), _issue(3)], reg=reg)
    assert [c["n"] for c in ok] == [2]
    mot = dict(fuera)
    assert "7 días" in mot[1] and "2 veces" in mot[3]


def test_spec_o_tarjeta_del_pipeline_y_error_al_verificar(bl):
    def ocupada(n):
        if n == 1:
            return "ya tiene spec en el pipeline"
        if n == 2:
            raise RuntimeError("kanban trabado")
        return None
    ok, fuera = _filtrar(bl, [_issue(1), _issue(2), _issue(3)], ocupada=ocupada)
    assert [c["n"] for c in ok] == [3]
    assert "spec" in dict(fuera)[1] and "no pude verificar" in dict(fuera)[2]


# ---------------------------------------------------------------- fuentes de las otras

def test_de_encargos_auto_promesas_recientes_y_tablero(bl):
    av = {"Funnelchat#1": {"estado": "pendiente", "prometido_at": _iso(2)},
          "Funnelchat#2": {"estado": "pendiente", "prometido_at": _iso(10)},
          "Funnelchat#3": {"estado": "pendiente", "prometido_at": _iso(1), "pr_monorepo": "https://x/pull/1"},
          "Funnelchat#4": {"estado": "avisado", "prometido_at": _iso(1)},
          "conversations#5": {"estado": "pendiente", "prometido_at": _iso(1)}}
    tab = {"items": {"a": {"estado": "propuesto", "issue": 8}, "b": {"estado": "en_cola", "issue": "9"},
                     "c": {"estado": "propuesto", "issue": None}}}
    assert bl.de_encargos_auto(av, tab, AHORA) == {1, 8, 9}


def test_de_sentry(bl):
    s = {"items": {"A": {"estado": "issue_encargo_pendiente", "issue": {"n": 10}},
                   "B": {"estado": "issue", "issue": {"n": 11}},
                   "C": {"estado": "issue_cerrado", "issue": {"n": 12}, "encargo": "1129-x"},
                   "D": {"estado": "ruido"}}}
    assert bl.de_sentry(s) == {10, 12}


def test_nums_de_prs_por_cuerpo_y_por_rama(bl):
    prs = [{"number": 900, "body": "Closes #11", "headRefName": "x"},
           {"number": 901, "body": "", "headRefName": "hermes/accounts-22"},
           {"number": 902, "body": "nada", "headRefName": "feature/x-33"}]
    assert bl.nums_de_prs(prs, lambda b: bl.ea().refs_al_monorepo(b, {})) == {11, 22}


# ---------------------------------------------------------------- capacidad

def test_capacidad_con_la_regla_de_t(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}, "jerry-4": {"max": 3}, "jerry-5": {"max": 3, "activo": False}}))
    encs = [{"id": "a", "estado": "corriendo", "taller": "jerry-3"},
            {"id": "b", "estado": "corriendo", "app": "accounts"},               # corre en hermes: no resta
            {"id": "c", "estado": "entregando", "taller": "jerry-4"},
            {"id": "d", "estado": "en_cola", "app": "accounts", "titulo": "En producción (accounts): #1"},   # QA: hermes
            {"id": "e", "estado": "en_cola", "app": "conversations", "titulo": "Issue #2"},
            {"id": "f", "estado": "en_cola", "solo_taller": True, "app": "nova"},
            {"id": "g", "estado": "en_cola", "titulo": "Analizar un reel"}]       # sin app: hermes
    libres, total = bl.capacidad(bl.regla_talleres(), encs)
    assert total == 6 and libres == 2   # 6 − 2 en talleres − 2 en cola que van a taller


def test_sin_talleres_prendidos_capacidad_cero(bl):
    assert bl.capacidad(bl.regla_talleres(), []) == (0, 0)
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 2, "activo": False}}))
    assert bl.capacidad(bl.regla_talleres(), []) == (0, 0)


def test_si_t_cambia_el_nombre_no_se_cae_y_no_lanza(bl, capsys):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}}))
    bl.ENCARGO.write_text("# --solo-taller\ndef otro_nombre(d, st):\n    return None\n")
    with pytest.raises(RuntimeError, match="regla de los talleres"):
        bl.regla_talleres()
    r, lanz = _pasada(bl, [_issue(1)])
    assert r == [] and lanz == [] and "no pude leer la regla de los talleres" in capsys.readouterr().out
    bl.ENCARGO.write_text(ENCARGO_FALSO)
    bl.TALLERES_PY.unlink()
    assert _pasada(bl, [_issue(1)])[0] == []


def test_un_error_de_la_regla_con_un_encargo_cuenta_como_ocupado(bl):
    regla = bl.Regla({"jerry-3": {"max": 2}}, lambda d, st: 1 / 0, lambda app, qa: True)
    assert bl.capacidad(regla, [{"id": "x", "estado": "en_cola", "app": "accounts"}]) == (1, 2)


def test_la_cola_de_verificaciones_en_hermes_no_frena_el_backlog(bl):
    """02:05 UTC: «talleres sin lugar libre» con jerry-3 vacío: contaba las «En producción» que se quedan en hermes."""
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}, "jerry-4": {"max": 3}}))
    for k in range(8):
        _encargo(bl, f"v{k}", estado="en_cola", app="accounts", titulo=f"En producción (accounts): #{k}")
    _encargo(bl, "t1", estado="corriendo", taller="jerry-4", app="accounts", titulo="Issue #9")
    _encargo(bl, "t2", estado="corriendo", taller="jerry-4", app="accounts", titulo="Issue #10")
    r, _ = _pasada(bl, [_issue(101), _issue(102), _issue(103)])
    assert len(r) == 3   # 6 − 2 en jerry-4 = 4 libres; las 8 verificaciones se quedan en hermes


# ---------------------------------------------------------------- texto

def test_texto_lleva_la_plantilla_de_encargos_auto_y_la_clave_de_la_promesa(bl):
    c = {"n": 77, "app": "accounts", "regla": "accounts", "bug": True, "creada": AHORA,
         "issue": _issue(77, titulo="[accounts] «algo» {raro}")}
    t = bl.armar_texto(c)
    assert "Issue: https://github.com/Funnelchat20/Funnelchat/issues/77" in t and "backlog de Jerry" in t
    assert "Tu trabajo:" in t and '"clave": "Funnelchat#77"' in t and "hermes/accounts-77" in t
    assert "prioridad máxima" not in t and "no te autoriza a nada" in t and "{raro}" in t
    assert bl.titulo_de(c).startswith("Issue #77 de accounts: ")


# ---------------------------------------------------------------- pasada

def _pasada(bl, issues, caben=40, **kw):
    lanzados = []

    def lanzar_f(c, texto, titulo):
        lanzados.append((c["n"], titulo, texto))
        return f"1130-12000{len(lanzados)}-x"
    r = bl.pasada(ahora=AHORA, issues_f=lambda: issues, prs_f=lambda: [], caben_f=lambda: caben, lanzar_f=lanzar_f,
                  spec_f=lambda n: "", am=FakeAM(), ocupada=lambda n: None, **kw)
    return r, lanzados


def test_sin_talleres_no_lanza_nada(bl):
    r, lanz = _pasada(bl, [_issue(1)])
    assert r == [] and lanz == []


def test_lanza_hasta_el_tope_por_pasada_y_registra(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}, "jerry-4": {"max": 3}}))
    r, lanz = _pasada(bl, [_issue(n, dias=n / 10) for n in range(1, 7)])
    assert [n for n, _ in r] == [1, 2, 3] and len(lanz) == 3
    reg = json.loads(bl.REG.read_text())
    assert set(reg["lanzadas"]) == {"1", "2", "3"} and reg["lanzadas"]["1"][0]["encargo"] == "1130-120001-x"
    assert lanz[0][1].startswith("Issue #1 de accounts")


def test_la_cola_resta_lugares(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}}))
    _encargo(bl, "e1", estado="en_cola", app="accounts", titulo="otra cosa")
    _encargo(bl, "e2", estado="corriendo", taller="jerry-3", titulo="otra")
    r, _ = _pasada(bl, [_issue(1), _issue(2)])
    assert len(r) == 1   # 3 − 1 corriendo en el taller − 1 en cola que va a taller
    _encargo(bl, "e3", estado="en_cola", app="conversations", titulo="más")
    r, _ = _pasada(bl, [_issue(5), _issue(6)])
    assert r == []


def test_claude_con_poco_lugar_frena(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}}))
    assert _pasada(bl, [_issue(1)], caben=9)[0] == []
    assert len(_pasada(bl, [_issue(1), _issue(2)], caben=10)[0]) == 1   # con 10, uno (deja 9 al equipo)


def test_sin_solo_taller_en_encargo_no_lanza(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}}))
    bl.ENCARGO.write_text(ENCARGO_FALSO.replace("--solo-taller", "--otra-cosa"))
    assert _pasada(bl, [_issue(1)])[0] == []


def test_tope_del_dia_e_interruptores(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}}))
    hoy = time.strftime("%Y-%m-%d", time.gmtime(AHORA))
    bl.REG.write_text(json.dumps({"lanzadas": {str(100 + k): [{"fecha": f"{hoy} 01:00", "ts": AHORA - 99999}]
                                               for k in range(bl.MAX_DIA)}}))
    assert _pasada(bl, [_issue(1)])[0] == []
    bl.REG.write_text("{}")
    (bl.STATE / "backlog-off").write_text("")
    assert _pasada(bl, [_issue(1)])[0] == []
    (bl.STATE / "backlog-off").unlink()
    (bl.STATE / "encargos-off").write_text("")
    assert _pasada(bl, [_issue(1)])[0] == []


def test_salta_la_app_que_ningun_taller_acepta(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-5": {"max": 2, "apps": ["nova"]}}))
    r, _ = _pasada(bl, [_issue(1, dias=0.1), _issue(2, app="nova", dias=0.5)])
    assert [n for n, _ in r] == [2]


def test_spec_doble_y_su_interruptor(bl):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}}))
    lanz = []
    bl.pasada(ahora=AHORA, issues_f=lambda: [_issue(1)], prs_f=lambda: [], caben_f=lambda: 40,
              lanzar_f=lambda c, t, ti: lanz.append(t) or "id1", spec_f=lambda n: f"SPEC-DOBLE-{n}\n", am=FakeAM(),
              ocupada=lambda n: None)
    assert "SPEC-DOBLE-1" in lanz[0] and lanz[0].index("SPEC-DOBLE-1") < lanz[0].index("Tu trabajo:")
    (bl.STATE / "backlog-spec-off").write_text("")
    bl.REG.write_text("{}")
    lanz.clear()
    bl.pasada(ahora=AHORA, issues_f=lambda: [_issue(1)], prs_f=lambda: [], caben_f=lambda: 40,
              lanzar_f=lambda c, t, ti: lanz.append(t) or "id1", spec_f=lambda n: f"SPEC-DOBLE-{n}\n", am=FakeAM(),
              ocupada=lambda n: None)
    assert "SPEC-DOBLE" not in lanz[0]


def test_lanzar_arma_el_comando_sin_prioridad_y_solo_taller(bl, monkeypatch):
    vistos = []

    class R:
        returncode, stdout, stderr = 0, "1130-120000-issue-1\n", ""
    monkeypatch.setattr(bl.subprocess, "run", lambda cmd, **kw: vistos.append(cmd) or R())
    c = {"n": 1, "app": "accounts", "regla": "accounts", "bug": True, "creada": AHORA, "issue": _issue(1)}
    assert bl.lanzar(c, "texto", "Issue #1 de accounts: x") == "1130-120000-issue-1"
    cmd = vistos[0]
    assert "--solo-taller" in cmd and "--sin-entrega" in cmd and "--prioridad" not in cmd and "--de-juan" not in cmd
    assert cmd[cmd.index("--clave") + 1] == "backlog:1" and cmd[cmd.index("--app") + 1] == "accounts"
    assert (bl.STATE / "staging" / "encargo-backlog-1.md").read_text() == "texto"


# ---------------------------------------------------------------- plata y acceso (30-nov): terminan en Juan, el backlog no las lanza


def test_plata_por_titulo_etiqueta_o_cuerpo(bl):
    a = _issue(1, titulo="[conversations] Ventas de Hotmart en monedas no reconocidas")
    b = _issue(2, etiquetas=("pagos",))
    c = _issue(3)
    c["body"] = "Al cambiar de plan el cliente queda con el plan anterior."
    d = _issue(4, titulo="[accounts] Error al comprar extras: Tu plan tiene condiciones")
    e = _issue(5)
    e["body"] = "Falla el checkout de la suscripción."
    f = _issue(6)
    f["body"] = "Al guardar la respuesta se duplica."   # «guardar» no es plata ni acceso
    ok, fuera = _filtrar(bl, [a, b, c, d, e, f])
    assert [x["n"] for x in ok] == [6]
    assert all("toca plata" in m for _, m in fuera) and len(fuera) == 5


def test_acceso_por_titulo_y_solo_terminos_tecnicos_en_el_cuerpo(bl):
    a = _issue(1, titulo="[accounts] Login con Google falla")
    b = _issue(2, titulo="[accounts] Los roles de agente ven chats ajenos")
    c = _issue(3)
    c["body"] = "El middleware deja pasar sin permisos."
    d = _issue(4)
    d["body"] = "Pasos: hacer login, abrir el chat y mandar un audio."   # un login de los pasos no la saca
    e = _issue(5, titulo="[accounts] El autor del flujo no aparece")   # «autor» no es auth
    ok, fuera = _filtrar(bl, [a, b, c, d, e])
    assert sorted(x["n"] for x in ok) == [4, 5]
    assert {n for n, m in fuera if "toca acceso" in m} == {1, 2, 3}


def test_la_pasada_pide_el_cuerpo_de_las_issues(bl, monkeypatch):
    bl.TALLERES.write_text(json.dumps({"jerry-3": {"max": 3}}))
    pedidos = []

    def gh_json(*a, **k):
        pedidos.append(a)
        return []
    monkeypatch.setattr(bl, "gh_json", gh_json)
    bl.pasada(ahora=AHORA, caben_f=lambda: 40, lanzar_f=lambda *a: None, spec_f=lambda n: "", am=FakeAM(),
              ocupada=lambda n: None)
    issue_list = next(a for a in pedidos if a[:2] == ("issue", "list"))
    assert "body" in issue_list[-1].split(",")


def test_issue_que_nombra_el_avance_de_un_encargo_vivo(bl):
    _encargo(bl, "1129-210920-seguridad", estado="corriendo", titulo="Seguridad: el enlace…", clave="x")
    (bl.BASE / "1129-210920-seguridad" / "AVANCE.md").write_text("Abrí la issue #1645 y el PR va en la rama hermes/x.")
    _encargo(bl, "viejo", estado="terminado", titulo="otra", terminado_at=AHORA - 5 * 86400)
    (bl.BASE / "viejo" / "AVANCE.md").write_text("issue #7")
    _encargo(bl, "reciente", estado="terminado", titulo="otra", terminado_at=AHORA - 3600)
    (bl.BASE / "reciente" / "ENTREGA.json").write_text('{"texto": "https://github.com/Funnelchat20/Funnelchat/issues/8"}')
    men = bl.mencionadas_por_encargos(bl.estados_encargos(), AHORA)
    assert men == {1645: "1129-210920-seguridad", 8: "reciente"}
    ok, fuera = _filtrar(bl, [_issue(1645), _issue(7), _issue(8)], mencionadas=men)
    assert [c["n"] for c in ok] == [7] and "la nombra el encargo" in dict(fuera)[1645]
