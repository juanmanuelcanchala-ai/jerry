#!/usr/bin/env python3
"""Caracterización (mapa de agentes, bloque «Calidad del sistema»), 28-nov.

Juan (28-nov): completar el agente que «fija con tests los flujos críticos del código legado: mensajes, webhooks, campañas y
cobros». Estaba frenado esperando la lista de flujos del CTO; la lista ahora sale del código:
~/pipeline/state/caracterizacion/flujos.json (por flujo: app, archivos de entrada, símbolos, pruebas que ya existen, cobertura
y qué falta fijar).

Cada día hábil (timer jerry-caracterizacion) toma el flujo con MENOS cobertura y lanza UN encargo (encargo.py nuevo, prioridad
normal, --sin-entrega, --app) que escribe pruebas de caracterización: fijan lo que el código hace HOY (también lo raro), no
cambian código de producción y, si encuentran un bug, lo anotan en el PR sin arreglarlo. El encargo abre un PR solo de
pruebas (rama hermes/<regla>-carac-<flujo>-v<n>) que sale por el camino rápido de pasada-prs.py como cualquier otro.

Ritmo: uno a la vez. No lanza si hay un encargo de caracterización vivo o un PR de caracterización abierto (lo mira también
en GitHub por el nombre de la rama), ni si el último se lanzó hace menos de CADENCIA_S (el timer corre de lunes a viernes).
Elección: nivel = cobertura del inventario (nula 0, baja 1, media 2, alta 3) + PRs de caracterización ya mergeados del flujo;
gana el nivel más bajo, después la criticidad más alta, después menos pruebas que hoy nombran sus símbolos (git grep en
origin/main) y después menos intentos. Un flujo con FALLAS_MAX intentos seguidos sin PR mergeado queda «trabado» (se salta y
se dice en el log); uno que el encargo encontró ya cubierto queda «cubierto».

Avance por flujo en ~/pipeline/state/caracterizacion/avance.json (intentos: encargo, rama, PR, estado, pruebas, bugs).
Interruptor: state/caracterizacion-off.

Uso: caracterizacion.py [--seco] [--flujo <id>] [--forzar]
     caracterizacion.py estado
  --seco    dice qué flujo toca y muestra el texto completo del encargo, sin lanzar ni guardar
  --flujo   ese flujo (probar o relanzar uno a mano; respeta «uno a la vez»)
  --forzar  sin la espera de CADENCIA_S (no salta el interruptor ni «uno a la vez»)
"""
import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
DIR = ST / "caracterizacion"
FLUJOS = DIR / "flujos.json"
AVANCE = DIR / "avance.json"
OFF = ST / "caracterizacion-off"
BASE = HOME / "encargos"
CLON = HOME / "repos" / "Funnelchat"
REPO = "Funnelchat20/Funnelchat"
ENCARGO = PIPE / "encargo.py"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}

CADENCIA_S = 20 * 3600          # el timer corre de lunes a viernes; esto evita dos el mismo día (Persistent, a mano)
FALLAS_MAX = 2                  # intentos seguidos sin PR mergeado: el flujo queda trabado
VIVOS = ("en_cola", "corriendo", "entregando", "pausado")
FINALES = ("mergeado", "cerrado", "sin_pr")
NIVEL = {"nula": 0, "baja": 1, "media": 2, "alta": 3}
PROHIBIDAS = ("apps/wapi-go/", "packages/wapi-gateway/", "packages/platform-gate/")
APPS_PROHIBIDAS = {"wapi-go", "wapi-gateway", "platform-gate"}
REGLA = {"whalinks": "wha-link"}            # carpeta de apps/ -> regla de apps_mono (worktree WTS/<regla>/…)
RAMA_RE = re.compile(r"^hermes/[a-z0-9-]+-carac-[a-z0-9-]+$")
# lo que gatekeeper.py cuenta como prueba (su TEST_RE) más los *_test.go de Go (gatekeeper no los reconoce, pero en una ruta
# sin palabras de pagos o auth no suben el nivel): fuera de eso, un archivo de app/ o database/ con nombre de pagos o auth
# sube el PR a crítico (probado el 28-nov) y queda esperando a Juan
TEST_RE = re.compile(r"(^|/)tests?/|Test\.php$|(^|/)test_[^/]*\.py$|_test\.py$|_test\.go$|\.(test|spec)\.[jt]sx?$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,60}$")


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + m, flush=True)


