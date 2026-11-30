#!/usr/bin/env bash
# Tests de wha-link (redirector público de enlaces de WhatsApp, Laravel 11 en Vapor). Variante de wapi.sh.
# Uso (lo llama gates.sh): wha-link.sh <worktree> <base> <affected|full>
#      prueba puntual (programador, fail-to-pass.sh): wha-link.sh <worktree> <base> puntual tests/Feature/XTest.php [...]
# MODO_PUNTUAL: con archivos de test corre solo esos en HEAD, sin línea base; sale 1 si alguno falla y 2 si no pudo correr
# (fail-to-pass.sh busca esta marca para usar el hook).
# 22-oct (Juan suma wha-link al alcance de Fischer): phpunit.xml apunta las tres conexiones (mysql, users, contacts) a UNA
# base «testing» en MySQL (los tests crean ahí las tablas de accounts y conversations que solo se leen). sqlite no sirve: las
# migraciones y las conexiones users/contacts son mysql. Se usa una base efímera en fc-mysql por corrida (como wapi) y se
# pasan por env las tres conexiones (phpunit.xml no las fuerza, el env del contenedor le gana). Solo cuentan REGRESIONES:
# la misma suite se corre en el merge-base (cacheada por sha). main arrastra rojos viejos (PR #68 de dev-horacio los ataca).
set -uo pipefail
WT="$(cd "$1" && pwd)" || exit 2; BASE="$2"; SCOPE="${3:-affected}"; shift 3 2>/dev/null || shift $#
REPO=wha-link
cd "$WT" || exit 2
# 17-nov (plan v3 §4.4): en el monorepo se corre desde apps/whalinks y el worktree de la base es el monorepo entero: la app de
# la base está en «$T/base/apps/whalinks/» (prefijo vacío en el repo viejo)
P=$(git rev-parse --show-prefix 2>/dev/null)
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || git rev-parse "$BASE")
CACHE="$HOME/pipeline/baselines"; mkdir -p "$CACHE" "$HOME/.cache/composer-php"
IMG=$(docker inspect fc-accounts --format '{{.Config.Image}}' 2>/dev/null)
[ -n "$IMG" ] || { echo "no encuentro la imagen PHP (fc-accounts)"; exit 2; }

