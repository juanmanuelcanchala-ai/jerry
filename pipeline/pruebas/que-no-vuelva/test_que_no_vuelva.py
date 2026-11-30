"""23-nov (orden de los VPS, «que no vuelva»): se liberaron ~250 GB y estas pruebas cuidan que no se vuelvan a juntar.
  - limpiar-worktrees.py ahora barre el monorepo (Funnelchat-wt/<regla>/<nombre>) con reglas propias: PR MERGED/CLOSED (o
    detached sin commits fuera de origin), sin cambios, bundle de lo que no está en origin, 24 h sin uso, sin encargo vivo ni
    tarjeta viva que lo nombre, y saltando (con aviso) los que tienen carpetas de root que dejó un contenedor.
  - conserje.sh poda los volúmenes anónimos colgados de Docker, salvo con pruebas corriendo o con state/limpieza-off.
  - los hooks de pruebas sacan sus contenedores con «docker rm -fv» (con -f solo, el volumen anónimo quedaba colgado).
Todo con git de verdad en carpetas temporales y con docker, gh, hermes, pgrep, find y python3 FALSOS donde hace falta: nada
toca el kanban, GitHub, Docker ni /tmp de la máquina.

    ~/pipeline/pruebas/correr.sh <copias…> ~/pipeline/pruebas/que-no-vuelva/test_que_no_vuelva.py -- test_que_no_vuelva.py
    (o, contra lo instalado: cd ~/pipeline/pruebas/que-no-vuelva && PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q)
Cada archivo se toma de la carpeta de la prueba (los candidatos que copia correr.sh) y, si no está, del instalado en ~/pipeline.
"""
import importlib.util
import json
import os
import pwd
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
INSTALADO = {"fun-api.sh": "repo-tests/fun-api.sh", "fun-api-antes.sh": "repo-tests/fun-api-antes.sh",
             "wha-link.sh": "repo-tests/wha-link.sh"}   # el resto vive en ~/pipeline/<nombre>


def _archivo(nombre):
    for f in (AQUI / nombre, Path.home() / "pipeline" / INSTALADO.get(nombre, nombre)):
        if f.exists():
            return f
    pytest.skip(f"falta {nombre}: ni junto a la prueba ni instalado (en los satélites no hay fun-api*.sh)")


@pytest.fixture
def lw():
    sp = importlib.util.spec_from_file_location("limpiar_worktrees_qnv", _archivo("limpiar-worktrees.py"))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


# ---------------------------------------------------------------- reglas puras
def test_decidir_mono_reglas(lw):
    D = lw.DIA
    wt = "/x/repos/Funnelchat-wt/accounts/issue-1"
    base = dict(path=wt, branch="hermes/accounts-1", keep=set(), en_uso=None, estado_rama="MERGED", limpio=True,
                edad_s=2 * D, fuera_de_origin=0)

    def d(**kw):
        return lw.decidir_mono(**{**base, **kw})

    assert d() is None                                               # PR mergeado, limpio, viejo: se borra
    assert d(estado_rama="CLOSED") is None
    assert d(estado_rama="CLOSED", fuera_de_origin=3) is None         # commits sin subir: no frena (main hace el bundle)
    assert d(estado_rama="OPEN") == "la rama tiene un PR abierto"
    assert d(estado_rama=None) == "rama sin PR"
    assert d(keep={wt}) == "tarjeta viva o spec pendiente"
    assert d(en_uso="lo nombra un encargo sin terminar") == "lo nombra un encargo sin terminar"
    assert d(edad_s=D - 1) == "actividad en las últimas 24 h"
    assert d(limpio=False) == "cambios sin commitear"
    assert d(limpio=None) == "no pude leer git status"
    assert d(fuera_de_origin=None) == "no pude contar los commits fuera de origin"
    # detached: sin PR que diga que terminó; solo si no tiene nada fuera de origin
    assert d(branch=None, estado_rama=None) is None
    assert d(branch=None, estado_rama=None, fuera_de_origin=1) == "detached con commits fuera de origin"
    assert d(branch=None, estado_rama=None, edad_s=10) == "actividad en las últimas 24 h"


