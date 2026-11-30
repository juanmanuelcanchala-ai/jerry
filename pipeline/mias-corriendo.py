#!/usr/bin/env python3
"""¿Está ocupado el runner de ESTA máquina? Imprime cuántas señales de trabajo propio hay (0 = libre para reiniciar).

6-nov (B87): la primera versión miraba el lock del evento `claimed`, pero los satélites toman tarjetas a través de
kanban-remoto, que corre en el principal: el lock siempre dice «jerry-2». vps3 se reinició con su tarea a medias. Ahora
solo cuenta lo que es local de verdad:
  - procesos hijos (y nietos) del kiro-runner de esta máquina: claude, kiro-cli, gates, git, tests;
  - tarjetas en running que tienen su estado de rondas en ESTA máquina (state/rounds/<id>.json).
Ante cualquier duda, 1."""
import json, os, subprocess, sys
from pathlib import Path

HOME = Path.home()
try:
    pid = subprocess.run(["systemctl", "--user", "show", "kiro-runner", "-p", "MainPID", "--value"],
                         capture_output=True, text=True, timeout=30).stdout.strip()
    pid = int(pid or 0)
    if pid == 0:
        print(0); sys.exit(0)   # el runner no está corriendo: no hay nada que cortar
    hijos, frontera = set(), {pid}
    filas = [l.split() for l in subprocess.run(["ps", "-eo", "pid=,ppid="], capture_output=True, text=True).stdout.splitlines()]
    while frontera:
        nuevos = {int(p) for p, pp in filas if int(pp) in frontera} - hijos
        hijos |= nuevos; frontera = nuevos
    r = subprocess.run(["hermes", "kanban", "list", "--json", "--status", "running"], capture_output=True, text=True, timeout=300)
    d = json.loads(r.stdout); d = d if isinstance(d, list) else d["tasks"]
    rondas = HOME / "pipeline" / "state" / "rounds"
    propias = [t["id"] for t in d if (rondas / f"{t['id']}.json").exists()]
    print(len(hijos) + len(propias))
except Exception:
    print(1)
