#!/usr/bin/env python3
"""Mantenimiento (mapa de agentes): mide cada semana la duplicación de código y abre UN PR chico que la baja sin cambiar el
comportamiento.

Medición (v1, 19-oct): jscpd (~/pipeline/mantenimiento/node_modules, versión fija), sin LLM y sin tocar los clones: copia el
árbol con `git archive` a una carpeta temporal. Solo código de producción: deja afuera tests, migraciones, traducciones,
vendor y archivos generados. Guarda ~/pipeline/state/mantenimiento/<fecha>.json y publica en #reporte-diario el % duplicado,
el cambio contra la medición anterior y los bloques más grandes.
28-nov: mide el MONOREPO (origin/main de ~/repos/Funnelchat, una carpeta por app; MEDIR). Antes medía los repos viejos de
~/Funnelchat y ~/repos, congelados desde el corte del 16/17-nov (accounts seguía en 11c9ec2f5 del 16-nov). Nunca wapi-go,
wapi-gateway ni platform-gate.

PR semanal (28-nov, Juan: completar el agente que «abre PRs chicos que la bajan sin cambiar el comportamiento»): después de
medir elige UN bloque duplicado chico (LINEAS_MIN-LINEAS_MAX líneas) y seguro (elegir_bloque):
  - fuera de las apps de plata, de solo Juan o de webhooks (EXCLUIR_APPS) y de las rutas que risk-policy.yml marca alto o
    crítico, más las de RIESGO_RE (auth, pagos, planes, webhooks, deploy, migraciones, rutas, config…);
  - nunca un bloque (huella del fragmento) ni un par de archivos que ya se intentó (state/mantenimiento-prs.json);
  - primero el que tiene pruebas que nombran sus archivos, después back antes que front (un refactor de pantalla es más
    arriesgado), después el que está dentro de un mismo archivo (un método privado lo resuelve), después el más largo;
y lanza un encargo (encargo.py nuevo, prioridad normal, --sin-entrega, --app) que hace el refactor con pruebas antes y
después y abre un PR (rama hermes/<regla>-dup-h<huella>) que sale por el camino rápido. Uno por semana como mucho
(SEMANA_S desde el anterior), nunca con otro encargo de mantenimiento vivo ni con un PR de mantenimiento abierto.
Interruptor solo del PR: state/mantenimiento-prs-off (la medición sigue).

Lo corre el timer fischer-mantenimiento (lunes 11:00 UTC).
  --probar / --seco    mide e imprime (con el bloque elegido y el texto completo del encargo) sin publicar, guardar ni lanzar
  --apps a,b           mide solo esas apps (pruebas)
  --desde-medicion     no mide: usa la última medición guardada para elegir el bloque (con --seco, para ver qué lanzaría)
"""
import hashlib
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
OUT_D = ST / "mantenimiento"
REG = ST / "mantenimiento-prs.json"
OFF_PRS = ST / "mantenimiento-prs-off"
JSCPD = PIPE / "mantenimiento" / "node_modules" / ".bin" / "jscpd"
POLITICA = PIPE / "risk-policy.yml"
ENCARGO = PIPE / "encargo.py"
BASE = HOME / "encargos"
CLON = HOME / "repos" / "Funnelchat"
RO = HOME / "repos" / "ro" / "Funnelchat"
REPO = "Funnelchat20/Funnelchat"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))

ARGS = sys.argv[1:]
PROBAR = "--probar" in ARGS or "--seco" in ARGS
DESDE_MEDICION = "--desde-medicion" in ARGS
# nombre en el reporte (el mismo que antes para seguir la tendencia) -> carpeta del monorepo
MEDIR = {"accounts": "apps/accounts", "conversations": "apps/conversations", "communities": "apps/communities",
         "super-agents": "apps/super-agents", "nova": "apps/nova", "frontend-library": "packages/frontend-library",
         "backoffice": "apps/backoffice", "stats": "apps/stats", "whalinks": "apps/whalinks"}
NUNCA = ("apps/wapi-go", "packages/wapi-gateway", "packages/platform-gate")
FORMATOS = "php,typescript,tsx,javascript,jsx,python"
IGNORAR = ",".join(("**/tests/**", "**/test/**", "**/__tests__/**", "**/*.test.*", "**/*.spec.*", "**/migrations/**",
                    "**/database/**", "**/locales/**", "**/lang/**", "**/i18n/**", "**/dist/**", "**/build/**", "**/public/**",
                    "**/vendor/**", "**/node_modules/**", "**/*.min.js", "**/*.d.ts", "**/alembic/**"))
