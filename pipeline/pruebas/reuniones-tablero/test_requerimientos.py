"""Pruebas de requerimientos.py (tablero de requerimientos de las reuniones), sin red: GitHub, Discord y specs.json son
falsos. REQUERIMIENTOS_PY=<ruta> para probar otra copia. Las reuniones y los requerimientos son inventados."""
import fcntl
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("REQUERIMIENTOS_PY") or AQUI / "requerimientos.py")
CAMPOS = {"id", "reunion", "titulo", "problema", "app", "tipo", "prioridad", "pedido_por", "citas", "falta_definir", "estado",
          "decidido_por", "decidido_at", "motivo", "issue", "pr", "historial"}
RID = "1117-181502-notas-review-quincenal-avances-y-met"
RID2 = "1118-160422-notas-revision-semanal-de-metricas"


def req(titulo, estado="pendiente", propuesta="spec", **kw):
    return {"titulo": titulo, "problema": f"Se necesita {titulo.lower()} para los clientes.", "pedido_por": "hablante A",
            "prioridad": "Alta", "citas": ["[00:12:30] lo necesitamos ya", "[00:13:00] sí", "[00:14:00] dale", "[00:15:00] otra"],
            "falta_definir": "el texto exacto", "estado": estado, "evidencia": "no está en origin/main",
            "propuesta": propuesta, **kw}


REQS1 = [req("Entrega de enlaces por tandas", estado="en_roadmap"),
         req("Si el dispositivo se desconecta, seguir el envío", propuesta="aclarar"),
         req("Pantalla de lista negra", estado="resuelto"),
         req("Bajar los errores diarios", propuesta="aclarar"),
         req("NOA/Nova: corregir el voto negativo", propuesta="aclarar", app="nova", tipo="bug"),
         req("Restringir permisos de índices", propuesta="anotar"),
         req("Algo que ya tiene issue", estado="con_issue")]


class FakeFD:
    def __init__(self, specs=None):
        self.specs = specs or {}
        self.posts, self.cambios = [], []

    def leer(self, nombre):
        assert nombre == "specs"
        return {"specs": json.loads(json.dumps(self.specs))}

    def actualizar_spec(self, clave, **campos):
        self.cambios.append((clave, campos))
        self.specs.setdefault(clave, {}).update(campos)

    def post(self, hilo, texto, **k):
        self.posts.append((hilo, texto))


class FakeGH:
    def __init__(self, issues=None, prs=None, vista=None):
        self.issues, self.prs, self.vista = issues or {}, prs or [], vista or {}
        self.calls = []

    def __call__(self, *a, timeout=60):
        self.calls.append(a)
        if a[:2] == ("issue", "view"):
            return self.issues[int(a[2])]
        if a[:2] == ("pr", "list"):
            return self.prs
        if a[:2] == ("pr", "view"):
            return self.vista[int(a[2])]
        raise AssertionError(f"llamada inesperada a gh: {a}")


