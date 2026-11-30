"""Pruebas de ~/pipeline/sentry-cerrar.py (28-nov, el Centinela cierra en Sentry los errores ya arreglados tras 72 h).
Sin red: GitHub y Sentry son dobles y la escritura en Sentry nunca se hace (se anota). Nunca se lee el token.

    cd ~/pipeline/pruebas/centinela && PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q test_sentry_cerrar.py
(SENTRY_CERRAR=<ruta> para probar otra copia; por defecto, la de esta carpeta o ~/pipeline)
"""
import importlib.util
import json
import os
import sys
import time
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("SENTRY_CERRAR") or next(
    (x for x in (AQUI / "sentry-cerrar.py", Path.home() / "pipeline" / "sentry-cerrar.py") if x.exists()),
    AQUI / "sentry-cerrar.py"))
AHORA = time.time()
H = 3600


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class FakeSentry:
    ORG = "org-prueba"
    API = "https://sentry.invalid/api/0"

    def __init__(self):
        self.issues = {}     # shortId -> issue
        self.releases = {}

    def get(self, path, params=None):
        if "/shortids/" in path:
            short = path.split("/shortids/")[1].strip("/")
            if short not in self.issues:
                raise RuntimeError("404")
            return {"group": self.issues[short]}
        if "/releases/" in path:
            v = path.split("/releases/")[1].strip("/")
            if v not in self.releases:
                raise RuntimeError("404")
            return self.releases[v]
        if "/issues/" in path:
            i = path.rstrip("/").rsplit("/", 1)[-1]
            return next(x for x in self.issues.values() if x["id"] == i)
        raise AssertionError(path)


