#!/usr/bin/env python3
"""Orden diario de hermes (6-nov, B87). Lo llama conserje.sh una vez por día, después de limpiar-worktrees.py.

La auditoría del 6-nov encontró que nada podaba: 659 MB de líneas base, 290 respaldos .bak al lado de los scripts vivos,
copias viejas del runner en tmp-op/ y staging/ que un agente citó como vigentes, logs sin rotar, 40 GB de cachés y
claude-off-* vencidos que la consola contaba como cuentas apagadas. Cada regla es conservadora y anota lo que hace.

- baselines/: run-*.tsv (temporales de suite-regression) de más de 1 día; incompleto-* de más de 7 días; de las líneas base
  <repo>-<sha>.tsv se conservan las 4 más nuevas por repo y todas las de menos de 14 días. Antes de borrar una que vigila la
  integridad se anota en state/integridad/retirados.json (si no, el runner la «restaura»).
- respaldos .bak en ~/pipeline, state/, repo-tests/, ~/.hermes/scripts y ~/.local/bin: quedan los 3 más nuevos por archivo;
  el resto va a archivo-bak/<carpeta>/.
- archivo-bak/: lo que lleva más de 60 días ahí se borra (es la papelera, no un respaldo: el respaldo es respaldo.py).
- tmp-op/ (borradores del operador): más de 14 días -> archivo-bak/tmp-op/. Nunca funapi-base.* (los usa repo-tests/fun-api.sh).
- state/staging/: más de 14 días -> archivo-bak/staging/.
- state/claude-off-*: los que ya vencieron (la primera palabra es el momento en que la cuenta vuelve).
- state/qa, upstream, prompts, claude-sessions, auditor, atacante, gatekeeper, gate-logs: más de 60 días.
- logs: kiro-runner.log y logs/*.log de más de 5 MB se rotan (copias .1.gz y .2.gz y se vacían en el lugar).
- lecciones-operacion.md: regenera su índice.
- integridad/: la carpeta foto/ vieja (327 MB) ya no la usa el runner nuevo (objetos/).
- cachés (una vez por semana, solo con la cola sin tareas corriendo y sin npm/pnpm/uv/bun en marcha): npm cache verify, pnpm store prune, uv cache prune.
Uso: orden.py [--dry]     state/orden-off lo apaga.
"""
import argparse, gzip, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
P = HOME / "pipeline"
ST = P / "state"
ARCH = P / "archivo-bak"
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:{HOME}/.bun/bin:/usr/local/bin:/usr/bin:/bin"}
DIA = 86400
ahora = time.time()
hecho = {}


def cuenta(k, n=1):
    hecho[k] = hecho.get(k, 0) + n


def edad(p):
    try:
        return ahora - p.stat().st_mtime
    except FileNotFoundError:
        return 0


def borrar(p, dry, k):
    if dry:
        cuenta(k); return
    try:
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
        cuenta(k)
    except FileNotFoundError:
        pass


def archivar(p, carpeta, dry, k):
    dst = ARCH / carpeta
    if dry:
        cuenta(k); return
    dst.mkdir(parents=True, exist_ok=True)
    destino = dst / p.name
    if destino.exists():
        destino = dst / f"{p.name}.{int(ahora)}"
    shutil.move(str(p), str(destino))
    t = time.time()
    for x in ([destino] + list(destino.rglob("*")) if destino.is_dir() else [destino]):
        try:   # la papelera cuenta desde que se archivó, no desde la fecha del archivo
            os.utime(x, (t, t), follow_symlinks=False)
        except Exception:
            pass
    cuenta(k)


def retirar(rels, dry):
    """Anota rutas en retirados.json para que la integridad no las restaure."""
    if dry or not rels:
        return
    f = ST / "integridad" / "retirados.json"
    try:
        actual = json.loads(f.read_text())
    except Exception:
        actual = []
    nuevo = list(dict.fromkeys(actual + rels))[-3000:]
    t = f.with_suffix(".tmp"); t.write_text(json.dumps(nuevo, indent=1)); t.replace(f)


