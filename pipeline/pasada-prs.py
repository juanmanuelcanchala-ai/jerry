#!/usr/bin/env python3
"""Pasada de los PRs listos de Jerry (18-nov; desde el 26-nov, apenas cada PR queda listo).

Juan, por WhatsApp (18-nov): «de los PRs que ya tiene listos Jerry, que haga la pasada con AWS y si está listo que mergee,
así como ha hecho siempre, sin autorización; verifica que mande un video mostrando la solución». Esa misma tarde se hizo a
mano (encargos 1118-151207-pasada-de-prs-listos-con-aws-c y -r); este script la deja andando sola:

  busca los PRs abiertos de Jerry en Funnelchat20/Funnelchat (ramas agent/* o hermes/*) que estén listos (no draft,
  MERGEABLE, CI terminado y en verde, o rojo solo en lo que también está rojo en main), descarta lo que nunca se mergea solo
  (migraciones, wapi-go, wapi-gateway, platform-gate, .github/, tools/, más de una app) y, por cada app con PRs nuevos (o
  con commits nuevos desde la última pasada), lanza un encargo «de Juan» con la plantilla de la pasada a mano: AWS y
  Sentry, revisor independiente, video, merge con squash, deploy y verificación en producción. La entrega va al WhatsApp
  de Juan.

26-nov (Juan: «quita todos esos topes, no se necesita horario para despliegue; además esa pasada no debería ser un cron,
debería ser que cada que se sume un PR a la lista procesarlo y subirlo»). Antes: timer cada 2 h de 12 a 22 UTC, 4 pasadas
por día, 5 PRs por pasada y una sola pasada a la vez; la mediana del PR al merge era 9,6 h, 8,6 de ellas esperando la
pasada. Ahora corre como servicio (`--vigilar`, unidad jerry-pasada-prs): mira cada VIGILAR_S (GitHub no avisa a
hermes) y lanza la pasada apenas un PR queda listo, a cualquier hora, sin tope por día ni por pasada. Lo único que se
mantiene es una pasada por app a la vez (dos deploys de la misma app no pueden ir juntos); las de apps distintas corren
en paralelo y un PR de una app ocupada entra en cuanto esa pasada termina.

La flota de Instabox: sus entregas las aprueba Juan en Torre (/propuestas, 18-nov) y las sube importar-flota.py, que deja
<carpeta>/IMPORTACION.json en «pr_listo» con el PR y el head que empujó. Un PR con entrega de la flota (pr-*-pr<N>) entra en
la pasada solo así: importado, con la aprobación vigente (DECISION.json «aprobado» con el mismo sha256) y en ese head (o con
encima solo commits de Jerry, p. ej. la actualización con main). Si no, queda fuera: espera la decisión de Juan. Los PRs que
abrió el importador (req-*, tv-*) entran como los demás de Jerry, con el dato de la aprobación.
Los PRs de las personas del equipo (otras ramas, sin importación de la flota) siguen su proceso de siempre.

Una pasada por app a la vez; una pasada viva que no dice sus apps (las manuales, clave «pasada-prs-…», o las de antes del
26-nov) frena todas. Registro en state/pasada-prs.json (por PR: el head que se vio y qué se hizo; un PR vuelve a la pasada
si tiene commits nuevos, si su CI rojo se puso verde, o REINTENTO_S después si el encargo no se pudo entregar; 24 h si
alguien lo canceló). Interruptores: state/pasada-prs-off (esta pasada) y state/monorepo-off (todo el monorepo). `--seco`:
dice qué haría, sin lanzar ni guardar.

27-nov, CAMINO RÁPIDO (Juan: «se está demorando 51 minutos en salir, requiero bajarlo a 20 min máximo»; y «apenas se
despliega, que dé el aviso de que ya salió a prod y luego mandarle el video»). Medido: de los 51 min, ~7 eran la pasada con
agente antes del merge (arrancar, releer, revisor), 10-46 min esperando que otra pasada de la misma app terminara de
vigilar producción, y 10-42 min esperando turno de encargo. Ahora el servicio hace solo lo que no necesita un agente:
  1. apenas aparece un PR de Jerry (o un head nuevo), y mientras corre el CI: la puerta (motivo_nunca, componentes que se
     despliegan, la issue o el PR que piden aprobación, el nivel de riesgo de gatekeeper.py, el prompt de Nova) y el revisor
     independiente (revisar-pr.py, en segundo plano);
  2. con el CI en verde y el revisor «aprobado»: mergea con mergear-pr.sh y dispara el deploy de esa app (nova sale sola con
     el push) con los componentes que tocó el PR;
  3. con el deploy en verde: corre prod-mono.py en ese momento (el ✅ a quien lo reportó sale en la próxima vuelta de la
     bandeja, sin esperar su timer de 10 min) y lanza el encargo de verificación en producción y video, que ya no frena a
     nadie: el video le llega a la persona después, citando el ✅;
  4. revisor con «cambios» o «bloqueo», CI en rojo o conflicto con main: el PR vuelve solo a Jerry (encargo de corrección
     con prioridad en la misma rama), hasta RONDAS_MAX veces; después, y en lo que nunca sale solo (migraciones, crítico,
     aprobación pedida, prompt de Nova), queda para Juan con un mensaje por privado («Me bloquea: …») y la etiqueta
     espera-juan.
Una app con un deploy en curso no mergea otro PR hasta que termine (los PRs listos de esa app salen juntos en el siguiente);
un deploy en rojo frena esa app hasta que haya uno en verde. Lo que no tiene deploy conocido (stats, whalinks,
frontend-library…) sigue por la pasada con agente de siempre. Registro en «rapido» de state/pasada-prs.json. Volver a la
pasada con agente para todo: state/merge-rapido-off.

28-nov, AUDITOR Y ATACANTE (Juan: «termina de completar … el atacante, auditor»): con el revisor, y también mientras corre el
CI, arrancan auditar-pr.py (el auditor determinista: tests borrados, saltados o con aserciones perdidas en todas las apps,
migraciones editadas, dependencias que bajan…; tarda segundos y el revisor arranca después para leer sus avisos) y
atacar-pr.py (el atacante, Kiro GPT: busca fallas reales y prueba cada una con un test que corre solo ese archivo). El merge
espera al auditor y al atacante hasta ATACANTE_ESPERA_S desde que apareció el head (≈ el CI + 3 min); lo que bloquea el
auditor o confirma el atacante vuelve a Jerry por el mismo camino que el «cambios» del revisor (una sola ronda con todo, y
los tests del atacante van adjuntos para que la corrección los haga pasar). Si el revisor da «cambios», atacar-pr.py
--revisor pone a prueba sus hallazgos: si ninguno se puede demostrar (ni con un test ni en el código) y ningún hallazgo alto
de seguridad queda sin refutar, deja un aval y el PR sale sin pagar una ronda. Un ataque que termina después del merge y
confirma algo lanza una corrección hacia adelante (rama nueva desde main); lo mismo con lo que confirme en un head que ya
pasó por una corrección (ATAQUE_RONDAS: el atacante cuesta como mucho una ronda). Respeta RONDAS_MAX y CORRECCIONES_MAX; no ataca lo
que no tiene código que se despliega. Interruptores: state/auditor-off y state/atacante-off (lo sacan del camino sin tocar
nada más).
29-nov, SEGUNDO REVISOR (Juan, decisión 1: «Segundo revisor»): lo que el revisor frena sin ser crítico ya no le llega a Juan de
una. Tres casos van antes a un segundo revisor independiente (revisar-pr.py --segundo: Claude Opus por la reserva, de otra
familia que el primero; sin cupo, Kiro claude-opus-5.5): (a) el revisor dice que el PR «pide aprobación» y no nombra a nadie
ni pide un paso fuera del PR (nombra_o_fuera); (b) el revisor dio «cambios» y ya hubo RONDAS_MAX correcciones; (c) el CI
sigue en rojo con RONDAS_MAX correcciones hechas, o una corrección (del CI o del revisor) terminó sin cambiar el PR. Si
aprueba, el PR sigue por el camino rápido (mergear-pr.sh acepta su aprobación de ese sha para un «cambios»); con el CI en
rojo, solo si dice que la falla es ajena al PR: se vuelve a correr una vez (gh run rerun --failed) y sale si queda en verde.
Si pide cambios, hay una ronda más (SEG_RONDAS: la 3.ª corrección, con sus hallazgos); en el head nuevo vuelve a decidir si
el revisor sigue sin aprobar. A Juan le llega solo si dice que es suyo («solo_juan»: alguien nombrado, un paso fuera del
diff, plata, auth, infra o una decisión de producto), si tampoco aprueba después de la 3.ª corrección, si el CI sigue rojo
después de re-correrlo o si no pudo revisar en SEG_INTENTOS intentos. Lo crítico por la política (aunque Juan lo haya
aprobado) y el «bloqueo» del primer revisor no pasan por acá. Registro en state/segundo-revisor.jsonl. Interruptor:
state/segundo-revisor-off (o sin revisar-pr.py instalado): todo como antes. Los PRs que ya le habían quedado a Juan se
vuelven a mirar con `--segundo-revisor <N> …` (encolar_segundo).
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
STATE = PIPE / "state"
REG = STATE / "pasada-prs.json"
BASE = HOME / "encargos"
ENTRADA_FLOTA = HOME / "entrada" / "instabox"
REPO = "Funnelchat20/Funnelchat"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
JUAN_JID_RESPALDO = "573000000101@s.whatsapp.net"

AUTORES = {"jerry-funnelchat", "juanmanuelcanchala-ai"}   # el segundo: PRs de Jerry pasados en el corte al monorepo
# 26-nov: sin ventana horaria, sin tope por día y sin tope de PRs por pasada (antes HORA_UTC, MAX_DIA, MAX_PRS y el
# archivo state/pasada-prs-sin-tope)
VIGILAR_S = 20               # cada cuánto mira GitHub el servicio (--vigilar); 27-nov: antes 60
REINTENTO_S = 3600           # un PR cuyo encargo no se pudo entregar vuelve a la pasada pasado este tiempo (antes 24 h)
REINTENTO_CANCELADO_S = 24 * 3600   # si alguien canceló la pasada, no se relanza enseguida
CLAVE_PREFIJO = "pasada-prs-"
VIVOS = ("en_cola", "corriendo", "entregando")
TODAS = "*"                  # app ocupada comodín: una pasada viva que no dice sus apps frena todas

NUNCA_RUTAS = ("apps/wapi-go/", "packages/wapi-gateway/", "packages/platform-gate/", ".github/", "tools/")
MIGRACION_RE = re.compile(r"(^|/)(database/migrations|migrations|alembic[^/]*/versions)/")
APP_RE = re.compile(r"^(apps|packages)/([^/]+)/")

SECO = False
VIGILANDO = False
_DICHO, _DICHO_AHORA = set(), set()   # con --vigilar, cada aviso sale una vez mientras se repita vuelta tras vuelta


def log(m):
    if VIGILANDO:
        _DICHO_AHORA.add(m)
        if m in _DICHO:
            return
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if SECO else "") + m, flush=True)


def gh(*a, timeout=90):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(a[:3])}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def gh_json(*a, timeout=90):
    return json.loads(gh(*a, timeout=timeout) or "null")


def leer(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def guardar_reg(reg):
    tmp = REG.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1, sort_keys=True))
    os.replace(tmp, REG)


def juan_jid():
    p = leer(STATE / "personas.json", {}) or {}
    for v in p.values():
        if isinstance(v, dict) and v.get("rol") == "approver":
            for w in v.get("whatsapp") or []:
                w = re.sub(r"[^0-9]", "", str(w)) if str(w).startswith("+") else ""
                if w:
                    return f"{w}@s.whatsapp.net"
    return JUAN_JID_RESPALDO


# ---------------------------------------------------------------- encargos de pasada

def encargos_pasada():
    """[(id, estado.json)] de los encargos de pasada (automáticos y a mano: clave «pasada-prs-…»)."""
    out = []
    for e in sorted(BASE.glob("*/estado.json")):
        s = leer(e, {}) or {}
        if str(s.get("clave") or "").startswith(CLAVE_PREFIJO):
            out.append((e.parent.name, s))
    return out


def apps_ocupadas(reg, pasadas):
    """{app: encargo} de las pasadas vivas. Una viva que no figura en el registro con sus apps (manual, o lanzada antes
    del 26-nov) ocupa TODAS: se espera a que termine, como antes."""
    apps_de = {p.get("encargo"): p.get("apps") for p in reg.get("pasadas", []) if p.get("encargo")}
    ocupadas = {}
    for eid, s in pasadas:
        if s.get("estado") in VIVOS:
            for app in (apps_de.get(eid) or [TODAS]):
                ocupadas.setdefault(app, eid)
    return ocupadas


def por_app(sel):
    """[(app, [PRs])] en el orden de sel (los PRs más viejos primero), una entrada por app."""
    grupos = {}
    for p in sel:
        grupos.setdefault(p["app"], []).append(p)
    return list(grupos.items())


# ---------------------------------------------------------------- filtros

def importados_flota():
    """{n: {...}}: PRs que importar-flota.py dejó listos (IMPORTACION.json «pr_listo») con la aprobación de Torre vigente."""
    out = {}
    try:
        carpetas = [d for d in ENTRADA_FLOTA.iterdir() if d.is_dir() and not d.is_symlink()]
    except Exception:
        return out
    for d in carpetas:
        imp = leer(d / "IMPORTACION.json", {}) or {}
        dec = leer(d / "DECISION.json", {}) or {}
        if not isinstance(imp, dict) or not isinstance(dec, dict):
            continue
        if imp.get("estado") != "pr_listo" or not imp.get("pr") or not re.fullmatch(r"[0-9a-f]{40}", str(imp.get("sha") or "")):
            continue
        if dec.get("decision") != "aprobado" or not dec.get("sha256_patch") or dec.get("sha256_patch") != imp.get("sha256_patch"):
            continue
        ent = leer(d / "ENTREGA.json", {}) or {}
        try:
            out[int(imp["pr"])] = {"carpeta": d.name, "sha": imp["sha"], "por": dec.get("por"), "fecha": dec.get("fecha"),
                                   "migracion": bool(ent.get("requiere_migracion"))}
        except Exception:
            continue
    return out


def solo_commits_de_jerry(desde, hasta):
    """¿`hasta` es `desde` más commits de Jerry nada más (p. ej. la actualización con main que hace la pasada)?"""
    try:
        c = gh_json("api", f"repos/{REPO}/compare/{desde}...{hasta}", "-q",
                    "{status: .status, autores: [.commits[] | ((.author.login // \"\") + \"|\" + (.committer.login // \"\"))]}")
    except Exception:
        return False
    if not isinstance(c, dict) or c.get("status") != "ahead":
        return False
    return all(a.split("|")[0] == "jerry-funnelchat" or a.split("|")[1] == "jerry-funnelchat" for a in c.get("autores") or [])


def con_entrega_de_flota(n):
    try:
        return any(ENTRADA_FLOTA.glob(f"pr-*-pr{int(n)}"))
    except Exception:
        return False


def archivos_pr(n):
    out = gh("api", "--paginate", f"repos/{REPO}/pulls/{int(n)}/files?per_page=100", "-q", ".[].filename", timeout=120)
    return [l.strip() for l in out.splitlines() if l.strip()]


def motivo_nunca(archivos):
    """Motivo por el que el PR nunca se mergea solo (o None). Mismo criterio que la plantilla de la pasada."""
    if not archivos:
        return "sin archivos"
    for f in archivos:
        if f.startswith(NUNCA_RUTAS):
            return f"toca {f.split('/')[0] if f.startswith(('.github/', 'tools/')) else '/'.join(f.split('/')[:2])}"
        if "/.github/" in "/" + f:   # también la copia de los workflows que vive dentro de cada app (apps/<app>/.github/)
            return f"toca workflows ({f})"
        if MIGRACION_RE.search(f):
            return "trae migraciones"
    apps = {m.group(0) for m in (APP_RE.match(f) for f in archivos) if m}
    fuera = [f for f in archivos if not APP_RE.match(f)]
    if fuera:
        return f"toca archivos fuera de apps/ y packages/ ({fuera[0]})"
    if len(apps) > 1:
        return "toca más de una app (" + ", ".join(sorted(a.rstrip("/") for a in apps)) + ")"
    return None


_ROJO_MAIN = {}
ROJO_MAIN_TTL_S = 600   # 26-nov: con --vigilar el proceso no termina; main cambia, así que el dato vence


def rojo_en_main(workflow):
    """¿La última corrida en main de ese workflow terminó en rojo? (un check rojo del PR que también está rojo en main no
    frena: lo decide el encargo con la misma regla)."""
    if not workflow:
        return False
    hecho = _ROJO_MAIN.get(workflow)
    if not hecho or time.time() - hecho[1] > ROJO_MAIN_TTL_S:
        try:
            runs = gh_json("run", "list", "-R", REPO, "--branch", "main", "--workflow", workflow, "--status", "completed",
                           "--limit", "1", "--json", "conclusion")
            rojo = bool(runs) and runs[0].get("conclusion") in ("failure", "timed_out")
        except Exception:
            rojo = False
        hecho = _ROJO_MAIN[workflow] = (rojo, time.time())
    return bool(hecho[0])


def estado_ci(checks):
    """('pendiente'|'rojo'|'verde', detalle). Verde también si lo rojo está rojo en main."""
    pend, rojos, tolerados = [], [], []
    for c in checks or []:
        if c.get("__typename") == "StatusContext":
            st = str(c.get("state") or "").upper()
            nombre = c.get("context") or "?"
            if st in ("PENDING", "EXPECTED"):
                pend.append(nombre)
            elif st in ("FAILURE", "ERROR"):
                rojos.append(nombre)
            continue
        nombre = c.get("name") or "?"
        if str(c.get("status") or "").upper() != "COMPLETED":
            pend.append(nombre)
            continue
        if str(c.get("conclusion") or "").upper() in ("FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"):
            (tolerados if rojo_en_main(c.get("workflowName")) else rojos).append(nombre)
    if pend:
        return "pendiente", ", ".join(sorted(set(pend)))[:200]
    if rojos:
        return "rojo", ", ".join(sorted(set(rojos)))[:200]
    return "verde", (("rojo también en main: " + ", ".join(sorted(set(tolerados)))) if tolerados else "")[:200]


def app_de(pr, archivos):
    for l in pr.get("labels") or []:
        nombre = l.get("name") if isinstance(l, dict) else str(l)
        if str(nombre).startswith("app:"):
            return nombre[4:]
    m = next((APP_RE.match(f) for f in archivos if APP_RE.match(f)), None)
    return m.group(2) if m else "?"


# ---------------------------------------------------------------- plantilla

PLANTILLA = """Pasada automática de PRs listos de Jerry ({fecha}).

