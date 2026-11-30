#!/usr/bin/env bash
# Prueba de que los tests del cambio detectan el bug: con el código de la base (solo los tests nuevos),
# los tests tocados deben FALLAR; con el arreglo, pasar (eso ya lo verifica gates.sh).
# Uso: fail-to-pass.sh <repo> <base>   · Sale 0 = los tests sí detectan el bug · 1 = no lo detectan / no hay tests
#      · 3 = no aplica (repo sin runner conocido o cambio sin código de producción)
#      · 1 también si sin el arreglo fallan solo por un ERROR DE CARGA (clase/módulo/import que no existe en la base), sin
#        ninguna aserción que falle: eso no demuestra el bug
# 20-oct (auditoría de Horacio): también corre los tests de front (vitest). Antes solo reconocía Test.php y test_*.py, así que
# los PRs de front daban «NO hay tests nuevos» aunque los trajeran, y nunca se probaba que fallaran sin el arreglo.
# 14-nov (Juan: «completo para el issue» en fun-api): Go. Antes `_test.go` no contaba como test ni `.go` como código: en
# fun-api salía siempre «no aplica» y nadie comprobaba que los tests fallaran sin el arreglo. Solo en repos Go cuyo hook de
# repo-tests declara MODO_PUNTUAL (hoy fun-api); para PHP, Python y JS no cambia nada. En Go hay un caso propio: si el test
# usa un símbolo que agrega el arreglo, con el código de la base el paquete NO COMPILA. Eso no es una aserción que falla
# ni un test que pasa: sale 3 (no aplica) y lo dice. Con ~/pipeline/state/alcance-completo-off vuelve a no mirar Go.
set -uo pipefail
# 28-oct (lección B36): vitest corre SIN red. Tests que dejan salir HTTP real (MSW en bypass/warn) hacían abortar el fork al
# cerrarse con sockets abiertos (assert de libuv en Node 22) y el gate caía con «Channel closed». Los installs siguen con red.
NONET=(); unshare -rn true 2>/dev/null && NONET=(unshare -rn sh -c 'ip link set lo up 2>/dev/null; exec "$@"' sh)
export PATH="$HOME/.local/bin:$PATH"
REPO="$1"; BASE="$2"
cd "$REPO" || exit 2
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || git rev-parse "$BASE")
CHANGED=$(git diff --name-only "$MB" HEAD)
# 22-oct: hook de repo-tests del repo (solo se usa si declara MODO_PUNTUAL; hoy wha-link.sh)
# (REPO_TESTS_DIR: para probar un hook sin instalarlo)
# 17-nov (plan v3 §4.4): en el monorepo el hook es el de la regla de la app (la misma deducción que gates.sh: solo desde la
# carpeta de la app)
REPO_NAME=$(git config --get remote.origin.url 2>/dev/null | sed -E 's#.*/([^/]+)$#\1#; s#\.git$##')
if [ "$REPO_NAME" = "Funnelchat" ]; then
  REPO_NAME=$(python3 "$HOME/.hermes/scripts/apps_mono.py" regla-de-dir "$PWD" 2>/dev/null)
  [ -n "$REPO_NAME" ] && [ "$(git rev-parse --show-prefix 2>/dev/null)" = "$(python3 "$HOME/.hermes/scripts/apps_mono.py" destino "$REPO_NAME" 2>/dev/null)/" ] || REPO_NAME=""
fi
HOOK="${REPO_TESTS_DIR:-$HOME/pipeline/repo-tests}/$REPO_NAME.sh"
FRONT_RE='(^|/)__tests__/|\.(test|spec)\.[jt]sx?$'
# 14-nov: Go solo si el repo es Go y su hook sabe correr tests puntuales; si no, los patrones quedan como estaban.
# GO_APOYO (revisión del 14-nov): los helpers de test en testdata/ y testutil/ no son código de producción. El runner los
# deja en la rama para que el test compile (TEST_APOYO_RE); si se volvían a la base, el test no compilaba y salía 3.
GO_HOOK=0; GO_TEST_RE='^$'; GO_EXT=''; GO_APOYO=''
[ -f go.mod ] && [ ! -e "$HOME/pipeline/state/alcance-completo-off" ] && grep -q MODO_PUNTUAL "$HOOK" 2>/dev/null && { GO_HOOK=1; GO_TEST_RE='_test\.go$'; GO_EXT='|go'; GO_APOYO='|(^|/)(testdata|testutil)/'; }
TESTS=$(echo "$CHANGED" | grep -E "(^|/)tests?/.*(Test\.php|test_[^/]*\.py)$|$FRONT_RE|$GO_TEST_RE" || true)
CODE=$(echo "$CHANGED" | grep -vE "(^|/)tests?/|$FRONT_RE|$GO_TEST_RE$GO_APOYO" | grep -E "\.(php|py|ts|tsx|js|jsx$GO_EXT)\$" || true)
[ -z "$CODE" ] && { echo "[fail-to-pass] no aplica: el cambio no toca código de producción"; exit 3; }
[ -z "$TESTS" ] && { echo "[fail-to-pass] NO hay tests nuevos o modificados que cubran el arreglo"; exit 1; }