def leer(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def guardar(p, d):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_suffix(p.suffix + ".tmp")
    t.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    t.replace(p)


def gh_json(*a, timeout=90):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(a[:3])}: {(r.stderr or r.stdout).strip()[-200:]}")
    return json.loads(r.stdout or "null")


# ---------------------------------------------------------------- inventario

def cargar_flujos(path=FLUJOS):
    """Los flujos válidos y activos del inventario. Nada de wapi-go, wapi-gateway ni platform-gate (ni por app ni por ruta)."""
    d = leer(path, {}) or {}
    out, vistos = [], set()
    for f in d.get("flujos") or []:
        if not isinstance(f, dict) or f.get("activo") is False:
            continue
        fid, app = str(f.get("id") or ""), str(f.get("app") or "")
        if not ID_RE.fullmatch(fid) or fid in vistos or not re.fullmatch(r"[a-z0-9-]+", app) or app in APPS_PROHIBIDAS:
            continue
        rutas = [str(x) for x in (f.get("entrada") or []) + (f.get("pruebas_existentes") or [])]
        if not f.get("entrada") or any(r.startswith(PROHIBIDAS) for r in rutas):
            continue
        vistos.add(fid)
        out.append(f)
    return out


def slug(f):
    s = f["id"][len(f["app"]) + 1:] if f["id"].startswith(f["app"] + "-") else f["id"]
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]", "-", s)).strip("-")[:40] or "flujo"


def regla_de(app):
    return REGLA.get(app, app)


# ---------------------------------------------------------------- avance

def intentos(av, fid):
    return ((av.get("flujos") or {}).get(fid) or {}).get("intentos") or []


def mergeados(av, fid):
    return sum(1 for i in intentos(av, fid) if i.get("estado") == "mergeado")


def trabado(av, fid):
    """FALLAS_MAX intentos seguidos (los últimos) que terminaron sin PR mergeado."""
    ult = [i for i in intentos(av, fid) if i.get("estado") in FINALES][-FALLAS_MAX:]
    return len(ult) >= FALLAS_MAX and all(i.get("estado") != "mergeado" for i in ult)


def cubierto(av, fid):
    return ((av.get("flujos") or {}).get(fid) or {}).get("cubierto") is True


def estado_encargo(eid, base=BASE):
    if not eid or re.sub(r"[^A-Za-z0-9._-]", "", eid) != eid:
        return {}
    return leer(base / eid / "estado.json", {}) or {}


def entrega_de(eid, base=BASE):
    e = leer(base / eid / "ENTREGA.json", {}) if eid and re.sub(r"[^A-Za-z0-9._-]", "", eid) == eid else {}
    c = (e or {}).get("caracterizacion")
    return c if isinstance(c, dict) else {}


def pr_de_rama(rama, gh_f=gh_json):
    """El PR (el más nuevo) de esa rama, en cualquier estado, o None."""
    prs = gh_f("pr", "list", "-R", REPO, "--state", "all", "--head", rama, "--limit", "5",
               "--json", "number,url,state,mergedAt") or []
    prs = sorted(prs, key=lambda p: -int(p.get("number") or 0))
    return prs[0] if prs else None


def pr_estado(n, gh_f=gh_json):
    return gh_f("pr", "view", str(int(n)), "-R", REPO, "--json", "number,url,state,mergedAt,files") or {}


def no_prueba(files):
    """Archivos del PR que gatekeeper.py no cuenta como prueba (un PR de caracterización no debería tener ninguno)."""
    rutas = [str((x or {}).get("path") or "") for x in files or []]
    return [r for r in rutas if r and not TEST_RE.search(r)]