Autorización (Juan, por WhatsApp el 18-nov, regla que sigue vigente): «de los PRs que ya tiene listos Jerry, que haga la
pasada con AWS y si está listo que mergee, así como ha hecho siempre, sin autorización; verifica que mande un video
mostrando la solución». Juan AUTORIZA mergear y desplegar los PRs de la lista de abajo que pasen todo lo que sigue. Esta
pasada la lanzó ~/pipeline/pasada-prs.py apenas estos PRs quedaron listos: los PRs ya pasaron un primer filtro (rama agent/*
o hermes/*, no draft, MERGEABLE, CI terminado y en verde o rojo solo en lo que también está rojo en main, sin migraciones,
sin wapi-go, wapi-gateway, platform-gate, .github/ ni tools/, una sola app). Vuelve a comprobarlo todo: pudo cambiar desde
entonces. Esta pasada es la única de la app {app} ahora; puede haber otras pasadas corriendo a la vez para OTRAS apps:
no toques sus PRs ni sus deploys. Juan quiere que lo listo salga apenas está listo, a cualquier hora del día.
Desde el 27-nov el servicio de merge mergea y despliega solo lo que puede; estos PRs son los que NO puede (app sin deploy
automático o archivos fuera de lo que despliega): mergearlos y desplegarlos es justamente este encargo (la regla de no
mergear tú y no esperar el CI no aplica acá).

PRS DE ESTA PASADA (Funnelchat20/Funnelchat, app {app}; uno a la vez, en este orden):
{lista}

NUNCA se mergea (déjalo en la lista para Juan, con el motivo):
- PRs con migraciones (database/migrations, alembic*/versions, migrations/), o que toquen apps/wapi-go, packages/wapi-gateway,
  packages/platform-gate, .github/ o tools/, o más de una app;
- nova: si cambia el prompt (el freno del presupuesto: ~/pipeline/merge-auto.py presupuesto_prompt_nova) o si
  ~/pipeline/state/ok-juan-prs.json no lo permite;
- lo que el nivel de riesgo no deja salir solo: usa ~/pipeline/risk-policy.yml y el mismo criterio que merge-auto.py
  (léelo: niveles y qué sale solo); auth, pagos y permisos con más cuidado;
- si la issue ya está cerrada, si main ya lo arregló, o si el PR ya no tiene sentido (en ese caso dilo; no lo cierres);
- PRs de la flota de Instabox que NO están en la lista de arriba: esos esperan la aprobación de Juan en Torre.
Si al llegar a un PR ya no está listo (draft, conflictos, CI rojo nuevo, commits nuevos de otra persona), sáltalo y dilo.

POR CADA PR (uno a la vez; anota el avance en AVANCE.md después de cada PR):
1. Pasada con AWS y Sentry (solo lectura): `aws` (CLI ya configurada, usuario jerry, us-east-1: logs de CloudWatch, ECS,
   RDS, Lambda, SQS, CloudTrail…) y Sentry (~/.hermes/secretos/LEEME.md). Confirma en producción el error o el
   comportamiento que arregla el PR (logs, eventos, métricas) y que el cambio ataca esa causa. Anota la evidencia corta.
2. Revisión independiente: relee tú el diff completo y la issue y busca regresiones. Además, al mergear,
   ~/pipeline/mergear-pr.sh corre el revisor de otra familia (Kiro GPT-5.6-sol, solo lectura) sobre el head exacto. Si encuentra un
   defecto real, arréglalo en la misma rama (con su prueba, CI verde) o deja el PR para Juan.
3. Video de la solución, como el QA con video del pipeline: ~/pipeline/qa/qa-record.sh <front> <guion.js> <salida> [email]
   levanta el front de la rama (worktree del monorepo, p. ej. apps/<app>/front/...) contra los backends locales de fcdev y
   lo graba con Playwright (demo.mp4). Lee el script y el QA_PROMPT de ~/.hermes/scripts/kiro-runner.py para el guion.
   Si el cambio no tiene pantalla, o el entorno local no deja grabar (sin backend, sin login), no inventes: di por qué no
   hay video y qué evidencia hay en su lugar (prueba, logs). Un video que muestra que NO funciona frena el merge.
   Copia cada demo.mp4 a esta carpeta del encargo con nombre <app>-pr<N>.mp4.
   Si el PR toca IA (Nova, super-agents, lo «con IA», dictado, embeddings), pruébalo también con el modelo real, no
   solo con mocks: cómo y con qué clave, en ~/.hermes/secretos/LEEME.md («Probar lo que tiene IA»).
4. Si todo da bien: actualiza la rama con main si hace falta (y espera el CI), mergea con squash
   SOLO con `~/pipeline/mergear-pr.sh <N>` (corre el revisor y mergea con --squash --match-head-commit; nunca
   `gh pr merge` directo; si sale 3, NO lo mergees: va a la lista de los que no se mergearon con el motivo que imprime), y despliega la app con su workflow de la raíz del monorepo
   (lee .github/workflows/<app>-deploy.yml: si se dispara solo con el push a main, espera esa corrida; si es manual,
   `gh workflow run`). Antes de lanzar un deploy, mira con `gh run list` que no haya otro de esa app en curso. Espera a que
   el deploy termine en verde. Una app a la vez: no despliegues dos PRs de la misma app en paralelo. Si el deploy falla, NO
   sigas con otro PR de esa app: deja el detalle para Juan.
5. Después del deploy, verifica en producción con `aws` (logs y errores del servicio de esa app en los 10-15 min siguientes)
   y Sentry que no hay errores nuevos y, si se puede, que el error original dejó de aparecer.
   El aviso a quien lo reportó (✅ en el grupo de WhatsApp) y la fila de Notion los hacen solos prod-mono y la bandeja con el
   evento de producción: no los mandes tú.

