#!/usr/bin/env python3
"""Arma los snapshots `bat-<app>-AAMMDD` que usa bateria-instabox.py, desde origin/main al día.

    refrescar-snapshots-instabox.py [app...] [--seco] [--dias 2] [--sin-suite] [--sin-fetch]

Por app: crea una máquina desde el snapshot de batería más nuevo (o el base), le lleva origin/main con
un bundle, instala dependencias, deja las bases de test como el CI y corre la suite completa una vez
(en grupos que no choquen por funciones globales repetidas). Eso deja las bases de cada proceso ya
armadas (accounts las reusa si no cambió nada que las defina) y da la línea base de main en ese
entorno (lineas-base/<snapshot>.txt), que la batería cuenta como rojos conocidos. Después detiene
MySQL y Redis limpios, guarda el snapshot con `main=<sha>` en la descripción, borra la máquina y
borra los `bat-<app>-*` de más de --dias días (nunca el recién hecho ni otros snapshots).

Salida: 0 si todas las apps quedaron al día; 1 si alguna falló.
"""

from __future__ import annotations

import argparse
import datetime as dt
import secrets
import shlex
import shutil
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bateria_comun as bc  # noqa: E402

HOME_REMOTO = "/data/home"
REMOTO = f"{HOME_REMOTO}/bateria"
MAQUINA_SH = bc.AQUI / "maquina.sh"


