#!/usr/bin/env python3
"""Ordena la cola por facilidad (Juan, 16-oct: "prioricemos las issues y req más fáciles de implementar para tener un volumen
grande"). Claude estima el esfuerzo 1-5 de cada tarjeta lista para programar (y de las specs en el PO) y la prioridad queda:
esfuerzo 1 -> 10, 2 -> 9, 3 -> 7, 4 -> 5, 5 -> 3. Impacto en Nova y revisiones no se tocan. Uso: esfuerzo.py [--dry]"""
import importlib.util, json, re, subprocess, sys
from pathlib import Path
HOME = Path.home()
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sp = importlib.util.spec_from_file_location("kr", str(HOME / ".hermes" / "scripts" / "kiro-runner.py"))
kr = importlib.util.module_from_spec(sp); sp.loader.exec_module(kr)
d = json.loads(subprocess.run(["hermes", "kanban", "list", "--json"], capture_output=True, text=True).stdout)
d = d.get("tasks", d) if isinstance(d, dict) else d
items = []
for t in d:
    ti = t.get("title") or ""
    if t.get("status") != "ready" or ti.startswith(("[impacto", "[revisar", "[nova PR#", "[feedback semanal]", "[reunion]")):
        continue
    full, _ = kr.show(t["id"])
    body = re.sub(r"\s+", " ", (full.get("body") or ""))[:900]
    items.append({"id": t["id"], "titulo": ti[:140], "encargo": body})
print(len(items), "tarjetas a estimar", file=sys.stderr)
PROMPT = """Estima el ESFUERZO de implementar cada tarjeta (un agente programando con tests, en repos Laravel/React/Python de
Funnelchat). 1 = trivial (texto, estilo, un if, un campo), 2 = chico (un archivo o dos, lógica simple), 3 = mediano (back + front
o varias piezas), 4 = grande (varios módulos, migraciones, integraciones), 5 = muy grande o incierto (diseño abierto, mucho riesgo).
Mira el título y el encargo; si dudas entre dos, elige el mayor.
TARJETAS (JSON):
{items}
Responde SOLO con un JSON: {{"estimaciones": [{{"id": "t_...", "esfuerzo": 1, "por": "pocas palabras"}}]}}"""
dj, raw = kr.agente_json(lambda p: kr.claude_read_only(str(HOME / "repos" / "ro"), p, model="sonnet"),
                         PROMPT.format(items=json.dumps(items, ensure_ascii=False)), ("estimaciones",))
if dj is None:
    sys.exit("sin estimación: " + raw[-300:])
PRIO = {1: 10, 2: 9, 3: 7, 4: 5, 5: 3}
tit = {i["id"]: i["titulo"] for i in items}
for e in sorted(dj["estimaciones"], key=lambda e: int(e.get("esfuerzo") or 5)):
    if e.get("id") not in tit:
        continue
    p = PRIO.get(int(e.get("esfuerzo") or 5), 3)
    if "--dry" not in sys.argv:
        subprocess.run(["hermes", "kanban", "edit", e["id"], "--priority", str(p)], capture_output=True)
    print(f'{e["esfuerzo"]} p{p:<2} {e["id"]} {tit[e["id"]][:85]} · {e.get("por", "")[:50]}')
