#!/usr/bin/env bash
# Corre en cada máquina de Instabox de la batería. Lo sube bateria-instabox.py (o
# refrescar-snapshots-instabox.py) a ~/bateria junto con conf.env y los phpunit.xml de cada corrida.
#
#   maquina.sh todo                      código + dependencias + bases + tests de shard.xml
#   maquina.sh tests <xml> <sufijo>      solo tests de <xml> (repetir rojos en el mismo código)
#   maquina.sh otro <sha> <xml> <sufijo> checkout de <sha> (sin los cambios sueltos) + dependencias + bases + tests
#   maquina.sh refresco <xml>...         código + dependencias + bases + cada <xml> en serie (para un snapshot)
#   maquina.sh sellar                    deja la máquina lista para guardarla como snapshot
#
# Deja en ~/bateria: etapas.tsv (etapa, ini|fin, epoch, rc), y por sufijo teamcity-<s>.txt, pest-<s>.log,
# nocompila-<s>.txt, tumban-<s>.txt y rc-<s>; al final salida-<modo>.tgz con todo eso y fin-<modo>.
# El código de salida de Pest no decide nada: los rojos salen del log TeamCity, en hermes.
set -uo pipefail
B="$HOME/bateria"
# shellcheck disable=SC1091
. "$B/conf.env"
MONO="${MONO:-$HOME/Funnelchat}"
BACKDIR="$MONO/$BACK"
PROCESOS="${PROCESOS:-$(nproc)}"
export MYSQL_PWD=root COMPOSER_MEMORY_LIMIT=-1 COMPOSER_NO_INTERACTION=1 COMPOSER_ALLOW_SUPERUSER=1
MARCA_BASES_CI="$HOME/.bateria-bases-ci"

marca() { printf '%s\t%s\t%s\t%s\n' "$1" "$2" "$(date +%s.%N)" "${3:-}" >>"$B/etapas.tsv"; }
etapa() { # etapa <nombre> <comando...>
	local n=$1 rc
	shift
	marca "$n" ini
	"$@"
	rc=$?
	marca "$n" fin "$rc"
	return $rc
}

codigo() { # codigo <sha> [sin_cambios]
	local sha=$1
	cd "$MONO" || return 1
	if [ -f "$B/codigo.bundle" ] && ! git cat-file -e "$sha^{commit}" 2>/dev/null; then
		# El bundle trae HEAD (batería) o refs con nombre (refresco): se traen las dos cosas.
		git fetch -q "$B/codigo.bundle" '+refs/*:refs/bateria-bundle/*' 2>/dev/null
		git cat-file -e "$sha^{commit}" 2>/dev/null || git fetch -q "$B/codigo.bundle" HEAD || return 1
	fi
	git cat-file -e "$sha^{commit}" || return 1
	git clean -fdq -- "$BACK" || return 1
	git -c advice.detachedHead=false checkout -q -f --detach "$sha" || return 1
	if [ "${2:-}" != sin_cambios ]; then
		if [ -s "$B/cambios.patch" ]; then git apply --whitespace=nowarn "$B/cambios.patch" || return 1; fi
		if [ -f "$B/nuevos.tgz" ]; then tar -xzf "$B/nuevos.tgz" -C "$MONO" || return 1; fi
	fi
	grep -qx 'phpunit.bateria-*.xml' "$MONO/.git/info/exclude" 2>/dev/null || echo 'phpunit.bateria-*.xml' >>"$MONO/.git/info/exclude"
}

servicios() {
	# Muchos procesos abren y cierran conexiones: sin esto se agotan los puertos efímeros (como el CI).
	sudo -n sysctl -q -w net.ipv4.tcp_tw_reuse=1 net.ipv4.ip_local_port_range="1024 65535" >/dev/null 2>&1 || true
	local c
	for c in fc-mysql fc-redis; do
		[ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ] || docker start "$c" >/dev/null || return 1
	done
	for _ in $(seq 1 240); do
		mysqladmin ping -h 127.0.0.1 -uroot --silent 2>/dev/null && break
		sleep 0.5
	done
	mysqladmin ping -h 127.0.0.1 -uroot --silent 2>/dev/null || return 1
	docker exec fc-redis redis-cli ping >/dev/null
}

