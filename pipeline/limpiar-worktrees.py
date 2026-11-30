#!/usr/bin/env python3
"""Barrido diario de worktrees sin dueño (lo llama conserje.sh una vez por día).

21-oct (auditoría de Horacio, mejora 6): ~/repos/nova llegó a 221 worktrees (207 con .venv, 152 con node_modules, 732 MB el de
muestra) porque el borrado se le pedía al agente en el encargo («Borra el worktree») y casi nunca lo hacía. Ahora lo hace el código.
Un worktree se borra SOLO si se cumplen todas:
  - no es el workspace de una tarjeta viva del kanban (campo workspace_path; viva = no done ni archived) ni de una que terminó
    hace menos de 24 h, ni de una spec pendiente (po / aprobar / aclarar / en_otra_sesion: el worktree nace con la spec);
  - su rama no tiene un PR abierto (tick_ours de github-watch lo necesita para atender revisiones y CI);
  - pr-<n> / <repo>-pr-<n> (revisiones): solo si ese PR está MERGED o CLOSED;
  - git status limpio (sin cambios ni archivos nuevos sin ignorar) y sin actividad en 24 h.
Se borra con `git worktree remove --force` (la rama local queda: si tenía commits, no se pierden) y después `git worktree prune`.
Nunca toca wapi-wt ni wapi-gateway-wt (solo con Juan), los slots fcdev ni ~/repos/ro. Las carpetas preview-* que ya no son
worktree, sin .json, sin contenedor y sin procesos, se borran.
23-nov (orden de los VPS): el monorepo (~/repos/Funnelchat, worktrees en ~/repos/Funnelchat-wt/<regla>/<nombre>) no estaba en
RAICES y se juntaron 147 worktrees (75 GB). Tiene reglas propias, más estrictas (ver decidir_mono): se borra solo si el PR de su
rama está MERGED o CLOSED (un detached, solo si no tiene commits fuera de origin), no lo nombra ninguna tarjeta viva ni encargo
sin terminar, no hay un proceso adentro, no se tocó en 24 h y git status está limpio. Los commits que no están en origin van
antes a un bundle en ~/respaldos/worktrees-<23nov>/. Si un contenedor dejó carpetas de root, no se borra (git lo dejaría a
medias y hermes no tiene sudo): queda avisado en el log. Nunca las reglas wapi*/platform-gate (solo con Juan).
Uso: limpiar-worktrees.py [--dry] [--max N] [--tiempo S]      state/limpieza-off lo apaga.
"""
import argparse, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
FC = HOME / "Funnelchat"
ST = HOME / "pipeline" / "state"
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
DIA = 86400
# (clon, carpeta de worktrees, repo de GitHub). review-wt mezcla clones: el repo sale del nombre (<repo>-pr-<n>).
RAICES = [
    (HOME / "repos" / "nova", HOME / "repos" / "nova-wt", "nova"),
    (FC / "super-agents", HOME / "repos" / "sa-wt", "super-agents"),
    (HOME / "repos" / "frontend-library", HOME / "repos" / "frontend-library-wt", "frontend-library"),
    (HOME / "repos" / "frontend-library", HOME / "repos" / "fl-wt", "frontend-library"),
    # 6-nov (B87): fun-api-wt (52 worktrees, 6,9 GB) y wha-link-wt no se revisaban. La rama local queda al borrar el worktree,
    # así que el trabajo de fun-api (solo local, sin PR) no se pierde.
    (HOME / "repos" / "fun-api", HOME / "repos" / "fun-api-wt", "fun-api"),
    (HOME / "repos" / "wha-link", HOME / "repos" / "wha-link-wt", "wha-link"),
    (HOME / "repos" / "funnelchat-mobile", HOME / "repos" / "funnelchat-mobile-wt", "funnelchat-mobile"),   # 6-nov (B88)
]
SIN_PODA_DE_RAMAS = ("fun-api",)   # su trabajo vive solo en ramas locales
REVISION_VIEJA = 7 * 86400   # un worktree de revisión (pr-<n>) detached, limpio y sin uso en 7 días se borra aunque el PR siga abierto
# Archivos que no son trabajo: Python deja .pyc y Kiro su carpeta .kiro/
RUIDO = re.compile(r"(^|/)(__pycache__/.*|[^/]*\.pyc|\.kiro/.*|\.kiro)$")   # package-lock.json NO: puede ser trabajo
REVIEW_WT = HOME / "pipeline" / "review-wt"
REVIEW_CLONES = {"accounts": FC / "accounts", "communities": FC / "communities", "conversations": FC / "conversations",
                 "frontend-library": HOME / "repos" / "frontend-library"}
