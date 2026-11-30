#!/usr/bin/env bash
# Tests de Funnelchat20/nova (monorepo) para gates.sh. Uso: nova.sh <worktree> <base> <affected|full>
#   nova/backend   -> pytest (affected: tests/test_<modulo>*.py de los modulos tocados + tests cambiados)
#   nova-mcp-tool  -> pytest con el venv del backend + deps del MCP (como su Dockerfile); 220 tests, ~2 s
#   nova/frontend  -> npm run typecheck && npm run build (sin tests unitarios en el repo)
#   monorepo       -> además, si cambia nova/backend, la lista fija de tests del CI de PR (nova-tests-redes-sociales.yml)
#   nova.sh --lista-ci <workflow.yml>: imprime esa lista (un archivo por línea; sale 1 si no la encuentra)
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"; [ -f "$HOME/.fc_secrets" ] && . "$HOME/.fc_secrets"
# 17-nov (plan v3 §4.4, objeción C8): los archivos de test del paso «pytest» del workflow del CI de PR de nova en el monorepo
# (`uv run --frozen --extra dev pytest -q <lista>`, working-directory apps/nova/nova/backend). Con PyYAML; sin él, a mano.
lista_ci() {
  python3 - "$1" <<'LISTA'
import re, shlex, sys
try:
    txt = open(sys.argv[1], encoding="utf-8").read()
except Exception:
    sys.exit(1)
run = None
try:
    import yaml
    d = yaml.safe_load(txt) or {}
    pasos = [p for j in (d.get("jobs") or {}).values() if isinstance(j, dict) for p in (j.get("steps") or []) if isinstance(p, dict)]
    run = next((p.get("run") for p in pasos if p.get("name") == "pytest" and "pytest" in str(p.get("run") or "")), None)
except ImportError:
    m = re.search(r"^([ \t]*)- name:[ \t]*pytest[ \t]*\n[ \t]*run:[ \t]*[>|]-?[ \t]*\n((?:\1[ \t]+\S.*\n?)+)", txt, re.M)
    run = " ".join(l.strip() for l in m.group(2).splitlines()) if m else None
except Exception:
    sys.exit(1)
if not run:
    sys.exit(1)
tok = shlex.split(str(run).replace("\\\n", " "))
if "pytest" not in tok:
    sys.exit(1)
arch = [t for t in tok[tok.index("pytest") + 1:] if not t.startswith("-") and t.endswith(".py")]
if not arch:
    sys.exit(1)
print("\n".join(arch))
LISTA
}
if [ "${1:-}" = "--lista-ci" ]; then lista_ci "${2:-}"; exit $?; fi
WT="$1"; BASE="$2"; SCOPE="${3:-affected}"; RC=0
cd "$WT" || exit 2
# 17-nov (plan v3 §4.4): en el monorepo los gates corren desde apps/nova y el worktree de la base es el monorepo entero: sus
# rutas van con este prefijo («apps/nova/»; vacío en el repo viejo)
P=$(git rev-parse --show-prefix 2>/dev/null)
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || echo "$BASE")
CHANGED=$({ git diff --name-only "$MB"; git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)
BE="nova/backend"
# 12-nov (B93): presupuesto del prompt de Nova, con la misma medición que merge-auto pero antes del PR. Sin esto el programador
# se enteraba con el PR ya abierto y frenado (42 PRs en «humano»). Apagar: touch ~/pipeline/state/prompt-nova-gate-off
if echo "$CHANGED" | grep -qE "^$BE/(app/agent/system_prompt\.py|app/agent/prompt/|app/lib/hechos_del_producto\.py|tests/test_prompt_por_dominio\.py)"; then
  echo "[nova] presupuesto del prompt (misma medición que merge-auto)"
  python3 "$HOME/pipeline/prompt-nova-neto.py" "$PWD" "$MB" || RC=1
fi
# 21-oct (auditoría de Horacio, mejora 10): los worktrees de base en /tmp (pytest y typecheck vs base) se borran aunque a la
# corrida la corten (timeout de gates): si no, quedan registrados como prunable en ~/repos/nova.
trap 'git worktree remove --force "/tmp/nova-base-$$" 2>/dev/null; git worktree remove --force "/tmp/nova-fe-base-$$" 2>/dev/null; git worktree prune 2>/dev/null; rm -f /tmp/nova-ts-$$.*' EXIT
trap 'exit 143' TERM INT HUP
# pytest_vs_base <dir> <args...>: corre pytest; si falla, vuelve a correr en el commit base SOLO los tests que fallaron y no
# cuenta los que ya fallaban ahí (misma idea que la línea base del back y del front). 14-oct: test_toolsets fallaba en main y
# trabó la tarea de Nova de "crear campos" tres rondas.
pytest_vs_base() {   # pytest_vs_base <dir> <PYTHONPATH relativo o ""> <args...>
  local d="$1" pp="$2"; shift 2
  local out="/tmp/nova-py-$$.log" py="$PWD/$BE/.venv/bin/python"
  (cd "$d" && PYTHONPATH="$pp" timeout 900 "$py" -m pytest -q -p no:cacheprovider -rfE "$@") > "$out" 2>&1; local rc=$?
  tail -40 "$out"
  [ $rc -eq 0 ] && { rm -f "$out"; return 0; }
  mapfile -t FALLAN < <(grep -oE "^(FAILED|ERROR) [^ ]+" "$out" | awk '{print $2}' | sort -u)
  [ ${#FALLAN[@]} -gt 0 ] || return $rc
  local bw="/tmp/nova-base-$$"
  if git worktree add -q --detach "$bw" "$MB" 2>/dev/null; then
    [ -f "$d/.env" ] && cp "$d/.env" "$bw/$P$d/.env"
    (cd "$bw/$P$d" && PYTHONPATH="$pp" timeout 900 "$py" -m pytest -q -p no:cacheprovider -rfE "${FALLAN[@]}") > "$out.base" 2>&1
    mapfile -t BASEF < <(grep -oE "^(FAILED|ERROR) [^ ]+" "$out.base" | awk '{print $2}' | sort -u)
    git worktree remove --force "$bw" 2>/dev/null
  else
    BASEF=()
  fi
  local reg; reg=$(comm -23 <(printf '%s\n' "${FALLAN[@]}" | sort -u) <(printf '%s\n' "${BASEF[@]}" | sort -u) | grep -v '^$')
  rm -f "$out" "$out.base"
  if [ -z "$reg" ]; then echo "[nova] ${#FALLAN[@]} fallo(s) que ya fallaban en la base (no cuentan): ${FALLAN[*]}"; return 0; fi
  echo "[nova] regresiones o tests nuevos en rojo:"; echo "$reg" | sed 's/^/  REGRESION: /'; return 1
}
be_ready() { [ -f "$BE/.env" ] || cp "$BE/.env.example" "$BE/.env"; (cd "$BE" && uv sync -q --all-extras --dev >/dev/null 2>&1); }

if [ "$SCOPE" = "full" ] || echo "$CHANGED" | grep -q "^$BE/"; then
  be_ready
  if [ "$SCOPE" = "full" ] || echo "$CHANGED" | grep -qE "^$BE/(pyproject.toml|uv.lock|tests/conftest.py|app/(config|main|deps)\.py)"; then
    echo "[nova] backend: suite completa"; pytest_vs_base "$BE" "" --ignore-glob=*_live.py || RC=1
  else
    mapfile -t T < <(
      { echo "$CHANGED" | grep -E "^$BE/tests/.*test_.*\.py$" | sed "s#^$BE/##";
        for stem in $(echo "$CHANGED" | grep -E "^$BE/app/.*\.py$" | xargs -r -n1 basename | sed 's/\.py$//' | grep -v '^__init__$'); do
          ls "$BE"/tests/test_"$stem"*.py "$BE"/tests/test_*_"$stem"*.py 2>/dev/null | sed "s#^$BE/##"
        done; } | sort -u | while read -r f; do [ -f "$BE/$f" ] && echo "$f"; done)
    if [ ${#T[@]} -gt 0 ]; then echo "[nova] backend afectados: ${T[*]}"; pytest_vs_base "$BE" "" --ignore-glob=*_live.py "${T[@]}" || RC=1
    else echo "[nova] backend: ningún test mapeado a los archivos tocados; corro los tests de tools (registro compartido)"
         pytest_vs_base "$BE" "" --ignore-glob=*_live.py -k "tool or registry" --maxfail=20 || RC=1; fi
  fi
fi
# 17-nov (plan v3 §4.4, objeción C8): en el monorepo, si cambia nova/backend, además la lista fija de tests del CI de PR
# (nova-tests-redes-sociales.yml), como la corre el CI: `uv run --frozen --extra dev pytest -q <lista>` desde nova/backend y con
# ANTHROPIC_API_KEY falsa (sin red ni claves reales). Si no se puede leer la lista: FAIL. En el repo viejo (sin prefijo) no corre.
if [ -n "$P" ] && echo "$CHANGED" | grep -q "^$BE/"; then
  YML="$(git rev-parse --show-toplevel)/.github/workflows/nova-tests-redes-sociales.yml"
  mapfile -t CI < <(lista_ci "$YML" 2>/dev/null)
  if [ ${#CI[@]} -eq 0 ]; then
    echo "[nova] FAIL: no pude leer la lista de tests del CI de PR ($YML, paso «pytest»)"; RC=1
  else
    echo "[nova] CI de PR (nova-tests-redes-sociales.yml): ${#CI[@]} archivos"
    if ! (cd "$BE" && ANTHROPIC_API_KEY=test-dummy timeout 900 uv run --frozen --extra dev pytest -q "${CI[@]}") > "/tmp/nova-ci-$$.log" 2>&1; then
      tail -40 "/tmp/nova-ci-$$.log"; echo "[nova] CI de PR: hay tests en rojo (el check «nova · Tests redes sociales» también fallaría)"; RC=1
    fi
    rm -f "/tmp/nova-ci-$$.log"
  fi
fi
if [ "$SCOPE" = "full" ] || echo "$CHANGED" | grep -qE "^(nova-mcp-tool/|$BE/app/)"; then
  be_ready
  py="$PWD/$BE/.venv/bin/python"
  "$py" -c "import mcp" 2>/dev/null || (cd nova-mcp-tool && "$py" -c "import tomllib;print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" | uv pip install -q --python "$py" -r -)
  echo "[nova] MCP tests"; pytest_vs_base nova-mcp-tool "../$BE" || RC=1
fi
# 21-oct (auditoría de Horacio, mejora 7): t_c004f4ac (sync-accounts-908) se gastó 3 rondas y 6 corridas full por
# «TS2307 Cannot find module 'qrcode.react'»: el node_modules era viejo (solo se instalaba si faltaba) y el front ni se había
# tocado. Ahora: (1) el front se compila solo si la rama cambió nova/frontend, también en full (un cambio del backend no puede
# romper el typecheck del front); (2) se reinstala si el lockfile es más nuevo que la instalación (como qa/qa-record.sh);
# (3) los errores de typecheck que ya están en la base no cuentan (misma idea que pytest_vs_base).
fe_deps() {   # fe_deps <dir del front>: instala si falta node_modules o si package(-lock).json es más nuevo que la instalación
  local d="$1"
  if [ ! -d "$d/node_modules" ] || [ "$d/package-lock.json" -nt "$d/node_modules/.package-lock.json" ] \
     || [ "$d/package.json" -nt "$d/node_modules/.package-lock.json" ]; then
    echo "[nova] $d: instalo dependencias (faltan o el lockfile es más nuevo que node_modules)"
    (cd "$d" && { npm ci --silent >/dev/null 2>&1 || npm install --silent >/dev/null 2>&1; })
  fi
}
ts_errores() { grep -oE "^[^(: ]+\([0-9]+,[0-9]+\): error TS[0-9]+: .*" | sed -E 's/\([0-9]+,[0-9]+\)//' | sort -u; }   # sin línea:col (se corren)
if echo "$CHANGED" | grep -q "^nova/frontend/"; then
  echo "[nova] frontend: typecheck + build"
  FE=nova/frontend; fe_deps "$FE"
  if ! (cd "$FE" && npm run -s typecheck) > "/tmp/nova-ts-$$.log" 2>&1; then
    tail -40 "/tmp/nova-ts-$$.log"
    ts_errores < "/tmp/nova-ts-$$.log" > "/tmp/nova-ts-$$.rama"
    bw="/tmp/nova-fe-base-$$"; : > "/tmp/nova-ts-$$.base"
    if [ -s "/tmp/nova-ts-$$.rama" ] && git worktree add -q --detach "$bw" "$MB" 2>/dev/null && [ -d "$bw/$P$FE" ]; then
      # deps iguales que la rama: se reusa node_modules; si la rama las cambió, la base instala las suyas
      if echo "$CHANGED" | grep -qE "^$FE/package(-lock)?\.json$"; then fe_deps "$bw/$P$FE"; else ln -s "$PWD/$FE/node_modules" "$bw/$P$FE/node_modules"; fi
      (cd "$bw/$P$FE" && npm run -s typecheck) 2>&1 | ts_errores > "/tmp/nova-ts-$$.base"
    fi
    git worktree remove --force "$bw" 2>/dev/null; git worktree prune 2>/dev/null
    NUEVOS=$(comm -23 "/tmp/nova-ts-$$.rama" "/tmp/nova-ts-$$.base")
    if [ -s "/tmp/nova-ts-$$.rama" ] && [ -z "$NUEVOS" ]; then
      echo "[nova] frontend: $(grep -c . "/tmp/nova-ts-$$.rama") error(es) de typecheck que ya estaban en la base (no cuentan)"
    else
      echo "[nova] frontend: errores de typecheck nuevos o sin línea base:"; echo "${NUEVOS:-(sin errores TS reconocibles: cuenta la salida tal cual)}" | head -40 | sed 's/^/  /'
      RC=1
    fi
    rm -f /tmp/nova-ts-$$.*
  fi
  (cd "$FE" && npm run -s build >/dev/null) || { echo "[nova] frontend: el build falló"; RC=1; }
elif [ "$SCOPE" = "full" ]; then
  echo "[nova] frontend: no lo cambió la rama; no corro typecheck ni build"
fi
exit $RC
