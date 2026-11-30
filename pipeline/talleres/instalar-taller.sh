#!/usr/bin/env bash
# Prepara o actualiza un VPS satélite como TALLER de encargos de hermes (30-nov, Juan: «tenemos 5 servidores kvm8
# distribuye todo para que los 5 estén cargados trabajando»). Se corre desde la PC del operador, que entra por ssh a
# hermes (usuario hermes) y, como root, al satélite:
#   bash instalar-taller.sh <host ssh del satélite, como root> [--prender]
# Copia al usuario hermes del satélite: taller-encargos.py (+ su timer), el bd-ro.py que pasa por hermes, el cronómetro,
# catalogo-repos.py, CATALOGO.md, los ejemplos de ~/entrada/laura-a-hermes y el guardia de push del monorepo de hermes (pre-push-mono.sh + apps_mono.py; los de
# antes quedan con .antes-taller). Con --prender habilita el timer. Después, en hermes: `talleres.py poner <taller> <max>`.
# El taller necesita lo que ya tienen jerry-3 y jerry-4: usuario hermes, ~/repos/Funnelchat con el hook pre-push, gh
# como jerry-funnelchat, claude-tarea con ~/.config/claude-reservas/env, Docker + fcdev, ~/.ssh/kanban_principal (su
# llave autorizada en hermes con command="…/kanban-remoto <hostname>") y ~/pipeline/state/principal-ip. Lo que falte lo
# dice al final (FALTA …) y el taller no se prende.
# 30-nov (2.ª tanda) --liviano <nombre> (Jerry 1.0: `bash instalar-taller.sh jerry --liviano jerry-1`): usuario «taller»,
# sin Docker, gh, guardia de push ni ejemplos; deja state/taller-liviano y state/taller-nombre. Le pide a hermes solo
# encargos de lectura y el monorepo le llega de hermes por bundle. En talleres.json va con "solo_lectura": true.
set -euo pipefail
H="${1:?uso: instalar-taller.sh <host ssh del satélite (root)> [--prender] [--liviano <nombre jerry-N>]}"
shift
PRENDER=""; LIVIANO=""
while [ $# -gt 0 ]; do
  case "$1" in
    --prender) PRENDER=--prender ;;
    --liviano) LIVIANO="${2:?--liviano <nombre jerry-N>}"; shift ;;
    *) echo "opción desconocida: $1" >&2; exit 2 ;;
  esac
  shift
