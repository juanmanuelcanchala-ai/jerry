#!/usr/bin/env python3
"""kiro-cli de SOLO LECTURA para la bandeja de Jerry (26-nov, Juan: «si claude-tarea no te deja abrir más sesiones, de
fallback ten claude-tarea kiro claude opus 5.5 xhigh»).

claude-tarea --proveedor kiro corre kiro-cli con su propio agente: lectura, escritura, terminal y web abiertas (solo
bloquea git push/commit, borrados y publicar). La bandeja le pasa al modelo mensajes de cualquiera (también de números
sin ficha): con ese agente, un mensaje armado podría hacerle correr comandos o leer las claves de ~/.hermes/secretos.
Por eso dm_bandeja llama a claude-tarea con CLAUDE_RESERVAS_KIRO_BIN=este archivo, y aquí:
  - `kiro-cli chat --no-interactive …` (la tarea) corre con un agente propio de esta llamada: sin terminal, sin escritura,
    sin web ni MCP; solo `read` (y `grep` con JERRY_KIRO_BUSCAR=1) dentro de las carpetas de JERRY_KIRO_LEER, o ninguna
    herramienta si no hay carpetas. Ninguna va en allowedTools: lo que salga de esas carpetas pide permiso y
    --no-interactive lo rechaza. Las reglas de la bandeja (JERRY_KIRO_SISTEMA, un archivo) van como prompt del agente.
  - se suma --effort (JERRY_KIRO_ESFUERZO, por defecto xhigh).
  - el agente se borra al terminar (lleva las reglas y las rutas de un chat).
Todo lo demás (whoami, --list-models: lo que claude-tarea usa para validar la sesión y el modelo) pasa tal cual al
kiro-cli real (JERRY_KIRO_REAL o ~/.local/bin/kiro-cli). Sin JERRY_KIRO_SOLO_LECTURA=1 no corre ninguna tarea (que nadie
lo use por error con otro agente)."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REAL = os.environ.get("JERRY_KIRO_REAL") or str(Path.home() / ".local" / "bin" / "kiro-cli")
AGENTES = Path.home() / ".kiro" / "agents"
PREFIJO = "jerry-solo-lectura-"


def agente(dirs, buscar, sistema):
    tools = (["read", "grep"] if buscar else ["read"]) if dirs else []
    return {
        "description": "Bandeja de Jerry: solo lectura (lo arma kiro-solo-lectura.py por llamada y lo borra al terminar).",
        "prompt": sistema or None,
        "mcpServers": {},
        "tools": tools,
        "toolAliases": {},
        "allowedTools": [],
        "toolsSettings": {t: {"allowedPaths": dirs} for t in tools},
        "resources": [],
        "includeMcpJson": False,
    }


def barrer():
    """Agentes de llamadas cortadas de golpe (más de 1 h)."""
    try:
        for f in AGENTES.glob(PREFIJO + "*.json"):
            if time.time() - f.stat().st_mtime > 3600:
                f.unlink(missing_ok=True)
    except OSError:
        pass


def main(a):
    if a[:1] != ["chat"] or "--no-interactive" not in a:
        os.execv(REAL, [REAL, *a])
    if os.environ.get("JERRY_KIRO_SOLO_LECTURA") != "1" or "--agent" not in a:
        print("kiro-solo-lectura: falta JERRY_KIRO_SOLO_LECTURA=1 o --agent; no corro nada", file=sys.stderr)
        return 2
    dirs = [str(Path(d).resolve()) for d in os.environ.get("JERRY_KIRO_LEER", "").split(os.pathsep) if d.strip()]
    sistema = ""
    if os.environ.get("JERRY_KIRO_SISTEMA"):
        sistema = Path(os.environ["JERRY_KIRO_SISTEMA"]).read_text()
    barrer()
    nombre = f"{PREFIJO}{os.getpid()}-{int(time.time())}"
    AGENTES.mkdir(parents=True, exist_ok=True)
    f = AGENTES / f"{nombre}.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({"name": nombre, **agente(dirs, os.environ.get("JERRY_KIRO_BUSCAR") == "1", sistema)},
                              ensure_ascii=False, indent=2))
    tmp.replace(f)
    args = list(a)
    args[args.index("--agent") + 1] = nombre
    if "--effort" not in args:
        args[1:1] = ["--effort", os.environ.get("JERRY_KIRO_ESFUERZO") or "xhigh"]
    try:
        p = subprocess.Popen([REAL, *args])
        for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(s, lambda n, _marco: p.send_signal(n))  # noqa: ARG005
        return p.wait()
    finally:
        f.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
