#!/usr/bin/env python3
"""QA después del deploy (28-nov, Juan: «revisa que el agente de QA esté probando todo lo que salga y que verifique que
funcione a la perfección»).

Medido el 28-nov: de 19 PRs que salieron a producción en 18 h, solo los 11 del camino rápido de Jerry tuvieron encargo de
verificación (y 8 de esos solo miraron AWS/Sentry: «es solo backend, no hay video»); los 7 de otras personas (y #1532, que
salió por la pasada con agente) no tuvieron ninguna. Este servicio cierra eso:

1. Cobertura total (timer jerry-qa-postdeploy, cada 2 min, `pasada`): mira TODOS los PRs mergeados en el monorepo (de Jerry
   o de cualquiera, cualquier app) y cuándo llega cada uno a producción. Producción = el tag deploy-production-<app>-<parte>
   que mueve marcar-produccion.yml al final de cada deploy a producción ya incluye el merge del PR (las partes que tocó:
   backend, el front de esa carpeta…); las apps sin ese tag (nova, wapi-go, webhook-service) por la corrida de su workflow
   con el job de producción en verde. GRACIA_S después de verlo en producción, si nadie lo está verificando (el camino
   rápido de pasada-prs.py lanza la suya al instante: encargo «verificacion-prod-…» con ese #N en el título, o su deploy en
   curso en state/pasada-prs.json), lanza UNA verificación por deploy con todos sus PRs (encargo de Juan, entrega a su
   WhatsApp, misma clave «verificacion-prod-…», así el video también le llega a quien reportó, citando su ✅).
2. Profundidad: la plantilla (texto_verificacion, la usa también el camino rápido) pide PROBAR cada cambio en producción con
   la cuenta de QA: front → video; back → api() de ~/pipeline/qa/qa-prod-run.js con la sesión ya iniciada (request y
   respuesta en resultado.json), y logs/métricas solo si de verdad no se alcanza desde la cuenta, diciendo por qué. La
   entrega trae «qa_prod»: por PR, ok | falla | no_verificable, cómo se probó, evidencia y rompe_prod.
3. Resultados (`pasada`, cada verificación terminada, sea de este servicio o del camino rápido): quedan en
   state/qa-postdeploy.json (por PR) y state/qa-postdeploy.jsonl (eventos). Falla de un PR de Jerry → encargo de corrección
   hacia adelante (rama nueva desde main, prioridad; hasta RONDAS_PROD_MAX en cadena) y a Juan «Me bloquea: …» solo si rompió
   producción (o si las correcciones automáticas no alcanzaron). Falla de un PR de otra persona → aviso a Juan con la
   evidencia (nunca al autor). Nada de revert ni deploy desde aquí (eso es del Centinela).

Interruptores: state/qa-postdeploy-off (nada), state/qa-postdeploy-acciones-off (registra resultados pero no lanza
correcciones ni avisa). Uso:
  qa-postdeploy.py pasada [--seco] [--desde ISO]           (el timer; --desde para mirar desde una fecha)
  qa-postdeploy.py verificar --pr N [--pr M] [--sin-entrega] [--seco] [--forzar]
        verificación a mano de PRs ya en producción (p. ej. los de antes de instalar esto). Con --sin-entrega es una prueba:
        no le llega nada a nadie, no anota evidencia en promesas y su resultado no dispara correcciones ni avisos.
  qa-postdeploy.py estado [--pr N]                          (el registro)
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
STATE = PIPE / "state"
BASE = HOME / "encargos"
RO = HOME / "repos" / "ro" / "Funnelchat"
REPO = "Funnelchat20/Funnelchat"
EST_F = STATE / "qa-postdeploy.json"
REG_F = STATE / "qa-postdeploy.jsonl"
LOCK_F = STATE / ".qa-postdeploy.lock"
PASADA_F = STATE / "pasada-prs.json"
OFF = "qa-postdeploy-off"
ACCIONES_OFF = "qa-postdeploy-acciones-off"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
JUAN_JID_RESPALDO = "573000000101@s.whatsapp.net"

GRACIA_S = 240                 # el camino rápido lanza su verificación apenas el deploy da verde: se le dan 4 min
ESPERA_PARCIAL_S = 2 * 3600    # un PR con una parte en producción y otra no: pasado esto se verifica lo que salió
ESPERA_MAX_S = 72 * 3600       # mergeado y sin llegar a producción en 3 días: queda «sin_deploy» (no se verifica)
BUSCAR_S = 4 * 24 * 3600       # PRs mergeados que se miran hacia atrás (además de «desde»)
RELANZAR_S = 600               # si encargo.py no pudo lanzar, se reintenta a los 10 min
RONDAS_PROD_MAX = 2            # correcciones hacia adelante en cadena (el arreglo del arreglo) antes de dejarlo para Juan
CLAVE_VER = "verificacion-prod-"   # la misma del camino rápido: encargo.anotar_evidencia_prod la reconoce
CLAVE_PRUEBA = "qa-prueba-"        # verificación de prueba (--sin-entrega): sin evidencia a promesas ni acciones
CLAVE_FIX = "fix-prod-"
AUTORES_JERRY = {"jerry-funnelchat", "juanmanuelcanchala-ai"}   # como pasada-prs.AUTORES (el 2.º, solo en ramas de Jerry)
RAMAS_JERRY = ("agent/", "hermes/")
RESULTADOS = ("ok", "falla", "no_verificable")
NO_SE_DESPLIEGA_RE = re.compile(r"(^|/)(docs?|openspec|\.claude|\.cursor|tests?|Tests|__tests__|e2e)/|(^|/)[^/]+\.md$")
BACK_PARTES = {"backend", "workers", "meta-api", "api"}
# apps sin tag deploy-production-*: (workflow, prefijo del job que dice «producción»)
SIN_TAG = {"nova": [("nova-build-image.yml", "deploy-ecs"), ("nova-mcp-build-image.yml", "deploy-ecs")],
           "wapi-go": [("wapi-go-deploy.yml", "sam deploy (production)")],
           "webhook-service": [("webhook-service-manual-deploy.yml", "Deploy to production"),
                               ("webhook-service-deploy-lambda-manual.yml", "Deploy to production")]}
APPS_CONOCIDAS = ("accounts", "ads", "backoffice", "communities", "conversations", "nova", "pay", "stats", "super-agents",
                  "wapi-go", "webhook-service", "whalinks")
CORREGIR_RE = re.compile(r"(?i)corrige hacia adelante\s+#(\d+)")
SECO = False


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if SECO else "") + m, flush=True)


def leer(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def gh(*a, timeout=90):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(a[:3])}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def gh_json(*a, timeout=90):
    return json.loads(gh(*a, timeout=timeout) or "null")


def ts_iso(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def url_pr(n):
    return f"https://github.com/{REPO}/pull/{int(n)}"


def evento(**ev):
    """Una línea en state/qa-postdeploy.jsonl (el registro de qué PR se verificó y con qué resultado)."""
    if SECO:
        return
    ev = {"ts": int(time.time()), "fecha": time.strftime("%Y-%m-%d %H:%M"), **ev}
    with REG_F.open("a") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")


def juan_jid():
    p = leer(STATE / "personas.json", {}) or {}
    for v in p.values():
        if isinstance(v, dict) and v.get("rol") == "approver":
            for w in v.get("whatsapp") or []:
                w = re.sub(r"[^0-9]", "", str(w)) if str(w).startswith("+") else ""
                if w:
                    return f"{w}@s.whatsapp.net"
    return JUAN_JID_RESPALDO


def avisar_juan(texto):
    """A Juan por WhatsApp con la espera entre envíos (encargo.avisar_juan). Corre en el mismo proceso del timer: una
    unidad oneshot mata lo que queda en segundo plano al terminar."""
    if SECO:
        log(f"le avisaría a Juan: {texto[:300]}")
        return
    py = "import sys; sys.path.insert(0, sys.argv[1]); import encargo; encargo.avisar_juan(sys.argv[2])"
    try:
        subprocess.run(["python3", "-c", py, str(PIPE), texto[:3500]], capture_output=True, text=True, env=ENV,
                       cwd=str(HOME), timeout=400)
    except Exception as ex:
        log(f"no pude avisarle a Juan: {str(ex)[:150]}")


def nuevo_encargo(titulo, texto, clave, extra):
    f = STATE / "staging" / "qa-postdeploy" / f"{clave}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(texto)
    r = subprocess.run(["python3", str(PIPE / "encargo.py"), "nuevo", "--titulo", titulo[:120], "--archivo", str(f),
                        "--clave", clave, *extra], capture_output=True, text=True, env=ENV, timeout=90)
    lineas = (r.stdout or "").strip().splitlines()
    if r.returncode or not lineas:
        log(f"no pude lanzar «{titulo[:60]}»: {(r.stderr or r.stdout).strip()[-300:]}")
        return None
    return lineas[-1].strip()


def es_de_jerry(autor, rama):
    return autor == "jerry-funnelchat" or (autor in AUTORES_JERRY and str(rama or "").startswith(RAMAS_JERRY))


# ------------------------------------------------------------------ qué partes tiene que desplegar un PR

def partes_de(archivos):
    """{app: [partes]} que tienen que estar en producción para que el PR esté. Parte: «backend», «meta-api», «front:<carpeta>»
    o «*» (cualquiera de esa app). Los paquetes (packages/<x>/) salen con las apps que los usan: app «*», parte «front»
    (frontend-library), «back» (platform-gate, wapi-gateway) o «*». Docs, tests, .md, .github y tools/ no se despliegan."""
    out = {}
    for f in archivos:
        m = re.match(r"^(apps|packages)/([^/]+)/(.+)$", str(f))
        if not m:
            continue
        tipo, app, resto = m.groups()
        if NO_SE_DESPLIEGA_RE.search(resto):
            continue
        if tipo == "packages":
            parte = "front" if app == "frontend-library" else "back" if app in ("platform-gate", "wapi-gateway") else "*"
            out.setdefault("*", set()).add(parte)
            continue
        seg = resto.split("/")
        if seg[0] == "back" and len(seg) > 1:
            parte = "meta-api" if app == "super-agents" and seg[1] == "go" else "backend"
        elif seg[0] == "front" and len(seg) > 1:
            parte = "front:" + seg[1]
        else:
            parte = "*"
        out.setdefault(app, set()).add(parte)
    return {a: sorted(p) for a, p in out.items()}


def tags_produccion():
    """{app: {parte: sha}} de los tags deploy-production-<app>-<parte> (los mueve marcar-produccion.yml)."""
    refs = gh_json("api", f"repos/{REPO}/git/matching-refs/tags/deploy-production-", timeout=60) or []
    try:
        apps = sorted({p.name for p in (RO / "apps").iterdir() if p.is_dir()} | set(APPS_CONOCIDAS), key=len, reverse=True)
    except OSError:
        apps = sorted(APPS_CONOCIDAS, key=len, reverse=True)
    out = {}
    for r in refs:
        nombre = str(r.get("ref") or "").rsplit("/", 1)[-1][len("deploy-production-"):]
        sha = (r.get("object") or {}).get("sha")
        app = next((a for a in apps if nombre.startswith(a + "-")), None)
        if app and sha:
            out.setdefault(app, {})[nombre[len(app) + 1:]] = sha
    return out


def candidatos_tag(app, parte, tags):
    """[(«app-parte», sha)] de los tags que cuentan para esa parte; None si la app no tiene tags (va por corridas)."""
    if app == "*":
        todos = [(f"{a}-{p}", s) for a, t in tags.items() for p, s in t.items()]
        if parte == "front":
            return [x for x in todos if x[0].split("-")[-1] not in BACK_PARTES and not x[0].endswith("meta-api")] or todos
        if parte == "back":
            return [x for x in todos if x[0].split("-")[-1] in BACK_PARTES] or todos
        return todos
    t = tags.get(app) or {}
    if not t:
        return None
    todos = [(f"{app}-{p}", s) for p, s in t.items()]
    if parte.startswith("front:"):
        sub = parte[6:]
        if sub in t:
            return [(f"{app}-{sub}", t[sub])]
        if "frontend" in t:
            return [(f"{app}-frontend", t["frontend"])]
        return [x for x in todos if x[0][len(app) + 1:] not in BACK_PARTES]   # «app» sí; el backend no despliega un front
    if parte in t:
        return [(f"{app}-{parte}", t[parte])]
    if parte == "backend":
        return [x for x in todos if x[0][len(app) + 1:] in BACK_PARTES] or todos
    return todos


def _git(*a, timeout=30):
    return subprocess.run(["git", "-C", str(RO), *a], capture_output=True, text=True, env=ENV, timeout=timeout)


def incluye(est, merge, sha):
    """¿El commit `sha` (lo desplegado) ya trae el merge del PR? Primero en la copia de solo lectura; si no están los dos
    commits, con compare de GitHub. Con caché (un sí no cambia; un no se vuelve a mirar solo si el tag se movió)."""
    if not merge or not sha:
        return False
    if merge == sha:
        return True
    cache = est.setdefault("cmp", {})
    k = f"{merge[:12]}..{sha[:12]}"
    if k in cache:
        return cache[k]
    res = None
    try:
        if _git("cat-file", "-e", f"{merge}^{{commit}}").returncode == 0 and \
                _git("cat-file", "-e", f"{sha}^{{commit}}").returncode == 0:
            rc = _git("merge-base", "--is-ancestor", merge, sha).returncode
            res = True if rc == 0 else False if rc == 1 else None
    except Exception:
        res = None
    if res is None:
        try:
            c = gh_json("api", f"repos/{REPO}/compare/{merge}...{sha}", "--jq", "{status: .status}", timeout=60) or {}
            res = c.get("status") in ("ahead", "identical")
        except Exception:
            return False   # sin dato: se vuelve a mirar en la próxima vuelta
    cache[k] = res
    if len(cache) > 3000:
        for x in list(cache)[:1000]:
            cache.pop(x, None)
    return res


class Corridas:
    """Corridas de los workflows de deploy de las apps sin tag, una vez por vuelta; los jobs de cada corrida, con caché."""

    def __init__(self, est):
        self.est, self.runs = est, {}

    def de(self, wf):
        if wf not in self.runs:
            try:
                self.runs[wf] = gh_json("run", "list", "-R", REPO, "--workflow", wf, "--limit", "20", "--json",
                                        "databaseId,conclusion,status,createdAt,headSha,url", timeout=60) or []
            except Exception as ex:
                log(f"no pude leer las corridas de {wf}: {str(ex)[:120]}")
                self.runs[wf] = []
        return self.runs[wf]

    def es_produccion(self, run_id, pref):
        jobs = self.est.setdefault("jobs", {})
        k = f"{run_id}:{pref}"
        if k not in jobs:
            try:
                js = (gh_json("run", "view", str(run_id), "-R", REPO, "--json", "jobs", timeout=60) or {}).get("jobs") or []
            except Exception:
                return False
            jobs[k] = any(str(j.get("name") or "").startswith(pref) and j.get("conclusion") == "success" for j in js)
            if len(jobs) > 2000:
                for x in list(jobs)[:500]:
                    jobs.pop(x, None)
        return jobs[k]


def en_produccion(est, e, tags, corridas):
    """{«app-parte»: {"sha", "deploy"}} de las partes del PR que ya están en producción, y la lista de las que no."""
    hechas, faltan = {}, []
    for app, partes in (e.get("partes") or {}).items():
        for parte in partes:
            nombre = f"{app}-{parte}"
            cands = candidatos_tag(app, parte, tags)
            if cands is not None:
                ok = next(((n, s) for n, s in cands if incluye(est, e.get("merge"), s)), None)
                if ok:
                    hechas[ok[0]] = {"sha": ok[1], "deploy": f"tag deploy-production-{ok[0]} → {ok[1][:10]}"}
                else:
                    faltan.append(nombre)
                continue
            listo, clave = None, app
            for wf, pref in SIN_TAG.get(app) or [(f"{app}-deploy.yml", "marcar")]:
                for r in sorted(corridas.de(wf), key=lambda r: str(r.get("createdAt") or "")):
                    if r.get("conclusion") != "success" or ts_iso(r.get("createdAt")) < float(e.get("merged_ts") or 0) - 60:
                        continue
                    if incluye(est, e.get("merge"), r.get("headSha")) and corridas.es_produccion(r.get("databaseId"), pref):
                        listo, clave = {"sha": r.get("headSha"), "deploy": f"{wf} → {r.get('url')}"}, f"{app} ({pref})"
                        break
                if listo:
                    break
            if listo:
                hechas[clave] = listo
            else:
                faltan.append(nombre)
    return hechas, faltan


def app_de(nombre):
    """La app de una clave de en_prod («accounts-dashboard», «nova (deploy-ecs)»)."""
    for a in sorted(APPS_CONOCIDAS, key=len, reverse=True):
        if nombre == a or nombre.startswith((a + "-", a + " ")):
            return a
    return re.split(r"[- ]", nombre, 1)[0]


# ------------------------------------------------------------------ la plantilla (también la usa el camino rápido)

HOSTS = """fronts: dashboard.funnelchat.app (accounts/front/dashboard), accounts.funnelchat.app (account),
     login.funnelchat.app (auth), conversations.funnelchat.app (conversations/front/conversations), chat-v2.funnelchat.app
     (conversations/front/chat), communities.funnelchat.app, stats.funnelchat.app, assistant.funnelchat.app (Nova),
     aiagents.funnelchat.app (super-agents), backoffice.funnelchat.io, ads.funnelchat.app; APIs: accounts-api.funnelchat.app,
     conversations-api.funnelchat.app y flows-api.funnelchat.app (/api/v1/…), communities-api.funnelchat.app (/api/v1/…),
     assistant.funnelchat.app/api (Nova), ai-agent-api-python.funnelchat.app, mcp.funnelchat.app. pay.funnelchat.app
     (checkout) está cortado en la cuenta de QA: ahí solo logs, AWS y Vercel."""

PLANTILLA_VERIFICACION = """Verificación en producción (QA) de lo que acaba de salir (@FECHA@). @ORIGEN@

