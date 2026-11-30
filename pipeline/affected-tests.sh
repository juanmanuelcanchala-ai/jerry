#!/usr/bin/env bash
# Corre solo los tests afectados por los cambios respecto a una base, para el loop rapido del coder.
# Uso: affected-tests.sh <repo> <base> [--print]
#   Laravel (fcdev): app/Modules/<M>/** -> tests/{Feature,Unit}/<M> + los tests cambiados.
#                    Cambios transversales (Shared, Providers, config, migraciones, rutas, composer) -> suite completa.
#   Frontend:        vitest related <archivos cambiados> en cada front/<app> tocado; los fallos que ya
#                    existian en el commit base NO cuentan (linea base bajo demanda, solo regresiones).
#   AFFECTED_ONLY=front|back limita a esa capa (el cierre corre el back por suite-regression aparte).
set -uo pipefail
# CPU (16-oct: el VPS llegó a carga 167): vitest abre un worker por CPU; con varias tareas a la vez se multiplicaba.
export VITEST_MAX_THREADS=2 VITEST_MIN_THREADS=1 VITEST_MAX_FORKS=2 VITEST_MIN_FORKS=1
# 28-oct (lección B36): vitest corre SIN red. Tests que dejan salir HTTP real (MSW en bypass/warn) hacían abortar el fork al
# cerrarse con sockets abiertos (assert de libuv en Node 22) y el gate caía con «Channel closed». Los installs siguen con red.
NONET=(); unshare -rn true 2>/dev/null && NONET=(unshare -rn sh -c 'ip link set lo up 2>/dev/null; exec "$@"' sh)
# Como mucho FRONT_MAX corridas de vitest a la vez en el VPS (el resto espera su turno)
# 26-oct (B22): con 4 corridas a la vez y workers de vitest de 3,5 GB, el OOM mató al runner y al gateway (21:50). Ahora son
# 3 corridas como mucho y cada una espera (hasta 20 min) a que haya 7 GB libres antes de arrancar.
FSEM=""; while [ -z "$FSEM" ]; do for i in $(seq 1 "${FRONT_MAX:-3}"); do
  exec {FFD}>"$HOME/pipeline/state/front-sem-$i.lock"; if flock -n "$FFD"; then FSEM=$i; break; fi; exec {FFD}>&-; done
  [ -z "$FSEM" ] && sleep 15; done
