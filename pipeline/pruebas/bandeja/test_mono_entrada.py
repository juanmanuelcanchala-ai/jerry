"""23-nov (orden de los VPS, pieza mono-entrada).

- sync-repos.py: solo el monorepo y los repos vivos; los archivados (también sus copias en ~/repos/ro) se saltan sin error;
  `--ro-mono` pone ~/repos/ro/Funnelchat en origin/main (timer horario) sin tocar nada más.
- github-watch.py: tick_reviews apagado salvo con state/revisiones-pr-on; UPSTREAM vacío (quitar impacto-nova-off no reanima el
  análisis sobre los repos viejos).
- clasificar-issues.py: clasifica las issues de Funnelchat20/Funnelchat con la clave Funnelchat#<n>, por app, leyendo
  ~/repos/ro/Funnelchat/<carpeta de la app>.

Corre con ~/pipeline/pruebas/correr.sh: correr.sh copia github-watch.py, pero sync-repos.py y clasificar-issues.py tienen que
venir como candidatos (o sumarse a su lista); si faltan, sus pruebas se saltan. Las pruebas de sync-repos usan git de verdad sobre
repos locales en tmp_path (sin red): «GitHub» es un repo bare por repo.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
GIT_ID = ["-c", "user.email=prueba@ejemplo.invalid", "-c", "user.name=prueba", "-c", "commit.gpgsign=false",
          "-c", "init.defaultBranch=main", "-c", "protocol.file.allow=always"]


def _cargar(nombre, archivo):
    f = AQUI / archivo
    if not f.exists():
        pytest.skip(f"falta {archivo}: pásalo como candidato a correr.sh")
    sp = importlib.util.spec_from_file_location(nombre, f)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def git(cwd, *a):
    r = subprocess.run(["git", *GIT_ID, *a], cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, f"git {' '.join(a)}: {r.stderr}"
    return r.stdout.strip()


# ---------------------------------------------------------------- sync-repos

class Mundo:
    """HOME falso con «GitHub» (repos bare en gh/), los clones de hermes y sus copias de solo lectura."""

    def __init__(self, home):
        self.home = home
        self.trabajo = {}
        self.sha0 = {}
        for nombre in ("Funnelchat", "fun-api", "funnelchat-mobile", "accounts", "pay"):
            bare = home / "gh" / f"{nombre}.git"
            bare.parent.mkdir(parents=True, exist_ok=True)
            git(home, "init", "-q", "--bare", str(bare))
            git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
            t = home / "gh" / f"{nombre}-trabajo"
            git(home, "clone", "-q", str(bare), str(t))
            (t / "a.txt").write_text("uno")
            git(t, "add", "a.txt")
            git(t, "commit", "-qm", "uno")
            git(t, "push", "-q", "origin", "HEAD:main")
            self.trabajo[nombre] = t
            self.sha0[nombre] = git(t, "rev-parse", "HEAD")
        repos = home / "repos"
        self.mono = repos / "Funnelchat"
        self.ro = repos / "ro"
        self.acc = home / "Funnelchat" / "accounts"
        self.acc.parent.mkdir(parents=True)
        for nombre, dst in (("Funnelchat", self.mono), ("fun-api", repos / "fun-api"),
                            ("funnelchat-mobile", repos / "funnelchat-mobile"), ("accounts", self.acc)):
            git(home, "clone", "-q", str(home / "gh" / f"{nombre}.git"), str(dst))
        git(self.mono, "worktree", "add", "-q", "--detach", str(self.ro / "Funnelchat"), "origin/main")
        git(self.acc, "worktree", "add", "-q", "--detach", str(self.ro / "accounts"), "origin/main")
        git(home, "clone", "-q", str(home / "gh" / "pay.git"), str(self.ro / "pay-ro"))   # nombre distinto del repo, como en hermes
        git(self.ro / "pay-ro", "checkout", "-q", "--detach", "origin/main")
        (home / "pipeline" / "state").mkdir(parents=True)
        (home / "pipeline" / "refresh-branches.py").write_text("")

    def empujar(self, nombre):
        t = self.trabajo[nombre]
        (t / "a.txt").write_text((t / "a.txt").read_text() + "+")
        git(t, "commit", "-qam", "nuevo")
        git(t, "push", "-q", "origin", "HEAD:main")
        return git(t, "rev-parse", "HEAD")


@pytest.fixture
def sr(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for v in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(v, raising=False)
    m = _cargar("sync_repos_prueba", "sync-repos.py")
    assert m.HOME == tmp_path
    avisos = []
    monkeypatch.setattr(m, "avisar_infra", avisos.append)   # nunca a Discord
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    m.avisos = avisos
    return m


def test_repos_solo_monorepo_y_vivos(sr):
    assert {"Funnelchat", "fun-api", "funnelchat-mobile", "funnelchat-dev-platform"} <= set(sr.REPOS)
    assert not set(sr.REPOS) & sr.ARCHIVADOS
    assert {"accounts", "conversations", "communities", "super-agents", "nova", "wha-link", "frontend-library",
            "wapi", "wapi-gateway"} <= sr.ARCHIVADOS
    assert sr.MONO == sr.HOME / "repos" / "Funnelchat" and sr.RO_MONO == sr.HOME / "repos" / "ro" / "Funnelchat"


def test_main_trae_los_vivos_y_salta_los_archivados_sin_error(sr, capsys):
    w = Mundo(sr.HOME)
    nuevo = {n: w.empujar(n) for n in ("Funnelchat", "fun-api", "accounts", "pay")}
    sr.main()
    salida = capsys.readouterr().out
    assert "Error" not in salida and "accounts" not in salida
    # el monorepo y los vivos: fetch, y ro/Funnelchat y ro/pay-ro en el main nuevo
    assert git(w.mono, "rev-parse", "origin/main") == nuevo["Funnelchat"]
    assert git(w.ro / "Funnelchat", "rev-parse", "HEAD") == nuevo["Funnelchat"]
    assert git(sr.HOME / "repos" / "fun-api", "rev-parse", "origin/main") == nuevo["fun-api"]
    assert git(w.ro / "pay-ro", "rev-parse", "HEAD") == w.sha0["pay"]   # 27-nov: pay pasó al monorepo (archivado)
    # el archivado: ni fetch, ni base del día, ni su copia de solo lectura
    assert git(w.acc, "rev-parse", "origin/main") == w.sha0["accounts"]
    assert git(w.ro / "accounts", "rev-parse", "HEAD") == w.sha0["accounts"]
    assert not (sr.HOME / "pipeline" / "state" / "base-accounts.sha").exists()


def test_un_archivado_que_vuelve_a_repos_se_salta(sr, monkeypatch, capsys):
    w = Mundo(sr.HOME)
    w.empujar("accounts")
    monkeypatch.setitem(sr.REPOS, "accounts", (w.acc, "laravel"))
    sr.main()
    assert "Error" not in capsys.readouterr().out
    assert git(w.acc, "rev-parse", "origin/main") == w.sha0["accounts"]
    assert not (sr.HOME / "pipeline" / "state" / "base-accounts.sha").exists()


def test_ro_mono_pone_ro_funnelchat_en_main_y_nada_mas(sr):
    w = Mundo(sr.HOME)
    nuevo = w.empujar("Funnelchat")
    w.empujar("fun-api")
    w.empujar("pay")
    assert sr.ro_mono() == []
    assert git(w.ro / "Funnelchat", "rev-parse", "HEAD") == nuevo
    assert git(sr.HOME / "repos" / "fun-api", "rev-parse", "origin/main") == w.sha0["fun-api"]
    assert git(w.ro / "pay-ro", "rev-parse", "HEAD") == w.sha0["pay"]
    assert sr.avisos == []


def test_ro_mono_por_linea_de_comandos_calla_si_sale_bien(sr):
    w = Mundo(sr.HOME)
    nuevo = w.empujar("Funnelchat")
    r = subprocess.run([sys.executable, str(AQUI / "sync-repos.py"), "--ro-mono"], capture_output=True, text=True,
                       env={**os.environ, "HOME": str(sr.HOME)}, timeout=120)
    assert r.returncode == 0 and r.stdout == "", r.stdout + r.stderr
    assert git(w.ro / "Funnelchat", "rev-parse", "HEAD") == nuevo


def test_ro_mono_avisa_si_no_puede_traer_main(sr):
    w = Mundo(sr.HOME)
    git(w.mono, "remote", "set-url", "origin", str(sr.HOME / "gh" / "no-existe.git"))
    err = sr.ro_mono()
    assert len(err) == 1 and err[0].startswith("Funnelchat: fetch de main falló")
    assert git(w.ro / "Funnelchat", "rev-parse", "HEAD") == w.sha0["Funnelchat"]


def test_ro_mono_sin_clon_no_hace_nada(sr):
    assert sr.ro_mono() == []   # un satélite sin ~/repos/Funnelchat


def test_repo_remoto_lee_el_origin(sr):
    w = Mundo(sr.HOME)
    assert sr.repo_remoto(w.ro / "pay-ro") == "pay"
    assert sr.repo_remoto(w.ro / "accounts") == "accounts"


# ---------------------------------------------------------------- github-watch

def _cargar_gw(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "notion_ro", types.ModuleType("notion_ro"))
    gw = _cargar("gw_mono_entrada", "github-watch.py")
    monkeypatch.setattr(gw, "HOME", tmp_path)
    (tmp_path / "pipeline" / "state").mkdir(parents=True)
    gh = []

    def gh_json(*a):
        gh.append(a)
        return []
    monkeypatch.setattr(gw, "gh_json", gh_json)
    monkeypatch.setattr(gw, "create_card", lambda *a, **k: pytest.fail(f"tarjeta inesperada: {a[:1]}"))
    monkeypatch.setattr(gw, "ensure_worktree", lambda *a, **k: pytest.fail("worktree inesperado"))
    gw.gh = gh
    return gw


def test_tick_reviews_apagado_por_defecto(monkeypatch, tmp_path):
    gw = _cargar_gw(monkeypatch, tmp_path)
    st, out = {"reviews": {"801": {"sha": "x"}}}, []
    gw.tick_reviews(st, out)
    assert gw.gh == [] and out == [] and st == {"reviews": {"801": {"sha": "x"}}}


def test_tick_reviews_vuelve_con_el_interruptor(monkeypatch, tmp_path):
    gw = _cargar_gw(monkeypatch, tmp_path)
    (tmp_path / "pipeline" / "state" / "revisiones-pr-on").write_text("")
    gw.tick_reviews({"reviews": {}}, [])
    assert [a[:4] for a in gw.gh] == [("pr", "list", "-R", gw.CONF["repo"])] * len(gw.CONF["review_authors"])


def test_upstream_vacio_no_mira_repos_viejos_aunque_se_quite_impacto_nova_off(monkeypatch, tmp_path):
    gw = _cargar_gw(monkeypatch, tmp_path)
    assert gw.UPSTREAM == []
    assert not (tmp_path / "pipeline" / "state" / "impacto-nova-off").exists()
    st, out = {"upstream": {"accounts": "2026-11-16T23:42:23Z"}}, []
    gw.tick_upstream(st, out)
    assert gw.gh == [] and out == [] and st["upstream"] == {"accounts": "2026-11-16T23:42:23Z"}


# ---------------------------------------------------------------- clasificar-issues

class AmFalso:
    DESTINO = {"nova": "apps/nova", "conversations": "apps/conversations", "wapi-go": "apps/wapi-go"}

    def regla_de_issue(self, i):
        apps = [l["name"].split(":", 1)[1] for l in i.get("labels") or [] if l["name"].startswith("app:")]
        return apps[0] if apps else None

    def nunca(self, regla):
        return regla in {"wapi-go", "wapi-gateway", "platform-gate"}

    def destino(self, regla):
        return self.DESTINO.get(regla)

    def app(self, regla):
        return regla


def _issue(n, titulo, app=None, cuerpo="cuerpo"):
    return {"number": n, "title": titulo, "body": cuerpo, "labels": [{"name": f"app:{app}"}] if app else []}


@pytest.fixture
def ci(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    kr_falso = tmp_path / ".hermes" / "scripts" / "kiro-runner.py"
    kr_falso.parent.mkdir(parents=True)
    kr_falso.write_text("am = None\n")
    m = _cargar("clasificar_issues_prueba", "clasificar-issues.py")
    assert m.HOME == tmp_path and m.OUT == tmp_path / "pipeline" / "state" / "dificultad.json"
    m.OUT.parent.mkdir(parents=True)
    (tmp_path / "repos" / "ro" / "Funnelchat" / "apps" / "nova").mkdir(parents=True)   # apps/conversations no está en disco
    m.gh, m.cwds, m.prompts = [], [], []
    m.issues = []

    def sh(*a):
        m.gh.append(a)
        return json.dumps(m.issues)

    def claude_read_only(cwd, prompt, model=None, effort=None):
        m.cwds.append(cwd)
        return ""

    def agente_json(fn, prompt, claves, valido):
        fn(prompt)
        m.prompts.append(prompt)
        nums = [int(x) for x in re.findall(r"^### #(\d+) ", prompt, re.M)]
        d = {"issues": [{"n": n, "dif": "facil", "motivo": f"motivo {n}"} for n in nums]}
        assert valido(d) == ""
        return d, None
    monkeypatch.setattr(m, "sh", sh)
    monkeypatch.setattr(m.kr, "am", AmFalso(), raising=False)
    monkeypatch.setattr(m.kr, "claude_read_only", claude_read_only, raising=False)
    monkeypatch.setattr(m.kr, "agente_json", agente_json, raising=False)
    return m


def test_clasifica_el_monorepo_con_clave_funnelchat(ci):
    ya = _issue(14, "[nova] ya clasificada", "nova")
    ci.OUT.write_text(json.dumps({"accounts#973": {"dif": "media", "motivo": "viejo", "sha": "abc", "at": 1},
                                  "Funnelchat#14": {"dif": "dificil", "motivo": "m", "sha": ci.huella(ya), "at": 1},
                                  "Funnelchat#15": {"dif": "dificil", "motivo": "m", "sha": "otro-texto", "at": 1}}))
    ci.issues = [_issue(10, "Bug en nova", "nova"), _issue(11, "Bug en conversations", "conversations"),
                 _issue(12, "Sin app"), _issue(13, "wapi-go caído", "wapi-go"), ya, _issue(15, "Cambió el texto", "nova")]
    ci.main()
    est = json.loads(ci.OUT.read_text())
    assert [a[:5] for a in ci.gh] == [("gh", "issue", "list", "-R", "Funnelchat20/Funnelchat")]
    assert est["Funnelchat#10"]["dif"] == "facil" and est["Funnelchat#11"]["dif"] == "facil"
    assert est["Funnelchat#15"]["dif"] == "facil"                     # el texto cambió: se reclasifica
    assert est["Funnelchat#14"]["dif"] == "dificil"                   # misma huella: no se vuelve a pedir
    assert "Funnelchat#12" not in est and "Funnelchat#13" not in est  # sin app y NUNCA: el pipeline no las toma
    assert est["accounts#973"]["motivo"] == "viejo"                   # las claves viejas quedan
    assert not any(re.match(r"(nova|conversations)#", k) for k in est)
    ro = ci.HOME / "repos" / "ro" / "Funnelchat"
    # un lote por app: conversations (sin carpeta en disco: la raíz de ro/Funnelchat) y nova (su carpeta)
    assert ci.cwds == [str(ro), str(ro / "apps" / "nova")]
    assert "app conversations" in ci.prompts[0] and "#11 " in ci.prompts[0] and "#10 " not in ci.prompts[0]
    assert "app nova" in ci.prompts[1] and str(ro / "apps" / "nova") in ci.prompts[1]
    assert re.findall(r"^### #(\d+) ", ci.prompts[1], re.M) == ["10", "15"]


def test_sin_apps_mono_no_clasifica_nada(ci, monkeypatch):
    monkeypatch.setattr(ci.kr, "am", None)
    ci.issues = [_issue(10, "Bug en nova", "nova")]
    ci.main()
    assert ci.prompts == [] and not ci.OUT.exists()


def test_respeta_el_tope(ci, monkeypatch):
    monkeypatch.setattr(ci, "MAX", 8)
    ci.issues = [_issue(n, f"bug {n}", "nova") for n in range(100, 120)]
    ci.main()
    assert len(ci.prompts) == 1 and len(json.loads(ci.OUT.read_text())) == 8