def actualizar(av, gh_f=gh_json, base=BASE, ahora=None):
    """Lleva cada intento abierto a su estado: lanzado (encargo vivo) -> pr_abierto -> mergeado | cerrado; o sin_pr si el
    encargo terminó sin PR. Devuelve la lista de cambios (para el log)."""
    ahora = int(ahora or time.time())
    cambios = []
    for fid, fl in (av.get("flujos") or {}).items():
        for i in fl.get("intentos") or []:
            if i.get("estado") in FINALES:
                continue
            try:
                if i.get("estado") == "lanzado":
                    st = estado_encargo(i.get("encargo"), base)
                    if st.get("estado") in VIVOS:
                        continue
                    ent = entrega_de(i.get("encargo"), base)
                    for k in ("pruebas", "bugs", "casos", "no_hecho"):
                        if ent.get(k) not in (None, "", []):
                            i[k] = ent[k]
                    pr = pr_de_rama(i["rama"], gh_f) if i.get("rama") else None
                    if not pr:
                        if st.get("estado") in (None, "") and ahora - int(i.get("lanzado_at") or 0) < 3600:
                            continue   # recién lanzado y todavía sin estado.json
                        i["estado"] = "sin_pr"
                        i["motivo"] = str(ent.get("no_hecho") or f"el encargo terminó «{st.get('estado') or '?'}» sin PR")[:300]
                        i["fin_at"] = ahora
                        if ent.get("ya_cubierto") is True:
                            fl["cubierto"] = True
                        cambios.append(f"{fid}: sin PR ({i['motivo'][:120]})")
                        continue
                    i["pr"], i["pr_n"] = pr.get("url"), pr.get("number")
                    i["estado"] = "pr_abierto"
                    cambios.append(f"{fid}: PR {pr.get('url')}")
                if i.get("estado") == "pr_abierto" and i.get("pr_n"):
                    v = pr_estado(i["pr_n"], gh_f)
                    if "fuera_de_pruebas" not in i and v.get("files") is not None:
                        i["fuera_de_pruebas"] = no_prueba(v.get("files"))[:10]
                        if i["fuera_de_pruebas"]:
                            cambios.append(f"{fid}: el PR toca archivos que no son pruebas: {', '.join(i['fuera_de_pruebas'][:3])}")
                    s = str(v.get("state") or "").upper()
                    if s == "MERGED":
                        i["estado"], i["fin_at"] = "mergeado", ahora
                        fl["ultimo_mergeado_at"] = ahora
                        cambios.append(f"{fid}: PR #{i['pr_n']} mergeado")
                    elif s == "CLOSED":
                        i["estado"], i["fin_at"] = "cerrado", ahora
                        cambios.append(f"{fid}: PR #{i['pr_n']} cerrado sin merge")
            except Exception as ex:
                cambios.append(f"{fid}: no pude actualizar ({str(ex)[:150]})")
    return cambios


def ocupado(av, abiertos, base=BASE):
    """Motivo para no lanzar otro (uno a la vez), o None."""
    for fid, fl in (av.get("flujos") or {}).items():
        for i in fl.get("intentos") or []:
            if i.get("estado") == "lanzado" and estado_encargo(i.get("encargo"), base).get("estado") in VIVOS:
                return f"el encargo de {fid} ({i.get('encargo')}) sigue corriendo"
            if i.get("estado") == "lanzado" and not estado_encargo(i.get("encargo"), base):
                return f"el encargo de {fid} ({i.get('encargo')}) no tiene estado todavía"
            if i.get("estado") == "pr_abierto":
                return f"el PR de {fid} ({i.get('pr')}) sigue abierto"
    for p in abiertos or []:
        if RAMA_RE.match(str(p.get("headRefName") or "")):
            return f"hay un PR de caracterización abierto en GitHub (#{p.get('number')}, {p.get('headRefName')})"
    return None


def prs_carac_abiertos(gh_f=gh_json):
    prs = gh_f("pr", "list", "-R", REPO, "--state", "open", "--limit", "200", "--json", "number,headRefName,url") or []
    return [p for p in prs if RAMA_RE.match(str(p.get("headRefName") or ""))]


def ultimo_lanzado(av):
    return max((int(i.get("lanzado_at") or 0) for fl in (av.get("flujos") or {}).values() for i in fl.get("intentos") or []),
               default=0)


# ---------------------------------------------------------------- elección

