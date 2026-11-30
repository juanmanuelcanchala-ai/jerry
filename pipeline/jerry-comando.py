#!/usr/bin/env python3
"""jerry-comando.py: corre en producción un comando artisan `jerry:*` de lista blanca, por el workflow jerry-comando.yml.

Pedido de Juan (29-nov): los arreglos de datos en producción que NO son plata los corre Jerry. Se escriben como
comandos artisan `jerry:<nombre>` (en seco por defecto, `--si` para aplicar), entran por PR con revisión y, ya en
main y desplegados, se corren desde aquí.

    jerry-comando.py <app> <jerry:comando> [args ...] [--si]
    jerry-comando.py ultimas [N]                       las últimas corridas (state/jerry-comando.jsonl)

    app: accounts, conversations o communities

Cómo funciona:
- Comprueba lo mismo que el workflow:
  - el comando es `jerry:<nombre>` y los args solo llevan letras, números y `_ . , : = / + -`;
  - el comando está en un solo archivo de apps/<app>/back/app en origin/main y tiene la opción `--si`;
  - su código no nombra cobros, facturas, planes, créditos, Stripe ni Hotmart (eso sigue siendo de Juan).
- Dispara jerry-comando.yml en main con el GitHub de Jerry, espera a que termine e imprime la salida del comando.
  El workflow corre `vapor command production` en el CLI de Vapor de la app.
- Sin --si corre en seco. Con --si, solo si en las últimas 24 h corrió bien en seco con la misma app, comando y args.
- Cada corrida queda en ~/pipeline/state/jerry-comando.jsonl. Con state/jerry-comando-off no corre nada.

Lo que NO se hace con esto: plata (cobros, facturas, planes, créditos, reembolsos), migraciones, borrar tablas,
nada que no esté en un comando revisado y mergeado. La salida del comando se imprime: los comandos jerry:* muestran
ids y conteos, nunca correos, teléfonos ni textos de clientes.

Salidas:
- 0: bien.
- 2: no corresponde o falta correrlo en seco; el porqué va en el mensaje.
- 3: el workflow o el comando fallaron.
- 4: apagado.
- 1: error.
"""
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
REGISTRO = ST / "jerry-comando.jsonl"
REPO = Path(os.environ.get("JERRY_COMANDO_REPO") or HOME / "repos" / "Funnelchat")
GH_REPO = "Funnelchat20/Funnelchat"
WORKFLOW = "jerry-comando.yml"
APPS = ("accounts", "conversations", "communities")
COMANDO_RE = re.compile(r"^jerry:[a-z0-9][a-z0-9:-]{0,80}$")
ARG_RE = re.compile(r"^[A-Za-z0-9_.,:=/+-]{1,200}$")
MAX_ARGS, MAX_LINEA = 30, 600
SI_RE = re.compile(r"\{\s*--si\b|InputOption\(\s*['\"]si['\"]")
# Igual que .github/scripts/jerry_comando.py del monorepo: si se cambia uno, se cambia el otro.
DINERO_RE = re.compile(
    r"stripe|hotmart|cashier|payment|invoice|factur|billing|subscription|suscripci|wallet|credit|cr[eé]dito|cobr[oa]"
    r"|refund|reembols|\bcharge|price|precio|\bplan(?:es|s)?\b|plan_id|PlanService|Plan::|\\Plan\b",
    re.I,
)
SECO_VALE_S = 24 * 3600
BUSCAR_RUN_S, ESPERA_MAX_S, PASO_S = 120, 25 * 60, 10
MARCA_INI, MARCA_FIN = "=== jerry-comando: salida ===", "=== jerry-comando: fin ==="


class NoCorresponde(Exception):
    """No se corre (salida 2): el texto explica por qué."""


def _git(*args):
    p = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=180)
    return p.returncode, p.stdout


def _gh(*args, timeout=120):
    p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def validar_comando(comando):
    if not COMANDO_RE.match(comando or ""):
        raise NoCorresponde(f"el comando tiene que ser jerry:<nombre> en minúsculas (llegó {comando!r})")


