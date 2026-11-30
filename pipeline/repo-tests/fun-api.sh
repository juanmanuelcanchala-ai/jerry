#!/usr/bin/env bash
# Tests de fun-api (fork de whatsmeow en Go + servidor api/; lo opera Guilherme). Variante de wha-link.sh.
# Uso (lo llama gates.sh): fun-api.sh <worktree> <base> <affected|full>
#      prueba puntual: fun-api.sh <worktree> <base> puntual dir/x_test.go [...]   (corre los paquetes de esos archivos)
#      solo el lint:   fun-api.sh <worktree> <base> lint                          (archivos cambiados respecto de la base)
# MODO_PUNTUAL: sale 1 si algún test falla y 2 si no pudo correr (entorno).
# 28-oct (Juan): fun-api es SOLO LOCAL; este script no publica nada. Corre `go build` y `go test -json` en un contenedor
# golang efímero (GOTOOLCHAIN=local, como el go.yml del repo). Solo cuentan las REGRESIONES: la misma corrida en el
# merge-base queda cacheada por sha en ~/pipeline/baselines.
# 14-nov (Juan: «completo para el issue»; Guilherme dejó 93 puntos en 22 PRs y varios eran tests que aquí ni corrían): el
# entorno copia el job «Test» de .github/workflows/ci.yml. Antes: golang 1.27.2 fijo, solo Redis, sin -race y sin lint, y
# 1.436 tests se SALTABAN por falta de PostgreSQL (TEST_PG_DSN) sin que nadie lo viera. Ahora:
#   · la imagen de Go sale del `toolchain` de go.mod y lleva ffmpeg, pgbouncer y psql (imagen local funapi-test:*, se arma
#     sola la primera vez, ~90 s);
#   · PostgreSQL 16 y Redis 7 efímeros que comparten red con el contenedor de Go: los tests los ven en 127.0.0.1 con las
#     mismas variables del CI (el repo rechaza un DSN que no sea de loopback), con las tres bases, `scripts/testing/testdb`
#     y el pooler de `scripts/testing/start-ci-pooler.sh`;
#   · `go test -p 1 -race` como el CI (-p 1: los paquetes comparten una base migrada);
#   · se cuentan los tests SALTADOS y los de los paquetes tocados salen como `[no-verificado] …`; un test o subtest que se
#     salta y en la base no se saltaba es ROJO: el CI corre scripts/testing/audit-go-tests.py («Reject missing or skipped
#     required tests») y rechaza todo salto que no sea la deuda declarada ahí;
#   · carril de lint sobre lo cambiado (gofmt, goimports, go vet, golangci-lint y los hooks de pre-commit del repo que se
#     pueden reproducir: espacios al final, fin de archivo, go-mod-tidy, check-yaml, zerolog-ban-msgf y el caso simple de
#     zerolog-use-stringer): un hallazgo NUEVO respecto de la base es rojo; si el lint no pudo correr es `[no-verificado]`;
#   · la línea base se guarda por paquete y solo de los paquetes que hacen falta (la clave lleva el entorno: las bases
#     viejas, sin PostgreSQL, no sirven), y una carrera de datos se confirma contra la base con -race antes de contarla.
# Las líneas `[no-verificado] <texto>` las recoge el runner para el «No verificado:» de la tarjeta.
# Interruptor: con ~/pipeline/state/alcance-completo-off (el mismo de alcance_completo() del runner) corre el hook de ANTES
# entero (fun-api-antes.sh, junto a este: golang 1.27.2, solo Redis, sin -race ni lint), como pide el contrato («con el
# interruptor todo vuelve al comportamiento de antes»; revisión del 14-nov: a medias no es «antes»). Si ese archivo no está,
# sigue este con -race, el lint y el rojo por saltado apagados.
# Variables: FUNAPI_CPUS (3 núcleos), FUNAPI_RACE_FULL (1), FUNAPI_BASELINES, FUNAPI_GOCACHE, FUNAPI_GO_IMG, FUNAPI_LINT_IMG,
#            PUNTUAL_SOLO_ARCHIVOS=1 (puntual: solo los tests declarados en esos archivos; lo usan fail-to-pass y run-tests).
set -uo pipefail
[ -e "$HOME/pipeline/state/alcance-completo-off" ] && [ -x "$(dirname "$0")/fun-api-antes.sh" ] && exec "$(dirname "$0")/fun-api-antes.sh" "$@"
WT="$(cd "$1" && pwd)" || exit 2; BASE="$2"; SCOPE="${3:-affected}"; shift 3 2>/dev/null || shift $#
REPO=fun-api
cd "$WT" || exit 2
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || git rev-parse "$BASE")
CACHE="${FUNAPI_BASELINES:-$HOME/pipeline/baselines}"; GOC="${FUNAPI_GOCACHE:-$HOME/.cache/fun-api-go}"
mkdir -p "$CACHE" "$GOC/mod" "$GOC/build" "$GOC/lint" "$GOC/bin"
ENT=e2                                      # entorno de pruebas: va en la clave de la línea base; súbelo si cambia el entorno
IMGV=1                                      # versión de la imagen funapi-test (ver imagen())
# 3 CPU en total, como antes (2,5 Go + 0,5 Redis), pero ahora son 3 núcleos fijos que comparten Go, PostgreSQL y Redis: con un
# tope por contenedor, PostgreSQL se quedaba clavado en su tope mientras Go esperaba sin usar el suyo (medido 14-nov).
CPUS="${FUNAPI_CPUS:-3}"; NCPU=$(nproc 2>/dev/null || echo 4); [ "$CPUS" -gt "$NCPU" ] && CPUS=$NCPU
CPUSET=$(i=0; while [ $i -lt "$CPUS" ]; do printf '%s%s' "$([ $i -gt 0 ] && echo ,)" $(( ($$ + i) % NCPU )); i=$((i + 1)); done)
LINT_IMG="${FUNAPI_LINT_IMG:-golangci/golangci-lint:v2.13.2}"   # trae Go 1.27.0 = LINT_GO_VERSION del CI
GOIMPORTS_V=v0.48.0                         # la versión que fija el CI
MOD=$(sed -n 's/^module //p' go.mod 2>/dev/null | head -1); MOD="${MOD:-go.mau.fi/whatsmeow}"
PG="funapi_pg_$$"; RED="funapi_redis_$$"; CONT="funapi_t_$$"; LCONT="funapi_lint_$$"; T=""; IMG=""; EXTRAS=1
# 23-nov: siempre «docker rm -fv». PostgreSQL y Redis declaran VOLUME: con «rm -f» Docker no borra su volumen anónimo aunque el
# contenedor haya nacido con --rm (quedaron 1.087 colgados, 48 GB). -v no toca volúmenes con nombre.
limpiar() {  # contenedores y worktree de la línea base, también si cortan la corrida (timeout del runner)
  docker rm -fv "$CONT" "$LCONT" "$RED" "$PG" >/dev/null 2>&1
  [ -n "$T" ] && { [ -d "$T/base" ] && git worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"; }
}
trap limpiar EXIT
trap 'exit 143' TERM INT HUP
# 14-nov: bash no atiende el TERM mientras espera a un `docker run` en primer plano (medido: el script seguía vivo hasta que
# terminaba la suite). Los `docker run` largos van en segundo plano con `wait`, que sí se interrumpe, y limpiar() corre al
# instante. Y si a una corrida anterior la mataron con KILL (sin trap), sus contenedores quedan: se retiran aquí los
# funapi_* cuyo proceso dueño (el número del nombre) ya no existe.
for c in $(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -E '^funapi_(pg|redis|t|lint)_[0-9]+$'); do
  kill -0 "${c##*_}" 2>/dev/null || docker rm -fv "$c" >/dev/null 2>&1
done
# 14-nov (revisión): lo mismo con la carpeta de trabajo ($T, lleva el número del proceso en el nombre): con KILL quedaba en
# ~/pipeline/tmp-op, con el worktree de la base adentro. (funapi-base.<pid>.XXXX: las de antes, sin número, no se tocan.)
for d in "$HOME"/pipeline/tmp-op/funapi-base.*.*; do
  p="${d##*/funapi-base.}"; p="${p%%.*}"
  case "$p" in ''|*[!0-9]*) continue ;; esac
  kill -0 "$p" 2>/dev/null && continue
  [ -d "$d/base" ] && git worktree remove --force "$d/base" >/dev/null 2>&1
  rm -rf "$d"