def refs_pruebas(f, ref="origin/main", clon=CLON):
    """Cuántos archivos de prueba de la app nombran hoy algún símbolo del flujo (git grep en origin/main). None si no se pudo."""
    sims = [str(s) for s in f.get("simbolos") or [] if len(str(s)) >= 6][:6]
    if not sims:
        return None
    args = ["git", "-C", str(clon), "grep", "-l", "-F"]
    for s in sims:
        args += ["-e", s]
    try:
        r = subprocess.run(["nice", "-n", "10", *args, ref, "--", f"apps/{f['app']}/"], capture_output=True, text=True,
                           timeout=120, errors="replace")
    except Exception:
        return None
    if r.returncode not in (0, 1):
        return None
    rutas = {l.split(":", 1)[1] for l in r.stdout.splitlines() if ":" in l}
    return sum(1 for x in rutas if TEST_RE.search(x))


def nivel(f, av):
    return NIVEL.get(str(f.get("cobertura") or "").lower(), 1) + mergeados(av, f["id"])


def elegir(flujos, av, refs_f=refs_pruebas, solo=None):
    """(flujo, motivo) o (None, motivo). solo: el id pedido con --flujo."""
    saltados = []
    cand = []
    for f in flujos:
        if solo and f["id"] != solo:
            continue
        if not solo and cubierto(av, f["id"]):
            saltados.append(f"{f['id']} (cubierto)")
            continue
        if not solo and trabado(av, f["id"]):
            saltados.append(f"{f['id']} (trabado: {FALLAS_MAX} intentos sin PR mergeado)")
            continue
        cand.append(f)
    if not cand:
        return None, ("no existe el flujo " + solo) if solo else ("no quedan flujos para caracterizar"
                                                                  + (f"; saltados: {', '.join(saltados)}" if saltados else ""))
    clave = lambda f: (nivel(f, av), -int(f.get("criticidad") or 0))
    cand.sort(key=lambda f: (*clave(f), f["id"]))
    empate = [f for f in cand if clave(f) == clave(cand[0])]
    if len(empate) > 1:   # solo entre los empatados se mira cuántas pruebas los nombran hoy (git grep cuesta)
        refs = {f["id"]: refs_f(f) for f in empate}
        empate.sort(key=lambda f: (refs[f["id"]] if refs[f["id"]] is not None else 10**6, len(intentos(av, f["id"])), f["id"]))
        f = empate[0]
        por = f"refs en pruebas {refs[f['id']]}"
    else:
        f, por = cand[0], "único con ese nivel"
    motivo = (f"cobertura {f.get('cobertura') or '?'} + {mergeados(av, f['id'])} PR(s) mergeados = nivel {nivel(f, av)}, "
              f"criticidad {f.get('criticidad')}, {por}" + (f"; saltados: {', '.join(saltados)}" if saltados else ""))
    return f, motivo


# ---------------------------------------------------------------- encargo