dependencias() {
	cd "$BACKDIR" || return 1
	composer install --no-interaction --prefer-dist --no-progress --optimize-autoloader --no-ansi -q
}

# Variables de los tests, como el CI de la app (.github/workflows/<app>-backend-tests.yml): .env vacío
# y todo por el entorno. El .env de la máquina queda en .env.bateria-orig.
entorno() {
	cd "$BACKDIR" || return 1
	if [ -f .env ] && [ ! -f .env.bateria-orig ]; then cp .env .env.bateria-orig; fi
	: >.env
	APP_KEY="base64:$(openssl rand -base64 32)"
	export APP_KEY
	export DB_CONNECTION=mysql DB_HOST=127.0.0.1 DB_PORT=3306 DB_USERNAME=root DB_PASSWORD=root
	export REDIS_CLIENT=phpredis REDIS_HOST=127.0.0.1 REDIS_PORT=6379
	case "$APP" in
	accounts)
		# contacts y groups: cada proceso crea y migra <base>_test_<token> desde los mirrors.
		export DB_HOST_CONTACT=127.0.0.1 DB_DATABASE_CONTACT=contacts_tags_messages DB_USERNAME_CONTACT=root DB_PASSWORD_CONTACT=root
		export DB_HOST_GROUP=127.0.0.1 DB_DATABASE_GROUP=groups DB_USERNAME_GROUP=root DB_PASSWORD_GROUP=root
		;;
	conversations)
		export APP_ENV=testing DB_DATABASE=contacts_tags_messages_testing DB_DATABASE_FLOWS=flow_testing
		export DB_DATABASE_USER=users_devices_payments_testing DB_DATABASE_WA_LINK=whalinks_testing
		;;
	esac
}

bases_test() { # nombres de las bases de test de la máquina (las *_testing y sus copias por proceso)
	mysql -h 127.0.0.1 -uroot -N -e "SELECT schema_name FROM information_schema.schemata
		WHERE schema_name LIKE '%\_testing' OR schema_name LIKE '%\_testing\_test\_%'"
}

bases() {
	entorno || return 1
	case "$APP" in
	accounts)
		# Cada proceso arma sus bases y las reusa si no cambió nada que las defina
		# (tests/Support/ReusableTestDatabase.php): no hay nada que migrar antes.
		return 0
		;;
	conversations)
		local db
		if [ ! -f "$MARCA_BASES_CI" ]; then
			# Como el CI: las cuatro *_testing vacías (sin el esquema real que trae el snapshot) y migradas.
			for db in $(bases_test); do mysql -h 127.0.0.1 -uroot -e "DROP DATABASE \`$db\`" || return 1; done
			for db in contacts_tags_messages_testing flow_testing users_devices_payments_testing whalinks_testing; do
				mysql -h 127.0.0.1 -uroot -e "CREATE DATABASE \`$db\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci" || return 1
			done
			touch "$MARCA_BASES_CI"
		else
			# Las copias por proceso se rehacen desde la base en segundos y así llevan las migraciones de esta rama.
			for db in $(bases_test | grep '_testing_test_'); do mysql -h 127.0.0.1 -uroot -e "DROP DATABASE \`$db\`" || return 1; done
		fi
		cd "$BACKDIR" && php artisan migrate --force --no-interaction -q
		;;
	esac
}

archivos_xml() { sed -n 's:.*<file>\(.*\)</file>.*:\1:p' "$1"; }
quitar_del_xml() { grep -vF "<file>$2</file>" "$1" >"$1.tmp" && mv "$1.tmp" "$1"; }

# Archivos de los tests que empezaron y no terminaron en el log TeamCity (uno por proceso de paratest).
sin_terminar() {
	awk '
		/^##teamcity\[testStarted / {
			f = $0; sub(/.*locationHint=.[a-z_]+:\/\//, "", f); sub(/::.*/, "", f)
			fl = $0; sub(/.*flowId=./, "", fl); sub(/[^0-9].*/, "", fl)
			abierto[fl] = f
		}
		/^##teamcity\[test(Finished|Ignored) / {
			fl = $0; sub(/.*flowId=./, "", fl); sub(/[^0-9].*/, "", fl)
			delete abierto[fl]
		}
		END { for (k in abierto) print abierto[k] }
	' "$1" | sort -u
}