def validar_args(tokens):
    if len(tokens) > MAX_ARGS:
        raise NoCorresponde(f"demasiados argumentos ({len(tokens)}; máximo {MAX_ARGS})")
    for t in tokens:
        if not ARG_RE.match(t):
            raise NoCorresponde(f"argumento no permitido: {t!r} (solo letras, números y _ . , : = / + -; "
                                "nada de correos ni textos: ids)")
        if t.startswith("--si=") or t.startswith("--env"):
            raise NoCorresponde(f"{t} no va en los argumentos")
    if len(" ".join(tokens)) > MAX_LINEA:
        raise NoCorresponde("la línea es demasiado larga")


def revisar_codigo(texto, comando):
    if not SI_RE.search(texto):
        raise NoCorresponde(f"{comando} no tiene la opción --si: los comandos jerry:* corren en seco salvo con --si")
    m = DINERO_RE.search(texto)
    if m:
        raise NoCorresponde(f"{comando} toca plata ({m.group(0)!r} en su código): cobros, facturas, planes y "
                            "créditos son de Juan")


def buscar_en_main(app, comando):
    """El código del comando en origin/main (un solo archivo de apps/<app>/back/app)."""
    rc, _ = _git("fetch", "-q", "origin", "main")
    if rc != 0:
        raise RuntimeError("no pude traer origin/main del monorepo")
    patron = "['\"]" + comando + "([[:space:]'\"{]|$)"
    rc, out = _git("grep", "-lE", patron, "origin/main", "--", f"apps/{app}/back/app")
    archivos = [x.split(":", 1)[1] for x in out.splitlines() if x.strip()]
    if not archivos:
        raise NoCorresponde(f"{comando} no está en origin/main de {app}: primero el PR con el comando y sus tests "
                            "tiene que estar mergeado y desplegado")
    if len(archivos) > 1:
        raise NoCorresponde(f"{comando} aparece en {len(archivos)} archivos de {app}: {', '.join(archivos)}")
    rc, texto = _git("show", f"origin/main:{archivos[0]}")
    if rc != 0:
        raise RuntimeError(f"no pude leer {archivos[0]} de origin/main")
    revisar_codigo(texto, comando)
    return archivos[0]


def _leer_registro():
    try:
        return [json.loads(x) for x in REGISTRO.read_text().splitlines() if x.strip()]
    except FileNotFoundError:
        return []


def _anotar(fila):
    ST.mkdir(parents=True, exist_ok=True)
    with open(REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(fila, ensure_ascii=False) + "\n")


def corrio_en_seco(app, comando, args, ahora=None):
    ahora = ahora or time.time()
    return any(r.get("app") == app and r.get("comando") == comando and r.get("args") == args and not r.get("si")
               and r.get("conclusion") == "success" and ahora - float(r.get("ts") or 0) < SECO_VALE_S
               for r in _leer_registro())


def _buscar_run(id_corrida):
    limite = time.time() + BUSCAR_RUN_S
    while time.time() < limite:
        rc, out, _ = _gh("run", "list", "--repo", GH_REPO, "--workflow", WORKFLOW, "--event", "workflow_dispatch",
                         "--limit", "20", "--json", "databaseId,displayTitle,url")
        if rc == 0:
            for r in json.loads(out or "[]"):
                if id_corrida in (r.get("displayTitle") or ""):
                    return r["databaseId"], r.get("url") or ""
        time.sleep(PASO_S)
    raise RuntimeError("disparé el workflow pero no aparece la corrida")


def _esperar(run_id):
    limite = time.time() + ESPERA_MAX_S
    while time.time() < limite:
        rc, out, _ = _gh("run", "view", str(run_id), "--repo", GH_REPO, "--json", "status,conclusion")
        if rc == 0:
            d = json.loads(out or "{}")
            if d.get("status") == "completed":
                return d.get("conclusion") or "?"
        time.sleep(PASO_S)
    return "timeout"


