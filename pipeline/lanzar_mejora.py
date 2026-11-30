#!/usr/bin/env python3
"""Lanza una mejora interna de desarrollo (para que la IA trabaje sin fricción) al PO, como cualquier requerimiento:
spec -> aprobador -> tareas -> PR -> merge automático. Uso: lanzar_mejora.py <slug> <título> <archivo-con-el-pedido>"""
import json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import fischer_discord as fd
slug, titulo, texto = sys.argv[1], sys.argv[2], Path(sys.argv[3]).read_text()
key = f"mejora:{slug}"
if key in (fd.leer("specs").get("specs") or {}):
    sys.exit(f"ya existe {key}")
fd.actualizar_spec(key, status="po", tipo="feature", title=f"[mejora] {titulo[:90]}", body=texto, repo="varios", n=slug,
                   url="(mejora interna del desarrollo con IA, decidida por Juan el 16-oct)", at=int(time.time()), notas=[])
o = subprocess.run(["hermes", "kanban", "create", f"[spec mejora] {titulo[:85]}", "--assignee", "kiro-coder", "--workspace",
                    "dir:/home/hermes/repos/ro", "--body-file", "-", "--idempotency-key", f"spec-mejora-{slug}", "--max-runtime", "3h",
                    "--priority", "8", "--json"], input=f"MODO SPEC\nSPEC: {key}\n", capture_output=True, text=True).stdout
j = json.loads(o[o.find("{"):])
cid = j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
fd.actualizar_spec(key, card=cid)
print(key, cid)
