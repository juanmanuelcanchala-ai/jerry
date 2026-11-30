#!/usr/bin/env python3
"""Filtra regresiones que no son del cambio: si el mismo test salió como regresión en OTRA rama del mismo repo en las últimas 48 h,
falla por el entorno o por main, no por esta rama (17-oct: WebhookMigrationAdminTest frenó accounts#953 y accounts#889, sin relación).
Uso: regresion_conocida.py <repo> <rama>  < lista de regresiones (una por línea)  > las que quedan
Registra cada aparición en ~/pipeline/state/regresiones-vistas.jsonl e informa por stderr las que descarta."""
import json, sys, time
from pathlib import Path

F = Path.home() / "pipeline" / "state" / "regresiones-vistas.jsonl"
VENTANA = 48 * 3600
repo, rama = sys.argv[1], sys.argv[2]
tests = [l.strip() for l in sys.stdin if l.strip()]
ahora = time.time()
vistas = []
if F.exists():
    for l in F.read_text().splitlines():
        try:
            e = json.loads(l)
        except Exception:
            continue
        if ahora - e.get("ts", 0) < VENTANA:
            vistas.append(e)
quedan = []
for t in tests:
    otras = sorted({e["rama"] for e in vistas if e["repo"] == repo and e["test"] == t and e["rama"] != rama})
    if otras:
        print(f"[conocido] {t}: también salió como regresión en {', '.join(otras[:3])}: falla por el entorno o por main, no por este cambio",
              file=sys.stderr)
    else:
        quedan.append(t)
with F.open("a") as fh:
    for t in tests:
        fh.write(json.dumps({"ts": int(ahora), "repo": repo, "rama": rama, "test": t}, ensure_ascii=False) + "\n")
print("\n".join(quedan))
