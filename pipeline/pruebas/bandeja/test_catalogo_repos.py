"""26-nov (Juan: «revisa la organización de FunnelChat Marketing y que Jerry también tenga en mente los repositorios que
están ahí», «también revisa que tenga los repos útiles de la organización funnelchat» y «jerry tiene que tener acceso a
todos los repos que le pidan para poder desbloquear al equipo»): catalogo-repos.py.
    ~/pipeline/pruebas/correr.sh [<catalogo-repos.py>] -- -q test_catalogo_repos.py
Sin red: los remotos son repos git locales y gh es un doble.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).parent
PY = AQUI / "catalogo-repos.py"

GH_FALSO = r'''#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
if a[:1] == ["api"] and a[1].endswith("/commits?per_page=3"):
    print(json.dumps([{"commit": {"author": {"date": "2026-11-26T10:00:00Z", "name": "x"}, "message": "arreglo del hero\n\ncuerpo"},
                       "author": {"login": "ai-funnelchat"}}]))
elif a[:1] == ["api"]:
    print(json.dumps({"default_branch": "main", "homepage": "https://ejemplo.dev", "open_issues_count": 3}))
elif a[:2] == ["pr", "list"]:
    print(json.dumps([{"number": 7}]))
elif a[:2] == ["repo", "list"]:
    print(json.dumps({
        "Funnelchat20": [{"name": "user-api", "description": "Usuarios", "isArchived": False, "pushedAt": "2026-11-26T00:00:00Z"},
                         {"name": "accounts", "description": "Cuentas (pasó al monorepo)", "isArchived": True,
                          "pushedAt": "2026-11-17T00:00:00Z"},
                         {"name": "torre-control", "description": "copia", "isArchived": False, "pushedAt": "2026-11-20T00:00:00Z"}],
        "funnelchat-backups": [{"name": "chat-api", "description": "API   REST del chat", "isArchived": False,
                                "pushedAt": "2026-09-16T00:00:00Z"}],
    }.get(a[2], [])))
else:
    sys.exit(1)
'''


def _git(*a, cwd=None):
    r = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True,
                       env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                            "GIT_COMMITTER_EMAIL": "t@t"})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def mod():
    sp = importlib.util.spec_from_file_location("catalogo_prueba", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


@pytest.fixture
def entorno(tmp_path, mod):
    """HOME falso con gh falso y un remoto local por cada copia del catálogo."""
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    (home / "pipeline" / "state").mkdir(parents=True)
    gh = home / ".local" / "bin" / "gh"
    gh.write_text(GH_FALSO)
    gh.chmod(0o755)
    rem = tmp_path / "remotos"
    trabajo = tmp_path / "trabajo"
    for repo, (org, _q) in [*mod.COPIAS.items(), ("chat-api", (mod.BK, "")), ("insights", (mod.FC, ""))]:
        bare = rem / org / f"{repo}.git"
        bare.parent.mkdir(parents=True, exist_ok=True)
        _git("init", "--bare", "-b", "main", str(bare))
        w = trabajo / repo
        _git("clone", str(bare), str(w))
        (w / "README.md").write_text(f"# {repo}\n")
        _git("add", ".", cwd=w)
        _git("commit", "-m", "inicio", cwd=w)
        _git("push", "origin", "HEAD:main", cwd=w)
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "JERRY_CATALOGO_URL": "file://" + str(rem) + "/{org}/{repo}.git", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return {"home": home, "trabajo": trabajo, "env": env}


def correr(entorno, *a):
    return subprocess.run([sys.executable, str(PY), *a], capture_output=True, text=True, env=entorno["env"], timeout=300)


def test_lo_excluido_nunca_es_copia(mod):
    for r in ("backup-agentes-openclaw", "mind-structure"):
        assert r not in mod.COPIAS and r not in mod.CLONES
    assert not set(mod.COPIAS) & set(mod.CLONES)          # un repo está en un solo grupo
    assert all(org in (mod.MKT, mod.FC) for org, _ in mod.COPIAS.values())


def test_trae_actualiza_y_deja_igual_a_github(entorno, mod):
    r = correr(entorno)
    assert r.returncode == 0, r.stdout + r.stderr
    home = entorno["home"]
    landing = home / "repos" / "marketing" / "marketing-landings"
    pay = home / "repos" / "lectura" / "user-api"
    assert (landing / "README.md").is_file() and (pay / "README.md").is_file()
    assert _git("rev-parse", "--is-shallow-repository", cwd=landing) == "true"
    # alguien edita la copia a mano y en GitHub hay un cambio nuevo
    (landing / "README.md").write_text("tocado a mano\n")
    (landing / "suelto.txt").write_text("x")
    w = entorno["trabajo"] / "marketing-landings"
    (w / "nuevo.md").write_text("nuevo\n")
    _git("add", ".", cwd=w)
    _git("commit", "-m", "nuevo", cwd=w)
    _git("push", "origin", "HEAD:main", cwd=w)
    r = correr(entorno, "actualizar", "marketing-landings")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (landing / "README.md").read_text() == "# marketing-landings\n"
    assert (landing / "nuevo.md").is_file() and not (landing / "suelto.txt").exists()


def test_las_copias_no_pueden_empujar(entorno, mod):
    correr(entorno)
    d = entorno["home"] / "repos" / "lectura" / "user-api"
    assert _git("config", "remote.origin.pushurl", cwd=d) == mod.NO_PUSH
    r = subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=d, capture_output=True, text=True, env=entorno["env"])
    assert r.returncode != 0


def test_el_catalogo_tiene_todo_y_la_regla_de_alexa(entorno, mod):
    correr(entorno)
    t = (entorno["home"] / "repos" / "CATALOGO.md").read_text()
    for repo in list(mod.COPIAS) + list(mod.CLONES) + list(mod.VIEJOS):
        assert f"{repo}" in t, repo
    assert "Alexa" in t and "solo puede leer" in t
    assert "backup-agentes-openclaw" in t and "mind-structure" in t
    assert "2026-11-26 ai-funnelchat: arreglo del hero" in t
    assert "Abiertos: 1 PRs y 2 issues" in t             # GitHub cuenta el PR dentro de open_issues_count
    assert "NO disponible" not in t


def test_una_copia_que_falla_se_dice_en_el_catalogo(entorno, mod):
    import shutil
    rem = Path(entorno["env"]["JERRY_CATALOGO_URL"].split("/{org}")[0].removeprefix("file://"))
    shutil.rmtree(rem / mod.FC / "user-api.git")
    r = correr(entorno)
    assert r.returncode == 1
    t = (entorno["home"] / "repos" / "CATALOGO.md").read_text()
    assert "user-api" in t and "NO disponible" in t


def test_seco_no_toca_nada(entorno):
    r = correr(entorno, "--seco")
    assert r.returncode == 0
    assert not (entorno["home"] / "repos").exists()


def test_un_repo_fuera_del_catalogo_no_se_actualiza(entorno):
    for r in ("mind-structure", "backup-agentes-openclaw", "Funnelchat"):
        assert correr(entorno, "actualizar", r).returncode == 2


def test_interruptor(entorno):
    (entorno["home"] / "pipeline" / "state" / "catalogo-repos-off").touch()
    r = correr(entorno)
    assert r.returncode == 0 and "no hago nada" in r.stdout
    assert not (entorno["home"] / "repos").exists()


def _nuevo_commit(entorno, repo, archivo):
    w = entorno["trabajo"] / repo
    (w / archivo).write_text("x\n")
    _git("add", ".", cwd=w)
    _git("commit", "-m", archivo, cwd=w)
    _git("push", "origin", "HEAD:main", cwd=w)


def test_el_catalogo_lista_todos_los_repos_de_las_tres_organizaciones(entorno, mod):
    correr(entorno)
    t = (entorno["home"] / "repos" / "CATALOGO.md").read_text()
    assert "## Todos los repos de funnelchat-backups" in t
    assert "- chat-api: API REST del chat · último push 2026-09-16 · sin copia: `traer`" in t
    assert "- accounts: Cuentas (pasó al monorepo) · archivado; último push 2026-11-17 · sin copia: `traer`" in t
    assert "- torre-control: copia · último push 2026-11-20 · fuera de alcance" in t
    assert "- user-api: Usuarios" not in t                      # ya está descrito arriba, con su copia
    assert "## Todos los repos de FunnelchatMarketing" in t   # el gh falso no da ninguno: la sección queda vacía
    assert "todos los repos que le pidan" in t and "catalogo-repos.py traer <org>/<repo>" in t


def test_traer_cualquier_repo_y_el_timer_lo_mantiene(entorno, mod):
    r = correr(entorno, "traer", "funnelchat-backups/chat-api")
    assert r.returncode == 0, r.stdout + r.stderr
    d = entorno["home"] / "repos" / "respaldos" / "chat-api"
    assert (d / "README.md").is_file() and _git("config", "remote.origin.pushurl", cwd=d) == mod.NO_PUSH
    extra = json.loads((entorno["home"] / "pipeline" / "state" / "catalogo-repos-extra.json").read_text())
    assert list(extra) == ["funnelchat-backups/chat-api"]
    _nuevo_commit(entorno, "chat-api", "nuevo.md")
    assert correr(entorno).returncode == 0
    assert (d / "nuevo.md").is_file()
    t = (entorno["home"] / "repos" / "CATALOGO.md").read_text()
    assert "- **funnelchat-backups/chat-api**: ~/repos/respaldos/chat-api (@ " in t
    assert "- chat-api: API REST del chat · último push 2026-09-16 · copia en ~/repos/respaldos/chat-api" in t
    _nuevo_commit(entorno, "chat-api", "otro.md")
    assert correr(entorno, "actualizar", "chat-api").returncode == 0 and (d / "otro.md").is_file()


@pytest.mark.parametrize("nombre", ["FunnelchatMarketing/mind-structure", "FunnelchatMarketing/backup-agentes-openclaw",
                                    "otra-org/algo", "chat-api", "funnelchat-backups/..", "funnelchat-backups/a b", ""])
def test_traer_no_trae_lo_de_afuera_ni_lo_excluido(entorno, nombre):
    assert correr(entorno, "traer", nombre).returncode == 2
    assert not (entorno["home"] / "repos").exists()


def test_traer_lo_que_ya_tiene_clon_o_copia(entorno):
    r = correr(entorno, "traer", "Funnelchat20/insights")
    assert r.returncode == 0 and "ya tiene clon de trabajo" in r.stdout
    assert correr(entorno, "traer", "Funnelchat20/user-api").returncode == 0
    assert (entorno["home"] / "repos" / "lectura" / "user-api" / "README.md").is_file()
    assert not (entorno["home"] / "pipeline" / "state" / "catalogo-repos-extra.json").exists()


def test_trabajo_clona_con_guardia_de_push(entorno):
    r = correr(entorno, "trabajo", "user-api")
    assert r.returncode == 0, r.stdout + r.stderr
    d = entorno["home"] / "repos" / "user-api"
    env = entorno["env"]

    def push(*a):
        return subprocess.run(["git", "push", *a], cwd=d, capture_output=True, text=True, env=env)
    (d / "arreglo.txt").write_text("x\n")
    _git("add", ".", cwd=d)
    _git("commit", "-m", "arreglo", cwd=d)
    assert push("origin", "HEAD:main").returncode != 0
    assert "BLOQUEADO" in push("origin", "HEAD:refs/heads/arreglo").stderr
    assert push("origin", "HEAD:refs/heads/hermes/user-api-1").returncode == 0
    _git("reset", "--hard", "HEAD~1", cwd=d)
    (d / "otro.txt").write_text("y\n")
    _git("add", ".", cwd=d)
    _git("commit", "-m", "otro", cwd=d)
    assert "force" in push("-f", "origin", "HEAD:refs/heads/hermes/user-api-1").stderr
    assert "no se borran" in push("origin", ":refs/heads/hermes/user-api-1").stderr
    # otra vez: no reclona y deja el guardia
    assert correr(entorno, "trabajo", "user-api").returncode == 0 and (d / "otro.txt").is_file()
    assert correr(entorno, "trabajo", "Funnelchat").returncode == 0      # el monorepo ya tiene su clon
    assert correr(entorno, "trabajo", "../afuera").returncode == 2


def test_trabajo_no_pisa_una_copia_de_lectura(entorno, mod):
    d = entorno["home"] / "repos" / "user-api"
    d.mkdir(parents=True)
    (d / "algo.txt").write_text("x")
    assert correr(entorno, "trabajo", "user-api").returncode == 1 and (d / "algo.txt").is_file()


def test_trabajo_clona_un_clon_de_siempre_que_falta_y_no_toca_uno_que_esta(entorno):
    r = correr(entorno, "trabajo", "Funnelchat20/insights")
    assert r.returncode == 0 and "listo en" in r.stdout, r.stdout + r.stderr
    d = entorno["home"] / "repos" / "insights"
    assert (d / "README.md").is_file() and "catalogo-repos.py trabajo" in (d / ".git" / "hooks" / "pre-push").read_text()
    (d / ".git" / "hooks" / "pre-push").write_text("#!/bin/sh\nexit 0\n")   # uno que ya tenía el suyo
    r = correr(entorno, "trabajo", "insights")
    assert "ya tiene clon de trabajo" in r.stdout and (d / ".git" / "hooks" / "pre-push").read_text() == "#!/bin/sh\nexit 0\n"


def test_pay_y_ads_viven_en_el_monorepo(entorno, mod):
    # 27-nov: pay (#1446) y ads (#1473) pasaron al monorepo; sus repos viejos están archivados
    assert "pay" not in mod.COPIAS and "ads" not in mod.CLONES and set(mod.EN_MONOREPO) == {"pay", "ads"}
    for r in ("ads", "pay", "Funnelchat20/ads"):
        x = correr(entorno, "trabajo", r)
        assert x.returncode == 2 and "vive en el monorepo" in x.stdout + x.stderr
    x = correr(entorno, "traer", "Funnelchat20/pay")
    assert x.returncode == 0 and "apps/pay" in x.stdout + x.stderr
    assert not (entorno["home"] / "repos" / "lectura" / "pay").exists() and not (entorno["home"] / "repos" / "ads").exists()
