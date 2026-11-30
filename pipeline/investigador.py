#!/usr/bin/env python3
"""Investigador de bugs (mapa de agentes), v1: convierte un incidente del Centinela en un bug report completo.

Entrada: ~/pipeline/state/incidentes.jsonl, con los errores de Sentry que el Centinela no pudo vincular a un deploy, más los de
producción con MIN_USUARIOS o más usuarios en 24 h. Primero los de más usuarios, después los de más eventos. 28-nov: también
las caídas del QA sintético (fuente «qa-sintetico», ~/pipeline/qa/qa-sintetico.py) mientras sigan cayendo, antes que los de
Sentry: la evidencia sale de la corrida que falló (pasos, errores, guion del robot) y de los deploys, sin Sentry. Investiga uno por
corrida y como mucho INVESTIGA_DIA por día; los de staging, inactivos o ya trabajados se saltan sin gastar cupo (20-oct).
1. Junta la evidencia sin LLM: el issue y su último evento en Sentry (sentry_ro, sin datos personales); los deploys de
   producción del repo antes del primer evento (deploy_ledger); y en CloudWatch Logs (aws_ro), las ocurrencias cerca del
   último evento y lo demás que hizo esa misma invocación. Los renglones de log van sin emails, números largos, tokens ni
   valores entre comillas.
2. Un Claude de solo lectura sobre ~/repos/ro (origin/main de todos los repos) arma el bug report con el checklist del mapa.
   El JSON se valida (también que no traiga datos personales) y, si no sirve, se reintenta una vez.
3. Deduplica contra las specs de Sentry ya lanzadas y las issues abiertas que citan el mismo issue de Sentry.
4. Entrega: un bug de código con confianza alta o media va al PO como spec (lanzar_sentry), con el reporte entero, como
   mucho LANZA_DIA por día. Infraestructura, migraciones, proveedores externos, datos, ruido o confianza baja quedan para
   Juan en #infra. Notion no se usa: el token de Jerry es de solo lectura.
Estado en state/investigador.json; cada reporte completo en state/investigador/<issue>.json. Lo corre el timer
fischer-investigador. Respeta el freno (state/stop-all). `--probar <issue>`: investiga e imprime, sin lanzar ni guardar.
"""
import fcntl, importlib.util, json, re, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
EST_F, INC_F, REP_D = ST / "investigador.json", ST / "incidentes.jsonl", ST / "investigador"
RO = HOME / "repos" / "ro"
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sys.path.insert(1, str(HOME / "pipeline"))
import aws_ro as aws  # noqa: E402
import deploy_ledger as dl  # noqa: E402
import fischer_discord as fd  # noqa: E402
import sentry_ro as sentry  # noqa: E402

PROBAR = "--probar" in sys.argv
INVESTIGA_DIA, LANZA_DIA = 3, 2
MAX_SALTOS = 8          # por corrida: los ya trabajados, de staging o inactivos se saltan sin gastar cupo
MIN_USUARIOS = 20       # un error de Sentry con tantos usuarios en 24 h entra aunque no sea un incidente del Centinela
ENTORNOS_PROD = {"production", "prod", "produccion", "producción"}
INACTIVO_H = 72          # un issue sin eventos en 72 h ya no se investiga (el Centinela lo cierra)
VENTANA_LOGS_S = 1800
TIPOS = ("codigo", "migracion", "infraestructura", "proveedor_externo", "datos", "ruido")
_V = "/aws/lambda/vapor-"
LOGS = {   # proyecto de Sentry -> grupos de logs de producción donde corre ese código
    "conversations-api": tuple(f"{_V}conversations-api-production{s}" for s in ("", "-queue", "-cli")),
    "accounts-api": tuple(f"{_V}accounts-api-production{s}" for s in ("", "-queue", "-cli")),
    "communities-api": tuple(f"{_V}communities-api-production{s}" for s in ("", "-queue", "-cli")),
    "cli-communities-api": ("/ec2/communities-api-production/laravel-log",),
    "ai-agent-api": ("/ecs/ai-agent-api-python", "/ecs/ai-agent-api-python-worker", f"{_V}ai-agent-api-production"),
}

