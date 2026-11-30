# Cronómetro de los encargos (25-nov, Juan: «un cronómetro de los encargos con las trazas de qué pasa en cada parte para ir
# optimizando»). encargo.py lo pone como BASH_ENV del agente (Kiro o Claude Code) con JERRY_CRONO=<carpeta>/.trazas.tsv: cada
# `bash -c "<comando>"` que lanza el agente lo carga antes de correr y anota dos líneas (TSV, sin el valor de nada: el texto
# del comando tal como lo escribió el agente, antes de expandir variables):
#   i <inicio epoch> <pid> <carpeta> <comando>      al empezar
#   f <fin epoch> <pid> <código de salida>          al terminar (trap EXIT; si el comando pone su propio trap EXIT o hace
#                                                   exec, no hay «f»: cronometro.py lo cierra con el comando siguiente)
# Solo el bash de primer nivel: los bash que ese comando lanza (scripts, hooks de git) heredan JERRY_CRONO_DENTRO y no anotan.
# No imprime nada ni cambia el código de salida. Apagar: state/cronometro-off (encargo.py deja de ponerlo).
if [ -n "${BASH_VERSION:-}" ] && [ -n "${JERRY_CRONO:-}" ] && [ -z "${JERRY_CRONO_DENTRO:-}" ]; then
  export JERRY_CRONO_DENTRO=1
  __jc_cmd=${BASH_EXECUTION_STRING:-${0##*/} $*}
  __jc_cmd=${__jc_cmd//$'\t'/ }
  __jc_cmd=${__jc_cmd//$'\r'/}
  __jc_cmd=${__jc_cmd//$'\n'/ ⏎ }
  { printf 'i\t%s\t%s\t%s\t%s\n' "${EPOCHREALTIME:-$(date +%s)}" "$$" "${PWD//$'\t'/ }" "${__jc_cmd:0:1500}" \
    >> "$JERRY_CRONO"; } 2>/dev/null || true
  unset __jc_cmd
  __jc_fin() {
    local __jc_rc=$?
    { printf 'f\t%s\t%s\t%s\n' "${EPOCHREALTIME:-$(date +%s)}" "$$" "$__jc_rc" >> "$JERRY_CRONO"; } 2>/dev/null || true
    return "$__jc_rc"
  }
  trap __jc_fin EXIT
fi
