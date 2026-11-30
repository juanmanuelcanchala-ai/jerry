#!/usr/bin/env bash
# Guardia del pipeline de Hermes para el monorepo Funnelchat20/Funnelchat (17-nov, plan v3 §2.3 b). La llama el hook pre-push
# del clon ~/repos/Funnelchat (core.hooksPath absoluto: vale también en los worktrees ~/repos/Funnelchat-wt/<regla>/<nombre>):
#   printf '#!/bin/sh\nexec "$HOME/pipeline/pre-push-mono.sh" "$@"\n' > ~/repos/Funnelchat/.git/hooks/pre-push
# En el monorepo no hay freno de GitHub (rulesets en «disabled», main sin proteger: decisión de Juan), así que por cada ref:
#   1. solo ramas agent/* o hermes/* (como ~/repos/nova/.git/hooks/pre-push);
#   2. sin force (remote_sha cero o ancestro de local_sha); borrar (local_sha cero) solo en hermes/*;
#   3. la regla y su carpeta salen de `apps_mono.py alcance-push <rama> <toplevel>`: falla si la regla está en NUNCA
#      (wapi-go, wapi-gateway, platform-gate), no está en SOPORTADAS o está en pausa (monorepo-off, mono-pausa-<app>);
#   4. todo archivo del diff desde el merge-base con origin/main está bajo <destino>/ y ninguno bajo <destino>/.github/ (los
#      workflows de la raíz se generan desde ahí y despliegan producción). Sin renombres: mover un archivo de otra app cuenta
#      por los dos lados.
#   18-nov: el importador de la flota (importar-flota.py, entregas que Juan aprobó en Torre) puede saltarse el 1 (ramas de
#   PRs pasados en el corte: fix/…, rename/…) y el 2 (force solo contra el head que tomó la máquina), y empujar apps fuera
#   de SOPORTADAS, si `apps_mono.py permiso-flota <rama> <remote_sha>` lo deja (JERRY_FLOTA, su unidad, su registro y sin
#   vencer). El 3 (NUNCA, pausas) y el 4 (solo dentro de <destino>/ y nada de .github/) siguen igual para la flota.
# Lee de stdin «<local_ref> <local_sha> <remote_ref> <remote_sha>». Mensajes «[guardia monorepo] …» y salida 1.
set -uo pipefail
ZERO=0000000000000000000000000000000000000000
AM="$HOME/.hermes/scripts/apps_mono.py"
bloquear() { echo "[guardia monorepo] BLOQUEADO: $*" >&2; exit 1; }
TOP=$(git rev-parse --show-toplevel 2>/dev/null) || bloquear "no sé en qué worktree estoy"
ERR_F=$(mktemp); trap 'rm -f "$ERR_F"' EXIT
while read -r local_ref local_sha remote_ref remote_sha; do
  [ -n "${remote_ref:-}" ] || continue
  rama="${remote_ref#refs/heads/}"
  case "$rama" in
    main|master|develop|staging|production|gh-pages|release*|prod*|refs/*) bloquear "nunca se empuja a $rama" ;;
  esac
  flota=no
  if [ -n "${JERRY_FLOTA:-}" ] && [ "$local_sha" != "$ZERO" ]; then
    python3 "$AM" permiso-flota "$rama" "$remote_sha" 2>"$ERR_F" && flota=si \
      || bloquear "$rama: importador de la flota sin permiso ($(tr '\n' ' ' < "$ERR_F" | head -c 300))"
  fi
  case "$remote_ref" in
    refs/heads/agent/*|refs/heads/hermes/*) ;;
    refs/heads/*) [ "$flota" = si ] || bloquear "solo se permite push a ramas agent/* o hermes/* (intentaste $remote_ref)" ;;
    *) bloquear "solo se permite push a ramas agent/* o hermes/* (intentaste $remote_ref)" ;;
  esac
  if [ "$local_sha" = "$ZERO" ]; then
    case "$remote_ref" in
      refs/heads/hermes/*) continue ;;   # el respaldo hermes/X se borra cuando sale el PR (17-oct, Juan)
      *) bloquear "borrar ramas remotas no está permitido ($remote_ref)" ;;
    esac
  fi
  if [ "$remote_sha" != "$ZERO" ] && [ "$flota" != si ] && ! git merge-base --is-ancestor "$remote_sha" "$local_sha" 2>/dev/null; then
    bloquear "force push no está permitido ($remote_ref)"
  fi
  alc=$(python3 "$AM" alcance-push "$rama" "$TOP" 2>"$ERR_F") || bloquear "$rama: $(tr '\n' ' ' < "$ERR_F" | head -c 400)"
  read -r regla dest <<< "$alc"
  [ -n "${regla:-}" ] && [ -n "${dest:-}" ] || bloquear "$rama: apps_mono.py no dio la regla ni la carpeta («$alc»)"
  mb=$(git merge-base origin/main "$local_sha" 2>/dev/null) || bloquear "$rama: no encuentro el merge-base con origin/main"
  lista=$(git diff --no-relative --no-renames --name-only "$mb" "$local_sha" 2>"$ERR_F") \
    || bloquear "$rama: no pude calcular el diff ($(head -c 300 "$ERR_F"))"
  malos=()
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    case "$f" in
      "$dest"/.github/*) malos+=("$f") ;;
      "$dest"/*) ;;
      *) malos+=("$f") ;;
    esac
  done <<< "$lista"
  if [ ${#malos[@]} -gt 0 ]; then
    echo "[guardia monorepo] BLOQUEADO: $rama ($regla) toca ${#malos[@]} archivo(s) fuera de $dest/ o dentro de $dest/.github/:" >&2
    printf '  %s\n' "${malos[@]:0:10}" >&2
    [ ${#malos[@]} -gt 10 ] && echo "  … y $(( ${#malos[@]} - 10 )) más" >&2
    exit 1
  fi
done
exit 0