PROMPT = """Eres el INVESTIGADOR DE BUGS de Funnelchat (mapa de agentes). Recibes un error de producción que el Centinela no pudo
vincular a un deploy. Tu entrega va al PO, que arma la spec, y después a un programador que tiene que poder arreglarlo SIN volver
a investigar: si el programador tiene que investigar, tu trabajo está incompleto.

Tienes en solo lectura el código de origin/main de cada repo en {ro}/<repo> (accounts, conversations, communities,
super-agents, nova, frontend-library, wapi, wapi-gateway). No puedes correr nada ni tocar producción.

## Evidencia
{evidencia}

## Qué tienes que hacer
1. Reconstruye 2 o 3 ocurrencias con la evidencia: qué entró, qué servicio lo procesó y dónde falló.
2. Encuentra la causa raíz en el código: el mecanismo paso a paso y la ubicación exacta (repo/ruta y línea). Lee el código,
   no adivines por los nombres. Mira también si origin/main ya trae el arreglo (git log de esos archivos): si ya está, pon el
   commit o el PR en arreglo_en_main.
3. Di qué tiene de distinto el caso que falla (cuenta, tipo de dato, canal, proveedor) frente a los que funcionan.
4. Decide el tipo:
   - codigo: el arreglo es un cambio de código en un repo;
   - migracion: falta una tabla o una columna, o el arreglo necesita una migración (las decide una persona);
   - infraestructura: permisos, colas, credenciales, red o configuración de un servidor o de AWS;
   - proveedor_externo: el error viene de Meta, Z-API, UAZAPI o una pasarela y el código lo maneja bien;
   - datos: un dato inconsistente en la base que el código no espera;
   - ruido: no afecta a nadie (un log con nivel equivocado, un error esperado).
5. Si es codigo: pasos de reproducción, un fixture con datos INVENTADOS, el test de regresión que debe fallar sin el arreglo
   (archivo y qué afirma), criterios de aceptación Dado/Cuando/Entonces y el arreglo mínimo que sugieres.
6. Confianza honesta: alta solo si leíste el código que falla y el mecanismo explica la evidencia; media si falta confirmar un
   paso; baja si es una hipótesis. Lista lo que no pudiste verificar.

Reglas: sin datos personales en tu respuesta (ni teléfonos, ni emails, ni nombres de personas, ni contenido de mensajes). En el
fixture usa test@example.com, <telefono-de-prueba> y nombres de ejemplo. Si la causa es infraestructura o una migración, no la
disfraces de cambio de código: el tipo es infraestructura o migracion.

Responde SOLO con este JSON:
{{"resumen": "una línea", "tipo": "{tipos}", "repo": "el repo del arreglo",
 "causa_raiz": "el mecanismo paso a paso", "ubicacion": [{{"archivo": "repo/ruta", "linea": 0, "por_que": "..."}}],
 "distinto_en_el_caso": "...", "ocurrencias": ["..."], "reproduccion": ["paso"], "fixture": "...",
 "test_regresion": "archivo y qué afirma", "criterios_aceptacion": ["Dado ... Cuando ... Entonces ..."],
 "arreglo_sugerido": "...", "arreglo_en_main": "commit o PR que ya lo arregla, o vacío",
 "confianza": "alta|media|baja", "por_que_confianza": "...", "no_verificado": ["..."]}}"""
PROMPT_QA = PROMPT.replace(
    """Recibes un error de producción que el Centinela no pudo
vincular a un deploy.""",
    """Recibes una falla del QA sintético: un robot
(Playwright) que cada día recorre un flujo crítico en producción con la cuenta de QA y falló dos veces seguidas en el mismo paso.
El código vigente de las apps está en el monorepo, {ro}/Funnelchat/apps/<app>. Puede ser un bug del producto o un cambio de la
interfaz que dejó viejo al robot (un texto, un botón o un selector que ya no existe y el flujo sigue andando para la gente): en ese
caso el tipo es ruido y en arreglo_sugerido dices qué cambiar en el guion ~/pipeline/qa/sintetico/<flujo>.js.""")
REQUERIDOS = ("resumen", "tipo", "repo", "causa_raiz", "ubicacion", "arreglo_en_main", "confianza", "por_que_confianza", "no_verificado")


def runner():
    """kiro-runner como módulo (como aprobador-specs): cuentas de Claude, solo lectura, JSON validado, trazas."""
    sp = importlib.util.spec_from_file_location("kr", str(HOME / ".hermes" / "scripts" / "kiro-runner.py"))
    kr = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(kr)
    return kr


def ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else 0


