#!/usr/bin/env python3
"""Batería completa de tests del back de una app, repartida en máquinas de Instabox.

    bateria-instabox.py <app> <worktree> [--shards N] [--seco] [--con-cambios] [...]

Lleva el HEAD del worktree (también una rama hermes/... sin pushear) a N máquinas creadas desde el
snapshot de la app (el `bat-<app>-AAMMDD` más nuevo, o el base), con un git bundle. En cada máquina:
checkout, `composer install`, bases de test locales como el CI de la app, y un shard de la suite con
`--parallel`. Junta los logs TeamCity, separa los rojos que ya se conocen (tests/ci/known-failures.txt
de la app y la línea base del snapshot) y repite los demás en HEAD (intermitentes) y en el merge-base
con origin/main (fallan también en main). Cada máquina se borra apenas baja sus resultados (salvo las
dos que quedan para repetir rojos) y SIEMPRE todas al final (try/finally y --delete-after).

Salida: 0 sin rojos nuevos; 1 con rojos nuevos; 2 batería incompleta (una máquina falló o un shard
se cayó); 3 error de la herramienta (Instabox, git); 75 sin cupo de máquinas; 130 cortada.
"""

from __future__ import annotations

import argparse
import json
import secrets
import shlex
import shutil
import signal
import sys
import tarfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bateria_comun as bc  # noqa: E402

HOME_REMOTO = "/data/home"
REMOTO = f"{HOME_REMOTO}/bateria"
MAQUINA_SH = bc.AQUI / "maquina.sh"
MARCAS = ("::(no compila)", "::(tumba el proceso)")
DIAS_CORRIDAS = 7  # las carpetas de corridas/ más viejas se borran al terminar cada corrida


