#!/usr/bin/env bash
# Corre tests puntuales en el repo indicado, con el runner que corresponde. Sale con el código de los tests.
# Uso: run-tests.sh <repo> <archivo_de_test...>   (rutas relativas a la raíz del repo)
#   Laravel (fcdev): back/tests/...  -> fctest <dominio>
#   super-agents:    back/tests/...  -> uv run pytest
#   nova:            nova/backend/tests/... -> uv run pytest
#   Go con hook:     dir/x_test.go   -> ~/pipeline/repo-tests/<repo>.sh . HEAD puntual   (14-nov; hoy fun-api)
# Sale 3 si no sabe correr esos tests.
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
REPO="$1"; shift
cd "$REPO" || exit 2
if [ -f back/phpunit.xml ]; then
  # 22-oct: en un slot el toplevel es fischer-slotN y daba el contenedor fc-fischer-slotN (inexistente): el dominio sale de slot.py
  dom=$(python3 "$HOME/pipeline/slot.py" env "$PWD" | grep -oE "FC_DOM=[^ ]+" | cut -d= -f2)
  [ -n "$dom" ] || dom=$(basename "$(git rev-parse --show-toplevel)")
  mapfile -t T < <(printf '%s\n' "$@" | grep '^back/' | sed 's#^back/##')
  [ ${#T[@]} -eq 0 ] && exit 3
  timeout 1800 fctest "$dom" "${T[@]}"
elif [ -f back/pyproject.toml ]; then
  # 21-oct: super-agents corre pytest con las variables del CI (ver repo-tests/super-agents.sh)
  mapfile -t T < <(printf '%s\n' "$@" | grep '^back/' | sed 's#^back/##')
  [ ${#T[@]} -eq 0 ] && exit 3
  (cd back && { [ -f .env ] || { [ -f .env.example ] && cp .env.example .env; }; }; export ENV=test SENTRY_DSN= DATABASE_URL=mysql+pymysql://root:test@localhost:3306/test OPENAI_API_KEY=sk-test-dummy; uv sync -q --all-extras --dev >/dev/null 2>&1; timeout 900 uv run pytest -q -p no:cacheprovider "${T[@]}")
elif [ -d nova/backend ]; then
  mapfile -t T < <(printf '%s\n' "$@" | grep '^nova/backend/' | sed 's#^nova/backend/##')
  [ ${#T[@]} -eq 0 ] && exit 3
  (cd nova/backend && { [ -f .env ] || cp .env.example .env; }; uv sync -q --all-extras --dev >/dev/null 2>&1; timeout 900 uv run pytest -q -p no:cacheprovider --ignore-glob='*_live.py' "${T[@]}")
elif [ -f go.mod ] && [ ! -e "$HOME/pipeline/state/alcance-completo-off" ] && HOOK="${REPO_TESTS_DIR:-$HOME/pipeline/repo-tests}/$(git config --get remote.origin.url 2>/dev/null | sed -E 's#.*/([^/]+)$#\1#; s#\.git$##').sh" \
     && grep -q MODO_PUNTUAL "$HOOK" 2>/dev/null; then
  # 14-nov (Juan: «completo para el issue» en fun-api): repos Go con un hook de repo-tests que declara MODO_PUNTUAL. Antes
  # salía 3 y el test-writer no podía congelar tests en Go. El hook corre SOLO los tests declarados en esos archivos
  # (PUNTUAL_SOLO_ARCHIVOS), con -race y las bases del CI. 0 pasan · 1 falla algún test · 3 el hook no pudo correr (entorno)
  # o los tests no COMPILAN contra el código actual: un test que no compila no «falla por la razón correcta», y congelado
  # dejaría al programador sin poder arreglarlo. Con ~/pipeline/state/alcance-completo-off vuelve a salir 3.
  mapfile -t T < <(printf '%s\n' "$@" | grep '_test\.go$')
  [ ${#T[@]} -eq 0 ] && exit 3
  out=$(PUNTUAL_SOLO_ARCHIVOS=1 timeout 2100 "$HOOK" . HEAD puntual "${T[@]}" 2>&1); r=$?
  echo "$out"
  [ $r -ge 2 ] && { echo "[run-tests] el hook $(basename "$HOOK") no pudo correr los tests (rc=$r)"; exit 3; }
  if [ $r -eq 1 ] && ! echo "$out" | grep -qE '^RESULTADO puntual: .*fallan_test=[1-9]' && echo "$out" | grep -qE '^RESULTADO puntual: .*no_compila=[1-9]'; then
    echo "[run-tests] los tests no compilan contra el código actual (no es un test que falla): no se pueden congelar así"; exit 3
  fi
  exit $r
else
  exit 3
fi