def test_nombra_con_bordes(lw, tmp_path, monkeypatch):
    monkeypatch.setattr(lw, "MONO_WT", tmp_path / "Funnelchat-wt")
    wt = str(tmp_path / "Funnelchat-wt" / "accounts" / "245")
    assert lw.nombra("trabajo en ~/repos/Funnelchat-wt/accounts/245 hoy", wt, None)
    assert lw.nombra("cd /home/hermes/repos/Funnelchat-wt/accounts/245/apps/accounts", wt, None)
    assert lw.nombra("quedó en Funnelchat-wt/accounts/245.", wt, None)
    assert not lw.nombra("Funnelchat-wt/accounts/2450", wt, None)
    assert not lw.nombra("Funnelchat-wt/accounts/245-b", wt, None)
    assert not lw.nombra("Funnelchat-wt/<app>/<nombre> (plantilla del prompt)", wt, None)
    assert lw.nombra("rama `hermes/accounts-245` subida", wt, "hermes/accounts-245")
    assert not lw.nombra("rama hermes/accounts-2451", wt, "hermes/accounts-245")
    assert not lw.nombra("otra/hermes/accounts-245", wt, "hermes/accounts-245")


def test_estados_pr_mono(lw, monkeypatch):
    prs = [{"headRefName": "a", "state": "CLOSED", "isCrossRepository": False},
           {"headRefName": "a", "state": "OPEN", "isCrossRepository": False},      # reabierta en otro PR: OPEN gana
           {"headRefName": "b", "state": "CLOSED", "isCrossRepository": False},
           {"headRefName": "b", "state": "MERGED", "isCrossRepository": False},
           {"headRefName": "c", "state": "MERGED", "isCrossRepository": True},     # de un fork: no es nuestra rama
           {"headRefName": "d", "state": "CLOSED", "isCrossRepository": False}]
    llamadas = []

    def sh(*a, **k):
        llamadas.append(a)
        return 0, json.dumps(prs)
    monkeypatch.setattr(lw, "sh", sh)
    assert lw.estados_pr_mono() == {"a": "OPEN", "b": "MERGED", "d": "CLOSED"}
    assert llamadas[0][:4] == ("gh", "pr", "list", "-R") and "Funnelchat20/Funnelchat" in llamadas[0]
    monkeypatch.setattr(lw, "sh", lambda *a, **k: (1, ""))
    assert lw.estados_pr_mono() is None
    monkeypatch.setattr(lw, "sh", lambda *a, **k: (0, "[]"))                      # gh sin nada: no se sabe qué está abierto
    assert lw.estados_pr_mono() is None


def test_textos_encargos_solo_vivos(lw, tmp_path, monkeypatch):
    monkeypatch.setattr(lw, "ENCARGOS", tmp_path)
    for eid, est, avance in (("e1", "terminado", "usé Funnelchat-wt/accounts/1"), ("e2", "corriendo", "worktree Funnelchat-wt/accounts/2"),
                             ("e3", "cancelado", "x"), ("e4", "pausado", "Funnelchat-wt/nova/4"), ("e5", "error_lanzar", "y")):
        (tmp_path / eid).mkdir()
        (tmp_path / eid / "estado.json").write_text(json.dumps({"id": eid, "estado": est}))
        (tmp_path / eid / "AVANCE.md").write_text(avance)
    (tmp_path / "e6").mkdir()
    (tmp_path / "e6" / "estado.json").write_text("{a medio escribir")   # no se lee: cuenta como vivo
    (tmp_path / "e6" / "captura.png").write_bytes(b"\x89PNG Funnelchat-wt/accounts/6")
    t = dict(lw.textos_encargos())
    assert set(t) == {"e2", "e4", "e6"}
    assert "Funnelchat-wt/accounts/2" in t["e2"] and "Funnelchat-wt/nova/4" in t["e4"]
    assert "accounts/6" not in t["e6"]   # solo archivos de texto


