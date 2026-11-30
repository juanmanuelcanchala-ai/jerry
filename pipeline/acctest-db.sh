#!/usr/bin/env bash
# MySQL dedicado a los tests de accounts (fc-mysql-acctest, datos en el volumen fc-mysql-acctest-data).
# Por qué: los tests de accounts usan RefreshDatabase (migrate:fresh) sobre users_devices_payments_testing,
# la misma base de test que usa conversations: correrlos en fc-mysql le borra el esquema a conversations.
# Aquí viven: users_devices_payments_testing (la migra RefreshDatabase) y copias SIN datos de las bases
# de solo lectura que accounts consulta (contacts_tags_messages, groups), tomadas de fc-mysql.
# Idempotente: si el contenedor ya está arriba y sembrado, no hace nada. Uso: acctest-db.sh [--reseed]
set -euo pipefail
NAME=fc-mysql-acctest
ENVF="$HOME/pipeline/state/acctest.env"; mkdir -p "$(dirname "$ENVF")"
( umask 077; { echo "MYSQL_ROOT_PASSWORD=$(docker exec fc-mysql printenv MYSQL_ROOT_PASSWORD)"; echo "MYSQL_ROOT_HOST=%"; } > "$ENVF" )
if ! docker ps --format '{{.Names}}' | grep -qx "$NAME"; then
  docker rm -fv "$NAME" >/dev/null 2>&1 || true   # 23-nov: -v borra solo anónimos; fc-mysql-acctest-data (con nombre) queda
  docker run -d --name "$NAME" --network fc-shared-net --restart unless-stopped \
    -v fc-mysql-acctest-data:/var/lib/mysql --env-file "$ENVF" \
    mysql:8.0 --sort_buffer_size=4M --innodb-buffer-pool-size=128M --performance-schema=OFF --skip-log-bin >/dev/null
  for _ in $(seq 1 60); do
    docker exec "$NAME" sh -c 'mysqladmin -uroot -p"$MYSQL_ROOT_PASSWORD" ping --silent' >/dev/null 2>&1 && break; sleep 2
  done
  sleep 3
  rm -f "$HOME/pipeline/state/acctest-seeded"
fi
[ -f "$HOME/pipeline/state/acctest-seeded" ] && [ "${1:-}" != "--reseed" ] && exit 0
my() { docker exec -i "$NAME" sh -c "mysql -uroot -p\"\$MYSQL_ROOT_PASSWORD\" ${1:-} 2>/dev/null" ; }
echo "CREATE DATABASE IF NOT EXISTS users_devices_payments_testing;" | my
for db in contacts_tags_messages groups; do
  echo "DROP DATABASE IF EXISTS \`$db\`; CREATE DATABASE \`$db\`;" | my
  docker exec fc-mysql sh -c "mysqldump -uroot -p\"\$MYSQL_ROOT_PASSWORD\" --no-data --skip-triggers $db 2>/dev/null" | my "$db"
done
# Sin claves foráneas en las copias: los tests de accounts truncan tablas de groups/contacts y
# MySQL no deja truncar una tabla referenciada (error 1701). El esquema de producción no se toca.
echo "SELECT CONCAT('ALTER TABLE \`',table_schema,'\`.\`',table_name,'\` DROP FOREIGN KEY \`',constraint_name,'\`;')
      FROM information_schema.table_constraints WHERE constraint_type='FOREIGN KEY'
      AND table_schema IN ('contacts_tags_messages','groups');" | docker exec -i "$NAME" sh -c 'mysql -N -uroot -p"$MYSQL_ROOT_PASSWORD" 2>/dev/null' | my
mkdir -p "$HOME/pipeline/state"; date -Is > "$HOME/pipeline/state/acctest-seeded"
echo "fc-mysql-acctest listo"