def _fecha(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def nombre_snapshot(app: str, snaps: list[dict], ahora: float) -> str:
    base = f"bat-{app}-{time.strftime('%y%m%d', time.gmtime(ahora))}"
    usados = {s.get("name") for s in snaps}
    if base not in usados:
        return base
    for letra in "bcdefghijklmnopqrstuvwxyz":
        if f"{base}-{letra}" not in usados:
            return f"{base}-{letra}"
    raise bc.ErrorBateria(f"demasiados snapshots {base}-*")


def snapshots_a_borrar(snaps: list[dict], app: str, dias: float, ahora: float, conservar: set[str]) -> list[str]:
    """Los `bat-<app>-AAMMDD[-x]` creados hace más de `dias` días (nunca los de `conservar`)."""
    import re

    patron = re.compile(bc.RE_SNAPSHOT.format(app=re.escape(app)))
    res = []
    for s in snaps:
        nombre = s.get("name", "")
        if not patron.match(nombre) or nombre in conservar or not s.get("createdAt"):
            continue
        if ahora - _fecha(s["createdAt"]) > dias * 86400:
            res.append(nombre)
    return sorted(res)


def esperar_snapshot(ib, nombre: str, limite_s: float, dormir=time.sleep) -> dict:
    fin = bc.ahora() + limite_s
    while True:
        for s in ib.snapshots():
            if s.get("name") == nombre:
                if s.get("status") == "ready":
                    return s
                if s.get("status") in ("failed", "error"):
                    raise bc.ErrorBateria(f"el snapshot {nombre} quedó {s.get('status')}")
        if bc.ahora() > fin:
            raise bc.ErrorBateria(f"el snapshot {nombre} no quedó listo en {bc.hms(limite_s)}")
        dormir(10)


def esperar_fin(ib, maquina: str, modo: str, limite_s: float, dormir=time.sleep) -> None:
    fin = bc.ahora() + limite_s
    while True:
        r = ib.exec(maquina, f"test -f {REMOTO}/fin-{modo} && echo __FIN__", timeout=30, check=False)
        if "__FIN__" in r.stdout:
            return
        if bc.ahora() > fin:
            raise bc.ErrorBateria(f"{maquina}: «{modo}» no terminó en {bc.hms(limite_s)}")
        dormir(10)


def refrescar(app: str, args, ib, dormir=time.sleep) -> bool:
    cfg = bc.APPS[app]
    repo = Path(args.repo)
    t0 = bc.ahora()
    ahora = time.time()
    log_archivo = bc.ESTADO / "refresco.log"
    log = lambda m: bc.log(f"[{app}] {m}", log_archivo)  # noqa: E731

    if not args.sin_fetch and not args.seco:
        bc.git(repo, "fetch", "-q", "origin", "main")
    sha = bc.git(repo, "rev-parse", args.main)
    snaps = ib.snapshots()
    origen, commit_origen, tipo = bc.elegir_snapshot(ib, app, lambda c: bc.existe_commit(repo, c))
    if tipo == "refrescado" and commit_origen == sha and not args.forzar:
        log(f"{origen} ya está en main {sha[:10]}: no hago otro")
        borrar_viejos(app, args, ib, snaps, {origen}, log, ahora)
        return True
    nombre = nombre_snapshot(app, snaps, ahora)
    commits = bc.git(repo, "rev-list", "--count", f"{commit_origen}..{sha}")
    archivos = bc.archivos_tests(repo, sha, cfg["back"])
    conflictos = bc.funciones_globales(bc.fuentes_con_funciones(repo, sha, cfg["back"]))
    # Del archivo más pesado al más liviano (paratest los da en el orden del XML): sin cola al final.
    pesos = bc.pesos_archivos(archivos, bc.tiempos_conocidos(app, repo, sha), bc.tamanos(repo, sha, cfg["back"]))
    grupos = [] if args.sin_suite else bc.separar_por_conflictos(archivos, conflictos, pesos)
    log(f"{nombre} desde {origen} ({commit_origen[:10]}) + {commits} commits hasta main {sha[:10]}; "
        f"suite: {'no' if args.sin_suite else f'{len(archivos)} archivos en {len(grupos)} grupo(s)'}")
    if args.seco:
        viejos = snapshots_a_borrar(snaps, app, args.dias, ahora, {origen})
        log(f"(seco) borraría por viejos: {', '.join(viejos) or 'ninguno'}")
        return True

    id_ = "r" + secrets.token_hex(3)
    maquina = f"bat-{app}-{id_}-1"
    d = bc.ESTADO / "refrescos" / f"{time.strftime('%Y%m%d-%H%M%S')}-{app}-{id_}"
    subir = d / "subir"
    subir.mkdir(parents=True)
    shutil.copy(MAQUINA_SH, subir / "maquina.sh")
    (subir / "conf.env").write_text(
        f"APP={shlex.quote(app)}\nBACK={shlex.quote(cfg['back'])}\nSHA={shlex.quote(sha)}\n"
        f"MONO={shlex.quote(HOME_REMOTO + '/Funnelchat')}\n"
    )
    phpunit = bc.mostrar(repo, sha, f"{cfg['back']}/phpunit.xml") or ""
    xmls = []
    for k, g in enumerate(grupos, 1):
        (subir / f"g{k}.xml").write_text(bc.phpunit_shard(phpunit, g, f"g{k}"))
        xmls.append(f"g{k}.xml")
    bundle = d / "codigo.bundle"
    if commits != "0":
        bc.git(repo, "bundle", "create", "-q", str(bundle), args.main, f"^{commit_origen}")

    creada = False
    ok = False
    try:
        with bc.candado(bc.ESTADO / ".cupo.lock"):
            bc.reservar_cupo(ib, 1, 30 * 60, aviso=log, dormir=dormir)
            creada = True
            ib.crear(maquina, origen, cfg["vcpus"], cfg["mem"], "3h",
                     {"uso": "bateria", "app": app, "rol": "refresco", "corrida": id_})
        t = bc.ahora()
        ib.push(maquina, subir, REMOTO)
        if bundle.exists():
            ib.push(maquina, bundle, f"{REMOTO}/codigo.bundle")
        ib.exec_fondo(maquina, f"bash {REMOTO}/maquina.sh refresco {' '.join(xmls)}")
        esperar_fin(ib, maquina, "refresco", args.timeout_min * 60, dormir)
        ib.pull(maquina, f"{REMOTO}/salida-refresco.tgz", d / "salida-refresco.tgz")
        import tarfile

        salida = d / "salida"
        salida.mkdir()
        with tarfile.open(d / "salida-refresco.tgz") as tf:
            for m in tf.getmembers():
                if m.isfile() and "/" not in m.name:
                    tf.extract(m, salida, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        etapas = (salida / "etapas.tsv").read_text() if (salida / "etapas.tsv").is_file() else ""
        rc = ib.exec(maquina, f"cat {REMOTO}/rc-refresco", timeout=30, check=False).stdout.strip()
        if rc != "0":
            raise bc.ErrorBateria(f"la preparación falló (rc {rc!r}); ver {salida}/maquina.cola.log")
        total = bc.Resultado()
        for x in xmls:
            s = x[: -len(".xml")]
            tc = salida / f"teamcity-{s}.txt"
            if tc.is_file():
                total.sumar(bc.leer_teamcity(tc.read_text(errors="replace")))
            for sufijo, marca in (("nocompila", "(no compila)"), ("tumban", "(tumba el proceso)")):
                f = salida / f"{sufijo}-{s}.txt"
                if f.is_file():
                    total.fallidos |= {f"{l.strip()}::{marca}" for l in f.read_text().splitlines() if l.strip()}
        if xmls and total.terminados == 0:
            raise bc.ErrorBateria("la suite de main no terminó ningún test")
        log(f"suite de main: {total.terminados} tests, {len(total.fallidos)} en rojo, en {bc.hms(bc.ahora() - t)}")

        r = ib.exec(maquina, f"bash {REMOTO}/maquina.sh sellar", timeout=240, check=False)
        if r.returncode != 0:
            raise bc.ErrorBateria(f"sellar falló: {bc._corto(r.stderr or r.stdout)}")
        desc = (f"bateria {app}: main={sha} fecha={time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime())} "
                f"desde={origen} rojos={len(total.fallidos) if xmls else 'sin-suite'}")
        t = bc.ahora()
        ib.guardar_snapshot(maquina, nombre, desc)
        esperar_snapshot(ib, nombre, 40 * 60, dormir)
        log(f"snapshot {nombre} listo en {bc.hms(bc.ahora() - t)}")

        if xmls:
            lb = bc.ruta_linea_base(nombre)
            lb.parent.mkdir(parents=True, exist_ok=True)
            lb.write_text(f"# rojos de main {sha} en {nombre} ({total.terminados} tests)\n"
                          + "".join(f"{c}\n" for c in sorted(total.fallidos)))
            bc.guardar_tiempos(app, total.segundos_por_archivo)
        (d / "etapas.tsv").write_text(etapas)
        ok = True
        borrar_viejos(app, args, ib, ib.snapshots(), {nombre}, log, ahora)
        return True
    except Exception as e:  # noqa: BLE001
        log(f"ERROR: {type(e).__name__}: {e}")
        (d / "error.txt").write_text(traceback.format_exc())
        return False
    finally:
        if creada:
            for intento in range(3):
                try:
                    ib.borrar(maquina)
                    break
                except bc.ErrorBateria as e:
                    if any(x in str(e).lower() for x in ("not found", "not_found", "404")):
                        break
                    dormir(5)
        log(f"{'listo' if ok else 'falló'} en {bc.hms(bc.ahora() - t0)}; máquina {maquina} borrada")
        bc.aligerar_corrida(d)
        bc.podar(d.parent, 14)


def borrar_viejos(app, args, ib, snaps, conservar, log, ahora) -> None:
    for viejo in snapshots_a_borrar(snaps, app, args.dias, ahora, conservar):
        try:
            ib.borrar_snapshot(viejo)
            log(f"borrado el snapshot viejo {viejo}")
            lb = bc.ruta_linea_base(viejo)
            if lb.is_file():
                lb.unlink()
        except bc.ErrorBateria as e:
            log(f"no pude borrar {viejo}: {e}")


def main(argv=None, ib=None, dormir=time.sleep) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("apps", nargs="*", default=sorted(bc.APPS), help="por defecto, todas las de bateria_comun.APPS")
    ap.add_argument("--seco", action="store_true", help="dice qué haría, sin crear máquinas ni borrar nada")
    ap.add_argument("--dias", type=float, default=2, help="borra los bat-<app>-* de más de estos días (2)")
    ap.add_argument("--repo", default=str(bc.REPO_DEFECTO), help="clon del monorepo (por defecto ~/repos/Funnelchat)")
    ap.add_argument("--main", default="origin/main", help="ref a llevar (origin/main)")
    ap.add_argument("--sin-fetch", action="store_true", help="no hace git fetch antes")
    ap.add_argument("--sin-suite", action="store_true", help="no corre la suite (sin línea base ni bases armadas)")
    ap.add_argument("--forzar", action="store_true", help="arma uno nuevo aunque el más nuevo ya esté en main")
    ap.add_argument("--timeout-min", type=int, default=60)
    args = ap.parse_args(argv)
    for a in args.apps:
        if a not in bc.APPS:
            ap.error(f"app desconocida: {a}")
    ib = ib or bc.Instabox()
    ok = True
    for app in args.apps:
        try:
            ok = refrescar(app, args, ib, dormir) and ok
        except bc.ErrorBateria as e:
            bc.log(f"[{app}] ERROR: {e}", bc.ESTADO / "refresco.log")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