@pytest.fixture
def m(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("requerimientos_bajo_prueba", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    st = tmp_path / "state"
    st.mkdir()
    reu = tmp_path / "reuniones"
    reu.mkdir()
    for k, v in {"HOME": tmp_path, "STATE": st, "REUNIONES": reu, "REG_F": st / "requerimientos-tablero.json",
                 "LOCK_F": st / "requerimientos-tablero.lock", "OFF_F": st / "requerimientos-off",
                 "PROD_F": st / "produccion.jsonl", "ENCARGOS_AUTO_F": st / "encargos-auto.json", "SECO": False}.items():
        monkeypatch.setattr(mod, k, v)
    mod.logs = []
    monkeypatch.setattr(mod, "log", lambda s: mod.logs.append(s))

    def prohibido(*a, **k):
        raise AssertionError("subprocess.run no se puede llamar en las pruebas")
    monkeypatch.setattr(mod.subprocess, "run", prohibido)
    return mod


def reunion(m, rid, reqs, titulo="Review Quincenal: Avances y Métricas", fecha="17 nov 2026", viejo=False, fuente=None):
    d = m.REUNIONES / rid
    d.mkdir()
    (d / "notas-gemini.txt").write_text(f"Notas de Gemini de la reunión «{titulo}» ({fecha}). Las generó Google Meet.\n")
    if fuente:
        (d / "fuente.json").write_text(json.dumps(fuente))
    f = d / "requerimientos.json"
    f.write_text(json.dumps({"titulo": "tema", "resumen": "…", "decisiones": [], "requerimientos": reqs}, ensure_ascii=False))
    if viejo:
        t = time.mktime(time.strptime("2026-10-15", "%Y-%m-%d"))
        os.utime(f, (t, t))
    return d


def registro(m):
    return json.loads(m.REG_F.read_text())


def correr(m, gh=None, fd=None, argv=()):
    return m.main(list(argv), gh_f=gh or FakeGH(), fd=fd or FakeFD())


# ---------------------------------------------------------------- ingesta

def test_ingesta_crea_propuestos_con_el_contrato(m):
    reunion(m, RID, REQS1)
    assert correr(m) == 0
    reg = registro(m)
    assert reg["version"] == 1
    items = reg["items"]
    assert sorted(it["titulo"] for it in items.values()) == sorted(
        r["titulo"] for r in REQS1 if r["estado"] in ("pendiente", "en_roadmap"))
    for iid, it in items.items():
        assert set(it) == CAMPOS and it["id"] == iid and len(iid) == 16
        assert it["reunion"] == {"id": RID, "titulo": "Review Quincenal: Avances y Métricas", "fecha": "2026-11-17",
                                 "fuente": "gemini"}
        assert it["estado"] == "propuesto" and it["prioridad"] == "alta" and len(it["citas"]) == 3
        assert it["issue"] is None and it["pr"] is None and it["decidido_por"] is None
        assert it["tipo"] in ("feature", "mejora", "bug", "otro")
        assert it["historial"][0]["por"] == "po" and isinstance(it["historial"][0]["ts"], int)
    nova = items[m.id_req(RID, "NOA/Nova: corregir el voto negativo")]
    assert nova["app"] == "nova" and nova["tipo"] == "bug"


def test_id_estable_y_normalizado(m):
    a = m.id_req(RID, "Lista negra: pantalla y carga")
    assert a == m.id_req(RID, "  lista NEGRA — pantalla y cárga!! ") and a != m.id_req(RID2, "Lista negra: pantalla y carga")
    assert len(a) == 16 and int(a, 16) >= 0


def test_no_pisa_decisiones_ni_ediciones(m):
    reunion(m, RID, REQS1)
    correr(m)
    reg = registro(m)
    iid = m.id_req(RID, REQS1[1]["titulo"])
    reg["items"][iid].update(estado="descartado", titulo="editado por Ana", motivo="no va", decidido_por="ana")
    m.REG_F.write_text(json.dumps(reg))
    correr(m)
    it = registro(m)["items"][iid]
    assert it["estado"] == "descartado" and it["titulo"] == "editado por Ana" and it["motivo"] == "no va"
    assert len(registro(m)["items"]) == len(reg["items"])


def test_viejas_omitidas_y_privadas_no_entran(m):
    reunion(m, "1015-200020-qqe-bcde-fge", [req("De octubre")], viejo=True)
    d = reunion(m, "1118-1-omitida", [req("Omitida")])
    (d / "omitida.json").write_text("{}")
    reunion(m, "1118-2-uno-a-uno", [req("Privada")], titulo="1:1 Ana y Juan")
    reunion(m, "1118-3-roto", [])
    (m.REUNIONES / "1118-3-roto" / "requerimientos.json").write_text("{roto")
    correr(m)
    assert not m.REG_F.exists() or registro(m)["items"] == {}


def test_fuente_json_manda(m):
    reunion(m, RID2, [req("Avisar al cancelar Starter")], fuente={"fuente": "transcripcion", "titulo": "Semanal", "fecha": "2026-11-18"})
    correr(m)
    it = next(iter(registro(m)["items"].values()))
    assert it["reunion"] == {"id": RID2, "titulo": "Semanal", "fecha": "2026-11-18", "fuente": "transcripcion"}


@pytest.mark.parametrize("r, app", [
    ({"titulo": "x", "app": "conversations"}, "conversations"),
    ({"titulo": "x", "app": "wha-link"}, "whalinks"),
    ({"titulo": "x", "app": "no-existe", "problema": "Avisar a los clientes Starter al cancelar la suscripción"}, "accounts"),
    ({"titulo": "NOA/Nova: corregir lo del voto negativo"}, "nova"),
    ({"titulo": "Que Nova conteste en el chat"}, None),                  # dos candidatas: decide Ana
    ({"titulo": "Algo sin pistas", "evidencia": "ver apps/stats/src/x.ts"}, "stats"),
    ({"titulo": "Algo sin pistas", "evidencia": "accounts#12 y conversations#3"}, None),
    ({"titulo": "Algo sin pistas"}, None),
])
def test_app(m, r, app):
    assert m.app_de(r) == app


@pytest.mark.parametrize("r, tipo", [
    ({"titulo": "x", "tipo": "mejora"}, "mejora"),
    ({"titulo": "El botón no funciona en Safari"}, "bug"),
    ({"titulo": "Mejorar el mensaje de error"}, "mejora"),
    ({"titulo": "Pantalla nueva de lista negra"}, "feature"),
])
def test_tipo(m, r, tipo):
    assert m.tipo_de(r) == tipo


# ---------------------------------------------------------------- estados desde GitHub

def en_cola(m, n=600, estado="en_cola", **kw):
    reunion(m, RID, [req("Exportar el tablero")])
    correr(m)
    reg = registro(m)
    iid = next(iter(reg["items"]))
    reg["items"][iid].update(estado=estado, issue=n, app="conversations", decidido_por="ana@x", decidido_at=1795000000, **kw)
    m.REG_F.write_text(json.dumps(reg))
    return iid


def issue(n=600, state="OPEN", cierran=()):
    return {"number": n, "state": state, "url": f"https://github.com/Funnelchat20/Funnelchat/issues/{n}",
            "closedByPullRequestsReferences": [{"number": x} for x in cierran]}


def test_pr_abierto_pasa_a_en_desarrollo_y_despues_a_produccion(m):
    iid = en_cola(m)
    gh = FakeGH(issues={600: issue(cierran=[601])}, vista={601: {"number": 601, "state": "OPEN", "mergedAt": None,
                                                                  "url": "https://github.com/Funnelchat20/Funnelchat/pull/601"}})
    correr(m, gh)
    it = registro(m)["items"][iid]
    assert it["estado"] == "en_desarrollo" and it["pr"] == 601 and it["historial"][-1]["accion"] == "en_desarrollo"
    gh.vista[601].update(state="MERGED", mergedAt="2026-11-18T20:00:00Z")
    correr(m, gh)
    assert registro(m)["items"][iid]["estado"] == "en_desarrollo"     # mergeado pero sin despliegue
    m.PROD_F.write_text(json.dumps({"evento": "verificado", "pr": "https://github.com/Funnelchat20/Funnelchat/pull/601"}) + "\n"
                        + json.dumps({"evento": "produccion", "pr": "https://github.com/Funnelchat20/Funnelchat/pull/601/",
                                      "issues": []}) + "\n")
    correr(m, gh)
    it = registro(m)["items"][iid]
    assert it["estado"] == "en_produccion" and it["pr"] == 601
    n = len(gh.calls)
    correr(m, gh)
    assert len(gh.calls) == n            # en_produccion ya no se consulta


def test_produccion_por_la_clave_del_issue(m):
    iid = en_cola(m)
    pr = {"number": 700, "state": "MERGED", "mergedAt": "x", "url": "https://github.com/Funnelchat20/Funnelchat/pull/700",
          "body": "Arreglo.\n\nCloses #600", "title": "[conversations] exportar", "headRefName": "feat/x"}
    m.PROD_F.write_text(json.dumps({"evento": "produccion", "pr": "otro", "issues": ["Funnelchat#600"]}) + "\n")
    correr(m, FakeGH(issues={600: issue(state="CLOSED")}, prs=[pr]))
    assert registro(m)["items"][iid]["estado"] == "en_produccion"


def test_solo_cuenta_un_pr_que_nombra_ese_issue(m):
    iid = en_cola(m)
    prs = [{"number": 1, "state": "OPEN", "url": "u1", "body": "Closes #6000", "title": "", "headRefName": "x"},
           {"number": 2, "state": "OPEN", "url": "u2", "body": "ver #600 (relacionado)", "title": "", "headRefName": "x"},
           {"number": 3, "state": "CLOSED", "url": "u3", "body": "Fixes #600", "title": "", "headRefName": "x"}]
    correr(m, FakeGH(issues={600: issue()}, prs=prs))
    assert registro(m)["items"][iid]["estado"] == "en_cola"
    prs.append({"number": 4, "state": "OPEN", "url": "u4", "body": "", "title": "", "headRefName": "hermes/conversations-600"})
    correr(m, FakeGH(issues={600: issue()}, prs=prs))
    assert registro(m)["items"][iid]["pr"] == 4


def test_compare_and_set_no_pisa_lo_que_cambio_el_puente(m):
    iid = en_cola(m)
    reg = registro(m)
    foto = m.foto_sync(reg)
    gh = FakeGH(issues={600: issue(cierran=[601])}, vista={601: {"number": 601, "state": "OPEN", "url": "u"}})
    cambios = m.consultar(foto, gh, prod=(set(), set()))
    assert iid in cambios
    reg["items"][iid]["estado"] = "descartado"     # mientras tanto, el puente (otra decisión)
    assert m.aplicar(reg, cambios, 1) == 0 and reg["items"][iid]["estado"] == "descartado"


def test_issue_cerrado_sin_pr_solo_se_anota_una_vez(m):
    iid = en_cola(m)
    gh = FakeGH(issues={600: issue(state="CLOSED")})
    correr(m, gh)
    correr(m, gh)
    it = registro(m)["items"][iid]
    assert it["estado"] == "en_cola" and [h["accion"] for h in it["historial"]].count("issue_cerrado") == 1


def test_issue_como_texto_tambien_se_sigue(m):
    iid = en_cola(m, n="600")
    correr(m, FakeGH(issues={600: issue(cierran=[601])}, vista={601: {"number": 601, "state": "OPEN", "url": "u"}}))
    assert registro(m)["items"][iid]["estado"] == "en_desarrollo"


def test_encargo_de_encargos_auto_en_el_historial(m):
    iid = en_cola(m)
    m.ENCARGOS_AUTO_F.write_text(json.dumps({"Funnelchat#600": {"encargo": "1118-req-600", "fuente": "requerimientos"}}))
    gh = FakeGH(issues={600: issue()})
    correr(m, gh)
    correr(m, gh)
    h = registro(m)["items"][iid]["historial"]
    assert [x["accion"] for x in h].count("encargo") == 1 and "1118-req-600" in h[-1]["detalle"]


# ---------------------------------------------------------------- specs de antes

def test_specs_de_reunion_pendientes_se_retiran_con_un_aviso(m):
    reunion(m, RID, REQS1)
    # numeración del runner: pendiente y spec/aclarar -> 1: «Si el dispositivo…», 2: «Bajar…», 3: «NOA/Nova…»
    fd = FakeFD({f"reunion:{RID}-1": {"status": "aprobar", "thread": "th1"},
                 f"reunion:{RID}-2": {"status": "aclarar"},
                 f"reunion:{RID}-3": {"status": "aprobada", "thread": "th3"},
                 "Funnelchat#5": {"status": "aprobar", "thread": "th5"}})
    correr(m, fd=fd)
    assert fd.specs[f"reunion:{RID}-1"]["status"] == "descartada" and fd.specs[f"reunion:{RID}-1"]["tablero"]
    assert fd.specs[f"reunion:{RID}-2"]["status"] == "descartada"
    assert fd.specs[f"reunion:{RID}-3"]["status"] == "aprobada" and fd.specs["Funnelchat#5"]["status"] == "aprobar"
    assert fd.posts == [("th1", m.AVISO_SPEC)]
    items = registro(m)["items"]
    it1 = items[m.id_req(RID, REQS1[1]["titulo"])]
    assert it1["estado"] == "propuesto" and it1["historial"][-1]["accion"] == "spec_retirada"
    it3 = items[m.id_req(RID, REQS1[4]["titulo"])]
    assert it3["estado"] == "aprobado" and it3["decidido_por"] == "Juan (#specs-fischer)"
    # el PO volvió a publicar la 1 (estaba en «po»): se retira otra vez, sin repetir el aviso ni el historial
    fd.specs[f"reunion:{RID}-1"]["status"] = "aprobar"
    correr(m, fd=fd)
    assert fd.posts == [("th1", m.AVISO_SPEC)] and fd.specs[f"reunion:{RID}-1"]["status"] == "descartada"
    h = registro(m)["items"][m.id_req(RID, REQS1[1]["titulo"])]["historial"]
    assert [x["accion"] for x in h].count("spec_retirada") == 1


def test_lo_que_decidio_juan_no_pisa_a_ana(m):
    reunion(m, RID, REQS1)
    correr(m)
    reg = registro(m)
    iid = m.id_req(RID, REQS1[1]["titulo"])
    reg["items"][iid].update(estado="en_cola", issue=601, decidido_por="ana")
    m.REG_F.write_text(json.dumps(reg))
    fd = FakeFD({f"reunion:{RID}-1": {"status": "descartada", "motivo": "Juan la descartó en Discord"}})
    correr(m, FakeGH(issues={601: issue(601)}), fd=fd)
    assert registro(m)["items"][iid]["estado"] == "en_cola"


# ---------------------------------------------------------------- interruptor, seco, lock y registro roto

def test_seco_no_escribe_ni_avisa(m):
    reunion(m, RID, REQS1)
    fd = FakeFD({f"reunion:{RID}-1": {"status": "aprobar", "thread": "th1"}})
    assert correr(m, fd=fd, argv=["--seco"]) == 0
    assert not m.REG_F.exists() and fd.cambios == [] and fd.posts == []
    assert any("retiraría" in x for x in m.logs) and any("nuevo" in x for x in m.logs)


def test_apagado(m):
    reunion(m, RID, REQS1)
    m.OFF_F.touch()
    fd = FakeFD({f"reunion:{RID}-1": {"status": "aprobar", "thread": "th1"}})
    correr(m, gh=FakeGH(), fd=fd)
    assert not m.REG_F.exists() and fd.cambios == []


def test_registro_roto_no_se_pisa(m):
    reunion(m, RID, REQS1)
    m.REG_F.write_text("{roto")
    assert correr(m) == 1 and m.REG_F.read_text() == "{roto"


def test_respeta_el_lock_del_puente(m, monkeypatch):
    reunion(m, RID, REQS1)
    monkeypatch.setattr(m, "LOCK_ESPERA_S", 0.3)
    with m.LOCK_F.open("a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        assert correr(m) == 1
    assert not m.REG_F.exists()
    assert correr(m) == 0 and m.REG_F.exists()