ENTREGA (a Juan por WhatsApp, como le llegaba el mensaje «Listo» de Discord): en ENTREGA.json, «texto» con un bloque por PR
mergeado: link del PR + UN párrafo de qué se arregló y cómo quedó (sin rutas de archivos) + qué se vio en AWS/Sentry; y al
final la lista corta de los que NO se mergearon con su motivo{extra}. En «archivos», los videos <app>-pr<N>.mp4 (si un video
pesa más de 60 MB, recórtalo o bájale la calidad con ffmpeg). Sin «prs» (ya están mergeados). Si no mergeaste ninguno, el
texto es corto: una línea por PR con su motivo.
"""


def texto_encargo(sel, para_juan):
    def linea(p):
        t = f"- #{p['n']} ({p['app']}) {p['titulo']} — https://github.com/{REPO}/pull/{p['n']}"
        t += f" [CI: {p['ci']}]" if p.get("ci") else ""
        f = p.get("flota")
        if f:
            car = ENTRADA_FLOTA / f["carpeta"]
            t += (f"\n  Viene de la flota de Instabox y Juan lo aprobó en Torre ({f.get('fecha')}). Informe de la máquina: "
                  f"{car}/informe.md; evidencia: {car}/medios/ (sirve de punto de partida, pero el video se graba igual sobre la "
                  "rama de hoy). La aprobación cubre el cambio, no la pasada: haz igual los pasos 1 a 5."
                  + (" Trae migración: NO se mergea (la corre Juan)." if f.get("migracion") else ""))
        return t
    lista = "\n".join(linea(p) for p in sel)
    extra = ""
    if para_juan:
        extra = (" (súmale estos, que el filtro de pasada-prs.py ya dejó fuera y no hay que revisar: "
                 + "; ".join(f"#{n} {m}" for n, m in para_juan[:15]) + ")")
    app = sel[0]["app"] if sel else "?"
    return PLANTILLA.format(fecha=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), lista=lista, extra=extra, app=app)


# ---------------------------------------------------------------- pasada

def listar_prs():
    return gh_json("pr", "list", "-R", REPO, "--state", "open", "--limit", "400", "--json",
                   "number,title,headRefName,headRefOid,author,isDraft,mergeable,labels,statusCheckRollup,body",
                   timeout=180) or []


def candidatos(reg, prs=None, solo=None):
    """(lista para el encargo, [(n, motivo)] nuevos que el filtro deja para Juan, cambios al registro). 27-nov: `solo`
    (un set de números) limita la pasada con agente a esos PRs: los demás los lleva el camino rápido."""
    prs = listar_prs() if prs is None else prs
    vistos = reg.setdefault("vistos", {})
    sel, para_juan, cambios = [], [], {}
    ahora = int(time.time())
    importados = importados_flota()
    for pr in sorted(prs or [], key=lambda x: x["number"]):
        n, oid = pr["number"], pr.get("headRefOid") or ""
        if solo is not None and n not in solo:
            continue
        rama = pr.get("headRefName") or ""
        imp = importados.get(n)
        if not rama.startswith(("agent/", "hermes/")) and not imp:
            continue
        if ((pr.get("author") or {}).get("login") or "") not in AUTORES:
            continue
        if pr.get("isDraft") or pr.get("mergeable") != "MERGEABLE":
            continue
        v = vistos.get(str(n)) or {}
        ci, det = estado_ci(pr.get("statusCheckRollup")) if v.get("oid") == oid and v.get("res") == "ci_rojo" else (None, "")
        if v.get("oid") == oid:
            if v.get("res") == "ci_rojo":
                if ci != "verde":   # 26-nov: con el mismo head, vuelve si el CI rojo se puso verde (re-run)
                    continue
            elif not (v.get("res") == "encargo" and v.get("reintentar_desde", 0) and ahora >= v["reintentar_desde"]):
                continue
        if con_entrega_de_flota(n) and not (imp and (imp["sha"] == oid or solo_commits_de_jerry(imp["sha"], oid))):
            cambios[str(n)] = {"oid": oid, "res": "flota", "at": ahora}
            continue
        if ci is None:
            ci, det = estado_ci(pr.get("statusCheckRollup"))
        if ci == "pendiente":
            continue   # se mira en la próxima vuelta, sin registrar
        if ci == "rojo":
            cambios[str(n)] = {"oid": oid, "res": "ci_rojo", "det": det, "at": ahora}
            continue
        try:
            archivos = archivos_pr(n)
        except Exception as ex:
            log(f"#{n}: no pude leer los archivos ({ex}); va en la próxima vuelta")
            continue
        m = motivo_nunca(archivos)
        if m:
            cambios[str(n)] = {"oid": oid, "res": "filtro", "det": m, "at": ahora}
            para_juan.append((n, m))
            continue
        sel.append({"n": n, "oid": oid, "app": app_de(pr, archivos), "titulo": re.sub(r"\s+", " ", pr.get("title") or "")[:140],
                    "ci": det, "flota": imp})
    return sel, para_juan, cambios


def marcar_reintentos(reg, pasadas):
    """Un encargo de pasada que terminó sin entregar: sus PRs vuelven a la pasada pasado REINTENTO_S."""
    est = {i: s for i, s in pasadas}
    for k, v in (reg.get("vistos") or {}).items():
        if v.get("res") != "encargo" or v.get("reintentar_desde"):
            continue
        s = est.get(v.get("encargo")) or {}
        if s and s.get("estado") not in VIVOS and s.get("entrega") != "entregado":
            espera = REINTENTO_CANCELADO_S if s.get("estado") == "cancelado" else REINTENTO_S
            v["reintentar_desde"] = int(time.time()) + espera


def lanzar(sel, para_juan):
    huella = hashlib.sha1(",".join(f"{p['n']}:{p['oid']}" for p in sel).encode()).hexdigest()[:10]
    clave = f"{CLAVE_PREFIJO}auto-{time.strftime('%m%d', time.gmtime())}-{huella}"
    titulo = "Pasada de PRs listos: " + ", ".join(f"#{p['n']}" for p in sel)
    f = STATE / "staging" / f"pasada-prs-{huella}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(texto_encargo(sel, para_juan))
    if SECO:
        log(f"lanzaría «{titulo}» (clave {clave}); texto en {f}")
        return None
    r = subprocess.run(["python3", str(PIPE / "encargo.py"), "nuevo", "--de-juan", "--titulo", titulo[:120], "--archivo", str(f),
                        "--para", f"wa:{juan_jid()}", "--clave", clave], capture_output=True, text=True, env=ENV, timeout=90)
    lineas = (r.stdout or "").strip().splitlines()
    if r.returncode or not lineas:
        log(f"no pude lanzar la pasada: {(r.stderr or r.stdout).strip()[-300:]}")
        return None
    return lineas[-1].strip()


# ---------------------------------------------------------------- 27-nov: camino rápido

RAPIDO_OFF = "merge-rapido-off"
REVISORES_MAX = 4              # revisiones independientes a la vez (revisar-pr.py: Kiro, por claude-tarea)
REVISOR_REINTENTO_S = 600      # una revisión que no se pudo hacer (sin cupo, error) se reintenta pasado este tiempo
REVISOR_AVISO_S = 3600         # si en 1 h no hubo veredicto, a Juan (una vez por PR y head)
RONDAS_MAX = 2                 # correcciones automáticas por PR (revisor, CI, conflicto); después queda para Juan
# 27-nov (Juan: «sí, hazlos»): antes 2; #1447 esperó 28 min un lugar detrás de PRs con número más bajo. Hasta 4 a la vez y la
# que más lleva esperando primero; de la 3.ª en adelante solo si quedan LUGAR_PEDIDOS lugares libres de encargo.py (MAX_TOTAL)
# para los pedidos nuevos del equipo: las correcciones nunca se comen esos lugares
CORRECCIONES_MAX = 4
CORRECCIONES_SIEMPRE = 2
ENCARGOS_TOTAL = 6             # = encargo.MAX_TOTAL (nadie, ni con prioridad, pasa de esto a la vez)
LUGAR_PEDIDOS = 2
CORRECCION_REINTENTO_S = 600
PUERTA_REINTENTO_S = 120       # la puerta que no pudo decidir (fetch, gatekeeper, prompt sin medir) se vuelve a mirar
DEPLOY_ARRANQUE_S = 300        # si la corrida del deploy no aparece en 5 min, se dispara una vez más
DEPLOY_TIMEOUT_S = 50 * 60
FALLAS_AVISO = 15              # vueltas rotas seguidas (~5 min con VIGILAR_S 20) antes de avisarle a Juan
VER = STATE / "veredictos"
CLON = HOME / "repos" / "Funnelchat"   # clon de los encargos: ahí se trae el head (refs/pr-rapido/<n>) para gatekeeper.py
MARCAS_FUERTES = {"no-automerge", "wip", "no-mergear"}   # como merge-auto: con estas etiquetas no sale solo
# 28-nov (Centinela, rollback automático): tras un rollback, main todavía trae el cambio que se sacó de producción, así que
# cualquier deploy de esa app desde main lo volvería a subir. ~/pipeline/centinela-rollback.py deja
# state/rollback-frenos/<app>.json y esa app no mergea por ningún camino salvo los PRs de «permitidos» (el arreglo o el
# revert); el mismo script lo levanta cuando el arreglo ya está en producción. Soltarla a mano: borrar el archivo.
FRENOS_ROLLBACK = "rollback-frenos"   # carpeta dentro de STATE
APROBACION_RE = re.compile(   # pedir el sí de alguien ANTES de mergear o desplegar (no «se entraba sin autorización»)
    r"(\b(despliega|desplieg|desplegar|mergea|mergear|merge|deploy)\w*\b[^.\n]{0,40}?|\ba producci[oó]n\s+)"
    r"\bsin (la |el )?(aprobaci[oó]n|autorizaci[oó]n|ok|visto bueno)\b|"
    r"\bnot to be (merged|deployed|released)\b|\b(do not|don'?t) (merge|deploy)\b|"
    r"\bwithout (the )?(written )?(ok|approval|sign-?off) of\b|"
    r"\b(requiere|necesita|espera|pendiente de) (la |el )?(aprobaci[oó]n|autorizaci[oó]n|ok|visto bueno) (escrit[oa] )?de\b|"
    r"\bno (mergear|desplegar)\b[^.\n]{0,30}\bhasta\b", re.I)
# app: (workflow de deploy, {prefijo de archivo: input(s) booleano(s) del workflow, o None si la app sale entera})
DEPLOYS = {
    "accounts": ("accounts-deploy.yml", {"apps/accounts/back/": "deploy_backend", "apps/accounts/front/auth/": "deploy_auth",
                                         "apps/accounts/front/account/": "deploy_account",
                                         # devices se arma desde front/dashboard («si cambia, desplegá las dos»)
                                         "apps/accounts/front/dashboard/": ("deploy_dashboard", "deploy_devices")}),
    "conversations": ("conversations-deploy.yml", {"apps/conversations/back/": "backend",
                                                   "apps/conversations/front/conversations/": "conversations",
                                                   "apps/conversations/front/chat/": "chat"}),
    "communities": ("communities-deploy.yml", {"apps/communities/back/": "backend", "apps/communities/front/": "frontend"}),
    "super-agents": ("super-agents-deploy.yml", {"apps/super-agents/back/python/": "backend",
                                                 "apps/super-agents/back/go/": "meta_api",
                                                 "apps/super-agents/front/panel/": "panel",
                                                 "apps/super-agents/front/manage/": "manage",
                                                 "apps/super-agents/front/meta/": "meta"}),
    "backoffice": ("backoffice-deploy.yml", {"apps/backoffice/": None}),
    "nova": ("nova-build-image.yml", {"apps/nova/": None}),
    # 27-nov: pay (#1446) y ads (#1473) pasaron al monorepo; los dos despliegan solos con el push a main que toca su app
    "pay": ("pay-deploy.yml", {"apps/pay/": None}),
    "ads": ("ads-deploy.yml", {"apps/ads/": None}),
}
DEPLOY_CON_PUSH = {"nova", "pay", "ads"}   # sus workflows corren solos con el push a main: no se disparan
JOB_PROD = {"nova": "deploy-ecs", "backoffice": "marcar", "pay": "Vercel (production)",   # el job que dice «producción»
            "ads": "EC2 (production)"}                                                       # (como prod-mono.es_produccion)
NO_SE_DESPLIEGA_RE = re.compile(r"(^|/)(docs?|openspec|\.claude|\.cursor|tests?|Tests|__tests__|e2e)/|(^|/)[^/]+\.md$")
PROMPT_NOVA = ("apps/nova/nova/backend/app/agent/system_prompt.py", "apps/nova/nova/backend/app/lib/hechos_del_producto.py",
               "apps/nova/nova/backend/app/agent/prompt/", "apps/nova/nova/backend/tests/test_prompt_por_dominio.py")
PROMPT_NOVA_PY = r"""
import importlib.util, json, os, sys
sp = importlib.util.spec_from_file_location("ma", os.path.expanduser("~/pipeline/merge-auto.py"))
m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
n, oid = sys.argv[1], sys.argv[2]
e = {}
mot = m.presupuesto_prompt_nova(e, {"headRefOid": oid}, n, wt=m.RO_MONO_NOVA)
print(json.dumps({"motivo": mot, "espera": bool(mot and mot.startswith(m.ESPERA)),
                  "ok": m.ok_prompt_nova(f"https://github.com/Funnelchat20/Funnelchat/pull/{n}"),
                  "medida": e.get("prompt_nova")}, ensure_ascii=False))
