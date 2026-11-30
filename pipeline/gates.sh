#!/usr/bin/env bash
# Gates deterministas del pipeline (sin LLM). Uso: gates.sh [repo] [rama-base]
# Solo juzga lo que cambio respecto a la base: no falla por deuda previa del repo.
# GATES_TEST_CMD="fcdev test conversations" reemplaza la deteccion de tests por stack.
# Sale 0 solo si pasan todos. Imprime un resumen por gate para pegarlo en la tarjeta.
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
# 17-nov (plan v3 §4.4; v2 objeción 8): husky no reinstala hooks ni corre los suyos desde los gates (en el monorepo el hook
# que vale es pre-push-mono.sh, con core.hooksPath absoluto)
export HUSKY=0
[ -f "$HOME/.fc_secrets" ] && . "$HOME/.fc_secrets"
REPO="${1:-.}"; BASE="${2:-main}"
cd "$REPO" || { echo "no existe $REPO"; exit 2; }

declare -a RESULTS=(); FAIL=0
# 21-oct (auditoría de Horacio, mejora 11): cuánto tarda cada gate. Antes se reconstruía desde los comentarios de la
# tarjeta; ahora queda en state/gates-tiempos.jsonl (una línea por corrida) y trazas.py --resumen lo agrega.
declare -a TIEMPOS=(); T0=$(date +%s)
# 14-nov (fun-api, «completo para el issue»): un gate puede decir qué NO pudo comprobar con líneas `[no-verificado] <texto>`
# (tests saltados, lint que no corrió). Como la salida de un gate que PASA no se imprime, se perdían justo cuando hacen
# falta: se juntan aquí y salen dentro del RESUMEN, que es lo que el runner copia a la tarjeta. Hoy solo las imprime
# repo-tests/fun-api.sh.
declare -a NOVERIF=()
run() { # run <nombre> <comando...>
  local name="$1"; shift
  local t1; t1=$(date +%s)
  local out; out="$("$@" 2>&1)"; local rc=$?
  local nvl; while IFS= read -r nvl; do [ -n "$nvl" ] && NOVERIF+=("$nvl"); done < <(echo "$out" | grep -a '^\[no-verificado\] ' | head -12)
  TIEMPOS+=("$(( $(date +%s) - t1 ))"$'\t'"$rc"$'\t'"$name")
  if [ $rc -eq 0 ]; then RESULTS+=("PASS  $name")
  else RESULTS+=("FAIL  $name (exit $rc)"); FAIL=1
       # 22-oct: tail -60 escondía el resumen de afectados, las REGRESION y el primer error (t_67e799d1): primero lo que diagnostica
       echo "----- $name -----"
       echo "$out" | grep -aE "^\[afectados\]|REGRESION:|SQLSTATE|QueryException|Base table|Unknown column|Error: |Exception: " | head -40
       echo "··· últimas líneas ···"; echo "$out" | tail -40; fi
}
has() { command -v "$1" >/dev/null 2>&1; }

HAS_BASE=0; git rev-parse --verify -q "$BASE" >/dev/null && HAS_BASE=1
MB=""; [ $HAS_BASE -eq 1 ] && MB=$(git merge-base "$BASE" HEAD)
MB0="$MB"
# 17-oct (t_87297c60): si la rama ya trajo un main más nuevo que BASE (el programador mergeó origin/main), la base real es ese
# merge-base. Si no, todo lo que entró a main desde BASE cuenta como cambio de la rama (tests de front ajenos «en rojo»).
# 3-nov (B81): la suite completa también usa la base avanzada (MB). Con MB0, una rama de un PR viejo que ya mergeó main se
# comparaba contra la línea base de la base vieja del PR (incompleta y días atrás): 22 regresiones falsas en t_f5fd32d3. Si
# MB no tiene línea base exacta, suite-regression usa la más nueva que la rama contiene.
if [ -n "$MB" ]; then
  for R in $(git symbolic-ref -q --short refs/remotes/origin/HEAD) origin/main origin/production; do
    git rev-parse -q --verify "$R" >/dev/null || continue
    MB2=$(git merge-base "$R" HEAD 2>/dev/null) || break
    if [ "$MB2" != "$MB" ] && git merge-base --is-ancestor "$MB" "$MB2"; then
      echo "[gates] la rama ya incluye $R hasta ${MB2:0:9}: comparo contra esa base (no contra ${MB:0:9})"; MB="$MB2"
    fi
    break
  done
