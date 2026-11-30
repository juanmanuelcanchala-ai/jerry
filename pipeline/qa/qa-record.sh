#!/usr/bin/env bash
# QA con video: levanta un front (vite dev) contra los backends locales de fcdev, entra con un usuario de prueba
# y corre un guion de Playwright grabando video + una captura por paso. Siempre baja el front al terminar.
# Uso: qa-record.sh <dir-del-front> <guion.js> <salida> [email]
#   <dir-del-front>: p. ej. <worktree>/front/conversations (con los cambios de la rama)
#   Sale 0 si todos los pasos pasaron, 1 si alguno falló, 2 si no se pudo levantar/grabar.
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
APP="$1"; GUION="$2"; OUT="$3"; EMAIL="${4:-pago@test.com}"
QA="$HOME/pipeline/qa"
mkdir -p "$OUT"; rm -f "$OUT"/*.webm "$OUT"/*.png "$OUT"/demo.mp4 "$OUT"/resultado.json

# Un solo QA a la vez (los backends locales son compartidos)
exec 9>"$HOME/pipeline/state/qa.lock"
flock -w 1800 9 || { echo "QA: otro QA ocupa el entorno hace 30 min"; exit 2; }

# Token Sanctum del usuario de prueba local (seeders TestUsersSeeder; nunca usuarios reales)
TOKEN=$(curl -s -m 15 -X POST localhost:8003/api/login -H "Content-Type: application/json" -H "Accept: application/json" \
  -d "{\"email\":\"$EMAIL\",\"password\":\"test123\"}" | python3 -c "
import sys, json
try: d = json.load(sys.stdin)
except Exception: print(''); sys.exit()
def f(x):
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ('token', 'access_token', 'plainTextToken') and isinstance(v, str): return v
            r = f(v)
            if r: return r
print(f(d) or '')")
[ -n "$TOKEN" ] || { echo "QA: no pude iniciar sesión con $EMAIL en accounts local (¿faltan PlansSeeder/TestUsersSeeder?)"; exit 2; }

# URLs de backends locales: las que el propio front documenta en .env.example (comentadas o no)
if [ -f "$APP/.env.example" ]; then
  while IFS= read -r l; do export "$l"; done < <(sed -nE 's/^#? ?(VITE_[A-Z0-9_]+=https?:\/\/localhost[^ ]*).*/\1/p' "$APP/.env.example")
fi
export VITE_DEV_TOKEN="$TOKEN"
# 17-oct (#2378): el gate deja instaladas las deps de la BASE en el mismo checkout (las usa para la línea base), así que
# «hay node_modules» no alcanza: el front no compilaba (faltaba libphonenumber-js). Con pnpm se instala siempre (si ya
# está al día tarda segundos); con npm, si falta node_modules o el lockfile es más nuevo que la instalación.
if [ -f "$APP/pnpm-lock.yaml" ]; then
  # 7-nov: CI=true para que pnpm no aborte con ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY cuando el slot tiene node_modules
  # de otra versión de pnpm (vps3 fischer-slot4, del 29-oct; el front pide pnpm@11.10): sin TTY no puede preguntar si los borra
  (cd "$APP" && CI=true pnpm install --frozen-lockfile --prefer-offline >"$OUT/install.log" 2>&1) \
    || { echo "QA: no pude instalar las dependencias del front (pnpm)"; tail -15 "$OUT/install.log"; exit 2; }
elif [ ! -d "$APP/node_modules" ] || [ "$APP/package-lock.json" -nt "$APP/node_modules/.package-lock.json" ]; then
  (cd "$APP" && { npm ci >"$OUT/install.log" 2>&1 || npm install >>"$OUT/install.log" 2>&1; }) \
    || { echo "QA: no pude instalar las dependencias del front (npm)"; tail -15 "$OUT/install.log"; exit 2; }
fi

PORT=""
for p in $(seq 5190 5199); do (echo > /dev/tcp/127.0.0.1/$p) 2>/dev/null || { PORT=$p; break; }; done
[ -n "$PORT" ] || { echo "QA: sin puerto libre"; exit 2; }
# 28-oct (lección B31): con --force la limpieza vieja («vite --port N») no encontraba a Vite, y Vite heredaba el lock (fd 9) y
# los pipes del runner: el QA quedaba colgado y el siguiente esperaba 30 min. Ahora Vite es líder de su propio grupo, no hereda
# el lock y se baja por grupo.
(cd "$APP" && exec setsid nohup npx vite --force --port "$PORT" --strictPort --host 127.0.0.1) > "$OUT/vite.log" 2>&1 9>&- &
VPID=$!
cleanup() { kill -TERM -- -"$VPID" 2>/dev/null; pkill -f "[v]ite --force --port $PORT( |\$)" 2>/dev/null; true; }
trap cleanup EXIT
ok=0
for i in $(seq 1 90); do curl -s -o /dev/null -m 3 "http://127.0.0.1:$PORT/" && { ok=1; break; }; sleep 2; done
[ $ok -eq 1 ] || { echo "QA: el front no levantó en 3 min"; tail -20 "$OUT/vite.log"; exit 2; }

(cd "$QA" && TOKEN="$TOKEN" timeout 600 node qa-run.js "$GUION" "$OUT" "$PORT")
[ -f "$OUT/resultado.json" ] || { echo "QA: el navegador no dejó resultado"; exit 2; }

# Video liviano para Discord (<= 8 MB): mp4 a 15 fps; si pesa de más, se baja la calidad
V=$(ls "$OUT"/*.webm 2>/dev/null | head -1)
if [ -n "$V" ]; then
  for crf in 30 36 42; do
    ffmpeg -loglevel error -y -i "$V" -vf "fps=15,scale=1280:-2" -c:v libx264 -crf $crf -preset veryfast -pix_fmt yuv420p \
      -movflags +faststart "$OUT/demo.mp4"
    [ "$(stat -c%s "$OUT/demo.mp4")" -le 8000000 ] && break
  done
  rm -f "$V"
fi
python3 -c "
import json, sys
r = json.load(open('$OUT/resultado.json'))
sys.exit(3 if r.get('entorno') else 0 if r['pasos'] and all(p['ok'] for p in r['pasos']) else 1)"   # 3 = el front no compila (entorno, no el guion)
