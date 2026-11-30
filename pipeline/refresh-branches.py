#!/usr/bin/env python3
"""Base al día para las ramas entregadas (agent/*): las que aplican limpio sobre origin/main se rebasan y se regenera su
.patch en ~/pipeline/entregas/; las que chocan se reportan. No toca ramas de tareas en curso ni checkouts ocupados.
Lo llama sync-repos.py cada mañana; imprime un resumen corto (vacío si no hubo nada)."""
import json, os, re, subprocess, tempfile
from pathlib import Path

H = Path.home()
ENV = {**os.environ, "PATH": f"{H}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
REPOS = {"nova": H / "repos/nova", "conversations": H / "Funnelchat/conversations", "accounts": H / "Funnelchat/accounts",
         "communities": H / "Funnelchat/communities", "super-agents": H / "Funnelchat/super-agents"}
SHARED = {"conversations", "accounts", "communities"}
ENTREGAS = H / "pipeline" / "entregas"


def run(*a, cwd=None):
    r = subprocess.run(a, cwd=cwd, env=ENV, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def running_paths():
    rc, out = run("hermes", "kanban", "list", "--json", "--status", "running")
    try:
        d = json.loads(out[out.index("["):]) if "[" in out else []
    except Exception:
        return set()
    return {str(t.get("workspace_path")) for t in (d if isinstance(d, list) else d.get("tasks", []))}


def main():
    busy = running_paths()
    rebased, conflicts = [], []
    for name, d in REPOS.items():
        if not (d / ".git").exists():
            continue
        run("git", "fetch", "-q", "origin", cwd=d)
        _, wl = run("git", "worktree", "list", "--porcelain", cwd=d)
        where = {}
        cur = None
        for l in wl.splitlines():
            if l.startswith("worktree "):
                cur = l.split(" ", 1)[1]
            elif l.startswith("branch refs/heads/"):
                where[l.split("refs/heads/", 1)[1]] = cur
        _, brs = run("git", "for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=d)
        for br in brs.split():
            _, behind = run("git", "rev-list", "--count", f"{br}..origin/main", cwd=d)
            if behind.strip() in ("", "0"):
                continue
            if run("git", "rev-parse", "-q", "--verify", f"origin/{br}", cwd=d)[0] == 0:
                continue  # 29-oct (B45): ya tiene rama remota (un PR): rebasarla solo acá la hace divergir y el próximo push choca
            path = where.get(br)
            if path and (path in busy or Path(path) == d and name in SHARED):
                continue  # en uso: no se toca
            rc, _ = run("git", "merge-tree", "--write-tree", "origin/main", br, cwd=d)
            if rc != 0:
                conflicts.append(f"{name} `{br}` ({behind.strip()} commits atrás)")
                continue
            tmp = None
            if not path:
                tmp = tempfile.mkdtemp(prefix="rb-")
                if run("git", "worktree", "add", "-q", tmp, br, cwd=d)[0] != 0:
                    continue
                path = tmp
            _, dirty = run("git", "status", "--porcelain", "--untracked-files=no", cwd=path)
            if dirty.strip():
                if tmp:
                    run("git", "worktree", "remove", "--force", tmp, cwd=d)
                continue
            rc, _ = run("git", "rebase", "-q", "origin/main", cwd=path)
            if rc != 0:
                run("git", "rebase", "--abort", cwd=path)
                conflicts.append(f"{name} `{br}` (el rebase falló)")
            else:
                rebased.append(f"{name} `{br}` (+{behind.strip()})")
                slug = re.sub(r"[^\w.-]+", "-", br.split("/", 1)[-1])
                p = ENTREGAS / f"{slug}.patch"
                if p.exists():
                    _, out = run("git", "format-patch", "--stdout", "origin/main..HEAD", cwd=path)
                    p.write_text(out)
            if tmp:
                run("git", "worktree", "remove", "--force", tmp, cwd=d)
    lines = []
    if rebased:
        lines.append(f"- Ramas entregadas puestas al día con main (sin re-verificar tests): {', '.join(rebased[:12])}")
    if conflicts:
        lines.append(f"- **Chocan con main** (revisar o rehacer): {', '.join(conflicts[:12])}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