run_back() {
  if [ -f back/phpunit.xml ] && echo "$TESTS" | grep -q '^back/.*Test\.php$'; then
    local dom; dom=$(python3 "$HOME/pipeline/slot.py" env "$PWD" | grep -oE "FC_DOM=[^ ]+" | cut -d= -f2)
    fctest "$dom" $(echo "$TESTS" | grep '^back/.*Test\.php$' | sed 's#^back/##') 2>&1
  elif [ -f back/pyproject.toml ] && echo "$TESTS" | grep -q '^back/.*\.py$'; then
    (cd back && uv run pytest -q -p no:cacheprovider $(echo "$TESTS" | grep '^back/.*\.py$' | sed 's#^back/##')) 2>&1
  elif [ -d nova/backend ] && echo "$TESTS" | grep -q '^nova/backend/.*\.py$'; then
    (cd nova/backend && uv run pytest -q -p no:cacheprovider --ignore-glob='*_live.py' $(echo "$TESTS" | grep '^nova/backend/.*\.py$' | sed 's#^nova/backend/##')) 2>&1
  elif [ -f phpunit.xml ] && grep -q MODO_PUNTUAL "$HOOK" 2>/dev/null && echo "$TESTS" | grep -q '^tests/.*Test\.php$'; then
    # 22-oct (wha-link): Laravel con phpunit.xml en la raíz y sin fcdev; el hook de repo-tests corre solo esos tests en un
    # contenedor efímero. Su salida 2 es del entorno (composer, MySQL): no demuestra nada, cuenta como «no aplica».
    "$HOOK" . "$MB" puntual $(echo "$TESTS" | grep '^tests/.*Test\.php$') 2>&1
    local r=$?
    [ $r -ge 2 ] && { echo "[fail-to-pass] el hook $(basename "$HOOK") no pudo correr los tests (rc=$r)"; return 3; }
    return $r
  elif [ $GO_HOOK -eq 1 ] && echo "$TESTS" | grep -q '_test\.go$'; then
    # 14-nov (fun-api): el hook corre, con -race y las bases del CI, SOLO los tests declarados en esos archivos
    # (PUNTUAL_SOLO_ARCHIVOS: un test inestable del mismo paquete no debe contar como «detecta el bug»). Su línea
    # «RESULTADO puntual: …» separa el test que falla (aserción, pánico o carrera: `--- FAIL`) del paquete que no compila.
    local out r
    # shellcheck disable=SC2046
    out=$(PUNTUAL_SOLO_ARCHIVOS=1 "$HOOK" . "$MB" puntual $(echo "$TESTS" | grep '_test\.go$') 2>&1); r=$?
    echo "$out"
    [ $r -ge 2 ] && { echo "[fail-to-pass] el hook $(basename "$HOOK") no pudo correr los tests (rc=$r)"; return 3; }
    [ $r -eq 0 ] && return 0
    # códigos propios (revisión del 14-nov): 4 y 5 los usa pytest (error de uso, sin tests) y se confundían con estos
    echo "$out" | grep -qE '^RESULTADO puntual: .*fallan_test=[1-9]' && return 1
    echo "$out" | grep -qE '^RESULTADO puntual: .*no_compila=[1-9]' && return 40    # no compila en la base: no demuestra nada
    return 41                                                                       # el paquete cae sin test en rojo (TestMain, timeout)
  else
    return 3
  fi
}

# Tests de front agrupados por la carpeta con package.json más cercana (front/<app>/ o front/ en communities):
# imprime "<carpeta>\t<archivo relativo> <archivo relativo>..." por grupo.
front_grupos() {
  echo "$TESTS" | grep -E "$FRONT_RE" | python3 -c '
import os, sys, collections
g = collections.defaultdict(list)
for f in filter(None, map(str.strip, sys.stdin)):
    d = os.path.dirname(f)
    while d and not os.path.isfile(os.path.join(d, "package.json")):
        d = os.path.dirname(d)
    if d:
        g[d].append(os.path.relpath(f, d))
for d, fs in g.items():
    print(d + "\t" + " ".join(fs))'
}

