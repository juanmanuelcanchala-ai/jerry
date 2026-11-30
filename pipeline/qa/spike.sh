#!/bin/bash
# Spike QA con video: front de conversations (vite dev) contra los backends locales de fcdev, sesion por cookie.
set -uo pipefail
QA=~/pipeline/qa; OUT=$QA/spike; mkdir -p "$OUT"; rm -f "$OUT"/*
APP=~/Funnelchat/conversations/front/conversations
PORT=5181

# 1) token Sanctum del usuario de prueba local (no se imprime)
TOKEN=$(curl -s -X POST localhost:8003/api/login -H "Content-Type: application/json" -H "Accept: application/json" \
  -d '{"email":"pago@test.com","password":"test123"}' | python3 -c "
import sys, json
d = json.load(sys.stdin)
def find(x):
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ('token', 'access_token', 'plainTextToken') and isinstance(v, str): return v
            r = find(v)
            if r: return r
    return None
print(find(d) or '')")
echo "token len=${#TOKEN}"
[ -n "$TOKEN" ] || { echo "sin token"; exit 1; }

# 2) front en modo dev apuntando a los backends locales
cd "$APP"
export VITE_API_FLOW_URL=http://localhost:8002 VITE_API_MESSAGE_URL=http://localhost:8002 VITE_API_CONTACT_URL=http://localhost:8002 \
       VITE_API_USER_URL=http://localhost:8003 VITE_API_DEVICE_URL=http://localhost:8003 \
       VITE_API_COMMUNITIES_URL=http://localhost:8001 VITE_API_COMMUNITIES_CLI_URL=http://localhost:8001
setsid nohup npx vite --port $PORT --strictPort --host 127.0.0.1 > "$OUT/vite.log" 2>&1 &
VPID=$!
trap 'kill -- -$VPID 2>/dev/null; pkill -f "[v]ite --port '$PORT'" 2>/dev/null' EXIT
for i in $(seq 1 60); do curl -s -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 2; done
curl -s -o /dev/null -w "vite: %{http_code}\n" "http://127.0.0.1:$PORT/"

# 3) Playwright: cookie de sesion, navegar, grabar video y captura
cd "$QA"
TOKEN="$TOKEN" PORT=$PORT OUT="$OUT" node - <<'JS'
const { chromium } = require('playwright');
(async () => {
  const browser = await chromium.launch({ executablePath: '/home/hermes/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome' });
  const ctx = await browser.newContext({ viewport: { width: 1366, height: 768 }, recordVideo: { dir: process.env.OUT, size: { width: 1366, height: 768 } } });
  await ctx.addCookies([{ name: 'token', value: process.env.TOKEN, domain: '127.0.0.1', path: '/' }]);
  const page = await ctx.newPage();
  const errs = [];
  page.on('pageerror', e => errs.push('pageerror: ' + e.message.slice(0, 150)));
  page.on('response', r => { if (r.status() >= 400 && /localhost:800\d/.test(r.url())) errs.push(`${r.status()} ${r.url().slice(0, 120)}`); });
  await page.goto(`http://127.0.0.1:${process.env.PORT}/`, { waitUntil: 'networkidle', timeout: 90000 }).catch(e => errs.push('goto: ' + e.message.slice(0, 120)));
  await page.waitForTimeout(4000);
  console.log('url final:', page.url());
  console.log('titulo:', await page.title());
  const txt = (await page.locator('body').innerText().catch(() => '')).replace(/\s+/g, ' ').slice(0, 300);
  console.log('texto visible:', txt);
  await page.screenshot({ path: `${process.env.OUT}/inicio.png`, fullPage: false });
  await ctx.close(); await browser.close();
  console.log('errores (' + errs.length + '):'); errs.slice(0, 12).forEach(e => console.log('  ', e));
})();
JS

# 4) webm -> mp4 liviano
V=$(ls "$OUT"/*.webm 2>/dev/null | head -1)
[ -n "$V" ] && ffmpeg -loglevel error -y -i "$V" -vf "fps=15,scale=1280:-2" -c:v libx264 -crf 30 -preset veryfast -pix_fmt yuv420p "$OUT/demo.mp4"
ls -la "$OUT" | grep -E "png|mp4|webm"