def test_textos_tarjetas(lw):
    ahora = int(time.time())
    tareas = [{"status": "done", "completed_at": ahora - 3 * lw.DIA, "body": "Funnelchat-wt/a/vieja"},
              {"status": "done", "completed_at": ahora - 100, "body": "Funnelchat-wt/a/reciente"},
              {"status": "running", "branch_name": "hermes/a-1", "title": "t"},
              {"status": "archived", "body": "Funnelchat-wt/a/archivada"}]
    txt = "\n".join(lw.textos_tarjetas(tareas, ahora))
    assert "reciente" in txt and "hermes/a-1" in txt and "vieja" not in txt and "archivada" not in txt


def test_dia_mes(lw):
    t = time.mktime((2026, 11, 23, 12, 0, 0, 0, 0, -1))
    assert lw.dia_mes(t) == "23nov"
    assert lw.dia_mes(time.mktime((2026, 1, 5, 12, 0, 0, 0, 0, -1))) == "5ene"


# ---------------------------------------------------------------- barrido con git de verdad
GIT_ENV = {"GIT_AUTHOR_NAME": "prueba", "GIT_AUTHOR_EMAIL": "p@e", "GIT_COMMITTER_NAME": "prueba", "GIT_COMMITTER_EMAIL": "p@e",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}


def git(*a, cwd=None):
    env = {**os.environ, **GIT_ENV}
    r = subprocess.run(["git", *a], cwd=cwd, env=env, capture_output=True, text=True)
    assert r.returncode == 0, (a, r.stderr)
    return r.stdout.strip()


@pytest.fixture
def mono(lw, tmp_path, monkeypatch):
    """Un monorepo de prueba: origin (bare), el clon en repos/Funnelchat y worktrees en repos/Funnelchat-wt."""
    h = tmp_path / "home"
    o, c, w = tmp_path / "origin.git", h / "repos" / "Funnelchat", h / "repos" / "Funnelchat-wt"
    git("init", "-q", "--bare", "-b", "main", str(o))
    git("clone", "-q", str(o), str(c))
    (c / "README").write_text("x\n")
    (c / ".gitignore").write_text("vendor/\n")   # como en apps/accounts/back: vendor/ no cuenta como cambio
    git("add", "README", ".gitignore", cwd=c)
    git("commit", "-qm", "base", cwd=c)
    git("push", "-q", "origin", "main", cwd=c)
    for k, v in GIT_ENV.items():
        monkeypatch.setitem(lw.ENV, k, v)
    monkeypatch.setitem(lw.ENV, "HOME", str(h))
    for k, v in {"HOME": h, "MONO": c, "MONO_WT": w, "ENCARGOS": h / "encargos", "RESPALDOS": h / "respaldos",
                 "ST": h / "pipeline" / "state", "FC": h / "Funnelchat", "REVIEW_WT": h / "pipeline" / "review-wt"}.items():
        monkeypatch.setattr(lw, k, v)
    monkeypatch.setattr(lw, "RAICES", [])
    monkeypatch.setattr(lw, "REVIEW_CLONES", {})
    (h / "pipeline" / "state").mkdir(parents=True)
    (h / "pipeline" / "state" / "specs.json").write_text(json.dumps({"specs": {}}))
    (h / "encargos").mkdir()

    def wt(rel, rama=None, commit_local=False, push=False):
        p = w / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rama:
            git("worktree", "add", "-q", "-b", rama, str(p), "origin/main", cwd=c)
        else:
            git("worktree", "add", "-q", "--detach", str(p), "origin/main", cwd=c)
        if commit_local:
            (p / f"{rel.replace('/', '_')}.txt").write_text("trabajo\n")
            git("add", "-A", cwd=p)
            git("commit", "-qm", f"trabajo en {rel}", cwd=p)
        if push:
            git("push", "-q", "origin", rama, cwd=p)
        return p
    def solo_en_pull(n, rama=None, rel=None):
        """Un commit que en origin solo está en refs/pull/<n>/head (PR mergeado y su rama borrada en GitHub)."""
        tmp = h / f"tmp-pull-{n}"
        git("worktree", "add", "-q", "-b", f"tmp-{n}", str(tmp), "origin/main", cwd=c)
        (tmp / f"pr{n}.txt").write_text("del PR\n")
        git("add", "-A", cwd=tmp)
        git("commit", "-qm", f"PR {n}", cwd=tmp)
        sha = git("rev-parse", "HEAD", cwd=tmp)
        git("push", "-q", "origin", f"tmp-{n}:refs/pull/{n}/head", cwd=tmp)
        git("worktree", "remove", "--force", str(tmp), cwd=c)
        git("branch", "-D", f"tmp-{n}", cwd=c)
        p = w / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rama:
            git("worktree", "add", "-q", "-b", rama, str(p), sha, cwd=c)
        else:
            git("worktree", "add", "-q", "--detach", str(p), sha, cwd=c)
        return p
    return {"h": h, "clon": c, "wt": wt, "solo_en_pull": solo_en_pull}