NUNCA = ("wapi-wt", "wapi-gateway-wt")   # 17-oct: wapi y wapi-gateway solo con Juan
SPEC_VIVAS = ("po", "aprobar", "aclarar", "en_otra_sesion")
# 23-nov: el monorepo (ver el docstring)
MONO = HOME / "repos" / "Funnelchat"
MONO_WT = HOME / "repos" / "Funnelchat-wt"
MONO_GH = "Funnelchat20/Funnelchat"
NUNCA_MONO = ("wapi", "wapi-go", "wapi-gateway", "platform-gate", "novedades")   # reglas (1.er nivel de Funnelchat-wt) que solo se tocan con Juan
ENCARGOS = HOME / "encargos"
ENCARGO_FIN = ("terminado", "cancelado", "error_lanzar")   # cualquier otro estado (en_cola, corriendo, pausado, sin_terminar…) es vivo
RESPALDOS = HOME / "respaldos"
MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def sh(*a, cwd=None, timeout=120):
    r = subprocess.run([str(x) for x in a], cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout


def worktrees(clone):
    """[(path, rama o None)] de `git worktree list --porcelain` (sin el checkout principal)."""
    rc, out = sh("git", "-C", clone, "worktree", "list", "--porcelain")
    if rc:
        return []
    res, cur = [], {}
    for l in out.splitlines() + [""]:
        if l.startswith("worktree "):
            cur = {"path": l[9:]}
        elif l.startswith("branch "):
            cur["branch"] = l[7:].replace("refs/heads/", "", 1)
        elif not l and cur:
            res.append((cur["path"], cur.get("branch")))
            cur = {}
    return [r for r in res if os.path.realpath(r[0]) != os.path.realpath(clone)]


def protegidos(tareas, specs, ahora):
    """Rutas (realpath) que no se tocan: workspaces de tarjetas vivas o recién terminadas y de specs pendientes."""
    keep = set()
    for t in tareas:
        ws = t.get("workspace_path")
        if not ws:
            continue
        viva = t.get("status") not in ("done", "archived")
        reciente = t.get("status") == "done" and ahora - int(t.get("completed_at") or 0) < DIA
        if viva or reciente:
            keep.add(os.path.realpath(ws))
    for s in specs.values():
        if s.get("status") in SPEC_VIVAS and s.get("workspace"):
            keep.add(os.path.realpath(s["workspace"]))
    return keep


def tocado(path, keep):
    p = os.path.realpath(path)
    return any(p == k or k.startswith(p + os.sep) or p.startswith(k + os.sep) for k in keep)


def pr_de_nombre(nombre, repo):
    """pr-123 (nova-wt) o conversations-pr-2391 (review-wt) -> (repo, 123); otro nombre -> None."""
    m = re.fullmatch(r"(?:(.+)-)?pr-(\d+)", nombre)
    if not m:
        return None
    return (m.group(1) or repo), int(m.group(2))


def decidir(path, branch, repo, keep, ramas_abiertas, estado_pr, limpio, edad_s, sin_rama=False):
    """None = se borra; texto = por qué se queda. Pura (sin efectos) para poder probarla."""
    if tocado(path, keep):
        return "tarjeta viva o spec pendiente"
    pr = pr_de_nombre(os.path.basename(path), repo)
    if pr:
        st = estado_pr(*pr)
        # 6-nov: una revisión es un checkout detached que se vuelve a crear cuando hace falta; abierta 3 semanas no es motivo
        if st not in ("MERGED", "CLOSED") and not (branch is None and limpio is True and edad_s >= REVISION_VIEJA):
            return f"PR {pr[0]}#{pr[1]} {st or 'sin estado'}"
    if branch and branch in ramas_abiertas.get(repo, set()):
        return f"la rama {branch} tiene un PR abierto"
    if edad_s < DIA:
        return "actividad en las últimas 24 h"
    if limpio is not True:
        return "cambios sin commitear" if limpio is False else "no pude leer git status"
    if sin_rama:
        return "tiene commits que no están en ninguna rama"
    return None


def edad(path, clone):
    """Segundos desde la última actividad: HEAD y logs/HEAD del worktree (commits, checkouts) o la carpeta. El index no cuenta:
    cualquier `git status` de solo lectura lo reescribe y el worktree parecería recién usado."""
    rc, gd = sh("git", "-C", path, "rev-parse", "--git-dir")
    ts = [os.path.getmtime(path)] if os.path.exists(path) else [0]
    if rc == 0:
        gd = Path(gd.strip()) if os.path.isabs(gd.strip()) else Path(path) / gd.strip()
        if (gd / "HEAD").exists():
            ts.append(os.path.getmtime(gd / "HEAD"))
        # 6-nov (B87): del reflog vale la fecha de su ÚLTIMA ENTRADA, no el mtime del archivo: el gc automático que dispara
        # cada fetch (clon de nova con 50 packs) reescribe logs/HEAD de todos los worktrees y los hacía parecer recién usados.
        ts.append(ultima_entrada_reflog(gd / "logs" / "HEAD"))
    return time.time() - max(ts)


def ultima_entrada_reflog(f):
    try:
        with open(f, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 4096))
            linea = fh.read().decode(errors="replace").strip().splitlines()[-1]
        m = re.search(r"> (\d{9,}) [+-]\d{4}\t", linea)
        return int(m.group(1)) if m else 0
    except Exception:
        return 0


