#!/usr/bin/env bash
# QA EN PRODUCCIÓN en un taller (30-nov, Juan: «las otras vps pueden usar el mismo login, así todos trabajan con qa
# también»). Se corre desde la PC del operador, como instalar-taller.sh:
#   bash instalar-qa-taller.sh <host ssh del satélite, como root> [--probar]
# Copia de hermes a ~/pipeline/qa del usuario hermes del taller el QA de producción (qa-prod.sh, qa-prod-run.js,
# guion-tags.js, package.json, package-lock.json) y, si no lo tiene, ~/.hermes/scripts/kiro-runner.py (las plantillas de
# verificación citan su QA_PROMPT). Instala lo que falte: ffmpeg y awscli (apt), playwright (npm ci), el mismo Chromium
# que usa hermes (qa-prod-run.js lo pide por ruta; si falta, se copia de hermes) y las librerías del sistema que pida.
# Prueba que Chromium arranca y graba. NO copia claves: QA_PROD_EMAIL y QA_PROD_PASSWORD (~/.hermes/secretos) y ~/.aws
# (usuario jerry, solo lectura) las pasa Juan con su comando. Con --probar, además entra a producción con la cuenta de QA
# (qa-prod.sh, un solo paso que abre el tablero, sin escribir nada) y borra lo que grabó.
# Al final dice FALTA … (sale 3) o «QA listo»; con «QA listo», en hermes: "qa": true para ese taller en
# state/talleres.json. La cuenta de QA la usan a la vez hermes y los talleres (Juan, 30-nov): qa-prod.sh solo hace fila
# dentro de cada máquina, y las plantillas piden nombrar lo creado «QA Jerry <id del encargo> …» y borrar solo eso.
# Un taller liviano (Jerry 1.0, usuario taller) no lleva QA.
set -euo pipefail
H="${1:?uso: instalar-qa-taller.sh <host ssh del satélite (root)> [--probar]}"
PROBAR="${2:-}"
[ -z "$PROBAR" ] || [ "$PROBAR" = "--probar" ] || { echo "opción desconocida: $PROBAR" >&2; exit 2; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
CHROME_DIR=$(ssh hermes "grep -o 'ms-playwright/chromium-[0-9]*' ~/pipeline/qa/qa-prod-run.js | head -1")
FFMPEG_DIR=$(ssh hermes "cd ~/.cache && ls -d ms-playwright/ffmpeg-* | tail -1")
[ -n "$CHROME_DIR" ] && [ -n "$FFMPEG_DIR" ] || { echo "no encontré el Chromium ni el ffmpeg del QA en hermes" >&2; exit 2; }
if ! ssh "$H" "test -x /home/hermes/.cache/$CHROME_DIR/chrome-linux64/chrome && test -d /home/hermes/.cache/$FFMPEG_DIR"; then
  echo "copiando $CHROME_DIR y $FFMPEG_DIR de hermes (~400 MB)…"
  ssh hermes "tar -czf - -C ~/.cache $CHROME_DIR $FFMPEG_DIR" \
    | ssh "$H" "id hermes >/dev/null && install -d -o hermes -g hermes /home/hermes/.cache /home/hermes/.cache/ms-playwright \
        && runuser -u hermes -- tar -xzf - -C /home/hermes/.cache"
fi
ssh hermes 'cd ~ && tar -czf - pipeline/qa/qa-prod.sh pipeline/qa/qa-prod-run.js pipeline/qa/guion-tags.js \
  pipeline/qa/package.json pipeline/qa/package-lock.json .hermes/scripts/kiro-runner.py' > "$T/t.tgz"
ssh "$H" "PROBAR='$PROBAR' CHROME_DIR='$CHROME_DIR' bash -s" < <(cat <<'REMOTO'
set -euo pipefail
U=hermes; D=/home/$U
id "$U" >/dev/null
[ -e $D/pipeline/state/taller-liviano ] && { echo "este taller es liviano: no lleva QA" >&2; exit 2; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
base64 -d > "$tmp/t.tgz" <<'TGZ'
REMOTO
base64 "$T/t.tgz"
cat <<'REMOTO'
TGZ
tar -xzf "$tmp/t.tgz" -C "$tmp"
export DEBIAN_FRONTEND=noninteractive
paquetes=()
command -v ffmpeg >/dev/null || paquetes+=(ffmpeg)
command -v aws >/dev/null || [ -x $D/.local/bin/aws ] || paquetes+=(awscli)
if [ ${#paquetes[@]} -gt 0 ]; then
  echo "apt: ${paquetes[*]}"
  apt-get update -qq && apt-get install -y -qq "${paquetes[@]}" >/dev/null
fi
install -d -o $U -g $U $D/pipeline $D/pipeline/qa $D/pipeline/state $D/.hermes $D/.hermes/scripts
for f in qa-prod.sh qa-prod-run.js guion-tags.js package.json package-lock.json; do
  if [ -e $D/pipeline/qa/$f ] && ! cmp -s $D/pipeline/qa/$f "$tmp/pipeline/qa/$f"; then
    cp -p $D/pipeline/qa/$f $D/pipeline/qa/$f.antes-qa
  fi
  m=644; [ $f = qa-prod.sh ] && m=755
  install -o $U -g $U -m $m "$tmp/pipeline/qa/$f" $D/pipeline/qa/$f
done
[ -e $D/.hermes/scripts/kiro-runner.py ] || install -o $U -g $U -m 644 "$tmp/.hermes/scripts/kiro-runner.py" $D/.hermes/scripts/kiro-runner.py
como() { runuser -u $U -- bash -lc "$1"; }
# playwright de package-lock.json (vps2/vps3 ya lo tienen)
como 'cd ~/pipeline/qa && quiero=$(node -p "require(\"./package-lock.json\").packages[\"node_modules/playwright\"].version") \
  && tengo=$(node -p "require(\"./node_modules/playwright/package.json\").version" 2>/dev/null || true) \
  && { [ "$tengo" = "$quiero" ] || npm ci --no-audit --no-fund --loglevel=error; }'
cat > $D/pipeline/qa/humo-qa.js <<'JS'
// Prueba de humo del QA (instalar-qa-taller.sh): Chromium arranca y graba video. No sale a internet.
const { chromium } = require("playwright");
const fs = require("fs");
const exe = process.env.QA_CHROME;
const dir = fs.mkdtempSync("/tmp/humo-qa-");
(async () => {
  const b = await chromium.launch({ executablePath: exe });
  const ctx = await b.newContext({ recordVideo: { dir } });
  const p = await ctx.newPage();
  await p.setContent("<h1>QA</h1>");
  await p.waitForTimeout(500);
  await ctx.close();
  await b.close();
  const n = fs.readdirSync(dir).filter((f) => f.endsWith(".webm")).length;
  fs.rmSync(dir, { recursive: true, force: true });
  if (!n) throw new Error("no grabó video");
  console.log("ok");
})().catch((e) => { console.error(String(e.message || e).split("\n")[0]); process.exit(1); });
JS
chown $U:$U $D/pipeline/qa/humo-qa.js
humo() { como "cd ~/pipeline/qa && QA_CHROME=$D/.cache/$CHROME_DIR/chrome-linux64/chrome timeout 120 node humo-qa.js" 2>&1 | tail -1; }
r=$(humo || true)
if [ "$r" != "ok" ]; then
  echo "Chromium no arrancó ($r): instalo sus librerías"
  (cd $D/pipeline/qa && PATH="$D/.local/bin:$PATH" ./node_modules/.bin/playwright install-deps chromium >/dev/null 2>&1) || true
  r=$(humo || true)
fi
falta=()
[ "$r" = "ok" ] || falta+=("Chromium no arranca o no graba: $r")
[ -s $D/.hermes/secretos/QA_PROD_EMAIL ] && [ -s $D/.hermes/secretos/QA_PROD_PASSWORD ] \
  || falta+=("QA_PROD_EMAIL y QA_PROD_PASSWORD en ~/.hermes/secretos (comando de Juan)")
como 'aws sts get-caller-identity >/dev/null 2>&1' || falta+=("~/.aws de solo lectura, usuario jerry (comando de Juan)")
if [ ${#falta[@]} -eq 0 ] && [ "${PROBAR:-}" = "--probar" ]; then
  out=$(mktemp -d /tmp/qa-probar-XXXX); chown $U:$U "$out"
  printf '%s\n' 'await paso("Abre el tablero con la cuenta de QA", async () => {' \
    '  await page.goto(base, { waitUntil: "domcontentloaded" });' \
    '  await page.waitForTimeout(3000);' \
    '  if (new URL(page.url()).hostname === "login.funnelchat.app") throw new Error("volvió al login");' '});' > "$out/guion.js"
  chown $U:$U "$out/guion.js"
  if como "~/pipeline/qa/qa-prod.sh $out/guion.js $out/salida >$out/log 2>&1"; then
    echo "prueba en producción: entró con la cuenta de QA y abrió el tablero"
  else
    falta+=("la prueba en producción falló: $(grep -m1 'QA prod' $out/log || tail -1 $out/log)")
  fi
  rm -rf "$out"
fi
if [ ${#falta[@]} -gt 0 ]; then printf 'FALTA: %s\n' "${falta[@]}"; exit 3; fi
echo "QA listo en $(hostname): en hermes, \"qa\": true para este taller en state/talleres.json"
REMOTO
)