PLANTILLA = """Caracterización del flujo «{nombre}» ({fid}, app {app}). Lo lanza ~/pipeline/caracterizacion.py, el agente de
Caracterización del mapa de Jerry 2.0: cada día hábil fija con pruebas UN flujo crítico del código legado. No lo pidió una
persona y no hay a quién entregarle nada: lo que dejes en ENTREGA.json lo lee caracterizacion.py.

Qué es una prueba de caracterización: fija lo que el código HACE HOY (no lo que debería hacer), para que un cambio futuro que
lo altere se note en el CI. Incluye los comportamientos raros: si el código hace algo extraño, la prueba lo fija tal cual,
con un comentario «Caracterización: comportamiento actual; posible bug, ver el PR».

El flujo (inventario en ~/pipeline/state/caracterizacion/flujos.json; confírmalo leyendo el código de origin/main, que pudo
cambiar desde el inventario):
- Entradas y núcleo:
{entrada}
- Símbolos: {simbolos}
- Pruebas que ya existen (léelas primero: no repitas lo que ya fijan y usa sus helpers, factories y fixtures):
{pruebas}
- Cobertura según el inventario: {cobertura}{cobertura_por}
- Qué falta fijar (punto de partida):
{falta}
- Qué hay que simular: {dependencias}
- Cómo se corren las pruebas de la app: {como_correr}
{notas}{previos}
Reglas de este encargo (además de las de la casa):
1. SOLO PRUEBAS. No cambies código de producción, configuración, phpunit.xml, composer.json, package.json ni archivos fuera
   de las carpetas de pruebas de apps/{app}/. Si hace falta una factory, un helper o un fixture para probar, va DENTRO de la
   carpeta de pruebas (p. ej. tests/Helpers/, tests/Fixtures/ o tests/Support/), nunca en database/factories ni en app/:
   la política de riesgo marca como crítico un archivo de app/ o database/ con nombre de pagos o de auth y el PR se queda
   esperando. Los archivos de prueba se llaman *Test.php, test_*.py, *_test.py o *.test.ts / *.spec.ts y viven en tests/
   (en Go, *_test.go junto a su paquete). Nada de dependencias nuevas (composer, npm, go.mod) para probar.
2. Fijan el comportamiento ACTUAL de origin/main: cada prueba pasa en verde contra main sin tocar nada. Nada de skip, todo,
   markTestIncomplete ni expectativas aflojadas para tapar un rojo.
3. Si encuentras un bug (algo que claramente está mal: datos que se pierden, un cobro o un envío doble, un permiso que
   falta), NO lo arregles: fija el comportamiento actual con su comentario y anótalo en el cuerpo del PR (sección «Posibles
   bugs encontrados (sin arreglar)») y en ENTREGA.json «bugs». No abras issues.
4. Nada de red real ni de servicios de terceros: simula el HTTP de los proveedores y las colas (Http::fake, Queue::fake,
   Bus::fake, Event::fake, Storage::fake, Mockery; en TypeScript, mocks del cliente) con payloads realistas tomados de los
   fixtures que ya existen o de la documentación del proveedor. Nunca datos reales de clientes, tokens ni secretos.
5. Entre 5 y 15 pruebas que cubran lo más importante de «qué falta fijar»: mejor pocas y sólidas que muchas frágiles. Que no
   dependan del orden, de la hora (congela el tiempo si el flujo depende de fechas) ni de datos de otras pruebas.
6. Corre solo los archivos de prueba nuevos y los que ya existían del flujo, dos veces, hasta que estén estables. La batería
   grande no hace falta: la corre el CI.
7. Rama y worktree: `git -C ~/repos/Funnelchat fetch -q origin main` y
   `git -C ~/repos/Funnelchat worktree add ~/repos/Funnelchat-wt/{regla}/{wt} -b {rama} origin/main`. Usa exactamente esa
   rama (así se reconoce el PR de caracterización). Commit «test({app}): caracterización de {corto}», sin Co-Authored-By.
8. PR contra main de Funnelchat20/Funnelchat con la etiqueta app:{app} y el título
   «test({app}): caracterización — {nombre_titulo}». Cuerpo en español, con estas secciones:
   «## Caracterización: <flujo>» (una línea: PR solo de pruebas del agente de Caracterización de Jerry 2.0, fija el
   comportamiento actual de `{fid}` sin tocar código de producción), «### Qué fija» (una línea por comportamiento),
   «### Posibles bugs encontrados (sin arreglar)» («Ninguno.» si no hay) y «### Cómo correrlas» (el comando).
   No cierra ninguna issue: nada de «Closes», «Fixes» ni issues nuevas. El cuerpo no pide aprobaciones ni esperas.
9. Con el PR abierto terminaste: no esperes el CI, no lo mergees ni lo despliegues (lo lleva el servicio de merge de Jerry;
   si el CI o el revisor piden cambios, llega un encargo de corrección).
10. Si al leer el código ves que el flujo ya está bien fijado por las pruebas que existen, no abras PR: dilo en «no_hecho»
    con las pruebas que ya lo cubren y pon "ya_cubierto": true.
11. ENTREGA.json: {{"texto": "<una línea: qué fijaste o por qué no>", "archivos": [], "caracterizacion": {{"flujo": "{fid}",
    "pr": "<url del PR o null>", "rama": "{rama}", "pruebas": ["<archivo de prueba nuevo>", ...], "casos": <número de
    pruebas nuevas>, "bugs": ["<una línea por posible bug>"], "no_hecho": "<si no abriste PR, por qué; si no, null>",
    "ya_cubierto": false}}}}. NO pongas «prs» (no hay a quién avisar). «para_juan» solo si algo te bloqueó de verdad.
"""