fi
# Archivos cambiados (commits nuevos + sin commit + nuevos sin trackear)
changed() {
  { [ -n "$MB" ] && git diff --name-only "$MB"; git diff --name-only HEAD; git ls-files --others --exclude-standard; } 2>/dev/null | sort -u
}
CHANGED="$(changed)"
# 21-oct (auditoría de Horacio, mejora 9): caché de gates por HEAD. Los linters, escáneres y el front afectado solo
# dependen de (HEAD, base, árbol limpio): si en esta misma ronda los gates afectados ya pasaron con ese sha, la corrida
# full del cierre no los repite (1-4 min por cierre) y corre solo la suite. Árbol con cambios sin commit = sin caché.
HEAD_SHA=$(git rev-parse -q --verify HEAD 2>/dev/null || true)
LIMPIO=0; [ -n "$HEAD_SHA" ] && [ -z "$(git --no-optional-locks status --porcelain 2>/dev/null | head -1)" ] && LIMPIO=1   # sin tomar index.lock
GOK_DIR="$HOME/pipeline/state/gates-ok"
GOK=""; [ $LIMPIO -eq 1 ] && [ -n "$MB" ] && GOK="$GOK_DIR/$(git config --get remote.origin.url 2>/dev/null | sed -E 's#.*/([^/]+)$#\1#; s#\.git$##')-$HEAD_SHA-${MB:0:12}.ok"
CACHE_OK=0
if [ "${GATES_SCOPE:-affected}" = "full" ] && [ -n "$GOK" ] && [ -n "$(find "$GOK" -mmin -"${GATES_CACHE_MIN:-720}" 2>/dev/null)" ]; then
  CACHE_OK=1; echo "[gates] los gates afectados ya pasaron con ${HEAD_SHA:0:9} (vs ${MB:0:9}): no repito linters, escáneres ni front afectado"
fi

# Tests / lint. GATES_SCOPE=affected (por defecto, loop del coder) | full (revisor, una vez al cerrar)
SCOPE="${GATES_SCOPE:-affected}"
eval "$(python3 "$HOME/pipeline/slot.py" env "$PWD")"
DOM="$FC_DOM"
# Nombre real del repo (sirve tambien dentro de worktrees): Funnelchat20/nova -> nova
REPO_NAME=$(git config --get remote.origin.url 2>/dev/null | sed -E 's#.*/([^/]+)$#\1#; s#\.git$##')
# 17-nov (plan v3 §4.4): en el monorepo el «repo» es la regla de la app (la carpeta desde la que se corre: apps/nova -> nova,
# apps/whalinks -> wha-link), así HOOK es repo-tests/<regla>.sh. Solo desde la carpeta de la app (su destino): desde la raíz
# del worktree u otra carpeta los hooks no encuentran nada (nova/backend, back/python) y pasarían en vacío: falla.
if [ "$REPO_NAME" = "Funnelchat" ]; then
  REPO_NAME=$(python3 "$HOME/.hermes/scripts/apps_mono.py" regla-de-dir "$PWD" 2>/dev/null)
  if [ -z "$REPO_NAME" ] || [ "$(git rev-parse --show-prefix 2>/dev/null)" != "$(python3 "$HOME/.hermes/scripts/apps_mono.py" destino "$REPO_NAME" 2>/dev/null)/" ]; then
    RESULTS+=("FAIL  gates: en el monorepo se corren desde la carpeta de una app"); FAIL=1; REPO_NAME=""
  fi
fi
HOOK="$HOME/pipeline/repo-tests/${REPO_NAME:-none}.sh"
IS_FCDEV=0
[ -f back/phpunit.xml ] && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx "$FC_CONTAINER" && IS_FCDEV=1
# 17-nov (plan v3 §4.4, objeción C4): una app Laravel del monorepo sin su contenedor fcdev no tiene con qué correr la suite
# (el chequeo de abajo mira ~/Funnelchat/<dominio>, que en el monorepo no aplica): falla, nunca pasa en silencio.
if [ -f back/phpunit.xml ] && [ $IS_FCDEV -eq 0 ] && python3 "$HOME/.hermes/scripts/apps_mono.py" en-mono "$PWD" >/dev/null 2>&1; then
  RESULTS+=("FAIL  tests: Laravel del monorepo sin contenedor fcdev"); FAIL=1
  echo "----- tests -----"; echo "Laravel del monorepo ($PWD) sin el contenedor fcdev ${FC_CONTAINER:-?}: la suite no puede correr"
# Repo Laravel de fcdev pero sin acceso a su contenedor: los tests NO pueden correr. Fallar, nunca pasar en silencio.
elif [ -f back/phpunit.xml ] && [ $IS_FCDEV -eq 0 ] && [ -d "$HOME/Funnelchat/$DOM" ] && [ -z "${GATES_TEST_CMD:-}" ]; then
  why=$(docker ps 2>&1 >/dev/null | head -1); why=${why:-"el contenedor $FC_CONTAINER no está corriendo"}
  RESULTS+=("FAIL  tests: no se pudieron correr ($why)"); FAIL=1
  echo "----- tests -----"; echo "No hay acceso al contenedor $FC_CONTAINER: $why"