def correr_main(lw, monkeypatch, capsys, prs, tareas, *args):
    real = lw.sh

    def sh(*a, **k):
        if a[0] == "hermes":
            return 0, json.dumps(tareas)
        if a[0] == "gh":
            return 0, json.dumps([{"headRefName": r, "state": s, "isCrossRepository": False} for r, s in prs.items()])
        if a[0] == "docker":
            return 1, ""
        return real(*a, **k)
    monkeypatch.setattr(lw, "sh", sh)
    monkeypatch.setattr(sys, "argv", ["limpiar-worktrees.py", *args])
    assert lw.main() == 0
    return capsys.readouterr().out


def test_barrido_mono_de_punta_a_punta(lw, mono, monkeypatch, capsys):
    wt, h, clon = mono["wt"], mono["h"], mono["clon"]
    p = {
        "mergeado": wt("accounts/mergeado", "hermes/accounts-1", push=True),
        "cerrado_local": wt("accounts/cerrado-local", "hermes/accounts-2", commit_local=True),
        "abierto": wt("accounts/abierto", "hermes/accounts-3", push=True),
        "sin_pr": wt("accounts/sin-pr", "hermes/accounts-4", commit_local=True),
        "sucio": wt("conversations/sucio", "hermes/conversations-5", push=True),
        "pasada": wt("accounts/pasada-pr9"),
        "det_local": wt("accounts/det-local", commit_local=True),
        "encargo": wt("nova/issue-7", "hermes/nova-7", push=True),
        "encargo_viejo": wt("nova/issue-8", "hermes/nova-8", push=True),
        "tarjeta": wt("stats/req-9", "hermes/stats-9", push=True),
        "root": wt("accounts/con-root", "hermes/accounts-10", push=True),
        "reciente": wt("accounts/reciente", "hermes/accounts-11", push=True),
        "wapi": wt("wapi-go/issue-12", "hermes/wapi-go-12", push=True),
        "suelto": wt("laura-13", "hermes/conversations-13", push=True),
        # sus commits solo siguen en GitHub en refs/pull/<n>/head: no son «fuera de origin»
        "pasada_pull": mono["solo_en_pull"](15, rel="accounts/pasada-pr15"),
        "rama_borrada": mono["solo_en_pull"](16, rama="hermes/accounts-16", rel="accounts/issue-16"),
    }
    (p["sucio"] / "nuevo.php").write_text("<?php\n")
    vendor = p["root"] / "apps" / "accounts" / "back" / "vendor"
    vendor.mkdir(parents=True)
    (vendor / "autoload.php").write_text("x")
    vendor.chmod(0o555)   # como la que deja composer corriendo como root en el contenedor
    for eid, est, txt in (("e-vivo", "corriendo", f"Trabajo en {p['encargo']}"),
                          ("e-fin", "terminado", "worktree ~/repos/Funnelchat-wt/nova/issue-8")):
        (h / "encargos" / eid).mkdir()
        (h / "encargos" / eid / "estado.json").write_text(json.dumps({"id": eid, "estado": est}))
        (h / "encargos" / eid / "AVANCE.md").write_text(txt)
    tareas = [{"id": 1, "status": "done", "completed_at": 1, "body": "nada"},
              {"id": 2, "status": "running", "body": "revisar Funnelchat-wt/stats/req-9 antes del PR"}]
    prs = {"hermes/accounts-1": "MERGED", "hermes/accounts-2": "CLOSED", "hermes/accounts-3": "OPEN",
           "hermes/conversations-5": "MERGED", "hermes/nova-7": "MERGED", "hermes/nova-8": "MERGED", "hermes/stats-9": "MERGED",
           "hermes/accounts-10": "MERGED", "hermes/accounts-11": "MERGED", "hermes/wapi-go-12": "MERGED",
           "hermes/conversations-13": "MERGED", "hermes/accounts-16": "MERGED"}
    viejo = 9 * lw.DIA
    monkeypatch.setattr(lw, "edad", lambda path, clone: 600 if "reciente" in path else viejo)
    try:
        # 1) en seco: no toca nada
        out = correr_main(lw, monkeypatch, capsys, prs, tareas, "--dry")
        assert all(x.exists() for x in p.values())
        assert not (h / "respaldos").exists()
        for k in ("mergeado", "cerrado_local", "pasada", "encargo_viejo", "suelto", "pasada_pull", "rama_borrada"):
            assert f"[dry] borraría {p[k]} " in out, k
        assert out.count("bundle de 1 commit(s)") == 1   # solo cerrado_local: lo de rama_borrada está en refs/pull/16/head
        if os.geteuid() != 0:
            assert f"[dry] worktree NO se borraría, hace falta root: {p['root']}" in out
        # 2) de verdad
        out = correr_main(lw, monkeypatch, capsys, prs, tareas)
    finally:
        vendor.chmod(0o755)
    borrados = {"mergeado", "cerrado_local", "pasada", "encargo_viejo", "suelto", "pasada_pull", "rama_borrada"}
    for k, x in p.items():
        assert x.exists() == (k not in borrados), (k, out)
    if os.geteuid() != 0:
        assert f"worktree NO borrado, hace falta root: {p['root']}" in out and "vendor quedó de un contenedor" in out
    # el bundle tiene el commit que no estaba en origin, y la rama local sigue
    b = h / "respaldos" / f"worktrees-{lw.dia_mes()}" / "accounts-cerrado-local.bundle"
    assert b.exists() and f"respaldo: {b}" in out
    git("bundle", "verify", str(b), cwd=clon)
    assert "hermes/accounts-2" in git("bundle", "list-heads", str(b), cwd=clon)
    assert git("rev-parse", "--verify", "hermes/accounts-2", cwd=clon)
    # y SOLO ese commit: los que viven en refs/pull/<n>/head no entran (con los ^<pr_head> después del --not, git los tomaba
    # como positivos y cada bundle se llevaba los commits de todos esos PRs)
    otro = h.parent / "restaurar.git"
    git("clone", "-q", "--bare", "--no-local", str(h.parent / "origin.git"), str(otro))   # solo las ramas, sin refs/pull
    git("fetch", "-q", str(b), "refs/heads/hermes/accounts-2:refs/heads/restaurada", cwd=otro)
    assert git("rev-list", "--count", "restaurada", "--not", "main", cwd=otro) == "1"
    for n in (15, 16):
        sha = git("ls-remote", "origin", f"refs/pull/{n}/head", cwd=clon).split()[0]
        r = subprocess.run(["git", "-C", str(otro), "cat-file", "-e", sha], capture_output=True)
        assert r.returncode != 0, f"el bundle se llevó el commit del PR {n}"
    # git ya no los lista (worktree prune corrió) y el resumen dice por qué quedan los demás
    lista = git("worktree", "list", "--porcelain", cwd=clon)
    assert not any(str(p[k]) in lista for k in borrados)
    resumen = out.strip().splitlines()[-1]
    for k in ("mono: la rama tiene un PR abierto 1", "mono: rama sin PR 1", "mono: cambios sin commitear 1",
              "mono: detached con commits fuera de origin 1", "mono: lo nombra un encargo sin terminar 1",
              "mono: lo nombra una tarjeta viva 1", "mono: actividad en las últimas 24 h 1"):
        assert k in resumen, (k, resumen)
    assert "wapi" not in resumen and str(p["wapi"]) not in out   # nunca se mira
    assert "7 borrados" in resumen
    assert len(list((h / "respaldos").glob("*/*.bundle"))) == 1