def _lista(xs, vacio="  (ninguna)"):
    xs = [str(x) for x in xs or [] if str(x).strip()]
    return "\n".join(f"  - {x}" for x in xs) if xs else vacio


def armar(f, av):
    """(titulo, texto, rama, worktree) del encargo de ese flujo."""
    n = len(intentos(av, f["id"])) + 1
    regla = regla_de(f["app"])
    s = slug(f)
    rama = f"hermes/{regla}-carac-{s}-v{n}"
    wt = f"carac-{s}-v{n}"
    previos = []
    for k, i in enumerate(intentos(av, f["id"]), 1):
        previos.append(f"  - intento {k} ({i.get('estado')}): " + ", ".join(
            x for x in (i.get("pr") or "", (f"encargo ~/encargos/{i['encargo']}" if i.get("encargo") else ""),
                        str(i.get("motivo") or "")[:200]) if x))
    nombre = re.sub(r"\s+", " ", str(f.get("nombre") or f["id"])).strip()
    corto = s.replace("-", " ")   # el commit: «test(<app>): caracterización de webhook stripe»
    texto = PLANTILLA.format(
        nombre=nombre, fid=f["id"], app=f["app"], regla=regla, rama=rama, wt=wt, corto=corto,
        nombre_titulo=nombre[:90].rstrip(" .,;:"),
        entrada=_lista(f.get("entrada")), simbolos=", ".join(str(x) for x in f.get("simbolos") or []) or "(sin símbolos)",
        pruebas=_lista(f.get("pruebas_existentes")), cobertura=f.get("cobertura") or "?",
        cobertura_por=f" — {f['cobertura_por']}" if f.get("cobertura_por") else "",
        falta=_lista(f.get("falta_fijar"), "  (revisa el código y elige lo más importante)"),
        dependencias=f.get("dependencias_externas") or "lo que use el flujo",
        como_correr=f.get("como_correr") or f"mira apps/{f['app']}/AGENTS.md",
        notas=f"- Notas: {f['notas']}\n" if f.get("notas") else "",
        previos=("Intentos anteriores de este flujo (léelos: no repitas lo que falló):\n" + "\n".join(previos) + "\n")
        if previos else "")
    titulo = f"Caracterización: {nombre}"[:110]
    return titulo, texto, rama, wt


def lanzar(titulo, texto, app, clave):
    """encargo.py nuevo (prioridad normal, sin entrega, con la app). -> id del encargo."""
    DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=DIR, prefix="encargo-", suffix=".md", delete=False) as t:
        t.write(texto)
    try:
        r = subprocess.run(["python3", str(ENCARGO), "nuevo", "--titulo", titulo, "--archivo", t.name, "--sin-entrega",
                            "--app", app, "--quien", "Caracterización (agente de calidad de Jerry 2.0)", "--clave", clave],
                           capture_output=True, text=True, env=ENV, timeout=120)
    finally:
        Path(t.name).unlink(missing_ok=True)
    eid = (r.stdout or "").strip().splitlines()[-1:] or [""]
    if r.returncode or not re.fullmatch(r"[A-Za-z0-9._-]+", eid[0]):
        raise RuntimeError(f"encargo.py nuevo falló (rc {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}")
    return eid[0]


# ---------------------------------------------------------------- comandos