MIN_TOKENS = 70
TOP = 3
# ---- PR semanal (28-nov)
LINEAS_MIN, LINEAS_MAX = 10, 60
CANDIDATOS_POR_APP = 300
REVISAR_PRUEBAS = 30            # git grep de pruebas solo para los mejores N (cuesta)
SEMANA_S = int(6.5 * 86400)
VIVOS = ("en_cola", "corriendo", "entregando", "pausado")
EXCLUIR_APPS = {"pay", "ads", "webhook-service", "wapi-go", "wapi-gateway", "platform-gate"}
RIESGO_RE = re.compile(r"(?i)(auth|login|logout|password|passwd|token|session|permission|polic|guard|role|middleware|oauth|"
                       r"payment|billing|wallet|stripe|hotmart|subscription|checkout|invoice|factura|pago|cobro|charge|refund|"
                       r"reembolso|plan|webhook|deploy|infra|terraform|docker|migration|alembic|seed|\.github|(^|/)config/|"
                       r"(^|/)routes/|vapor|serverless|\.env|security|crypt|secret|kernel|provider)")
TEST_RE = re.compile(r"(^|/)tests?/|Test\.php$|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$")
GENERICOS = {"index", "utils", "util", "helpers", "helper", "types", "constants", "main", "common", "base", "service",
             "controller", "model", "styles", "config", "app"}
RAMA_RE = re.compile(r"^hermes/[a-z0-9-]+-dup-h[0-9a-f]{8}$")
REGLA = {"whalinks": "wha-link"}


def commit_a_medir():
    """El commit a medir: origin/main del clon del monorepo (pasada-prs lo trae a menudo) o, si no, el HEAD de la copia ro."""
    for d, ref in ((CLON, "origin/main"), (RO, "HEAD")):
        r = subprocess.run(["git", "-C", str(d), "rev-parse", "--verify", "--quiet", ref + "^{commit}"], capture_output=True,
                           text=True)
        if r.returncode == 0:
            return d, r.stdout.strip()
    raise RuntimeError("no encontré origin/main del monorepo")


def huella(fragmento):
    return hashlib.sha1(re.sub(r"\s+", " ", fragmento or "").strip().encode()).hexdigest()[:12]


def _lado(f):
    return {"archivo": f["name"].removeprefix("./"), "ini": f["start"], "fin": f["end"]}


def candidatos_de(dups):
    """Los bloques de tamaño PR-chico de un reporte de jscpd (los más largos primero)."""
    out = []
    for b in sorted(dups or [], key=lambda x: -x["lines"]):
        if not LINEAS_MIN <= b["lines"] <= LINEAS_MAX:
            continue
        out.append({"lineas": b["lines"], "formato": b.get("format") or "", "a": _lado(b["firstFile"]),
                    "b": _lado(b["secondFile"]), "huella": huella(b.get("fragment")),
                    "fragmento": (b.get("fragment") or "")[:4000]})
        if len(out) >= CANDIDATOS_POR_APP:
            break
    return out