def test_barrido_mono_respeta_tope_y_gh_caido(lw, mono, monkeypatch, capsys):
    wt = mono["wt"]
    a = wt("accounts/a", "hermes/accounts-1", push=True)
    b = wt("accounts/b", "hermes/accounts-2", push=True)
    monkeypatch.setattr(lw, "edad", lambda path, clone: 9 * lw.DIA)
    tareas = [{"id": 1, "status": "done", "completed_at": 1}]
    out = correr_main(lw, monkeypatch, capsys, {"hermes/accounts-1": "MERGED", "hermes/accounts-2": "MERGED"}, tareas, "--max", "1")
    assert (not a.exists()) + (not b.exists()) == 1 and "mono: tope por corrida 1" in out
    # sin la lista de PRs no se borra nada del monorepo
    c = wt("accounts/c", "hermes/accounts-3", push=True)
    monkeypatch.setattr(lw, "estados_pr_mono", lambda: None)
    out = correr_main(lw, monkeypatch, capsys, {}, tareas)
    assert c.exists() and "mono: no pude listar los PRs" in out


def test_barrido_mono_no_borra_si_hay_un_proceso_adentro(lw, mono, monkeypatch, capsys):
    a = mono["wt"]("accounts/a", "hermes/accounts-1", push=True)
    monkeypatch.setattr(lw, "edad", lambda path, clone: 9 * lw.DIA)
    pr = subprocess.Popen(["sleep", "30"], cwd=a)
    try:
        out = correr_main(lw, monkeypatch, capsys, {"hermes/accounts-1": "MERGED"}, [{"id": 1, "status": "done", "completed_at": 1}])
    finally:
        pr.kill()
        pr.wait()
    assert a.exists() and "mono: un proceso corre adentro 1" in out