"""
VIVOS_ENC = ("en_cola", "corriendo", "entregando", "pausado")
# 28-nov: auditor (auditar-pr.py) y atacante (atacar-pr.py) en el camino rápido
AUDITOR_OFF, ATACANTE_OFF = "auditor-off", "atacante-off"
AUD = STATE / "auditor-pr"
ATQ = STATE / "atacante-pr"
AUDITOR_ANTES_S = 45           # el revisor y el atacante arrancan cuando el auditor terminó o pasado esto (leen sus avisos)
AUDITOR_ESPERA_S = 600         # sin veredicto del auditor en 10 min, el merge sigue sin él
ATACANTES_MAX = 2              # sesiones del atacante a la vez (la prueba de los hallazgos del revisor tiene un lugar más)
ATACANTE_ESPERA_S = 9 * 60     # el merge espera al atacante hasta 9 min desde que apareció el head (CI ~6 min + 3)
ATAQUE_RONDAS = 1              # el atacante frena (y cuesta una ronda) solo antes de la 1.ª corrección; después, lo que
                               # confirme va hacia adelante (si no, cada head nuevo es otro ataque y otra ronda)
PRUEBA_ESPERA_S = 8 * 60       # y a la prueba de los hallazgos del revisor hasta 8 min desde que llegó su «cambios»
POST_MAX_S = 3 * 3600          # un ataque que sigue después del merge se mira hasta 3 h
ADELANTE_GUARDA_S = 2 * 86400
SIN_ATAQUE_RE = re.compile(r"(^|/)(locales?|i18n|lang)/|\.d\.ts$|\.(css|scss|svg|json|ya?ml|md|snap)$")
CODIGO_ATAQUE_RE = re.compile(r"\.(php|py|[cm]?[jt]sx?|go|vue)$")
TEST_ATAQUE_RE = re.compile(r"(^|/)(tests?|__tests__|spec)/|Test\.php$|(^|/)test_[^/]*\.py$|_test\.(py|go)$|"
                            r"\.(test|spec)\.[cm]?[jt]sx?$")


# 29-nov (Juan, decisión 1: «Segundo revisor»): ver el docstring
SEGUNDO_OFF = "segundo-revisor-off"
SEG_LOG = "segundo-revisor.jsonl"   # dentro de STATE
SEG_RONDAS = 1                 # rondas de más que puede pedir el segundo revisor (la 3.ª corrección)
SEGUNDOS_MAX = 2               # segundos revisores a la vez (Claude Opus por claude-tarea)
SEG_INTENTOS = 3               # sin veredicto en 3 intentos (sin cupo, error), a Juan
SEG_RERUN_ESPERA_S = 180       # recién re-corrido el CI, un rojo viejo todavía no cuenta
SEG_TIPOS = ("revisor", "ci")  # correcciones agotadas que pasan por el segundo revisor (además de «aprobacion»)
NOMBRES = ("Juan Manuel", "Juan", "Cano", "Horacio", "Alejandro", "Sanz", "Alejo", "Francisco", "Ana", "Mayra", "Laura",
           "Angie", "Natalia", "Nati", "Nicolás", "Cristian", "Martín", "Yas", "Ignacio", "Alexa")
FUERA_DEL_PR_RE = re.compile(
    r"\.github\b|\bparche\b|\ba mano\b|\bby hand\b|fuera del (pr|diff)\b|\boutside (the )?(pr|diff)\b|\bmigraci|\bmigration|"
    r"variables? de entorno|\benv(ironment)? var", re.I)


def url_pr(n):
    return f"https://github.com/{REPO}/pull/{int(n)}"


def freno_rollback(app):
    """El freno que dejó un rollback automático en esa app (dict con «permitidos»), o None. Un archivo ilegible frena igual
    (sin permitidos): es un freno de seguridad, falla cerrado."""
    f = STATE / FRENOS_ROLLBACK / f"{app}.json"
    if not f.exists():
        return None
    d = leer(f)
    return d if isinstance(d, dict) and d.get("app") == app else {"app": app, "deploy": "?", "permitidos": []}


def permitidos_rollback(fr):
    out = set()
    for x in (fr or {}).get("permitidos") or []:
        try:
            out.add(int(x))
        except (TypeError, ValueError):
            pass
    return out


def ok_juan(n):
    """Juan aprobó ese PR en state/ok-juan-prs.json (su sí para lo que si no queda para él: nivel crítico o una
    aprobación que pide la issue). Nunca alcanza para migraciones ni para lo de NUNCA_RUTAS."""
    try:
        return bool(((leer(STATE / "ok-juan-prs.json", {}) or {}).get("prs") or {}).get(url_pr(n)))
    except Exception:
        return False


def componentes(app, archivos):
    """(workflow, [inputs]) del deploy de `app` para esos archivos, o None si alguno no tiene deploy conocido (va por la
    pasada con agente). Docs, tests y .md no cuentan; un PR solo de eso tampoco se despliega por acá."""
    if app not in DEPLOYS:
        return None
    wf, mapa = DEPLOYS[app]
    comps, alguno = set(), False
    for f in archivos:
        pref = next((p for p in mapa if f.startswith(p)), None)
        if pref is not None and not (NO_SE_DESPLIEGA_RE.search(f[len(pref):]) and mapa[pref] is None):
            alguno = True
            v = mapa[pref]
            comps.update((v,) if isinstance(v, str) else (v or ()))
            continue
        if pref is None and NO_SE_DESPLIEGA_RE.search(f):
            continue
        if pref is None:
            return None
    return (wf, sorted(comps)) if alguno else None


def pide_aprobacion(n, pr):
    """El trozo del cuerpo del PR o de sus issues que pide aprobación antes de mergear o desplegar, o None."""
    textos = [str(pr.get("body") or "")]
    try:
        v = gh_json("pr", "view", str(n), "-R", REPO, "--json", "closingIssuesReferences") or {}
        for i in (v.get("closingIssuesReferences") or [])[:5]:
            j = gh_json("issue", "view", str(i.get("number")), "-R", REPO, "--json", "body") or {}
            textos.append(str(j.get("body") or ""))
    except Exception:
        pass
    for t in textos:
        m = APROBACION_RE.search(t)
        if m:
            return re.sub(r"\s+", " ", t[max(0, m.start() - 60):m.end() + 60]).strip()[:200]
    return None


def nivel_riesgo(n, oid):
    """{"nivel", "reglas"} de gatekeeper.py (risk-policy.yml) sobre el head del PR, o {"espera": motivo}."""
    ref = f"refs/pr-rapido/{int(n)}"
    try:
        r = subprocess.run(["git", "-C", str(CLON), "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main",
                            f"+refs/pull/{int(n)}/head:{ref}"], capture_output=True, text=True, env=ENV, timeout=180)
        if r.returncode:
            return {"espera": f"git fetch del PR: {(r.stderr or r.stdout).strip()[-150:]}"}
        h = subprocess.run(["git", "-C", str(CLON), "rev-parse", ref], capture_output=True, text=True, env=ENV,
                           timeout=30).stdout.strip()
        if h != oid:
            return {"espera": "el head cambió mientras lo traía"}
        sal = STATE / "staging" / f"gk-rapido-{int(n)}.json"
        sal.parent.mkdir(parents=True, exist_ok=True)
        sal.unlink(missing_ok=True)
        r = subprocess.run(["python3", str(PIPE / "gatekeeper.py"), str(CLON), "origin/main", "--head", ref, "--salida",
                            str(sal)], capture_output=True, text=True, env=ENV, timeout=300)
        d = leer(sal)
        if not isinstance(d, dict) or not d.get("nivel"):
            return {"espera": f"gatekeeper.py no dio nivel (rc {r.returncode}: {(r.stderr or '').strip()[-120:]})"}
    except subprocess.TimeoutExpired:
        return {"espera": "gatekeeper o el fetch tardaron demasiado"}
    reglas = [x.get("regla") or x.get("nombre") if isinstance(x, dict) else str(x)
              for x in (d.get("reglas") or d.get("disparadas") or [])]
    return {"nivel": d.get("nivel"), "reglas": [str(x) for x in reglas if x][:6]}


def toca_prompt_nova(archivos):
    return any(f == p or (p.endswith("/") and f.startswith(p)) for f in archivos for p in PROMPT_NOVA)


def prompt_nova(n, oid):
    """La medida del prompt de Nova de merge-auto (presupuesto_prompt_nova): {"motivo", "espera", "ok", "medida"}."""
    try:
        r = subprocess.run(["python3", "-c", PROMPT_NOVA_PY, str(int(n)), oid], capture_output=True, text=True, env=ENV,
                           timeout=240)
        return json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception as ex:
        return {"motivo": f"no pude medir el prompt de Nova ({type(ex).__name__})", "espera": True}


def puerta(n, pr, oid):
    """Lo que se decide una vez por head, mientras corre el CI: {"app", "wf", "comp", "nivel"} y, si no sale solo,
    "juan" (motivo; "revisable": el sí de Juan en ok-juan-prs.json lo destraba); "lento" si va por la pasada con agente;
    "espera" si hay que volver a mirar (fetch, gatekeeper o el prompt de Nova que todavía no se pudo medir)."""
    try:
        archivos = archivos_pr(n)
    except Exception as ex:
        return {"espera": f"no pude leer los archivos ({str(ex)[:120]})"}
    app = app_de(pr, archivos)
    m = motivo_nunca(archivos)
    if m:
        return {"app": app, "juan": f"{m}: nunca sale solo"}
    dep = componentes(app, archivos)
    if dep is None:
        return {"app": app, "lento": f"{app}: sin deploy automático conocido para estos archivos"}
    p = {"app": app, "wf": dep[0], "comp": dep[1]}
    ok = ok_juan(n)
    if not ok:
        a = pide_aprobacion(n, pr)
        if a:
            return {**p, "juan": f"el PR o su issue piden aprobación antes de salir («{a}»)", "revisable": True}
    niv = nivel_riesgo(n, oid)
    if niv.get("espera"):
        return {**p, "espera": niv["espera"]}
    p["nivel"] = niv.get("nivel")
    if niv.get("nivel") == "critico" and not ok:
        return {**p, "juan": "nivel crítico de la política de riesgo (" + (", ".join(niv.get("reglas") or []) or "?")[:150]
                + ")", "revisable": True}
    if app == "nova" and toca_prompt_nova(archivos):
        pn = prompt_nova(n, oid)
        if pn.get("espera"):
            return {**p, "espera": pn.get("motivo") or "prompt de Nova sin medir"}
        if pn.get("motivo") and not pn.get("ok"):
            return {**p, "juan": f"prompt de Nova: {pn['motivo']}"}
        p["prompt_nova"] = pn.get("medida")
    p["no_atacar"] = motivo_no_atacar(archivos)
    return p


def motivo_no_atacar(archivos):
    """28-nov: el atacante no gasta cupo en PRs sin código que se despliega (solo docs, tests, textos o estilos)."""
    if any(CODIGO_ATAQUE_RE.search(f) and not NO_SE_DESPLIEGA_RE.search(f) and not TEST_ATAQUE_RE.search(f)
           and not SIN_ATAQUE_RE.search(f) for f in archivos):
        return None
    return "sin código que se despliega para atacar"


def veredicto(n, oid):
    d = leer(VER / f"pr-{int(n)}-{oid[:12]}.json")
    return d if isinstance(d, dict) and d.get("veredicto") in ("aprobado", "cambios", "bloqueo") else None


def _vivo(pid):
    """30-nov: un hijo que ya terminó y nadie recogió (zombi, <defunct>) cuenta como muerto y se recoge acá. Antes
    os.kill(pid, 0) lo daba por vivo: tras el re-exec (que pierde la lista de hijos de subprocess), 4 revisores zombis
    llenaron REVISORES_MAX y ningún PR tuvo revisor en ~16 h."""
    try:
        pid = int(pid)
    except (ValueError, TypeError):
        return False
    if pid <= 0:
        return False
    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False   # era hijo nuestro y ya terminó: recogido
    except ChildProcessError:
        pass               # no es hijo de este proceso (p. ej. de una vuelta anterior al reinicio)
    except OSError:
        pass
    try:
        with open(f"/proc/{pid}/stat") as f:
            estado = f.read().rsplit(")", 1)[-1].split()[0]
    except (OSError, IndexError):
        return False
    return estado not in ("Z", "X")


def lanzar_revisor(n):
    """revisar-pr.py <n> en segundo plano (deja state/veredictos/pr-<n>-<sha12>.json). Devuelve el pid."""
    VER.mkdir(parents=True, exist_ok=True)
    with (VER / f"ultimo-{int(n)}.txt").open("w") as out:
        p = subprocess.Popen(["python3", str(PIPE / "revisar-pr.py"), str(int(n))], stdout=out, stderr=subprocess.STDOUT,
                             env=ENV, cwd=str(HOME), start_new_session=True)
    return p.pid


def auditor_activo():
    return not (STATE / AUDITOR_OFF).exists() and (PIPE / "auditar-pr.py").exists()


def atacante_activo():
    return not (STATE / ATACANTE_OFF).exists() and (PIPE / "atacar-pr.py").exists()


def veredicto_auditor(n, oid):
    d = leer(AUD / f"pr-{int(n)}-{str(oid)[:12]}.json")
    return d if isinstance(d, dict) and d.get("veredicto") in ("ok", "bloquea") else None


def veredicto_atacante(n, oid, revisor=False):
    d = leer(ATQ / f"pr-{int(n)}-{str(oid)[:12]}{'-revisor' if revisor else ''}.json")
    return d if isinstance(d, dict) and d.get("estado") in ("hecho", "omitido", "error") else None


def lanzar_fondo(script, args, salida):
    salida.parent.mkdir(parents=True, exist_ok=True)
    with salida.open("w") as out:
        p = subprocess.Popen(["python3", str(PIPE / script), *args], stdout=out, stderr=subprocess.STDOUT, env=ENV,
                             cwd=str(HOME), start_new_session=True)
    return p.pid


def lanzar_auditor(n, oid):
    return lanzar_fondo("auditar-pr.py", [str(int(n)), "--sha", oid], AUD / f"ultimo-{int(n)}.txt")


def lanzar_atacante(n, oid, revisor=False):
    return lanzar_fondo("atacar-pr.py", [str(int(n)), "--sha", oid] + (["--revisor"] if revisor else []),
                        ATQ / f"ultimo-{int(n)}{'-revisor' if revisor else ''}.txt")


def trabajo(e, clave, listo, lanzar, hay_lugar, ahora, intentos_max=1, reintento_s=60):
    """28-nov: un trabajo de fondo atado al head (auditor «aud», atacante «atq», prueba del revisor «prb»): lo lanza si no
    hay veredicto ni proceso vivo y quedan intentos. 'listo' | 'corriendo' | 'por_lanzar' | 'agotado'."""
    t = e.get(clave) or {}
    if listo:
        return "listo"
    if t.get("pid") and _vivo(t["pid"]):
        return "corriendo"
    if t.get("pid") and not t.get("fin"):
        t["fin"] = ahora
        e[clave] = t
        log(f"{clave} de {e.get('oid', '')[:12]}: terminó sin veredicto (intento {t.get('intentos')})")
    if int(t.get("intentos") or 0) >= intentos_max:
        return "agotado"
    if t.get("fin") and ahora - int(t["fin"]) < reintento_s:
        return "por_lanzar"
    if not hay_lugar or SECO:
        return "por_lanzar"
    e[clave] = {"pid": lanzar(), "at": t.get("at") or ahora, "lanzado": ahora, "intentos": int(t.get("intentos") or 0) + 1}
    return "corriendo"


def se_espera(e, clave, limite, ahora):
    """¿Vale la pena esperar a ese trabajo? (corriendo o todavía por lanzar, y antes del límite)."""
    if ahora >= limite:
        return False
    t = e.get(clave) or {}
    if t.get("pid") and _vivo(t["pid"]):
        return True
    return not t.get("pid")


def _lista(xs, fmt, maximo=10):
    return "\n".join(fmt(x)[:700] for x in (xs or [])[:maximo] if isinstance(x, dict))


def contexto_auditor_atacante(n, oid):
    """28-nov: (detalle, qué hacer) con lo del auditor y el atacante para ese head; va en toda corrección."""
    det, que = [], []
    aud = veredicto_auditor(n, oid)
    if aud and aud.get("bloqueantes"):
        det.append("El AUDITOR determinista (auditar-pr.py, sin LLM) encontró cosas que no se discuten:\n"
                   + _lista(aud["bloqueantes"], lambda x: f"- {x.get('archivo')}: {x.get('motivo')}"))
        que.append("Resuelve cada bloqueante del auditor: restaura el test o el caso de prueba quitado, saca el skip/only/todo, "
                   "no edites una migración que ya existe (agrega una nueva) y vuelve a la versión anterior de una dependencia "
                   "que bajó. Si la issue pide de verdad quitar esa prueba, explícalo en un comentario del PR con la cita y no "
                   "hagas push.")
    if aud and aud.get("avisos"):
        det.append("Avisos del auditor (verifícalos con el código; arregla lo que sea real):\n"
                   + _lista(aud["avisos"], lambda x: f"- {x.get('archivo')}: {x.get('motivo')}", 8))
    atq = veredicto_atacante(n, oid)
    if atq and atq.get("confirmados"):
        det.append("El ATACANTE (atacar-pr.py, otro modelo) demostró estas fallas con un test que FALLA en este head:\n"
                   + _lista(atq["confirmados"], lambda h: (
                       f"- [{h.get('gravedad', '?')}/{h.get('categoria', '?')}] {h.get('archivo')}:{h.get('linea')} — "
                       f"{h.get('que')}\n  Arreglo sugerido: {h.get('arreglo')}\n  Test: {h.get('test_guardado')} (va en "
                       f"{h.get('test_ruta')})\n  Falla así: {' '.join(str(h.get('salida') or '').split()[-40:])}"), 6))
        que.append("Copia cada test del atacante a su ruta en la rama, comprueba que falla, arregla el código para que pase y "
                   "déjalo incluido en el PR. Si un test pide algo que no es correcto, corrígelo y explica por qué en un "
                   "comentario del PR.")
    if atq and atq.get("no_confirmados"):
        det.append("Fallas menores (demostradas, gravedad baja) y sospechas sin confirmar del atacante (no frenan; arréglalas "
                   "si tocas ese código):\n"
                   + _lista(atq["no_confirmados"], lambda h: f"- {h.get('archivo')}: {h.get('titulo') or h.get('que')}"
                            + (f" (menor, test {h.get('test_guardado')})" if h.get("menor") else ""), 5))
    return "\n".join(det), " ".join(que)


def hallazgos_probados(ver, prb):
    """El texto de los hallazgos del revisor separando lo que la prueba demostró de lo que no (28-nov)."""
    hs = [h for h in (prb or {}).get("hallazgos") or [] if isinstance(h, dict)]
    if not hs:
        return _hallazgos(ver)
    reales = [h for h in hs if h.get("estado") in ("confirmado", "real", "sin_respuesta")
              or (h.get("gravedad") == "alta" and h.get("seguridad") and h.get("estado") != "refutado")]
    otros = [h for h in hs if h not in reales]
    t = "Demostrados (arréglalos, cada uno con su prueba):\n" + (_lista(reales, lambda h: (
        f"- [{h.get('gravedad')}] {h.get('archivo')}: {h.get('que')} → {h.get('arreglo')} ({h.get('estado')}"
        + (f"; test {h.get('test_guardado')}, va en {h.get('test_ruta')}" if h.get("estado") == "confirmado" else "")
        + (f"; evidencia: {h.get('evidencia')}" if h.get("evidencia") else "") + ")"), 12) or "- (ninguno)")
    if otros:
        t += ("\nNo demostrados (la prueba no los pudo ver en el código ni con un test; no hace falta cambiarlos):\n"
              + _lista(otros, lambda h: f"- {h.get('archivo')}: {h.get('que')} ({h.get('estado')}: {h.get('evidencia')})", 8))
    return t


# ---------------------------------------------------------------- 29-nov: el segundo revisor

def segundo_activo():
    return not (STATE / SEGUNDO_OFF).exists() and (PIPE / "revisar-pr.py").exists()


def seg_log(n, oid, evento, **extra):
    try:
        with (STATE / SEG_LOG).open("a") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pr": int(n), "sha": str(oid)[:12],
                                "evento": evento, **extra}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _nombres():
    """Los nombres que, si aparecen en lo que pide aprobación, la dejan para Juan: los fijos y los de personas.json."""
    ns = set(NOMBRES)
    try:
        for v in (leer(STATE / "personas.json", {}) or {}).values():
            nombre = str((v or {}).get("nombre") or "") if isinstance(v, dict) else ""
            if nombre:
                ns.add(nombre)
                ns.add(nombre.split()[0])
    except Exception:
        pass
    return sorted((x for x in ns if len(x) >= 3), key=len, reverse=True)


def nombra_o_fuera(texto):
    """Lo que hace que una aprobación pedida siga siendo de Juan: nombra a alguien o pide un paso fuera del PR. None si no."""
    t = str(texto or "")
    for nombre in _nombres():
        if re.search(rf"(?<!\w){re.escape(nombre)}(?!\w)", t, re.I if nombre[0].islower() else 0):
            return f"nombra a {nombre}"
    m = FUERA_DEL_PR_RE.search(t)
    if m:
        return f"pide un paso fuera del PR («{m.group(0)}»)"
    return None


def puede_segundo(e):
    """¿Este PR puede ir al segundo revisor en vez de a Juan? No en lo crítico (aunque Juan lo haya aprobado), no si ya
    pasó por él en este head y no después de la ronda que pide el segundo revisor."""
    return (segundo_activo() and (e.get("puerta") or {}).get("nivel") != "critico" and not e.get("seg")
            and int(e.get("rondas") or 0) <= RONDAS_MAX + SEG_RONDAS)


def pedir_segundo(e, n, motivo, tipo, ahora):
    """El PR espera al segundo revisor (lo lanza la vuelta, con su tope). tipo: aprobacion | revisor | ci."""
    e["fase"] = "segundo"
    e["seg"] = {"motivo": str(motivo)[:400], "tipo": tipo, "at": ahora}
    e.pop("segj", None)
    log(f"#{n}: al segundo revisor en vez de a Juan ({str(motivo)[:140]})")
    seg_log(n, e.get("oid") or "", "pedido", tipo=tipo, motivo=str(motivo)[:300], rondas=int(e.get("rondas") or 0))


def veredicto_segundo(n, oid):
    d = leer(VER / f"segundo-pr-{int(n)}-{str(oid)[:12]}.json")
    return d if isinstance(d, dict) and d.get("veredicto") in ("aprobado", "cambios", "bloqueo") else None


def lanzar_segundo(n, motivo):
    """revisar-pr.py <n> --segundo en segundo plano (deja state/veredictos/segundo-pr-<n>-<sha12>.json). El pid."""
    return lanzar_fondo("revisar-pr.py", [str(int(n)), "--segundo", "--motivo", str(motivo)[:600]],
                        VER / f"ultimo-segundo-{int(n)}.txt")


def rerun_fallidos(pr):
    """gh run rerun --failed de las corridas con checks en rojo del PR. Devuelve cuántas."""
    ids = set()
    for c in pr.get("statusCheckRollup") or []:
        if str(c.get("conclusion") or "").upper() in ("FAILURE", "TIMED_OUT", "STARTUP_FAILURE"):
            m = re.search(r"/actions/runs/(\d+)", str(c.get("detailsUrl") or ""))
            if m:
                ids.add(m.group(1))
    for rid in sorted(ids):
        try:
            gh("run", "rerun", rid, "--failed", "-R", REPO, timeout=60)
        except Exception as ex:
            log(f"#{pr.get('number')}: no pude re-correr {rid} ({str(ex)[:120]})")
    return len(ids)


def tipo_de_porque(porque):
    p = str(porque or "")
    if "el CI está en rojo" in p:
        return "ci"
    if "el revisor independiente dio «cambios»" in p:
        return "revisor"
    return None


def tipo_de_motivo(motivo):
    """El caso del segundo revisor de un motivo con el que un PR ya le quedó a Juan (para encolar_segundo), o None."""
    m = str(motivo or "")
    if m.startswith("el revisor dice que pide aprobación"):
        return "aprobacion"
    if "terminó sin cambiar el PR; seguía:" in m:
        return tipo_de_porque(m.split("seguía:", 1)[1])
    if "correcciones automáticas" in m:
        return tipo_de_porque(m)
    return None


def encolar_segundo(nums):
    """29-nov: los PRs que ya le quedaron a Juan (fase para_juan del camino rápido) por uno de los tres casos vuelven al
    segundo revisor. Lo crítico, lo que nombra a alguien o pide un paso fuera del PR, y los demás motivos, siguen con Juan.
    -> {n: resultado}."""
    res = {}
    lf = (STATE / ".pasada-prs.lock").open("a")
    try:
        fin = time.time() + 120
        while True:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() > fin:
                    raise RuntimeError("otra pasada-prs.py tiene el candado hace más de 2 min")
                time.sleep(1)
        reg = leer(REG, {}) or {}
        P = reg.setdefault("rapido", {}).setdefault("prs", {})
        ahora = int(time.time())
        for n in nums:
            e = P.get(str(int(n)))
            if not e or e.get("fase") != "para_juan":
                res[int(n)] = "no está para Juan en el camino rápido"
                continue
            if (e.get("puerta") or {}).get("nivel") == "critico":
                res[int(n)] = "crítico por la política: sigue con Juan"
                continue
            tipo = tipo_de_motivo(e.get("motivo"))
            if not tipo:
                res[int(n)] = f"su motivo no es de los del segundo revisor: sigue con Juan ({str(e.get('motivo'))[:80]})"
                continue
            fuera = nombra_o_fuera(e.get("motivo")) if tipo == "aprobacion" else None
            if fuera:
                res[int(n)] = f"sigue con Juan: {fuera}"
                continue
            if not segundo_activo():
                res[int(n)] = "segundo revisor apagado"
                continue
            e.pop("seg", None)
            if not puede_segundo(e):
                res[int(n)] = "ya usó sus rondas: sigue con Juan"
                continue
            pedir_segundo(e, n, e.get("motivo") or "", tipo, ahora)
            e["avisado"] = False
            e.pop("revisable", None)
            res[int(n)] = "al segundo revisor"
        if not SECO:
            guardar_reg(reg)
    finally:
        lf.close()
    return res


def mergear(n):
    """(rc, salida) de mergear-pr.sh <n>: 0 mergeado, 3 frenado (crítico o el revisor no aprobó ese head), otro: error."""
    try:
        r = subprocess.run([str(PIPE / "mergear-pr.sh"), str(int(n))], capture_output=True, text=True, env=ENV, timeout=900)
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()[-400:]
    except subprocess.TimeoutExpired:
        return 2, "mergear-pr.sh tardó más de 15 min"


def deploy_en_curso(wf):
    runs = gh_json("run", "list", "-R", REPO, "--workflow", wf, "--limit", "10", "--json", "status,databaseId") or []
    return [r.get("databaseId") for r in runs if str(r.get("status") or "").lower() not in ("completed", "")]


def disparar(app, wf, comps):
    """gh workflow run de ese deploy a producción desde main con esos componentes."""
    a = ["workflow", "run", wf, "-R", REPO, "--ref", "main", "-f", "environment=production"]
    for c in comps:
        a += ["-f", f"{c}=true"]
    gh(*a, timeout=60)


def es_produccion(app, run_id):
    try:
        jobs = (gh_json("run", "view", str(run_id), "-R", REPO, "--json", "jobs") or {}).get("jobs") or []
    except Exception:
        return False
    pref = JOB_PROD.get(app, "marcar-produccion")
    return any(str(j.get("name") or "").startswith(pref) and j.get("conclusion") == "success" for j in jobs)


def incluye(sha, run_sha):
    """¿El commit del deploy ya trae el merge? (compare: ahead o identical)."""
    if not sha or not run_sha:
        return False
    if sha == run_sha:
        return True
    try:
        c = gh_json("api", f"repos/{REPO}/compare/{sha}...{run_sha}", "--jq", "{status: .status}") or {}
    except Exception:
        return False
    return c.get("status") in ("ahead", "identical")


def _ts(iso):
    try:
        return time.mktime(time.strptime(str(iso)[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except Exception:
        return 0


def correr_prod_mono():
    """prod-mono.py ya mismo (no esperar su timer de 10 min): anota la producción de las promesas y la bandeja manda el ✅."""
    subprocess.Popen(["python3", str(PIPE / "prod-mono.py")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=ENV,
                     cwd=str(HOME), start_new_session=True)


def avisar_juan_fondo(texto):
    """A Juan por WhatsApp (encargo.avisar_juan respeta la espera entre envíos), sin frenar la vuelta."""
    py = ("import sys; sys.path.insert(0, sys.argv[1]); import encargo; encargo.avisar_juan(sys.argv[2])")
    subprocess.Popen(["python3", "-c", py, str(PIPE), texto[:3500]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=ENV, cwd=str(HOME), start_new_session=True)


def etiquetar_espera_juan(n):
    try:
        gh("pr", "edit", str(int(n)), "-R", REPO, "--add-label", "espera-juan", timeout=60)
    except Exception:
        pass


def estado_encargo(eid):
    return (leer(BASE / str(eid) / "estado.json", {}) or {}).get("estado") if eid else None


def encargos_activos():
    """Encargos en cola o corriendo (cualquiera: pedidos, pasadas, correcciones), para no comerse los lugares de los pedidos."""
    n = 0
    for f in BASE.glob("*/estado.json"):
        s = leer(f, {}) or {}
        if s.get("estado") in ("en_cola", "corriendo") and not (s.get("taller") or s.get("solo_taller")):   # 30-nov: lo de
            n += 1   # un taller (o que espera uno: --solo-taller) no ocupa lugar de hermes
    return n


def pedir_correccion(cola, e, n, pr, app, tipo, det, ver, ahora):
    """Anota el PR en la cola de correcciones de esta vuelta; se lanzan al final, la que más lleva esperando primero."""
    e.setdefault("pide_corr_at", ahora)
    cola.append((e, n, pr, app, tipo, det, ver))


def nuevo_encargo(titulo, texto, clave, extra):
    f = STATE / "staging" / f"{clave}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(texto)
    r = subprocess.run(["python3", str(PIPE / "encargo.py"), "nuevo", "--titulo", titulo[:120], "--archivo", str(f),
                        "--clave", clave, *extra], capture_output=True, text=True, env=ENV, timeout=90)
    lineas = (r.stdout or "").strip().splitlines()
    if r.returncode or not lineas:
        log(f"no pude lanzar «{titulo[:60]}»: {(r.stderr or r.stdout).strip()[-300:]}")
        return None
    return lineas[-1].strip()


PLANTILLA_CORRECCION = """Corrección automática del PR #{n} de Jerry ({fecha}). No salió a producción porque {porque}.