done
T=$(mktemp -d -p "$HOME/pipeline/tmp-op" "funapi-base.$$.XXXX" 2>/dev/null || mktemp -d) || exit 2
NVF="$T/no-verificado"; : > "$NVF"
exec 3>&1                                       # la salida de verdad: la corrida de la base va con >/dev/null
nv() { echo "[no-verificado] $*" >> "$NVF"; }
salir() { awk '!v[$0]++' "$NVF" >&3; exit "$1"; }   # las líneas [no-verificado] van al final, sin repetir
# Fallas del ENTORNO (no del cambio): con un texto que INFRA_RE del runner reconoce, para que no gasten una ronda.
infra() { echo "[fun-api] No hay acceso al contenedor de pruebas: $*" >&3; salir 2; }
infra_bd() { echo "[fun-api] no pude preparar las bases de test: $*" >&3; salir 2; }
# Lo que INFRA_RE del runner toma por una falla del entorno (copia de kiro-runner.py, 14-nov). El motivo de un t.Skip que lo
# calce sale filtrado. Revisión del 14-nov: filtrar no alcanza (el NOMBRE de un test o un error de compilación que cita
# redisConnectionPool también calzaban, lección B92): el runner (gates_infra y reintentar_bloqueadas_por_entorno) ya no
# busca INFRA_RE en las líneas `FAIL  <paquete>::<test>`, `FAIL> …`, `FAIL lint …`, `aviso> …` ni `[no-verificado] …`, así
# que todo lo que cita tests o su salida va con uno de esos prefijos, y la salida de un test en rojo ya no se filtra.
export FUNAPI_ENT_RE="can not be used\. the folder .* already uses the test case|no hay acceso al contenedor|no pude preparar las bases de test|\
la migración de las bases de test falló|cannot connect to the docker daemon|sqlstate\[hy000\]|unknown database '|err_ipc_channel_closed|\
channel closed|enospc|no space left on device|otro proceso reconstruye las bases|allowed memory size of|out of memory|cannot allocate memory|\
mysql server has gone away|lost connection to (mysql|server)|too many connections|connection refused \[tcp://|redis.*(connection|went away)|\
resource temporarily unavailable|fork: retry|^killed$|exit code 137|signal 9|sin linea base para"

# 14-nov (revisión): sin .kiro/, la configuración que Kiro deja en el worktree (.kiro/settings/lsp.json, sin salto de línea
# final y fuera de .gitignore; commit_all la sube): daba un rojo de lint en cada tarjeta que programa Kiro.
cambios() { { git diff --name-only "$MB"; git diff --name-only HEAD; git ls-files --others --exclude-standard; } 2>/dev/null | grep -v '^\.kiro/' | sort -u; }
# Paquetes a probar: full = ./...; affected = los directorios con .go cambiados (si cambian go.mod/go.sum, todo).
paquetes() {
  if [ "${1:-$SCOPE}" = "full" ]; then echo "./..."; return; fi
  local c; c=$(cambios)
  if echo "$c" | grep -qE '(^|/)go\.(mod|sum)$'; then echo "./..."; return; fi
  echo "$c" | grep -E '\.go$' | grep -vE '^(deploy|docs|scripts|manager-funnelchat)/' | xargs -r -n1 dirname | sort -u \
    | while read -r d; do [ -d "$d" ] && echo "./$d"; done
}
imp() { local d="${1#./}"; if [ "$d" = "." ] || [ -z "$d" ]; then echo "$MOD"; else echo "$MOD/$d"; fi; }   # ./dir -> ruta de import