def test_apagado_con_limpieza_off(lw, mono, monkeypatch, capsys):
    a = mono["wt"]("accounts/a", "hermes/accounts-1", push=True)
    (mono["h"] / "pipeline" / "state" / "limpieza-off").touch()
    monkeypatch.setattr(lw, "edad", lambda path, clone: 9 * lw.DIA)
    out = correr_main(lw, monkeypatch, capsys, {"hermes/accounts-1": "MERGED"}, [{"id": 1, "status": "done", "completed_at": 1}])
    assert a.exists() and "apagado" in out


# ---------------------------------------------------------------- conserje.sh: poda de volúmenes
FALSOS = {
    "docker": """#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$1 $2" in
  "volume ls") i=0; while [ "$i" -lt "${FAKE_NVOL:-0}" ]; do echo "vol$i"; i=$((i+1)); done ;;
  "volume prune") echo "Deleted Volumes:"; echo vol0; echo; echo "Total reclaimed space: 1.5GB" ;;
esac
exit 0
""",
    # pgrep falso: «hay pruebas» solo si FAKE_PRUEBAS=1 y lo que se busca son los hooks de repo-tests
    "pgrep": """#!/bin/sh
echo "pgrep $*" >> "$FAKE_LOG"
case "$*" in *repo-tests*) [ "${FAKE_PRUEBAS:-0}" = 1 ] && { echo 4242; exit 0; } ;; esac
exit 1
""",
    "find": "#!/bin/sh\nexit 0\n",       # el conserje real borra restos viejos de /tmp: acá no
    "python3": "#!/bin/sh\nexit 0\n",    # ni avisos a Discord ni el barrido
}


