#!/usr/bin/env python3
"""bd-ro.py en un taller (30-nov): la lectura de las bases de producción corre en hermes, con las mismas reglas y el mismo
tope diario de ~/pipeline/bd-ro.py de allá; acá solo se pasa el pedido por la llave restringida del satélite
(kanban_principal → kanban-remoto «bd-ro …»). Mismos argumentos y misma salida: `python3 ~/pipeline/bd-ro.py -h`."""
import shlex
import subprocess
import sys
from pathlib import Path

HOME = Path.home()
try:
    ip = (HOME / "pipeline" / "state" / "principal-ip").read_text().strip()
except OSError:
    sys.exit("bd-ro: este taller no sabe dónde está hermes (~/pipeline/state/principal-ip)")
cmd = ["ssh", "-q", "-i", str(HOME / ".ssh" / "kanban_principal"), "-o", "BatchMode=yes", "-o", "LogLevel=ERROR",
       "-o", "ConnectTimeout=40", "-o", "ServerAliveInterval=15", f"hermes@{ip}", shlex.join(["bd-ro", *sys.argv[1:]])]
sys.exit(subprocess.run(cmd).returncode)