PW=$(docker inspect fc-mysql --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^MYSQL_ROOT_PASSWORD=//p')
[ -n "$PW" ] || { echo "no encuentro la clave de fc-mysql"; exit 2; }
DB="whalink_t_$$"
mysql_root() { docker exec -e MYSQL_PWD="$PW" fc-mysql mysql -uroot -e "$1"; }
T=""
CONT="whalink_t_$$"   # 22-oct (revisión): nombre fijo del contenedor para poder matarlo si cortan la corrida
VITE_MAL=0            # 1 si la última corrida no pudo compilar los assets de Vite
limpiar() {  # contenedor, base de test y worktree de la línea base, también si cortan la corrida (timeout del runner)
  docker rm -fv "$CONT" >/dev/null 2>&1   # sin esto el phpunit seguía corriendo contra una base ya borrada (23-nov: -v, sin volúmenes colgados)
  mysql_root "DROP DATABASE IF EXISTS \`$DB\`" >/dev/null 2>&1
  [ -n "$T" ] && { git worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"; }
}
trap limpiar EXIT
trap 'exit 143' TERM INT HUP
DBENV=(-e APP_ENV=testing -e "APP_KEY=base64:$(head -c 32 /dev/urandom | base64)"
       -e DB_CONNECTION=mysql -e DB_HOST=fc-mysql -e DB_PORT=3306 -e "DB_DATABASE=$DB" -e DB_USERNAME=root -e "DB_PASSWORD=$PW"
       -e DB_HOST_USER=fc-mysql -e DB_PORT_USER=3306 -e "DB_DATABASE_USER=$DB" -e DB_USERNAME_USER=root -e "DB_PASSWORD_USER=$PW"
       -e DB_HOST_CONTACTS=fc-mysql -e DB_PORT_CONTACTS=3306 -e "DB_DATABASE_CONTACTS=$DB" -e DB_USERNAME_CONTACTS=root
       -e "DB_PASSWORD_CONTACTS=$PW")

correr() {  # <dir> <tsv-salida> [archivos de test]: base limpia + composer install + phpunit con junit; escribe PASS/FAIL por test
  local dir="$1" out="$2"; shift 2
  # 22-oct: las vistas usan @vite y sin public/build/manifest.json 140 de 387 tests daban «Vite manifest not found» (en HEAD
  # y en la base: tapaba justo las páginas públicas, donde están los bugs de seguridad). Se compilan los assets con el node
  # del VPS (public/build y node_modules están en .gitignore). Si falla, se sigue: esos tests quedan rojos en las dos corridas.
  # 22-oct (revisión): se compila SIEMPRE (tarda ~3 s). Antes solo si faltaba el manifest, y en las rondas siguientes del mismo
  # worktree (o en fail-to-pass, con el código de la base) se testeaba contra assets viejos. npm ci solo si falta node_modules
  # o cambió package-lock.json. Si no compila queda VITE_MAL=1: la línea base no se cachea y el modo puntual sale 2.
  VITE_MAL=0
  if [ -f "$dir/package.json" ]; then
    local lock; lock=$(sha1sum "$dir/package-lock.json" 2>/dev/null | cut -c1-40)
    (cd "$dir" && { [ -d node_modules ] && [ "$(cat node_modules/.sello-fischer 2>/dev/null)" = "$lock" ] \
                    || { { npm ci --silent --no-audit --no-fund || npm install --silent --no-audit --no-fund; } \
                         && echo "$lock" > node_modules/.sello-fischer; }; } \
                  && rm -rf public/build && npm run -s build) >/tmp/whalink-vite-$$.log 2>&1 \
      || { VITE_MAL=1; echo "[wha-link] no pude compilar los assets de Vite (sigo):"; tail -5 /tmp/whalink-vite-$$.log; }
    rm -f /tmp/whalink-vite-$$.log
  fi
  # base nueva en cada corrida: los tests crean tablas a mano (custom_domains, contacts, users) que RefreshDatabase no siempre borra
  mysql_root "DROP DATABASE IF EXISTS \`$DB\`; CREATE DATABASE \`$DB\`" || { echo "no pude crear la base de test"; return 90; }
  docker run --rm --name "$CONT" --cpus 1.5 --memory 2g --network fc-shared-net --entrypoint sh -u "$(id -u):$(id -g)" \
    -e HOME=/tmp -e COMPOSER_HOME=/tmp/composer -e COMPOSER_CACHE_DIR=/cache -e "FILTRO=$*" -e "PUNTUAL=${PUNTUAL:-}" "${DBENV[@]}" \
    -v "$dir":/app -v "$HOME/.cache/composer-php":/cache -w /app "$IMG" -c \
    'composer install -q --no-interaction --no-progress --prefer-dist >/tmp/ci.log 2>&1 || { tail -20 /tmp/ci.log; exit 90; }
     php artisan config:clear -q >/dev/null 2>&1
     vendor/bin/phpunit --log-junit /app/.junit-fischer.xml $FILTRO >/tmp/pu.log 2>&1
     if [ -n "$PUNTUAL" ]; then head -c 60000 /tmp/pu.log; else tail -30 /tmp/pu.log; fi; exit 0'
  local rc=$?
  [ $rc -eq 90 ] && { echo "composer install falló en $dir"; return 90; }
  python3 - "$dir/.junit-fischer.xml" > "$out" <<'PY'
import sys, xml.etree.ElementTree as ET
try:
    root = ET.parse(sys.argv[1]).getroot()
except Exception:
    sys.exit(0)
for tc in root.iter("testcase"):
    if tc.find("skipped") is not None:
        continue
    bad = tc.find("failure") is not None or tc.find("error") is not None
    print(f'{"FAIL" if bad else "PASS"}\t{tc.get("class") or tc.get("classname")}::{tc.get("name")}')
PY
  rm -f "$dir/.junit-fischer.xml"
}

HEAD_TSV=$(mktemp)
if [ "$SCOPE" = "puntual" ]; then
  [ $# -gt 0 ] || { echo "uso: wha-link.sh <worktree> <base> puntual tests/Feature/XTest.php [...]"; exit 2; }
  # salida 2 = no se pudo correr (entorno): fail-to-pass.sh no lo toma como «los tests fallan sin el arreglo»
  PUNTUAL=1 correr "$WT" "$HEAD_TSV" "$@" || exit 2
  [ "$VITE_MAL" = 1 ] && { echo "sin assets de Vite el resultado no vale (entorno)"; exit 2; }
  [ -s "$HEAD_TSV" ] || { echo "phpunit no dejó resultados"; exit 2; }
  echo "$REPO (puntual): $(grep -c ^PASS "$HEAD_TSV") pasan, $(grep -c ^FAIL "$HEAD_TSV") fallan"
  grep ^FAIL "$HEAD_TSV" | head -40
  ! grep -q ^FAIL "$HEAD_TSV"; rc=$?; rm -f "$HEAD_TSV"; exit $rc
fi
correr "$WT" "$HEAD_TSV" || exit 1
VITE_HEAD=$VITE_MAL
[ -s "$HEAD_TSV" ] || { echo "phpunit no dejó resultados"; exit 1; }
B="$CACHE/$REPO-$MB.tsv"
if [ ! -s "$B" ]; then
  # 22-oct (revisión): la línea base se escribe a un temporal y se cachea SOLO si la corrida fue sana (composer y Vite bien).
  # Antes un npm caído en la base dejaba cacheados para siempre ~146 rojos de entorno, y en todos los PR sobre ese sha esos
  # tests (las páginas públicas del redirector) dejaban de contar como regresión: falso verde.
  T=$(mktemp -d); git worktree add -q --detach "$T/base" "$MB" >/dev/null 2>&1 || { echo "no pude armar la base"; exit 1; }
  if correr "$T/base/$P" "$T/base.tsv" >/dev/null && [ "$VITE_MAL" = 0 ] && [ -s "$T/base.tsv" ]; then
    mv "$T/base.tsv" "$B"
  else
    echo "[wha-link] la corrida de la línea base no fue sana: no la cacheo y no puedo separar regresiones de rojos de entorno"
    git worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"; T=""; rm -f "$HEAD_TSV"; exit 1
  fi
  git worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"; T=""
fi
NEWFAIL=$(comm -23 <(grep ^FAIL "$HEAD_TSV" | cut -f2 | sort) <(grep ^FAIL "$B" 2>/dev/null | cut -f2 | sort))
# 22-oct (revisión): solo mirar los FAIL nuevos dejaba pasar un PR que hace que los tests NO CORRAN (phpunit.xml, TestCase,
# markTestSkipped, borrar el test): desaparecen de HEAD y no hay FAIL nuevo. Un test que pasaba en la base y ya no corre
# frena si su archivo sigue igual que en la base (lo apagó otro cambio); si el PR tocó o borró ese archivo, solo se avisa.
GONE=$(comm -23 <(grep ^PASS "$B" | cut -f2 | sort -u) <(cut -f2 "$HEAD_TSV" | sort -u))
GONE_MAL=""
while IFS= read -r id; do
  [ -n "$id" ] || continue
  f="$(echo "${id%%::*}" | sed -E 's#^Tests\\#tests/#; s#\\#/#g').php"
  if [ -f "$f" ] && git diff --quiet "$MB" -- "$f" 2>/dev/null; then GONE_MAL+="$id"$'\n'; fi
done <<< "$GONE"
echo "$REPO: $(grep -c ^PASS "$HEAD_TSV") pasan, $(grep -c ^FAIL "$HEAD_TSV") fallan | en la base fallaban $(grep -c ^FAIL "$B" 2>/dev/null || echo 0)"
rm -f "$HEAD_TSV"
[ "$VITE_HEAD" = 1 ] && echo "OJO: en HEAD no compilaron los assets de Vite: los rojos de «Vite manifest» salen de ahí"
RC=0
if [ -n "$NEWFAIL" ]; then echo "REGRESIONES o tests nuevos en rojo:"; echo "$NEWFAIL" | head -40; RC=1; fi
if [ -n "$GONE_MAL" ]; then
  echo "TESTS QUE PASABAN EN LA BASE Y YA NO CORREN (su archivo no cambió: los apagó otro cambio del PR):"
  printf '%s' "$GONE_MAL" | head -40; RC=1
elif [ -n "$GONE" ]; then
  echo "aviso: $(echo "$GONE" | grep -c .) tests de la base ya no corren en archivos que el PR tocó o borró (revisar):"
  echo "$GONE" | head -10
fi
exit $RC
