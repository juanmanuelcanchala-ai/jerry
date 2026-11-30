#!/usr/bin/env bash
# 16-nov (Juan: «la idea es que puedan acceder a todas, sin que un VPS tenga una cuenta u otra»): inicia sesión, una por una,
# con las cuentas de Claude que le falten a ESTE VPS y las suma a state/claude-cuentas.json. Cada VPS tiene su propia sesión
# de cada cuenta (una sesión copiada entre máquinas se invalida al renovar el token); todas comparten el cupo de la cuenta.
# Uso (lo corre Juan, porque el inicio de sesión se aprueba en el navegador):
#   hermes:  ssh -t hermes 'bash ~/pipeline/login-cuentas.sh'
#   vps2/3:  ssh -t vps2 'sudo -u hermes -i bash /home/hermes/pipeline/login-cuentas.sh'
# Sin argumentos usa las cuentas con asiento Premium al 16-nov; se pueden pasar otras: login-cuentas.sh cuenta2 cuenta7
set -u
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
CUENTAS=("$@")
[ ${#CUENTAS[@]} -eq 0 ] && CUENTAS=(cuenta2 cuenta3 cuenta4 cuenta10 cuenta12)
LISTA="$HOME/pipeline/state/claude-cuentas.json"
prueba() {   # 0 si la sesión responde (una llamada mínima con haiku, desde un directorio vacío y sin stdin)
  local d="$1"
  [ -f "$d/.credentials.json" ] || return 1
  # 16-nov: una cuenta sin cupo de 5 h o de la semana también tiene sesión válida («You've hit your session limit»)
  (cd /tmp && CLAUDE_CONFIG_DIR="$d" timeout 90 claude -p "Contesta exactamente la palabra ok" --model haiku </dev/null 2>&1) \
    | grep -qiE "^ok|hit your (session|weekly|usage) limit|usage limit|resets [0-9]"
}
for a in "${CUENTAS[@]}"; do
  d="$HOME/.claude-$a"
  if prueba "$d"; then
    echo "· $a: ya tiene sesión en $(hostname)"
  else
    echo
    echo "== $a@funnelchat.com: abre el link que aparece abajo y entra con ESA cuenta =="
    mkdir -p "$d" && chmod 700 "$d"
    CLAUDE_CONFIG_DIR="$d" claude auth login </dev/tty || { echo "· $a: no se completó el inicio de sesión, sigo con la próxima"; continue; }
    if ! prueba "$d"; then echo "· $a: inició sesión pero no responde (¿la cuenta tiene asiento Premium?), no la sumo"; continue; fi
    echo "· $a: lista"
  fi
  python3 - "$LISTA" "$a" "$d" <<'PY'
import json, os, sys
p, alias, d = sys.argv[1:4]
lst = json.load(open(p)) if os.path.exists(p) else []
if not any(x.get("alias") == alias for x in lst):
    lst.append({"alias": alias, "dir": d})
    tmp = p + ".tmp"
    json.dump(lst, open(tmp, "w"), indent=2)
    os.replace(tmp, p)
    print(f"  sumada a claude-cuentas.json: {[x['alias'] for x in lst]}")
PY
done
echo
echo "Midiendo los cupos (limits-watch)…"
if [ -f "$HOME/.hermes/scripts/limits-watch.py" ]; then (cd "$HOME/.hermes/scripts" && timeout 180 python3 limits-watch.py >/dev/null 2>&1 </dev/null); fi
python3 - "$LISTA" <<'PY'
import json, os, sys
lim = os.path.expanduser("~/pipeline/state/limits.json")
d = json.load(open(lim)) if os.path.exists(lim) else {}
c = d.get("claude_cuentas") or {}
for x in json.load(open(sys.argv[1])):
    v = c.get(x["alias"]) or {}
    print(f"  {x['alias']:6} 5 h {v.get('five_hour', {}).get('pct', '?')}% · semana {v.get('seven_day', {}).get('pct', '?')}%  {v.get('error', '')}")
PY