@pytest.fixture
def conserje(tmp_path):
    src = _archivo("conserje.sh")
    h = tmp_path / "home"
    (h / "pipeline" / "state").mkdir(parents=True)
    (h / "pipeline" / "logs").mkdir()
    (h / "pipeline" / "state" / "conserje-barrido.ts").touch()   # el barrido diario ya corrió hoy
    fb = tmp_path / "bin"
    fb.mkdir()
    for n, txt in FALSOS.items():
        (fb / n).write_text(txt)
        (fb / n).chmod(0o755)
    log = tmp_path / "falsos.log"

    def correr(dry=False, nvol=3, pruebas=False, falsos=True):
        env = {"HOME": str(h), "USER": pwd.getpwuid(os.getuid()).pw_name, "PATH": (f"{fb}:" if falsos else "") + "/usr/bin:/bin",
               "FAKE_LOG": str(log), "FAKE_NVOL": str(nvol), "FAKE_PRUEBAS": "1" if pruebas else "0",
               "CONSERJE_DRY": "1" if dry else "0", "LANG": "C.UTF-8"}
        if log.exists():
            log.unlink()
        r = subprocess.run(["bash", str(src)], env=env, capture_output=True, text=True, timeout=120)
        llam = log.read_text() if log.exists() else ""
        clog = h / "pipeline" / "logs" / "conserje.log"
        return r, llam, (clog.read_text() if clog.exists() else "")
    return {"correr": correr, "h": h, "bin": fb}


def test_conserje_poda_volumenes_anonimos(conserje):
    r, llam, clog = conserje["correr"]()
    assert r.returncode == 0, r.stderr
    assert "docker volume ls -q -f dangling=true -f label=com.docker.volume.anonymous" in llam
    assert "docker volume prune -f --filter label=com.docker.volume.anonymous" in llam
    assert re.search(r"volúmenes anónimos colgados podados: 3 \(1\.5GB\)", clog)


def test_conserje_sin_volumenes_no_poda(conserje):
    r, llam, clog = conserje["correr"](nvol=0)
    assert "volume ls" in llam and "volume prune" not in llam and "podados" not in clog


def test_conserje_no_poda_con_pruebas_corriendo(conserje):
    r, llam, clog = conserje["correr"](pruebas=True)
    assert r.returncode == 0
    assert "repo-tests" in llam and "volume" not in llam


def test_conserje_respeta_limpieza_off(conserje):
    (conserje["h"] / "pipeline" / "state" / "limpieza-off").touch()
    r, llam, clog = conserje["correr"]()
    assert "volume" not in llam


def test_conserje_en_seco_no_poda(conserje):
    r, llam, clog = conserje["correr"](dry=True)
    assert r.returncode == 0
    assert "[dry] podaría 3 volúmenes anónimos colgados" in r.stdout
    assert "volume prune" not in llam
    r, llam, _ = conserje["correr"](dry=True, pruebas=True)
    assert "hay pruebas corriendo" in r.stdout and "volume" not in llam


def test_conserje_ve_un_hook_de_pruebas_de_verdad(conserje, tmp_path):
    """Con el pgrep REAL (en seco: el conserje en seco no mata ni borra): un hook de repo-tests vivo frena la poda."""
    hook = conserje["h"] / "pipeline" / "repo-tests" / "fun-api.sh"
    hook.parent.mkdir(parents=True)
    hook.write_text("sleep 30\n")
    pr = subprocess.Popen(["bash", str(hook), "wt", "main", "affected"])
    try:
        time.sleep(0.3)
        (conserje["bin"] / "pgrep").unlink()   # el de verdad
        r, llam, _ = conserje["correr"](dry=True)
    finally:
        pr.kill()
        pr.wait()
    assert "hay pruebas corriendo" in r.stdout, r.stdout + r.stderr
    assert "volume" not in llam


# ---------------------------------------------------------------- hooks de pruebas: docker rm -fv
@pytest.mark.parametrize("nombre", ["fun-api.sh", "fun-api-antes.sh", "wha-link.sh", "acctest-db.sh"])
def test_hooks_sacan_contenedores_con_sus_volumenes(nombre):
    txt = _archivo(nombre).read_text()
    codigo = [l.split("#", 1)[0] for l in txt.splitlines()]
    assert not [l for l in codigo if re.search(r"docker rm -f(\s|$)", l)], "queda un «docker rm -f» sin -v"
    assert any("docker rm -fv" in l for l in codigo)
    # los volúmenes con nombre se siguen montando igual (rm -v no los borra)
    if nombre == "acctest-db.sh":
        assert "-v fc-mysql-acctest-data:/var/lib/mysql" in txt