@pytest.fixture
def sc(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("sentry_cerrar_prueba", str(SCRIPT))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    home = tmp_path / "home"
    st = home / "pipeline" / "state"
    st.mkdir(parents=True)
    for k, v in {"HOME": home, "PIPE": home / "pipeline", "STATE": st, "EST_F": st / "sentry-cerrar.json",
                 "OFF": st / "sentry-cerrar-off", "LEDGER": st / "deploy-ledger.jsonl", "ENCARGOS": home / "encargos",
                 "TOKEN_F": home / ".hermes" / "secretos" / "SENTRY_WRITE_TOKEN",
                 "POLITICA_F": home / "pipeline" / "rollback-policy.yml"}.items():
        monkeypatch.setattr(m, k, v)
    monkeypatch.setattr(m, "SECO", False)
    m.S = FakeSentry()
    monkeypatch.setattr(m, "_sentry", lambda: m.S)
    m.PRS, m.ESCRITO = [], []
    m.GH = []

    def gh_json(*a, timeout=120):
        m.GH.append(a)
        if a[:2] == ("pr", "list"):
            return m.PRS
        if a[:2] == ("issue", "view"):
            return {"title": "", "body": ""}
        if a[0] == "api" and "/compare/" in a[1]:
            return {"status": "ahead"}
        raise AssertionError(f"gh inesperado: {a}")

    monkeypatch.setattr(m, "gh_json", gh_json)

    def escribir(metodo, path, cuerpo):   # la escritura en Sentry: solo se anota
        m.ESCRITO.append((metodo, path, cuerpo))
        return {}

    monkeypatch.setattr(m, "escribir_sentry", escribir)
    monkeypatch.setitem(sys.modules, "hallazgo", types.SimpleNamespace(anotar=lambda *a, **k: None))
    return m


def deploy(m, app, sha, inicio, ref="main"):
    with m.LEDGER.open("a") as f:
        f.write(json.dumps({"repo": f"Funnelchat:{app}", "run_id": int(inicio), "sha": sha, "ref": ref,
                            "inicio": iso(inicio), "fin": iso(inicio + 120), "conclusion": "success",
                            "ambiente": "produccion"}) + "\n")


def pr(n, texto, merged, sha):
    return {"number": n, "title": f"Arreglo {n}", "body": texto, "mergedAt": iso(merged), "mergeCommit": {"oid": sha},
            "closingIssuesReferences": []}


def issue(m, short, proyecto, ultimo, status="unresolved", id_=None):
    i = {"id": id_ or str(7000000000 + len(m.S.issues)), "shortId": short, "title": f"Error {short}",
         "project": {"slug": proyecto}, "status": status, "lastSeen": iso(ultimo), "permalink": f"https://s/{short}"}
    m.S.issues[short] = i
    return i


# ---------------------------------------------------------------- referencias

def test_prefijo_mas_largo_primero(sc):
    assert sc.referencias("arregla CLI-COMMUNITIES-API-1Z y COMMUNITIES-API-2") == [
        ("short", "CLI-COMMUNITIES-API-1Z"), ("short", "COMMUNITIES-API-2")]
    assert sc.proyecto_de_short("CLI-COMMUNITIES-API-1Z") == "cli-communities-api"
    assert sc.proyecto_de_short("CONVERSATIONS-API-GG") == "conversations-api"
    assert sc.proyecto_de_short("CONVERSATIONS-GG") == "conversations"


def test_referencias_por_link_y_sin_falsos(sc):
    t = ("ver https://funnelchat-st.sentry.io/issues/7863643898/ y "
         "https://sentry.io/organizations/funnelchat-st/issues/7863667873/?project=1; XCHAT-12 no; CHAT-12abc no")
    assert sc.referencias(t) == [("id", "7863643898"), ("id", "7863667873")]


def test_verificacion_solo_cuenta_la_misma_frase(sc):
    t = ("Probé CHAT-6B y sigue fallando. CONVERSATIONS-D8 ya no aparece: se puede marcar como resuelto.\n"
         "ACCOUNTS-T también.")
    assert sc.refs_resueltas(t) == [("short", "CONVERSATIONS-D8")]


# ---------------------------------------------------------------- las 72 h

@pytest.mark.parametrize("desde_h,ultimo_h,status,accion", [
    (73, 80, "unresolved", "cerrar"),
    (71, 80, "unresolved", "esperar"),
    (73, 10, "unresolved", "nada"),     # tuvo eventos después del arreglo: el arreglo no alcanzó
    (100, 120, "resolved", "nada"),
    (100, 120, "ignored", "nada"),
])
def test_evaluar_72_h(sc, desde_h, ultimo_h, status, accion):
    c = {"desde": AHORA - desde_h * H, "fuente": "PR #1"}
    i = {"status": status, "lastSeen": iso(AHORA - ultimo_h * H)}
    assert sc.evaluar(("short", "CHAT-1"), c, i, AHORA)[0] == accion


def test_sin_issue_en_sentry_no_hace_nada(sc):
    assert sc.evaluar(("short", "CHAT-1"), {"desde": 0, "fuente": "x"}, {}, AHORA)[0] == "nada"


# ---------------------------------------------------------------- de dónde sale «en producción»

def test_el_arreglo_llega_con_el_primer_deploy_que_trae_el_merge(sc):
    deploy(sc, "conversations", "a" * 40, AHORA - 100 * H)      # antes del merge: no cuenta
    deploy(sc, "conversations", "b" * 40, AHORA - 90 * H)
    deploy(sc, "conversations", "c" * 40, AHORA - 80 * H)
    led = [json.loads(x) for x in sc.LEDGER.read_text().splitlines()]
    d = sc.deploy_con("conversations", "m" * 40, AHORA - 95 * H, led, {})
    assert d[1] == "b" * 40 and abs(d[0] - (AHORA - 90 * H + 120)) < 1
    assert sc.deploy_con("accounts", "m" * 40, AHORA - 95 * H, led, {}) is None


# ---------------------------------------------------------------- la corrida

def _mundo(sc):
    deploy(sc, "conversations", "b" * 40, AHORA - 90 * H)
    sc.PRS = [pr(500, "Arregla CONVERSATIONS-API-9R (null en el chat)", AHORA - 95 * H, "m" * 40),
              pr(501, "Arregla CHAT-6B", AHORA - 95 * H, "n" * 40)]
    issue(sc, "CONVERSATIONS-API-9R", "conversations-api", AHORA - 96 * H)
    issue(sc, "CHAT-6B", "chat", AHORA - 2 * H)          # volvió a pasar después del arreglo


def test_cierra_solo_lo_que_cumple_y_una_vez(sc):
    _mundo(sc)
    sc.corrida(False)
    puts = [x for x in sc.ESCRITO if x[0] == "PUT"]
    assert len(puts) == 1 and puts[0][1].endswith(f"?id={sc.S.issues['CONVERSATIONS-API-9R']['id']}")
    assert puts[0][2] == {"status": "resolved", "statusDetails": {}}
    assert any(x[0] == "POST" and "comments" in x[1] and "PR #500" in x[2]["text"] for x in sc.ESCRITO)
    st = json.loads(sc.EST_F.read_text())
    assert [v["short"] for v in st["cerrados"].values()] == ["CONVERSATIONS-API-9R"]
    n = len(sc.ESCRITO)
    sc.corrida(False)
    assert len(sc.ESCRITO) == n                        # no lo vuelve a cerrar


def test_resuelto_en_la_release_si_sentry_la_tiene(sc):
    deploy(sc, "conversations", "b" * 40, AHORA - 90 * H)
    sc.PRS = [pr(502, "Arregla CHAT-F", AHORA - 95 * H, "m" * 40)]
    issue(sc, "CHAT-F", "chat", AHORA - 96 * H)
    sc.S.releases["b" * 40] = {"projects": [{"slug": "chat"}]}
    sc.corrida(False)
    put = next(x for x in sc.ESCRITO if x[0] == "PUT")
    assert put[2]["statusDetails"] == {"inRelease": "b" * 40}


def test_tope_de_cierres_por_corrida(sc, monkeypatch):
    monkeypatch.setattr(sc, "MAX_CIERRES", 2)
    deploy(sc, "conversations", "b" * 40, AHORA - 90 * H)
    sc.PRS = [pr(600 + k, f"Arregla CHAT-{k}A", AHORA - 95 * H, "m" * 40) for k in range(5)]
    for k in range(5):
        issue(sc, f"CHAT-{k}A", "chat", AHORA - 96 * H)
    sc.corrida(False)
    assert sum(1 for x in sc.ESCRITO if x[0] == "PUT") == 2


def test_en_seco_no_escribe_en_sentry_ni_en_el_estado(sc, capsys):
    _mundo(sc)
    sc.corrida(True)
    assert sc.ESCRITO == [] and not sc.EST_F.exists()
    assert "cerraría CONVERSATIONS-API-9R" in capsys.readouterr().out


def test_sin_token_main_corre_en_seco(sc, monkeypatch, capsys):
    _mundo(sc)
    monkeypatch.setattr(sys, "argv", ["sentry-cerrar.py"])
    assert not sc.TOKEN_F.exists()
    assert sc.main() == 0
    assert sc.ESCRITO == [] and not sc.EST_F.exists()
    assert "solo listo lo que cerraría" in capsys.readouterr().out


def test_interruptor_off(sc, monkeypatch):
    _mundo(sc)
    sc.OFF.write_text("")
    monkeypatch.setattr(sys, "argv", ["sentry-cerrar.py"])
    assert sc.main() == 0 and sc.GH == [] and sc.ESCRITO == []


def test_el_token_solo_se_lee_al_escribir(sc):
    import ast
    arbol = ast.parse(SCRIPT.read_text())
    usos = [f.name for f in ast.walk(arbol) if isinstance(f, ast.FunctionDef)
            and any(isinstance(n, ast.Attribute) and n.attr == "read_text" and isinstance(n.value, ast.Name)
                    and n.value.id == "TOKEN_F" for n in ast.walk(f))]
    assert usos == ["escribir_sentry"]