def medir(nombre, carpeta, clon, sha):
    with tempfile.TemporaryDirectory(prefix=f"mant-{nombre}-") as t:
        arch = subprocess.Popen(["git", "-C", str(clon), "archive", sha, carpeta], stdout=subprocess.PIPE)
        subprocess.run(["tar", "-x", "-C", t], stdin=arch.stdout, check=True)
        arch.wait()
        if not (Path(t) / carpeta).is_dir():
            raise RuntimeError(f"{carpeta} no está en {sha[:9]}")
        t0 = time.time()
        r = subprocess.run(["nice", "-n", "15", str(JSCPD), "--silent", "--reporters", "json", "--output", ".jscpd", "--min-tokens",
                            str(MIN_TOKENS), "--max-size", "300kb", "--format", FORMATOS, "--ignore", IGNORAR, carpeta],
                           cwd=t, capture_output=True, text=True, timeout=1800)
        rep = Path(t) / ".jscpd" / "jscpd-report.json"
        if not rep.exists():
            raise RuntimeError(f"{nombre}: jscpd no dejó reporte (rc {r.returncode}): {(r.stderr or r.stdout)[-200:]}")
        d = json.loads(rep.read_text())
    tot = d["statistics"]["total"]
    bloques = sorted(d.get("duplicates") or [], key=lambda x: -x["lines"])
    return {"ref": "origin/main", "carpeta": carpeta, "sha": sha[:9], "lineas": tot["lines"], "duplicadas": tot["duplicatedLines"],
            "pct": tot["percentage"], "bloques": tot["clones"], "archivos": tot["sources"], "segundos": round(time.time() - t0),
            "mayores": [{"lineas": b["lines"], "a": f"{b['firstFile']['name'].removeprefix('./')}:{b['firstFile']['start']}",
                         "b": f"{b['secondFile']['name'].removeprefix('./')}:{b['secondFile']['start']}"} for b in bloques[:10]],
            "candidatos": candidatos_de(d.get("duplicates"))}


def num(n):
    return f"{n:,}".replace(",", ".")


def anterior(hoy):
    previos = sorted(p for p in OUT_D.glob("*.json") if p.stem < hoy) if OUT_D.exists() else []
    return json.loads(previos[-1].read_text()) if previos else {}


def ultima_medicion():
    ps = sorted(OUT_D.glob("*.json")) if OUT_D.exists() else []
    for p in reversed(ps):
        d = json.loads(p.read_text())
        if any((m or {}).get("candidatos") is not None for m in (d.get("repos") or {}).values()):
            return d
    raise RuntimeError("no hay una medición guardada con candidatos (la primera es la del próximo lunes)")


# ---------------------------------------------------------------- elección del bloque

def reglas_riesgo(politica=None):
    """Las expresiones de ruta de risk-policy.yml con nivel alto o crítico."""
    try:
        import yaml
        pol = yaml.safe_load(Path(politica or POLITICA).read_text())
        return [(r["nombre"], re.compile(r["rutas"])) for r in pol.get("reglas") or []
                if r.get("rutas") and r.get("nivel") in ("alto", "critico")]
    except Exception:
        return None   # sin política no se elige nada (elegir_bloque lo trata como «no seguro»)


def motivo_inseguro(ruta, reglas):
    if reglas is None:
        return "no pude leer risk-policy.yml"
    if ruta.startswith(NUNCA):
        return "app de solo Juan"
    if TEST_RE.search(ruta):
        return "es una prueba"
    for nombre, rx in reglas:
        if rx.search(ruta):
            return f"política de riesgo: {nombre}"
    m = RIESGO_RE.search(ruta)
    return f"ruta sensible ({m.group(0)})" if m else None


def app_de_ruta(ruta):
    m = re.match(r"^(apps|packages)/([^/]+)/", ruta)
    return m.group(2) if m else None


def es_back(c):
    return c.get("formato") in ("php", "python") or "/back/" in c["a"]["archivo"]


def tallo(ruta):
    s = Path(ruta).name.split(".")[0]
    return s if len(s) >= 6 and s.lower() not in GENERICOS else None


def pruebas_que_nombran(c, sha, clon=CLON):
    """Archivos de prueba de la app que nombran alguno de los dos archivos (por su nombre sin extensión)."""
    tallos = sorted({t for t in (tallo(c["a"]["archivo"]), tallo(c["b"]["archivo"])) if t})
    app = app_de_ruta(c["a"]["archivo"])
    if not tallos or not app:
        return []
    raiz = "/".join(c["a"]["archivo"].split("/")[:2]) + "/"
    args = ["git", "-C", str(clon), "grep", "-l", "-F"]
    for t in tallos:
        args += ["-e", t]
    try:
        r = subprocess.run(["nice", "-n", "10", *args, sha, "--", raiz], capture_output=True, text=True, timeout=120,
                           errors="replace")
    except Exception:
        return []
    rutas = sorted({l.split(":", 1)[1] for l in r.stdout.splitlines() if ":" in l})
    return [x for x in rutas if TEST_RE.search(x)][:8]


def ya_intentado(c, reg):
    par = "|".join(sorted((c["a"]["archivo"], c["b"]["archivo"])))
    for x in (reg or {}).get("lanzados") or []:
        if x.get("huella") == c["huella"] or x.get("par") == par:
            return True
    return False