def baselines(dry):
    d = P / "baselines"
    if not d.exists():
        return
    por_repo, quitar = {}, []
    for f in d.iterdir():
        if not f.is_file():
            continue
        if f.name.startswith("run-") and edad(f) > DIA:
            quitar.append((f, "baselines temporales"))
        elif f.name.startswith("incompleto-") and edad(f) > 7 * DIA:
            quitar.append((f, "baselines incompletas"))
        elif f.suffix == ".tsv":
            m = re.match(r"(.+?)-[0-9a-f]{7,}", f.name)
            if m:
                por_repo.setdefault(m.group(1), []).append(f)
    for repo, fs in por_repo.items():
        fs.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        for f in fs[4:]:
            if edad(f) > 14 * DIA:
                quitar.append((f, "baselines viejas"))
    retirar([str(f.relative_to(HOME)) for f, _ in quitar if f.suffix == ".tsv"], dry)
    for f, k in quitar:
        borrar(f, dry, k)


def respaldos_bak(dry):
    for carpeta, dest in ((P, "pipeline"), (ST, "state"), (P / "repo-tests", "repo-tests"), (HOME / ".hermes" / "scripts", "scripts"),
                          (HOME / ".local" / "bin", "bin"), (P / "notas", "notas")):
        if not carpeta.exists():
            continue
        if dest == "repo-tests" and not (ST / "integridad" / "objetos").exists():
            continue   # el runner viejo vigila repo-tests/* con los .bak incluidos: esperar al runner nuevo
        grupos = {}
        for f in carpeta.iterdir():
            if f.is_file() and ".bak" in f.name:
                grupos.setdefault(f.name.split(".bak")[0], []).append(f)
        for base, fs in grupos.items():
            fs.sort(key=lambda x: x.stat().st_mtime, reverse=True)
            for f in fs[3:]:
                archivar(f, dest, dry, ".bak archivados")


def papelera(dry):
    if not ARCH.exists():
        return
    for f in ARCH.rglob("*"):
        if f.is_file() and edad(f) > 60 * DIA:
            borrar(f, dry, "papelera vaciada (más de 60 días)")


def borradores(dry):
    t = P / "tmp-op"
    if t.exists():
        for f in t.iterdir():
            if f.name.startswith("funapi-base.") or edad(f) <= 14 * DIA:
                continue
            if f.is_dir() and any(edad(x) <= 14 * DIA for x in list(f.rglob("*"))[:5000]):
                continue
            archivar(f, "tmp-op", dry, "borradores de tmp-op archivados")
    s = ST / "staging"
    if s.exists():
        for f in s.iterdir():
            if edad(f) > 14 * DIA:
                archivar(f, "staging", dry, "copias viejas de staging archivadas")


def claude_off(dry):
    for f in ST.glob("claude-off-*"):
        try:
            vuelve = float(f.read_text().split()[0])
        except Exception:
            continue
        if vuelve < ahora - 3600:
            borrar(f, dry, "claude-off vencidos")


def estado_viejo(dry):
    for n in ("qa", "upstream", "prompts", "claude-sessions", "auditor", "atacante", "gatekeeper", "gate-logs"):
        d = ST / n
        if not d.exists():
            continue
        for f in d.iterdir():
            if edad(f) > 60 * DIA and not (f.is_dir() and any(edad(x) <= 60 * DIA for x in f.rglob("*"))):
                borrar(f, dry, f"state/{n} de más de 60 días")


def logs(dry):
    """Todos los escritores abren en append (>> o open('a')): truncar en el lugar no deja huecos. Dos generaciones."""
    for f in [P / "kiro-runner.log", *(P / "logs").glob("*.log")]:
        if f.exists() and f.stat().st_size > 5 * 1024 * 1024:
            if not dry:
                g1, g2 = f.with_name(f.name + ".1.gz"), f.with_name(f.name + ".2.gz")
                if g1.exists():
                    os.replace(g1, g2)
                with open(f, "rb") as a, gzip.open(g1, "wb") as b:
                    shutil.copyfileobj(a, b)
                with open(f, "r+b") as a:
                    a.truncate(0)
            cuenta("logs rotados")