def estado_limpio(path):
    # --no-optional-locks: `git status` no reescribe el index (si lo hiciera, el worktree parecería recién usado)
    rc, out = sh("git", "--no-optional-locks", "-C", path, "status", "--porcelain")
    if rc:
        return None
    return all(RUIDO.search(l[3:].strip().strip('"')) for l in out.splitlines() if l.strip())


def podar_ramas(clone, repo, abiertas_repo, dry):
    """6-nov (B87): las ramas locales ya mergeadas en la rama principal, sin worktree y sin PR abierto se borran con
    `git branch -d` (git se niega si no están mergeadas: nada se pierde). nova tenía 374 ramas."""
    if repo in SIN_PODA_DE_RAMAS or abiertas_repo is None:
        return 0
    rc, base = sh("git", "-C", clone, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    base = base.strip() if rc == 0 and base.strip().startswith("origin/") else "origin/main"
    rc, out = sh("git", "-C", clone, "branch", "--merged", base, "--format=%(refname:short)")
    if rc:
        return 0
    en_uso = {b for _, b in worktrees(clone) if b}
    rc, actual = sh("git", "-C", clone, "branch", "--show-current")
    en_uso.add(actual.strip())
    n = 0
    rc, tip = sh("git", "-C", clone, "rev-parse", base)
    for b in out.split():
        if b in ("main", "master", "production", "develop") or b in en_uso or b in abiertas_repo:
            continue
        # una rama recién creada sin commits apunta a main: puede ser de una tarea que todavía no arrancó
        rc2, info = sh("git", "-C", clone, "log", "-1", "--format=%H %ct", b)
        if rc2 or not info.split() or info.split()[0] == tip.strip() or time.time() - int(info.split()[1]) < 3 * DIA:
            continue
        if dry:
            n += 1
            continue
        if sh("git", "-C", clone, "branch", "-d", b)[0] == 0:
            n += 1
    return n


# ---------------------------------------------------------------- monorepo (23-nov)
def candidatos_mono():
    """[(path, rama o None)] de los worktrees del monorepo que viven dentro de Funnelchat-wt (a cualquier profundidad: casi todos
    son <regla>/<nombre>, algunos <nombre>). El clon y ~/repos/ro/Funnelchat quedan fuera."""
    if not MONO.exists():
        return []
    base = os.path.realpath(MONO_WT)
    return [(p, b) for p, b in worktrees(MONO) if os.path.realpath(p).startswith(base + os.sep)]


def rel_mono(path):
    return os.path.relpath(os.path.realpath(path), os.path.realpath(MONO_WT))


def estados_pr_mono():
    """{rama: OPEN|MERGED|CLOSED} con todos los PRs del monorepo en una sola llamada (674 el 23-nov, 3 s). Si una rama tuvo
    varios PRs, gana OPEN y después MERGED. Los de forks no cuentan (otra rama con el mismo nombre). None si gh falla o no
    trae nada: sin saber qué está abierto no se borra nada del monorepo."""
    rc, o = sh("gh", "pr", "list", "-R", MONO_GH, "--state", "all", "--limit", "5000",
               "--json", "headRefName,state,isCrossRepository", timeout=300)
    try:
        prs = json.loads(o) if rc == 0 else None
        assert isinstance(prs, list) and prs
    except Exception:
        return None
    peso = {"OPEN": 3, "MERGED": 2, "CLOSED": 1}
    res = {}
    for p in prs:
        r, st = p.get("headRefName"), p.get("state")
        if r and not p.get("isCrossRepository") and peso.get(st, 0) > peso.get(res.get(r), 0):
            res[r] = st
    return res


def textos_tarjetas(tareas, ahora):
    """Texto de las tarjetas vivas o que terminaron hace menos de 24 h (ruta, rama, título y cuerpo), para ver si nombran un worktree."""
    res = []
    for t in tareas:
        viva = t.get("status") not in ("done", "archived")
        reciente = t.get("status") == "done" and ahora - int(t.get("completed_at") or 0) < DIA
        if viva or reciente:
            res.append("\n".join(str(t.get(k) or "") for k in ("workspace_path", "branch_name", "title", "body")))
    return res


def textos_encargos():
    """[(id, texto)] de los encargos sin terminar (~/encargos/*/estado.json): sus archivos de texto (AVANCE.md, ENCARGO.md, el
    log…), donde el agente anota el worktree que usa. Un estado.json que no se puede leer cuenta como vivo."""
    res = []
    for e in sorted(ENCARGOS.glob("*/estado.json")):
        try:
            st = json.loads(e.read_text())
        except Exception:
            st = {}
        if st.get("estado") in ENCARGO_FIN:
            continue
        partes = []
        for f in sorted(e.parent.glob("*")) + sorted(e.parent.glob("*/*")):
            try:
                if f.is_file() and f.suffix in (".md", ".json", ".log", ".txt", ".sh") and f.stat().st_size <= 2_000_000:
                    partes.append(f.read_text(errors="replace"))
            except Exception:
                pass
        res.append((st.get("id") or e.parent.name, "\n".join(partes)))
    return res


def nombra(texto, path, branch):
    """¿El texto nombra este worktree («Funnelchat-wt/<regla>/<nombre>», con ~/ o la ruta entera) o su rama? Con borde a la
    derecha: accounts/245 no es accounts/2450 ni accounts/245-b (un punto final de oración sí vale)."""
    fin = r"(?![\w-]|\.\w)"
    if re.search(re.escape(f"{MONO_WT.name}/{rel_mono(path)}") + fin, texto):
        return True
    return bool(branch) and re.search(r"(?<![\w./-])" + re.escape(branch) + fin, texto) is not None


def cwds_vivos():
    """Carpetas de trabajo de los procesos que este usuario puede leer: un worktree con un proceso adentro está en uso."""
    res = set()
    for p in Path("/proc").glob("[0-9]*"):
        try:
            res.add(os.path.realpath(os.readlink(p / "cwd")))
        except Exception:
            pass
    return res


def en_uso_mono(path, branch, tarjetas, encargos, cwds):
    """Texto de por qué está en uso (para el resumen), o None."""
    p = os.path.realpath(path)
    if any(c == p or c.startswith(p + os.sep) for c in cwds):
        return "un proceso corre adentro"
    if any(nombra(t, path, branch) for t in tarjetas):
        return "lo nombra una tarjeta viva"
    if any(nombra(t, path, branch) for _, t in encargos):
        return "lo nombra un encargo sin terminar"
    return None


def decidir_mono(path, branch, keep, en_uso, estado_rama, limpio, edad_s, fuera_de_origin):
    """None = se borra; texto = por qué se queda. Pura (sin efectos) para poder probarla.
    estado_rama: estado del PR de la rama (OPEN/MERGED/CLOSED o None si no tiene); fuera_de_origin: cuántos commits de HEAD no
    están en origin, ni en sus ramas ni en los refs/pull/<n>/head de GitHub (None = no se pudo saber). En una rama esos commits no frenan: main los respalda en un bundle antes de borrar.
    En un detached no hay PR que diga que el trabajo terminó: se borra solo si no tiene nada fuera de origin."""
    if tocado(path, keep):
        return "tarjeta viva o spec pendiente"
    if en_uso:
        return en_uso
    if fuera_de_origin is None:
        return "no pude contar los commits fuera de origin"
    if branch:
        if estado_rama not in ("MERGED", "CLOSED"):
            return "la rama tiene un PR abierto" if estado_rama == "OPEN" else "rama sin PR"
    elif fuera_de_origin:
        return "detached con commits fuera de origin"
    if edad_s < DIA:
        return "actividad en las últimas 24 h"
    if limpio is not True:
        return "cambios sin commitear" if limpio is False else "no pude leer git status"
    return None


def heads_pr_origin():
    """Commits (presentes en el clon) de los refs/pull/<n>/head de origin. GitHub los guarda aunque se borre la rama del PR: una
    pasada que revisó un PR en detached, o una rama ya mergeada y borrada en GitHub, tiene ahí sus commits. [] si no se pudo."""
    rc, out = sh("git", "-C", MONO, "ls-remote", "origin", "refs/pull/*/head", timeout=120)
    shas = [l.split()[0] for l in out.splitlines() if l.strip()] if rc == 0 else []
    if not shas:
        return []
    r = subprocess.run(["git", "-C", str(MONO), "cat-file", "--batch-check=%(objectname) %(objecttype)"], input="\n".join(shas) + "\n",
                       env=ENV, capture_output=True, text=True, timeout=120)
    return [l.split()[0] for l in r.stdout.splitlines() if l.endswith(" commit")] if r.returncode == 0 else []


def fuera_de_origin(path, pr_heads=()):
    """Cuántos commits de HEAD no están en origin: ni en sus ramas ni en los refs/pull/<n>/head (pr_heads). None si no se pudo."""
    r = subprocess.run(["git", "-C", str(path), "rev-list", "--count", "HEAD", "--not", "--remotes=origin", "--stdin"],
                       input="".join(f"^{h}\n" for h in pr_heads), env=ENV, capture_output=True, text=True, timeout=120)
    return int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else None


def carpeta_de_root(path):
    """Primera carpeta que este usuario no puede vaciar (vendor/ o storage/ que dejó un contenedor como root), o None.
    `git worktree remove` con una de esas borra lo que puede y la metadata: queda una carpeta a medias que ya no es worktree."""
    _, out = sh("find", path, "-type", "d", "(", "!", "-writable", "-o", "!", "-readable", ")", "-print", "-quit", timeout=600)
    return out.strip() or None


def dia_mes(t=None):
    lt = time.localtime(t)
    return f"{lt.tm_mday}{MESES[lt.tm_mon - 1]}"   # 23nov, como ~/respaldos/worktrees-23nov del 23-nov


def respaldar(path, branch, pr_heads=()):
    """Bundle con los commits de la rama que no están en origin, en ~/respaldos/worktrees-<23nov>/<regla>-<nombre>.bundle
    (verificado). La ruta, o None si no se pudo: entonces el worktree no se borra."""
    d = RESPALDOS / f"worktrees-{dia_mes()}"
    d.mkdir(parents=True, exist_ok=True)
    nombre = rel_mono(path).replace(os.sep, "-")
    f, n = d / f"{nombre}.bundle", 2
    while f.exists():
        f, n = d / f"{nombre}-{n}.bundle", n + 1
    # los ^<pr_head> van ANTES del --not: después de él git les invierte el ^ y el bundle se llevaba los commits de esos PRs
    ok = sh("git", "-C", path, "bundle", "create", f, f"refs/heads/{branch}", *[f"^{h}" for h in pr_heads], "--not", "--remotes=origin",
            timeout=600)[0] == 0 \
        and sh("git", "-C", path, "bundle", "verify", f, timeout=600)[0] == 0
    if not ok:
        f.unlink(missing_ok=True)
        return None
    return f


def barrer_mono(a, tareas, keep, ahora, quedan, borrados, inicio):
    """Pasada por los worktrees del monorepo. Devuelve cuántos borró (o borraría, con --dry)."""
    cands = candidatos_mono()
    if not cands:
        return 0

    def queda(k):
        quedan[f"mono: {k}"] = quedan.get(f"mono: {k}", 0) + 1

    prs = estados_pr_mono()
    if prs is None:
        for _ in cands:
            queda("no pude listar los PRs")
        return 0
    tarjetas, encargos, cwds, pr_heads = textos_tarjetas(tareas, ahora), textos_encargos(), cwds_vivos(), heads_pr_origin()
    n = 0
    for path, br in cands:
        if rel_mono(path).split(os.sep)[0] in NUNCA_MONO:
            continue
        if not os.path.isdir(path):
            queda("la carpeta ya no existe (lo limpia git worktree prune)")
            continue
        if borrados + n >= a.max:
            queda("tope por corrida")
            continue
        if time.time() - inicio > a.tiempo:   # conserje corta a los 30 min: mejor no empezar un borrado que no termina
            queda("tope de tiempo por corrida")
            continue
        ts = time.strftime('%FT%T')
        try:
            fuera = fuera_de_origin(path, pr_heads)
            por = decidir_mono(path, br, keep, en_uso_mono(path, br, tarjetas, encargos, cwds), prs.get(br) if br else None,
                               estado_limpio(path), edad(path, MONO), fuera)
            if por:
                queda(por)
                continue
            raiz = carpeta_de_root(path)
            if raiz:
                print(f"{'[dry] ' if a.dry else ts + ' '}worktree NO {'se borraría' if a.dry else 'borrado'}, hace falta root: {path} "
                      f"(rama {br or '-'}): {raiz} quedó de un contenedor. Como root: rm -rf {path}; después "
                      f"git -C {MONO} worktree prune (como hermes)")
                queda("carpetas de root (ver el log)")
                continue
            if a.dry:
                print(f"[dry] borraría {path} (rama {br or '-'})" + (f"; antes, bundle de {fuera} commit(s) que no están en origin" if fuera else ""))
                n += 1
                continue
            bundle = respaldar(path, br, pr_heads) if fuera else None
            if fuera and not bundle:
                print(f"{ts} worktree NO borrado: {path} (rama {br}): no pude armar el bundle de sus {fuera} commit(s) fuera de origin")
                queda("no pude armar el bundle")
                continue
            rc, _ = sh("git", "-C", MONO, "worktree", "remove", "--force", path, timeout=900)
        except subprocess.TimeoutExpired:
            queda("git no respondió a tiempo")
            continue
        print(f"{ts} worktree {'borrado' if rc == 0 else 'NO se pudo borrar'}: {path} (rama {br or '-'})" + (f"; respaldo: {bundle}" if bundle else ""))
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="solo muestra qué borraría")
    ap.add_argument("--max", type=int, default=60, help="como mucho N borrados por corrida")
    ap.add_argument("--tiempo", type=int, default=1200, help="monorepo: no empieza borrados después de S segundos (conserje corta a los 1800)")
    a = ap.parse_args()
    inicio = time.time()
    if (ST / "limpieza-off").exists():
        print("limpiar-worktrees: apagado (state/limpieza-off)")
        return 0
    ahora = int(time.time())
    rc, out = sh("hermes", "kanban", "list", "--json", timeout=300)
    try:
        tareas = json.loads(out)
        assert isinstance(tareas, list) and tareas
    except Exception:
        print("limpiar-worktrees: no pude leer el kanban; no borro nada")   # sin saber qué está vivo, no se toca nada
        return 1
    try:
        specs = json.loads((ST / "specs.json").read_text())["specs"]
    except Exception:
        print("limpiar-worktrees: no pude leer specs.json; no borro nada")
        return 1
    keep = protegidos(tareas, specs, ahora)
    cache_pr, ramas = {}, {}

    def estado_pr(repo, n):
        if (repo, n) not in cache_pr:
            rc, o = sh("gh", "pr", "view", n, "-R", f"Funnelchat20/{repo}", "--json", "state")
            try:
                cache_pr[(repo, n)] = json.loads(o).get("state") if rc == 0 else None
            except Exception:
                cache_pr[(repo, n)] = None
        return cache_pr[(repo, n)]

    def abiertas(repo):
        if repo not in ramas:
            rc, o = sh("gh", "pr", "list", "-R", f"Funnelchat20/{repo}", "--state", "open", "--limit", "300", "--json", "headRefName")
            try:
                ramas[repo] = {p["headRefName"] for p in json.loads(o)} if rc == 0 else None
            except Exception:
                ramas[repo] = None
        return ramas[repo]

    cands = []   # (clone, path, branch, repo)
    for clone, wts, repo in RAICES:
        if not clone.exists():
            continue
        for path, br in worktrees(clone):
            if os.path.dirname(os.path.realpath(path)) == os.path.realpath(wts):
                cands.append((clone, path, br, repo))
    for repo, clone in REVIEW_CLONES.items():
        if not clone.exists():
            continue
        for path, br in worktrees(clone):
            nombre = os.path.basename(path)
            if os.path.dirname(os.path.realpath(path)) == os.path.realpath(REVIEW_WT) and nombre.startswith(f"{repo}-pr-"):
                cands.append((clone, path, br, repo))
    borrados, quedan, clones = 0, {}, set()
    for clone, path, br, repo in cands:
        if any(f"/{x}/" in path + "/" for x in NUNCA):
            continue
        clones.add(clone)
        if borrados >= a.max:
            quedan["tope por corrida"] = quedan.get("tope por corrida", 0) + 1
            continue
        ra = abiertas(repo)
        if ra is None:
            quedan["no pude listar los PRs abiertos"] = quedan.get("no pude listar los PRs abiertos", 0) + 1
            continue
        ed = edad(path, clone) if os.path.isdir(path) else DIA * 9   # antes que git status
        # 6-nov: un HEAD con commits que no están en ninguna rama local ni remota (un detached donde alguien commiteó) no se borra
        huerf = sh("git", "-C", path, "rev-list", "-1", "HEAD", "--not", "--branches", "--remotes")[1].strip() if os.path.isdir(path) else ""
        por = decidir(path, br, repo, keep, {repo: ra}, estado_pr, estado_limpio(path) if os.path.isdir(path) else True, ed, bool(huerf))
        if por:
            k = "PR de revisión abierto o sin estado" if por.startswith("PR ") else por
            quedan[k] = quedan.get(k, 0) + 1
            continue
        if a.dry:
            print(f"[dry] borraría {path} (rama {br or '-'})")
        else:
            rc, _ = sh("git", "-C", clone, "worktree", "remove", "--force", path, timeout=600)
            print(f"{time.strftime('%FT%T')} worktree {'borrado' if rc == 0 else 'NO se pudo borrar'}: {path} (rama {br or '-'})")
        borrados += 1
    # 23-nov: el monorepo, con sus reglas (decidir_mono); comparte el tope de borrados por corrida
    borrados += barrer_mono(a, tareas, keep, ahora, quedan, borrados, inicio)
    if MONO.exists():
        clones.add(MONO)
    for clone in clones | {FC / "super-agents"}:
        if not a.dry and clone.exists():
            sh("git", "-C", clone, "worktree", "prune")
    podadas = 0
    for clone, _, repo in RAICES:
        if clone.exists() and not any(f"/{x}" in str(clone) for x in ("wapi",)):
            podadas += podar_ramas(clone, repo, abiertas(repo), a.dry)
    # Carpetas preview-* que quedaron sin worktree (preview.sh down hace `worktree remove`, pero a veces queda la carpeta)
    rc, cont = sh("docker", "ps", "-a", "--format", "{{.Names}}")
    conts = set(cont.split()) if rc == 0 else None
    for dom_wt in sorted(FC.glob("*-worktrees")):
        dom = dom_wt.name[: -len("-worktrees")]
        reg = {os.path.realpath(p) for p, _ in worktrees(FC / dom)} if (FC / dom / ".git").exists() else None
        for d in sorted(dom_wt.glob("preview-*")):
            slug = d.name[len("preview-"):]
            if not reg or conts is None or os.path.realpath(d) in reg:
                continue
            if (ST / "previews" / f"{slug}.json").exists() or f"fc-{dom}-preview-{slug}" in conts:
                continue
            if time.time() - d.stat().st_mtime < DIA or sh("pgrep", "-u", os.environ.get("USER", "hermes"), "-f", f"{d}/")[0] == 0:
                continue
            if a.dry:
                print(f"[dry] borraría la carpeta suelta {d}")
            else:
                shutil.rmtree(d, ignore_errors=True)
                print(f"{time.strftime('%FT%T')} carpeta de preview suelta borrada: {d}" + (" (quedó algo: archivos de root)" if d.exists() else ""))
    print(f"{time.strftime('%FT%T')} limpiar-worktrees{' --dry' if a.dry else ''}: {borrados} {'a borrar' if a.dry else 'borrados'}; quedan: "
          + (", ".join(f"{k} {v}" for k, v in sorted(quedan.items(), key=lambda x: -x[1])) or "ninguno")
          + f"; ramas mergeadas {'a podar' if a.dry else 'podadas'}: {podadas}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
