"""Pruebas del rollback automático del Centinela (28-nov): ~/pipeline/centinela-rollback.py y su política
~/pipeline/rollback-policy.yml. Sin red: GitHub, Sentry, externos y los avisos son dobles; git es un repo de juguete en
tmp_path (diffs, migraciones, PRs y el workflow en el sha de destino son de verdad). Ningún rollback real.

    cd ~/pipeline/pruebas/centinela && PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q
(CENTINELA_ROLLBACK=<ruta> y ROLLBACK_POLICY=<ruta> para probar otras copias; por defecto, las de esta carpeta o ~/pipeline)
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent


def _ruta(var, nombre):
    return Path(os.environ.get(var) or next((x for x in (AQUI / nombre, Path.home() / "pipeline" / nombre) if x.exists()),
                                            AQUI / nombre))


SCRIPT = _ruta("CENTINELA_ROLLBACK", "centinela-rollback.py")
POLITICA = _ruta("ROLLBACK_POLICY", "rollback-policy.yml")
_RUN = subprocess.run
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}
AHORA = time.time()
WF = """name: conversations · Deploy
on:
  workflow_dispatch:
    inputs:
      environment: {type: choice, options: [staging, production]}
      backend: {type: boolean}
      conversations: {type: boolean}
      chat: {type: boolean}