run_front() {
  local grupos rc=3 r root files
  grupos=$(front_grupos)
  if [ $GO_HOOK -eq 1 ] && [ -n "$grupos" ]; then
    # 14-nov (fun-api): el panel manager-funnelchat corre con `bun test`, no con vitest. Sin esto se hacía `npm ci` en el
    # worktree y `npx vitest` reventaba al cargar `bun:test`: salía «fallan por error de carga» (1) en cada ronda.
    grupos=$(echo "$grupos" | while IFS=$'\t' read -r root files; do
      if grep -q vitest "$root/package.json" 2>/dev/null; then printf '%s\t%s\n' "$root" "$files"
      else echo "[no-verificado] fail-to-pass: los tests de $root no corren con vitest (bun test): no se comprobó que fallen sin el arreglo" >&2; fi
    done)
  fi
  [ -z "$grupos" ] && return 3
  # como affected-tests.sh: pocos workers y como mucho FRONT_MAX vitest a la vez en el VPS (16-oct: carga 167)
  export VITEST_MAX_THREADS=2 VITEST_MIN_THREADS=1 VITEST_MAX_FORKS=2 VITEST_MIN_FORKS=1
  local fsem="" ffd
  # 26-oct (B22): con 4 corridas a la vez y workers de vitest de 3,5 GB, el OOM mató al runner y al gateway (21:50). Ahora son
  # 3 corridas como mucho y cada una espera (hasta 20 min) a que haya 7 GB libres antes de arrancar.
  while [ -z "$fsem" ]; do for i in $(seq 1 "${FRONT_MAX:-3}"); do
    exec {ffd}>"$HOME/pipeline/state/front-sem-$i.lock"; if flock -n "$ffd"; then fsem=$i; break; fi; exec {ffd}>&-; done
    [ -z "$fsem" ] && sleep 15; done
  local esp=0; while [ "$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo)" -lt 7 ] && [ "$esp" -lt 1200 ]; do sleep 15; esp=$((esp+15)); done
  while IFS=$'\t' read -r root files; do
    [ -d "$root/node_modules" ] || (cd "$root" && { npm ci --silent >/dev/null 2>&1 || npm install --silent >/dev/null 2>&1; })
    # shellcheck disable=SC2086
    (cd "$root" && NO_COLOR=1 FORCE_COLOR=0 "${NONET[@]}" npx vitest run $files --dangerouslyIgnoreUnhandledErrors) 2>&1
    r=$?
    if [ $r -ne 0 ]; then rc=1; elif [ $rc -eq 3 ]; then rc=0; fi
  done <<< "$grupos"
  exec {ffd}>&-
  return $rc
}

# Código de producción a la versión de la base (los archivos nuevos se apartan); los tests quedan como en HEAD
# 17-nov (plan v3 §4.4): `<rev>:./<ruta>` (relativa a la carpeta actual). Con `<rev>:<ruta>` git la lee desde la raíz: en el
# monorepo (desde apps/<app>) todo archivo daba «nuevo» y se apartaba en vez de volver a la base. En un repo viejo es igual.
mapfile -t FILES < <(echo "$CODE")
NEWF=()
for f in "${FILES[@]}"; do
  if git cat-file -e "$MB:./$f" 2>/dev/null; then git checkout -q "$MB" -- "$f"; else NEWF+=("$f"); mv "$f" "$f.f2p-aside"; fi
done
OUT_B=$(run_back); RC_B=$?
OUT_F=$(run_front); RC_F=$?
OUT="$OUT_B
$OUT_F"
# Restaurar siempre el arreglo, archivo por archivo. 28-oct (t_725f30ef): un solo `git checkout HEAD -- <todos>` falla ENTERO
# si alguno ya no existe en HEAD (main lo borró y la rama lo mergeó), y dejaba el slot con el código de la base: la suite
# completa corría código viejo contra tests nuevos y daba cientos de rojos que no eran del cambio.
for f in "${FILES[@]}"; do
  if git cat-file -e "HEAD:./$f" 2>/dev/null; then git checkout -q HEAD -- "$f" 2>/dev/null
  else rm -f "$f"; fi   # no está en HEAD: lo había creado el checkout de la base
done
for f in "${NEWF[@]}"; do [ -f "$f.f2p-aside" ] && mv "$f.f2p-aside" "$f"; done
for f in "${FILES[@]}"; do git reset -q -- "$f" 2>/dev/null || git rm -q --cached --ignore-unmatch -- "$f" 2>/dev/null; done
if [ -n "$(git status --porcelain -- "${FILES[@]}" 2>/dev/null)" ]; then
  echo "[fail-to-pass] OJO: después de restaurar quedan diferencias contra HEAD en: $(git status --porcelain -- "${FILES[@]}" | head -5 | tr '\n' ' ')"
