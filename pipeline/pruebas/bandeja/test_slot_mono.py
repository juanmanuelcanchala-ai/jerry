"""23-nov (mono-herramientas): fctest y `slot.py env <dir> <dom>` desde el monorepo sin un slot de ese dominio fallan con un
aviso (salen 3) en vez de caer al slot 0, el clon viejo ~/Funnelchat/<dom>, y correr la suite sobre código congelado.
Igual dentro de un encargo (JERRY_ENCARGO) fuera de un slot y del clon viejo. El aviso no promete «gh pr checks» para
accounts y conversations: su suite completa (<app>-backend-tests.yml) solo corre a mano.
Sin red ni docker: git local y un docker falso que anota sus llamadas.

    ~/pipeline/pruebas/correr.sh <carpeta>/slot.py <carpeta>/fctest <carpeta>/test_slot_mono.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
MONO_URL = "https://github.com/Funnelchat20/Funnelchat.git"
VIEJO_URL = "git@github.com:Funnelchat20/accounts.git"


def _git_repo(d, url):
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(d)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(d), "remote", "add", "origin", url], check=True, capture_output=True)
    return d


@pytest.fixture
def sl(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("slot_mono_prueba", AQUI / "slot.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "CFG", tmp_path / "slots.json")
    monkeypatch.setattr(m, "FC", tmp_path / "Funnelchat")
    monkeypatch.setattr(m, "APPS_MONO", tmp_path / "no-hay" / "apps_mono.py")
    monkeypatch.delenv("JERRY_ENCARGO", raising=False)
    return m


def test_monorepo_sin_slot_con_dominio_falla_con_aviso(sl, tmp_path):
    wt = _git_repo(tmp_path / "repos" / "Funnelchat-wt" / "accounts" / "245", MONO_URL)
    (wt / "apps" / "accounts" / "back").mkdir(parents=True)
    with pytest.raises(sl.EnMonorepo) as ex:
        sl.de_dir(str(wt / "apps" / "accounts" / "back"), "accounts")
    msg = str(ex.value)
    assert "es del monorepo" in msg and "ningún slot de accounts" in msg
    assert str(tmp_path / "Funnelchat" / "accounts") in msg          # dice cuál es el clon viejo
    # accounts-backend-tests.yml solo corre a mano (workflow_dispatch): «gh pr checks» daría un verde sin la suite
    assert "gh workflow run accounts-backend-tests.yml --ref <rama> -R Funnelchat20/Funnelchat" in msg
    assert "gh run list --workflow accounts-backend-tests.yml --branch <rama>" in msg
    assert "gh pr checks" not in msg and "accounts-instagram-ci.yml prueba solo un subconjunto" in msg


def test_aviso_por_app_dice_donde_corre_la_suite(sl, tmp_path):
    wt = _git_repo(tmp_path / "repos" / "Funnelchat-wt" / "conversations" / "384", MONO_URL)
    with pytest.raises(sl.EnMonorepo) as ex:
        sl.de_dir(str(wt), "conversations")
    msg = str(ex.value)
    assert "gh workflow run conversations-backend-tests.yml --ref <rama>" in msg and "gh pr checks" not in msg
    assert "conversations-social-ci.yml" in msg
    with pytest.raises(sl.EnMonorepo) as ex:
        sl.de_dir(str(wt), "communities")
    msg = str(ex.value)
    assert "communities-ci.yml" in msg and "gh pr checks <n>" in msg and "gh workflow run" not in msg   # corre en el PR


def test_otra_app_sin_ci_conocido_sugiere_el_workflow_de_la_app(sl, tmp_path):
    wt = _git_repo(tmp_path / "wt-suelto", MONO_URL)   # worktree fuera de las raíces conocidas (p. ej. /tmp/pr660-main)
    with pytest.raises(sl.EnMonorepo) as ex:
        sl.de_dir(str(wt), "stats")
    msg = str(ex.value)
    assert "gh workflow run" in msg and "gh pr checks" in msg and "repo-tests" in msg


def test_clon_viejo_sigue_cayendo_al_slot0(sl, tmp_path):
    viejo = _git_repo(tmp_path / "otro" / "accounts", VIEJO_URL)
    s = sl.de_dir(str(viejo), "accounts")
    assert s["k"] == 0 and s["path"] == str(tmp_path / "Funnelchat" / "accounts") and s["container"] == "fc-accounts"


def test_carpeta_sin_git_sigue_cayendo_al_slot0(sl, tmp_path):
    d = tmp_path / "suelta"
    d.mkdir()
    assert sl.de_dir(str(d), "conversations")["k"] == 0
    assert sl.de_dir("/", "conversations")["path"] == str(tmp_path / "Funnelchat" / "conversations")   # el respaldo de fctest


def test_sin_dominio_no_cambia(sl, tmp_path):
    """gates.sh, suite-regression, affected-tests y el runner llaman `slot.py env <dir>` sin dominio y leen FC_* con set -u:
    ahí no se corta (el corte está en fctest, que es el que corre la suite)."""
    wt = _git_repo(tmp_path / "repos" / "Funnelchat-wt" / "nova" / "nova-12", MONO_URL)
    s = sl.de_dir(str(wt))
    assert s["k"] == 0 and s["dom"] == "nova-12"


def test_slot_del_mismo_dominio_cubre_el_monorepo(sl, tmp_path):
    """Etapa 2: un slot en ~/Funnelchat/mono-wt/<app>-slot<k> vale aunque sea del monorepo."""
    wt = _git_repo(tmp_path / "mono-wt" / "accounts-slot1", MONO_URL)
    sl.CFG.write_text(json.dumps({"accounts": [{"k": 0}, {"k": 1, "path": str(wt), "container": "fc-accounts-mono-slot1",
                                                           "mysql": "fc-mysql", "redis": "fc-redis-acc1",
                                                           "testmysql": "fc-mysql-acctest1"}]}))
    s = sl.de_dir(str(wt / "apps" / "accounts"), "accounts")
    assert s["k"] == 1 and s["container"] == "fc-accounts-mono-slot1"


def test_slot_de_otro_dominio_en_el_monorepo_falla(sl, tmp_path):
    """fctest, al ver un slot de otro dominio, iba al slot 0 del pedido (el clon viejo): desde el monorepo tampoco vale."""
    wt = _git_repo(tmp_path / "mono-wt" / "conversations-slot1", MONO_URL)
    sl.CFG.write_text(json.dumps({"conversations": [{"k": 1, "path": str(wt), "container": "c", "mysql": "m", "redis": "r",
                                                     "testmysql": "t"}]}))
    assert sl.de_dir(str(wt), "conversations")["k"] == 1
    with pytest.raises(sl.EnMonorepo):
        sl.de_dir(str(wt), "accounts")


def test_desactivados_no_cubren(sl, tmp_path):
    wt = _git_repo(tmp_path / "mono-wt" / "accounts-slot2", MONO_URL)
    sl.CFG.write_text(json.dumps({"accounts": [{"k": 0}], "_desactivados": {"accounts": [{"k": 2, "path": str(wt)}]}}))
    with pytest.raises(sl.EnMonorepo):
        sl.de_dir(str(wt), "accounts")


def test_raices_de_apps_mono_sin_git(sl, tmp_path):
    """Una carpeta bajo las raíces del monorepo que no es un checkout (p. ej. ~/repos/Funnelchat-wt/accounts) la reconoce
    apps_mono.en_mono; si apps_mono no carga, queda el chequeo por git."""
    raiz = tmp_path / "Funnelchat-wt"
    (raiz / "accounts").mkdir(parents=True)
    am = tmp_path / "scripts" / "apps_mono.py"
    am.parent.mkdir()
    am.write_text(f"from pathlib import Path\nR = Path({str(raiz)!r}).resolve()\n"
                  "def en_mono(p):\n    return Path(p).resolve().is_relative_to(R)\n")
    sl.APPS_MONO = am
    with pytest.raises(sl.EnMonorepo):
        sl.de_dir(str(raiz / "accounts"), "accounts")
    am.write_text("raise RuntimeError('roto')\n")
    assert sl.de_dir(str(raiz / "accounts"), "accounts")["k"] == 0   # sin apps_mono ni git: lo de siempre


def test_encargo_fuera_de_un_slot_falla(sl, tmp_path, monkeypatch):
    """El Claude de un encargo vuelve a ~/encargos/<id> después de cada comando: `fctest accounts …` sin cd caía al slot 0."""
    d = tmp_path / "encargos" / "1123-120000-x"
    d.mkdir(parents=True)
    assert sl.de_dir(str(d), "accounts")["k"] == 0                   # fuera de un encargo, lo de siempre
    monkeypatch.setenv("JERRY_ENCARGO", "1123-120000-x")
    with pytest.raises(sl.EnMonorepo) as ex:
        sl.de_dir(str(d), "accounts")
    msg = str(ex.value)
    assert "encargo" in msg and "gh workflow run accounts-backend-tests.yml" in msg
    assert f"FCTEST_DIR={tmp_path / 'Funnelchat' / 'accounts'}" in msg
    assert sl.de_dir(str(d))["dom"] == "1123-120000-x"               # sin dominio no cambia (gates, runner)


def test_encargo_en_el_clon_viejo_o_en_un_slot_sigue(sl, tmp_path, monkeypatch):
    monkeypatch.setenv("JERRY_ENCARGO", "1123-120000-x")
    back = tmp_path / "Funnelchat" / "communities" / "back"
    back.mkdir(parents=True)
    s = sl.de_dir(str(back), "communities")                          # el clon viejo a propósito (cd o FCTEST_DIR)
    assert s["k"] == 0 and s["path"] == str(tmp_path / "Funnelchat" / "communities")
    wt = tmp_path / "Funnelchat" / "accounts-worktrees" / "fischer-slot1"
    wt.mkdir(parents=True)
    sl.CFG.write_text(json.dumps({"accounts": [{"k": 0}, {"k": 1, "path": str(wt), "container": "fc-accounts-fischer-slot1",
                                                           "mysql": "fc-mysql", "redis": "r", "testmysql": "t"}]}))
    assert sl.de_dir(str(wt), "accounts")["k"] == 1                  # un slot (lo que usa testdb-sync con FCTEST_DIR)
    with pytest.raises(sl.EnMonorepo):
        sl.de_dir(str(wt), "conversations")                          # slot de otro dominio: no es el clon viejo


def _home(tmp_path):
    home = tmp_path / "home"
    (home / "pipeline" / "state").mkdir(parents=True)
    shutil.copy(AQUI / "slot.py", home / "pipeline" / "slot.py")
    return home


def test_cli_env_sale_3_sin_imprimir_nada(tmp_path):
    home = _home(tmp_path)
    wt = _git_repo(tmp_path / "wt", MONO_URL)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    r = subprocess.run(["python3", str(home / "pipeline" / "slot.py"), "env", str(wt), "accounts"], capture_output=True,
                       text=True, env=env)
    assert r.returncode == 3 and r.stdout == "" and "es del monorepo" in r.stderr
    r = subprocess.run(["python3", str(home / "pipeline" / "slot.py"), "env", str(wt)], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "FC_DOM=wt" in r.stdout          # sin dominio: igual que antes
    r = subprocess.run(["python3", str(home / "pipeline" / "slot.py"), "env", "/", "accounts"], capture_output=True, text=True,
                       env=env)
    assert r.returncode == 0 and "FC_CONTAINER=fc-accounts" in r.stdout


def _fctest(tmp_path, cwd, home, **extra):
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    log = tmp_path / "docker.log"
    (bin_ / "docker").write_text('#!/bin/sh\necho "$*" >> "$DOCKER_LOG"\nexit 0\n')
    (bin_ / "docker").chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{bin_}:/usr/bin:/bin", "DOCKER_LOG": str(log), **extra}
    r = subprocess.run(["bash", str(AQUI / "fctest"), "accounts", "tests/Feature/XTest.php"], cwd=cwd, capture_output=True,
                       text=True, env=env, timeout=60)
    return r, (log.read_text() if log.exists() else "")


def test_fctest_desde_el_monorepo_falla_sin_tocar_docker(tmp_path):
    home = _home(tmp_path)
    wt = _git_repo(tmp_path / "repos" / "Funnelchat-wt" / "accounts" / "245", MONO_URL)
    (wt / "apps" / "accounts").mkdir(parents=True)
    r, llamadas = _fctest(tmp_path, wt / "apps" / "accounts", home)
    assert r.returncode == 3
    assert "es del monorepo" in r.stderr and "gh workflow run accounts-backend-tests.yml" in r.stderr
    assert llamadas == ""                                          # nunca llegó a correr la suite en el clon viejo


def test_fctest_en_un_encargo_sin_cd_falla_y_en_el_clon_viejo_corre(tmp_path):
    home = _home(tmp_path)
    back = home / "Funnelchat" / "accounts" / "back"
    back.mkdir(parents=True)
    (back / "phpunit.xml").write_text('<php><env name="APP_ENV" value="testing" force="true"/></php>\n')
    enc = home / "encargos" / "1123-120000-x"
    enc.mkdir(parents=True)
    r, llamadas = _fctest(tmp_path, enc, home, JERRY_ENCARGO="1123-120000-x")
    assert r.returncode == 3 and "encargo" in r.stderr and llamadas == ""
    r, llamadas = _fctest(tmp_path, enc, home, JERRY_ENCARGO="1123-120000-x", FCTEST_DIR=str(home / "Funnelchat" / "accounts"))
    assert r.returncode == 0, r.stderr
    assert "fc-accounts php artisan test tests/Feature/XTest.php" in llamadas


def test_fctest_fuera_del_monorepo_corre_como_antes(tmp_path):
    home = _home(tmp_path)
    back = home / "Funnelchat" / "accounts" / "back"
    back.mkdir(parents=True)
    (back / "phpunit.xml").write_text('<php><env name="APP_ENV" value="testing" force="true"/></php>\n')
    otra = tmp_path / "otra"
    otra.mkdir()
    r, llamadas = _fctest(tmp_path, otra, home)
    assert r.returncode == 0, r.stderr
    assert "fc-accounts php artisan test tests/Feature/XTest.php" in llamadas and "-e APP_ENV=testing" in llamadas