"""
CTRL = "apps/conversations/back/app/Modules/Chat/ChatController.php"
JOBS = {"backend": "deploy-backend", "chat": "deploy-frontend-app (chat)", "conversations": "deploy-frontend-app (conversations)"}


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _git(repo, *a):
    return _RUN(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()


def commit(repo, archivos, msg):
    for f, txt in archivos.items():
        p = repo / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


class FakeGH:
    """gh falso: corridas y sus jobs, PRs, tags y workflow_dispatch (anotados, nunca de verdad)."""

    def __init__(self):
        self.llamadas, self.tags, self.disparos = [], {}, []
        self.jobs, self.prs, self.runs, self.abiertos = {}, {}, [], []

    def __call__(self, *a, timeout=90):
        self.llamadas.append(a)
        if a[:3] == ("api", "-X", "POST") and a[3].endswith("/git/refs"):
            ref = next(x for x in a if str(x).startswith("ref=")).split("=", 1)[1]
            self.tags[ref.rsplit("/", 1)[-1]] = next(x for x in a if str(x).startswith("sha=")).split("=", 1)[1]
            return "{}"
        if a[:2] == ("workflow", "run"):
            self.disparos.append(a)
            return ""
        if a[:2] == ("run", "view"):
            return json.dumps({"jobs": [{"name": n, "conclusion": "success"} for n in self.jobs.get(int(a[2]), [])]})
        if a[:2] == ("run", "list"):
            return json.dumps(self.runs)
        if a[:2] == ("pr", "view"):
            return json.dumps(self.prs.get(int(a[2]), {}))
        if a[:2] == ("pr", "list"):
            return json.dumps(self.abiertos)
        if a[0] == "api" and "/deployments?" in a[1]:
            return "[]"
        raise AssertionError(f"gh inesperado: {a}")

    def escrituras(self):
        return [a for a in self.llamadas if a[:2] == ("workflow", "run") or (a[:3] == ("api", "-X", "POST"))]


@pytest.fixture
def cr(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("centinela_rollback_prueba", str(SCRIPT))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    home = tmp_path / "home"
    pipe, st = home / "pipeline", home / "pipeline" / "state"
    st.mkdir(parents=True)
    rutas = {"HOME": home, "PIPE": pipe, "STATE": st, "SCRIPTS": home / ".hermes" / "scripts",
             "POLITICA_F": POLITICA, "EST_F": st / "centinela-rollback.json", "FRENOS": st / "rollback-frenos",
             "OFF": st / "centinela-rollback-off", "AUTO_OFF": st / "rollback-auto-off", "LEDGER": st / "deploy-ledger.jsonl",
             "INCIDENTES": st / "incidentes.jsonl", "QA_POST_F": st / "qa-postdeploy.jsonl", "PASADA": st / "pasada-prs.json",
             "VIGIA_F": st / "vigia-prod.json", "ALARMAS_F": st / "centinela-alarmas.json",
             "CENTINELA_F": st / "centinela.json", "RUIDO_F": home / ".hermes" / "state" / "sentry_ruido_conocido.json",
             "VIGIA_LOG": pipe / "logs" / "vigia-prod.log", "ENCARGOS": home / "encargos",
             "CLON_RO": tmp_path / "repo", "CLON": tmp_path / "repo", "WT": tmp_path / "wt"}
    for k, v in rutas.items():
        monkeypatch.setattr(m, k, v)
    monkeypatch.setattr(m, "SECO", False)
    m.SALIDA.clear()

    # el repo de juguete: A (base) → B (#101 toca el controlador) → M (#102 trae una migración)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    m.A = commit(repo, {".github/workflows/conversations-deploy.yml": WF, CTRL: "<?php // v1\n",
                        "apps/conversations/front/chat/src/App.tsx": "v1\n", "packages/ui/x.ts": "v1\n"}, "base")
    m.B = commit(repo, {CTRL: "<?php // v2\n"}, "Arreglo del chat (#101)")
    m.M = commit(repo, {"apps/conversations/back/database/migrations/2026_11_28_000000_x.php": "<?php\n"},
                 "Columna nueva (#102)")

    def run_guard(args, *a, **k):   # solo git sobre el repo de juguete y el encargo.py falso
        txt = " ".join(map(str, args))
        if (args[0] == "git" and str(tmp_path) in txt) or (args[0] == "python3" and str(pipe) in txt):
            return _RUN(args, *a, **k)
        raise AssertionError(f"subprocess inesperado: {args}")

    def popen_guard(*a, **k):
        raise AssertionError(f"Popen inesperado: {a}")

    monkeypatch.setattr(m, "subprocess", types.SimpleNamespace(run=run_guard, Popen=popen_guard, DEVNULL=subprocess.DEVNULL,
                                                               PIPE=subprocess.PIPE))
    m.GH = FakeGH()
    monkeypatch.setattr(m, "gh", m.GH)
    m.AVISOS = []
    monkeypatch.setattr(m, "avisar_juan", lambda t: m.AVISOS.append(t))
    m.EXTERNOS = []
    monkeypatch.setattr(m, "_externos", lambda: types.SimpleNamespace(en=lambda t, fin, texto, repo: list(m.EXTERNOS)))
    m.POL = m.cargar_politica(POLITICA)
    return m


# ---------------------------------------------------------------- ayudas

def ledger(m, run, sha, inicio, fin, ref="main", partes=("backend",), app="conversations", concl="success"):
    m.GH.jobs[run] = [JOBS[p] for p in partes] + ["marcar-produccion"]
    e = {"repo": f"Funnelchat:{app}", "run_id": run, "sha": sha, "ref": ref, "inicio": iso(inicio), "fin": iso(fin),
         "conclusion": concl, "ambiente": "produccion"}
    with m.LEDGER.open("a") as f:
        f.write(json.dumps(e) + "\n")
    return m.deploy_de_ledger(e)


def mundo(m, sha=None, partes=("backend",), hace_min=20):
    """P (deploy anterior, sha A, backend y chat) y D (sha B por defecto, sale hace `hace_min`)."""
    P = ledger(m, 1, m.A, AHORA - 2 * 86400, AHORA - 2 * 86400 + 180, partes=("backend", "chat"))
    D = ledger(m, 2, sha or m.B, AHORA - hace_min * 60, AHORA - (hace_min - 3) * 60, partes=partes)
    return P, D


def issue(D, short="CONVERSATIONS-API-AB", proyecto="conversations-api", despues_min=2, eventos=40, usuarios=0,
          ultimo_hace_s=60, texto="ErrorException: Undefined array key \"chat\"", frames=None, **extra):
    c = {"id": str(abs(hash(short)) % 10 ** 10), "short": short, "proyecto": proyecto, "titulo": texto, "texto": texto,
         "nivel": "error", "categoria": "error", "primero": D["fin"] + despues_min * 60, "eventos": eventos,
         "usuarios": usuarios, "ultimo": AHORA - ultimo_hace_s, "link": f"https://sentry/{short}",
         "frames": [f"/app/Modules/Chat/ChatController.php:55 store"] if frames is None else frames,
         "handled": "no", "mecanismo": "generic"}
    c.update(extra)
    return c


def ctx_base(m, **extra):
    c = {"externos_en": lambda t, fin, texto, repo: list(m.EXTERNOS), "ruido": set(), "reanudados": {}, "gracia": 0,
         "frenos": {}, "ultimos": {}, "en_curso": {}, "fallidos": {}, "auto": True}
    c.update(extra)
    return c


def evaluar(m, D, hist, issues=(), vigia=None, alarmas=None, qa=(), qa_post=(), ahora=None, st=None, **extra):
    ahora = ahora or AHORA
    st = st if st is not None else {"runs": {}}
    pol = m.POL
    svc = m.app_de_servicio(pol)
    fuentes = {"sentry": lambda D_, cfg: [dict(c) for c in issues],
               "vigia": lambda D_, cfg: m.senales_vigia(D_, cfg, vigia or {"_ultima": ahora}, pol, ahora, svc),
               "alarmas": lambda D_, cfg: m.senales_alarmas(D_, cfg, alarmas or {}, pol),
               "qa": list(qa), "qa_post": list(qa_post)}
    return m.evaluar(st, pol, D, hist, ahora, ctx_base(m, **extra), fuentes)


# ---------------------------------------------------------------- atribución

def test_issue_con_frames_en_lo_que_cambio_el_deploy_hace_rollback(cr):
    P, D = mundo(cr)
    dec, ctx = evaluar(cr, D, [P, D], [issue(D)])
    assert dec["accion"] == "rollback", dec["motivo"]
    assert ctx["objetivos"] == {cr.A: ["backend"]}
    assert dec["senales"][0]["archivos"] == [CTRL]
    assert [n for n, _, _ in ctx["prs"]] == [101]


def test_frames_en_otro_archivo_no_son_atribuibles(cr):
    P, D = mundo(cr)
    dec, _ = evaluar(cr, D, [P, D], [issue(D, frames=["/app/Modules/Otro/Otro.php:10 x"])])
    assert dec["accion"] == "nada"
    assert any("frames" in mot for _, mot in dec["descartes"])


def test_issue_de_antes_del_deploy_o_de_otra_app_no_cuenta(cr):
    P, D = mundo(cr)
    viejo = issue(D, despues_min=-10)
    ajeno = issue(D, short="ACCOUNTS-API-1", proyecto="accounts-api")
    tarde = issue(D, despues_min=cr.POL["ventana_min"] + 5)
    dec, _ = evaluar(cr, D, [P, D], [viejo, ajeno, tarde])
    assert dec["accion"] == "nada" and dec["motivo"] == "sin señales" and not dec["descartes"]


def test_un_front_que_no_cambio_no_se_atribuye(cr):
    P, D = mundo(cr)   # D solo sacó backend
    c = issue(D, short="CHAT-1", proyecto="chat", frames=["app:///src/App.tsx:3 x"], usuarios=9)
    dec, _ = evaluar(cr, D, [P, D], [c])
    assert dec["accion"] == "nada"


@pytest.mark.parametrize("frames,esperado", [
    (["/app/Modules/Chat/ChatController.php:55 store"], [CTRL]),
    (["/var/task/app/Modules/Chat/ChatController.php:1 x"], [CTRL]),
    (["/app/vendor/laravel/framework/src/Modules/Chat/ChatController.php:1 x"], []),
    (["ChatController.php:55 store"], []),                     # un solo componente: demasiado ambiguo
    (["=> ErrorException: algo"], []),
    (["app:///assets/index-AbC123xy.js:1 x"], []),             # bundle con hash: no dice qué archivo
])
def test_frames_en(cr, frames, esperado):
    assert cr.frames_en(frames, [CTRL, "apps/conversations/front/chat/src/App.tsx"]) == esperado


# ---------------------------------------------------------------- migraciones

def test_migracion_entre_el_sha_anterior_y_el_nuevo_lo_impide(cr):
    P, D = mundo(cr, sha=cr.M)
    dec, ctx = evaluar(cr, D, [P, D], [issue(D)])
    assert dec["accion"] == "juan" and "migraciones" in dec["motivo"] and "2026_11_28_000000_x.php" in dec["motivo"]
    assert ctx["migraciones"]


def test_migracion_en_packages_tambien_lo_impide(cr):
    repo = cr.CLON_RO
    _git(repo, "checkout", "-q", cr.B)
    s = commit(repo, {"packages/platform-gate/database/migrations/2026_x.php": "<?php\n", CTRL: "<?php // v3\n"},
               "Paquete (#103)")
    P, D = mundo(cr, sha=s)
    dec, _ = evaluar(cr, D, [P, D], [issue(D)])
    assert dec["accion"] == "juan" and "migraciones" in dec["motivo"]


# ---------------------------------------------------------------- causa externa

def test_causa_externa_no_hace_nada_ni_avisa(cr):
    P, D = mundo(cr)
    cr.EXTERNOS = [("rojo", "RDS de conversations con CPU al 100 %", AHORA - 3600)]
    dec, _ = evaluar(cr, D, [P, D], [issue(D)])
    assert dec["accion"] == "nada" and dec["motivo"].startswith("causa externa") and dec["externas"]


def test_la_caida_del_vigia_se_prueba_contra_los_temas_de_infra(cr):
    P, D = mundo(cr)
    textos = []

    def en(t, fin, texto, repo):
        textos.append(texto)
        return []

    s = {"tipo": "vigia", "texto": "HTTP 502", "t": D["fin"] + 60}
    assert cr.excusa_externa(s, D, en) == ""
    assert "timeout" in textos[0] and "SQLSTATE" in textos[0] and "HTTP 502" in textos[0]


# ---------------------------------------------------------------- reanudados y cuota

def test_proyecto_que_recien_volvio_a_reportar_no_cuenta(cr):
    P, D = mundo(cr)
    c = issue(D)
    dec, _ = evaluar(cr, D, [P, D], [c], reanudados={"conversations-api": c["primero"] - 3600})
    assert dec["accion"] == "nada" and any("volvió a reportar" in mot for _, mot in dec["descartes"])


def test_gracia_al_volver_la_cuota_de_sentry(cr):
    P, D = mundo(cr)
    c = issue(D)
    dec, _ = evaluar(cr, D, [P, D], [c], gracia=c["primero"] - 600)
    assert dec["accion"] == "nada" and any("cuota" in mot for _, mot in dec["descartes"])


# ---------------------------------------------------------------- umbrales

@pytest.mark.parametrize("eventos,usuarios,accion", [(19, 4, "nada"), (20, 0, "rollback"), (1, 5, "rollback"),
                                                      (0, 0, "nada")])
def test_umbrales_de_eventos_y_usuarios(cr, eventos, usuarios, accion):
    assert cr.POL["sentry"]["min_eventos"] == 20 and cr.POL["sentry"]["min_usuarios"] == 5
    P, D = mundo(cr)
    dec, _ = evaluar(cr, D, [P, D], [issue(D, eventos=eventos, usuarios=usuarios)])
    assert dec["accion"] == accion


def test_una_rafaga_que_ya_paso_no_justifica_volver_atras(cr):
    P, D = mundo(cr)
    dec, _ = evaluar(cr, D, [P, D], [issue(D, ultimo_hace_s=(cr.POL["sentry"]["sigue_min"] + 1) * 60)])
    assert dec["accion"] == "nada" and any("ya no aparece" in mot for _, mot in dec["descartes"])


@pytest.mark.parametrize("extra,motivo", [
    ({"texto": "AxiosError: Request failed with status code 402"}, "4xx"),
    ({"texto": "TypeError: Failed to fetch dynamically imported module: /assets/x.js"}, "chunks"),
    ({"mecanismo": "auto.core.capture_console", "status_http": [404]}, "4xx"),
    ({"nivel": "warning"}, "nivel"),
    ({"handled": "yes", "usuarios": 2}, "handled"),
    ({"short": "CONVERSATIONS-API-RUIDO"}, "ruido"),
])
def test_lo_que_no_es_una_rotura(cr, extra, motivo):
    P, D = mundo(cr)
    c = issue(D, **extra)
    dec, _ = evaluar(cr, D, [P, D], [c], ruido={"CONVERSATIONS-API-RUIDO"})
    assert dec["accion"] == "nada"
    assert any(motivo in mot for _, mot in dec["descartes"]), dec["descartes"]


def _r5(D, n, eventos, proyecto="chat"):
    return [issue(D, short=f"CHAT-5{i}", proyecto=proyecto if i % 2 else "conversations", eventos=eventos, usuarios=1,
                  texto="AxiosError: Request failed with status code 500", frames=[], handled="yes", despues_min=1 + i)
            for i in range(n)]


def test_rafaga_de_5xx_en_los_front_tras_sacar_el_backend(cr):
    P, D = mundo(cr)
    dec, ctx = evaluar(cr, D, [P, D], _r5(D, 5, 12))
    assert dec["accion"] == "rollback", dec
    assert dec["senales"][0]["tipo"] == "sentry-5xx" and ctx["objetivos"] == {cr.A: ["backend"]}


@pytest.mark.parametrize("n,eventos", [(4, 30), (6, 5)])
def test_pocos_5xx_no_son_rafaga(cr, n, eventos):
    P, D = mundo(cr)
    dec, _ = evaluar(cr, D, [P, D], _r5(D, n, eventos))
    assert dec["accion"] == "nada"


def test_rafaga_de_5xx_sin_cambios_en_el_backend_no_cuenta(cr):
    repo = cr.CLON_RO
    _git(repo, "checkout", "-q", cr.A)
    s = commit(repo, {"apps/conversations/front/chat/src/App.tsx": "v2\n"}, "Front (#104)")
    P, D = mundo(cr, sha=s, partes=("chat",))
    dec, _ = evaluar(cr, D, [P, D], _r5(D, 8, 20))
    assert dec["accion"] == "nada"


def test_vigia_caida_tras_el_deploy(cr):
    P, D = mundo(cr)
    vig = {"_ultima": AHORA - 30, "conversations-api": {"caido_desde": D["fin"] + 60, "motivo": "HTTP 500"}}
    dec, _ = evaluar(cr, D, [P, D], vigia=vig)
    assert dec["accion"] == "rollback" and dec["senales"][0]["tipo"] == "vigia"


def test_vigia_con_muchas_apps_caidas_es_algo_compartido(cr):
    P, D = mundo(cr)
    vig = {"_ultima": AHORA - 30, **{n: {"caido_desde": D["fin"] + 60, "motivo": "timeout"}
                                     for n in ("conversations-api", "accounts-api", "communities-api", "backoffice")}}
    dec, _ = evaluar(cr, D, [P, D], vigia=vig)
    assert dec["accion"] == "nada" and "a la vez" in dec["nota_vigia"]


def test_vigia_que_no_corrio_no_dice_nada(cr):
    P, D = mundo(cr)
    vig = {"_ultima": AHORA - 900, "conversations-api": {"caido_desde": D["fin"] + 60, "motivo": "HTTP 500"}}
    dec, _ = evaluar(cr, D, [P, D], vigia=vig)
    assert dec["accion"] == "nada" and "vigía" in dec["nota_vigia"]


@pytest.mark.parametrize("sev,despues,accion", [("P1", 120, "rollback"), ("P2", 120, "nada"), ("P1", -600, "nada")])
def test_alarmas(cr, sev, despues, accion):
    P, D = mundo(cr)
    al = {"alarmas": {"centinela-P1-conversations-api-5xx": {"estado": "ALARM", "sev": sev,
                                                             "alarma_desde": D["fin"] + despues}}}
    dec, _ = evaluar(cr, D, [P, D], alarmas=al)
    assert dec["accion"] == accion


def test_qa_sintetico_respeta_el_contrato(cr):
    P, D = mundo(cr)
    base = {"ts": D["fin"] + 300, "fuente": "qa-sintetico", "app": "conversations", "sha": cr.B[:9],
            "resumen": "el login de chat devuelve 500", "evidencia": "/tmp/x.webm"}
    assert evaluar(cr, D, [P, D], qa=[{**base, "regresion": True}])[0]["accion"] == "rollback"
    assert evaluar(cr, D, [P, D], qa=[base])[0]["accion"] == "nada"                                  # sin «regresion»
    assert evaluar(cr, D, [P, D], qa=[{**base, "regresion": True, "sha": cr.A[:9]}])[0]["accion"] == "nada"
    assert evaluar(cr, D, [P, D], qa=[{**base, "regresion": True, "fuente": "otro"}])[0]["accion"] == "nada"
    assert evaluar(cr, D, [P, D], qa=[{**base, "regresion": True, "app": "accounts"}])[0]["accion"] == "nada"


def test_qa_postdeploy_que_rompe_produccion_con_un_pr_del_deploy(cr):
    P, D = mundo(cr)
    ev = {"ts": D["fin"] + 600, "evento": "resultado", "pr": 101, "resultado": "falla", "rompe_prod": True,
          "prueba": False, "detalle": "POST /api/v1/chat devuelve 500", "verificacion": "1128-x"}
    dec, ctx = evaluar(cr, D, [P, D], qa_post=[ev])
    assert dec["accion"] == "rollback" and dec["senales"][0]["pr"] == 101
    assert evaluar(cr, D, [P, D], qa_post=[{**ev, "prueba": True}])[0]["accion"] == "nada"
    assert evaluar(cr, D, [P, D], qa_post=[{**ev, "pr": 999}])[0]["accion"] == "nada"       # salió en otro deploy
    assert evaluar(cr, D, [P, D], qa_post=[{**ev, "rompe_prod": False}])[0]["accion"] == "nada"


# ---------------------------------------------------------------- decisión: nunca en cadena, una sola vez

def _dec(m, D, **ctx):
    base = {"externos_en": lambda *a: [], "ahora": D["fin"] + 600, "metodo": "sha", "objetivos": {"a" * 40: ["backend"]},
            "migraciones": [], "problemas": [], "auto": True}
    base.update(ctx)
    s = [{"tipo": "sentry", "t": D["fin"] + 60, "texto": "x", "que": "x"}]
    return m.decidir(D, s, base, m.POL)


def test_decidir_los_frenos(cr):
    D = {"app": "conversations", "run_id": 9, "sha": "b" * 40, "ref": "main", "inicio": AHORA - 900, "fin": AHORA - 700}
    assert _dec(cr, D)["accion"] == "rollback"
    assert _dec(cr, {**D, "ref": "rollback-conversations-8-aaaaaaa"})["accion"] == "juan"
    assert _dec(cr, D, freno={"deploy": 8, "sha_malo": "c" * 40})["accion"] == "juan"
    assert _dec(cr, D, freno={"deploy": 8, "sha_malo": "b" * 40})["accion"] == "nada"     # esta versión ya se volvió atrás
    assert _dec(cr, D, ultimo_rollback=AHORA - 3600)["accion"] == "juan"
    assert _dec(cr, D, ultimo_rollback=AHORA - 25 * 3600)["accion"] == "rollback"
    assert _dec(cr, D, encima={"ref": "main", "sha": "d" * 40, "inicio": AHORA - 300})["accion"] == "juan"
    assert _dec(cr, D, ahora=D["fin"] + (cr.POL["edad_max_min"] + 1) * 60)["accion"] == "juan"
    assert _dec(cr, D, en_curso=True)["accion"] == "esperar"
    assert _dec(cr, D, metodo="ninguno")["accion"] == "juan"
    assert _dec(cr, D, problemas=["no encuentro el deploy anterior"])["accion"] == "juan"
    assert _dec(cr, D, objetivos={})["accion"] == "juan"
    assert "apagado" in _dec(cr, D, auto=False)["motivo"]


def test_deploy_encima_lo_deja_para_juan(cr):
    P, D = mundo(cr)
    E = ledger(cr, 3, cr.M, AHORA - 600, AHORA - 400)
    dec, _ = evaluar(cr, D, [P, D, E], [issue(D)])
    assert dec["accion"] == "juan" and "otro deploy" in dec["motivo"]


def test_corridas_de_la_misma_version_cuentan_como_una(cr):
    """23-nov: v1.20.108 salió en dos corridas seguidas (backend y después chat): la segunda no es «un deploy encima»."""
    _git(cr.CLON_RO, "checkout", "-q", cr.A)
    v = commit(cr.CLON_RO, {CTRL: "<?php // v9\n", "apps/conversations/front/chat/src/App.tsx": "v9\n"}, "Chat (#105)")
    P = ledger(cr, 1, cr.A, AHORA - 2 * 86400, AHORA - 2 * 86400 + 180, partes=("backend", "chat"))
    D1 = ledger(cr, 2, v, AHORA - 1500, AHORA - 1400, partes=("backend",))
    D2 = ledger(cr, 3, v, AHORA - 1300, AHORA - 1100, partes=("chat",))
    for D in (D1, D2):
        dec, ctx = evaluar(cr, D, [P, D1, D2], [issue(D1)])
        assert dec["accion"] == "rollback", dec["motivo"]
        assert ctx["objetivos"] == {cr.A: ["backend", "chat"]} and ctx["cadena"] == [2, 3]


# ---------------------------------------------------------------- de punta a punta (pasada)

def _pasada(m, issues):
    m.candidatos_sentry = lambda st, D, cfg, ahora: [dict(c) for c in issues]
    m.completar_vivo = lambda st, c, usuarios=True: None
    return m.pasada(m.POL)


def test_pasada_hace_el_rollback_una_sola_vez(cr):
    P, D = mundo(cr)
    cr.GH.prs[101] = {"author": {"login": "alguien"}, "headRefName": "feat/x"}
    assert _pasada(cr, [issue(D)]) == 0
    tag = f"rollback-conversations-2-{cr.A[:7]}"
    assert cr.GH.tags == {tag: cr.A}
    (d,) = cr.GH.disparos
    assert "--ref" in d and d[d.index("--ref") + 1] == tag and "backend=true" in d and "environment=production" in d
    assert not any("chat=true" in x for x in d)
    fr = json.loads((cr.FRENOS / "conversations.json").read_text())
    assert fr["deploy"] == 2 and fr["sha_malo"] == cr.B and fr["culpables"] == [101]
    st = json.loads(cr.EST_F.read_text())
    assert st["deploys"]["2"]["accion"] == "rollback" and st["rollbacks"]["2"]["estado"] == "corriendo"
    (aviso,) = cr.AVISOS
    assert aviso.startswith("Rollback automático de conversations") and "no es de Jerry" in aviso
    # la vuelta siguiente (y el deploy del rollback ya en el ledger) no hacen otro
    ledger(cr, 4, cr.A, AHORA - 120, AHORA - 30, ref=tag)
    _pasada(cr, [issue(D)])
    _pasada(cr, [issue(D)])
    assert len(cr.GH.disparos) == 1 and len(cr.GH.tags) == 1
    assert not any(a.startswith("Me bloquea") for a in cr.AVISOS[1:])


def test_pasada_con_auto_apagado_avisa_una_vez_y_no_toca(cr):
    P, D = mundo(cr)
    cr.AUTO_OFF.write_text("")
    _pasada(cr, [issue(D)])
    _pasada(cr, [issue(D)])
    assert cr.GH.escrituras() == [] and not cr.FRENOS.exists()
    (aviso,) = cr.AVISOS
    assert aviso.startswith("Me bloquea:") and "apagado" in aviso and "CONVERSATIONS-API-AB" in aviso


def test_pasada_con_migraciones_avisa_a_juan_con_la_evidencia(cr):
    P, D = mundo(cr, sha=cr.M)
    _pasada(cr, [issue(D)])
    assert cr.GH.escrituras() == []
    (aviso,) = cr.AVISOS
    assert aviso.startswith("Me bloquea:") and "migraciones" in aviso and "#101" in aviso and "/actions/runs/2" in aviso


def test_off_no_corre(cr, monkeypatch):
    cr.OFF.write_text("")
    monkeypatch.setattr(sys, "argv", ["centinela-rollback.py"])
    assert cr.main() == 0
    assert cr.GH.llamadas == []


def test_en_seco_no_escribe_ni_dispara_ni_avisa(cr, monkeypatch):
    P, D = mundo(cr)
    monkeypatch.setattr(cr, "avisar_juan", lambda t: cr.log("[a Juan] " + t) if cr.SECO else cr.AVISOS.append(t))
    monkeypatch.setattr(cr, "SECO", True)
    cr.GH.prs[101] = {"author": {"login": "jerry-funnelchat"}, "headRefName": "agent/x"}
    _pasada(cr, [issue(D)])
    assert cr.GH.escrituras() == [] and not cr.FRENOS.exists() and not cr.EST_F.exists() and cr.AVISOS == []
    assert any("crearía el tag rollback-conversations-2-" in x for x in cr.SALIDA)
    assert any("lanzaría el encargo de arreglo" in x for x in cr.SALIDA)


def test_avisar_juan_en_seco_no_lanza_nada(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("cr_aviso", str(SCRIPT))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    monkeypatch.setattr(m, "SECO", True)
    monkeypatch.setattr(m, "subprocess", types.SimpleNamespace(
        Popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("Popen")), DEVNULL=None))
    m.avisar_juan("Me bloquea: prueba")
    assert m.SALIDA[-1].startswith("[a Juan] Me bloquea")


# ---------------------------------------------------------------- ejecutar

def _ctx_ejecutar(m, D, P, **extra):
    return {"objetivos": {m.A: ["backend"]}, "prevs": {"backend": P}, "prs": [(101, m.B, [CTRL])], **extra}


def _senales():
    return [{"tipo": "sentry", "parte": "backend", "t": AHORA, "que": "CONVERSATIONS-API-AB «x»", "archivos": [CTRL],
             "link": "https://sentry/x"}]


def test_input_que_no_existe_en_el_sha_destino_no_toca_nada_y_avisa(cr):
    P, D = mundo(cr)
    st = {}
    ctx = _ctx_ejecutar(cr, D, P, objetivos={cr.A: ["backend", "inexistente"]})
    cr.POL["apps"]["conversations"]["partes"]["inexistente"] = {"rutas": ["x/"], "jobs": ["^x$"]}
    reg = cr.ejecutar(st, cr.POL, D, {"senales": _senales()}, ctx)
    assert reg["estado"] == "fallo" and "inexistente" in reg["error"]
    assert cr.GH.escrituras() == [] and not (cr.FRENOS / "conversations.json").exists()
    assert cr.AVISOS[-1].startswith("Me bloquea:")


def test_encargo_de_arreglo_si_el_culpable_es_de_jerry(cr):
    P, D = mundo(cr)
    cr.PIPE.mkdir(parents=True, exist_ok=True)
    (cr.PIPE / "encargo.py").write_text("import sys, json\nopen(sys.argv[0] + '.args', 'w').write(json.dumps(sys.argv[1:]))\n"
                                        "print('1128-120000-arreglo-tras-el-rollback')\n")
    cr.GH.prs[101] = {"author": {"login": "jerry-funnelchat"}, "headRefName": "agent/conversations-101"}
    reg = cr.ejecutar({}, cr.POL, D, {"senales": _senales()}, _ctx_ejecutar(cr, D, P))
    assert reg["encargo"] == "1128-120000-arreglo-tras-el-rollback"
    args = json.loads((cr.PIPE / "encargo.py.args").read_text())
    assert "arreglo-rollback-conversations-2" in args and "--prioridad" in args and "--de-juan" in args
    texto = Path(args[args.index("--archivo") + 1]).read_text()
    assert "agent/arreglo-rollback-conversations-2" in texto and "#101" in texto
    fr = json.loads((cr.FRENOS / "conversations.json").read_text())
    assert fr["encargo"] == reg["encargo"] and fr["culpables"] == [101]
    assert "Lancé el arreglo hacia adelante" in cr.AVISOS[-1]


def test_si_qa_ya_corrige_el_pr_no_lanza_otro_encargo(cr):
    P, D = mundo(cr)
    cr.GH.prs[101] = {"author": {"login": "jerry-funnelchat"}, "headRefName": "agent/conversations-101"}
    sen = [{"tipo": "qa", "parte": None, "t": AHORA, "que": "QA en producción: #101 rompió producción", "pr": 101}]
    reg = cr.ejecutar({}, cr.POL, D, {"senales": sen}, _ctx_ejecutar(cr, D, P))
    assert reg["encargo"] == "qa-postdeploy" and not (cr.PIPE / "encargo.py.args").exists()
    assert "la lanza QA" in cr.AVISOS[-1]


def test_metodo_revert_en_seco(cr, monkeypatch):
    monkeypatch.setattr(cr, "SECO", True)
    D = {"app": "nova", "run_id": 50, "sha": cr.B, "ref": "main", "inicio": AHORA - 900, "fin": AHORA - 700}
    reg = cr.ejecutar({}, cr.POL, D, {"senales": _senales()}, {"objetivos": {cr.A: ["app"]}, "prevs": {}, "prs": []})
    assert reg["estado"] == "corriendo" and any("abriría el PR de revert agent/rollback-nova-50" in x for x in cr.SALIDA)
    assert cr.GH.escrituras() == [] and not cr.FRENOS.exists()


# ---------------------------------------------------------------- seguimiento y frenos

def _rb(at, tags=("rollback-conversations-2-aaaaaaa",)):
    return {"rollbacks": {"2": {"app": "conversations", "deploy": 2, "metodo": "sha", "at": at, "estado": "corriendo",
                                "tags": list(tags)}}}


@pytest.mark.parametrize("runs,hace_min,estado,aviso", [
    ([{"headBranch": "rollback-conversations-2-aaaaaaa", "status": "completed", "conclusion": "success", "url": "u"}], 5,
     "hecho", "✅ Rollback"),
    ([{"headBranch": "rollback-conversations-2-aaaaaaa", "status": "completed", "conclusion": "failure", "url": "u"}], 5,
     "fallo", "Me bloquea"),
    ([{"headBranch": "rollback-conversations-2-aaaaaaa", "status": "in_progress", "conclusion": None}], 5,
     "corriendo", None),
    ([], 31, "vencido", "Me bloquea"),
])
def test_seguir_rollbacks(cr, runs, hace_min, estado, aviso):
    st = _rb(AHORA - hace_min * 60)
    cr.seguir_rollbacks(st, cr.POL, AHORA, runs_wf=lambda wf: runs)
    assert st["rollbacks"]["2"]["estado"] == estado
    assert (cr.AVISOS[-1].startswith(aviso) if aviso else cr.AVISOS == [])


def _freno(m, **extra):
    m.FRENOS.mkdir(parents=True, exist_ok=True)
    fr = {"app": "conversations", "deploy": 2, "sha_malo": m.B, "permitidos": [], "encargo": None,
          "rama_arreglo": "agent/arreglo-rollback-conversations-2", "culpables": [101], **extra}
    (m.FRENOS / "conversations.json").write_text(json.dumps(fr))


def test_el_pr_del_arreglo_pasa_el_freno(cr):
    _freno(cr)
    abiertos = [{"number": 200, "headRefName": "agent/arreglo-rollback-conversations-2"},
                {"number": 201, "headRefName": "agent/fix-prod-101", "body": "Corrige hacia adelante #101 (QA)"},
                {"number": 202, "headRefName": "feat/otra", "body": "Corrige hacia adelante #55"}]
    cr.mantener_frenos({}, cr.POL, {}, AHORA, prs_abiertos=abiertos, pr_view=lambda n: {"state": "OPEN"})
    assert json.loads((cr.FRENOS / "conversations.json").read_text())["permitidos"] == [200, 201]


def test_el_freno_se_levanta_cuando_el_arreglo_esta_en_produccion(cr):
    _freno(cr, permitidos=[200])
    merge = {"state": "MERGED", "mergeCommit": {"oid": "f" * 40}, "mergedAt": iso(AHORA - 1800)}
    rb = {"app": "conversations", "run_id": 4, "sha": "f" * 40, "ref": "rollback-conversations-2-aaaaaaa",
          "inicio": AHORA - 1500, "fin": AHORA - 1400, "ambiente": "produccion"}
    hist = {"conversations": [rb]}
    cr.mantener_frenos({}, cr.POL, hist, AHORA, prs_abiertos=[], pr_view=lambda n: merge, incluye_fn=lambda a, b: True)
    assert (cr.FRENOS / "conversations.json").exists()          # el deploy de un rollback no cuenta
    hist["conversations"].append({**rb, "run_id": 5, "ref": "main", "inicio": AHORA - 600})
    st = {}
    cr.mantener_frenos(st, cr.POL, hist, AHORA, prs_abiertos=[], pr_view=lambda n: merge, incluye_fn=lambda a, b: True)
    assert not (cr.FRENOS / "conversations.json").exists() and st["frenos_levantados"][0]["por"] == 200
    assert "vuelve a salir sola" in cr.AVISOS[-1]


# ---------------------------------------------------------------- la política

def test_la_politica_instalada_es_coherente(cr):
    pol = cr.POL
    assert pol["modo"] in ("auto", "propone") and pol["flags"]["metodo"] == "ninguno"
    for app, c in pol["apps"].items():
        assert c["metodo"] in cr.METODOS
        if c.get("parte_backend"):
            assert c["parte_backend"] in c["partes"], app
        if c["metodo"] in ("sha", "input_ref", "revert"):
            assert c["workflow"].endswith(".yml") and c["partes"], app
    assert {a for a, c in pol["apps"].items() if c["metodo"] == "revert"} == {"nova", "pay", "ads"}


def test_una_politica_rota_no_corre(cr, tmp_path):
    f = tmp_path / "p.yml"
    f.write_text("apps:\n  conversations:\n    metodo: magia\n")
    with pytest.raises(ValueError):
        cr.cargar_politica(f)
    f.write_text("apps:\n  conversations:\n    metodo: sha\n    partes: {backend: {rutas: [a/], jobs: [x]}}\n"
                 "    sentry: {conversations-api: no-existe}\n")
    with pytest.raises(ValueError):
        cr.cargar_politica(f)