fi
if [ -n "${GATES_TEST_CMD:-}" ]; then
  run "tests ($GATES_TEST_CMD)" bash -c "$GATES_TEST_CMD"
elif [ -x "$HOOK" ]; then
  run "tests $REPO_NAME ($SCOPE)" "$HOOK" . "${MB:-$BASE}" "$SCOPE"
elif [ $IS_FCDEV -eq 1 ] && [ "$SCOPE" = "affected" ]; then
  run "tests afectados (fcdev $DOM)" "$HOME/pipeline/affected-tests.sh" . "${MB:-$BASE}"
elif [ $IS_FCDEV -eq 1 ]; then
  # 21-oct (auditoría de Horacio, mejora 2): el 27% de los cierres de fcdev (35% en conversations) no tocaba back/ y igual
  # corría la suite backend entera (20-48 min). Si todo lo cambiado es front/, docs, openspec, .github o .md, no hay PHP que
  # pueda romperse: se salta. Si además cambiaron tests de back/tests/**, se corren esos (vs línea base), no la suite.
  # Cualquier otro archivo (back/ fuera de tests, composer, rutas, docker, raíz) mantiene la suite completa.
  # 21-oct (revisión g4): de back/tests/ solo cuentan los *Test.php. TestCase.php, Pest.php, helpers, traits o fixtures los usa
  # toda la suite y con «back/tests/» entero se saltaba la suite sin correr nada: un TestCase roto entraba a main y su línea base.
  NO_FRONT=$(echo "$CHANGED" | grep -vE '^(front/|docs/|openspec/|\.github/)|^back/tests/.*Test\.php$|\.md$' | grep . || true)
  if [ -n "$MB" ] && [ -n "$CHANGED" ] && [ -z "$NO_FRONT" ]; then
    RESULTS+=("SKIP  suite backend (el cambio no toca back/)")
    if echo "$CHANGED" | grep -qE '^back/tests/.*Test\.php$'; then
      run "tests backend cambiados (vs base)" env AFFECTED_ONLY=back "$HOME/pipeline/affected-tests.sh" . "${MB:-$BASE}"
    fi
  else
    run "suite backend completa: sin regresiones vs base" "$HOME/pipeline/suite-regression.sh" . "${MB:-${MB0:-$BASE}}"
  fi
  # Front en el cierre: los tests afectados comparados con la base (solo regresiones). La suite entera
  # del front sin linea base siempre salia roja por deuda previa del repo, no por el cambio.
  if echo "$CHANGED" | grep -qE '^front/[^/]+/.*\.(t|j)sx?$'; then
    if [ $CACHE_OK -eq 1 ] && grep -q "^PASS  tests afectados" "$GOK" 2>/dev/null; then
      RESULTS+=("PASS  front afectado (vs base) [caché: ya pasó con ${HEAD_SHA:0:9} en los gates afectados]")
    else
      run "front afectado (vs base)" env AFFECTED_ONLY=front "$HOME/pipeline/affected-tests.sh" . "${MB:-$BASE}"
    fi
  fi
else
  if [ -f package.json ]; then
    [ -d node_modules ] || npm ci --silent >/dev/null 2>&1 || npm install --silent >/dev/null 2>&1
    jq -e '.scripts.lint' package.json >/dev/null && run "npm lint" npm run -s lint
    jq -e '.scripts.test' package.json >/dev/null && run "npm test" npm test --silent
    jq -e '.scripts.build' package.json >/dev/null && run "npm build" npm run -s build
  fi
  if [ -f pyproject.toml ] || [ -f requirements.txt ] || [ -f setup.py ]; then
    if [ -d tests ] || ls test_*.py >/dev/null 2>&1; then
      if [ -x .venv/bin/pytest ]; then run "pytest" .venv/bin/pytest -q; elif has pytest; then run "pytest" pytest -q; fi
    fi
  fi
  [ -f Cargo.toml ] && run "cargo test" cargo test --quiet
  [ -f go.mod ] && run "go test" go test ./...