class Cancelado(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# Plan


@dataclass
class Plan:
    app: str
    cfg: dict
    wt: Path
    sha: str
    rama: str
    sucio: bool
    con_cambios: bool
    snapshot: str
    commit_snapshot: str
    origen_snapshot: str
    bundle: bool
    commits_bundle: int
    base_main: str | None
    archivos: list[str]
    pesos: dict[str, float]
    shards: list[list[str]]
    conflictos: dict[str, list[str]]
    composer_cambio: bool
    conocidos_app: set[str]
    linea_base: set[str]
    phpunit_xml: str
    medidos: int = 0
    excluidos_previos: list[str] = field(default_factory=list)


def planear(args, ib) -> Plan:
    app = args.app
    if app not in bc.APPS:
        raise bc.ErrorBateria(f"app desconocida: {app} (conozco: {', '.join(sorted(bc.APPS))})")
    cfg = bc.APPS[app]
    back = cfg["back"]
    wt = Path(bc.git(Path(args.worktree), "rev-parse", "--show-toplevel"))
    sha = bc.git(wt, "rev-parse", "HEAD")
    rama = bc.git(wt, "rev-parse", "--abbrev-ref", "HEAD")
    sucio = bool(bc.git(wt, "status", "--porcelain", "--untracked-files=normal", "--", back))
    con_cambios = bool(args.con_cambios and sucio)

    if con_cambios:
        phpunit_xml = (wt / back / "phpunit.xml").read_text()
    else:
        phpunit_xml = bc.mostrar(wt, sha, f"{back}/phpunit.xml")
    if not phpunit_xml:
        raise bc.ErrorBateria(f"{wt}: no hay {back}/phpunit.xml en HEAD")

    if args.snapshot:
        snapshot, commit_snap, origen = args.snapshot, args.commit_snapshot or "", "a mano"
        if not commit_snap:
            commit_snap = commit_de_snapshot(ib, args.snapshot) or (
                cfg["commit_base"] if args.snapshot == cfg["snapshot_base"] else ""
            )
        if not commit_snap:
            raise bc.ErrorBateria(f"no sé en qué commit quedó {args.snapshot}: pasa --commit-snapshot")
    else:
        snapshot, commit_snap, origen = bc.elegir_snapshot(ib, app, lambda c: bc.existe_commit(wt, c))
    if not bc.existe_commit(wt, commit_snap):
        raise bc.ErrorBateria(f"el commit del snapshot ({commit_snap[:10]}) no está en {wt}: haz git fetch")
    bundle = bc.hace_falta_bundle(wt, commit_snap)
    commits = int(bc.git(wt, "rev-list", "--count", f"{commit_snap}..HEAD")) if bundle else 0

    base_main = None
    if not args.sin_verificar:
        base_main = bc.git(wt, "merge-base", "HEAD", args.main, check=False) or None

    if con_cambios:
        archivos = bc.archivos_tests_disco(wt, back)
        tam = {a: (wt / back / a).stat().st_size for a in archivos}
        fuentes = {}
        for p in (wt / back / "tests").rglob("*.php"):
            texto = p.read_text(errors="replace")
            if bc.RE_FUNCION.search(texto):
                fuentes[str(p.relative_to(wt / back))] = texto
    else:
        archivos = bc.archivos_tests(wt, sha, back)
        tam = bc.tamanos(wt, sha, back)
        fuentes = bc.fuentes_con_funciones(wt, sha, back)
    if not archivos:
        raise bc.ErrorBateria(f"no encontré tests en {back}/tests/Unit ni tests/Feature")
    conflictos = bc.funciones_globales(fuentes)

    tiempos = bc.tiempos_conocidos(app, wt, sha)
    ruta_lb = bc.ruta_linea_base(snapshot)
    linea_base = bc.leer_lista(ruta_lb.read_text()) if ruta_lb.is_file() else set()
    # Un archivo que ya tumbaba el proceso en el main del snapshot y no cambió se excluye de entrada:
    # si no, cada vez cuesta repetir su shard entero.
    excluidos = sorted(
        a for a in {bc.archivo_de(c) for c in linea_base if c.endswith("::(tumba el proceso)")}
        if a in archivos and not bc.cambio(wt, commit_snap, sha, f"{back}/{a}")
        and not (con_cambios and bc.git(wt, "status", "--porcelain", "--", f"{back}/{a}"))
    )
    corren = [a for a in archivos if a not in set(excluidos)]
    pesos = bc.pesos_archivos(corren, tiempos, tam)
    shards = bc.repartir(pesos, args.shards, conflictos)

    composer_cambio = bc.cambio(wt, commit_snap, sha, f"{back}/composer.lock")
    if con_cambios and bc.git(wt, "status", "--porcelain", "--", f"{back}/composer.lock"):
        composer_cambio = True
    conocidos = bc.leer_lista(bc.mostrar(wt, sha, f"{back}/{cfg.get('conocidos', 'tests/ci/known-failures.txt')}"))
    return Plan(
        app=app, cfg=cfg, wt=wt, sha=sha, rama=rama, sucio=sucio, con_cambios=con_cambios,
        snapshot=snapshot, commit_snapshot=commit_snap, origen_snapshot=origen, bundle=bundle,
        commits_bundle=commits, base_main=base_main, archivos=archivos, pesos=pesos, shards=shards,
        conflictos=conflictos, composer_cambio=composer_cambio, conocidos_app=conocidos,
        linea_base=linea_base, phpunit_xml=phpunit_xml, medidos=sum(1 for a in archivos if a in tiempos),
        excluidos_previos=excluidos,
    )


def commit_de_snapshot(ib, nombre: str) -> str | None:
    for s in ib.snapshots():
        if s.get("name") == nombre:
            m = bc.RE_COMMIT_DESC.search(s.get("description") or "")
            return m.group(1) if m else None
    return None


def imprimir_plan(plan: Plan, args, salida=print) -> None:
    salida(f"batería de {plan.app} @ {plan.sha[:10]} ({plan.rama}) en {len(plan.shards)} máquina(s)")
    if plan.sucio and not plan.con_cambios:
        salida("  aviso: el worktree tiene cambios sin commitear que NO van (solo HEAD; usa --con-cambios)")
    if plan.con_cambios:
        salida("  con los cambios sin commitear del worktree (parche + archivos nuevos)")
    salida(f"  snapshot: {plan.snapshot} ({plan.origen_snapshot}, main {plan.commit_snapshot[:10]})")
    salida(f"  código: {'bundle de ' + str(plan.commits_bundle) + ' commits' if plan.bundle else 'ya está en el snapshot'}"
           f"; composer.lock {'cambió: composer install' if plan.composer_cambio else 'igual'}")
    salida(f"  tests: {len(plan.archivos)} archivos ({plan.medidos} con tiempo medido); "
           f"conocidos de la app: {len(plan.conocidos_app)}; línea base del snapshot: {len(plan.linea_base)}")
    if plan.conflictos:
        salida("  funciones globales repetidas en tests (van a shards distintos): "
               + "; ".join(f"{f}: {', '.join(a)}" for f, a in sorted(plan.conflictos.items())))
    if plan.excluidos_previos:
        salida(f"  no se corren (tumban el proceso en el main del snapshot y no cambiaron): {', '.join(plan.excluidos_previos)}")
    for i, s in enumerate(plan.shards, 1):
        salida(f"  shard {i}: {len(s)} archivos, ~{sum(plan.pesos[a] for a in s):.0f} s de tests en serie")
    if plan.base_main:
        salida(f"  rojos no conocidos: se repiten en HEAD y en el merge-base con {args.main} ({plan.base_main[:10]})")


# ---------------------------------------------------------------------------------------------
# Máquinas


@dataclass
class Maquina:
    i: int
    nombre: str
    archivos: list[str]
    creada: bool = False
    t_crear: float = 0.0
    t_subir: float = 0.0
    t_bajar: float = 0.0
    etapas: dict = field(default_factory=dict)
    resultado: bc.Resultado | None = None
    nocompila: list[str] = field(default_factory=list)
    tumban: list[str] = field(default_factory=list)
    rc_tests: str = ""
    error: str | None = None
    fin_tests: float | None = None
    borrada: bool = False


def leer_etapas(tsv: str) -> dict[str, dict]:
    etapas: dict[str, dict] = {}
    for linea in tsv.splitlines():
        partes = linea.split("\t")
        if len(partes) < 3:
            continue
        nombre, cual, cuando = partes[0], partes[1], partes[2]
        try:
            cuando_f = float(cuando)
        except ValueError:
            continue
        e = etapas.setdefault(nombre, {})
        e[cual] = cuando_f
        if cual == "fin":
            e["rc"] = partes[3] if len(partes) > 3 else ""
    for e in etapas.values():
        if "ini" in e and "fin" in e:
            e["seg"] = e["fin"] - e["ini"]
    return etapas


class Corrida:
    def __init__(self, plan: Plan, args, ib, dormir=time.sleep):
        self.plan, self.args, self.ib, self.dormir = plan, args, ib, dormir
        self.id = args.id or secrets.token_hex(3)
        self.dir = bc.ESTADO / "corridas" / f"{time.strftime('%Y%m%d-%H%M%S')}-{plan.app}-{self.id}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log_archivo = self.dir / "corrida.log"
        self.cancel = threading.Event()
        self.maquinas = [
            Maquina(i, f"bat-{plan.app}-{self.id}-{i}", archivos) for i, archivos in enumerate(plan.shards, 1)
        ]
        self.tiempos: dict[str, float] = {}
        self.limite = 0.0
        # Las dos primeras que terminan bien quedan para repetir rojos (HEAD y main); las demás se
        # borran apenas bajan sus resultados.
        self.reservadas: list[Maquina] = []
        self.lock = threading.Lock()

    def log(self, msg: str) -> None:
        bc.log(msg, self.log_archivo)

    # -- archivos que suben a cada máquina
    def preparar_archivos(self) -> None:
        p = self.plan
        if p.bundle:
            bc.crear_bundle(p.wt, p.commit_snapshot, self.dir / "codigo.bundle")
        comunes = self.dir / "comunes"
        comunes.mkdir(exist_ok=True)
        if p.con_cambios:
            bc.cambios_sin_commitear(p.wt, comunes / "cambios.patch", comunes / "nuevos.tgz")
        conf = (
            f"APP={shlex.quote(p.app)}\nBACK={shlex.quote(p.cfg['back'])}\nSHA={shlex.quote(p.sha)}\n"
            f"MONO={shlex.quote(HOME_REMOTO + '/Funnelchat')}\n"
        )
        for m in self.maquinas:
            d = self.dir / f"m{m.i}"
            d.mkdir(exist_ok=True)
            shutil.copy(MAQUINA_SH, d / "maquina.sh")
            (d / "conf.env").write_text(conf)
            (d / "shard.xml").write_text(bc.phpunit_shard(p.phpunit_xml, m.archivos, f"bateria-{m.i}"))
            for x in comunes.iterdir():
                shutil.copy(x, d / x.name)

    # -- crear y borrar
    def crear(self) -> None:
        p = self.plan
        borrar_en = f"{min(24 * 60, self.args.timeout_min + 15)}m"
        meta = {"uso": "bateria", "app": p.app, "corrida": self.id}

        def uno(m: Maquina) -> None:
            t = bc.ahora()
            ultimo = None
            for intento in range(3):
                if self.cancel.is_set():
                    raise Cancelado()
                try:
                    self.ib.crear(m.nombre, p.snapshot, p.cfg["vcpus"], p.cfg["mem"], borrar_en, meta)
                    m.creada = True
                    m.t_crear = bc.ahora() - t
                    return
                except bc.ErrorBateria as e:
                    ultimo = e
                    m.creada = True  # puede haber quedado a medias: que el finally intente borrarla
                    self.dormir(5 * (intento + 1))
            raise bc.ErrorBateria(f"no pude crear {m.nombre}: {ultimo}")

        with bc.candado(bc.ESTADO / ".cupo.lock"):
            bc.reservar_cupo(self.ib, len(self.maquinas), self.args.espera_cupo_min * 60,
                             aviso=self.log, dormir=self.dormir)
            for m in self.maquinas:
                m.creada = True  # desde aquí el finally las borra aunque el create no vuelva
            with ThreadPoolExecutor(max_workers=len(self.maquinas)) as ex:
                for f in [ex.submit(uno, m) for m in self.maquinas]:
                    f.result()

    def borrar_una(self, m: Maquina) -> bool:
        """Borra una máquina (3 intentos). True si quedó borrada o ya no existía."""
        for intento in range(3):
            try:
                self.ib.borrar(m.nombre)
                m.borrada = True
                return True
            except bc.ErrorBateria as e:
                texto = str(e).lower()
                if any(x in texto for x in ("not found", "not_found", "no such", "404")):
                    m.borrada = True
                    return True
                if intento < 2:
                    self.dormir(3)
        return False

    def borrar(self) -> list[str]:
        aborrar = [m for m in self.maquinas if m.creada and not m.borrada]
        if not aborrar:
            return []
        with ThreadPoolExecutor(max_workers=len(aborrar)) as ex:
            ok = list(ex.map(self.borrar_una, aborrar))
        return [m.nombre for m, b in zip(aborrar, ok) if not b]

    # -- una máquina: subir, lanzar, esperar, bajar
    def esperar(self, m: Maquina, modo: str) -> dict:
        errores = 0
        while True:
            if self.cancel.is_set():
                raise Cancelado()
            try:
                r = self.ib.exec(
                    m.nombre, f"cat {REMOTO}/etapas.tsv 2>/dev/null; test -f {REMOTO}/fin-{modo} && echo __FIN__",
                    timeout=30, check=False,
                )
                errores = 0
                if "__FIN__" in r.stdout:
                    return leer_etapas(r.stdout)
            except bc.ErrorBateria:
                errores += 1
                if errores >= 6:
                    raise
            if bc.ahora() > self.limite:
                raise bc.ErrorBateria(f"{m.nombre}: no terminó «{modo}» en {self.args.timeout_min} min")
            self.dormir(self.args.sondeo)

    def bajar(self, m: Maquina, modo: str) -> Path:
        t = bc.ahora()
        destino = self.dir / f"m{m.i}-{modo}"
        destino.mkdir(exist_ok=True)
        tgz = self.dir / f"m{m.i}-{modo}.tgz"
        self.ib.pull(m.nombre, f"{REMOTO}/salida-{modo}.tgz", tgz)
        with tarfile.open(tgz) as t_:
            for miembro in t_.getmembers():
                if miembro.isfile() and "/" not in miembro.name and not miembro.name.startswith("."):
                    t_.extract(miembro, destino, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        m.t_bajar += bc.ahora() - t
        return destino

    def leer_salida(self, destino: Path, suf: str) -> tuple[bc.Resultado, list[str], list[str], str]:
        tc = destino / f"teamcity-{suf}.txt"
        r = bc.leer_teamcity(tc.read_text(errors="replace")) if tc.is_file() else bc.Resultado()
        leer = lambda n: [l.strip() for l in (destino / n).read_text().splitlines() if l.strip()] if (destino / n).is_file() else []
        rc = (destino / f"rc-{suf}").read_text().strip() if (destino / f"rc-{suf}").is_file() else ""
        return r, leer(f"nocompila-{suf}.txt"), leer(f"tumban-{suf}.txt"), rc

    def trabajar(self, m: Maquina) -> None:
        try:
            t = bc.ahora()
            self.ib.push(m.nombre, self.dir / f"m{m.i}", REMOTO)
            if self.plan.bundle:
                self.ib.push(m.nombre, self.dir / "codigo.bundle", f"{REMOTO}/codigo.bundle")
            m.t_subir = bc.ahora() - t
            self.ib.exec_fondo(m.nombre, f"bash {REMOTO}/maquina.sh todo")
            self.esperar(m, "todo")
            m.fin_tests = bc.ahora()
            destino = self.bajar(m, "todo")
            m.etapas = leer_etapas((destino / "etapas.tsv").read_text()) if (destino / "etapas.tsv").is_file() else {}
            m.resultado, m.nocompila, m.tumban, m.rc_tests = self.leer_salida(destino, "shard")
            fallo = [n for n, e in m.etapas.items() if e.get("rc") not in (None, "", "0") and not n.startswith("fin")]
            if fallo:
                m.error = f"falló la etapa «{fallo[0]}» (ver {destino}/maquina.cola.log)"
            elif m.rc_tests in ("97", "98"):
                m.error = "un proceso de tests se cayó y no se pudo aislar el archivo culpable"
            elif m.resultado.terminados == 0 and len(m.archivos) > len(m.nocompila) + len(m.tumban):
                m.error = "el shard no terminó ningún test"
            self.log(
                f"{m.nombre}: {m.resultado.terminados} tests, {len(m.resultado.fallidos)} en rojo — "
                + ", ".join(f"{n} {bc.hms(e.get('seg'))}" for n, e in m.etapas.items() if "seg" in e and not n.startswith("fin"))
                + (f" — ERROR: {m.error}" if m.error else "")
            )
        except Cancelado:
            m.error = "cancelada"
            return
        except Exception as e:  # noqa: BLE001 — se informa y la corrida sigue con las demás
            m.error = f"{type(e).__name__}: {e}"
            self.log(f"{m.nombre}: ERROR {m.error}")
            (self.dir / f"m{m.i}-error.txt").write_text(traceback.format_exc())
        with self.lock:
            guardar = not m.error and not self.args.sin_verificar and len(self.reservadas) < 2
            if guardar:
                self.reservadas.append(m)
        if not guardar and not self.cancel.is_set():
            self.borrar_una(m)  # si falla, la borra el finally de correr() o su --delete-after

    # -- verificación de rojos no conocidos
    def verificar(self, candidatos: set[str]) -> tuple[set[str], set[str], dict]:
        """Repite los archivos de los candidatos en HEAD y en el merge-base con main.

        Devuelve (intermitentes, fallan_en_main, info).
        """
        p = self.plan
        archivos = sorted({bc.archivo_de(c) for c in candidatos if bc.archivo_de(c).startswith("tests/")})
        info = {"archivos": len(archivos)}
        if not archivos:
            return set(), set(), info
        if len(archivos) > self.args.max_verificar:
            self.log(f"verificación: {len(archivos)} archivos con rojos no conocidos (> {self.args.max_verificar}): no se repiten")
            info["omitida"] = True
            return set(), set(), info
        vivas = [m for m in self.reservadas if not m.borrada]
        if not vivas:
            info["omitida"] = True
            return set(), set(), info
        m1 = vivas[0]
        m2 = vivas[1] if len(vivas) > 1 else vivas[0]
        d = self.dir / "verificar"
        d.mkdir(exist_ok=True)
        # Los archivos que chocan entre sí (misma función global) no pueden ir juntos: grupos aparte.
        grupos = bc.separar_por_conflictos(archivos, p.conflictos)
        trabajos_head = []
        for k, g in enumerate(grupos, 1):
            (d / f"reintento{k}.xml").write_text(bc.phpunit_shard(p.phpunit_xml, g, f"reintento{k}"))
            trabajos_head.append((f"reintento{k}.xml", f"reintento{k}"))
        es_main = p.base_main is not None and p.base_main == p.sha and not p.con_cambios
        trabajos_main = []
        if p.base_main and not es_main:
            xml_main = bc.mostrar(p.wt, p.base_main, f"{p.cfg['back']}/phpunit.xml") or p.phpunit_xml
            en_base = [a for a in archivos if bc.mostrar(p.wt, p.base_main, f"{p.cfg['back']}/{a}") is not None]
            if en_base:
                for k, g in enumerate(bc.separar_por_conflictos(en_base, p.conflictos), 1):
                    (d / f"main{k}.xml").write_text(bc.phpunit_shard(xml_main, g, f"main{k}"))
                    trabajos_main.append((f"main{k}.xml", f"main{k}"))
        info.update({"head": len(trabajos_head), "main": len(trabajos_main), "base_main": p.base_main})

        res_head = bc.Resultado()
        res_main = bc.Resultado()
        corridos_head = set(archivos)
        errores: list[str] = []

        def correr(m: Maquina, trabajos: list, en_main: bool) -> None:
            try:
                for xml, _ in trabajos:
                    self.ib.push(m.nombre, d / xml, f"{REMOTO}/{xml}")
                for k, (xml, suf) in enumerate(trabajos):
                    if en_main and k == 0:
                        # Pasa la máquina al merge-base (sin los cambios sueltos), con sus dependencias y bases.
                        cmd, modo = f"bash {REMOTO}/maquina.sh otro {p.base_main} {xml} {suf}", f"otro-{suf}"
                    else:
                        cmd, modo = f"bash {REMOTO}/maquina.sh tests {xml} {suf}", f"tests-{suf}"
                    self.ib.exec_fondo(m.nombre, cmd)
                    self.esperar(m, modo)
                    destino = self.bajar(m, modo)
                    r, nocomp, tumban, _ = self.leer_salida(destino, suf)
                    r.fallidos |= {f"{a}::(no compila)" for a in nocomp} | {f"{a}::(tumba el proceso)" for a in tumban}
                    (res_main if en_main else res_head).sumar(r)
            except Exception as e:  # noqa: BLE001
                errores.append(f"{m.nombre}: {type(e).__name__}: {e}")

        if m1 is m2 or not trabajos_main:
            correr(m1, trabajos_head, False)
            if trabajos_main and not errores:
                correr(m1, trabajos_main, True)
        else:
            hilos = [
                threading.Thread(target=correr, args=(m1, trabajos_head, False), daemon=True),
                threading.Thread(target=correr, args=(m2, trabajos_main, True), daemon=True),
            ]
            for h in hilos:
                h.start()
            for h in hilos:
                while h.is_alive():
                    h.join(1)
        if self.cancel.is_set():
            raise Cancelado()
        if errores:
            raise bc.ErrorBateria("; ".join(errores))
        intermitentes = {c for c in candidatos if bc.archivo_de(c) in corridos_head and c not in res_head.fallidos}
        if es_main:
            en_main = {c for c in candidatos if c in res_head.fallidos}
        else:
            en_main = {c for c in candidatos if c in res_main.fallidos}
        info["repetidos_rojos"] = len(res_head.fallidos & candidatos)
        return intermitentes, en_main, info

    # -- todo
    def correr(self) -> int:
        p, args = self.plan, self.args
        t0 = bc.ahora()
        self.limite = t0 + args.timeout_min * 60
        estado = {"exit": 3}
        try:
            t = bc.ahora()
            self.preparar_archivos()
            self.tiempos["preparar_local"] = bc.ahora() - t
            if p.bundle:
                self.log(f"bundle: {(self.dir / 'codigo.bundle').stat().st_size / 1e6:.1f} MB")

            t = bc.ahora()
            self.crear()
            self.tiempos["crear"] = bc.ahora() - t
            self.log(f"{len(self.maquinas)} máquinas creadas en {bc.hms(self.tiempos['crear'])} desde {p.snapshot}")

            t = bc.ahora()
            hilos = [threading.Thread(target=self.trabajar, args=(m,), daemon=True) for m in self.maquinas]
            for h in hilos:
                h.start()
            for h in hilos:
                while h.is_alive():
                    h.join(1)
            self.tiempos["en_maquinas"] = bc.ahora() - t

            t = bc.ahora()
            total = bc.Resultado()
            for m in self.maquinas:
                if m.resultado:
                    total.sumar(m.resultado)
                total.fallidos |= {f"{a}::(no compila)" for a in m.nocompila}
                total.fallidos |= {f"{a}::(tumba el proceso)" for a in m.tumban}
            total.fallidos |= {f"{a}::(tumba el proceso)" for a in p.excluidos_previos}
            conocidos = total.fallidos & (p.conocidos_app | p.linea_base)
            candidatos = total.fallidos - conocidos
            errores = [m for m in self.maquinas if m.error]
            self.tiempos["juntar"] = bc.ahora() - t

            intermitentes, en_main, info_v = set(), set(), {}
            if candidatos and not args.sin_verificar and not errores:
                t = bc.ahora()
                self.log(f"{len(candidatos)} rojos no conocidos: se repiten en HEAD y en main")
                try:
                    intermitentes, en_main, info_v = self.verificar(candidatos)
                except Cancelado:
                    raise
                except Exception as e:  # noqa: BLE001
                    info_v = {"error": f"{type(e).__name__}: {e}"}
                    self.log(f"verificación: ERROR {info_v['error']}")
                self.tiempos["verificar"] = bc.ahora() - t
            nuevos = candidatos - intermitentes - en_main

            if total.segundos_por_archivo:
                bc.guardar_tiempos(p.app, total.segundos_por_archivo)

            codigo = 1 if nuevos else (2 if errores else 0)
            estado = dict(
                exit=codigo, total=total, conocidos=conocidos, en_main=en_main, intermitentes=intermitentes,
                nuevos=nuevos, errores=errores, info_v=info_v,
            )
            return codigo
        except bc.SinCupo as e:
            self.log(f"sin cupo: {e}")
            estado = {"exit": 75, "error": str(e)}
            return 75
        except (KeyboardInterrupt, Cancelado):
            self.log("cortada: borro las máquinas")
            estado = {"exit": 130, "error": "cortada"}
            return 130
        except bc.ErrorBateria as e:
            self.log(f"ERROR: {e}")
            estado = {"exit": 3, "error": str(e)}
            return 3
        finally:
            self.cancel.set()
            t = bc.ahora()
            fallidas = self.borrar()
            self.tiempos["borrar"] = bc.ahora() - t
            self.tiempos["total"] = bc.ahora() - t0
            if fallidas:
                self.log(f"NO pude borrar: {', '.join(fallidas)} (se borran solas por --delete-after)")
            elif any(m.creada for m in self.maquinas):
                self.log(f"máquinas borradas en {bc.hms(self.tiempos['borrar'])}")
            try:
                self.informe(estado, fallidas)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            # el bundle y los .tgz pesan decenas de MB por corrida; los logs extraídos se quedan 7 días
            bc.aligerar_corrida(self.dir)
            bc.podar(self.dir.parent, DIAS_CORRIDAS)

    # -- informe
    def tiempos_por_etapa(self) -> dict[str, float | None]:
        def peor(f) -> float | None:
            vals = [f(m) for m in self.maquinas]
            vals = [v for v in vals if v is not None]
            return max(vals) if vals else None

        seg = lambda m, n: m.etapas.get(n, {}).get("seg")
        return {
            "crear": self.tiempos.get("crear"),
            "llevar_codigo": peor(lambda m: (m.t_subir + (seg(m, "codigo") or 0)) if m.etapas else None),
            "servicios": peor(lambda m: seg(m, "servicios")),
            "dependencias": peor(lambda m: seg(m, "dependencias")),
            "bases": peor(lambda m: seg(m, "bases")),
            "tests": peor(lambda m: seg(m, "tests")),
            "juntar": (peor(lambda m: m.t_bajar or None) or 0) + self.tiempos.get("juntar", 0),
            "verificar": self.tiempos.get("verificar"),
            "borrar": self.tiempos.get("borrar"),
            "total": self.tiempos.get("total"),
        }

    def informe(self, estado: dict, fallidas: list[str]) -> None:
        p = self.plan
        tiempos = self.tiempos_por_etapa()
        res = {
            "app": p.app, "sha": p.sha, "rama": p.rama, "worktree": str(p.wt), "con_cambios": p.con_cambios,
            "snapshot": p.snapshot, "commit_snapshot": p.commit_snapshot, "base_main": p.base_main,
            "shards": len(self.maquinas), "id": self.id, "exit": estado.get("exit"), "error": estado.get("error"),
            "tiempos": {k: (round(v, 1) if v is not None else None) for k, v in tiempos.items()},
            "maquinas": [
                {
                    "nombre": m.nombre, "archivos": len(m.archivos), "error": m.error,
                    "terminados": m.resultado.terminados if m.resultado else 0,
                    "rojos": len(m.resultado.fallidos) if m.resultado else 0,
                    "crear": round(m.t_crear, 1), "subir": round(m.t_subir, 1), "bajar": round(m.t_bajar, 1),
                    "etapas": {n: round(e["seg"], 1) for n, e in m.etapas.items() if "seg" in e},
                }
                for m in self.maquinas
            ],
            "sin_borrar": fallidas,
        }
        total: bc.Resultado | None = estado.get("total")
        if total is not None:
            res["tests"] = {
                "terminados": total.terminados,
                "rojos": len(total.fallidos),
                "conocidos": sorted(estado["conocidos"]),
                "fallan_en_main": sorted(estado["en_main"]),
                "intermitentes": sorted(estado["intermitentes"]),
                "nuevos": sorted(estado["nuevos"]),
                "mensajes": {k: total.mensajes.get(k, "") for k in sorted(estado["nuevos"])},
            }
            res["verificacion"] = estado.get("info_v", {})
        (self.dir / "resultado.json").write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n")
        with open(bc.ESTADO / "corridas.jsonl", "a") as f:
            f.write(json.dumps({k: res[k] for k in ("app", "sha", "rama", "shards", "exit", "tiempos", "id")}
                               | {"fecha": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                  "terminados": res.get("tests", {}).get("terminados"),
                                  "nuevos": len(res.get("tests", {}).get("nuevos", []))}) + "\n")

        print()
        print(f"== Batería de {p.app} @ {p.sha[:10]} ({p.rama}) en {len(self.maquinas)} máquinas, snapshot {p.snapshot}")
        if total is not None:
            print(f"Tests: {total.terminados} terminados, {len(total.fallidos)} en rojo")
            print(f"  conocidos (known-failures.txt de la app o línea base del snapshot): {len(estado['conocidos'])}")
            if estado["en_main"]:
                print(f"  fallan también en main ({(p.base_main or '')[:10]}): {len(estado['en_main'])}")
            if estado["intermitentes"]:
                print(f"  intermitentes (pasaron al repetirlos): {len(estado['intermitentes'])}")
                for c in sorted(estado["intermitentes"])[:20]:
                    print(f"    ~ {c}")
            print(f"  NUEVOS: {len(estado['nuevos'])}")
            for c in sorted(estado["nuevos"])[:80]:
                print(f"    ✗ {c}")
                msj = total.mensajes.get(c)
                if msj:
                    print(f"        {msj[:200]}")
            if len(estado["nuevos"]) > 80:
                print(f"    … y {len(estado['nuevos']) - 80} más (resultado.json)")
            if estado.get("info_v", {}).get("omitida"):
                print("  (no se repitieron: demasiados archivos; algunos «nuevos» pueden ser de main)")
            if estado.get("info_v", {}).get("error"):
                print(f"  (la verificación falló: {estado['info_v']['error']})")
        for m in estado.get("errores", []) or []:
            print(f"  máquina {m.nombre}: {m.error}")
        if estado.get("error"):
            print(f"ERROR: {estado['error']}")
        orden = ["crear", "llevar_codigo", "servicios", "dependencias", "bases", "tests", "juntar", "verificar", "borrar", "total"]
        print("Tiempos: " + " · ".join(f"{k.replace('_', ' ')} {bc.hms(tiempos[k])}" for k in orden if tiempos.get(k) is not None))
        print(f"Resultado: {self.dir / 'resultado.json'}")
        print(f"Salida: {estado.get('exit')}")


# ---------------------------------------------------------------------------------------------


def argumentos(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("app", choices=sorted(bc.APPS))
    ap.add_argument("worktree")
    ap.add_argument("--shards", type=int, default=bc.MAX_MAQUINAS, help=f"máquinas (1-{bc.MAX_MAQUINAS}; por defecto {bc.MAX_MAQUINAS})")
    ap.add_argument("--seco", action="store_true", help="solo muestra el plan: no crea máquinas")
    ap.add_argument("--con-cambios", action="store_true", help="lleva también los cambios sin commitear del worktree")
    ap.add_argument("--snapshot", help="snapshot a usar (por defecto el bat-<app>-* más nuevo o el base)")
    ap.add_argument("--commit-snapshot", help="commit en el que quedó --snapshot (si su descripción no lo dice)")
    ap.add_argument("--main", default="origin/main", help="ref de main para el merge-base (por defecto origin/main)")
    ap.add_argument("--sin-verificar", action="store_true", help="no repite los rojos no conocidos en HEAD ni en main")
    ap.add_argument("--max-verificar", type=int, default=120, help="tope de archivos a repetir (por defecto 120)")
    ap.add_argument("--timeout-min", type=int, default=30, help="tope de la corrida en minutos (por defecto 30)")
    ap.add_argument("--espera-cupo-min", type=int, default=10, help="cuánto esperar cupo de máquinas (por defecto 10)")
    ap.add_argument("--sondeo", type=float, default=5.0, help=argparse.SUPPRESS)
    ap.add_argument("--id", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if not 1 <= a.shards <= bc.MAX_MAQUINAS:
        ap.error(f"--shards va de 1 a {bc.MAX_MAQUINAS}")
    return a


def main(argv=None, ib=None, dormir=time.sleep) -> int:
    args = argumentos(argv)

    def cortar(signum, _frame):
        raise KeyboardInterrupt()

    if threading.current_thread() is threading.main_thread():
        for s in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, cortar)
    try:
        ib = ib or bc.Instabox()
        plan = planear(args, ib)
    except bc.ErrorBateria as e:
        bc.eprint(f"bateria-instabox: {e}")
        return 3
    imprimir_plan(plan, args)
    if args.seco:
        return 0
    return Corrida(plan, args, ib, dormir=dormir).correr()


if __name__ == "__main__":
    sys.exit(main())
