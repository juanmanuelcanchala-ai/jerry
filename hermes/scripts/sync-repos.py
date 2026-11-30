#!/usr/bin/env python3
"""Pull diario de los repos del VPS (cron sin LLM -> Discord).
Hermes trabaja en paralelo con el equipo: cada mañana trae main. En los repos Laravel (conversations, accounts,
communities) solo mueve la base del día (state/base-<repo>.sha): la línea base de la suite la calcula la primera tarea del día
(kiro-runner prepare_shared) y el vendor de cada contenedor lo alinea fctest con el composer.lock de lo que prueba (22-oct).
Nunca toca una rama de trabajo: si un checkout no está en main o tiene cambios, solo hace fetch.
23-nov (orden de los VPS): solo el monorepo y los repos vivos que no están en él; los archivados (ARCHIVADOS) se saltan sin
error, también en ~/repos/ro. `sync-repos.py --ro-mono` (timer horario fischer-ro-mono) solo pone ~/repos/ro/Funnelchat en
origin/main y no imprime nada si salió bien."""
import os, re, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
FC = HOME / "Funnelchat"
REPOS = {  # nombre: (ruta, tipo)
    # 23-nov (orden de los VPS): nova, conversations, accounts, communities y super-agents están archivados desde el 17-nov
    # (se trabajan en el monorepo): ya no se traen ni se recalcula su base-<repo>.sha (quedó en su último main, que no cambia).
    "funnelchat-dev-platform": (FC / "funnelchat-dev-platform", "plain"),
    # 17-nov (plan v3 §4.3): el monorepo. Como nova: solo fetch (los worktrees de las tarjetas salen de origin/main recién traído)
    "Funnelchat": (HOME / "repos" / "Funnelchat", "worktrees"),
    # 23-nov: los repos vivos fuera del monorepo que toma github-watch (ISSUE_REPOS): sus worktrees salen de origin/main
    "fun-api": (HOME / "repos" / "fun-api", "worktrees"),
    "funnelchat-mobile": (HOME / "repos" / "funnelchat-mobile", "worktrees"),
}
# 23-nov: repos archivados en GitHub (solo lectura; wapi, whalinks-api y new-frontend-library ya ni existen con ese nombre).
# Si alguno vuelve a REPOS o tiene copia en ~/repos/ro, se salta sin error.
ARCHIVADOS = frozenset({"accounts", "conversations", "communities", "super-agents", "nova", "stats", "wha-link", "whalinks-api",
                        "frontend-library", "new-frontend-library", "wapi", "wapi-gateway",
                        "pay", "ads"})   # 27-nov: pay y ads pasaron al monorepo