def elegir_bloque(medicion, reg, reglas, pruebas_f=pruebas_que_nombran):
    """(candidato con «app», «sha», «pruebas», o None, lista de descartes contados por motivo)."""
    descartes = {}
    sanos = []
    for nombre, m in (medicion.get("repos") or {}).items():
        for c in m.get("candidatos") or []:
            app = app_de_ruta(c["a"]["archivo"])
            mot = None
            if not app or app != app_de_ruta(c["b"]["archivo"]):
                mot = "cruza apps"
            elif app in EXCLUIR_APPS:
                mot = f"app excluida ({app})"
            elif not LINEAS_MIN <= int(c.get("lineas") or 0) <= LINEAS_MAX:
                mot = "tamaño"
            elif (c["a"]["archivo"] == c["b"]["archivo"]
                  and not (c["a"]["fin"] < c["b"]["ini"] or c["b"]["fin"] < c["a"]["ini"])):
                mot = "se solapa"
            else:
                mot = motivo_inseguro(c["a"]["archivo"], reglas) or motivo_inseguro(c["b"]["archivo"], reglas)
                if not mot and ya_intentado(c, reg):
                    mot = "ya intentado"
            if mot:
                k = mot.split(":")[0].split(" (")[0]
                descartes[k] = descartes.get(k, 0) + 1
                continue
            sanos.append({**c, "app": app, "sha": m.get("sha"), "medido": nombre})
    if not sanos:
        return None, descartes
    pre = lambda c: (es_back(c), c["a"]["archivo"] == c["b"]["archivo"], int(c["lineas"]))
    sanos.sort(key=pre, reverse=True)
    top = sanos[:REVISAR_PRUEBAS]
    for c in top:
        c["pruebas"] = pruebas_f(c, c.get("sha") or "origin/main")
    top.sort(key=lambda c: (bool(c["pruebas"]), *pre(c)), reverse=True)
    return top[0], descartes


# ---------------------------------------------------------------- encargo

PLANTILLA = """Mantenimiento de código: quitar UN bloque duplicado en {app} sin cambiar el comportamiento ({fecha}). Lo lanza
~/pipeline/mantenimiento.py, el agente de Mantenimiento del mapa de Jerry 2.0: mide la duplicación cada lunes con jscpd y
elige un bloque chico y seguro por semana. No lo pidió una persona y no hay a quién entregarle nada: lo que dejes en
ENTREGA.json lo lee mantenimiento.py.

El bloque (jscpd, {lineas} líneas repetidas, medido en origin/main {sha}):
- {a_archivo}, líneas {a_ini}-{a_fin}
- {b_archivo}, líneas {b_ini}-{b_fin}
Pruebas que hoy nombran estos archivos (punto de partida; busca más):
{pruebas}
El fragmento repetido, como lo vio jscpd (puede empezar o cortar a mitad de una instrucción):
~~~
{fragmento}
~~~

Reglas de este encargo (además de las de la casa):
1. Mismo comportamiento: mismas entradas y salidas, mismas consultas, eventos, logs, mensajes de error y códigos HTTP,
   mismas firmas públicas, rutas y nombres de clases. Solo se mueve lo repetido a un lugar común dentro de apps/{app}/ (un
   método privado o protegido, una función o un componente compartido) y las dos copias lo usan.
2. Pruebas antes y después: busca las pruebas que ejercitan los dos lugares y córrelas en origin/main ANTES de tocar nada
   (tienen que dar verde). Si ninguna ejercita alguno de los dos lugares, primero escribe pruebas de caracterización que
   fijen lo que hace hoy cada copia (en la carpeta de pruebas de la app, en un commit aparte, antes del refactor). Después
   del cambio, las mismas pruebas en verde sin tocarlas. Los comandos y el resultado de antes y de después van en el PR.
3. Chico: como mucho ~120 líneas cambiadas de código de producción, solo apps/{app}/, sin dependencias nuevas ni
   migraciones, sin tocar rutas, configuración, auth, pagos, webhooks ni deploy.
4. Mide la duplicación de esos archivos antes y después con
   `~/pipeline/mantenimiento/node_modules/.bin/jscpd --silent --min-tokens 70 <archivo1> <archivo2>` y pon las dos cifras.
5. Si las dos copias difieren en algo que importa, si unirlas obliga a una abstracción rara o si no hay forma razonable de
   probarlo, NO abras PR: explica por qué en «no_hecho». Es mejor no hacer nada que cambiar el comportamiento.
6. Rama y worktree: `git -C ~/repos/Funnelchat fetch -q origin main` y
   `git -C ~/repos/Funnelchat worktree add ~/repos/Funnelchat-wt/{regla}/{wt} -b {rama} origin/main`. Usa exactamente esa
   rama (así se reconoce el PR de mantenimiento). Commits sin Co-Authored-By.
7. PR contra main de Funnelchat20/Funnelchat con la etiqueta app:{app} y el título
   «refactor({app}): quita código duplicado en {corto}». Cuerpo en español con «## Qué estaba duplicado», «## Qué se hizo»,
   «## Por qué no cambia el comportamiento» (pruebas antes y después, con los comandos) y «## Duplicación» (jscpd antes y
   después). No cierra ninguna issue: nada de «Closes» ni issues nuevas. El cuerpo no pide aprobaciones ni esperas.
8. Con el PR abierto terminaste: no esperes el CI, no lo mergees ni lo despliegues (lo lleva el servicio de merge de Jerry).
9. ENTREGA.json: {{"texto": "<una línea: qué hiciste o por qué no>", "archivos": [], "mantenimiento": {{"pr": "<url del PR
   o null>", "rama": "{rama}", "lineas_menos": <líneas de producción que se fueron>, "pruebas": ["<archivos de prueba que
   corriste o agregaste>"], "no_hecho": "<por qué no abriste PR, o null>"}}}}. NO pongas «prs» (no hay a quién avisar).
   «para_juan» solo si algo te bloqueó de verdad.
"""