def pasada(seco=False, solo=None, forzar=False, gh_f=gh_json, lanzar_f=lanzar, refs_f=refs_pruebas, ahora=None,
           flujos_path=FLUJOS, avance_path=AVANCE, base=BASE):
    """Una pasada. Devuelve un dict con lo que pasó ({"lanzado": id} | {"espera": motivo} | {"seco": texto} | …)."""
    ahora = int(ahora or time.time())
    if OFF.exists() and not seco:
        log("apagado (state/caracterizacion-off)")
        return {"apagado": True}
    flujos = cargar_flujos(flujos_path)
    if not flujos:
        log(f"sin flujos en {flujos_path}")
        return {"error": "sin flujos"}
    av = leer(avance_path, {}) or {}
    av.setdefault("flujos", {})
    for c in actualizar(av, gh_f, base, ahora):
        log(c)
    if not seco:
        av["ultima_pasada"] = ahora
        guardar(avance_path, av)
    try:
        abiertos = prs_carac_abiertos(gh_f)
    except Exception as ex:
        log(f"no pude listar los PRs abiertos ({str(ex)[:150]}): no lanzo")
        return {"espera": "sin lista de PRs abiertos"}
    occ = ocupado(av, abiertos, base)
    if occ:
        log(f"espera: {occ}")
        if not seco:
            return {"espera": occ}
    ult = ultimo_lanzado(av)
    if not forzar and ahora - ult < CADENCIA_S:
        m = f"el último se lanzó hace {(ahora - ult) // 3600} h (cadencia {CADENCIA_S // 3600} h)"
        log(f"espera: {m}")
        if not seco:
            return {"espera": m}
    f, motivo = elegir(flujos, av, refs_f, solo)
    if not f:
        log(motivo)
        return {"nada": motivo}
    titulo, texto, rama, wt = armar(f, av)
    clave = f"caracterizacion:{f['id']}:v{len(intentos(av, f['id'])) + 1}"
    log(f"toca {f['id']}: {motivo}")
    if seco:
        print(f"\n=== encargo que lanzaría (en seco) ===\ntítulo: {titulo}\nrama: {rama}\n"
              f"comando: encargo.py nuevo --titulo … --archivo <texto> --sin-entrega --app {f['app']} "
              f"--quien 'Caracterización (agente de calidad de Jerry 2.0)' --clave {clave}\n--- texto ---\n{texto}")
        return {"seco": texto, "flujo": f["id"], "rama": rama, "espera_real": occ}
    eid = lanzar_f(titulo, texto, f["app"], clave)
    fl = av["flujos"].setdefault(f["id"], {})
    fl.setdefault("intentos", []).append({"encargo": eid, "rama": rama, "lanzado_at": ahora, "estado": "lanzado",
                                          "motivo_eleccion": motivo})
    guardar(avance_path, av)
    log(f"lanzado {eid} ({f['id']}, rama {rama})")
    return {"lanzado": eid, "flujo": f["id"], "rama": rama}


def estado(flujos_path=FLUJOS, avance_path=AVANCE):
    flujos = cargar_flujos(flujos_path)
    av = leer(avance_path, {}) or {}
    print(f"{'flujo':<44} {'app':<14} cob.  crit nivel intentos merg. último")
    for f in sorted(flujos, key=lambda f: (nivel(f, av), -int(f.get("criticidad") or 0), f["id"])):
        its = intentos(av, f["id"])
        u = its[-1] if its else {}
        marca = " cubierto" if cubierto(av, f["id"]) else (" TRABADO" if trabado(av, f["id"]) else "")
        print(f"{f['id']:<44} {f['app']:<14} {str(f.get('cobertura') or '?'):<5} {f.get('criticidad', '?'):<4} "
              f"{nivel(f, av):<5} {len(its):<8} {mergeados(av, f['id']):<5} "
              f"{(u.get('estado') or '-')}{(' ' + u['pr']) if u.get('pr') else ''}{marca}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("accion", nargs="?", default="pasada", choices=("pasada", "estado"))
    ap.add_argument("--seco", action="store_true")
    ap.add_argument("--flujo")
    ap.add_argument("--forzar", action="store_true")
    a = ap.parse_args(argv)
    if a.accion == "estado":
        estado()
        return 0
    DIR.mkdir(parents=True, exist_ok=True)
    with (DIR / "caracterizacion.lock").open("a") as lf:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("otra pasada sigue corriendo")
            return 0
        try:
            pasada(seco=a.seco, solo=a.flujo, forzar=a.forzar)
        except Exception as ex:
            log(f"error: {type(ex).__name__}: {str(ex)[:300]}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