PRs (Funnelchat20/Funnelchat):
@LISTA@

Eres el QA de Jerry: tu trabajo es PROBAR que cada PR funciona en producción como lo usaría una persona, no solo mirar
logs. NO mergees, no despliegues, no reviertas y no toques código. En producción solo escribes dentro de la cuenta de QA y
con sus reglas (las autorizó Juan el 27-nov).

1. Qué probar: lee cada PR y su issue (`gh pr view <n> -R Funnelchat20/Funnelchat --json title,body,files,closingIssuesReferences`
   y `gh pr diff <n> -R Funnelchat20/Funnelchat`): qué cambió, qué caso arregla (el que daba el error) y cómo se comprueba.
2. Pruébalo EN PRODUCCIÓN con la cuenta de QA de FunnelChat: `~/pipeline/qa/qa-prod.sh <guion.js> <salida> [url]` entra
   solo, sin mostrar el login ni la clave (no las busques ni las leas), y graba el guion con Playwright. El guion es el
   cuerpo de una función async con page, base, paso(nombre, fn), ver(texto) y api(metodo, url, cuerpo, opciones). La cuenta
   está en inglés; la url por defecto es https://dashboard.funnelchat.app/.
   - Front (algo que se ve): recorre la pantalla del cambio en la url de producción de esa app y deja el video del caso
     arreglado, con ver() de lo que tiene que aparecer.
   - Back (un endpoint, una validación, lo que responde a una acción de la persona): ejercítalo con api(). Usa la sesión ya
     iniciada (las cookies y las cabeceras de sesión que la propia app usó con ese host): primero abre con page.goto la
     pantalla que llama a ese backend (api.hosts() dice qué hosts tienen sesión) y después, por ejemplo:
       await paso("GET /conversations con un cursor ajeno ya no da 500", async () => {
         const r = await api("GET", "https://conversations-api.funnelchat.app/api/v1/conversations?perPage=5&cursor=" + cursor);
         if (r.status !== 200) throw new Error("HTTP " + r.status);
       });
     Prueba el caso que arregla el PR (el que antes fallaba) y uno normal, y mira la respuesta (r.status, r.json): que haga
     lo que dice el PR, no solo que no sea 500. Cada llamada queda en resultado.json («api»: método, url, status y la
     respuesta recortada, sin cabeceras ni secretos) y cada escritura en «escrituras». Si hay una pantalla que usa ese
     endpoint, grábala también. Para ver el efecto en los datos: `python3 ~/pipeline/bd-ro.py` (solo lectura).
   - Hosts de producción: @HOSTS@
   - Reglas de la cuenta de QA: nada que llegue a otras personas (mensajes, campañas, envíos masivos, tareas de Nova hacia
     contactos), nada de plan, pagos o facturación, no conectar ni desconectar números, no cambiar la clave, el perfil ni los
     miembros; lo que crees, nómbralo «QA Jerry <id del encargo, $JERRY_ENCARGO> …» y al final borra solo eso (por la
     pantalla o con api(); la misma cuenta la usan a la vez hermes y los talleres). api() no escribe en
     rutas de envíos, pagos, miembros, clave o conexiones ni fuera de FunnelChat. Si en resultado.json hay una escritura que
     no esperabas, dilo en la entrega. Nunca entres con cuentas de clientes.
   - Si a la cuenta le faltan datos para el caso, créalos dentro de ella («QA Jerry …»). Solo si de verdad no se alcanza
     desde la cuenta (un job interno, un webhook de Meta o de un proveedor, una cola, algo que exige un envío real) te
     quedas con los logs y métricas del paso 3, y lo dices en «por_que_no».
   - Si el PR toca IA (Nova, super-agents), pruébalo también con el modelo real (cómo, en ~/.hermes/secretos/LEEME.md).
   - Un .mp4 de 60 s y 16 MB como mucho por PR, en esta carpeta. No inventes un video de algo que no se ve.
