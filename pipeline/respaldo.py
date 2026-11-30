#!/usr/bin/env python3
"""Respaldo diario de lo que solo existe en hermes (6-nov, B87; timer fischer-respaldo).

- kanban: ~/.hermes/kanban.db con la API de backup de sqlite (segura con WAL y con lectores y escritores activos), verificada
  con PRAGMA quick_check y comprimida. Antes no había NINGÚN respaldo de la cola (2.761 tarjetas e historia).
- fun-api: `git bundle --all` de ~/repos/fun-api (ramas locales, remotas y tags). Su trabajo es solo local (sin push ni PR) y vivía
  solo en este disco (134 commits).
- estado: los JSON de decisiones del pipeline (specs, pedidos, aprobaciones de Juan, merge-auto, reparto…), sin cuentas ni
  límites.
Se guardan en ~/respaldos/<tipo>/ y se conservan CONSERVAR días. vps2 y vps3 se llevan el último de cada tipo con el verbo
`respaldo <tipo>` de kanban-remoto (así hay copia fuera de hermes). Restaurar: ver ~/pipeline/MAPA.md.
"""
import gzip, os, shutil, sqlite3, subprocess, sys, tarfile, time
from pathlib import Path

HOME = Path.home()
R = HOME / "respaldos"
CONSERVAR = {"kanban": 14, "fun-api": 7, "estado": 14}
ESTADO = ["specs.json", "pedidos.json", "reuniones.json", "requerimientos.json", "ok-juan-prs.json", "merge-auto.json",
          "reparto.json", "presupuesto-prompt-nova.json", "slots.json", "automerge.json", "produccion.jsonl",
          "deploy-ledger.jsonl", "dificultad.json"]
sello = time.strftime("%Y%m%d-%H%M")
errores = []


def podar(tipo):
    archivos = sorted((R / tipo).glob(f"{tipo}-*"))
    limite = time.time() - CONSERVAR[tipo] * 86400
    for f in archivos[:-2]:   # los 2 últimos quedan siempre, aunque sean viejos
        if f.stat().st_mtime < limite:
            f.unlink()


def kanban():
    d = R / "kanban"; d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".kanban-{sello}.db"
    src = sqlite3.connect(f"file:{HOME / '.hermes' / 'kanban.db'}?mode=ro", uri=True, timeout=60)
    dst = sqlite3.connect(tmp)
    src.backup(dst)
    ok = dst.execute("PRAGMA quick_check").fetchone()[0]
    n = dst.execute("SELECT count(*) FROM tasks").fetchone()[0]
    dst.close(); src.close()
    if ok != "ok":
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"quick_check del respaldo: {ok}")
    final = d / f"kanban-{sello}.db.gz"
    with open(tmp, "rb") as a, gzip.open(final.with_suffix(".gz.tmp"), "wb", 6) as b:
        shutil.copyfileobj(a, b)
    os.replace(final.with_suffix(".gz.tmp"), final)
    tmp.unlink()
    return f"kanban: {n} tarjetas, {final.stat().st_size // 1024} KB"


def fun_api():
    clon = HOME / "repos" / "fun-api"
    if not (clon / ".git").exists():
        return "fun-api: sin clon"
    d = R / "fun-api"; d.mkdir(parents=True, exist_ok=True)
    final = d / f"fun-api-{sello}.bundle"
    tmp = d / f".fun-api-{sello}.bundle"
    r = subprocess.run(["git", "-C", str(clon), "bundle", "create", str(tmp), "--all"], capture_output=True, text=True,
                       timeout=1800)
    if r.returncode:
        raise RuntimeError(f"git bundle: {r.stderr[-200:]}")
    v = subprocess.run(["git", "-C", str(clon), "bundle", "verify", "-q", str(tmp)], capture_output=True, text=True, timeout=600)
    if v.returncode:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"bundle verify: {v.stderr[-200:]}")
    os.replace(tmp, final)
    return f"fun-api: {final.stat().st_size // 1024 // 1024} MB"


def estado():
    d = R / "estado"; d.mkdir(parents=True, exist_ok=True)
    st = HOME / "pipeline" / "state"
    final = d / f"estado-{sello}.tar.gz"
    tmp = d / f".estado-{sello}.tar.gz"
    with tarfile.open(tmp, "w:gz") as t:
        for n in ESTADO:
            if (st / n).exists():
                t.add(st / n, arcname=f"state/{n}")
    os.replace(tmp, final)
    return f"estado: {final.stat().st_size // 1024} KB"


hechos = []
for tipo, fn in (("kanban", kanban), ("fun-api", fun_api), ("estado", estado)):
    try:
        hechos.append(fn())
        podar(tipo)
    except Exception as e:
        errores.append(f"{tipo}: {str(e)[:200]}")
print(time.strftime("%FT%T"), "respaldo:", "; ".join(hechos), ("· ERRORES: " + " | ".join(errores)) if errores else "")
if errores:
    try:
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import json, fischer_discord as fd
        fd.post(json.load(open(HOME / "pipeline" / "state" / "discord-channels.json"))["infra"],
                "⚠️ Respaldo diario de hermes con errores: " + " | ".join(errores))
    except Exception:
        pass
    sys.exit(1)
