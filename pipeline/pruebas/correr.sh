#!/usr/bin/env bash
# Pruebas de la bandeja (DMs y grupos de WhatsApp/Discord), los encargos y el correo de Jerry: ~560 pruebas que antes vivían
# solo en el PC del operador (18-nov, Juan: que Jerry se pueda programar a sí mismo desde WhatsApp).
#
# Uso: ~/pipeline/pruebas/correr.sh [candidato.py ...] [-- <args de pytest, p. ej. -k juan -x>]
#   Corre contra los archivos VIVOS. Cada candidato reemplaza al vivo del mismo nombre (p. ej. una copia editada de
#   dm_bandeja.py en ~/encargos/<id>/cambio/). Sale con el código de pytest (0 = todo verde).
#
# Aislamiento: las pruebas usan Discord, wacli y modelos FALSOS, pero el código lee rutas reales (pwd) y en hermes sí hay
# tokens, wacli y el bus de systemd. Por eso corren en un espacio de nombres sin red (y con su propio cgroup: dentro de un
# encargo, /proc/self/cgroup no dice jerry-encargo-*), con /home/hermes y /run/user tapados
# por un tmpfs vacío: una prueba que se escape no puede mandar un WhatsApp, lanzar una unidad ni tocar state/.
set -uo pipefail
P="$HOME/pipeline/pruebas"
T=$(mktemp -d /tmp/jerry-pruebas-XXXXXX)
trap 'rm -rf "$T"' EXIT
cp "$P"/bandeja/* "$T"/
faltan=()
for f in "$HOME"/.hermes/scripts/{dm_bandeja,fischer_discord,github-watch,pedidos-watch,wa_medios}.py \
         "$HOME"/pipeline/{encargo,aprobador-specs,novedades,cronometro,alexa,equipo,bd-ro,gdoc,artifact-leer,pasada-prs,catalogo-repos}.py \
         "$HOME"/pipeline/reporte_semanal/sqlro.py "$HOME"/pipeline/reuniones/notas_doc.py "$HOME"/pipeline/cronometro.sh "$HOME"/pipeline/reuniones/{programar,correo-jerry}.py \
         "$HOME"/pipeline/{operador-instala,reiniciar-servicio}.sh "$HOME"/pipeline/slot.py "$HOME"/.local/bin/fctest \
         "$HOME"/.hermes/scripts/daily-report.py "$HOME"/.hermes/scripts/sync-repos.py "$HOME"/pipeline/clasificar-issues.py \
         "$HOME"/.hermes/scripts/kiro-solo-lectura.py "$HOME"/pipeline/talleres.py "$HOME"/pipeline/talleres/taller-encargos.py; do
  # 30-nov: talleres.py y taller-encargos.py (el script de los satélites; su copia de referencia vive en hermes)
  # 26-nov: también sync-repos y clasificar-issues (antes sus 11 pruebas de test_mono_entrada se saltaban siempre)
  if [ -f "$f" ]; then cp "$f" "$T"/; else faltan+=("$(basename "$f")"); fi
done
extra=()
while [ $# -gt 0 ]; do
  if [ "$1" = "--" ]; then shift; extra=("$@"); break; fi
  [ -f "$1" ] || { echo "no existe el candidato: $1" >&2; exit 2; }
  cp "$1" "$T/$(basename "$1")" && echo "candidato: $1 ($(sha1sum "$1" | cut -c1-8))"
  shift
done
for f in "${faltan[@]}"; do   # un archivo que todavía no está instalado tiene que venir como candidato
  [ -f "$T/$f" ] || { echo "falta $f (ni vivo ni candidato): no corro las pruebas" >&2; exit 2; }
done
mkdir -p "$T/pylib"
if [ ${#extra[@]} -gt 0 ]; then printf '%s\0' "${extra[@]}" > "$T/.args"; else : > "$T/.args"; fi
U=$(id -u); G=$(id -g)
unshare -rmnC sh -c '
  mount --bind "$1/pylib" "$2/pylib" && mount -t tmpfs tmpfs "$3" && mount -t tmpfs tmpfs /run/user || exit 97
  exec unshare --map-user="$4" --map-group="$5" env -i HOME="$3" PATH=/usr/bin:/bin LANG=C.UTF-8 TZ=UTC \
    PYTHONPATH="$2/pylib" PYTHONDONTWRITEBYTECODE=1 sh -c "cd \"$2\" && xargs -0 -a .args python3 -m pytest -q -p no:cacheprovider"
' _ "$P" "$T" "$HOME" "$U" "$G"