fi

# 14-nov (Go): 40 = los tests no compilan contra el código de la base. Cuenta como «no aplica» para lo que sigue.
GO_NC=0; [ $GO_HOOK -eq 1 ] && [ $RC_B -eq 40 ] && { GO_NC=1; RC_B=3; }
GO_ROJO=0; [ $GO_HOOK -eq 1 ] && [ $RC_B -eq 1 ] && GO_ROJO=1
# 41 = sin el arreglo el paquete cae sin ningún `--- FAIL` (pánico en init o en TestMain, timeout, os.Exit). Antes contaba
# como «detectan el bug» (salía 0); no es una aserción que falla (revisión del 14-nov).
if [ $GO_HOOK -eq 1 ] && [ $RC_B -eq 41 ] && { [ $RC_F -eq 0 ] || [ $RC_F -eq 3 ]; }; then
  echo "[fail-to-pass] sin el arreglo el paquete de los tests cae sin ningún test en rojo (pánico en init o en TestMain, timeout):"
  echo "eso no demuestra el bug. Escribe un test que falle en una aserción (t.Fatal, t.Error, require) con el código de la base. Tests: $(echo $TESTS)"
  echo "$OUT" | grep -E '^RESULTADO puntual: ' | tail -1
  exit 1
fi
if [ $RC_B -eq 3 ] && [ $RC_F -eq 3 ]; then
  if [ $GO_NC -eq 1 ]; then
    echo "[fail-to-pass] no aplica: con el código de la base los tests nuevos NO COMPILAN (usan símbolos que agrega el arreglo). En Go"
    echo "eso no demuestra el bug ni lo niega: no se pudo comprobar que fallen sin el arreglo. Tests: $(echo $TESTS)"
    echo "$OUT" | grep -E '^NO COMPILA: ' | head -3
    echo "[no-verificado] fail-to-pass: los tests nuevos no compilan contra el código de la base; no se comprobó que fallen sin el arreglo"
    exit 3
  fi
  echo "[fail-to-pass] no aplica: no sé correr los tests de este repo"; exit 3
fi
if { [ $RC_B -ne 0 ] && [ $RC_B -ne 3 ]; } || { [ $RC_F -ne 0 ] && [ $RC_F -ne 3 ]; }; then
  # 21-oct (auditoría de Horacio): fallar sin el arreglo no alcanza; tiene que fallar una ASERCIÓN. Al apartar los archivos
  # nuevos (.f2p-aside) un test que solo importa la clase nueva falla con «Class not found» / ModuleNotFoundError /
  # «Failed to resolve import» y contaba como «detecta el bug» aunque no mirara el comportamiento.
  # Revisión 21-oct: `assert` va con \b y sin `toBe`. Pest siempre imprime «Tests: … (N assertions)» y el recuadro del error
  # muestra la línea del test (`->toBe(…)`), así que con el patrón suelto esto no saltaba nunca en accounts/conversations/
  # communities. Una aserción que falla de verdad trae «Failed asserting» (PHPUnit/Pest), «AssertionError» (vitest, pytest)
  # o «E   assert …» (pytest); «DID NOT RAISE» es pytest.raises.
  # 14-nov: si en Go ya falló un test de verdad, esta búsqueda no aplica (la salida de un test de Go puede traer «ParseError»).
  if [ $GO_ROJO -eq 0 ] &&
     echo "$OUT" | grep -qE 'Class .* not found|ModuleNotFoundError|ImportError|Failed to resolve import|Cannot find module|ParseError' &&
     ! echo "$OUT" | grep -qE 'Failed asserting|AssertionError|Expected|\bassert\b|DID NOT RAISE'; then
    echo "[fail-to-pass] los tests fallan sin el arreglo, pero fallan por error de carga, no por el bug (no hay ninguna aserción"
    echo "que falle). Escribe un test que llame al código que YA existe en la base y falle en una aserción. Tests: $(echo $TESTS)"
    echo "$OUT" | grep -E 'Class .* not found|ModuleNotFoundError|ImportError|Failed to resolve import|Cannot find module|ParseError' | head -3
    exit 1
  fi
  echo "[fail-to-pass] OK: sin el arreglo los tests fallan (detectan el bug)"; exit 0
fi
echo "[fail-to-pass] los tests PASAN también sin el arreglo: no prueban el bug. Tests: $(echo $TESTS)"
echo "$OUT" | grep -E "Tests:|passed|failed|Test Files|^RESULTADO puntual" | tail -4
exit 1