def fecha(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d/%m %H:%M UTC")


CAMPOS_PERSONALES = r"phone|telefono|celular|name|nombre|first_name|last_name|full_name|push_name|contact_name|group_name|email|" \
                    r"address|direccion|body|text|texto|content|contenido|caption|message_text|document|dni|cpf"


def limpio(m, largo=400):
    """Un renglón de log para el Investigador: deja el mensaje de error y tapa los datos personales (campos de nombre,
    teléfono, email o texto de un mensaje, valores SQL entre comillas simples, emails, números largos y tokens)."""
    m = re.sub(rf'"({CAMPOS_PERSONALES})"\s*:\s*"(?:[^"\\]|\\.)*"', r'"\1":"…"', m, flags=re.I)
    m = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", m)
    m = re.sub(r"(?i)(bearer|token|secret|password|authorization)([\"': =]+)[^\s\"',}]+", r"\1\2<oculto>", m)
    m = re.sub(r"\b[A-Za-z0-9+/_-]{32,}\b", "<token>", m)
    m = re.sub(r"'[^'\n]{0,200}'", "'…'", m)
    m = re.sub(r"\d{7,}", "#", m)
    m = re.sub(r"\s+", " ", m).strip()
    return m[:largo] + ("…" if len(m) > largo else "")


def fragmento(titulo):
    """Un trozo literal y distintivo del mensaje de error para buscarlo en los logs (sin comillas ni barras)."""
    msg = titulo.split(": ", 1)[-1] if ": " in titulo else titulo
    trozos = re.findall(r"[\w .:=\[\]()/-]{20,}", msg.split(" (Connection:")[0])
    return max(trozos, key=len)[:80].strip() if trozos else ""


def logs_de(proyecto, titulo, ultimo):
    """Ocurrencias del error cerca del último evento y lo que hizo esa misma invocación (por aws_request_id)."""
    grupos, frag = list(LOGS.get(proyecto, ())), fragmento(titulo)
    if not grupos or not frag:
        return "(sin logs de servidor para este proyecto)" if not grupos else "(no encontré un texto distintivo para buscar en los logs)"
    q = f'fields @timestamp, @log, @message | filter @message like {json.dumps(frag)} | sort @timestamp desc | limit 6'
    filas, _ = aws.consulta(grupos, ultimo - VENTANA_LOGS_S, ultimo + 300, q, espera_s=120)
    if not filas:
        return f"(no aparece «{frag}» en {', '.join(grupos)} entre {fecha(ultimo - VENTANA_LOGS_S)} y {fecha(ultimo + 300)})"
    out = [f"Ocurrencias en CloudWatch (búsqueda «{frag}»):"]
    vistos = []
    for f in filas:
        out.append(f"- {f.get('@timestamp', '')[:19]} {f.get('@log', '').split(':', 1)[-1].replace('/aws/lambda/', '')}: {limpio(f.get('@message', ''))}")
        rid = re.search(r'"aws_request_id":"([0-9a-f-]{36})"', f.get("@message", ""))
        if rid and rid[1] not in vistos and len(vistos) < 2:
            vistos.append(rid[1])
    for rid in vistos:
        q2 = f'fields @timestamp, @message | filter @message like "{rid}" | sort @timestamp asc | limit 40'
        filas2, _ = aws.consulta(grupos, ultimo - VENTANA_LOGS_S - 300, ultimo + 600, q2, espera_s=120)
        out.append(f"Lo demás que hizo esa invocación ({len(filas2)} renglones):")
        out += [f"  {f.get('@timestamp', '')[11:23]} {limpio(f.get('@message', ''), 260)}" for f in filas2]
    return "\n".join(out)


def deploys_antes(repo, primero):
    # 28-nov: desde el corte (17-nov) el registro anota los deploys del monorepo como «Funnelchat:<app>»
    previos = [d for d in dl.leer() if d.get("repo") in (repo, f"Funnelchat:{repo}") and str(d.get("ambiente", "")).startswith("prod")
               and d.get("conclusion") == "success" and primero - 7 * 86400 < ts(d.get("fin")) <= primero]
    if not previos:
        return f"(no hay deploys de producción de {repo} en los 7 días antes del primer evento)"
    return "\n".join(f"- {d['fin'][:16]} UTC: {d['sha'][:9]} ({d.get('archivos', '?')} archivos"
                     + (f", migraciones: {', '.join(d['migraciones'][:4])}" if d.get("migraciones") else "") + ")"
                     for d in previos[-3:])


def evidencia(inc, i, ev):
    iid = inc["issue"]
    primero, ultimo = ts(i.get("firstSeen")), ts(i.get("lastSeen"))
    try:
        logs = logs_de(inc["proyecto"], i.get("title") or inc["titulo"], ultimo)
    except Exception as e:
        logs = f"(no pude leer CloudWatch: {str(e)[:150]})"
    texto = (f"Issue de Sentry {iid} (proyecto {inc['proyecto']}, repo {inc['repo']}): {i.get('title')}\n"
             f"Eventos en total: {i.get('count')} · usuarios: {i.get('userCount')} · primero: {fecha(primero)} · último: {fecha(ultimo)} · "
             f"estado: {i.get('status')}\nDónde (culprit): {i.get('culprit') or '-'}\n"
             f"Último evento, tags: {json.dumps(ev.get('tags'), ensure_ascii=False)}\nFrames del código propio:\n"
             + "\n".join(f"  {f}" for f in (ev.get("frames") or [])[-12:]) +
             f"\nDeploys de producción de {inc['repo']} antes del primer evento:\n{deploys_antes(inc['repo'], primero)}\n"
             f"{logs}\nPor qué el Centinela no lo vinculó a un deploy: {inc.get('razon') or '-'}")
    return texto


def desplegado(repo, texto):
    """El primer deploy de producción que ya trae el commit citado en `texto` (un sha), según el registro de deploys, o None."""
    m = re.search(r"\b[0-9a-f]{7,40}\b", texto or "")
    wt = RO / repo
    if not m or not (wt / ".git").exists():
        return None
    try:
        for d in (d for d in dl.leer() if d.get("repo") == repo and str(d.get("ambiente", "")).startswith("prod") and d.get("conclusion") == "success"):
            if subprocess.run(["git", "-C", str(wt), "merge-base", "--is-ancestor", m[0], d["sha"]], capture_output=True).returncode == 0:
                return d
    except Exception:
        return None
    return None


def datos_personales(txt, permitidos=()):
    emails = [e for e in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", txt) if not re.search(r"@(example|test)\.(com|org)$", e)]
    nums = [n for n in re.findall(r"(?<!\d)\d{10,15}(?!\d)", txt) if n not in permitidos and n.count("0") < 6]
    return emails + nums


def validar(iid):
    def v(d):
        if d.get("tipo") not in TIPOS:
            return "tipo debe ser " + "|".join(TIPOS)
        if d.get("confianza") not in ("alta", "media", "baja"):
            return "confianza debe ser alta|media|baja"
        if d["tipo"] == "codigo" and not d.get("ubicacion"):
            return "si el tipo es codigo, ubicacion tiene que decir dónde está el bug"
        if not isinstance(d.get("arreglo_en_main"), str):
            return "arreglo_en_main debe ser un texto (vacío si main no lo arregla)"
        pd = datos_personales(json.dumps(d, ensure_ascii=False), (iid,))
        return f"el reporte trae datos personales ({', '.join(pd[:3])}): quítalos o usa datos de ejemplo" if pd else ""
    return v


SENTRY_ACTIVO_F = HOME / "pipeline" / "state" / "sentry-activo.json"


def tomado_por_sentry_activo(iid):
    """18-nov (revisión de sentry-activo, hallazgo 12): la revisión activa de Sentry (~/pipeline/sentry-activo.py, cada 30
    min) ya tiene este issue de Sentry en su registro (issue en el monorepo, encargo, «cubierto», ruido o esperando a Juan):
    el Investigador no lo vuelve a trabajar. -> texto del motivo o ""."""
    try:
        items = (json.loads(SENTRY_ACTIVO_F.read_text()) or {}).get("items") or {}
    except Exception:
        return ""
    for clave, it in items.items():
        if not isinstance(it, dict) or str(iid) not in [str(g) for g in it.get("gids") or []]:
            continue
        iss = it.get("issue") if isinstance(it.get("issue"), dict) else {}
        return (f"ya lo tomó la revisión activa de Sentry ({clave}: {it.get('estado') or '?'}"
                + (f", issue #{iss.get('n')}" if iss.get("n") else "") + (f", encargo {it['encargo']}" if it.get("encargo") else "")
                + ")")
    return ""


def ya_trabajado(iid, repo):
    specs = fd.leer("specs").get("specs") or {}
    for k, s in specs.items():
        if k in (f"sentry:inv-{iid}", f"sentry:issue-{iid}") or iid in (s.get("body") or ""):
            return f"ya hay una spec ({k})"
    t = tomado_por_sentry_activo(iid)
    if t:
        return t
    # 18-nov: desde el corte (17-nov) los issues viven en el monorepo; el repo viejo se sigue mirando por los de antes
    for gh_repo in ("Funnelchat20/Funnelchat", f"Funnelchat20/{repo}"):
        r = subprocess.run(["gh", "search", "issues", iid, "--repo", gh_repo, "--state", "open", "--json", "url", "-L", "3"],
                           capture_output=True, text=True, timeout=60)
        urls = [x["url"] for x in json.loads(r.stdout or "[]")] if r.returncode == 0 else []
        if urls:
            return f"ya hay una issue abierta ({urls[0]})"
    return ""


def origen(inc):
    """Cómo se llama de dónde vino el incidente en los textos (28-nov: el QA sintético no es de Sentry)."""
    return "QA sintético (captura)" if inc.get("fuente") == "qa-sintetico" else "Sentry"


def texto_po(inc, i, d):
    lista = lambda xs: "\n".join(f"- {x}" for x in xs) if xs else "- (no aplica)"
    ubic = "\n".join(f"- `{u.get('archivo')}:{u.get('linea')}`: {u.get('por_que', '')}" for u in d.get("ubicacion") or [])
    return (f"Bug de producción investigado por el Investigador (mapa de agentes), sin volver a investigar.\n\n"
            f"{origen(inc)}: {i.get('permalink') or inc.get('link')} · {i.get('count')} eventos · {i.get('userCount')} usuarios · "
            f"primero {i.get('firstSeen', '')[:16]} · último {i.get('lastSeen', '')[:16]} UTC\nError: {i.get('title')}\n\n"
            f"Resumen: {d['resumen']}\n\nCausa raíz:\n{d['causa_raiz']}\n\nDónde:\n{ubic}\n\n"
            f"Qué tiene de distinto el caso que falla: {d.get('distinto_en_el_caso') or '-'}\n\nOcurrencias:\n{lista(d.get('ocurrencias'))}\n\n"
            f"Reproducción:\n{lista(d.get('reproduccion'))}\n\nFixture (datos inventados): {d.get('fixture') or '-'}\n\n"
            f"Test de regresión esperado (debe fallar sin el arreglo): {d.get('test_regresion') or '-'}\n\n"
            f"Criterios de aceptación:\n{lista(d.get('criterios_aceptacion'))}\n\nArreglo sugerido: {d.get('arreglo_sugerido') or '-'}\n\n"
            f"Confianza: {d['confianza']} ({d['por_que_confianza']})\nNo verificado:\n{lista(d.get('no_verificado'))}\n\n"
            "Qué se espera: una spec con el test de regresión de arriba y el arreglo mínimo. Si al leer el código la causa no se "
            "sostiene, decir por qué y devolverlo. Sin cambios de infraestructura ni migraciones.")


def con_usuarios():
    """Errores de producción con muchos usuarios afectados en 24 h (20-oct: el del chat con 93 usuarios no lo seguía nadie,
    porque no era un incidente sin deploy ni entraba en los 2 recurrentes por día del Centinela)."""
    try:
        import centinela
        repo_de = {p: r for r, ps in centinela.PROYECTOS.items() for p in ps}
        out = []
        for i in sentry.issues(query="is:unresolved", periodo="24h", orden="user", limite=15):
            slug = (i.get("project") or {}).get("slug", "")
            if int(i.get("userCount") or 0) >= MIN_USUARIOS and repo_de.get(slug):
                out.append({"fuente": "sentry-usuarios", "issue": str(i["id"]), "proyecto": slug, "repo": repo_de[slug],
                            "titulo": i.get("title") or "", "eventos": i.get("count"), "usuarios": int(i.get("userCount") or 0),
                            "link": i.get("permalink"), "razon": f"error de producción con {i.get('userCount')} usuarios en 24 h que nadie sigue"})
        return out
    except Exception as e:
        print("no pude leer los errores con usuarios:", str(e)[:150])
        return []


def incidentes(sentry_tambien=False):
    """El último registro de cada issue del Centinela (más, si se pide, los de Sentry con muchos usuarios), primero los que
    afectan a más usuarios y después los de más eventos."""
    por_issue = {}
    for l in INC_F.read_text().splitlines() if INC_F.exists() else []:
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if r.get("fuente") in ("sentry", "qa-sintetico") and r.get("issue"):
            por_issue[str(r["issue"])] = r
    # 28-nov: una caída del QA sintético se investiga mientras siga cayendo (su última línea no es «normalizado»)
    por_issue = {k: r for k, r in por_issue.items() if r.get("fuente") != "qa-sintetico" or r.get("estado") == "falla"}
    for r in con_usuarios() if sentry_tambien else []:
        por_issue.setdefault(r["issue"], r)
    # un flujo crítico caído en producción va primero: no tiene usuarios contados, pero le pasa a todos
    return sorted(por_issue.values(), key=lambda r: (r.get("fuente") != "qa-sintetico", -int(r.get("usuarios") or 0),
                                                     -int(r.get("eventos") or 0)))


def investigar(kr, inc):
    """Devuelve (reporte | None, issue, evidencia, motivo). Un motivo que empieza con «omitido» no gasta el cupo del día."""
    if inc.get("fuente") == "qa-sintetico":
        return investigar_qa(kr, inc)
    i = sentry.get(f"/organizations/{sentry.ORG}/issues/{inc['issue']}/")
    if i.get("status") != "unresolved" or time.time() - ts(i.get("lastSeen")) > INACTIVO_H * 3600:
        return None, i, "", f"omitido: estado {i.get('status')}, último evento {i.get('lastSeen', '')[:16]}"
    ev = sentry.ultimo_evento(inc["issue"])
    entorno = str((ev.get("tags") or {}).get("environment") or "")
    if entorno and entorno.lower() not in ENTORNOS_PROD:   # 20-oct: gastó el cupo del día en 3 incidentes de staging
        return None, i, "", f"omitido: environment={entorno}, no es producción"
    ev_txt = evidencia(inc, i, ev)
    d, raw = kr.agente_json(lambda p: kr.claude_read_only(str(RO), p, model="opus", effort="high"),
                            PROMPT.format(ro=RO, evidencia=ev_txt, tipos="|".join(TIPOS)), REQUERIDOS, validar(str(inc["issue"])))
    return d, i, ev_txt, "" if d else f"el reporte no fue válido dos veces: {(raw or '')[-200:]}"


def issue_qa(inc):
    """Lo que el resto del Investigador lee de un issue de Sentry, armado con la línea del QA sintético."""
    t = datetime.fromtimestamp(int(inc.get("ts") or time.time()), timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return {"title": inc.get("titulo"), "permalink": inc.get("link"), "count": inc.get("eventos"), "userCount": 0,
            "firstSeen": t, "lastSeen": t, "status": "unresolved", "culprit": f"QA sintético: flujo {inc.get('flujo')}"}


def evidencia_qa(inc):
    """La corrida del QA sintético que falló: pasos, errores de servidor y de la página, escrituras rechazadas, el guion del
    robot y los deploys de la app antes de la falla. Sin datos personales (limpio)."""
    sal = next((Path(p).parent for p in (inc.get("captura"), inc.get("video")) if p), None)
    r = {}
    try:
        r = json.loads((sal / "resultado.json").read_text()) if sal else {}
    except Exception:
        pass
    app = (inc.get("apps") or [inc.get("repo")])[0]
    pasos = "\n".join(f"  {'OK' if p.get('ok') else 'FALLA'} {p.get('nombre')}" + ("" if p.get("ok") else f": {limpio(str(p.get('error') or ''), 500)}")
                      for p in r.get("pasos") or []) or "  (no quedó el resultado de la corrida)"
    errores = "\n".join(f"  {limpio(str(e), 300)}" for e in (r.get("errores") or [])[:10]) or "  (ninguno)"
    guion = ""
    try:
        g = (sal / "guion.js").read_text() if sal else ""
        guion = g[g.find("// flujo:"):][:6000] if "// flujo:" in g else g[-6000:]
    except Exception:
        pass
    dep = inc.get("deploy") or {}
    t = int(inc.get("ts") or time.time())
    return (f"Flujo del QA sintético: {inc.get('flujo')} (apps: {', '.join(inc.get('apps') or [])})\n{inc.get('titulo')}\n"
            f"Paso que falla: {inc.get('paso')}\nError: {limpio(str(inc.get('error') or '-'), 600)}\n"
            f"Fallas seguidas: {inc.get('eventos')} · andaba hasta: {inc.get('ultimo_ok') or '-'} · captura: {inc.get('captura') or '-'} · "
            f"video: {inc.get('video') or '-'}\nPasos de la corrida que falló:\n{pasos}\n"
            f"Errores de servidor y de la página durante la prueba:\n{errores}\n"
            f"Último deploy de {app} según el QA: {dep.get('fin') or '-'} ({dep.get('sha') or '-'})\n"
            f"Deploys de producción de {app} antes de la falla:\n{deploys_antes(app, t)}\n"
            f"Guion del robot (lo que hace, paso a paso):\n{guion or '(no quedó)'}\n"
            f"Por qué es un incidente: {inc.get('razon') or '-'}")


def investigar_qa(kr, inc):
    """Una caída del QA sintético: la evidencia sale de la corrida que falló, no de Sentry."""
    i = issue_qa(inc)
    ev_txt = evidencia_qa(inc)
    d, raw = kr.agente_json(lambda p: kr.claude_read_only(str(RO), p, model="opus", effort="high"),
                            PROMPT_QA.format(ro=RO, evidencia=ev_txt, tipos="|".join(TIPOS)), REQUERIDOS, validar(str(inc["issue"])))
    return d, i, ev_txt, "" if d else f"el reporte no fue válido dos veces: {(raw or '')[-200:]}"


def avisar(texto, mencion=False):
    try:
        ch = json.loads((ST / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto, mention=fd.leer("specs").get("approver") if mencion else None)
    except Exception as e:
        print("no pude avisar:", e)


def main():
    if PROBAR:
        i = sys.argv.index("--probar") + 1
        iid = sys.argv[i] if i < len(sys.argv) else ""
        inc = next((r for r in incidentes(sentry_tambien=True) if str(r["issue"]) == iid), None)
        if not inc:
            print("uso: investigador.py --probar <issue de Sentry que esté en incidentes.jsonl>")
            return
        d, issue, ev_txt, motivo = investigar(runner(), inc)
        print("===== EVIDENCIA\n" + ev_txt + "\n===== REPORTE")
        print(json.dumps(d, ensure_ascii=False, indent=1) if d else motivo)
        if d:
            print("===== AL PO\n" + texto_po(inc, issue, d))
        return
    if (ST / "stop-all").exists():
        return
    lock = open(ST / "investigador.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    est = json.loads(EST_F.read_text()) if EST_F.exists() else {"hechos": {}}
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dia = est.get("dia") if (est.get("dia") or {}).get("fecha") == hoy else {"fecha": hoy, "investigados": 0, "lanzados": 0}
    est["dia"] = dia
    if dia["investigados"] >= INVESTIGA_DIA:
        guardar(est)
        return
    kr = None
    # los que se saltan (ya trabajados, de staging o inactivos) no gastan cupo: se sigue con el próximo, hasta MAX_SALTOS por corrida
    for pendiente in [r for r in incidentes(sentry_tambien=True) if str(r["issue"]) not in est["hechos"]][:MAX_SALTOS]:
        kr = kr or runner()
        if investigar_uno(kr, est, dia, pendiente):
            break
    guardar(est)


def guardar(est):
    t = EST_F.with_suffix(".tmp")
    t.write_text(json.dumps(est, ensure_ascii=False, indent=1))
    t.replace(EST_F)


def investigar_uno(kr, est, dia, pendiente):
    """Investiga un pendiente y lo registra en est["hechos"]. Devuelve True si gastó una investigación del día."""
    iid, repo = str(pendiente["issue"]), pendiente["repo"]
    hecho = {"ts": int(time.time()), "titulo": pendiente["titulo"][:160], "repo": repo, "fuente": pendiente.get("fuente")}
    gasto = False
    previo = ya_trabajado(iid, repo)
    if previo:
        hecho.update(destino="ninguno", motivo=previo)
    else:
        try:
            d, issue, ev_txt, motivo = investigar(kr, pendiente)
        except Exception as e:
            d, issue, ev_txt, motivo = None, {}, "", f"falló la investigación: {type(e).__name__}: {str(e)[:200]}"
        gasto = not motivo.startswith("omitido")
        if gasto:
            dia["investigados"] += 1
        REP_D.mkdir(parents=True, exist_ok=True)
        (REP_D / f"{iid}.json").write_text(json.dumps({"incidente": pendiente, "evidencia": ev_txt, "reporte": d, "motivo": motivo},
                                                       ensure_ascii=False, indent=1))
        if not d:
            hecho.update(destino="ninguno", motivo=motivo)
        elif d["arreglo_en_main"].strip():   # 19-oct, primera prueba: el arreglo ya estaba en main y faltaba que llegue a producción
            dep = desplegado(d.get("repo") or repo, d["arreglo_en_main"])
            if dep and ts(issue.get("lastSeen")) < ts(dep.get("fin")):
                estado, mencion = (f"ya está en producción desde el {dep['fin'][:16]} UTC ({dep.get('ref') or dep['sha'][:9]}) y Sentry no "
                                   "lo volvió a ver: se puede resolver el issue en Sentry"), False
            elif dep:
                estado, mencion = (f"está en producción desde el {dep['fin'][:16]} UTC, pero Sentry lo siguió viendo después: el arreglo "
                                   "no alcanza"), True
            else:
                estado, mencion = "no encontré ese arreglo en un deploy de producción: falta que llegue", d["confianza"] == "alta"
            hecho.update(destino="juan", tipo=d["tipo"], confianza=d["confianza"], motivo=f"ya arreglado en main: {d['arreglo_en_main'][:120]}")
            kr.traza("investigador", "juan", "ya arreglado en main", issue=iid)
            avisar(f"🔎 **Investigador** · {d['resumen'][:220]}\nYa está arreglado en main ({d['arreglo_en_main'][:160]}); {estado}. "
                   f"Confianza {d['confianza']}.\n{origen(pendiente)}: {issue.get('permalink') or pendiente.get('link')} · reporte completo en "
                   f"state/investigador/{iid}.json", mencion=mencion)
        elif d["tipo"] == "codigo" and d["confianza"] in ("alta", "media") and dia["lanzados"] < LANZA_DIA:
            import lanzar_sentry
            key, cid = lanzar_sentry.lanzar(f"inv-{iid}", f"{d.get('repo') or repo}: {d['resumen'][:70]}", texto_po(pendiente, issue, d),
                                            d.get("repo") or repo)
            dia["lanzados"] += 1
            hecho.update(destino="po", spec=key, tarjeta=cid, tipo=d["tipo"], confianza=d["confianza"])
            kr.traza("investigador", "po", "bug report", issue=iid, spec=key)
            avisar(f"🔎 **Investigador** · {d['resumen'][:160]} ({origen(pendiente)} {issue.get('count')} eventos) → al PO como spec ({cid}). "
                   f"Confianza {d['confianza']}. {issue.get('permalink') or pendiente.get('link')}")
        else:
            para_juan = d["tipo"] in ("infraestructura", "migracion") and d["confianza"] != "baja"
            motivo = ("ya se lanzaron los del día" if d["tipo"] == "codigo" and d["confianza"] != "baja" else
                      f"tipo {d['tipo']}, confianza {d['confianza']}")
            hecho.update(destino="juan" if para_juan else "infra", tipo=d["tipo"], confianza=d["confianza"], motivo=motivo)
            kr.traza("investigador", "juan", f"bug report ({d['tipo']})", issue=iid)
            ubic = "; ".join(f"{u.get('archivo')}:{u.get('linea')}" for u in (d.get("ubicacion") or [])[:2])
            avisar(f"🔎 **Investigador** · {d['resumen'][:160]}\nTipo: **{d['tipo']}** · confianza {d['confianza']} · {motivo}.\n"
                   f"Causa: {d['causa_raiz'][:700]}" + (f"\nDónde: {ubic}" if ubic else "") +
                   f"\n{origen(pendiente)}: {issue.get('permalink') or pendiente.get('link')} · reporte completo en state/investigador/{iid}.json",
                   mencion=para_juan)
        try:
            import hallazgo
            if d:
                hallazgo.anotar("investigador", d["resumen"][:120], f"{d['tipo']} · confianza {d['confianza']} · {d['causa_raiz'][:900]}",
                                hecho.get("destino", ""), "Error de producción investigado")
        except Exception:
            pass
    est["hechos"][iid] = hecho
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), iid, hecho.get("destino"), hecho.get("motivo") or hecho.get("spec") or "")
    return gasto


if __name__ == "__main__":
    main()