MONO = REPOS["Funnelchat"][0]
RO_MONO = HOME / "repos" / "ro" / "Funnelchat"   # worktree --detach del clon, siempre en origin/main
HOOK_MONO = '#!/bin/sh\nexec "$HOME/pipeline/pre-push-mono.sh" "$@"\n'
def sh(*a, cwd=None, timeout=1800):
    r = subprocess.run(a, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def busy(name):
    """Hay una tarea usando ese checkout (tests, tanda nocturna o benchmark)."""
    _, ps = sh("ps", "-eo", "args")
    pats = [f"fctest {name}", f"Funnelchat/{name}", f"fc-{name} "]
    if name == "conversations":  # la tanda nocturna y el benchmark trabajan sobre este checkout
        pats += ["noche.sh", "bench-run.sh", "fctest-par"]
    return any(p in ps for p in pats)


def revisar_clon_mono():
    """17-nov (plan v3 §4.3; v2 objeción 8): el clon del monorepo tiene que seguir con core.hooksPath absoluto (vale en todos
    sus worktrees), el hook pre-push que llama a ~/pipeline/pre-push-mono.sh (la guardia: el monorepo no tiene freno de GitHub)
    y diff.relative=true (las rutas de git diff desde la carpeta de la app). Si algo cambió (husky, un `git config` a mano), lo
    repone y lo dice. Devuelve las líneas de lo que repuso (vacío si estaba bien o si no hay clon)."""
    if not (MONO / ".git").is_dir():
        return []
    hooks = MONO / ".git" / "hooks"
    hook = hooks / "pre-push"
    repuesto = []
    _, hp = sh("git", "config", "--get", "core.hooksPath", cwd=MONO)
    if hp != str(hooks):
        sh("git", "config", "core.hooksPath", str(hooks), cwd=MONO)
        repuesto.append(f"core.hooksPath era «{hp or '(nada)'}»")
    _, rel = sh("git", "config", "--get", "diff.relative", cwd=MONO)
    if rel != "true":
        sh("git", "config", "diff.relative", "true", cwd=MONO)
        repuesto.append(f"diff.relative era «{rel or '(nada)'}»")
    txt = hook.read_text() if hook.is_file() else ""
    if "pre-push-mono.sh" not in txt or not os.access(hook, os.X_OK):
        hooks.mkdir(parents=True, exist_ok=True)
        hook.write_text(HOOK_MONO)
        hook.chmod(0o755)
        repuesto.append("el hook pre-push no llamaba a pre-push-mono.sh" if txt else "faltaba el hook pre-push")
    return repuesto


def repo_remoto(path):
    """Nombre del repo de GitHub de un clon o worktree (su origin): ~/repos/ro/pay-ro -> pay. Vacío si no se sabe."""
    _, url = sh("git", "config", "--get", "remote.origin.url", cwd=path)
    return re.sub(r"\.git$", "", url.strip().rstrip("/").rsplit("/", 1)[-1]) if url.strip() else ""


def ro_mono():
    """23-nov: ~/repos/ro/Funnelchat al día cada hora (la leen el PO, sentry-activo, merge-auto, deploy_ledger y la flota).
    Trae solo main al clon del monorepo y pone la copia en origin/main. Devuelve los errores (lista vacía si salió bien o si
    esta máquina no tiene el clon o la copia)."""
    if not (MONO / ".git").is_dir() or not (RO_MONO / ".git").exists():
        return []
    rc, msg = sh("git", "fetch", "-q", "origin", "main", cwd=MONO, timeout=600)
    if rc:   # otro fetch del mismo clon (runner, github-watch) puede tener el lock de la ref: un reintento
        time.sleep(20)
        rc, msg = sh("git", "fetch", "-q", "origin", "main", cwd=MONO, timeout=600)
    if rc:
        return [f"Funnelchat: fetch de main falló ({msg[:120]})"]
    rc, msg = sh("git", "checkout", "-q", "--detach", "origin/main", cwd=RO_MONO)
    return [f"ro/Funnelchat: no pude ponerla en origin/main ({msg[:120]})"] if rc else []


def avisar_infra(texto):
    """Aviso en #infra (como merge-auto.avisar). Si no se puede, queda solo en la salida del cron."""
    try:
        import json, sys
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import fischer_discord as fd
        st = HOME / "pipeline" / "state"
        canal = json.loads((st / "discord-channels.json").read_text()).get("infra")
        try:
            ap = json.loads((st / "specs.json").read_text()).get("approver")
        except Exception:
            ap = None
        if canal:
            fd.post(canal, texto, mention=ap)
    except Exception:
        pass


def main():
    out, errs = [], []
    # 17-nov (plan v3 §4.3): antes del fetch, la guardia del monorepo (hook, hooksPath, diff.relative); un aviso por corrida
    rep = revisar_clon_mono()
    if rep:
        msg = (f"⚠️ Clon del monorepo ({MONO}): repuse la guardia ({'; '.join(rep)}). Alguien o algo la cambió: revisar quién "
               "(husky, un `git config` a mano) antes de que un push salga sin pre-push-mono.sh.")
        out.append(f"- **Funnelchat**: {msg}")
        avisar_infra(msg)
    for name, (path, kind) in REPOS.items():
        if name in ARCHIVADOS or not (path / ".git").exists():
            continue
        rc, msg = sh("git", "fetch", "-q", "--prune", "origin", cwd=path)
        if rc:
            errs.append(f"{name}: fetch falló ({msg[:120]})")
            continue
        if kind == "worktrees":
            continue  # las ramas de Hermes se crean desde origin/main recién traído
        if kind == "laravel":
            # Base del día para el pipeline (kiro-runner): las ramas de hoy salen de aquí y la línea base de
            # tests se calcula una vez, al empezar la primera tarea. Dependencias y migraciones también las
            # aplica kiro-runner al preparar el checkout (casi nunca está en main).
            bf = HOME / "pipeline" / "state" / f"base-{name}.sha"
            prev = bf.read_text().strip() if bf.exists() else ""
            _, new = sh("git", "rev-parse", "origin/main", cwd=path)
            if prev != new:
                bf.write_text(new)
                if prev:
                    _, n = sh("git", "rev-list", "--count", f"{prev}..{new}", cwd=path)
                    out.append(f"- **{name}**: +{n} commits en main; las tareas de hoy parten de `{new[:9]}`.")
                    # 22-oct: main subió platform-gate y los contenedores siguieron con el vendor viejo (todo test HTTP en 500).
                    # fctest ya reinstala al ver otro composer.lock; esto deja constancia de que hoy cambian las dependencias.
                    _, deps = sh("git", "diff", "--name-only", prev, new, "--", "back/composer.lock", "back/composer.json", cwd=path)
                    if deps.strip():
                        def _vers(ref):
                            import json as _j
                            _, txt = sh("git", "show", f"{ref}:back/composer.lock", cwd=path)
                            try:
                                d = _j.loads(txt)
                            except Exception:
                                return {}
                            return {x["name"]: x.get("version") for x in d.get("packages", []) + d.get("packages-dev", [])}
                        va, vb = _vers(prev), _vers(new)
                        cambios = [f"{k} {va.get(k) or '—'}→{vb.get(k) or '—'}" for k in sorted(set(va) | set(vb)) if va.get(k) != vb.get(k)][:8]
                        out.append(f"  - cambian dependencias de PHP ({', '.join(cambios) or 'composer.lock'}): cada slot reinstala el vendor en su próxima corrida de tests.")
            continue
        _, branch = sh("git", "rev-parse", "--abbrev-ref", "HEAD", cwd=path)
        _, dirty = sh("git", "status", "--porcelain", "--untracked-files=no", cwd=path)
        is_busy = kind == "laravel" and busy(name)
        if branch != "main" or dirty or is_busy:
            why = (f"está en `{branch}`" if branch != "main" else "tiene cambios locales" if dirty else "hay una tarea trabajando")
            out.append(f"- **{name}**: solo fetch ({why}).")
            continue
        _, old = sh("git", "rev-parse", "HEAD", cwd=path)
        rc, msg = sh("git", "merge", "--ff-only", "-q", "origin/main", cwd=path)
        if rc:
            errs.append(f"{name}: no pude avanzar main ({msg[:120]})")
            continue
        _, new = sh("git", "rev-parse", "HEAD", cwd=path)
        if old == new:
            continue
        _, n = sh("git", "rev-list", "--count", f"{old}..{new}", cwd=path)
        _, files = sh("git", "diff", "--name-only", old, new, cwd=path)
        notes = []
        if kind == "laravel":
            c = f"fc-{name}"
            if "back/composer.lock" in files:
                rc, msg = sh("docker", "exec", c, "composer", "install", "-q", "--no-interaction")
                notes.append("composer install" if rc == 0 else "composer install FALLÓ")
            migs = [f for f in files.splitlines() if f.startswith("back/database/migrations/")]
            if migs:
                rc1, _ = sh("docker", "exec", c, "php", "artisan", "migrate", "--force")
                rc2, _ = sh("fctest", name, "--artisan", "migrate", "--force")  # bases de test del dominio
                notes.append(f"{len(migs)} migraciones (dev {'OK' if rc1 == 0 else 'FALLÓ'}, test {'OK' if rc2 == 0 else 'FALLÓ'})")
            # Línea base de la suite en el main nuevo, en segundo plano (no bloquea el cron)
            if name == "conversations":
                subprocess.Popen(["setsid", "nohup", str(HOME / "pipeline" / "suite-regression.sh"), str(path), new, "--baseline"],
                                 cwd=path, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                notes.append("línea base en curso")
        elif kind == "uv" and re.search(r"(^|/)(uv\.lock|pyproject\.toml)$", files, re.M):
            rc, _ = sh("uv", "sync", "-q", "--all-extras", "--dev", cwd=path / "back")
            notes.append("uv sync" if rc == 0 else "uv sync FALLÓ")
        out.append(f"- **{name}**: +{n} commits" + (f" · {', '.join(notes)}" if notes else ""))
    # 6-nov (B87): las copias de solo lectura (~/repos/ro/<repo>, worktrees --detach) quedaban con 2-3 semanas de atraso en
    # disco: el runner hacía fetch pero no checkout. Cada día se ponen en origin/main (su rama principal remota).
    ro = HOME / "repos" / "ro"
    for d in sorted(ro.iterdir()) if ro.exists() else []:
        # 23-nov: la copia de un repo archivado queda como está (su main ya no cambia; el runner todavía las lee)
        if not (d / ".git").exists() or d.name in ARCHIVADOS or repo_remoto(d) in ARCHIVADOS:
            continue
        sh("git", "fetch", "-q", "origin", cwd=d, timeout=600)
        rc, base = sh("git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=d)
        base = base if rc == 0 and base.startswith("origin/") else "origin/main"
        if d.name == "Funnelchat":   # 17-nov (plan v3 §4.3): ro/Funnelchat (worktree --detach del clon) siempre en origin/main
            base = "origin/main"
        rc, msg = sh("git", "checkout", "-q", "--detach", base, cwd=d)
        if rc:
            errs.append(f"ro/{d.name}: no pude ponerla en {base} ({msg[:120]})")
    rc, rb = sh("python3", str(HOME / "pipeline" / "refresh-branches.py"), timeout=1800)
    if rb.strip():
        out.append(rb.strip())
    if out or errs:
        print("**Fischer · repos al día**\n" + "\n".join(out + [f"- **Error** {e}" for e in errs]))


if __name__ == "__main__":
    try:   # 26-nov (paso 2, Jerry sin Discord): lo que el cron mandaba a #infra, también al diario de la Torre
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        import fischer_discord as _fd
        _fd.salida_al_diario("infra")
    except Exception:
        pass
    if "--ro-mono" in sys.argv:
        errores = ro_mono()
        if errores:
            print("**Fischer · ro/Funnelchat**\n" + "\n".join(f"- **Error** {e}" for e in errores))
        sys.exit(1 if errores else 0)
    main()
