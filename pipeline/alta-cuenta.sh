#!/usr/bin/env bash
# Alta de una cuenta de Claude para el runner de Fischer (21-oct: la organización deshabilitó principal, respaldo y cuenta2-cuenta6).
# Uso: alta-cuenta.sh cuentaN   -> comprueba que la cuenta ya inició sesión y responde, y la suma a state/claude-cuentas.json
#      (antes de «principal», que siempre va al final). Si no responde, muestra el error y no la suma.
# Para iniciar sesión (lo hace Juan, pide el navegador):  ssh -t hermes 'CLAUDE_CONFIG_DIR=$HOME/.claude-cuentaN claude'  y ahí /login
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
A="${1:?uso: alta-cuenta.sh cuentaN}"; D="$HOME/.claude-$A"
[ -d "$D" ] || { echo "no existe $D"; exit 2; }
[ -f "$D/.credentials.json" ] || { echo "$A: todavía no inició sesión (falta $D/.credentials.json)"; exit 3; }
R=$(CLAUDE_CONFIG_DIR="$D" timeout 120 claude -p "responde solo: ok" --model haiku 2>&1 | tail -1)
if ! echo "$R" | grep -qi '^ok'; then echo "$A: no responde: ${R:0:200}"; exit 4; fi
python3 - "$A" "$D" <<'PY'
import json, sys
from pathlib import Path
f = Path.home() / "pipeline/state/claude-cuentas.json"
c = json.loads(f.read_text())
a, d = sys.argv[1], sys.argv[2]
if any(x["alias"] == a for x in c):
    print(f"{a}: ya estaba en claude-cuentas.json"); sys.exit(0)
i = next((k for k, x in enumerate(c) if x["alias"] == "principal"), len(c))
c.insert(i, {"alias": a, "dir": d})
t = f.with_suffix(".tmp"); t.write_text(json.dumps(c, indent=1)); t.replace(f)
print(f"{a}: dada de alta (responde y quedó antes de principal)")
PY
