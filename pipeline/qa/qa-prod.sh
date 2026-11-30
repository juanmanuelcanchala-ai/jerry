#!/usr/bin/env bash
# QA con video EN PRODUCCIÓN, con la cuenta de QA de FunnelChat (Juan, 27-nov; ~/.hermes/secretos/QA_PROD_EMAIL y
# QA_PROD_PASSWORD, nunca se imprimen). Entra sin grabar y corre un guion de Playwright grabando video + captura por paso.
# Uso: qa-prod.sh <guion.js> <salida> [url-inicial]     (url por defecto https://dashboard.funnelchat.app/)
#   El guion es el cuerpo de una función async con page, base, paso(nombre, fn), ver(texto) (como qa-record.sh).
#   28-nov: y api(metodo, url, cuerpo, opciones) para probar un backend con la sesión ya iniciada (cookies + las cabeceras
#   de sesión que la app usó con ese host: abre antes con page.goto la pantalla que lo llama). Devuelve {status, ok, json,
#   texto}; solo https de FunnelChat, nunca pagos, sin escrituras a envíos/pagos/miembros/clave/conexiones. Cada llamada
#   queda en resultado.json («api», sin cabeceras ni secretos) y cada escritura en «escrituras».
#   Sale 0 si todos los pasos pasaron, 1 si alguno falló, 2 si no se pudo grabar, 3 si no pudo entrar con la cuenta.
#   resultado.json trae además «escrituras» (cada POST/PUT/PATCH/DELETE a FunnelChat) y «bloqueados» (pagos cortados).
# Reglas (también en el prompt de quien lo usa): solo dentro de esa cuenta; nada que llegue a otras personas (mensajes,
# campañas, envíos masivos, tareas de Nova hacia contactos), nada de plan, pagos o facturación, no conectar ni desconectar
# números, y lo que cree lo nombra «QA Jerry …» y lo borra al final.
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
GUION="$1"; OUT="$2"; URL="${3:-}"
QA="$HOME/pipeline/qa"
mkdir -p "$OUT"; rm -f "$OUT"/*.webm "$OUT"/paso-*.png "$OUT"/demo.mp4 "$OUT"/resultado.json
# Un QA de producción a la vez EN ESTA MÁQUINA. 30-nov: la misma cuenta la usan a la vez hermes y los talleres (Juan);
# por eso cada guion nombra lo suyo «QA Jerry <id del encargo> …» y borra solo eso
exec 9>"$HOME/pipeline/state/qa-prod.lock"
flock -w 900 9 || { echo "QA prod: otro QA ocupa la cuenta hace 15 min"; exit 2; }
(cd "$QA" && timeout 600 node qa-prod-run.js "$GUION" "$OUT" $URL)
rc=$?
[ -f "$OUT/resultado.json" ] || { echo "QA prod: el navegador no dejó resultado (salida $rc)"; exit 2; }
[ $rc -eq 3 ] && { python3 -c "import json;print('QA prod:', json.load(open('$OUT/resultado.json')).get('entorno'))"; exit 3; }
# Video liviano (<= 8 MB): mp4 a 15 fps; si pesa de más, se baja la calidad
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
sys.exit(0 if r['pasos'] and all(p['ok'] for p in r['pasos']) else 1)"