# Archivos del xml que el log culpa de un fatal (un proceso caído o la carga entera abortada).
# Si el log no nombra un archivo de test, el único test que quedó sin terminar en el log TeamCity ($3).
archivos_caidos() { # $1 log, $2 xml, $3 teamcity
	grep -q -a -E 'Fatal error|Error Output:|Parse error' "$1" || return 0
	local limpio rutas encontrados
	limpio=$(sed 's/\x1b\[[0-9;]*[mA-Z]//g' "$1")
	rutas=$(
		{
			grep -a -oE '(Fatal|Parse) error: .* in [^ ]+\.php on line [0-9]+' <<<"$limpio" |
				sed -E 's/.* in ([^ ]+\.php) on line [0-9]+$/\1/'
			grep -a -oE '^ *In [A-Za-z0-9_]+Test\.php line [0-9]+:' <<<"$limpio" | sed -E 's/^ *In ([^ ]+) line.*/\1/'
		} | sort -u
	)
	encontrados=$(en_el_xml "$2" $rutas)
	if [ -z "$encontrados" ] && [ -f "${3:-}" ]; then
		rutas=$(sin_terminar "$3")
		[ "$(wc -w <<<"$rutas")" = 1 ] && encontrados=$(en_el_xml "$2" $rutas)
	fi
	[ -n "$encontrados" ] && sort -u <<<"$encontrados"
	return 0
}

