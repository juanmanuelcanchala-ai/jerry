#!/usr/bin/env python3
"""Lanza un requerimiento de producto pedido por Juan al PO (spec -> aprobador -> tareas -> PR -> producción).
Uso: lanzar_req.py <slug> <título> <archivo-con-el-pedido> [prioridad]"""
import json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import fischer_discord as fd
slug, titulo, texto = sys.argv[1], sys.argv[2], Path(sys.argv[3]).read_text()
prio = sys.argv[4] if len(sys.argv) > 4 else "9"
key = f"req:{slug}"
if key in (fd.leer("specs").get("specs") or {}):
    sys.exit(f"ya existe {key}")
fd.actualizar_spec(key, status="po", tipo="feature", title=f"[req] {titulo[:90]}", body=texto, repo="varios", n=slug,
                   url="(pedido de Juan)", at=int(time.time()), notas=[], forzada_por="juan")
o = subprocess.run(["hermes", "kanban", "create", f"[spec req] {titulo[:85]}", "--assignee", "kiro-coder", "--workspace",
                    "dir:/home/hermes/repos/ro", "--body-file", "-", "--idempotency-key", f"spec-req-{slug}", "--max-runtime", "3h",
                    "--priority", prio, "--json"], input=f"MODO SPEC\nSPEC: {key}\n", capture_output=True, text=True).stdout
j = json.loads(o[o.find("{"):])
cid = j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
fd.actualizar_spec(key, card=cid)
print(key, cid)
