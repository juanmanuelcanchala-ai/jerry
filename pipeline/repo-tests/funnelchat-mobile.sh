#!/usr/bin/env bash
# Tests de funnelchat-mobile (app Expo / React Native). 6-nov (B88, Juan: «bug que entra, bug que se busca resolver»): la app
# tenía 7 bugs abiertos y el pipeline no la vigilaba.
# Uso (lo llama gates.sh): funnelchat-mobile.sh <worktree> <base> <affected|full>
#      prueba puntual (programador): funnelchat-mobile.sh <worktree> <base> puntual <archivo.test.ts> [...]
# Solo cuentan REGRESIONES contra el merge-base: tests de jest que pasaban y ahora fallan (o desaparecen) y errores de tsc
# nuevos. En MODO_PUNTUAL corre solo esos tests en HEAD, sin línea base: sale 1 si alguno falla y 2 si no pudo correr.
# Lo que no se prueba acá (push, sonido, gestos en un teléfono real) lo dice el PR: el QA lo hace una persona.
set -uo pipefail
WT="$(cd "$1" && pwd)" || exit 2; BASE="$2"; SCOPE="${3:-affected}"; shift 3 2>/dev/null || shift $#
cd "$WT" || exit 2
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || git rev-parse "$BASE")
CACHE="$HOME/pipeline/baselines"; mkdir -p "$CACHE"
T=""
limpiar() { [ -n "$T" ] && { git -C "$WT" worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"; }; rm -f /tmp/fm-$$.*; }
trap limpiar EXIT
trap 'exit 143' TERM INT HUP

deps() {   # <dir>: npm ci si falta node_modules o cambió el package-lock (sello por sha del lock)
  local lock; lock=$(sha1sum "$1/package-lock.json" 2>/dev/null | cut -c1-40)
  [ -d "$1/node_modules" ] && [ "$(cat "$1/node_modules/.sello-fischer" 2>/dev/null)" = "$lock" ] && return 0
  (cd "$1" && npm ci --no-audit --no-fund) > /tmp/fm-$$.npm 2>&1 && echo "$lock" > "$1/node_modules/.sello-fischer" && return 0
  echo "[mobile] npm ci falló en $1:"; tail -8 /tmp/fm-$$.npm; return 1
}

jest_tsv() {   # <dir> <salida> [tests…]: una línea «PASS|FAIL<TAB>archivo::nombre» por test; 1 si jest no dejó resultados
  local dir="$1" out="$2"; shift 2
  # --forceExit: varios tests dejan timers o sockets abiertos y jest no terminaba. Los archivos que se cuelgan en main (bucle
  # infinito, p. ej. TwoFactorScreen.test.tsx el 6-nov) van en state/mobile-tests-colgados.txt y se saltean.
  local ign=(); while read -r l; do [ -n "$l" ] && [ "${l:0:1}" != "#" ] && ign+=(--testPathIgnorePatterns "$l"); done \
    < <(cat "$HOME/pipeline/state/mobile-tests-colgados.txt" 2>/dev/null)
  (cd "$dir" && CI=1 timeout 1500 npx jest --ci --forceExit --testTimeout=30000 --maxWorkers=4 "${ign[@]}" --json \
     --outputFile=/tmp/fm-$$.json "$@" > /tmp/fm-$$.jestlog 2>&1)
  python3 -c '
import json, sys, os
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
raiz = sys.argv[3]
with open(sys.argv[2], "w") as f:
    for r in d.get("testResults") or []:
        arch = os.path.relpath(r.get("name") or r.get("testFilePath") or "?", raiz)
        ars = r.get("assertionResults") or []
        if not ars:   # el archivo no cargó (error de import): cuenta como un fallo del archivo
            f.write(("FAIL" if r.get("status") == "failed" else "PASS") + "\t" + arch + "::(archivo)\n")
        for a in ars:
            if a.get("status") in ("passed", "failed"):
                f.write(("PASS" if a["status"] == "passed" else "FAIL") + "\t" + arch + "::" + a.get("fullName", "?") + "\n")
' /tmp/fm-$$.json "$out" "$dir" || { echo "[mobile] jest no dejó resultados:"; tail -15 /tmp/fm-$$.jestlog; return 1; }
  rm -f /tmp/fm-$$.json
}

tsc_err() { (cd "$1" && timeout 900 npx tsc --noEmit --pretty false 2>&1) | grep -oE "^[^(: ]+\([0-9]+,[0-9]+\): error TS[0-9]+: .*" | sed -E 's/\([0-9]+,[0-9]+\)//' | sort -u; }

deps "$WT" || exit 2

if [ "$SCOPE" = "puntual" ]; then   # MODO_PUNTUAL
  [ $# -gt 0 ] || { echo "[mobile] puntual sin archivos de test"; exit 2; }
  jest_tsv "$WT" /tmp/fm-$$.head "$@" || exit 2
  [ -s /tmp/fm-$$.head ] || { echo "[mobile] no se corrió ningún test"; exit 2; }
  if grep -q "^FAIL" /tmp/fm-$$.head; then echo "[mobile] fallan:"; grep "^FAIL" /tmp/fm-$$.head | cut -f2 | head -20 | sed 's/^/  /'; exit 1; fi
  echo "[mobile] $(grep -c . /tmp/fm-$$.head) test(s) pasan"; exit 0
fi

RC=0
# Línea base (merge-base), cacheada por sha
BJ="$CACHE/funnelchat-mobile-${MB}.tsv"; BT="$CACHE/funnelchat-mobile-${MB}.tsc"
if [ ! -s "$BJ" ] || [ ! -f "$BT" ]; then
  T=$(mktemp -d -p "$HOME/pipeline/tmp-op" fm-base.XXXX)
  git worktree add -q --detach "$T/base" "$MB" || { echo "[mobile] no pude armar la base"; exit 2; }
  if cmp -s "$WT/package-lock.json" "$T/base/package-lock.json"; then ln -s "$WT/node_modules" "$T/base/node_modules"; else deps "$T/base" || exit 2; fi
  jest_tsv "$T/base" /tmp/fm-$$.base || exit 2
  tsc_err "$T/base" > /tmp/fm-$$.basetsc
  mv /tmp/fm-$$.base "$BJ"; mv /tmp/fm-$$.basetsc "$BT"
fi

echo "[mobile] jest (rama)"
jest_tsv "$WT" /tmp/fm-$$.head || exit 2
REG=$(join -t$'\t' -1 2 -2 2 <(grep "^PASS" "$BJ" | sort -t$'\t' -k2) <(sort -t$'\t' -k2 /tmp/fm-$$.head) | awk -F'\t' '$3=="FAIL"{print $1}')
FALTAN=$(comm -23 <(grep "^PASS" "$BJ" | cut -f2 | sort -u) <(cut -f2 /tmp/fm-$$.head | sort -u))
NUEVOS_FAIL=$(comm -13 <(cut -f2 "$BJ" | sort -u) <(grep "^FAIL" /tmp/fm-$$.head | cut -f2 | sort -u))
# Un test que «ya no corre» casi siempre es un renombre (6-nov: f31500b cambió el título de uno de ConnectDeviceScreen): se avisa
# pero no bloquea; borrar o saltear tests lo vigila el auditor.
[ -n "$FALTAN" ] && { echo "[mobile] aviso: tests que pasaban y ya no corren con ese nombre (¿renombrados?):"; echo "$FALTAN" | head -10 | sed 's/^/  /'; }
if [ -n "$REG$NUEVOS_FAIL" ]; then
  RC=1
  [ -n "$REG" ] && { echo "[mobile] REGRESIONES (pasaban en la base):"; echo "$REG" | head -20 | sed 's/^/  /'; }
  [ -n "$NUEVOS_FAIL" ] && { echo "[mobile] tests nuevos que fallan:"; echo "$NUEVOS_FAIL" | head -10 | sed 's/^/  /'; }
else
  echo "[mobile] jest: $(grep -c '^PASS' /tmp/fm-$$.head) pasan, sin regresiones ($(grep -c '^FAIL' "$BJ") ya fallaban en la base)"
fi

echo "[mobile] tsc"
tsc_err "$WT" > /tmp/fm-$$.tsc
NTS=$(comm -23 /tmp/fm-$$.tsc "$BT")
if [ -n "$NTS" ]; then echo "[mobile] errores de typecheck nuevos:"; echo "$NTS" | head -30 | sed 's/^/  /'; RC=1
else echo "[mobile] tsc: sin errores nuevos ($(grep -c . "$BT") ya estaban en la base)"; fi
exit $RC