# De las rutas dadas (absolutas, relativas a back/ o solo el nombre), las que son archivos del xml.
en_el_xml() { # $1 xml, $2... rutas
	local xml=$1 f
	shift
	for f in "$@"; do
		f=${f#"$BACKDIR/"}
		if [[ "$f" == */* ]]; then
			archivos_xml "$xml" | grep -xF "$f"
		else
			archivos_xml "$xml" | grep -E "(^|/)${f//./\\.}$" | head -1
		fi
	done
}

correr_tests() { # correr_tests <xml en ~/bateria> <sufijo>
	local suf=$2 xml intento rc=0 caidos f
	cd "$BACKDIR" || return 1
	xml="phpunit.bateria-$suf.xml"
	cp "$B/$1" "$xml" || return 1
	: >"$B/tumban-$suf.txt"
	# Un archivo que no compila aborta la corrida entera antes de empezar: se excluye y se informa.
	archivos_xml "$xml" | tr '\n' '\0' |
		xargs -0 -r -n 1 -P "$PROCESOS" sh -c 'php -l "$1" >/dev/null 2>&1 || echo "$1"' lint | sort >"$B/nocompila-$suf.txt"
	while read -r f; do quitar_del_xml "$xml" "$f"; done <"$B/nocompila-$suf.txt"
	for intento in 1 2 3 4; do
		rm -f "$B/teamcity-$suf.txt"
		if ! grep -q '<file>' "$xml"; then
			rc=0
			break
		fi
		case "$APP" in
		accounts)
			COLUMNS=300 php -d memory_limit=2G vendor/bin/pest --parallel --processes="$PROCESOS" \
				--configuration="$xml" --log-teamcity="$B/teamcity-$suf.txt" >"$B/pest-$suf.log" 2>&1
			;;
		*)
			COLUMNS=300 php -d memory_limit=2G artisan test --parallel --processes="$PROCESOS" \
				--configuration="$xml" --log-teamcity="$B/teamcity-$suf.txt" >"$B/pest-$suf.log" 2>&1
			;;
		esac
		rc=$?
		caidos=$(archivos_caidos "$B/pest-$suf.log" "$xml" "$B/teamcity-$suf.txt")
		if [ -z "$caidos" ]; then
			if grep -q -a -E 'Fatal error|Error Output:' "$B/pest-$suf.log" && ! grep -q 'testFinished' "$B/teamcity-$suf.txt" 2>/dev/null; then
				rc=98 # se cayó y no sé qué archivo excluir
			fi
			break
		fi
		cp "$B/pest-$suf.log" "$B/pest-$suf.intento$intento.log"
		if [ "$intento" = 4 ]; then
			rc=97
			break
		fi
		for f in $caidos; do
			echo "$f" >>"$B/tumban-$suf.txt"
			quitar_del_xml "$xml" "$f"
		done
	done
	echo "$rc" >"$B/rc-$suf"
	return 0
}

empaquetar() { # empaquetar <modo> <sufijos...>
	local modo=$1 s lista=(etapas.tsv)
	shift
	[ -f "$B/maquina.log" ] && tail -c 100000 "$B/maquina.log" >"$B/maquina.cola.log" && lista+=(maquina.cola.log)
	for s in "$@"; do
		for f in "teamcity-$s.txt" "nocompila-$s.txt" "tumban-$s.txt" "rc-$s"; do [ -f "$B/$f" ] && lista+=("$f"); done
		[ -f "$B/pest-$s.log" ] && tail -c 200000 "$B/pest-$s.log" >"$B/pest-$s.cola.log" && lista+=("pest-$s.cola.log")
	done
	tar -czf "$B/salida-$modo.tgz" -C "$B" "${lista[@]}"
}

modo=${1:-todo}
shift || true
case "$modo" in
todo)
	{
		etapa codigo codigo "$SHA" &&
			etapa servicios servicios &&
			etapa dependencias dependencias &&
			etapa bases bases &&
			etapa tests correr_tests shard.xml shard
	} >>"$B/maquina.log" 2>&1
	echo "$?" >"$B/rc-todo"
	empaquetar todo shard
	;;
tests)
	{
		entorno && etapa "tests-$2" correr_tests "$1" "$2"
	} >>"$B/maquina.log" 2>&1
	empaquetar "tests-$2" "$2"
	modo="tests-$2"
	;;
otro)
	{
		rm -f "$MARCA_BASES_CI"
		etapa "codigo-$3" codigo "$1" sin_cambios &&
			etapa "dependencias-$3" dependencias &&
			etapa "bases-$3" bases &&
			etapa "tests-$3" correr_tests "$2" "$3"
	} >>"$B/maquina.log" 2>&1
	empaquetar "otro-$3" "$3"
	modo="otro-$3"
	;;
refresco)
	sufijos=()
	{
		etapa codigo codigo "$SHA" &&
			git -C "$MONO" update-ref refs/remotes/origin/main "$SHA" &&
			git -C "$MONO" branch -f main "$SHA" &&
			etapa servicios servicios &&
			etapa dependencias dependencias &&
			etapa bases bases &&
			for x in "$@"; do
				etapa "tests-${x%.xml}" correr_tests "$x" "${x%.xml}"
			done
	} >>"$B/maquina.log" 2>&1
	echo "$?" >"$B/rc-refresco"
	for x in "$@"; do sufijos+=("${x%.xml}"); done
	empaquetar refresco "${sufijos[@]}"
	;;
sellar)
	# Deja la máquina como quedaría al crearla de nuevo: .env original, sin ~/bateria, MySQL y Redis
	# detenidos limpios (el snapshot no lleva páginas a medio escribir) y que arranquen solos al bootear.
	# Se corre con exec (no en segundo plano): borra ~/bateria y no deja fin-sellar.
	rc=0
	cd "$BACKDIR" || exit 1
	if [ -f .env.bateria-orig ]; then mv -f .env.bateria-orig .env || rc=1; fi
	rm -f "$BACKDIR"/phpunit.bateria-*.xml
	docker update --restart=always fc-mysql fc-redis >/dev/null || rc=1
	docker stop -t 60 fc-mysql fc-redis >/dev/null || rc=1
	rm -rf "$B"
	sync
	exit $rc
	;;
*)
	echo "modo desconocido: $modo" >&2
	exit 2
	;;
esac
marca "fin-$modo" fin
touch "$B/fin-$modo"