def salida_del_log(log):
    """Lo que imprimió el comando (entre las marcas del paso «Ejecutar») y los ::error:: del workflow."""
    lineas, dentro, errores = [], False, []
    for crudo in log.splitlines():
        texto = crudo.split("\t", 2)[-1]
        texto = re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ?", "", texto)
        if "##[error]" in texto or texto.startswith("::error::"):
            errores.append(re.sub(r"^.*?(##\[error\]|::error::)", "", texto))
        if MARCA_INI in texto:
            dentro = True
            continue
        if MARCA_FIN in texto:
            dentro = False
            continue
        if dentro and not texto.startswith("##["):
            lineas.append(texto)
    return "\n".join(lineas[-400:]), errores


def correr(app, comando, args, si):
    if (ST / "jerry-comando-off").exists():
        print("jerry-comando está apagado (state/jerry-comando-off): no corro nada.")
        return 4
    if app not in APPS:
        raise NoCorresponde(f"app no permitida: {app!r} (solo {', '.join(APPS)})")
    validar_comando(comando)
    validar_args(args)
    archivo = buscar_en_main(app, comando)
    if si and not corrio_en_seco(app, comando, args):
        raise NoCorresponde("primero en seco: corre lo mismo sin --si, revisa la salida y después repite con --si "
                            "(vale 24 h)")
    id_corrida = time.strftime("%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    linea = " ".join([comando, *args, *(["--si"] if si else [])])
    print(f"{'APLICA' if si else 'En seco'} en {app} (producción): {linea}\n  código: {archivo} (origin/main)")
    rc, _, err = _gh("workflow", "run", WORKFLOW, "--repo", GH_REPO, "--ref", "main", "-f", f"app={app}",
                     "-f", f"comando={comando}", "-f", f"args={' '.join(args)}", "-f", f"aplicar={'true' if si else 'false'}",
                     "-f", f"id={id_corrida}")
    if rc != 0:
        raise RuntimeError(f"no pude disparar {WORKFLOW}: {(err or '').strip()[:300]}")
    run_id, url = _buscar_run(id_corrida)
    print(f"  corrida: {url}")
    conclusion = _esperar(run_id)
    rc, log, _ = _gh("run", "view", str(run_id), "--repo", GH_REPO, "--log", timeout=180)
    salida, errores = salida_del_log(log if rc == 0 else "")
    if salida:
        print("\n--- salida del comando ---\n" + salida + "\n--- fin ---")
    for e in errores[:10]:
        print(f"  error del workflow: {e}")
    _anotar({"ts": int(time.time()), "app": app, "comando": comando, "args": args, "si": si, "id": id_corrida,
             "run": run_id, "url": url, "conclusion": conclusion, "archivo": archivo,
             "encargo": os.environ.get("JERRY_ENCARGO") or None})
    if conclusion != "success":
        print(f"El workflow terminó en {conclusion}.")
        return 3
    print("Listo." if si else "Listo en seco. Si la salida está bien, repite con --si.")
    return 0


def ultimas(n):
    for r in _leer_registro()[-n:]:
        print(f"{time.strftime('%d-%m %H:%M', time.gmtime(r.get('ts') or 0))} UTC {r.get('app')} {r.get('comando')} "
              f"{' '.join(r.get('args') or [])} {'--si' if r.get('si') else '(en seco)'} → {r.get('conclusion')} "
              f"{r.get('url') or ''}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    try:
        if argv[0] == "ultimas":
            return ultimas(int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else 10)
        if len(argv) < 2:
            raise NoCorresponde("uso: jerry-comando.py <app> <jerry:comando> [args ...] [--si]")
        app, comando, resto = argv[0], argv[1], argv[2:]
        si = "--si" in resto
        args = [x for x in resto if x != "--si"]
        return correr(app, comando, args, si)
    except NoCorresponde as ex:
        print(f"No corresponde: {ex}")
        return 2
    except Exception as ex:   # noqa: BLE001
        print(f"Error: {ex}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