def armar(c, fecha):
    app = c["app"]
    regla = REGLA.get(app, app)
    h8 = c["huella"][:8]
    rama = f"hermes/{regla}-dup-h{h8}"
    wt = f"dup-h{h8}"
    corto = Path(c["a"]["archivo"]).name + ("" if c["a"]["archivo"] == c["b"]["archivo"] else f" y {Path(c['b']['archivo']).name}")
    texto = PLANTILLA.format(app=app, fecha=fecha, lineas=c["lineas"], sha=c.get("sha") or "?",
                             a_archivo=c["a"]["archivo"], a_ini=c["a"]["ini"], a_fin=c["a"]["fin"],
                             b_archivo=c["b"]["archivo"], b_ini=c["b"]["ini"], b_fin=c["b"]["fin"],
                             pruebas="\n".join(f"  - {p}" for p in c.get("pruebas") or []) or "  (ninguna encontrada)",
                             fragmento=(c.get("fragmento") or "(sin fragmento)").replace("~~~", "~ ~ ~"),
                             regla=regla, wt=wt, rama=rama, corto=corto[:80])
    titulo = f"Mantenimiento: quitar código duplicado en {app} ({Path(c['a']['archivo']).name})"[:110]
    return titulo, texto, rama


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


def actualizar_registro(reg, gh_f=gh_json, base=None):
    """Lleva el estado de cada encargo lanzado: lanzado -> pr_abierto -> mergeado | cerrado, o sin_pr."""
    base = base or BASE
    for x in reg.get("lanzados") or []:
        if x.get("estado") in ("mergeado", "cerrado", "sin_pr"):
            continue
        st = leer(base / str(x.get("encargo")) / "estado.json", {}) or {}
        if x.get("estado") == "lanzado" and st.get("estado") in VIVOS:
            continue
        try:
            prs = gh_f("pr", "list", "-R", REPO, "--state", "all", "--head", x["rama"], "--limit", "3",
                       "--json", "number,url,state") or []
        except Exception:
            continue
        if prs:
            p = sorted(prs, key=lambda p: -int(p.get("number") or 0))[0]
            x["pr"] = p.get("url")
            s = str(p.get("state") or "").upper()
            x["estado"] = {"MERGED": "mergeado", "CLOSED": "cerrado"}.get(s, "pr_abierto")
        elif st and st.get("estado") not in VIVOS:
            ent = (leer(base / str(x.get("encargo")) / "ENTREGA.json", {}) or {}).get("mantenimiento") or {}
            x["estado"] = "sin_pr"
            x["motivo"] = str(ent.get("no_hecho") or f"el encargo terminó «{st.get('estado')}» sin PR")[:300]


