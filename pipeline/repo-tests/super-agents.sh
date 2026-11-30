#!/usr/bin/env bash
# Tests de Funnelchat20/super-agents para gates.sh. Uso: super-agents.sh <worktree> <base> <affected|full>
#   back (Python, uv): pytest tests/unit -m "not integration and not e2e" (como el CI). affected = tests cambiados + tests
#   que mencionan los modulos tocados. Solo cuentan REGRESIONES: la misma seleccion se corre en el merge-base (cacheada por
#   sha + seleccion). Además, como el CI de PR (super-agents-test.yml): ruff de los .py cambiados (todo hallazgo, bloqueante),
#   audit_doc_rot bloqueante y los otros dos audits informativos.
#   front/<app> (pnpm): eslint --max-warnings 0 de los .ts/.tsx cambiados + typecheck + build de las apps tocadas.
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
WT="$(cd "$1" && pwd)" || exit 2; BASE="$2"; SCOPE="${3:-affected}"; RC=0
cd "$WT" || exit 2
# 17-nov (plan v3 §4.4): en el monorepo se corre desde apps/super-agents y el worktree de la base es el monorepo entero: sus
# rutas llevan este prefijo («apps/super-agents/»; vacío en el repo viejo)
P=$(git rev-parse --show-prefix 2>/dev/null)
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || git rev-parse "$BASE")
CHANGED=$({ git diff --name-only "$MB"; git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)
CACHE="$HOME/pipeline/baselines"; mkdir -p "$CACHE"

junit_tsv() { python3 - "$1" <<'PY'
import sys, xml.etree.ElementTree as ET
try:
    root = ET.parse(sys.argv[1]).getroot()
except Exception:
    sys.exit(0)
for tc in root.iter("testcase"):
    if tc.find("skipped") is not None:
        continue
    bad = tc.find("failure") is not None or tc.find("error") is not None
    print(f'{"FAIL" if bad else "PASS"}\t{tc.get("classname")}::{tc.get("name")}')
PY
}

# 26-oct: el 22-oct super-agents movió el backend de back/ a back/python/ (74908f7c0). Este script seguía entrando a back/, sin
# pyproject.toml: «uv sync falló» en toda tarea de backend desde entonces (super-agents#426, #431 y dos de roadmap, 3 rondas cada
# una contra un error que no era del código). El directorio se detecta en la rama y, aparte, en la base.
BD=back; [ -f back/python/pyproject.toml ] && BD=back/python
if echo "$CHANGED" | grep -q "^$BD/"; then
  cd "$BD"
  [ -f .env ] || { [ -f .env.example ] && cp .env.example .env; }
  # 21-oct: mismas variables que el CI de GitHub (test.yml). El .env.example trae DATABASE_URL=...@HOST y los tests de
  # MessageReceivedJob caían por el guard de red (15 rojos fijos que en CI pasan).
  export ENV=test SENTRY_DSN= DATABASE_URL=mysql+pymysql://root:test@localhost:3306/test OPENAI_API_KEY=sk-test-dummy
  uv sync -q --all-extras --dev >/dev/null 2>&1 || { echo "[super-agents] uv sync falló"; exit 1; }
  BCH=$(echo "$CHANGED" | sed -n "s#^$BD/##p")
  TARGETS=()
  if [ "$SCOPE" = "full" ] || echo "$BCH" | grep -qE '^(pyproject\.toml|uv\.lock|pytest\.ini|tests/(unit/)?conftest\.py)$'; then
    TARGETS=(tests/unit)
  else
    mapfile -t TF < <(echo "$BCH" | grep -E '^tests/unit/.*test_.*\.py$' | while read -r f; do [ -f "$f" ] && echo "$f"; done)
    mapfile -t STEMS < <(echo "$BCH" | grep -E '^app/.*\.py$' | xargs -r -n1 basename | sed 's/\.py$//' | grep -vE '^(__init__|base|utils|models|schemas|config)$' | sort -u)
    REFS=()
    if [ ${#STEMS[@]} -gt 0 ]; then
      mapfile -t REFS < <(grep -rlwE "$(printf '%s\n' "${STEMS[@]}" | paste -sd'|')" tests/unit --include='test_*.py' | sort -u)
    fi
    mapfile -t TARGETS < <(printf '%s\n' "${TF[@]}" "${REFS[@]}" | grep . | sort -u)
    [ ${#TARGETS[@]} -eq 0 ] && TARGETS=(tests/unit)
  fi
  echo "[super-agents] tests: ${TARGETS[*]:0:12}$([ ${#TARGETS[@]} -gt 12 ] && echo " … (${#TARGETS[@]} archivos)")"
  # 17-nov (plan v3 §4.4, objeción C8): el CI selecciona por carpeta (tests/unit) y excluye por marca; con `-m unit` quedaban
  # afuera los tests sin la marca (39 invisibles según el propio CI)
  timeout 1500 uv run pytest -m "not integration and not e2e" -q -p no:cacheprovider --junitxml="/tmp/sa-cur-$$.xml" "${TARGETS[@]}" > "/tmp/sa-cur-$$.log" 2>&1
  junit_tsv "/tmp/sa-cur-$$.xml" > "/tmp/sa-cur-$$.tsv"
  # Linea base de la misma seleccion en el merge-base
  KEY=$(printf '%s\n' "m:not integration and not e2e" "${TARGETS[@]}" | sha1sum | cut -c1-10)   # 17-nov: otra selección, otra caché
  BL="$CACHE/super-agents-$MB-$KEY.tsv"
  if [ ! -f "$BL" ]; then
    BWT="/tmp/sa-base-$$"
    # 21-oct (auditoría de Horacio, mejora 10): si a la corrida la cortaban (timeout de gates, kill), el worktree de base quedaba
    # registrado (/tmp/sa-base-1127505, prunable). El trap lo saca siempre y poda el registro.
    # (No se reusa el .venv de la rama en la base: el proyecto va instalado editable apuntando a $WT/back y la base importaría
    # el código de la rama.)
    trap 'git -C "$WT" worktree remove --force "$BWT" 2>/dev/null; git -C "$WT" worktree prune 2>/dev/null; rm -f /tmp/sa-cur-$$.* /tmp/sa-base-$$.xml' EXIT
    trap 'exit 143' TERM INT HUP
    git -C "$WT" worktree add -q --detach "$BWT" "$MB"
    BBD=back; [ -f "$BWT/${P}back/python/pyproject.toml" ] && BBD=back/python
    mapfile -t BT < <(for t in "${TARGETS[@]}"; do [ -e "$BWT/$P$BBD/$t" ] && echo "$t"; done)
    if [ ${#BT[@]} -gt 0 ]; then
      (cd "$BWT/$P$BBD" && cp -n "$WT/$BD/.env" . 2>/dev/null; uv sync -q --all-extras --dev >/dev/null 2>&1 \
        && uv run pytest -m "not integration and not e2e" -q -p no:cacheprovider --junitxml="/tmp/sa-base-$$.xml" "${BT[@]}" >/dev/null 2>&1)
      junit_tsv "/tmp/sa-base-$$.xml" > "$BL"
    else
      : > "$BL"
    fi
    git -C "$WT" worktree remove --force "$BWT"
  fi
  python3 - "/tmp/sa-cur-$$.tsv" "$BL" <<'PY' || RC=1
import sys
base = {}
for l in open(sys.argv[2]):
    st, _, n = l.rstrip("\n").partition("\t"); base[n] = st
cur = [l.rstrip("\n").split("\t", 1) for l in open(sys.argv[1]) if "\t" in l]
ok = sum(s == "PASS" for s, _ in cur)
pre = [n for s, n in cur if s == "FAIL" and base.get(n) == "FAIL"]
bad = [n for s, n in cur if s == "FAIL" and base.get(n) != "FAIL"]
print(f"[super-agents] {ok} pasan, {len(pre)} fallaban ya en la base (no cuentan), {len(bad)} regresiones o tests nuevos en rojo")
for n in bad[:40]:
    print("  REGRESION:", n)
sys.exit(1 if bad or not cur else 0)
PY
  [ $RC -ne 0 ] && grep -E "^(FAILED|ERROR)|Error|assert" "/tmp/sa-cur-$$.log" | head -60
  rm -f /tmp/sa-cur-$$.* /tmp/sa-base-$$.xml
  # 17-nov (plan v3 §4.4, objeción C8): lo que además bloquea el CI de PR. ruff de TODO hallazgo en los .py cambiados (no solo
  # los nuevos, que es lo que mira ruff-new.sh desde gates.sh), sin los renombres idénticos (R100), con la config del proyecto.
  mapfile -t RUFF_F < <({ git -C "$WT" diff --relative --name-status -M --diff-filter=ACMR "$MB"...HEAD | awk -F'\t' '$1 != "R100" {print $NF}'
                          git -C "$WT" diff --relative --name-only --diff-filter=ACMR HEAD
                          git -C "$WT" ls-files --others --exclude-standard; } \
                        | grep -E "^$BD/.*\.py$" | sort -u | sed "s#^$BD/##" | while read -r f; do [ -f "$f" ] && echo "$f"; done)
  if [ ${#RUFF_F[@]} -gt 0 ]; then
    echo "[super-agents] ruff (como el CI: todo hallazgo de los .py cambiados): ${#RUFF_F[@]} archivo(s)"
    if ! timeout 600 uv run ruff check "${RUFF_F[@]}" > "/tmp/sa-ruff-$$.log" 2>&1; then
      head -60 "/tmp/sa-ruff-$$.log"; echo "  REGRESION: ruff tiene hallazgos en los .py cambiados (el CI de PR los bloquea)"; RC=1
    fi
    rm -f "/tmp/sa-ruff-$$.log"
  fi
  # auditorías del CI: audit_doc_rot bloqueante; audit_interface_compatibility y audit_classifier_prompts informativas
  if [ -f tools/audit_doc_rot.py ]; then
    if ! timeout 600 uv run python tools/audit_doc_rot.py > "/tmp/sa-audit-$$.log" 2>&1; then
      tail -30 "/tmp/sa-audit-$$.log"; echo "  REGRESION: audit_doc_rot falla (bloqueante en el CI de PR)"; RC=1
    fi
  fi
  for au in audit_interface_compatibility audit_classifier_prompts; do
    [ -f "tools/$au.py" ] || continue
    timeout 600 uv run python "tools/$au.py" > "/tmp/sa-audit-$$.log" 2>&1 \
      || echo "[super-agents] $au (informativo, no bloquea): $(tail -1 "/tmp/sa-audit-$$.log" | head -c 200)"
  done
  rm -f "/tmp/sa-audit-$$.log"
  cd "$WT"
fi

for app in $(echo "$CHANGED" | sed -nE 's#^front/([^/]+)/.*#\1#p' | sort -u); do
  [ -f "front/$app/package.json" ] || continue
  # 17-nov (plan v3 §4.4, objeción C8): como el CI de PR, eslint --max-warnings 0 SOLO sobre los .ts/.tsx cambiados de la app
  # (el resto del front tiene deuda previa: el CI lo acota al diff por eso), antes del typecheck y el build
  mapfile -t ESL < <({ git diff --relative --name-only --diff-filter=ACMR "$MB"...HEAD -- "front/$app"
                       git diff --relative --name-only --diff-filter=ACMR HEAD -- "front/$app"
                       git ls-files --others --exclude-standard -- "front/$app"; } \
                     | grep -E '\.tsx?$' | sort -u | sed "s#^front/$app/##" | while read -r f; do [ -f "front/$app/$f" ] && echo "$f"; done)
  echo "[super-agents] front/$app: eslint (${#ESL[@]} cambiados) + typecheck + build"
  # 21-oct (mejora 7): además de cuando falta node_modules, se reinstala si el lockfile es más nuevo que la instalación
  # (pnpm deja node_modules/.modules.yaml): un node_modules viejo daba «Cannot find module» ajeno al cambio.
  (cd "front/$app" && { { [ -d node_modules ] && [ ! pnpm-lock.yaml -nt node_modules/.modules.yaml ] && [ ! package.json -nt node_modules/.modules.yaml ]; } \
      || pnpm install --frozen-lockfile --prefer-offline --silent >/dev/null 2>&1 || pnpm install --silent >/dev/null 2>&1; } \
    && { [ ${#ESL[@]} -eq 0 ] || pnpm exec eslint --max-warnings 0 "${ESL[@]}" \
         || { echo "  REGRESION: eslint con errores o warnings en los .ts/.tsx cambiados de front/$app (el CI de PR lo bloquea)"; false; }; } \
    && { ! grep -q '"typecheck"' package.json || pnpm run -s typecheck; } && pnpm run -s build >/dev/null) || { echo "  front/$app falló"; RC=1; }
done
exit $RC