done
[ -z "$LIVIANO" ] || [[ "$LIVIANO" =~ ^jerry-[0-9]{1,2}$ ]] || { echo "nombre de taller inválido: $LIVIANO" >&2; exit 2; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
ssh hermes 'cd ~ && tar -czf - pipeline/talleres/taller-encargos.py pipeline/talleres/bd-ro-taller.py \
  pipeline/talleres/taller-encargos.service pipeline/talleres/taller-encargos.timer pipeline/cronometro.sh \
  pipeline/cronometro.py pipeline/catalogo-repos.py pipeline/pre-push-mono.sh .hermes/scripts/apps_mono.py repos/CATALOGO.md \
  entrada/laura-a-hermes' > "$T/t.tgz"
ssh "$H" "PRENDER='$PRENDER' LIVIANO='$LIVIANO' bash -s" < <(cat <<'REMOTO'
set -euo pipefail
U=hermes; [ -n "${LIVIANO:-}" ] && U=taller
D=/home/$U; tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
base64 -d > "$tmp/t.tgz" <<'TGZ'
REMOTO
base64 "$T/t.tgz"
cat <<'REMOTO'
TGZ
tar -xzf "$tmp/t.tgz" -C "$tmp"
id "$U" >/dev/null
mkdir -p $D/pipeline/logs $D/pipeline/state $D/encargos $D/repos $D/.config/systemd/user
respaldar() { [ -e "$1" ] && ! cmp -s "$1" "$2" && cp -p "$1" "$1.antes-taller" || true; }
if [ -e $D/pipeline/bd-ro.py ] && ! grep -q "bd-ro.py en un taller" $D/pipeline/bd-ro.py; then cp -p $D/pipeline/bd-ro.py $D/pipeline/bd-ro.py.antes-taller; fi
install -o $U -g $U -m 755 "$tmp/pipeline/talleres/taller-encargos.py" $D/pipeline/taller-encargos.py
install -o $U -g $U -m 755 "$tmp/pipeline/talleres/bd-ro-taller.py" $D/pipeline/bd-ro.py
install -o $U -g $U -m 644 "$tmp/pipeline/cronometro.sh" $D/pipeline/cronometro.sh
install -o $U -g $U -m 644 "$tmp/pipeline/cronometro.py" $D/pipeline/cronometro.py
if [ -z "${LIVIANO:-}" ]; then
  mkdir -p $D/.hermes/scripts
  respaldar $D/pipeline/pre-push-mono.sh "$tmp/pipeline/pre-push-mono.sh"
  respaldar $D/.hermes/scripts/apps_mono.py "$tmp/.hermes/scripts/apps_mono.py"
  install -o $U -g $U -m 755 "$tmp/pipeline/catalogo-repos.py" $D/pipeline/catalogo-repos.py
  install -o $U -g $U -m 755 "$tmp/pipeline/pre-push-mono.sh" $D/pipeline/pre-push-mono.sh
  install -o $U -g $U -m 755 "$tmp/.hermes/scripts/apps_mono.py" $D/.hermes/scripts/apps_mono.py
  install -o $U -g $U -m 644 "$tmp/repos/CATALOGO.md" $D/repos/CATALOGO.md
  # los ejemplos de infra (infra-wst.sh, test-wst.sh) que citan las plantillas de Sentry y encargos-auto
  mkdir -p $D/entrada && rm -rf $D/entrada/laura-a-hermes && cp -a "$tmp/entrada/laura-a-hermes" $D/entrada/ && chown -R $U:$U $D/entrada
  rm -f $D/pipeline/state/taller-liviano
else
  echo "$LIVIANO" > $D/pipeline/state/taller-nombre
  touch $D/pipeline/state/taller-liviano
fi
install -o $U -g $U -m 644 "$tmp/pipeline/talleres/taller-encargos.service" $D/.config/systemd/user/taller-encargos.service
install -o $U -g $U -m 644 "$tmp/pipeline/talleres/taller-encargos.timer" $D/.config/systemd/user/taller-encargos.timer
chown -R $U:$U $D/pipeline/logs $D/pipeline/state $D/encargos
falta=()
[ -s $D/.ssh/kanban_principal ] || falta+=("~/.ssh/kanban_principal (y su llave en hermes con kanban-remoto ${LIVIANO:-$(hostname)})")
[ -s $D/pipeline/state/principal-ip ] || falta+=("~/pipeline/state/principal-ip")
[ -s $D/.config/claude-reservas/env ] || falta+=("~/.config/claude-reservas/env")
[ -x $D/.local/bin/claude-tarea ] || falta+=("~/.local/bin/claude-tarea")
[ -d $D/repos/Funnelchat/.git ] || falta+=("~/repos/Funnelchat")
if [ -z "${LIVIANO:-}" ]; then
  grep -qs pre-push-mono $D/repos/Funnelchat/.git/hooks/pre-push || falta+=("el hook pre-push del monorepo")
  command -v docker >/dev/null || falta+=("docker")
  runuser -u $U -- gh auth status >/dev/null 2>&1 || falta+=("gh como jerry-funnelchat")
else
  grep -qs '"Bash(git push:\*)"' $D/.claude/settings.json || falta+=("~/.claude/settings.json que niegue git push")
fi
loginctl enable-linger $U
uid=$(id -u $U)
sc() { runuser -u $U -- env XDG_RUNTIME_DIR=/run/user/$uid systemctl --user "$@"; }
sc daemon-reload
if [ ${#falta[@]} -gt 0 ]; then
  printf 'FALTA: %s\n' "${falta[@]}"; sc disable --now taller-encargos.timer 2>/dev/null || true; exit 3
fi
if [ "${PRENDER:-}" = "--prender" ]; then sc enable --now taller-encargos.timer; fi
echo "taller ${LIVIANO:-$(hostname)} listo$( [ "${PRENDER:-}" = "--prender" ] && echo ' y prendido' || echo ' (timer apagado: --prender)')"
REMOTO
)