fi
N_TESTS=${#RESULTS[@]}   # lo que sigue (linters, escáneres) es lo que guarda y reusa la caché por HEAD
if [ $CACHE_OK -eq 1 ]; then
  while IFS= read -r l; do RESULTS+=("$l [caché: ya pasó con ${HEAD_SHA:0:9}]"); done < <(sed -n '/^# linters/,$p' "$GOK" | grep -E '^(PASS|WARN|SKIP)  ')
else
PY=$(echo "$CHANGED" | grep -E '\.py$' | while read -r f; do [ -f "$f" ] && echo "$f"; done)
[ -n "$PY" ] && run "ruff (nuevos vs base)" "$HOME/pipeline/ruff-new.sh" "${MB:-$BASE}" $PY
[ -n "$PY" ] && run "bandit (cambiados)" bandit -q -lll $PY
SH=$(echo "$CHANGED" | grep -E '\.sh$' | while read -r f; do [ -f "$f" ] && echo "$f"; done)
[ -n "$SH" ] && run "shellcheck (cambiados)" shellcheck -S warning $SH

# Seguridad: solo lo nuevo
if [ -n "$MB" ]; then
  run "semgrep (nuevos vs base)" semgrep scan --config p/default --error --quiet --metrics=off --baseline-commit "$MB"
  run "gitleaks (commits nuevos)" gitleaks git --no-banner --log-opts="$MB..HEAD" .
else
  run "semgrep" semgrep scan --config p/default --error --quiet --metrics=off
fi
leak_diff() { { git diff HEAD; git ls-files --others --exclude-standard -z | xargs -0 -r cat; } | gitleaks stdin --no-banner; }
run "gitleaks (sin commit)" leak_diff
if echo "$CHANGED" | grep -qE '(package(-lock)?\.json|pnpm-lock\.yaml|yarn\.lock|composer\.(json|lock)|requirements.*\.txt|pyproject\.toml|uv\.lock|poetry\.lock|go\.(mod|sum)|Cargo\.(toml|lock)|Dockerfile)$'; then
  if [ -n "${MB:-}" ]; then
    # 17-oct: solo cuentan las vulnerabilidades NUEVAS respecto de la base (antes, versionar un lockfile fallaba por todo lo que ya había)
    dout="$(python3 "$HOME/pipeline/deps-nuevas.py" "$MB" 2>&1)"; drc=$?
    case $drc in
      0) RESULTS+=("PASS  osv-scanner/trivy (sin vulnerabilidades nuevas vs base)") ;;
      2) RESULTS+=("WARN  osv-scanner/trivy: $(echo "$dout" | tail -1)") ;;
      *) RESULTS+=("FAIL  osv-scanner/trivy (vulnerabilidades nuevas vs base)"); FAIL=1
         echo "----- osv-scanner/trivy (nuevas vs base) -----"; echo "$dout" | tail -60 ;;
    esac
  else
    osv() { osv-scanner scan -r . ; local rc=$?; [ $rc -eq 128 ] && return 0; return $rc; } # 128 = sin lockfiles
    run "osv-scanner (cambiaron deps)" osv
    run "trivy (cambiaron deps)" trivy fs -q --scanners vuln --exit-code 1 --severity HIGH,CRITICAL .
  fi
else
  RESULTS+=("SKIP  osv-scanner/trivy (no cambiaron dependencias)")
fi
fi   # fin de linters/escáneres (sin caché)

# Caché por HEAD (mejora 9): solo la escribe una corrida affected que pasó entera con el árbol limpio
if [ "$SCOPE" = "affected" ] && [ $FAIL -eq 0 ] && [ -n "$GOK" ] && [ -z "${GATES_TEST_CMD:-}" ]; then
  mkdir -p "$GOK_DIR"; find "$GOK_DIR" -name '*.ok' -mmin +2880 -delete 2>/dev/null
  { printf '%s\n' "${RESULTS[@]:0:$N_TESTS}"; echo "# linters"; printf '%s\n' "${RESULTS[@]:$N_TESTS}"; } > "$GOK.tmp" && mv "$GOK.tmp" "$GOK"
fi
# Tiempos (mejora 11): una línea JSON por corrida, para medir sin reconstruir desde los comentarios
python3 - "$HOME/pipeline/state/gates-tiempos.jsonl" "${REPO_NAME:-?}" "${DOM:-?}" "$SCOPE" "${HEAD_SHA:-}" "$(( $(date +%s) - T0 ))" "$FAIL" "$CACHE_OK" "${TIEMPOS[@]}" <<'PYT' 2>/dev/null || true
import json, sys, time
f, repo, dom, scope, sha, seg, rc, cache, *ts = sys.argv[1:]
g = []
for t in ts:
    s, r, n = (t.split("\t", 2) + ["", ""])[:3]
    g.append({"gate": n, "seg": int(s or 0), "rc": int(r or 0)})
with open(f, "a") as fh:
    fh.write(json.dumps({"ts": int(time.time()), "repo": repo, "dom": dom, "scope": scope, "sha": sha[:12], "seg": int(seg),
                         "rc": int(rc), "cache": cache == "1", "gates": g}, ensure_ascii=False) + "\n")
PYT

echo; echo "===== RESUMEN GATES ($(basename "$PWD")) ====="
printf '%s\n' "${RESULTS[@]}"
[ ${#NOVERIF[@]} -gt 0 ] && printf '%s\n' "${NOVERIF[@]}" | awk '!v[$0]++'
[ $FAIL -eq 0 ] && echo "GATES OK" || echo "GATES FALLARON"
exit $FAIL