3. Producción (solo lectura), en los 10-15 min después del deploy: `aws` (CloudWatch, ECS, Lambda, SQS; usuario jerry,
   us-east-1) y Sentry (~/.hermes/secretos/LEEME.md). ¿Errores nuevos en ese servicio desde el deploy? ¿El error original
   dejó de aparecer? Con 10-15 min de datos basta: no esperes de más.
4. Resultado de cada PR: «ok» (lo probaste y hace lo que dice el PR), «falla» (no lo hace, o rompió otra cosa) o
   «no_verificable» (ni la cuenta de QA ni los logs alcanzan para saberlo; di por qué). «rompe_prod»: true solo si el
   cambio rompió algo que funcionaba (errores nuevos que vienen de este PR, un 500, una pantalla que no carga), no si
   solamente no arregló lo que decía.

ENTREGA.json:
- «texto» a Juan: si algún PR falla, empieza con «⚠️ No funciona en producción: #<n> …». Por cada PR: el link + UN párrafo
  de qué cambió, cómo lo probaste y cómo quedó en producción (sin rutas de archivos) + qué se vio en AWS y Sentry.
- «archivos»: los videos.
- «qa_prod» (lo lee el servicio de QA, uno por cada PR de la lista): [{"pr": "<url del PR>", "resultado":
  "ok|falla|no_verificable", "como": "<cómo lo probaste: el video de qué flujo, qué llamadas con qué status, qué logs>",
  "evidencia": ["<ruta absoluta en esta carpeta: video, captura o resultado.json>"], "detalle": "<si falla: qué esperabas,
  qué pasó, la llamada y su respuesta>", "rompe_prod": false, "por_que_no": "<si es no_verificable>"}].
- "evidencia_prod": [{"pr": "<url del PR>", "evidencia": [{"archivo": "<ruta absoluta del .mp4 o la imagen, en esta
  carpeta>", "tipo": "video|captura", "que_muestra": "<una frase>"}]}] (solo PRs con video o captura): el video le llega a
  quien lo reportó, citando su ✅.
- Sin «prs» ni «para_juan»: lo que falle lo sigue solo el servicio de QA (un PR de Jerry vuelve a Jerry con una corrección
  hacia adelante; el de otra persona le llega a Juan con tu evidencia).
"""

ORIGEN_RAPIDO = ("Lo mergeó y lo desplegó solo el servicio de merge de Jerry (camino rápido de ~/pipeline/pasada-prs.py): el "
                 "CI y el revisor independiente dieron verde y @DEPLOY@. El aviso «✅ … ya está en producción» a quien lo "
                 "reportó ya salió: NO lo mandes tú.")
ORIGEN_OTRO = ("Salió a producción (@DEPLOY@). Lo mergeó y lo desplegó una persona del equipo o la pasada con agente: nadie lo "
               "probó todavía en producción. Si alguien espera un «✅ … ya está en producción», lo manda la bandeja: NO lo "
               "mandes tú.")


def linea_pr(p):
    quien = "Jerry" if p.get("de_jerry") else f"{p.get('autor') or '?'} (otra persona)"
    extra = f" — todavía no salió: {p['pendiente']}" if p.get("pendiente") else ""
    return (f"- #{p['n']} «{re.sub(chr(10), ' ', str(p.get('titulo') or ''))[:140]}» — de {quien} — "
            f"{p.get('apps') or '?'}{extra} — {url_pr(p['n'])}")


def texto_verificacion(prs, deploy, origen="otro", fecha=None):
    """El ENCARGO de la verificación en producción. prs: [{"n", "titulo", "autor", "de_jerry", "apps", "pendiente"?}];
    origen «rapido» (camino rápido de pasada-prs.py, el ✅ ya salió) u «otro»."""
    o = (ORIGEN_RAPIDO if origen == "rapido" else ORIGEN_OTRO).replace("@DEPLOY@", str(deploy or "?"))
    return (PLANTILLA_VERIFICACION.replace("@FECHA@", fecha or time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()))
            .replace("@ORIGEN@", o).replace("@LISTA@", "\n".join(linea_pr(p) for p in prs)).replace("@HOSTS@", HOSTS))


PLANTILLA_FIX = """Corrección hacia adelante del PR #@N@ (@FECHA@). Ya está en producción y la verificación de QA mostró que NO
funciona@ROMPE@.

PR: https://github.com/Funnelchat20/Funnelchat/pull/@N@ — @TITULO@ (app @APP@). Ronda @RONDA@ de @RONDAS_MAX@.
Verificación: ~/encargos/@VER@/ (AVANCE.md, ENTREGA.json, los resultado.json y los videos de la cuenta de QA).
Qué se vio: @DETALLE@
Cómo se probó: @COMO@

Qué hacer:
1. NO reviertas ni toques la rama vieja: rama nueva desde main. `git -C ~/repos/Funnelchat fetch origin main` y
   `git -C ~/repos/Funnelchat worktree add ~/repos/Funnelchat-wt/@APP@/fixprod-@N@ -b hermes/@RAMA_APP@-fixprod-@N@ origin/main`
   (si ya existe ese worktree, úsalo).
2. Reproduce la falla con una prueba que la muestre (la misma llamada o el mismo flujo de la verificación), arréglala y corre
   las pruebas de lo que tocaste. Si al investigar ves que el PR sí funciona y la verificación se equivocó, no abras PR:
   explícalo con la evidencia en ENTREGA.json.
3. Abre el PR contra main con la etiqueta app:@APP@, título «fix-prod #@N@: …» y en el cuerpo la línea
   «Corrige hacia adelante #@N@» y lo que mostró la verificación. El servicio de merge lo revisa, lo mergea y lo despliega
   solo, y el QA lo vuelve a verificar en producción: no mergees, no despliegues y no esperes el CI.
Anota el avance en AVANCE.md. ENTREGA.json: {"texto": "<una línea: qué corregiste o por qué no hacía falta>", "archivos": [],
"pr_nuevo": "<url del PR nuevo, o vacío>"} (sin «prs»).
"""


def texto_fix(n, titulo, app, ver, it, ronda):
    rompe = it.get("rompe_prod") is True
    return (PLANTILLA_FIX.replace("@N@", str(n)).replace("@FECHA@", time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()))
            .replace("@ROMPE@", " y además rompió algo que funcionaba en producción" if rompe else "")
            .replace("@TITULO@", re.sub(r"\s+", " ", titulo or "")[:140]).replace("@APP@", app)
            .replace("@RAMA_APP@", "wha-link" if app == "whalinks" else app).replace("@VER@", ver)
            .replace("@RONDA@", str(ronda)).replace("@RONDAS_MAX@", str(RONDAS_PROD_MAX))
            .replace("@DETALLE@", re.sub(r"\s+", " ", str(it.get("detalle") or "?"))[:1500])
            .replace("@COMO@", re.sub(r"\s+", " ", str(it.get("como") or "?"))[:800]))


# ------------------------------------------------------------------ estado

def leer_estado():
    est = leer(EST_F, {}) or {}
    est = est if isinstance(est, dict) else {}
    for k in ("prs", "procesados", "cmp", "jobs"):
        est.setdefault(k, {})
    return est


def guardar_estado(est):
    if SECO:
        return
    tmp = EST_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(est, ensure_ascii=False, indent=1, sort_keys=True))
    os.replace(tmp, EST_F)


def ficha_pr(pr, est):
    """La entrada del registro para un PR de `gh pr list/view` (número, autor, rama, merge, partes, cadena de correcciones)."""
    archivos = [f.get("path") for f in pr.get("files") or [] if isinstance(f, dict)]
    autor = (pr.get("author") or {}).get("login") or ""
    rama = pr.get("headRefName") or ""
    e = {"titulo": re.sub(r"\s+", " ", pr.get("title") or "")[:160], "autor": autor, "rama": rama,
         "de_jerry": es_de_jerry(autor, rama), "merge": (pr.get("mergeCommit") or {}).get("oid"),
         "merged_at": pr.get("mergedAt"), "merged_ts": ts_iso(pr.get("mergedAt")), "partes": partes_de(archivos),
         "fase": "espera_deploy"}
    m = CORREGIR_RE.search(str(pr.get("body") or ""))
    if m:   # un arreglo hacia adelante: hereda la cadena del PR que corrige
        de = (est.get("prs") or {}).get(m.group(1)) or {}
        e["fix_de"] = int(m.group(1))
        e["cadena"] = int(de.get("cadena") or 0) + 1
    if not e["partes"]:
        e["fase"] = "sin_cambios_desplegables"
    return e


CAMPOS_PR = "number,title,author,headRefName,mergedAt,mergeCommit,files,body,state"


def pr_de_github(n):
    return gh_json("pr", "view", str(int(n)), "-R", REPO, "--json", CAMPOS_PR, timeout=60) or {}


# ------------------------------------------------------------------ cobertura: quién verifica cada PR

def verificaciones_existentes():
    """{n: [(creado_at, id)]} de los encargos de verificación en producción (clave verificacion-prod-…, del camino rápido
    o de este servicio), por los #N de su título."""
    out = {}
    for f in BASE.glob("*/estado.json"):
        s = leer(f, {}) or {}
        if not str(s.get("clave") or "").startswith(CLAVE_VER):
            continue
        for n in re.findall(r"#(\d+)", str(s.get("titulo") or "")):
            out.setdefault(n, []).append((float(s.get("creado_at") or 0), s.get("id") or f.parent.name))
    return out


def en_camino_rapido():
    """PRs cuyo deploy del camino rápido sigue en curso (su verificación la lanza pasada-prs.py al terminar)."""
    r = ((leer(PASADA_F, {}) or {}).get("rapido") or {}).get("apps") or {}
    return {str(p.get("n")) for d in r.values() if isinstance(d, dict) for p in ((d.get("deploy") or {}).get("prs") or [])}


# ------------------------------------------------------------------ la vuelta

def actualizar_prs(est, ahora):
    """Agrega al registro los PRs mergeados desde «desde» (todos los autores, todas las apps)."""
    desde = max(ts_iso(est["desde"]), ahora - BUSCAR_S)
    prs = gh_json("pr", "list", "-R", REPO, "--state", "merged", "--search", f"merged:>={iso(desde)}", "--limit", "100",
                  "--json", "number,mergedAt", timeout=120) or []
    for x in sorted(prs, key=lambda x: int(x.get("number") or 0)):
        k = str(x.get("number"))
        if k in est["prs"] or ts_iso(x.get("mergedAt")) < ts_iso(est["desde"]):
            continue
        try:
            pr = pr_de_github(k)
        except Exception as ex:
            log(f"#{k}: no pude leer el PR ({str(ex)[:120]}); va en la próxima vuelta")
            continue
        e = est["prs"][k] = ficha_pr(pr, est)
        e["visto_at"] = ahora
        log(f"#{k} de {e['autor']} mergeado ({e['fase']}: {json.dumps(e['partes'], ensure_ascii=False)})")
        evento(evento="mergeado", pr=int(k), autor=e["autor"], de_jerry=e["de_jerry"], partes=e["partes"], fase=e["fase"])


def mirar_produccion(est, ahora, tags, corridas):
    for k, e in est["prs"].items():
        if e.get("fase") != "espera_deploy":
            continue
        hechas, faltan = en_produccion(est, e, tags, corridas)
        if hechas and not e.get("primera_parte_at"):
            e["primera_parte_at"] = ahora
        e["en_prod"], e["faltan"] = hechas, faltan
        parcial = hechas and faltan and ahora - int(e.get("primera_parte_at") or ahora) >= ESPERA_PARCIAL_S
        if hechas and (not faltan or parcial):
            e["fase"], e["en_prod_at"] = "en_prod", ahora
            log(f"#{k} en producción ({'; '.join(v['deploy'] for v in hechas.values())})"
                + (f"; todavía no salió: {', '.join(faltan)}" if faltan else ""))
            evento(evento="en_produccion", pr=int(k), partes=sorted(hechas), faltan=faltan,
                   deploy=[v["deploy"] for v in hechas.values()])
        elif not hechas and ahora - float(e.get("merged_ts") or ahora) > ESPERA_MAX_S:
            e["fase"] = "sin_deploy"
            log(f"#{k}: mergeado hace más de {ESPERA_MAX_S // 3600} h y no llegó a producción ({', '.join(faltan)}): no se verifica")
            evento(evento="sin_deploy", pr=int(k), faltan=faltan)


def apps_txt(e):
    partes = sorted((e.get("en_prod") or {}).keys())
    return ", ".join(partes) or ", ".join(f"{a} ({'/'.join(p)})" for a, p in (e.get("partes") or {}).items())


def lanzar_grupo(est, grupo, ahora, prueba=False):
    """Una verificación para los PRs de un mismo deploy. Devuelve el id del encargo o None."""
    apps = sorted({app_de(nombre) for _, e in grupo for nombre in (e.get("en_prod") or {})}
                  or {a for _, e in grupo for a in (e.get("partes") or {}) if a != "*"} or {"monorepo"})
    deploys = sorted({v["deploy"] for _, e in grupo for v in (e.get("en_prod") or {}).values()})
    shas = sorted({v["sha"] for _, e in grupo for v in (e.get("en_prod") or {}).values() if v.get("sha")})
    nums = sorted(int(k) for k, _ in grupo)
    firma = hashlib.sha1((",".join(map(str, nums)) + "|" + ",".join(shas)).encode()).hexdigest()[:8]
    prs = [{"n": int(k), "titulo": e.get("titulo"), "autor": e.get("autor"), "de_jerry": e.get("de_jerry"),
            "apps": apps_txt(e), "pendiente": ", ".join(e.get("faltan") or [])} for k, e in sorted(grupo, key=lambda x: int(x[0]))]
    texto = texto_verificacion(prs, "; ".join(deploys) or "deploy a producción", "otro")
    app = apps[0]
    titulo = f"En producción ({'+'.join(apps)}): " + ", ".join(f"#{n}" for n in nums)
    if prueba:
        clave = f"{CLAVE_PRUEBA}{'+'.join(apps)}-{firma}-{int(ahora)}"
        extra = ["--de-juan", "--sin-entrega", "--app", app]
        titulo = "Prueba de QA: " + titulo
    else:
        clave = f"{CLAVE_VER}{'+'.join(apps)}-{(shas[-1] if shas else 'x')[:10]}-{firma}"
        extra = ["--de-juan", "--para", f"wa:{juan_jid()}", "--app", app]
    if SECO:
        log(f"lanzaría «{titulo}» (clave {clave})")
        return None
    return nuevo_encargo(titulo, texto, clave, extra)


def lanzar_verificaciones(est, ahora):
    if not any(e.get("fase") == "en_prod" for e in est["prs"].values()):
        return
    existentes = verificaciones_existentes()
    rapido = en_camino_rapido()
    grupos = {}
    for k, e in est["prs"].items():
        if e.get("fase") != "en_prod" or ahora < int(e.get("no_antes") or 0):
            continue
        ya = [i for t, i in sorted(existentes.get(k) or []) if t >= float(e.get("merged_ts") or 0) - 60]
        if ya:
            e.update({"fase": "cubierto", "verificacion": ya[-1]})
            log(f"#{k}: ya lo verifica {ya[-1]}")
            evento(evento="cubierto", pr=int(k), verificacion=ya[-1])
            continue
        if k in rapido or ahora - int(e.get("en_prod_at") or ahora) < GRACIA_S:
            continue   # el camino rápido lanza la suya (si no lo hizo en GRACIA_S, va la de este servicio)
        # un deploy = lo desplegado (el commit de los tags o de la corrida): los PRs que salieron con él, juntos
        grupos.setdefault(tuple(sorted({v.get("sha") or "" for v in (e.get("en_prod") or {}).values()})), []).append((k, e))
    for grupo in grupos.values():
        eid = lanzar_grupo(est, grupo, ahora)
        for k, e in grupo:
            if eid:
                e.update({"fase": "lanzado", "verificacion": eid, "lanzado_at": ahora})
            elif not SECO:
                e["no_antes"] = ahora + RELANZAR_S
        if eid:
            log(f"verificación {eid}: " + ", ".join(f"#{k}" for k, _ in grupo))
            evento(evento="lanzado", prs=[int(k) for k, _ in grupo], verificacion=eid)


# ------------------------------------------------------------------ resultados

def _num_pr(u):
    m = re.search(r"/pull/(\d+)", str(u or "")) or re.fullmatch(r"#?(\d+)", str(u or "").strip())
    return m.group(1) if m else None


def resultados_de(d, st):
    """{n: item de qa_prod validado} de una verificación terminada, para cada #N del título (sin dato: «sin_resultado»)."""
    try:
        ent = json.loads((d / "ENTREGA.json").read_text())
    except Exception:
        ent = {}
    items = {}
    lista = ent.get("qa_prod") if isinstance(ent, dict) else None
    for x in lista if isinstance(lista, list) else []:
        if not isinstance(x, dict):
            continue
        n = _num_pr(x.get("pr"))
        if not n:
            continue
        res = str(x.get("resultado") or "").strip().lower()
        items[n] = {"resultado": res if res in RESULTADOS else "sin_resultado",
                    "como": re.sub(r"\s+", " ", str(x.get("como") or ""))[:800],
                    "detalle": re.sub(r"\s+", " ", str(x.get("detalle") or ""))[:1500],
                    "por_que_no": re.sub(r"\s+", " ", str(x.get("por_que_no") or ""))[:500],
                    "rompe_prod": x.get("rompe_prod") is True,
                    "evidencia": [str(v)[:300] for v in (x.get("evidencia") or []) if isinstance(v, str)][:6]}
    nums = list(dict.fromkeys(re.findall(r"#(\d+)", str(st.get("titulo") or "")) + list(items)))
    sin = "sin_terminar" if st.get("estado") == "sin_terminar" else "sin_resultado"
    return {n: items.get(n) or {"resultado": sin, "como": "", "detalle": "", "por_que_no": "", "rompe_prod": False,
                                "evidencia": []} for n in nums}


def procesar_resultados(est, ahora):
    for f in sorted(BASE.glob("*/estado.json")):
        st = leer(f, {}) or {}
        clave = str(st.get("clave") or "")
        if not clave.startswith((CLAVE_VER, CLAVE_PRUEBA)):
            continue
        eid = st.get("id") or f.parent.name
        if eid in est["procesados"] or float(st.get("creado_at") or 0) < float(est.get("resultados_desde") or ahora):
            continue
        if st.get("estado") not in ("terminado", "sin_terminar"):
            continue
        prueba = clave.startswith(CLAVE_PRUEBA)
        for n, it in resultados_de(f.parent, st).items():
            e = est["prs"].get(n)
            if e is None:   # un PR del camino rápido de antes de «desde», o uno que la lista no trajo
                try:
                    e = est["prs"][n] = ficha_pr(pr_de_github(n), est)
                except Exception as ex:
                    log(f"#{n}: no pude leer el PR ({str(ex)[:120]})")
                    e = est["prs"][n] = {"titulo": "", "autor": "", "de_jerry": False}
            e.update({"fase": "verificado", "verificacion": eid, "resultado": it["resultado"], "como": it["como"],
                      "detalle": it["detalle"], "por_que_no": it["por_que_no"], "rompe_prod": it["rompe_prod"],
                      "evidencia": it["evidencia"], "verificado_at": ahora, **({"prueba": True} if prueba else {})})
            log(f"#{n}: {it['resultado']}{' (prueba)' if prueba else ''} — {(it['como'] or it['por_que_no'])[:160]}")
            evento(evento="resultado", pr=int(n), resultado=it["resultado"], como=it["como"], detalle=it["detalle"][:400],
                   por_que_no=it["por_que_no"], rompe_prod=it["rompe_prod"], evidencia=it["evidencia"], verificacion=eid,
                   prueba=prueba, de_jerry=e.get("de_jerry"), autor=e.get("autor"))
            if it["resultado"] == "falla" and not prueba and not (STATE / ACCIONES_OFF).exists():
                actuar(est, n, e, it, st, ahora)
        if not SECO:
            est["procesados"][eid] = ahora
    viejo = ahora - 30 * 86400
    est["procesados"] = {k: v for k, v in est["procesados"].items() if v >= viejo}


def actuar(est, n, e, it, st, ahora):
    """Falla en producción: un PR de Jerry vuelve a Jerry (corrección hacia adelante) y Juan se entera solo si rompió
    producción o si ya no quedan rondas; el de otra persona le llega a Juan con la evidencia (nunca al autor)."""
    titulo = e.get("titulo") or ""
    ver = st.get("id") or ""
    entregado = st.get("entrega") == "entregado"
    if e.get("de_jerry"):
        if e.get("fix"):
            return   # ya tiene su corrección (otra verificación del mismo PR no lanza otra)
        cadena = int(e.get("cadena") or 0)
        if cadena >= RONDAS_PROD_MAX:
            e["fase"] = "para_juan"
            avisar_juan(f"Me bloquea: #{n} ({titulo[:90]}) sigue sin funcionar en producción después de {cadena} "
                        f"correcciones automáticas: {it['detalle'][:400]} {url_pr(n)}")
            evento(evento="para_juan", pr=int(n), motivo="sin rondas de corrección", verificacion=ver)
            return
        apps = [a for a in (e.get("partes") or {}) if a != "*"] or ["conversations"]
        app = apps[0]
        eid = None if SECO else nuevo_encargo(f"Corregir en producción #{n} ({app})",
                                              texto_fix(n, titulo, app, ver, it, cadena + 1),
                                              f"{CLAVE_FIX}{n}-{ver[:11]}",
                                              ["--de-juan", "--prioridad", "--sin-entrega", "--app", app])
        e["fix"] = {"encargo": eid, "at": ahora, "ronda": cadena + 1}
        e["fase"] = "corrigiendo" if eid else "para_juan"
        log(f"#{n}: no funciona en producción → corrección hacia adelante {eid or '(no se pudo lanzar)'}")
        evento(evento="correccion", pr=int(n), encargo=eid, verificacion=ver, rompe_prod=it["rompe_prod"])
        if it["rompe_prod"] or not eid:
            avisar_juan(f"Me bloquea: #{n} ({titulo[:90]}) "
                        + ("rompió producción" if it["rompe_prod"] else "no funciona en producción")
                        + f": {it['detalle'][:400]} (lo probé así: {it['como'][:200]}). "
                        + (f"Ya lancé la corrección hacia adelante ({eid}); " if eid else "No pude lanzar la corrección; ")
                        + f"si hace falta revertir antes, es tuyo o del Centinela. {url_pr(n)}")
        return
    if e.get("avisado_falla"):
        return
    e["avisado_falla"] = ver
    e["fase"] = "avisado_a_juan"
    evid = ("el video y las respuestas van en la verificación «" + (st.get("titulo") or "")[:80] + "» que te mandé"
            if entregado else f"la evidencia quedó en ~/encargos/{ver}/")
    avisar_juan(f"⚠️ QA en producción: #{n} de {e.get('autor') or '?'} ({titulo[:90]}) "
                + ("rompió producción" if it["rompe_prod"] else "no funciona como dice el PR")
                + f": {it['detalle'][:500]}\nCómo lo probé: {it['como'][:300]}\nEvidencia: {evid}. {url_pr(n)}")
    evento(evento="aviso_juan", pr=int(n), autor=e.get("autor"), verificacion=ver, rompe_prod=it["rompe_prod"])


# ------------------------------------------------------------------ comandos

def con_candado(fn):
    LOCK_F.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_F.open("a") as lf:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("otra qa-postdeploy.py está corriendo")
            return 0
        return fn()


def pasada(desde=None):
    if (STATE / OFF).exists():
        return 0
    est = leer_estado()
    ahora = int(time.time())
    if desde:   # --desde: mirar (o volver a mirar) desde esa fecha; los resultados, de las verificaciones desde ahí
        est["desde"], est["resultados_desde"] = iso(ts_iso(desde)), int(ts_iso(desde))
    if not est.get("desde"):   # la primera vez: desde ahora (lo de antes se verifica a mano con `verificar`)
        est["desde"] = iso(ahora)
        log(f"primera vuelta: miro los PRs mergeados desde {est['desde']}")
    est.setdefault("resultados_desde", ahora)
    try:
        actualizar_prs(est, ahora)
        tags = tags_produccion()
        mirar_produccion(est, ahora, tags, Corridas(est))
        lanzar_verificaciones(est, ahora)
    except Exception as ex:
        log(f"la vuelta falló ({type(ex).__name__}: {str(ex)[:300]})")
    try:
        procesar_resultados(est, ahora)
    except Exception as ex:
        log(f"no pude procesar los resultados ({type(ex).__name__}: {str(ex)[:300]})")
    viejo = ahora - 30 * 86400   # el registro guarda 30 días
    est["prs"] = {k: e for k, e in est["prs"].items()
                  if float(e.get("verificado_at") or e.get("visto_at") or e.get("merged_ts") or ahora) >= viejo}
    est["ultima_vuelta"] = ahora
    guardar_estado(est)
    return 0


def verificar(nums, sin_entrega, forzar):
    est = leer_estado()
    ahora = int(time.time())
    est.setdefault("resultados_desde", ahora)
    tags = tags_produccion()
    corridas = Corridas(est)
    grupo = []
    for n in nums:
        pr = pr_de_github(n)
        if pr.get("state") != "MERGED":
            log(f"#{n} no está mergeado ({pr.get('state')})")
            return 1
        e = dict(est["prs"].get(str(n)) or {})
        e.update({k: v for k, v in ficha_pr(pr, est).items() if k != "fase"})
        hechas, faltan = en_produccion(est, e, tags, corridas)
        if not hechas and not forzar:
            log(f"#{n} todavía no está en producción ({', '.join(faltan) or 'sin partes desplegables'}); --forzar para "
                "verificarlo igual")
            return 1
        e.update({"en_prod": hechas, "faltan": faltan})
        log(f"#{n}: " + "; ".join(v["deploy"] for v in hechas.values()) + (f"; falta {', '.join(faltan)}" if faltan else ""))
        grupo.append((str(n), e))
    eid = lanzar_grupo(est, grupo, ahora, prueba=sin_entrega)
    if not eid:
        return 0 if SECO else 1
    for k, e in grupo:
        e.update({"fase": "lanzado", "verificacion": eid, "lanzado_at": ahora, "visto_at": ahora,
                  **({"prueba": True} if sin_entrega else {})})
        est["prs"][k] = e
    evento(evento="lanzado", prs=[int(k) for k, _ in grupo], verificacion=eid, a_mano=True, prueba=sin_entrega)
    guardar_estado(est)
    print(eid)
    return 0


def estado(n=None):
    est = leer_estado()
    for k, e in sorted(est["prs"].items(), key=lambda x: int(x[0])):
        if n and k != str(n):
            continue
        print(f"#{k:>5} {('Jerry' if e.get('de_jerry') else e.get('autor') or '?')[:20]:20} {e.get('fase', '?'):24} "
              f"{e.get('resultado') or '':15} {e.get('verificacion') or ''}")
        if n:
            print(json.dumps(e, ensure_ascii=False, indent=1))
    return 0


def main():
    global SECO
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pasada", help="la vuelta del timer")
    p.add_argument("--seco", action="store_true")
    p.add_argument("--desde", help="ISO (2026-11-28T00:00:00Z): mirar los PRs mergeados desde ahí (para ver en seco)")
    v = sub.add_parser("verificar", help="verificación a mano de PRs ya en producción")
    v.add_argument("--pr", type=int, action="append", required=True)
    v.add_argument("--sin-entrega", action="store_true", help="prueba: no le llega a nadie, sin acciones")
    v.add_argument("--forzar", action="store_true", help="aunque no se vea en producción")
    v.add_argument("--seco", action="store_true")
    s = sub.add_parser("estado")
    s.add_argument("--pr", type=int)
    a = ap.parse_args()
    SECO = bool(getattr(a, "seco", False))
    if a.cmd == "pasada":
        return con_candado(lambda: pasada(a.desde))
    if a.cmd == "verificar":
        return con_candado(lambda: verificar(a.pr, a.sin_entrega, a.forzar))
    return estado(a.pr)


if __name__ == "__main__":
    sys.exit(main())