def foto_vieja(dry):
    d = ST / "integridad" / "foto"
    objetos = ST / "integridad" / "objetos"
    # solo cuando el runner nuevo ya trabaja con objetos/ (y la foto vieja no se tocó en 1 día)
    if d.exists() and objetos.exists() and edad(d) > DIA:
        borrar(d, dry, "foto de integridad vieja (327 MB)")


def caches(dry):
    marca = ST / "orden-caches.ts"
    if marca.exists() and edad(marca) < 7 * DIA:
        return
    r = subprocess.run(["hermes", "kanban", "list", "--json", "--status", "running"], capture_output=True, text=True, env=ENV, timeout=300)
    try:
        d = json.loads(r.stdout)
        d = d if isinstance(d, list) else d["tasks"]
        assert isinstance(d, list) and r.returncode == 0
    except Exception:
        cuenta("cachés: no pude leer la cola, no podo"); return
    ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
    if d or re.search(r"(^|/)(npm|pnpm|uv|bun|npx)( |$)", ps, re.M):
        cuenta("cachés: esperan a que la cola esté sin tareas")
        return
    for cmd in (["npm", "cache", "verify"], ["pnpm", "store", "prune"], ["uv", "cache", "prune"]):
        if dry or shutil.which(cmd[0], path=ENV["PATH"]) is None:
            continue
        subprocess.run(cmd, capture_output=True, env=ENV, timeout=3600, cwd=str(HOME))
        cuenta(f"caché {cmd[0]} podada")
    if not dry:
        marca.touch()


def indice_lecciones(dry):
    """El índice de arriba de lecciones-operacion.md (casos B por fecha y tablas A-E) se regenera cada día."""
    f = P / "lecciones-operacion.md"
    if f.exists() and not dry and regenerar(f):
        cuenta("índice de lecciones regenerado")


def regenerar(f):
    """Reescribe el bloque entre <!-- indice --> y <!-- /indice --> (o lo crea antes de la sección A)."""
    s = f.read_text()
    filas = []
    for m in re.finditer(r"^## (B\d+) · ([^·]+?) · (.+)$", s, re.M):
        filas.append(f"- **{m.group(1)}** ({m.group(2).strip()}): {m.group(3).strip()}")
    tabla = [f"- **{m.group(1)}**: {m.group(2).strip()}" for m in re.finditer(r"^\| (A\d+|B\d+|C\d+|D\d+|E\d+) +\| ([^|]+?) +\|", s, re.M)]
    bloque = ("<!-- indice -->\n## Índice (se regenera solo cada día)\n\nTablas A-E (casos cortos): "
              + ", ".join(t.split("**")[1] for t in tabla) + ".\n\nCasos largos, del más nuevo al más viejo:\n\n"
              + "\n".join(reversed(filas)) + "\n<!-- /indice -->")
    if "<!-- indice -->" in s:
        s2 = re.sub(r"<!-- indice -->.*?<!-- /indice -->", lambda _: bloque, s, flags=re.S)
    else:
        i = s.index("\n## A.")
        s2 = s[:i] + "\n\n" + bloque + "\n" + s[i:]
    if s2 != s:
        t = f.with_suffix(".tmp"); t.write_text(s2); t.replace(f)
        return True
    return False


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry", action="store_true"); a = ap.parse_args()
    if (ST / "orden-off").exists():
        print("orden: apagado (state/orden-off)"); return 0
    for fn in (baselines, respaldos_bak, papelera, borradores, claude_off, estado_viejo, logs, foto_vieja, indice_lecciones, caches):
        try:
            fn(a.dry)
        except Exception as e:
            cuenta(f"error en {fn.__name__}: {str(e)[:100]}")
    print(time.strftime("%FT%T"), f"orden{' --dry' if a.dry else ''}:",
          ", ".join(f"{k} {v}" for k, v in hecho.items()) or "nada que hacer")
    return 0


if __name__ == "__main__":
    sys.exit(main())