_esp=0; while [ "$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo)" -lt 7 ] && [ "$_esp" -lt 1200 ]; do sleep 15; _esp=$((_esp+15)); done
export PATH="$HOME/.local/bin:$PATH"
REPO="$1"; BASE="$2"; PRINT="${3:-}"
cd "$REPO" || exit 2
eval "$(python3 "$HOME/pipeline/slot.py" env "$PWD")"
DOM="$FC_DOM"
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || echo "$BASE")
CHANGED=$({ git diff --name-only "$MB"; git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)
ONLY="${AFFECTED_ONLY:-both}"
RC=0

# back_tests <args fctest...>: corre los tests y, si hay linea base del commit base, falla solo por
# regresiones (PASS en la base -> FAIL ahora) o por tests nuevos que fallan. Los fallos previos no cuentan.
# 17-oct (t_0a821539, lección A15): sin línea base exacta para el merge-base, los tests corrían SIN comparar y cualquier falla
# vieja de main contaba. Se usa la más nueva que la rama ya contiene (la de suite-regression.sh hace lo mismo).
linea_base_cercana() {
  local exacta="$HOME/pipeline/baselines/$DOM-$(git rev-parse "$MB").tsv" f s ts mejor="" mt=0
  [ -f "$exacta" ] && { echo "$exacta"; return; }
  for f in "$HOME/pipeline/baselines/$DOM"-*.tsv; do
    s=$(basename "$f" .tsv); s=${s#"$DOM"-}
    [[ "$s" =~ ^[0-9a-f]{40}$ ]] || continue
    git merge-base --is-ancestor "$s" HEAD 2>/dev/null || continue
    ts=$(git log -1 --format=%ct "$s" 2>/dev/null || echo 0)
    [ "$ts" -gt "$mt" ] && { mejor="$f"; mt=$ts; }
  done
  [ -n "$mejor" ] && echo "[afectados] sin línea base para ${MB:0:9}: comparo contra $(basename "$mejor" .tsv | tail -c 41 | head -c 9)" >&2
  echo "$mejor"
}
back_tests() {
  local BL J="back/storage/logs/junit-aff-$$.xml" rc
  BL=$(linea_base_cercana); [ -n "$BL" ] || BL="$HOME/pipeline/baselines/$DOM-sin-linea-base.tsv"
  # Bases de test con el esquema de las migraciones de este checkout (si no, los tests nuevos fallan por esquema)
  "$HOME/pipeline/testdb-sync.sh" "$DOM" >&2 || { echo "[afectados] no pude preparar las bases de test de $DOM"; return 1; }
  if [ ! -f "$BL" ]; then fctest "$DOM" "$@"; return; fi
  fctest "$DOM" --log-junit "/var/www/storage/logs/junit-aff-$$.xml" "$@" > "/tmp/aff-$$.log" 2>&1; rc=$?
  if [ ! -s "$J" ]; then cat "/tmp/aff-$$.log"; return $rc; fi
  python3 - "$J" "$BL" "$DOM" "$(git rev-parse --abbrev-ref HEAD 2>/dev/null)" <<'PY'
import sys, subprocess, os, xml.etree.ElementTree as ET
base = {}
for l in open(sys.argv[2]):
    st, _, name = l.rstrip("\n").partition("\t")
    base[name] = st
bad, pre, ok = [], 0, 0
for tc in ET.parse(sys.argv[1]).iter("testcase"):
    name = f'{tc.get("classname") or tc.get("file")}::{tc.get("name")}'
    if tc.find("failure") is None and tc.find("error") is None:
        ok += 1
    elif base.get(name) == "FAIL":
        pre += 1
    else:
        bad.append(name)
if bad:   # la misma "regresión" en otra rama del repo en 48 h = entorno o main (regresion_conocida.py, 17-oct)
    r = subprocess.run(["python3", os.path.expanduser("~/pipeline/regresion_conocida.py"), sys.argv[3], sys.argv[4]],
                       input="\n".join(bad), capture_output=True, text=True)
    if r.returncode == 0:
        sys.stderr.write(r.stderr)
        pre += len(bad) - len([l for l in r.stdout.splitlines() if l.strip()])
        bad = [l for l in r.stdout.splitlines() if l.strip()]
print(f"[afectados] {ok} pasan, {pre} fallaban ya en la base o son conocidas (no cuentan), {len(bad)} regresiones o tests nuevos en rojo")
for b in bad[:40]:
    print("  REGRESION:", b)
sys.exit(1 if bad else 0)
PY
  rc=$?
  [ $rc -ne 0 ] && grep -B2 -A25 -E "FAILED|✗|⨯" "/tmp/aff-$$.log" | head -150
  rm -f "$J" "/tmp/aff-$$.log"
  return $rc
}

# fail_ids <vitest-json> >> <acumulador>: imprime un id por test fallido -> "<archivo>::<describe > ... > it>"
fail_ids() {
  [ -s "$1" ] || return 0
  python3 - "$1" <<'PY'
import sys, json, os
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(0)
for tr in d.get("testResults", []):
    f = os.path.basename(tr.get("name") or "")
    fallos = [a for a in tr.get("assertionResults", []) if a.get("status") == "failed"]
    for a in fallos:
        path = (a.get("ancestorTitles") or []) + [a.get("title") or a.get("fullName") or ""]
        print(f + "::" + " > ".join(path))
    if tr.get("status") == "failed" and not fallos:
        print(f + "::(el archivo no corre)")
PY
}

# front_regression <app> <relfile...>: corre vitest related; los fallos que tambien fallan (o no compilan)
# en el commit base no cuentan. Solo bloquean las regresiones y los tests nuevos en rojo.
front_regression() {
  local app="$1"; shift
  local files=("$@")
  local tag; tag=$(echo "$app" | tr / _)
  local wd="/tmp/aff-front-$$-$tag"; mkdir -p "$wd"
  local out="$wd/branch.json"
  # Si la rama cambió las deps del app, sus node_modules no las tienen: instalar las de la RAMA antes de correr (17-oct,
  # conversations#1935: 44 archivos "no corren" porque faltaba la dependencia nueva y se contaban como regresiones)
  if echo "$CHANGED" | grep -qE "^$app/(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock)$"; then
    echo "[afectados] $app: la rama cambió dependencias: las instalo antes de correr"
    (cd "$app" && { [ -f pnpm-lock.yaml ] && CI=true pnpm install --frozen-lockfile --prefer-offline --silent >/dev/null 2>&1 \
        || npm ci --silent >/dev/null 2>&1 || npm install --silent >/dev/null 2>&1; })
  fi
  # 28-oct (vps3, t_de067848): un slot tenía @funnelchat-dev/frontend-library 1.214.11 instalada y el app pedía 1.217.x; los tests
  # con componentes de la librería salían rojos también en la base y la tarjeta no convergía. Si la versión instalada es MÁS VIEJA
  # que la que pide el package.json del app, se reinstalan las dependencias del slot antes de correr.
  if [ -d "$app/node_modules" ] && (cd "$app" && node -e '
const lib = "@funnelchat-dev/frontend-library";
const p = require("./package.json"); const pide = ((p.dependencies || {})[lib] || (p.devDependencies || {})[lib] || "").replace(/^[^0-9]*/, "");
let inst = ""; try { inst = require("./node_modules/" + lib + "/package.json").version; } catch (e) {}
const n = v => v.split(/[.-]/).slice(0, 3).map(x => parseInt(x, 10) || 0);
const vieja = (a, b) => { for (let i = 0; i < 3; i++) { if (a[i] !== b[i]) return a[i] < b[i]; } return false; };
if (pide && (!inst || vieja(n(inst), n(pide)))) { console.log(inst || "ninguna", pide); process.exit(0); }
process.exit(1);' > "$wd/lib-vieja" 2>/dev/null); then
    echo "[afectados] $app: frontend-library instalada $(cut -d' ' -f1 "$wd/lib-vieja") y el app pide $(cut -d' ' -f2 "$wd/lib-vieja"): reinstalo dependencias"
    (cd "$app" && { [ -f pnpm-lock.yaml ] && CI=true pnpm install --frozen-lockfile --prefer-offline --silent >/dev/null 2>&1 \
        || npm ci --silent >/dev/null 2>&1 || npm install --silent >/dev/null 2>&1; })
  fi
  (cd "$app" && { [ -d node_modules ] || npm ci --silent >/dev/null 2>&1 || npm install --silent >/dev/null 2>&1; } \
     && "${NONET[@]}" npx vitest related "${files[@]}" --run --passWithNoTests --dangerouslyIgnoreUnhandledErrors --reporter=json --outputFile="$out" >/dev/null 2>&1)
  local brc=$?
  # 22-oct (t_797eca56): si vitest muere por el entorno («write ECANCELED ... SSL destruction», carga alta) no deja el JSON y el
  # modo estricto contaba como regresión los ~350 rojos que ya había en main. Un reintento antes de rendirse.
  if [ ! -s "$out" ]; then
    echo "[afectados] $app: sin reporte JSON en la rama (rc=$brc): reintento una vez"
    sleep 20
    (cd "$app" && "${NONET[@]}" npx vitest related "${files[@]}" --run --passWithNoTests --dangerouslyIgnoreUnhandledErrors --reporter=json --outputFile="$out" >/dev/null 2>&1)
    brc=$?
  fi
  # Sin reporte utilizable (la rama no compila/revienta): se corre normal y cuenta tal cual (nunca pasar en silencio).
  if [ ! -s "$out" ]; then
    echo "[afectados] $app: sin reporte JSON en la rama (rc=$brc), modo estricto:"
    rm -rf "$wd"
    (cd "$app" && "${NONET[@]}" npx vitest related "${files[@]}" --run --passWithNoTests --dangerouslyIgnoreUnhandledErrors); return $?
  fi
  fail_ids "$out" | sort -u > "$wd/branch_fail.txt"
  if [ ! -s "$wd/branch_fail.txt" ]; then
    echo "[afectados] $app: vitest related (${#files[@]} archivos) — ok"; rm -rf "$wd"; return 0
  fi
  # Deps del app cambiadas: la base necesita SUS dependencias (no se puede reusar node_modules de la rama). Antes se rendía y
  # contaba como regresión todo lo que ya fallaba en main (16-oct, conversations#1935): ahora las instala en el worktree base.
  local deps=0
  echo "$CHANGED" | grep -qE "^$app/(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock)$" && deps=1
  # Linea base bajo demanda en el commit $MB (reusando node_modules por symlink).
  local bw="$wd/base"
  : > "$wd/base_fail.txt"; : > "$wd/crashed.txt"
  if git worktree add -q --detach "$bw" "$MB" 2>/dev/null && [ -d "$bw/$app" ]; then
    if [ $deps = 1 ]; then
      echo "[afectados] $app: deps cambiaron: instalo las de la base para la línea base"
      if ! (cd "$bw/$app" && { [ -f pnpm-lock.yaml ] && CI=true pnpm install --frozen-lockfile --prefer-offline --silent >/dev/null 2>&1 \
                               || npm ci --silent >/dev/null 2>&1; }); then
        echo "[afectados] $app: no pude instalar las deps de la base — los fallos cuentan:"
        sed 's/^/  ROJO: /' "$wd/branch_fail.txt" | head -40; git worktree remove --force "$bw" 2>/dev/null; rm -rf "$wd"; return 1
      fi
    else
      ln -s "$(cd "$app/node_modules" && pwd)" "$bw/$app/node_modules" 2>/dev/null
    fi
    # Se corren en la base EXACTAMENTE los archivos de test que fallaron en la rama (también los que no cambió la tarea pero
    # importan código que sí cambió). Los que no existen en la base son nuevos: no se excusan, deben pasar.
    local tf grp=()
    mapfile -t FALLAN < <(python3 - "$out" "$(cd "$app" && pwd)" <<'PY2'
import sys, json, os
d = json.load(open(sys.argv[1])); raiz = sys.argv[2].rstrip("/") + "/"
for tr in d.get("testResults", []):
    if any(a.get("status") == "failed" for a in tr.get("assertionResults", [])) or tr.get("status") == "failed":
        n = tr.get("name") or ""
        print(n[len(raiz):] if n.startswith(raiz) else n)
PY2
)
    for tf in "${FALLAN[@]}"; do [ -f "$bw/$app/$tf" ] && grp+=("$tf"); done
    if [ ${#grp[@]} -gt 0 ]; then
      # Rápido: todos juntos; si la corrida revienta por un archivo roto, se aísla archivo por archivo.
      (cd "$bw/$app" && "${NONET[@]}" npx vitest run "${grp[@]}" --passWithNoTests --dangerouslyIgnoreUnhandledErrors --reporter=json --outputFile="$wd/b.json" >/dev/null 2>&1)
      if [ -s "$wd/b.json" ]; then
        fail_ids "$wd/b.json" >> "$wd/base_fail.txt"
      else
        for tf in "${grp[@]}"; do
          rm -f "$wd/b1.json"
          (cd "$bw/$app" && "${NONET[@]}" npx vitest run "$tf" --passWithNoTests --dangerouslyIgnoreUnhandledErrors --reporter=json --outputFile="$wd/b1.json" >/dev/null 2>&1)
          if [ -s "$wd/b1.json" ]; then fail_ids "$wd/b1.json" >> "$wd/base_fail.txt"
          else basename "$tf" >> "$wd/crashed.txt"; fi   # ese archivo no compila/no corre en la base: se excusa entero
        done
      fi
    fi
  fi
  git worktree remove --force "$bw" 2>/dev/null
  sort -u "$wd/base_fail.txt" -o "$wd/base_fail.txt"; sort -u "$wd/crashed.txt" -o "$wd/crashed.txt"
  # Regresiones = fallos de la rama que NO fallaban ni reventaban en la base.
  python3 - "$wd/branch_fail.txt" "$wd/base_fail.txt" "$wd/crashed.txt" "front-$DOM" "$(git rev-parse --abbrev-ref HEAD 2>/dev/null)" <<'PY'
import sys, subprocess, os
branch = [l.rstrip("\n") for l in open(sys.argv[1]) if l.strip()]
base = set(l.rstrip("\n") for l in open(sys.argv[2]) if l.strip())
crashed = set(l.strip() for l in open(sys.argv[3]) if l.strip())
reg, pre = [], 0
for b in branch:
    f = b.split("::", 1)[0]
    if b in base or f in crashed:
        pre += 1
    else:
        reg.append(b)
if reg:   # regresion_conocida.py (17-oct)
    r = subprocess.run(["python3", os.path.expanduser("~/pipeline/regresion_conocida.py"), sys.argv[4], sys.argv[5]],
                       input="\n".join(reg), capture_output=True, text=True)
    if r.returncode == 0:
        sys.stderr.write(r.stderr)
        quedan = [l for l in r.stdout.splitlines() if l.strip()]
        pre += len(reg) - len(quedan); reg = quedan
print(f"  -> {pre} fallaban ya en la base o son conocidas (no cuentan), {len(reg)} regresiones o tests nuevos en rojo")
for r in reg[:40]:
    print("  REGRESION:", r)
sys.exit(1 if reg else 0)
PY
  local prc=$?
  rm -rf "$wd"
  return $prc
}

# --- Backend Laravel ---
BACK=$(echo "$CHANGED" | grep '^back/' || true)
if [ "$ONLY" != "front" ] && [ -n "$BACK" ]; then
  # Modo fino: lo transversal también va por referencias; la suite completa la corre el cierre (GATES_SCOPE=full)
  if [ "${AFFECTED_MODE:-fine}" != "fine" ] && echo "$BACK" | grep -qE '^back/(app/(Modules/Shared|Providers|Http/Kernel|Console)|config|database/migrations|routes|bootstrap|composer\.(json|lock)|phpunit\.xml|tests/(TestCase|Pest)\.php)'; then
    TARGETS=("--full")
  else
    mapfile -t MODS < <(echo "$BACK" | sed -nE 's#^back/app/Modules/([^/]+)/.*#\1#p' | sort -u)
    mapfile -t TFILES < <(echo "$BACK" | grep -E '^back/tests/.*Test\.php$' | while read -r f; do [ -f "$f" ] && echo "${f#back/}"; done)
    TARGETS=()
    # Modo fino (por defecto): solo los tests que mencionan alguna clase cambiada. El modulo entero
    # (AFFECTED_MODE=module) es mucho mas lento; la suite completa del cierre cubre el resto.
    if [ "${AFFECTED_MODE:-fine}" = "fine" ]; then
      mapfile -t CLASSES < <(echo "$BACK" | grep -E '^back/app/.*\.php$' | xargs -r -n1 basename | sed 's/\.php$//' | sort -u)
      if [ ${#CLASSES[@]} -gt 0 ]; then
        PAT=$(printf '%s\n' "${CLASSES[@]}" | paste -sd'|')
        mapfile -t REFS < <(grep -rlwE "$PAT" back/tests --include='*Test.php' | sed 's#^back/##' | sort -u)
        [ ${#REFS[@]} -gt 0 ] && MODS=() && TARGETS+=("${REFS[@]}")
      fi
    fi
    for m in "${MODS[@]}"; do for k in Feature Unit; do [ -d "back/tests/$k/$m" ] && TARGETS+=("tests/$k/$m"); done; done
    # Pest aborta si un archivo llega dos veces (suelto y dentro de una carpeta ya listada)
    for f in "${TFILES[@]}"; do
      dup=0; for t in "${TARGETS[@]}"; do [[ "$f" == "$t" || "$f" == "$t"/* ]] && dup=1; done
      [ $dup -eq 0 ] && TARGETS+=("$f")
    done
    # Sin solapes: un archivo dentro de una carpeta que ya está en la lista hace que Pest lo cargue dos veces y aborte
    # ("Test case `Tests\TestCase` can not be used ... already uses"). Se quedan las carpetas y lo que no cubren.
    DEDUP=()
    for f in "${TARGETS[@]}"; do
      dentro=0
      for d in "${TARGETS[@]}"; do
        [ "$d" != "$f" ] && [[ "$d" != *.php ]] && [[ "$f" == "$d"/* ]] && { dentro=1; break; }
      done
      [ $dentro -eq 0 ] && [[ " ${DEDUP[*]} " != *" $f "* ]] && DEDUP+=("$f")
    done
    TARGETS=("${DEDUP[@]}")
    # Cambios en back/ fuera de modulos y sin tests mapeables: por seguridad, completa
    [ ${#TARGETS[@]} -eq 0 ] && TARGETS=("--full")
  fi
  if [ "$PRINT" = "--print" ]; then echo "backend: ${TARGETS[*]}"
  elif [ "${TARGETS[0]}" = "--full" ]; then echo "[afectados] cambio transversal: suite backend completa"; back_tests || RC=1
  else echo "[afectados] backend: ${TARGETS[*]}"; back_tests "${TARGETS[@]}" || RC=1; fi
fi

# --- Frontend vitest ---
if [ "$ONLY" != "back" ]; then
  for app in $(echo "$CHANGED" | sed -nE 's#^(front/[^/]+)/.*#\1#p' | sort -u); do
    [ -f "$app/package.json" ] || continue
    mapfile -t FF < <(echo "$CHANGED" | grep "^$app/" | grep -E '\.(t|j)sx?$' | while read -r f; do [ -f "$f" ] && echo "${f#"$app"/}"; done)
    [ ${#FF[@]} -eq 0 ] && continue
    if [ "$PRINT" = "--print" ]; then echo "$app: vitest related ${FF[*]}"; continue; fi
    echo "[afectados] $app: vitest related (${#FF[@]} archivos)"
    front_regression "$app" "${FF[@]}" || RC=1
  done
fi
exit $RC