def motivo_para_no_lanzar(reg, abiertos, ahora, base=None):
    base = base or BASE
    if OFF_PRS.exists():
        return "state/mantenimiento-prs-off"
    lz = reg.get("lanzados") or []
    if lz and ahora - int(lz[-1].get("at") or 0) < SEMANA_S:
        return f"el último se lanzó hace {(ahora - int(lz[-1].get('at') or 0)) // 3600} h (uno por semana)"
    for x in lz:
        st = leer(base / str(x.get("encargo")) / "estado.json", {}) or {}
        if st.get("estado") in VIVOS:
            return f"el encargo {x.get('encargo')} sigue corriendo"
        if x.get("estado") == "pr_abierto":
            return f"el PR {x.get('pr')} sigue abierto"
    for p in abiertos or []:
        if RAMA_RE.match(str(p.get("headRefName") or "")):
            return f"hay un PR de mantenimiento abierto (#{p.get('number')})"
    return None


def lanzar(titulo, texto, app, clave):
    OUT_D.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=OUT_D, prefix="encargo-", suffix=".md", delete=False) as t:
        t.write(texto)
    try:
        r = subprocess.run(["python3", str(ENCARGO), "nuevo", "--titulo", titulo, "--archivo", t.name, "--sin-entrega",
                            "--app", app, "--quien", "Mantenimiento (agente de calidad de Jerry 2.0)", "--clave", clave],
                           capture_output=True, text=True, env=ENV, timeout=120)
    finally:
        Path(t.name).unlink(missing_ok=True)
    eid = ((r.stdout or "").strip().splitlines() or [""])[-1]
    if r.returncode or not re.fullmatch(r"[A-Za-z0-9._-]+", eid):
        raise RuntimeError(f"encargo.py nuevo falló (rc {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}")
    return eid


def pr_semanal(medicion, seco=False, gh_f=gh_json, lanzar_f=None, pruebas_f=None, ahora=None, reg_path=None):
    """Elige el bloque y lanza el encargo (o, en seco, lo muestra). Devuelve una línea para el reporte."""
    ahora = int(ahora or time.time())
    lanzar_f, pruebas_f, reg_path = lanzar_f or lanzar, pruebas_f or pruebas_que_nombran, reg_path or REG
    reg = leer(reg_path, {}) or {}
    reg.setdefault("lanzados", [])
    actualizar_registro(reg, gh_f)
    if not seco:
        guardar(reg_path, reg)
    try:
        abiertos = gh_f("pr", "list", "-R", REPO, "--state", "open", "--limit", "200", "--json", "number,headRefName") or []
    except Exception as ex:
        return f"PR de la semana: no lancé (no pude listar los PRs abiertos: {str(ex)[:100]})"
    no = motivo_para_no_lanzar(reg, abiertos, ahora)
    if no and not seco:
        return f"PR de la semana: no lancé ({no})"
    c, descartes = elegir_bloque(medicion, reg, reglas_riesgo(), pruebas_f)
    resumen = ", ".join(f"{k} {v}" for k, v in sorted(descartes.items(), key=lambda kv: -kv[1]))
    if not c:
        return f"PR de la semana: ningún bloque chico y seguro (descartados: {resumen or 'ninguno'})"
    fecha = datetime.fromtimestamp(ahora, timezone.utc).strftime("%Y-%m-%d")
    titulo, texto, rama = armar(c, fecha)
    clave = f"mantenimiento:{c['huella']}"
    if seco:
        print(f"\n=== bloque elegido (en seco) ===\n{c['app']}: {c['lineas']} líneas, {c['a']['archivo']}:{c['a']['ini']} y "
              f"{c['b']['archivo']}:{c['b']['ini']}; pruebas: {len(c.get('pruebas') or [])}; descartados: {resumen}"
              + (f"\n(de verdad no lanzaría ahora: {no})" if no else "")
              + f"\n=== encargo que lanzaría ===\ntítulo: {titulo}\nrama: {rama}\ncomando: encargo.py nuevo --titulo … "
              f"--archivo <texto> --sin-entrega --app {c['app']} --quien 'Mantenimiento (agente de calidad de Jerry 2.0)' "
              f"--clave {clave}\n--- texto ---\n{texto}")
        return f"PR de la semana (en seco): {c['app']}, {c['lineas']} líneas en `{c['a']['archivo']}`"
    eid = lanzar_f(titulo, texto, c["app"], clave)
    reg["lanzados"].append({"at": ahora, "encargo": eid, "huella": c["huella"], "app": c["app"], "rama": rama,
                            "par": "|".join(sorted((c["a"]["archivo"], c["b"]["archivo"]))), "lineas": c["lineas"],
                            "a": c["a"], "b": c["b"], "estado": "lanzado"})
    guardar(reg_path, reg)
    return (f"PR de la semana: lancé el encargo para quitar {c['lineas']} líneas repetidas en `{c['a']['archivo']}`"
            + ("" if c["a"]["archivo"] == c["b"]["archivo"] else f" y `{c['b']['archivo']}`"))