PR: https://github.com/{repo}/pull/{n} — {titulo}
Rama: {rama} (app {app}). Head con el problema: {oid}. Ronda {ronda} de {rondas_max}.
{detalle}

Qué hacer:
1. Trabaja en ESA rama: `git -C ~/repos/Funnelchat fetch origin {rama}` y
   `git -C ~/repos/Funnelchat worktree add ~/repos/Funnelchat-wt/{app}/corr-{n}-{ronda} origin/{rama}`, después
   `git -C <ese worktree> switch -C {rama} origin/{rama}`. Si ya hay un worktree de esa rama, úsalo. No abras otro PR.
2. {que_hacer}
3. Con el arreglo y las pruebas del cambio (la batería grande la corre el CI), commit y push a la misma rama. El servicio de
   merge vuelve a pasar el revisor y el CI y, si dan verde, lo mergea y lo despliega solo: no mergees, no despliegues y no
   te quedes esperando el CI.
4. Si algo del revisor no es un problema real (lo comprobaste en el código), no lo cambies: explícalo con la evidencia en un
   comentario del PR (`gh pr comment {n} -R {repo} --body-file <archivo>`). Si al final no hay nada que cambiar, no hagas
   push: el PR queda para Juan.
Anota el avance en AVANCE.md. ENTREGA.json: {{"texto": "<una línea: qué corregiste o por qué no>", "archivos": []}}.
"""

PLANTILLA_VERIFICACION = """Verificación en producción de lo que acaba de salir ({fecha}). Lo mergeó y lo desplegó solo el servicio de merge
de Jerry (camino rápido de ~/pipeline/pasada-prs.py): el CI y el revisor independiente dieron verde y el deploy de {app}
terminó en verde ({deploy}). El aviso «✅ … ya está en producción» a quien lo reportó ya salió: NO lo mandes tú.

PRs (Funnelchat20/Funnelchat, app {app}):
{lista}

NO mergees, no despliegues, no reviertas y no escribas en producción: esto es verificar y dejar evidencia.

1. Producción (solo lectura), en los 10-15 min después del deploy: `aws` (CloudWatch, ECS, Lambda, SQS; usuario jerry,
   us-east-1) y Sentry (~/.hermes/secretos/LEEME.md). ¿Hay errores nuevos en el servicio de {app}? ¿El error original dejó
   de aparecer? Anota la evidencia corta en AVANCE.md. Con 10-15 min de datos basta: no esperes de más.
2. Video de la solución, solo si el PR cambia algo que se ve. Grábalo EN PRODUCCIÓN con la cuenta de QA de FunnelChat
   (la dio Juan el 27-nov): `~/pipeline/qa/qa-prod.sh <guion.js> <salida> [url]` entra solo, sin mostrar el login ni la
   clave (no las busques ni las leas), y graba el guion con Playwright. El guion, como el QA_PROMPT de
   ~/.hermes/scripts/kiro-runner.py (cuerpo de una función async con page, base, paso(nombre, fn), ver(texto)). La cuenta
   está en inglés; la url por defecto es https://dashboard.funnelchat.app/ (si el cambio es de otra app, pasa su url de
   producción). En esa cuenta, solo pruebas que se quedan dentro de ella: nada que llegue a otras personas (mensajes,
   campañas, envíos masivos, tareas de Nova hacia contactos), nada de plan, pagos o facturación, no conectar ni
   desconectar números, no cambiar la clave, el perfil ni los miembros; lo que crees, nómbralo
   «QA Jerry <id del encargo, $JERRY_ENCARGO> …» y al final borra solo eso (la misma cuenta la usan a la vez
   hermes y los talleres). resultado.json anota cada escritura («escrituras») y los pagos cortados: si hay algo que no esperabas, dilo en la
   entrega. Si en esa cuenta no se puede mostrar el cambio (necesita datos que no tiene o un envío real), usa
   ~/pipeline/qa/qa-record.sh <front> <guion.js> <salida> sobre un worktree de origin/main contra los backends locales de
   fcdev con usuarios de prueba, o di por qué no hay video. Nunca entres con cuentas de clientes. Un .mp4 de 60 s y 16 MB
   como mucho, en esta carpeta. Si el cambio no tiene pantalla o no se puede grabar, no lo inventes. Si el PR toca IA
   (Nova, super-agents), pruébalo también con el modelo real (cómo, en ~/.hermes/secretos/LEEME.md).
3. Si producción muestra que el cambio rompió algo (errores nuevos que vienen de este PR), ponlo en «para_juan» con los links
   y el arreglo o el revert que propones: no lo hagas tú.