imagen() {  # <dir>: deja en IMG la imagen de pruebas para el toolchain del go.mod de <dir> (Go + ffmpeg + pgbouncer + psql)
  local v goimg tag
  v=$(sed -n 's/^toolchain go//p' "$1/go.mod" 2>/dev/null | head -1); [ -n "$v" ] || v=$(sed -n 's/^go //p' "$1/go.mod" 2>/dev/null | head -1)
  goimg="${FUNAPI_GO_IMG:-golang:$v}"
  docker image inspect "$goimg" >/dev/null 2>&1 || timeout 900 docker pull -q "$goimg" >/dev/null 2>&1 \
    || infra "falta la imagen $goimg (go.mod pide go$v) y no la pude bajar"
  tag="funapi-test:$(echo "$goimg" | tr -c 'A-Za-z0-9.\n' '-')-v$IMGV"
  if ! docker image inspect "$tag" >/dev/null 2>&1; then
    ( flock 9; docker image inspect "$tag" >/dev/null 2>&1 || timeout 900 docker build -q -t "$tag" --build-arg "GOIMG=$goimg" - >/dev/null 2>&1 <<'DF'
ARG GOIMG
FROM ${GOIMG}
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends pgbouncer postgresql-client ffmpeg >/dev/null \
    && rm -rf /var/lib/apt/lists/*
DF
    ) 9>"$GOC/imagen.lock"
  fi
  if docker image inspect "$tag" >/dev/null 2>&1; then IMG="$tag"; EXTRAS=1
  else  # sin red para apt: se prueba igual con la imagen pelada y se dice qué quedó fuera
    IMG="$goimg"; EXTRAS=0
    nv "no pude armar la imagen con ffmpeg y pgbouncer: los tests de conversión de medios y el del pooler (PgBouncer) no corrieron"
  fi
}

levantar() {  # PostgreSQL 16 y Redis 7 efímeros; Redis y Go entran a la red de PostgreSQL: todo en 127.0.0.1, como en el CI
  docker rm -fv "$CONT" "$RED" "$PG" >/dev/null 2>&1
  docker run -d --rm --name "$PG" --cpuset-cpus "$CPUSET" --memory 2g -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test \
    postgres:16-alpine -c fsync=off -c synchronous_commit=off -c full_page_writes=off >/dev/null 2>&1 || infra "no pude levantar PostgreSQL"
  docker run -d --rm --name "$RED" --network "container:$PG" --cpuset-cpus "$CPUSET" --memory 256m redis:7-alpine >/dev/null 2>&1 \
    || infra "no pude levantar Redis"
  local i db
  for i in $(seq 1 90); do docker exec "$PG" pg_isready -q -h 127.0.0.1 -U test >/dev/null 2>&1 && break; sleep 1; done
  [ "$i" -lt 90 ] || infra_bd "PostgreSQL no respondió en 90 s"
  for db in fc_ci_app fc_ci_migrations fc_ci_store; do
    docker exec "$PG" createdb -h 127.0.0.1 -U test "$db" >/dev/null 2>&1 || infra_bd "createdb $db falló"
  done
  for i in $(seq 1 30); do docker exec "$RED" redis-cli ping 2>/dev/null | grep -q PONG && break; sleep 1; done
  [ "$i" -lt 30 ] || infra "el Redis de pruebas no respondió en 30 s"
}

correr() {  # <dir> <tsv-salida> <argumentos de go test...>: go build + bases + go test -json. Deja en <tsv>: PASS/FAIL/SKIP por
            # test (3ª columna RACE si falló por una carrera), PKG por paquete terminado y NOCOMP por paquete que no compila;
            # en <tsv>.det.json, la salida de los que fallaron y el motivo de los saltados.
  local dir="$1" out="$2" rcgo; shift 2
  rm -f "$out" "$out.testdb" "$out.build"
  imagen "$dir"; levantar
  docker run --rm --name "$CONT" --network "container:$PG" --cpuset-cpus "$CPUSET" --memory 6g -u "$(id -u):$(id -g)" \
    -e HOME=/tmp -e GOTOOLCHAIN=local -e GOFLAGS=-mod=readonly -e GOMODCACHE=/gomod -e GOCACHE=/gocache \
    -e FC_DISPOSABLE_TEST_DATABASES=1 -e TEST_REDIS_ADDR=127.0.0.1:6379 \
    -e 'TEST_PG_DSN=postgres://test:test@127.0.0.1:5432/fc_ci_app?sslmode=disable' \
    -e 'TEST_MIGRATIONS_PG_DSN=postgres://test:test@127.0.0.1:5432/fc_ci_migrations?sslmode=disable' \
    -e 'TEST_STORE_DIRECT_DSN=postgres://test:test@127.0.0.1:5432/fc_ci_store?sslmode=disable' \
    -e POSTGRES_HOST=localhost -e POSTGRES_PORT=5432 -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test \
    -e REDIS_HOST=localhost -e REDIS_PORT=6379 \
    -v "$dir":/src -v "$GOC/mod":/gomod -v "$GOC/build":/gocache -w /src "$IMG" \
    sh -c 'go build ./... > /tmp/build.log 2>&1 || { echo "### go build falló"; tail -40 /tmp/build.log; }
           if [ -d scripts/testing/testdb ]; then   # migra fc_ci_app y fc_ci_store con el código del repo, como el CI
             go run ./scripts/testing/testdb > /tmp/testdb.log 2>&1 || { echo "### testdb falló"; tail -12 /tmp/testdb.log; echo "### fin testdb"; }
           fi
           if [ -f scripts/testing/start-ci-pooler.sh ] && command -v pgbouncer >/dev/null 2>&1 && mkdir -p /tmp/runner \
              && RUNNER_TEMP=/tmp/runner bash scripts/testing/start-ci-pooler.sh > /tmp/pooler.log 2>&1; then
             export WAMEOW_STORE_PROBE_DSN="postgres://test:test@127.0.0.1:16432/fc_ci_store?sslmode=disable"
           else echo "### sin pooler"; fi
           if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then export FC_REQUIRE_MEDIA_TOOLS=1; fi
           go test -json -p 1 -timeout 25m "$@" 2>/tmp/test.err; echo "### rc=$?"; tail -20 /tmp/test.err' sh "$@" \
    > "$out.raw" 2>&1 &
  wait $!; local drc=$?
  docker exec "$PG" pg_isready -q -h 127.0.0.1 -U test >/dev/null 2>&1; local pgvivo=$?
  docker exec "$RED" redis-cli ping 2>/dev/null | grep -q PONG; local redvivo=$?   # 14-nov (revisión): Redis también
  docker rm -fv "$RED" "$PG" >/dev/null 2>&1
  python3 - "$out.raw" "$out" "$out.det.json" <<'PY'
import json, sys
raw, tsv, det = sys.argv[1:4]
res, pk, nocomp, buf, guard, carr, cap = {}, {}, set(), {}, {}, {}, {}
EST = {"pass": "PASS", "fail": "FAIL", "skip": "SKIP"}
def anota(k, txt):
    b = buf.setdefault(k, [])
    b.append(txt.rstrip("\n"))
    if len(b) > 240:
        del b[80:160]          # se queda con el principio (la carrera se anuncia ahí) y el final (la aserción)
for l in open(raw, errors="replace"):
    if not l.startswith("{"):
        continue
    try:
        e = json.loads(l)
    except Exception:
        continue
    a, pkg, test = e.get("Action"), e.get("Package") or "?", e.get("Test")
    if a in ("build-output", "build-fail"):
        ip = (e.get("ImportPath") or "?").split(" ")[0]
        if a == "build-fail":
            nocomp.add(ip)
        else:
            anota(f"{ip}::[paquete]", e.get("Output") or "")
        continue
    k = f"{pkg}::{test}" if test else f"{pkg}::[paquete]"
    if a == "output":
        txt = e.get("Output") or ""
        anota(k, txt)
        # El informe del detector de carreras sale por stderr y puede quedar anotado en otro test: se guarda por paquete.
        if "WARNING: DATA RACE" in txt and len(carr.setdefault(pkg, [])) < 2:
            carr[pkg].append([]); cap[pkg] = 30
        if cap.get(pkg, 0) > 0:
            carr[pkg][-1].append(txt.rstrip("\n")); cap[pkg] -= 1
        continue
    if a not in ("pass", "fail", "skip"):
        continue
    if test:
        if res.get(k) != "fail":   # con -count>1 manda el rojo
            res[k] = a
        if a == "pass":
            buf.pop(k, None)
        else:
            guard[k] = buf.pop(k, []) + guard.get(k, [])
    else:
        pk[pkg] = "fail" if "fail" in (a, pk.get(pkg)) else a
        if a == "fail" and e.get("FailedBuild"):
            nocomp.add(pkg)
# Paquete en rojo sin ningún test en rojo: no compila, TestMain, pánico fuera de un test, timeout o carrera al cerrar.
# (Antes se anotaba SIEMPRE que el paquete fallaba: un paquete que ya estaba rojo en la base tapaba esos casos.)
con_rojo = {k.split("::")[0] for k, a in res.items() if a == "fail"}
for pkg, a in pk.items():
    if (a == "fail" or pkg in nocomp) and pkg not in con_rojo:
        res[f"{pkg}::[paquete]"] = "fail"
        guard[f"{pkg}::[paquete]"] = buf.get(f"{pkg}::[paquete]", [])
for pkg in nocomp:
    pk.setdefault(pkg, "fail")
    if pkg not in con_rojo:
        res[f"{pkg}::[paquete]"] = "fail"
        guard.setdefault(f"{pkg}::[paquete]", buf.get(f"{pkg}::[paquete]", []))
d = {}
with open(tsv, "w") as f:
    for k, a in sorted(res.items()):
        o = guard.get(k, [])
        race = a == "fail" and any("race detected during execution of test" in x or "WARNING: DATA RACE" in x for x in o)
        f.write(EST[a] + "\t" + k + "\t" + ("RACE" if race else "") + "\n")
        if a == "fail":
            d[k] = {"race": race, "out": o}
            if race and not any("WARNING: DATA RACE" in x for x in o) and carr.get(k.split("::")[0]):
                d[k]["out"] = carr[k.split("::")[0]][0] + o
        elif a == "skip":
            m = [x.strip() for x in o if x.strip() and not x.lstrip().startswith(("--- ", "=== "))]
            d[k] = {"skip": (m[-1] if m else "")[:160]}
    for pkg in sorted(pk):
        f.write(f"PKG\t{pkg}\t\n")
    for pkg in sorted(nocomp):
        f.write(f"NOCOMP\t{pkg}\t\n")
json.dump(d, open(det, "w"))
PY
  # «FAIL> » delante (14-nov, revisión): entra en el digest del runner y gates_infra no busca INFRA_RE ahí (un error de
  # compilación que cita redisConnectionPool se tomaba por una falla del entorno). Lo que sí es del servidor (disco o
  # memoria) se dice aquí como falla del entorno, como antes.
  if grep -q '^### go build falló' "$out.raw"; then
    awk '/^### go build falló/ {p = 1; print; next} p && (/^### / || /^\{/) {exit} p' "$out.raw" | head -45 > "$out.build"
    sed 's/^/FAIL> /' "$out.build"
    grep -qiE 'no space left on device|cannot allocate memory' "$out.build" \
      && infra "go build: $(grep -iE -m1 'no space left on device|cannot allocate memory' "$out.build" | cut -c1-160)"
  fi
  grep -q '^### testdb falló' "$out.raw" && { : > "$out.testdb"; sed -n '/^### testdb falló/,/^### fin testdb/p' "$out.raw" | head -14; }
  if [ "$EXTRAS" = 1 ] && grep -q '^### sin pooler' "$out.raw"; then
    [ -f "$dir/scripts/testing/start-ci-pooler.sh" ] && nv "el pooler (PgBouncer) no arrancó: el test que lo necesita (WAMEOW_STORE_PROBE_DSN) no corrió"
  fi
  # Sin la marca «### rc=» el contenedor murió a medias (OOM, docker): lo que alcanzó a correr NO es un resultado; contarlo
  # daría verde con paquetes sin probar.
  rcgo=$(sed -n 's/^### rc=//p' "$out.raw" | tail -1)
  [ -n "$rcgo" ] || infra "el contenedor de Go murió antes de terminar (exit code $drc): $(grep -v '^{' "$out.raw" | tail -2 | tr '\n' ' ' | cut -c1-200)"
  if ! grep -q '^PKG' "$out"; then
    echo "go test no dejó resultados:"; tail -30 "$out.raw"; rm -f "$out.raw"; return 1
  fi
  if [ "$rcgo" != 0 ] && ! grep -q '^FAIL' "$out"; then   # go test en rojo sin ningún test ni paquete en rojo: que no pase por verde
    printf 'FAIL\t%s::[go test rc=%s]\t\n' "$MOD" "$rcgo" >> "$out"
    echo "go test salió con rc=$rcgo sin ningún test en rojo:"; sed -n '/^### rc=/,$p' "$out.raw" | tail -20
  fi
  rm -f "$out.raw"
  [ $pgvivo -eq 0 ] || infra_bd "PostgreSQL se cayó durante la corrida (los rojos de esta corrida no cuentan)"
  [ $redvivo -eq 0 ] || infra "el Redis de pruebas se cayó durante la corrida (los rojos de esta corrida no cuentan)"
}

detalle() {  # <tsv> <máx. tests> <líneas> <tope de líneas en total> <archivo con las claves>: la salida de cada test que falló,
             # con «FAIL> » delante para que entre en el digest del runner (y gates_infra no la lea: ver FUNAPI_ENT_RE).
             # 14-nov (revisión): ya no se filtra (le escondía al programador la línea del error) y respeta un tope de líneas.
  python3 - "$1.det.json" "$2" "$3" "$4" "$5" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); mx, nl, tope = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
claves = [x.strip() for x in open(sys.argv[5]) if x.strip()]
hojas = [k for k in claves if not any(o.startswith(k + "/") for o in claves)]   # el subtest, no el test que lo contiene
for k in hojas[:mx]:
    o = [x for x in ((d.get(k) or {}).get("out") or [])
         if x.strip() and not x.lstrip().startswith(("=== RUN", "=== PAUSE", "=== CONT", "=== NAME"))]
    if not o or tope < 2:
        continue
    i = next((j for j, x in enumerate(o) if "WARNING: DATA RACE" in x), None)
    # la carrera se anuncia al principio; la aserción, al final
    o = o[i:i + nl + 8][:tope - 1] if i is not None else o[-nl:][-(tope - 1):]
    print(f"FAIL> {k}:")
    for x in o:
        print("FAIL>   " + x[:170])
    tope -= 1 + len(o)
PY
}

linea_base() {  # <rutas de import...>: deja en $B el resultado de esos paquetes en el merge-base (solo los que falten en el caché)
  local p d faltan=() dirs=() pedidos=() aus=()
  for p in "$@"; do grep -qxF "PKG"$'\t'"$p"$'\t' "$B" 2>/dev/null || faltan+=("$p"); done
  [ ${#faltan[@]} -eq 0 ] && return 0
  base_wt || return 1
  for p in "${faltan[@]}"; do
    d="./${p#"$MOD"/}"; [ "$p" = "$MOD" ] && d="."
    if [ -d "$T/base/$d" ] && ls "$T/base/$d"/*.go >/dev/null 2>&1; then dirs+=("$d"); pedidos+=("$p"); else aus+=("$p"); fi
  done
  if [ ${#dirs[@]} -gt 0 ]; then
    correr "$T/base" "$T/base.tsv" -count=1 "${G_RACE[@]}" "${dirs[@]}" >/dev/null || return 1
    [ -e "$T/base.tsv.testdb" ] && return 1     # ni la base pudo migrar sus bases de test: no es una línea base sana
    for p in "${pedidos[@]}"; do grep -qxF "PKG"$'\t'"$p"$'\t' "$T/base.tsv" || return 1; done
  else : > "$T/base.tsv"; fi
  for p in "${aus[@]}"; do printf 'PKG\t%s\t\n' "$p" >> "$T/base.tsv"; done   # paquete que no existe en la base: 0 tests
  ( flock 9; cat "$T/base.tsv" >&9 ) 9>>"$B"
}
base_wt() {  # worktree del merge-base en $T/base (una vez por corrida; lo borra limpiar)
  [ -d "$T/base" ] && return 0
  git worktree add -q --detach "$T/base" "$MB" >/dev/null 2>&1 || { echo "no pude armar la base"; return 1; }
}

saltados() {  # <tsv> <rutas de import de los paquetes tocados... | "*">: [no-verificado] con los tests saltados en esos paquetes
  local tsv="$1"; shift
  [ $# -gt 0 ] || return 0
  python3 - "$tsv" "$@" <<'PY' >> "$NVF"
import json, os, re, sys
ENT = re.compile(os.environ["FUNAPI_ENT_RE"], re.I | re.M)
tsv, tocados = sys.argv[1], set(sys.argv[2:])
d = json.load(open(tsv + ".det.json"))
sk = [l.split("\t")[1] for l in open(tsv) if l.startswith("SKIP\t")]
sk = [k for k in sk if "*" in tocados or k.split("::")[0] in tocados]
if sk:
    ej = []
    for k in sk[:3]:
        motivo = (d.get(k) or {}).get("skip", "")
        motivo = "" if ENT.search(motivo) else motivo
        ej.append(k.split("::", 1)[1] + (f" «{motivo[:90]}»" if motivo else ""))
    print(f"[no-verificado] {len(sk)} tests saltados en los paquetes tocados (ej.: {'; '.join(ej)})")
PY
}

# ---------------------------------------------------------------- lint (14-nov)
lintc() {  # <dir> <dir-salida> <dirs para vet/golangci ("" = ninguno)> <archivos .go...>: gofmt, goimports, go vet y golangci-lint
           # con el Go del job de lint del CI; deja en <dir-salida> un archivo por herramienta y `estado` con sus códigos.
  local dir="$1" od="$2" ld="$3"; shift 3
  mkdir -p "$od"
  docker run --rm --name "$LCONT" --cpuset-cpus "$CPUSET" --memory 6g -u "$(id -u):$(id -g)" \
    -e HOME=/tmp -e GOTOOLCHAIN=local -e GOFLAGS=-mod=readonly -e GOMODCACHE=/gomod -e GOCACHE=/gocache -e GOLANGCI_LINT_CACHE=/lintcache \
    -e "LINT_DIRS=$ld" -e "GI=/gobin/goimports-$GOIMPORTS_V" -e "GIV=$GOIMPORTS_V" -e "MOD=$MOD" \
    -v "$dir":/src:ro -v "$GOC/mod":/gomod -v "$GOC/build":/gocache -v "$GOC/lint":/lintcache -v "$GOC/bin":/gobin -v "$od":/out \
    -w /src "$LINT_IMG" sh -c '
      gofmt -l "$@" > /out/gofmt 2> /out/gofmt.err; echo "gofmt=$?" >> /out/estado
      if [ ! -x "$GI" ]; then   # una vez: queda en el caché del host
        GOBIN=/tmp/gi GOFLAGS= go install "golang.org/x/tools/cmd/goimports@$GIV" > /out/goimports.inst 2>&1 \
          && cp /tmp/gi/goimports "$GI.$$" && mv "$GI.$$" "$GI"
      fi
      if [ -x "$GI" ]; then "$GI" -local "$MOD" -l "$@" > /out/goimports 2> /out/goimports.err; echo "goimports=$?" >> /out/estado
      else echo "goimports=127" >> /out/estado; fi
      if [ -n "$LINT_DIRS" ]; then
        go vet $LINT_DIRS > /out/vet 2>&1; echo "vet=$?" >> /out/estado
        golangci-lint run --timeout 20m --output.json.path /out/golangci.json $LINT_DIRS > /out/golangci.log 2>&1; echo "golangci=$?" >> /out/estado
      fi
      # pre-commit go-mod-tidy (con el Go del job de lint, como el CI). -diff no escribe: /src va de solo lectura.
      [ -f go.mod ] && { GOFLAGS= go mod tidy -diff > /out/tidy 2> /out/tidy.err; echo "tidy=$?" >> /out/estado; }' sh "$@" > "$od/docker.log" 2>&1 &
  wait $!
}
lintcmp() {  # <salida HEAD> <salida base | ""> : «NEW\t…» por hallazgo nuevo, «OLD\tN» los que ya estaban, «NV\t…» lo que no corrió
  python3 - "$1" "$2" <<'PY'
import collections, json, os, re, sys
def carga(d):
    r, nv = [], []
    lee = lambda n: open(os.path.join(d, n), errors="replace").read().splitlines() if os.path.isfile(os.path.join(d, n)) else []
    if not os.path.isfile(os.path.join(d, "estado")):
        return r, ["el contenedor de lint no arrancó: " + " ".join(lee("docker.log")[-2:])[:160]]
    est = dict(l.split("=", 1) for l in lee("estado") if "=" in l)
    pos = re.compile(r"^(?:vet: )?(?:\./)?(\S+?\.go):(\d+)(?::\d+)?: (.+)$")
    for herr, txt in (("gofmt", "sin formatear (gofmt -l)"), ("goimports", "imports sin ordenar (goimports -local … -l)")):
        if herr == "goimports" and est.get(herr) == "127":
            nv.append("goimports: no está en el caché y no se pudo instalar (" + " ".join(lee("goimports.inst")[-1:])[:120] + ")")
            continue
        for f in lee(herr):
            if f.strip():
                r.append((herr, f.strip(), txt, f"{f.strip()}: {txt}"))
        if est.get(herr) not in ("0", None):       # no pudo leer el archivo: error de sintaxis
            for l in lee(herr + ".err")[:5]:
                m = pos.match(l)
                r.append((herr, m.group(1), m.group(3), l) if m else (herr, "?", l, l))
    if "vet" in est:
        n0 = len(r)
        for l in lee("vet"):
            m = pos.match(l)
            if m:
                r.append(("go vet", m.group(1), m.group(3), l.strip()))
        if est["vet"] != "0" and len(r) == n0:
            nv.append("go vet no pudo correr: " + " ".join(x for x in lee("vet") if not x.startswith("#"))[:160])
    if "golangci" in est:
        try:
            iss = (json.load(open(os.path.join(d, "golangci.json"))).get("Issues") or []) if est["golangci"] in ("0", "1") else None
        except Exception:
            iss = None
        if iss is None:
            nv.append(f"golangci-lint no pudo correr (rc={est['golangci']}): " + " ".join(lee("golangci.log")[-2:])[:160])
        for i in iss or []:
            p = i.get("Pos") or {}
            r.append(("golangci-lint", p.get("Filename", "?"), f'{i.get("Text", "")} ({i.get("FromLinter", "?")})',
                      f'{p.get("Filename", "?")}:{p.get("Line", 0)}: {i.get("Text", "")} ({i.get("FromLinter", "?")})'))
    if "tidy" in est:
        dif = [l for l in lee("tidy") if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        if dif:
            r.append(("go mod tidy", "go.mod", "go.mod/go.sum no quedan como los deja `go mod tidy` (pre-commit go-mod-tidy)",
                      "go.mod/go.sum no quedan como los deja `go mod tidy` (pre-commit go-mod-tidy): " + " | ".join(dif[:4])[:200]))
        elif est["tidy"] != "0":
            nv.append("go mod tidy (pre-commit go-mod-tidy) no pudo correr: " + " ".join(lee("tidy.err")[-2:])[:160])
    return r, nv
clave = lambda x: (x[0], x[1], re.sub(r":\d+(:\d+)?", "", x[2]))
head, nv = carga(sys.argv[1])
viejo = collections.Counter()
if sys.argv[2]:
    base, nvb = carga(sys.argv[2])
    viejo = collections.Counter(clave(x) for x in base)
    if nvb and head:
        nv.append("no pude comparar el lint con la base (" + nvb[0][:100] + "): los hallazgos se cuentan todos como nuevos")
ya = 0
for x in head:
    if viejo[clave(x)] > 0:
        viejo[clave(x)] -= 1; ya += 1
    else:
        print(f"NEW\t{x[0]}: {x[3][:300]}")
print(f"OLD\t{ya}")
for x in dict.fromkeys(nv):
    print(f"NV\t{x}")
PY
}
lint() {  # carril de lint sobre lo cambiado. Deja LINT_RC=1 si hay hallazgos NUEVOS respecto de la base.
  LINT_RC=0
  [ $OFF -eq 1 ] && [ "$SCOPE" != "lint" ] && return 0
  local c f d gf=() ld="" anid="" esp="" L="$T/lint" r n
  c=$(cambios)
  # Hooks de pre-commit del repo que no dependen de Go: espacios al final (no en markdown) y fin de archivo. `git diff --check`
  # solo mira líneas agregadas, así que lo que marca es nuevo por construcción.
  esp=$(git -c core.whitespace=blank-at-eol,blank-at-eof,-space-before-tab diff --check "$MB" -- . ':(exclude)*.md' ':(exclude)LICENSE' \
        ':(exclude)manager-funnelchat/generated' ':(exclude).kiro' 2>/dev/null | grep -E '^[^+-].*:[0-9]+: ' | head -20)
  while read -r f; do
    [ -f "$f" ] && [ -s "$f" ] && grep -Iq . "$f" 2>/dev/null || continue
    case "$f" in LICENSE|manager-funnelchat/generated/*) continue ;; esac
    if [ -n "$(tail -c1 "$f")" ] && { ! git cat-file -e "$MB:$f" 2>/dev/null || [ -z "$(git show "$MB:$f" 2>/dev/null | tail -c1)" ]; }; then
      esp+=$'\n'"$f: no termina en salto de línea"
    fi
  done <<< "$c"
  esp=$(echo "$esp" | grep . || true)
  while read -r f; do
    [ -f "$f" ] || continue
    gf+=("$f"); d=$(dirname "$f"); r="$d"
    while [ "$r" != "." ] && [ ! -f "$r/go.mod" ]; do r=$(dirname "$r"); done    # módulo Go anidado (deploy/…): fuera de ./...
    [ "$d" = "." ] || d="./$d"
    if [ "$r" != "." ]; then anid="$r"; else case " $ld " in *" $d "*) ;; *) ld+=" $d" ;; esac; fi
  done < <(echo "$c" | grep -E '\.go$')
  [ -n "$anid" ] && nv "el cambio toca el módulo Go anidado $anid: sus tests, go vet y golangci-lint no corren en este entorno"
  # Hooks de beeper/pre-commit-go del repo: zerolog-ban-msgf (en main solo hay .Msgf( en líneas marcadas con
  # `// zerolog-allow-msgf`) y zerolog-use-stringer (aquí solo el caso simple `.Str("k", v.String())`: el patrón exacto del
  # hook no está a mano y en main no hay ninguno así). Nuevo = más usos que en la base, por archivo.
  local zl="" nh nb
  for f in "${gf[@]}"; do
    nh=$(grep -E '\.Msgf\(' "$f" 2>/dev/null | grep -vc 'zerolog-allow-msgf'); nb=$(git show "$MB:$f" 2>/dev/null | grep -E '\.Msgf\(' | grep -vc 'zerolog-allow-msgf')
    [ "${nh:-0}" -gt "${nb:-0}" ] && zl+="${zl:+$'\n'}zerolog-ban-msgf: $f: $(( nh - nb )) uso(s) nuevo(s) de .Msgf( (el repo lo prohíbe: .Msg() con campos .Str/.Int/.Err)"
    nh=$(grep -cE '\.Str\("[^"]*", [A-Za-z_][A-Za-z0-9_]*\.String\(\)\)' "$f" 2>/dev/null); nb=$(git show "$MB:$f" 2>/dev/null | grep -cE '\.Str\("[^"]*", [A-Za-z_][A-Za-z0-9_]*\.String\(\)\)')
    [ "${nh:-0}" -gt "${nb:-0}" ] && zl+="${zl:+$'\n'}zerolog-use-stringer: $f: $(( nh - nb )) uso(s) nuevo(s) de .Str(\"…\", x.String()) (usa .Stringer(\"…\", x))"
  done
  # pre-commit check-yaml (--allow-multiple-documents) con PyYAML del host; un YAML que ya no cargaba en la base no cuenta.
  local yml
  yml=$(echo "$c" | grep -E '\.ya?ml$' | while read -r f; do [ -f "$f" ] && echo "$f"; done)
  if [ -n "$yml" ]; then
    while IFS=$'\t' read -r r f; do
      case "$r" in NEW) zl+="${zl:+$'\n'}check-yaml: $f" ;; NV) nv "$f" ;; esac
    done < <(echo "$yml" | python3 -c '
import subprocess, sys
try:
    import yaml
except ImportError:
    print("NV\tcheck-yaml (pre-commit) no corrió: falta PyYAML en el host"); sys.exit()
def error(txt):
    try:
        for _ in yaml.safe_load_all(txt):
            pass
    except yaml.YAMLError as e:
        return " ".join(str(e).split())[:160]
for f in filter(None, map(str.strip, sys.stdin)):
    e = error(open(f, errors="replace").read())
    if not e:
        continue
    b = subprocess.run(["git", "show", sys.argv[1] + ":" + f], capture_output=True, text=True, errors="replace")
    if b.returncode == 0 and error(b.stdout):
        continue
    print(f"NEW\t{f}: YAML inválido ({e})")' "$MB")
  fi
  local nuevos="" viejos=0 sal
  if [ ${#gf[@]} -gt 0 ]; then
    if ! docker image inspect "$LINT_IMG" >/dev/null 2>&1; then
      nv "lint (gofmt, goimports, go vet, golangci-lint): falta la imagen $LINT_IMG"
    else
      lintc "$WT" "$L/head" "${ld# }" "${gf[@]}"
      sal=$(lintcmp "$L/head" "")
      if echo "$sal" | grep -q '^NEW'; then   # hay hallazgos: se separan los que ya estaban en la base
        if base_wt; then
          local bf=() bd=""
          for f in "${gf[@]}"; do [ -f "$T/base/$f" ] && bf+=("$f"); done
          for d in $ld; do [ -d "$T/base/$d" ] && ls "$T/base/$d"/*.go >/dev/null 2>&1 && bd+=" $d"; done
          if [ ${#bf[@]} -gt 0 ]; then lintc "$T/base" "$L/base" "${bd# }" "${bf[@]}"; sal=$(lintcmp "$L/head" "$L/base"); fi
        fi
      fi
      nuevos=$(echo "$sal" | sed -n 's/^NEW\t//p'); viejos=$(echo "$sal" | sed -n 's/^OLD\t//p')
      while read -r r; do [ -n "$r" ] && nv "lint: $r"; done < <(echo "$sal" | sed -n 's/^NV\t//p')
    fi
  fi
  [ -n "$esp" ] && nuevos+="${nuevos:+$'\n'}$(echo "$esp" | sed 's/^/pre-commit (espacios al final \/ fin de archivo): /')"
  [ -n "$zl" ] && nuevos+="${nuevos:+$'\n'}$(echo "$zl" | sed 's/^/pre-commit /')"
  n=$(echo "$nuevos" | grep -c . || true)
  if [ "$n" -gt 0 ]; then
    LINT_RC=1
    echo "LINT: $n hallazgo(s) NUEVOS respecto de la base (el CI de fun-api los rechaza):"
    echo "$nuevos" | head -30 | sed 's/^/FAIL lint /'
  else
    [ ${#gf[@]} -gt 0 ] && echo "LINT: sin hallazgos nuevos en ${#gf[@]} archivo(s) .go cambiados (gofmt, goimports, go vet, golangci-lint, go mod tidy, pre-commit)$([ "${viejos:-0}" -gt 0 ] 2>/dev/null && echo "; $viejos hallazgo(s) ya estaban en la base")"
  fi
  return 0
}
no_cubierto() {  # lo que el cambio toca y este entorno no sabe probar (el CI sí lo corre)
  local c; c=$(cambios)
  echo "$c" | grep -q '^manager-funnelchat/' && nv "el cambio toca manager-funnelchat/: sus tests y chequeos (bun test, eslint, tsc, prisma) no corren en este entorno"
  echo "$c" | grep -qE '^(deploy|scripts|workflow-support)/' && nv "el cambio toca deploy/, scripts/ o workflow-support/: sus pruebas del CI (unittest de Python, promtool, terraform, scripts de DLQ) no corren en este entorno"
  return 0
}

OFF=0; [ -e "$HOME/pipeline/state/alcance-completo-off" ] && OFF=1
G_RACE=(-race); [ $OFF -eq 1 ] && G_RACE=()
HEAD_TSV="$T/head.tsv"
if [ "$SCOPE" = "lint" ]; then
  lint; no_cubierto; salir $LINT_RC
fi
if [ "$SCOPE" = "puntual" ]; then
  [ $# -gt 0 ] || { echo "uso: fun-api.sh <worktree> <base> puntual dir/x_test.go [...]"; exit 2; }
  mapfile -t PK < <(printf '%s\n' "$@" | xargs -r -n1 dirname | sort -u | sed 's#^#./#; s#^\./\.$#.#')
  SOLO=()
  if [ "${PUNTUAL_SOLO_ARCHIVOS:-0}" = 1 ]; then   # fail-to-pass y run-tests: solo los tests declarados en esos archivos
    N=$(for f in "$@"; do [ -f "$f" ] && sed -nE 's/^func ((Test|Fuzz|Example)[A-Za-z0-9_]*)\(.*/\1/p' "$f"; done | grep -vx TestMain | sort -u | paste -sd'|')
    [ -n "$N" ] && SOLO=(-run "^($N)\$")
  fi
  correr "$WT" "$HEAD_TSV" -count=1 "${G_RACE[@]}" "${SOLO[@]}" "${PK[@]}" || salir 2
  NC=$(grep -c ^NOCOMP "$HEAD_TSV"); FP=$(grep ^FAIL "$HEAD_TSV" | cut -f2 | grep -c '::\[paquete\]$'); FT=$(( $(grep -c ^FAIL "$HEAD_TSV") - FP ))
  echo "$REPO (puntual$([ ${#G_RACE[@]} -gt 0 ] && echo ", -race")): $(grep -c ^PASS "$HEAD_TSV") pasan, $(grep -c ^FAIL "$HEAD_TSV") fallan, $(grep -c ^SKIP "$HEAD_TSV") saltados"
  # Línea estable para fail-to-pass.sh y run-tests.sh: distingue el test que falla del paquete que no compila.
  echo "RESULTADO puntual: pasan=$(grep -c ^PASS "$HEAD_TSV") fallan_test=$FT fallan_paquete=$FP no_compila=$NC saltados=$(grep -c ^SKIP "$HEAD_TSV")"
  grep ^NOCOMP "$HEAD_TSV" | cut -f2 | sed 's/^/NO COMPILA: /' | head -10
  grep ^FAIL "$HEAD_TSV" | awk -F'\t' '{print $1 "\t" $2 ($3 == "RACE" ? "\t[carrera de datos: -race]" : "")}' | head -40
  grep ^FAIL "$HEAD_TSV" | cut -f2 > "$T/claves"; detalle "$HEAD_TSV" 6 20 999 "$T/claves"
  saltados "$HEAD_TSV" "*"
  ! grep -q ^FAIL "$HEAD_TSV"; salir $?
fi
[ "$SCOPE" = "full" ] && [ "${FUNAPI_RACE_FULL:-1}" != 1 ] && G_RACE=()
V="r1"; [ ${#G_RACE[@]} -eq 0 ] && V="r0"
mapfile -t PK < <(paquetes)
mapfile -t TOC < <(paquetes affected | while read -r d; do if [ "$d" = "./..." ]; then echo "*"; else imp "$d"; fi; done)
no_cubierto
if [ ${#PK[@]} -eq 0 ]; then
  echo "$REPO: el cambio no toca código Go: no hay tests que correr"
  lint; salir $LINT_RC
fi
correr "$WT" "$HEAD_TSV" -count=1 "${G_RACE[@]}" "${PK[@]}" || salir 1
[ "$SCOPE" = "full" ] && [ ${#G_RACE[@]} -eq 0 ] && [ $OFF -eq 0 ] && nv "la suite completa corrió sin -race (FUNAPI_RACE_FULL=0): las carreras de datos solo se buscaron en los paquetes tocados"
# Línea base: solo los paquetes que hacen falta. affected = los que corrieron (sirve también para avisar de tests que ya no
# corren o que ahora se saltan); full = solo los que tienen algún rojo o algún saltado (con todo en verde y sin saltos no hay
# nada que separar). Antes era SIEMPRE la suite completa del merge-base: con PostgreSQL y -race eso es otra suite entera por
# cada sha de main.
B="$CACHE/$REPO-$ENT$V-$MB.tsv"
if [ "$SCOPE" = "full" ]; then mapfile -t NEC < <(grep -E '^(FAIL|SKIP)' "$HEAD_TSV" | cut -f2 | sed 's/::.*//' | sort -u)
else mapfile -t NEC < <(grep ^PKG "$HEAD_TSV" | cut -f2); fi
if [ ${#NEC[@]} -gt 0 ] && ! linea_base "${NEC[@]}"; then
  echo "[fun-api] la corrida de la línea base no fue sana: no la cacheo y no puedo separar regresiones de rojos previos (sin linea base para ${MB:0:9})"
  salir 1
fi
[ -e "$B" ] || B=/dev/null      # full con todo en verde: no hizo falta ninguna línea base
NEWFAIL=$(comm -23 <(grep ^FAIL "$HEAD_TSV" | cut -f2 | sort) <(grep ^FAIL "$B" | cut -f2 | sort))
# Una carrera de datos no sale en todas las corridas: antes de contarla como regresión se repite 3 veces ese test en la base
# con -race. Si ahí también aparece, ya estaba (aviso, no rojo).
YA=""
CARR=$(comm -12 <(echo "$NEWFAIL" | grep . | sort) <(awk -F'\t' '$1 == "FAIL" && $3 == "RACE" {print $2}' "$HEAD_TSV" | sort))
if [ -n "$CARR" ] && base_wt; then
  mapfile -t CD < <(echo "$CARR" | sed 's/::.*//' | sort -u | while read -r p; do d="./${p#"$MOD"/}"; [ "$p" = "$MOD" ] && d="."; [ -d "$T/base/$d" ] && echo "$d"; done)
  CR=(); echo "$CARR" | grep -q '::\[paquete\]$' || CR=(-run "^($(echo "$CARR" | sed 's/.*:://; s#/.*##' | sort -u | paste -sd'|'))\$")
  if [ ${#CD[@]} -gt 0 ] && correr "$T/base" "$T/carr.tsv" -count=3 -race "${CR[@]}" "${CD[@]}" >/dev/null; then
    YA=$(comm -12 <(echo "$CARR" | sort) <(grep ^FAIL "$T/carr.tsv" | cut -f2 | sort))
    [ -n "$YA" ] && NEWFAIL=$(comm -23 <(echo "$NEWFAIL" | sort) <(echo "$YA" | sort))
  fi
fi
# Tests que pasaban en la base y ya no corren, en los paquetes que se corrieron y están en el caché (solo aviso: el PR pudo
# borrarlos o renombrarlos; el CI solo exige que corra lo que existe)
PKGS_CORRIDOS=$(comm -12 <(grep ^PKG "$HEAD_TSV" | cut -f2 | sort -u) <(grep ^PKG "$B" | cut -f2 | sort -u))
BPASS=$(grep ^PASS "$B" | cut -f2 | grep -F -f <(echo "$PKGS_CORRIDOS" | grep . | sed 's/$/::/') | sort -u)
GONE=$(comm -23 <(echo "$BPASS" | grep .) <(grep -E '^(PASS|FAIL|SKIP)' "$HEAD_TSV" | cut -f2 | sort -u))
# 14-nov: saltados que en la base no se saltaban (tests nuevos con t.Skip, o viejos que el cambio apagó). El paso «Reject
# missing or skipped required tests» del CI (scripts/testing/audit-go-tests.py) rechaza todo test o subtest saltado que no
# esté declarado como deuda en ese script; main pasa ese paso, así que lo que se salta en la base es justo esa deuda.
# Antes era un aviso («ahora se SALTAN») y el PR caía en el CI. Con el interruptor puesto vuelve a ser solo aviso.
NEWSKIP=$(comm -23 <(grep ^SKIP "$HEAD_TSV" | cut -f2 | sort -u) <(grep ^SKIP "$B" | cut -f2 | sort -u))
# 14-nov (revisión): de un gate en rojo, gates.sh muestra solo las últimas 40 líneas (más las que calzan con su grep). Con
# unos 6 tests en rojo, el detalle de 3 dejaba fuera la cuenta y los primeros nombres de la lista. Lo de arriba del detalle
# y los avisos van primero a archivos para medirlos, y el detalle usa solo las líneas que sobran (mínimo 4).
RC=0
{
echo "$REPO ($SCOPE, $(grep -c ^PKG "$HEAD_TSV") paquete(s)$([ ${#G_RACE[@]} -gt 0 ] && echo ", -race")): $(grep -c ^PASS "$HEAD_TSV") pasan, $(grep -c ^FAIL "$HEAD_TSV") fallan, $(grep -c ^SKIP "$HEAD_TSV") saltados | en la base fallaban $(grep -c ^FAIL "$B") de $(grep -cE '^(PASS|FAIL|SKIP)' "$B") ($(grep -c ^PKG "$B") paquete(s) en la línea base)"
if [ -n "$NEWFAIL" ]; then
  echo "REGRESIONES o tests nuevos en rojo:"
  echo "$NEWFAIL" | head -40 | while read -r k; do
    echo "FAIL  $k$(awk -F'\t' -v k="$k" '$1 == "FAIL" && $2 == k && $3 == "RACE" {printf "  [carrera de datos: solo con -race]"}' "$HEAD_TSV")"
  done
  RC=1
fi
if [ -n "$NEWSKIP" ] && [ $OFF -eq 0 ]; then
  echo "SALTADOS nuevos (el CI los rechaza: scripts/testing/audit-go-tests.py solo admite los saltos declarados como deuda ahí):"
  echo "$NEWSKIP" > "$T/claves"
  python3 - "$HEAD_TSV.det.json" "$T/claves" <<'PY'
import json, os, re, sys
# el motivo del t.Skip va en una línea FAIL: si parece una falla del ENTORNO (p. ej. «requires a Redis connection»), INFRA_RE
# del runner tomaría este rojo por el entorno y la tarjeta esperaría en vez de volver al programador (lección B92)
ENT = re.compile(os.environ["FUNAPI_ENT_RE"], re.I | re.M)
d = json.load(open(sys.argv[1]))
for k in [x.strip() for x in open(sys.argv[2]) if x.strip()][:20]:
    m = (d.get(k) or {}).get("skip", "")
    m = "" if ENT.search(m) else m
    print(f"FAIL  {k}  [saltado" + (f": «{m[:120]}»" if m else "") + "]")
PY
  RC=1
fi
if [ -e "$HEAD_TSV.testdb" ]; then
  echo "FAIL  scripts/testing/testdb no pudo migrar las bases de test con este cambio (arriba está su salida): el CI se detiene ahí"; RC=1
fi
lint; [ $LINT_RC -ne 0 ] && RC=1
} > "$T/arriba"
{   # los nombres van con «aviso> » delante: el runner no busca INFRA_RE en esas líneas (ver FUNAPI_ENT_RE)
if [ -n "$YA" ]; then
  echo "aviso: $(echo "$YA" | grep -c .) carrera(s) de datos que también salen en la base con -race (no son del cambio):"; echo "$YA" | head -5 | sed 's/^/aviso> /'
fi
if [ -n "$GONE" ]; then
  echo "aviso: $(echo "$GONE" | grep -c .) tests que pasaban en la base ya no corren (revisar si el cambio los borró o apagó):"
  echo "$GONE" | head -10 | sed 's/^/aviso> /'
fi
if [ -n "$NEWSKIP" ] && [ $OFF -eq 1 ]; then
  echo "aviso: $(echo "$NEWSKIP" | grep -c .) tests se SALTAN y en la base no:"; echo "$NEWSKIP" | head -10 | sed 's/^/aviso> /'
fi
} > "$T/avisos"
saltados "$HEAD_TSV" "${TOC[@]}"
cat "$T/arriba"
if [ -n "$NEWFAIL" ]; then
  echo "$NEWFAIL" > "$T/claves"
  TOPE=$(( 40 - $(wc -l < "$T/arriba") - $(wc -l < "$T/avisos") - $(awk '!v[$0]++' "$NVF" | wc -l) ))
  detalle "$HEAD_TSV" 3 10 $(( TOPE < 4 ? 4 : TOPE )) "$T/claves"
fi
cat "$T/avisos"
salir $RC