def main():
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if DESDE_MEDICION:
        print(pr_semanal(ultima_medicion(), seco=PROBAR))
        return
    solo = None
    if "--apps" in ARGS and ARGS.index("--apps") + 1 < len(ARGS):
        solo = set(ARGS[ARGS.index("--apps") + 1].split(","))
    clon, sha = commit_a_medir()
    res, errores = {}, []
    for nombre, carpeta in MEDIR.items():
        if (solo and nombre not in solo) or carpeta.startswith(NUNCA):
            continue
        try:
            res[nombre] = medir(nombre, carpeta, clon, sha)
            print(nombre, {k: v for k, v in res[nombre].items() if k not in ("mayores", "candidatos")},
                  f"candidatos {len(res[nombre]['candidatos'])}")
        except Exception as e:
            errores.append(f"{nombre}: {str(e)[:150]}")
            print("error", errores[-1])
    previo = anterior(hoy)
    nota = "" if previo.get("fuente") == "monorepo" or not previo else \
        " (desde hoy se mide el monorepo; antes, los repos viejos congelados desde el corte)"
    lineas = []
    for nombre, m in res.items():
        p = (previo.get("repos") or {}).get(nombre)
        cambio = f" · {m['pct'] - p['pct']:+.2f} pp contra el {previo['fecha']}".replace(".", ",") if p else ""
        lineas.append(f"- **{nombre}**: {str(m['pct']).replace('.', ',')} % duplicado ({num(m['duplicadas'])} de {num(m['lineas'])} líneas, "
                      f"{num(m['bloques'])} bloques){cambio}")
    mayores = sorted(((n, b) for n, m in res.items() for b in m["mayores"]), key=lambda x: -x[1]["lineas"])[:TOP]
    texto = ("🧹 **Mantenimiento · duplicación de código** (código de producción de main del monorepo, sin tests ni migraciones)"
             + nota + "\n" + "\n".join(lineas))
    if mayores:
        texto += "\nLos bloques repetidos más grandes:\n" + "\n".join(
            f"- {n}: {b['lineas']} líneas en `{b['a']}` y `{b['b']}`" for n, b in mayores)
    if errores:
        texto += "\nNo pude medir: " + "; ".join(errores)
    medicion = {"fecha": hoy, "fuente": "monorepo", "sha": sha[:9], "repos": res, "errores": errores}
    if not PROBAR:
        OUT_D.mkdir(parents=True, exist_ok=True)
        t = OUT_D / f"{hoy}.tmp"
        t.write_text(json.dumps(medicion, ensure_ascii=False, indent=1))
        t.replace(OUT_D / f"{hoy}.json")
    try:
        texto += "\n" + pr_semanal(medicion, seco=PROBAR)
    except Exception as e:
        texto += f"\nPR de la semana: falló ({type(e).__name__}: {str(e)[:150]})"
    if PROBAR:
        print(texto)
        return
    try:
        import fischer_discord as fd
        fd.post(json.loads((ST / "discord-channels.json").read_text())["reporte-diario"], texto)
    except Exception as e:
        print("no pude publicar:", e)
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), f"{len(res)} apps medidas",
          f"memoria máx. {resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024} MB", "; ".join(errores))


if __name__ == "__main__":
    os.nice(5)
    main()
