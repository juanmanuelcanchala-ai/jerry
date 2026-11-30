#!/usr/bin/env bash
# Deja las bases _testing de un dominio fcdev con el esquema EXACTO de las migraciones del checkout actual.
# Por qué: las bases de test se migraban una vez y quedaban viejas (p. ej. una migración editada después de correr:
# la tabla `migrations` dice "Ran" pero falta la columna). Los tests nuevos que llegan desde main fallaban por
# esquema y parecían regresiones del cambio (190 en t_4b641999, conversations, 14-oct).
# Si la huella de database/migrations no cambió desde la última vez, no hace nada (segundos).
# Uso: testdb-sync.sh <dominio> [--force]
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
DOM="$1"; FORCE="${2:-}"
eval "$(python3 "$HOME/pipeline/slot.py" env "${FCTEST_DIR:-$PWD}" "$DOM")"
[ "$FC_DOM" = "$DOM" ] || eval "$(python3 "$HOME/pipeline/slot.py" env / "$DOM")"
ROOT="$FC_ROOT"
SUF=""; [ "$FC_SLOT" != 0 ] && SUF="-s$FC_SLOT"
[ -f "$ROOT/phpunit.xml" ] || exit 0
# Solo dominios cuyas bases de test viven en fc-mysql (accounts usa su MySQL propio + RefreshDatabase; communities, sqlite)
DBS=$(grep -oE '<env name="DB_DATABASE[A-Z_]*" value="[^"]*"' "$ROOT/phpunit.xml" | sed -E 's/.*value="([^"]*)"/\1/' \
      | grep -vE '^(:memory:|)$' | sort -u)
[ -n "$DBS" ] || exit 0
[ "$DOM" = accounts ] && exit 0
# Bases que NO arman solo las migraciones de este repo (mezclan esquema de accounts/whalinks): se conservan y solo se
# les aplican las migraciones pendientes (las de conexión users/wa-link son idempotentes: hasTable). Las demás se
# reconstruyen desde cero para que el esquema sea exactamente el de las migraciones del checkout.
PRESERVAR="${TESTDB_PRESERVAR:-users_devices_payments_testing whalinks_testing}"
REBUILD=$(for db in $DBS; do [[ " $PRESERVAR " == *" $db "* ]] || echo "$db"; done)

FP=$( { echo "$DBS"; cd "$ROOT" && find database/migrations -type f -name '*.php' -print0 | sort -z | xargs -0 sha1sum; } | sha1sum | cut -c1-16)
STF="$HOME/pipeline/state/testdb-$DOM$SUF.fp"
my() { docker exec -i "$FC_MYSQL" sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" 2>/dev/null'; }
faltan=0
for db in $DBS; do
  [ "$(echo "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='$db';" | my | tail -1)" = "1" ] || faltan=1
done
if [ "$FORCE" != "--force" ] && [ $faltan -eq 0 ] && [ -f "$STF" ] && [ "$(cat "$STF")" = "$FP" ]; then
  exit 0
fi

exec 8>"$HOME/pipeline/state/testdb-$DOM$SUF.lock"
flock -w 3600 8 || { echo "testdb-sync: otro proceso reconstruye las bases de $DOM"; exit 1; }
echo "[testdb] $DOM: las migraciones cambiaron (huella $FP); reconstruyo: $(echo $REBUILD) (conservo: $PRESERVAR)"
for db in $REBUILD; do
  echo "DROP DATABASE IF EXISTS \`$db\`; CREATE DATABASE \`$db\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;" | my
done
t0=$(date +%s)
if ! out=$(FCTEST_DIR="$FC_PATH" fctest "$DOM" --artisan migrate --force 2>&1); then
  echo "[testdb] $DOM: la migración de las bases de test FALLÓ:"; echo "$out" | tail -25
  rm -f "$STF"; exit 1
fi
echo "$FP" > "$STF"
echo "[testdb] $DOM: bases de test al día en $(( $(date +%s) - t0 )) s"