ENTREGA.json: «texto» a Juan, por cada PR: el link + UN párrafo de qué cambió y cómo quedó en producción (sin rutas de
archivos) + qué se vio en AWS y Sentry. En «archivos», los videos. Para que el video le llegue también a quien lo reportó,
citando su ✅, agrega "evidencia_prod": [{{"pr": "<url del PR>", "evidencia": [{{"archivo": "<ruta absoluta del .mp4 o la
imagen, en esta carpeta>", "tipo": "video|captura", "que_muestra": "<una frase>"}}]}}] (solo PRs con video o captura). Sin «prs».
"""


PLANTILLA_ADELANTE = """Corrección hacia adelante ({fecha}). El PR #{n} de Jerry ({titulo}) ya salió a producción: el servicio de
merge lo mergeó sin esperar más al atacante, y el ATACANTE (atacar-pr.py, otro modelo) demostró después, con un test que FALLA
en el head que se mergeó ({oid}), esta(s) falla(s):

{fallas}

Qué hacer (app {app}):
1. Worktree nuevo desde main: `git -C ~/repos/Funnelchat fetch origin main` y
   `git -C ~/repos/Funnelchat worktree add -b hermes/{app}-atacante-{n} ~/repos/Funnelchat-wt/{app}/atacante-{n} origin/main`.
2. Copia cada test del atacante a su ruta en el repo (el archivo está en «Test»), comprueba que falla en main, arregla el código
   para que pase y deja el test en el PR. Si después de leer el código un test pide algo incorrecto, no lo fuerces: corrígelo y
   explica por qué en el PR. Si main ya lo arregló, no abras PR: dilo en la entrega.
3. Commit y push de esa rama, y abre el PR contra main con `gh pr create -R {repo}` (título «fix: … (sigue a #{n})»; cuerpo:
   la falla, el test y «Sigue a #{n}»; etiqueta app:{app}). El servicio de merge lo revisa, lo mergea y lo despliega solo: no
   mergees, no despliegues y no esperes el CI.
Anota el avance en AVANCE.md. ENTREGA.json: {{"texto": "<una línea: qué arreglaste y el link del PR, o por qué no hizo falta>", "archivos": []}}.
"""


def lanzar_adelante(n, p, atq):
    fallas = _lista(atq.get("confirmados"), lambda h: (
        f"- [{h.get('gravedad', '?')}/{h.get('categoria', '?')}] {h.get('archivo')}:{h.get('linea')} — {h.get('que')}\n"
        f"  Arreglo sugerido: {h.get('arreglo')}\n  Test: {h.get('test_guardado')} (va en {h.get('test_ruta')})"), 6)
    texto = PLANTILLA_ADELANTE.format(fecha=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), n=n, titulo=p.get("titulo", ""),
                                      oid=p["oid"], fallas=fallas, app=p.get("app", "?"), repo=REPO)
    return nuevo_encargo(f"Arreglar lo que el atacante encontró en #{n} (ya en producción)", texto,
                         f"adelante-pr-{n}-{p['oid'][:12]}", ["--de-juan", "--prioridad", "--sin-entrega", "--app", p.get("app", "?")])


def seguir_ataques_post(R, ahora, corriendo, atacando):
    """28-nov: los PRs que salieron sin esperar al atacante. Si confirma algo, corrección hacia adelante; si no, se olvidan."""
    post = R.setdefault("post", {})
    for k, p in list(post.items()):
        v = veredicto_atacante(k, p.get("oid") or "")
        t = p.get("atq") or {}
        if v is None:
            if ahora - int(p.get("at") or ahora) > POST_MAX_S:
                log(f"#{k}: el ataque de después del merge no terminó en {POST_MAX_S // 3600} h; lo dejo")
                post.pop(k, None)
            elif t.get("pid") and _vivo(t["pid"]):
                continue
            elif t.get("pid") or not atacante_activo():
                log(f"#{k}: el ataque de después del merge terminó sin veredicto (state/atacante-pr/ultimo-{k}.txt)")
                post.pop(k, None)
            elif len(atacando) < ATACANTES_MAX and not SECO:
                p["atq"] = {"pid": lanzar_atacante(k, p["oid"]), "at": ahora, "lanzado": ahora, "intentos": 1}
                atacando.append(k)
            continue
        if not v.get("confirmados"):
            post.pop(k, None)
            continue
        if ahora < int(p.get("no_antes") or 0):
            continue
        if corriendo[0] >= CORRECCIONES_MAX or (corriendo[0] >= CORRECCIONES_SIEMPRE
                                                 and encargos_activos() > ENCARGOS_TOTAL - LUGAR_PEDIDOS - 1):
            continue
        if SECO:
            log(f"#{k}: lanzaría la corrección hacia adelante ({len(v['confirmados'])} falla(s) del atacante)")
            continue
        eid = lanzar_adelante(int(k), p, v)
        if not eid:
            p["no_antes"] = ahora + CORRECCION_REINTENTO_S
            continue
        corriendo[0] += 1
        post.pop(k, None)
        R.setdefault("adelante", {})[k] = {"encargo": eid, "at": ahora, "oid": p.get("oid")}
        log(f"#{k}: el atacante confirmó {len(v['confirmados'])} falla(s) después del merge → corrección hacia adelante {eid}")
    for k, a in list((R.get("adelante") or {}).items()):
        if ahora - int(a.get("at") or 0) > ADELANTE_GUARDA_S:
            R["adelante"].pop(k, None)


def lanzar_correccion(n, pr, app, e, porque, detalle, que_hacer):
    texto = PLANTILLA_CORRECCION.format(
        n=n, fecha=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), porque=porque, repo=REPO,
        titulo=re.sub(r"\s+", " ", pr.get("title") or "")[:140], rama=pr.get("headRefName") or "?", app=app, oid=e["oid"],
        ronda=int(e.get("rondas") or 0) + 1, detalle=detalle, que_hacer=que_hacer,
        rondas_max=RONDAS_MAX + (SEG_RONDAS if int(e.get("rondas") or 0) >= RONDAS_MAX else 0))   # 29-nov: la del 2.º revisor
    # --de-juan: es la regla de Juan del 27-nov («el PR vuelve solo a Jerry»); así tiene prioridad de verdad (prioridad_de
    # baja --prioridad a normal para quien no es Juan) y sin entrega: el resultado es el push a la rama
    return nuevo_encargo(f"Corregir el PR #{n} ({porque[:60]})", texto, f"correccion-pr-{n}-{e['oid'][:12]}",
                         ["--de-juan", "--prioridad", "--sin-entrega", "--app", app])


def _qa_postdeploy():
    """28-nov (QA después del deploy): ~/pipeline/qa-postdeploy.py, cargado en cada uso (un cambio suyo vale sin reiniciar)."""
    import importlib.util
    sp = importlib.util.spec_from_file_location("qa_postdeploy", PIPE / "qa-postdeploy.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def lanzar_verificacion(app, dep, run_url):
    texto = None
    try:   # 28-nov: la plantilla de QA (probar con la cuenta de QA, api() en el back, «qa_prod» por PR) es la de qa-postdeploy.py,
        # la misma de lo que sale por otros caminos; si no está o falla, la de siempre
        texto = _qa_postdeploy().texto_verificacion(
            [{"n": p["n"], "titulo": p.get("titulo", ""), "autor": "jerry-funnelchat", "de_jerry": True, "apps": app}
             for p in dep.get("prs") or []], f"el deploy de {app} terminó en verde ({run_url or '?'})", "rapido")
    except Exception as ex:
        log(f"qa-postdeploy.py no dio la plantilla ({type(ex).__name__}: {str(ex)[:120]}); uso la de siempre")
    if not texto:
        lista = "\n".join(f"- #{p['n']} {p.get('titulo', '')} — {url_pr(p['n'])}" for p in dep.get("prs") or [])
        texto = PLANTILLA_VERIFICACION.format(fecha=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), app=app,
                                              deploy=run_url or "?", lista=lista)
    nums = ", ".join(f"#{p['n']}" for p in dep.get("prs") or [])
    return nuevo_encargo(f"En producción ({app}): {nums}", texto,
                         f"verificacion-prod-{app}-{str(dep.get('sha') or dep.get('desde'))[:12]}",
                         ["--de-juan", "--para", f"wa:{juan_jid()}", "--app", app])


def _hallazgos(ver):
    hs = [h for h in (ver or {}).get("hallazgos") or [] if isinstance(h, dict)]
    if not hs:
        return str((ver or {}).get("resumen") or "")[:600]
    return "\n".join(f"- [{h.get('gravedad', '?')}] {h.get('archivo', '')}: {h.get('que', '')} → {h.get('arreglo', '')}"[:500]
                     for h in hs[:12])


def corregir(e, n, pr, app, tipo, det, ver, para_juan, ahora, corriendo):
    """El PR vuelve a Jerry (encargo de corrección en la misma rama) o, pasadas RONDAS_MAX, queda para Juan."""
    porque = {"ci": f"el CI está en rojo ({det})", "conflicto": "tiene conflictos con main",
              "revisor": f"el revisor independiente dio «{(ver or {}).get('veredicto')}»",
              "auditor": "el auditor encontró algo que no se discute (pruebas, migraciones o dependencias)",
              "atacante": "el atacante demostró una falla con un test que falla",
              "segundo": f"el segundo revisor ({(ver or {}).get('modelo') or '?'}) dio «{(ver or {}).get('veredicto')}»"}[tipo]
    rondas = int(e.get("rondas") or 0)
    if rondas >= RONDAS_MAX:
        # 29-nov: antes de pasárselo a Juan, el segundo revisor (un «bloqueo» del primero no pasa por acá)
        if tipo in SEG_TIPOS and puede_segundo(e) and (tipo != "revisor" or (ver or {}).get("veredicto") == "cambios"):
            pedir_segundo(e, n, f"{porque}, y ya hubo {rondas} correcciones automáticas", tipo, ahora)
            return
        if not (tipo == "segundo" and rondas < RONDAS_MAX + SEG_RONDAS):
            pasar_a_juan(e, n, pr, f"{porque}, y ya hubo {rondas} correcciones automáticas", para_juan)
            return
    if ahora < int(e.get("corr_no_antes") or 0):
        return
    if corriendo[0] >= CORRECCIONES_MAX or (corriendo[0] >= CORRECCIONES_SIEMPRE
                                             and encargos_activos() > ENCARGOS_TOTAL - LUGAR_PEDIDOS - 1):
        e["fase"] = "espera_correccion"
        return
    detalle, que = "", ""
    if tipo == "ci":
        detalle = f"Checks en rojo: {det}."
        que = ("Mira qué falló (`gh pr checks {n} -R {repo}` y `gh run view <id> -R {repo} --log-failed`) y arregla lo que "
               "rompió el PR. Un check que también está rojo en main no es tuyo: déjalo.").format(n=n, repo=REPO)
    elif tipo == "conflicto":
        que = ("Actualiza la rama con origin/main (`git merge origin/main`, sin reescribir la historia) y resuelve los "
               "conflictos conservando lo de main y lo que hace el PR; corre las pruebas de los archivos en conflicto.")
    if tipo == "segundo":   # 29-nov: lo que pide el segundo revisor (sus hallazgos, no los del primero)
        detalle += (("\n" if detalle else "") + f"El segundo revisor ({ver.get('modelo') or '?'}) dio «{ver.get('veredicto')}»"
                    + (" (la falla del CI es del PR)" if ver.get("ci") == "del_pr" else "")
                    + f": {str(ver.get('resumen') or '')[:500]}\nHallazgos:\n{_hallazgos(ver)}")
        que = (que + " " if que else "") + ("Arregla los hallazgos altos y medios del segundo revisor, cada uno con su prueba"
                                           + (", y lo que rompe el CI" if ver.get("ci") == "del_pr" else "") + ".")
    elif ver and ver.get("veredicto") in ("cambios", "bloqueo") and not ver.get("aval"):
        prb = veredicto_atacante(n, e["oid"], revisor=True) if atacante_activo() else None
        detalle += (("\n" if detalle else "") + f"El revisor independiente ({ver.get('modelo') or '?'}) dio «{ver.get('veredicto')}»: "
                    f"{str(ver.get('resumen') or '')[:400]}\nHallazgos:\n{hallazgos_probados(ver, prb)}")
        que = (que + " " if que else "") + "Arregla los hallazgos altos y medios del revisor, cada uno con su prueba."
    # 28-nov: lo del auditor y el atacante va en toda corrección (lo que bloquea, a arreglar; los avisos, como contexto)
    det_aa, que_aa = contexto_auditor_atacante(n, e["oid"])
    if det_aa:
        detalle += ("\n" if detalle else "") + det_aa
    if que_aa:
        que = (que + " " if que else "") + que_aa
    if SECO:
        log(f"#{n}: lanzaría la corrección ({porque})")
        return
    eid = lanzar_correccion(n, pr, app, e, porque, detalle, que)
    if not eid:
        e["corr_no_antes"] = ahora + CORRECCION_REINTENTO_S
        return
    corriendo[0] += 1
    e.update({"fase": "corrigiendo", "correccion": eid, "rondas": int(e.get("rondas") or 0) + 1, "porque": porque,
              "tipo_corr": tipo})
    log(f"#{n}: vuelve a Jerry ({porque}) → {eid}")


def pasar_a_juan(e, n, pr, motivo, para_juan, ya_dicho=False):
    e["fase"] = "para_juan"
    e["motivo"] = motivo[:300]
    if ya_dicho:
        e["avisado"] = True
    if not e.get("avisado"):
        para_juan.append((n, re.sub(r"\s+", " ", pr.get("title") or "")[:90], motivo))
        e["avisado"] = True
        if not SECO:
            etiquetar_espera_juan(n)
    log(f"#{n}: queda para Juan ({motivo[:160]})")


def seguir_deploys(R, ahora):
    """Los deploys del camino rápido en curso: en verde → prod-mono ya (el ✅) y el encargo de verificación; en rojo, sin
    corrida o vencido → la app queda frenada hasta un deploy en verde y Juan recibe el detalle."""
    A = R.setdefault("apps", {})
    for app, d in A.items():
        if d.get("roto") and not d.get("deploy"):
            if ahora - int(d["roto"].get("mirado") or 0) < 120:   # se mira cada 2 min, no en cada vuelta
                continue
            d["roto"]["mirado"] = ahora
            try:
                runs = gh_json("run", "list", "-R", REPO, "--workflow", DEPLOYS[app][0], "--limit", "5", "--json",
                               "databaseId,conclusion,createdAt") or []
                if any(r.get("conclusion") == "success" and _ts(r.get("createdAt")) > d["roto"].get("at", 0)
                       and es_produccion(app, r.get("databaseId")) for r in runs):
                    log(f"{app}: hubo un deploy en verde después del rojo; vuelve a salir sola")
                    d.pop("roto", None)
            except Exception:
                pass
            continue
        dep = d.get("deploy")
        if not dep:
            continue
        wf = dep["wf"]
        try:
            runs = gh_json("run", "list", "-R", REPO, "--workflow", wf, "--limit", "15", "--json",
                           "databaseId,status,conclusion,createdAt,headSha,event,url") or []
        except Exception as ex:
            log(f"{app}: no pude leer el deploy ({str(ex)[:120]})")
            continue
        run = next((r for r in runs if str(r.get("databaseId")) == str(dep.get("run"))), None) if dep.get("run") else None
        for r in ([] if run else sorted(runs, key=lambda r: str(r.get("createdAt") or ""))):
            if _ts(r.get("createdAt")) < dep["desde"] - 60:
                continue
            if app not in DEPLOY_CON_PUSH and r.get("event") != "workflow_dispatch":
                continue
            if str(r.get("databaseId")) in (dep.get("descartados") or []):
                continue
            if incluye(dep["sha"], r.get("headSha")):
                run = r
                break
            dep.setdefault("descartados", []).append(str(r.get("databaseId")))
        nums = ", ".join(f"#{p['n']}" for p in dep["prs"])

        def fallo(motivo):
            d["roto"] = {"at": ahora, "motivo": motivo, "prs": [p["n"] for p in dep["prs"]]}
            d.pop("deploy", None)
            log(f"{app}: deploy en rojo ({motivo})")
            if not SECO:
                avisar_juan_fondo(f"Me bloquea: mergeé {nums} de {app}, pero el deploy a producción no salió ({motivo}). "
                                  f"{app} no mergea nada más sola hasta que haya un deploy en verde.")

        if not run:
            if app not in DEPLOY_CON_PUSH and not dep.get("redisparado") and ahora - dep["desde"] > DEPLOY_ARRANQUE_S:
                if not SECO:
                    try:
                        disparar(app, wf, dep.get("comp") or [])
                        dep["redisparado"] = ahora
                        log(f"{app}: la corrida del deploy no apareció; lo disparé otra vez")
                    except Exception as ex:
                        log(f"{app}: no pude volver a disparar el deploy ({str(ex)[:120]})")
            elif ahora - dep["desde"] > DEPLOY_TIMEOUT_S:
                fallo(f"no apareció la corrida de {wf} en {DEPLOY_TIMEOUT_S // 60} min")
            continue
        dep["run"] = run.get("databaseId")
        if str(run.get("status") or "").lower() != "completed":
            if ahora - dep["desde"] > DEPLOY_TIMEOUT_S:
                fallo(f"{wf} sigue corriendo después de {DEPLOY_TIMEOUT_S // 60} min: {run.get('url')}")
            continue
        if run.get("conclusion") != "success" or not es_produccion(app, run.get("databaseId")):
            fallo(f"{wf} terminó en {run.get('conclusion')}: {run.get('url')}")
            continue
        log(f"{app}: {nums} en producción ({run.get('url')}, {int((ahora - dep['desde']) / 60)} min desde el merge)")
        if not SECO:
            correr_prod_mono()
            eid = lanzar_verificacion(app, dep, run.get("url"))
            d["ultimo"] = {"at": ahora, "prs": [p["n"] for p in dep["prs"]], "run": run.get("url"), "verificacion": eid,
                           "merge_a_prod_s": ahora - dep["desde"]}
        d.pop("deploy", None)


def camino_rapido(reg, prs, ocupadas):
    """Una vuelta del camino rápido. Devuelve el set de PRs que van por la pasada con agente (sin deploy conocido)."""
    R = reg.setdefault("rapido", {})
    P, A = R.setdefault("prs", {}), R.setdefault("apps", {})
    ahora = int(time.time())
    seguir_deploys(R, ahora)
    lentos, listos, para_juan, vivos = set(), {}, [], set()
    importados = importados_flota()
    vistos = reg.get("vistos") or {}
    revisando = [k for k, e in P.items() if (e.get("rev") or {}).get("pid") and _vivo(e["rev"]["pid"])
                 and not veredicto(k, e.get("oid") or "")]
    corriendo = [sum(1 for e in P.values() if e.get("fase") == "corrigiendo" and estado_encargo(e.get("correccion")) in VIVOS_ENC)
                 + sum(1 for a in (R.get("adelante") or {}).values() if estado_encargo(a.get("encargo")) in VIVOS_ENC)]
    # 28-nov: sesiones del atacante vivas (ataques, pruebas del revisor y ataques de después del merge)
    atacando = [k for k, e in P.items() for c in ("atq", "prb") if (e.get(c) or {}).get("pid") and _vivo(e[c]["pid"])]
    atacando += [k for k, p in (R.get("post") or {}).items() if (p.get("atq") or {}).get("pid") and _vivo(p["atq"]["pid"])]
    # 29-nov: segundos revisores vivos
    segundos = [k for k, e in P.items() if (e.get("segj") or {}).get("pid") and _vivo(e["segj"]["pid"])
                and not veredicto_segundo(k, e.get("oid") or "")]
    aud_on, atq_on = auditor_activo(), atacante_activo()
    cola = []   # correcciones que pide esta vuelta: (e, n, pr, app, tipo, det, ver)
    for pr in sorted(prs or [], key=lambda x: x["number"]):
        n, oid = pr["number"], pr.get("headRefOid") or ""
        rama = pr.get("headRefName") or ""
        imp = importados.get(n)
        if not rama.startswith(("agent/", "hermes/")) and not imp:
            continue
        if ((pr.get("author") or {}).get("login") or "") not in AUTORES or pr.get("isDraft"):
            continue
        k = str(n)
        vivos.add(k)
        v = vistos.get(k) or {}
        if v.get("res") == "encargo" and estado_encargo(v.get("encargo")) in VIVOS:
            continue   # lo tiene una pasada con agente en curso (de antes del camino rápido): no se toca
        e = P.get(k) or {}
        if e.get("oid") != oid:   # head nuevo (o PR nuevo): se mira de cero; las rondas de corrección se mantienen
            e = {"oid": oid, "rondas": int(e.get("rondas") or 0), "desde": ahora, "fase": "nuevo"}
            P[k] = e
        fase = e.get("fase")
        if fase == "para_juan":
            if e.get("revisable") and ok_juan(n):   # Juan lo aprobó en ok-juan-prs.json: se vuelve a mirar
                e.update({"fase": "nuevo", "avisado": False})
                e.pop("puerta", None)
            else:
                continue
        if fase in ("lento",):
            lentos.add(n)
            continue
        if fase == "corrigiendo":
            if estado_encargo(e.get("correccion")) in VIVOS_ENC:
                continue
            motivo = f"la corrección automática ({e.get('correccion')}) terminó sin cambiar el PR; seguía: {e.get('porque', '?')}"
            tipo = e.get("tipo_corr") or tipo_de_porque(e.get("porque"))   # 29-nov: antes de Juan, el segundo revisor
            v1 = veredicto(n, oid) if tipo == "revisor" else None
            if tipo in SEG_TIPOS and puede_segundo(e) and (tipo != "revisor" or (v1 or {}).get("veredicto") == "cambios"):
                pedir_segundo(e, n, motivo, tipo, ahora)
                continue
            pasar_a_juan(e, n, pr, motivo, para_juan)
            continue
        labels = {(l.get("name") if isinstance(l, dict) else str(l)) for l in pr.get("labels") or []}
        if labels & MARCAS_FUERTES:
            e["fase"] = "marcado"
            continue
        if con_entrega_de_flota(n) and not (imp and (imp["sha"] == oid or solo_commits_de_jerry(imp["sha"], oid))):
            e["fase"] = "flota"   # espera la aprobación de Juan en Torre, como antes
            continue
        # 1. la puerta, una vez por head (mientras corre el CI)
        pu = e.get("puerta")
        if pu is None or (pu.get("espera") and ahora >= int(e.get("puerta_at") or 0) + PUERTA_REINTENTO_S):
            pu = e["puerta"] = puerta(n, pr, oid)
            e["puerta_at"] = ahora
        if pu.get("espera"):
            e["fase"] = "puerta"
            continue
        if pu.get("lento"):
            e["fase"] = "lento"
            log(f"#{n}: va por la pasada con agente ({pu['lento']})")
            lentos.add(n)
            continue
        if pu.get("juan"):   # lo que la pasada con agente ya le dejó a Juan con este mismo head no se le repite
            pasar_a_juan(e, n, pr, pu["juan"], para_juan, ya_dicho=v.get("oid") == oid and v.get("res") == "filtro")
            e["revisable"] = bool(pu.get("revisable"))
            continue
        app = pu["app"]
        # 2a. 28-nov: el auditor (segundos), antes que el revisor y el atacante para que lean sus avisos
        aud = veredicto_auditor(n, oid) if aud_on else None
        est_aud = trabajo(e, "aud", aud is not None, lambda: lanzar_auditor(n, oid), True, ahora, intentos_max=2) \
            if aud_on else "listo"
        ya_pueden = est_aud in ("listo", "agotado") or ahora - int((e.get("aud") or {}).get("at") or ahora) >= AUDITOR_ANTES_S
        # 2. el revisor independiente, en segundo plano y mientras corre el CI
        ver = veredicto(n, oid)
        rev = e.get("rev") or {}
        revisor_vivo = bool(rev.get("pid") and _vivo(rev["pid"]))
        if ver is None and not revisor_vivo:
            if rev.get("pid") and not rev.get("fin"):   # terminó sin veredicto (sin cupo, tope, error): se reintenta luego
                rev["fin"] = ahora
                e["rev"] = rev
                log(f"#{n}: el revisor terminó sin veredicto (state/veredictos/ultimo-{n}.txt); reintento en "
                    f"{REVISOR_REINTENTO_S // 60} min")
            if rev.get("at") and ahora - int(rev["at"]) > REVISOR_AVISO_S and not e.get("aviso_revisor"):
                e["aviso_revisor"] = True
                para_juan.append((n, re.sub(r"\s+", " ", pr.get("title") or "")[:90],
                                  "el revisor independiente no pudo revisarlo en 1 h (cupo de Kiro o error); lo sigo intentando"))
            if (not rev.get("fin") or ahora - int(rev["fin"]) >= REVISOR_REINTENTO_S) and len(revisando) < REVISORES_MAX \
                    and ya_pueden:
                if SECO:
                    log(f"#{n}: lanzaría el revisor")
                else:
                    e["rev"] = {"pid": lanzar_revisor(n), "at": rev.get("at") or ahora, "intentos": int(rev.get("intentos") or 0) + 1}
                    revisor_vivo = True
                    revisando.append(k)
        # 2b. 28-nov: el atacante (Kiro GPT, en su worktree) y, si el revisor dio «cambios», la prueba de sus hallazgos
        atacar = atq_on and not pu.get("no_atacar")
        atq = veredicto_atacante(n, oid) if atacar else None
        if atacar and ya_pueden and trabajo(e, "atq", atq is not None, lambda: lanzar_atacante(n, oid),
                                            len(atacando) < ATACANTES_MAX, ahora) == "corriendo" and k not in atacando:
            atacando.append(k)
        probar = atq_on and bool(ver) and ver.get("veredicto") == "cambios" and not ver.get("requiere_aprobacion")
        prb = veredicto_atacante(n, oid, revisor=True) if probar else None
        if probar:
            e.setdefault("cambios_at", ahora)
            if trabajo(e, "prb", prb is not None, lambda: lanzar_atacante(n, oid, revisor=True),
                       len(atacando) < ATACANTES_MAX + 1, ahora) == "corriendo" and k not in atacando:
                atacando.append(k)
        # 2c. 29-nov: el segundo revisor (en vez de pasárselo a Juan); su veredicto vale para este head
        seg = None
        if e.get("seg"):
            seg = veredicto_segundo(n, oid)
            motivo_seg = e["seg"].get("motivo") or "?"
            if seg is None:
                est = trabajo(e, "segj", False, lambda: lanzar_segundo(n, motivo_seg), len(segundos) < SEGUNDOS_MAX, ahora,
                              intentos_max=SEG_INTENTOS, reintento_s=REVISOR_REINTENTO_S)
                if est == "corriendo" and k not in segundos:
                    segundos.append(k)
                    if int((e.get("segj") or {}).get("lanzado") or 0) == ahora:
                        log(f"#{n}: lancé el segundo revisor (intento {(e.get('segj') or {}).get('intentos')})")
                        seg_log(n, oid, "lanzado", intento=(e.get("segj") or {}).get("intentos"))
                if est == "agotado":
                    seg_log(n, oid, "a_juan", por="sin veredicto")
                    pasar_a_juan(e, n, pr, f"{motivo_seg}; el segundo revisor no pudo revisarlo ({SEG_INTENTOS} intentos)",
                                 para_juan)
                    e["revisable"] = True
                else:
                    e["fase"] = "segundo"
                continue
            quien = f"el segundo revisor ({seg.get('modelo') or '?'})"
            if not e["seg"].get("visto"):
                e["seg"]["visto"] = ahora
                log(f"#{n}: {quien} dio «{seg.get('veredicto')}»" + (" y dice que es de Juan" if seg.get("solo_juan") else ""))
                seg_log(n, oid, "veredicto", veredicto=seg.get("veredicto"), ci=seg.get("ci"), modelo=seg.get("modelo"),
                        solo_juan=str(seg.get("solo_juan") or "")[:200] or None, resumen=str(seg.get("resumen") or "")[:300])
            if seg.get("solo_juan"):
                pasar_a_juan(e, n, pr, f"{motivo_seg}; {quien} dice que es tuyo: {str(seg['solo_juan'])[:200]}", para_juan)
                e["revisable"] = True
                continue
            if seg.get("veredicto") != "aprobado" or seg.get("ci") == "del_pr":
                if int(e.get("rondas") or 0) < RONDAS_MAX + SEG_RONDAS:
                    seg_log(n, oid, "correccion", ronda=int(e.get("rondas") or 0) + 1)
                    pedir_correccion(cola, e, n, pr, app, "segundo", "", seg, ahora)
                else:
                    seg_log(n, oid, "a_juan", por="tampoco aprobó")
                    pasar_a_juan(e, n, pr, f"{motivo_seg}, y {quien} tampoco lo aprobó: {str(seg.get('resumen') or '')[:200]}",
                                 para_juan)
                    e["revisable"] = True
                continue
            if ver is not None:   # aprobado: cuenta como el «aprobado» del revisor (mergear-pr.sh lo acepta para este sha)
                ver = {**ver, "veredicto": "aprobado", "requiere_aprobacion": None, "segundo": True}
        atq_frena = atacar and int(e.get("rondas") or 0) < ATAQUE_RONDAS
        espera_atq = atq_frena and atq is None and se_espera(e, "atq", int(e.get("desde") or ahora) + ATACANTE_ESPERA_S, ahora)
        # 3. conflictos y CI
        if pr.get("mergeable") == "CONFLICTING":
            if ver is None and (revisor_vivo or not ya_pueden):   # una sola ronda para el conflicto y lo que diga el revisor
                e["fase"] = "esperando_revisor"
                continue
            pedir_correccion(cola, e, n, pr, app, "conflicto", "", ver, ahora)
            continue
        if pr.get("mergeable") != "MERGEABLE":
            e["fase"] = "esperando_github"
            continue
        ci, det = estado_ci(pr.get("statusCheckRollup"))
        e["ci"] = ci
        if ci == "pendiente":
            e["fase"] = "esperando_ci"
            continue
        if ci == "rojo" and seg and (seg.get("ci") == "ajeno" or e["seg"].get("tipo") == "ci") and not SECO:
            # 29-nov: el segundo revisor dice que la falla no es del PR: se re-corre una vez y sale solo si queda en verde
            hecho = int(e["seg"].get("rerun") or 0)
            if not hecho:
                cuantas = rerun_fallidos(pr)
                e["seg"]["rerun"] = ahora
                e["fase"] = "esperando_ci"
                log(f"#{n}: el segundo revisor dice que la falla del CI no es del PR; vuelvo a correr {cuantas} corrida(s)")
                seg_log(n, oid, "rerun", corridas=cuantas, checks=det)
                continue
            if ahora - hecho < SEG_RERUN_ESPERA_S:
                e["fase"] = "esperando_ci"
                continue
            seg_log(n, oid, "a_juan", por="CI rojo tras re-correrlo")
            pasar_a_juan(e, n, pr, f"{e['seg'].get('motivo') or '?'}; el segundo revisor dice que la falla del CI no es del PR, "
                                   f"pero sigue en rojo después de volver a correrlo ({det})", para_juan)
            e["revisable"] = True
            continue
        if ci == "rojo" and not (ver is None and revisor_vivo):   # con el revisor todavía corriendo, una sola ronda para todo
            if not ya_pueden:   # 28-nov: el revisor todavía espera al auditor (≤ 45 s): una sola ronda con lo que diga
                e["fase"] = "esperando_auditor"
                continue
            if espera_atq and (e.get("atq") or {}).get("pid"):   # 28-nov: y con el atacante corriendo (hasta su límite)
                e["fase"] = "esperando_atacante"
                continue
            pedir_correccion(cola, e, n, pr, app, "ci", det, ver, ahora)
            continue
        if ver is None:
            e["fase"] = "esperando_revisor"
            continue
        if ver.get("requiere_aprobacion") and not ok_juan(n):
            motivo = f"el revisor dice que pide aprobación: {str(ver['requiere_aprobacion'])[:200]}"
            if puede_segundo(e) and not nombra_o_fuera(ver["requiere_aprobacion"]):   # 29-nov: sin nombre, decide el segundo
                pedir_segundo(e, n, motivo, "aprobacion", ahora)
                continue
            pasar_a_juan(e, n, pr, motivo, para_juan)
            e["revisable"] = True
            continue
        # 28-nov: el auditor (segundos), la prueba de los hallazgos del revisor y el atacante, antes de mergear
        if aud_on and aud is None and se_espera(e, "aud", int((e.get("aud") or {}).get("at") or ahora) + AUDITOR_ESPERA_S, ahora):
            e["fase"] = "esperando_auditor"
            continue
        if probar and prb is None and se_espera(e, "prb", int(e.get("cambios_at") or ahora) + PRUEBA_ESPERA_S, ahora):
            e["fase"] = "probando_revisor"
            continue
        if probar and prb and prb.get("aval") is True:   # ningún hallazgo se pudo demostrar: no le cuesta una ronda
            if not e.get("aval_dicho"):
                e["aval_dicho"] = True
                log(f"#{n}: el revisor pidió cambios, pero ninguno se pudo demostrar ({str(prb.get('resumen') or '')[:160]}); sigue")
            ver = {**ver, "veredicto": "aprobado", "aval": True}
        if espera_atq:
            e["fase"] = "esperando_atacante"
            continue
        if ver.get("veredicto") != "aprobado":
            pedir_correccion(cola, e, n, pr, app, "revisor", det, ver, ahora)
            continue
        if aud and aud.get("veredicto") == "bloquea":
            pedir_correccion(cola, e, n, pr, app, "auditor", det, ver, ahora)
            continue
        if atq_frena and atq and atq.get("confirmados"):
            pedir_correccion(cola, e, n, pr, app, "atacante", det, ver, ahora)
            continue
        if atq_frena and atq is None and not e.get("sin_atacante_dicho"):
            e["sin_atacante_dicho"] = True
            log(f"#{n}: el atacante no terminó en {ATACANTE_ESPERA_S // 60} min; sale igual y lo que confirme va hacia adelante")
        e["fase"] = "listo"
        listos.setdefault(app, []).append((n, pr, e))
    # 27-nov: la que más lleva esperando una corrección va primero (antes, el número de PR más bajo se llevaba el lugar)
    for e, n, pr, app, tipo, det, ver in sorted(cola, key=lambda c: (int(c[0].get("pide_corr_at") or 0),
                                                                    int(c[0].get("desde") or 0), c[1])):
        corregir(e, n, pr, app, tipo, det, ver, para_juan, ahora, corriendo)
    seguir_ataques_post(R, ahora, corriendo, atacando)   # 28-nov
    for k in [k for k in P if k not in vivos]:   # cerrado o mergeado por otro camino: fuera del registro
        P.pop(k, None)
    # 4. merge y deploy: por app, si no hay un deploy suyo en curso (de este camino, de una pasada o de una persona)
    for app, lst in listos.items():
        d = A.setdefault(app, {})
        if d.get("deploy") or d.get("roto") or app in ocupadas:
            continue
        fr = freno_rollback(app)
        if fr:   # 28-nov: frenada por un rollback automático: solo sale el arreglo (o el revert)
            perm = permitidos_rollback(fr)
            frenados = [n for n, *_ in lst if n not in perm]
            if frenados:
                log(f"{app}: frenada por el rollback del deploy {fr.get('deploy', '?')}; "
                    + ", ".join(f"#{n}" for n in frenados) + " esperan a que salga el arreglo")
            lst = [x for x in lst if x[0] in perm]
            if not lst:
                continue
        wf = DEPLOYS[app][0]
        try:
            if deploy_en_curso(wf):
                log(f"{app}: hay un deploy de {wf} corriendo; " + ", ".join(f"#{n}" for n, *_ in lst) + " salen después")
                continue
        except Exception as ex:
            log(f"{app}: no pude mirar los deploys en curso ({str(ex)[:120]})")
            continue
        hechos, comps, sha, t0 = [], set(), None, int(time.time())
        for n, pr, e in lst:
            if SECO:
                log(f"#{n} ({app}): mergearía y desplegaría ({', '.join(e['puerta'].get('comp') or []) or 'la app'})")
                continue
            rc, salida = mergear(n)
            if rc == 3:
                pasar_a_juan(e, n, pr, f"mergear-pr.sh lo frenó: {salida[-200:]}", para_juan)
                continue
            if rc:
                log(f"#{n}: no se pudo mergear ({salida[-200:]}); va en la próxima vuelta")
                continue
            try:
                v = gh_json("pr", "view", str(n), "-R", REPO, "--json", "mergeCommit,mergedAt,state") or {}
                sha = (v.get("mergeCommit") or {}).get("oid") or sha
            except Exception:
                pass
            hechos.append({"n": n, "titulo": re.sub(r"\s+", " ", pr.get("title") or "")[:120], "oid": e["oid"],
                           "desde_pr": e.get("desde")})
            comps.update(e["puerta"].get("comp") or [])
            v_atq = veredicto_atacante(n, e["oid"]) if atq_on and not e["puerta"].get("no_atacar") else {}
            if v_atq is None or (v_atq and v_atq.get("confirmados")):   # 28-nov: sin veredicto, o confirmó sin frenar
                R.setdefault("post", {})[str(n)] = {"oid": e["oid"], "app": app, "at": int(time.time()), "atq": e.get("atq"),
                                                    "titulo": re.sub(r"\s+", " ", pr.get("title") or "")[:120]}
            P.pop(str(n), None)
            log(f"#{n} ({app}): mergeado")
        if not hechos:
            continue
        if not sha:
            try:
                sha = gh("api", f"repos/{REPO}/commits/main", "--jq", ".sha", timeout=60).strip() or None
            except Exception:
                sha = None
        dep = {"wf": wf, "prs": hechos, "sha": sha, "desde": t0, "comp": sorted(comps)}
        if app not in DEPLOY_CON_PUSH:
            try:
                disparar(app, wf, dep["comp"])
                dep["disparado"] = dep["desde"]
                log(f"{app}: deploy a producción disparado ({', '.join(dep['comp']) or 'la app'})")
            except Exception as ex:
                log(f"{app}: no pude disparar el deploy ({str(ex)[:150]}); lo reintento en {DEPLOY_ARRANQUE_S // 60} min")
        d["deploy"] = dep
    if para_juan and not SECO:
        avisar_juan_fondo("Me bloquea (no sale solo a producción):\n" + "\n".join(
            f"• #{n} {t} — {m} {url_pr(n)}" for n, t, m in para_juan[:12]))
    return lentos


LANZAR_REINTENTO_S = 600   # si encargo.py no pudo lanzar la pasada de una app, se vuelve a probar a los 10 min
_NO_ANTES = {}


def una_vuelta():
    """Una mirada: lanza una pasada por cada app que tenga PRs listos y no tenga ya una pasada viva. 0 o 1 (error)."""
    for sw in ("pasada-prs-off", "monorepo-off"):
        if (STATE / sw).exists():
            log(f"state/{sw}: no hago nada")
            return 0
    lf = (STATE / ".pasada-prs.lock").open("a")
    try:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("otra pasada-prs.py está corriendo")
            return 0
        return _vuelta_con_candado()
    finally:
        lf.close()


def _vuelta_con_candado():
    reg = leer(REG, {}) or {}
    pasadas = encargos_pasada()
    if not SECO:
        marcar_reintentos(reg, pasadas)
    ocupadas = apps_ocupadas(reg, pasadas)
    if TODAS in ocupadas:
        log(f"hay una pasada en curso que no dice sus apps ({ocupadas[TODAS]}): espero a que termine")
        if not SECO:
            guardar_reg(reg)
        return 0
    try:
        prs = listar_prs()
    except Exception as ex:
        log(f"no pude listar los PRs: {ex}")
        return 1
    lentos = None
    if not (STATE / RAPIDO_OFF).exists():
        R = reg.setdefault("rapido", {})
        try:
            lentos = camino_rapido(reg, prs, ocupadas)
            R.pop("fallas_seguidas", None)
        except Exception as ex:   # una vuelta rota no lanza pasadas con agente sobre PRs a medio camino: espera la próxima
            log(f"camino rápido: la vuelta falló ({type(ex).__name__}: {str(ex)[:300]})")
            lentos = set()
            R["fallas_seguidas"] = int(R.get("fallas_seguidas") or 0) + 1
            if R["fallas_seguidas"] == FALLAS_AVISO and not SECO:
                avisar_juan_fondo(f"Me bloquea: el servicio de merge de Jerry falló {FALLAS_AVISO} vueltas seguidas "
                                  f"({type(ex).__name__}: {str(ex)[:200]}). Mientras tanto no sale nada a producción "
                                  "solo; con state/merge-rapido-off vuelve la pasada con agente.")
        for app, d in ((reg.get("rapido") or {}).get("apps") or {}).items():
            if d.get("deploy") or d.get("roto"):   # deploy rápido en curso o en rojo: la pasada con agente tampoco entra
                ocupadas.setdefault(app, "camino rápido")
    try:   # 28-nov: una app frenada por un rollback automático tampoco va por la pasada con agente
        for f in (STATE / FRENOS_ROLLBACK).glob("*.json"):
            if freno_rollback(f.stem):
                ocupadas.setdefault(f.stem, "frenada por un rollback automático")
    except OSError:
        pass
    try:
        sel, para_juan, cambios = candidatos(reg, prs, solo=lentos)
    except Exception as ex:
        log(f"no pude listar los PRs: {ex}")
        return 1
    for k, v in cambios.items():
        log(f"#{k}: {v['res']}{(' — ' + v['det']) if v.get('det') else ''}")
    error = False
    for app, prs in por_app(sel):
        if app in ocupadas:
            log(f"{app}: " + ", ".join(f"#{p['n']}" for p in prs) + f" esperan a que termine la pasada {ocupadas[app]}")
            continue
        if time.time() < _NO_ANTES.get(app, 0):   # encargo.py no la pudo lanzar hace poco: no se insiste cada minuto
            continue
        eid = lanzar(prs, para_juan)
        if SECO:
            for p in prs:
                log(f"#{p['n']} ({p['app']}) {p['titulo']}{(' [CI: ' + p['ci'] + ']') if p['ci'] else ''}")
            para_juan = []
            continue
        if not eid:
            error = True
            _NO_ANTES[app] = time.time() + LANZAR_REINTENTO_S
            continue
        para_juan = []   # los que el filtro dejó para Juan van en la entrega de la primera pasada que sale
        ahora = int(time.time())
        for p in prs:
            cambios[str(p["n"])] = {"oid": p["oid"], "res": "encargo", "encargo": eid, "at": ahora}
        reg.setdefault("pasadas", []).append({"encargo": eid, "dia": time.strftime("%Y-%m-%d", time.gmtime()), "at": ahora,
                                              "apps": [app], "prs": [p["n"] for p in prs]})
        ocupadas[app] = eid
        log(f"lancé la pasada {eid} ({app}): " + ", ".join(f"#{p['n']}" for p in prs))
    if not sel:
        log("sin PRs nuevos listos para la pasada")
    if SECO:
        return 0
    reg.setdefault("vistos", {}).update(cambios)
    reg["pasadas"] = reg.get("pasadas", [])[-200:]
    guardar_reg(reg)
    return 1 if error else 0


def vigilar(cada):
    """26-nov: el servicio. Mira cada `cada` s y lanza apenas hay algo listo; si este archivo cambia (operador-instala),
    se reinicia solo con la versión nueva. SIGTERM: termina la vuelta en curso y sale."""
    global VIGILANDO, _DICHO, _DICHO_AHORA
    VIGILANDO = True
    yo = Path(__file__).resolve()
    try:
        firma = yo.stat().st_mtime_ns
    except OSError:
        firma = None
    parar = []
    signal.signal(signal.SIGTERM, lambda *_: parar.append(1))
    log(f"vigilando los PRs listos de Jerry cada {cada} s (sin horario ni topes; una pasada por app a la vez)")
    while not parar:
        _DICHO_AHORA = set()
        try:
            una_vuelta()
        except Exception as ex:   # una vuelta rota no tumba el servicio
            log(f"la vuelta falló: {str(ex)[:300]}")
        _DICHO = _DICHO_AHORA
        fin = time.time() + cada
        while not parar and time.time() < fin:
            time.sleep(min(1.0, max(0.0, fin - time.time())))
        try:
            if firma is not None and yo.stat().st_mtime_ns != firma and not parar:
                print(time.strftime("%Y-%m-%d %H:%M:%S ") + "pasada-prs.py cambió: sigo con la versión nueva", flush=True)
                os.execv(sys.executable, [sys.executable, str(yo), *sys.argv[1:]])
        except OSError:
            pass
    return 0


def main():
    global SECO
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--seco", action="store_true", help="dice qué haría, sin lanzar ni guardar")
    ap.add_argument("--vigilar", action="store_true", help="servicio: mira cada --cada s y lanza apenas hay PRs listos")
    ap.add_argument("--cada", type=int, default=VIGILAR_S, help=f"segundos entre miradas con --vigilar ({VIGILAR_S})")
    ap.add_argument("--fuera-de-hora", action="store_true", help="sin efecto desde el 26-nov (ya no hay horario)")
    ap.add_argument("--segundo-revisor", type=int, nargs="+", metavar="N",
                    help="29-nov: esos PRs, que ya le quedaron a Juan, vuelven al segundo revisor si corresponde")
    a = ap.parse_args()
    SECO = a.seco
    if a.segundo_revisor:
        for n, r in encolar_segundo(a.segundo_revisor).items():
            print(f"#{n}: {r}")
        return 0
    if a.vigilar:
        if SECO:
            ap.error("--vigilar no va con --seco")
        return vigilar(max(1, a.cada))
    return una_vuelta()


if __name__ == "__main__":
    sys.exit(main())
