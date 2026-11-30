#!/usr/bin/env python3
"""Vigilante de #pedidos-fischer (cron sin LLM, cada 2 min).

- Un mensaje nuevo de un usuario autorizado = un pedido: abre un hilo, avisa que lo recibió y crea la
  tarjeta de triaje "[pedido-N] ..." (la toma kiro-runner: Claude decide repo, alcance y riesgo).
- Si Fischer pidió una aclaración, la respuesta del usuario en el hilo vuelve a disparar el triaje.
- Cuando el PR está listo, espera la reacción de Juan en el mensaje de aprobación: ✅ mergea (--admin) y
  sigue el deploy; ❌ cierra el PR. Nadie más puede aprobar.
- Si la tarjeta se bloquea, lo cuenta en el hilo.
Usuarios autorizados y aprobador en ~/pipeline/state/pedidos.json (users / approver).

Specs del Product Owner (#specs-fischer, estado en ~/pipeline/state/specs.json):
- ✅ de Juan en el mensaje de aprobación: crea la tarjeta [repo#N] para programar, con la SPEC APROBADA arriba del cuerpo.
- ❌ de Juan: la spec queda descartada y github-watch no vuelve a tomar el issue.
- Una respuesta de Juan en el hilo: vuelve a correr el PO con esa nota.
- Si la tarjeta del PO se bloquea, lo cuenta en el hilo (o en el canal si aún no hay hilo).

Bandeja de DMs (16-nov, B104; dm_bandeja.py): lee las respuestas por DM, contesta dudas simples con datos, le pasa a Juan lo
que necesita una decisión suya y le escribe al autor de una spec que lleva más de un día en «aclarar».
"""
import json, os, re, subprocess, sys, time
from contextlib import contextmanager
from pathlib import Path

import pwd  # noqa: E402

# El cron puede correr el script desde otra carpeta y con otro HOME: rutas fijas del usuario hermes.
HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
import fischer_discord as fd  # noqa: E402
# 17-nov (plan v3 §2.1 y §4.7): apps cortadas al monorepo (apps_mono.py). Sin el módulo, toda regla cortada (CORTADAS_SIN_AM)
# queda en pausa: una spec aprobada de esas apps pasa a «pausada_mono» y ningún PR del monorepo se mergea por acá.
try:
    import apps_mono as am  # noqa: E402
except Exception:
    am = None
MONO = "Funnelchat20/Funnelchat"
CORTADAS_SIN_AM = {"accounts", "conversations", "communities", "super-agents", "nova", "stats", "wha-link", "wapi-go",
                   "webhook-service", "frontend-library", "platform-gate", "wapi-gateway"}   # = apps_mono.RESPALDO (las 12 cortadas desde el PR #310; revisión 17-nov)
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}


def _regla(x):
    """17-nov (plan v3 §4.7): la regla de una spec, tarea o pedido (am.regla_spec): x["regla"], la de x["app"] si x["repo"] es
    Funnelchat, o x["repo"]."""
    if am is not None:
        try:
            return am.regla_spec(x)
        except Exception:
            pass
    if x.get("regla"):
        return x["regla"]
    if x.get("repo") == "Funnelchat" and x.get("app"):
        return {"whalinks": "wha-link"}.get(x["app"], x["app"])
    return x.get("repo")


def _cortada(regla):
    if not regla:
        return False
    if am is None:
        return regla in CORTADAS_SIN_AM
    try:
        return bool(am.cortada(regla))
    except Exception:
        return regla in CORTADAS_SIN_AM
OK, NO = "✅", "❌"
WS_TRIAJE = HOME / "repos" / "ro"


# 7-nov (B89): segundos de cada paso, espera y uso del lock de specs y llamadas lentas de cada pasada, en
# state/pedidos-tiempos.jsonl (una línea por pasada; al pasar de 2 MB se rota a .1, así no ocupa más de ~4 MB).
TIEMPOS_F = HOME / "pipeline" / "state" / "pedidos-tiempos.jsonl"
TIEMPOS_MAX = 2_000_000
_MED = {"pasos": {}, "lock_specs": {"espera": 0.0, "tenido": 0.0, "max_tenido": 0.0, "veces": 0, "leer": 0.0},
        "llamadas": {}, "specs": {}}


def _cuenta(clave, grupo="llamadas"):
    _MED[grupo][clave] = _MED[grupo].get(clave, 0) + 1


def sh(*a, inp=None):
    _cuenta(f"kanban_{a[2]}" if a[:2] == ("hermes", "kanban") and len(a) > 2 else a[0])   # 7-nov (B89): medición
    r = subprocess.run(a, input=inp, capture_output=True, text=True, env=ENV)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def card(title, body, key, priority=7):
    rc, out = sh("hermes", "kanban", "create", title, "--assignee", "kiro-coder", "--workspace", f"dir:{WS_TRIAJE}",
                 "--body-file", "-", "--idempotency-key", key, "--max-runtime", "3h", "--priority", str(priority), "--json", inp=body)
    try:
        d = json.loads(out[out.find("{"):])
        return d.get("id") or d.get("task_id") or (d.get("task") or {}).get("id")
    except Exception:
        return None


ADJUNTOS = HOME / "repos" / "ro" / "_adjuntos"   # dentro de la carpeta del triaje: Claude las abre con Read


LEIBLES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".md", ".markdown", ".txt", ".csv", ".json", ".yaml", ".yml", ".html")


def _docx_a_texto(f):
    """Word (.docx) -> .txt al lado (un .docx es un zip con XML): Claude lee el texto."""
    import zipfile
    xml = zipfile.ZipFile(f).read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    txt = re.sub(r"<[^>]+>", "", xml)
    out = f.with_suffix(".txt")
    out.write_text(re.sub(r"\n{3,}", "\n\n", txt).strip())
    return out


def bajar_adjuntos(n, msg):
    """Guarda los adjuntos de un mensaje (imágenes, PDF, texto/markdown, Word) para que el triaje y el programador los
    lean con Read. Devuelve las rutas; los formatos que no se pueden leer se anotan como tales."""
    import urllib.request
    rutas = []
    for a in msg.get("attachments") or []:
        nombre = a.get("filename") or "adjunto"
        ext = Path(nombre).suffix.lower()
        tipo = a.get("content_type") or ""
        if a.get("size", 0) > 15_000_000 or not (tipo.startswith(("image/", "text/")) or ext in LEIBLES + (".docx",)):
            rutas.append(f"(adjunto no legible por Fischer: {nombre}; pídele a la persona que lo mande como PDF, imagen o texto)")
            continue
        d = ADJUNTOS / f"pedido-{n}"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{msg['id']}-{re.sub(r'[^\w.-]', '_', a['filename'])}"
        req = urllib.request.Request(a["url"], headers={"User-Agent": "fischer-pedidos"})
        f.write_bytes(urllib.request.urlopen(req, timeout=60).read())
        if ext == ".docx":
            try:
                f = _docx_a_texto(f)
            except Exception:
                rutas.append(f"(no pude leer el Word {nombre}; pídele que lo mande como PDF)")
                continue
        rutas.append(str(f))
    return rutas


def triaje_body(n, p, st):
    nombre = st["users"].get(p["user"], p["user"])
    capturas = "".join(f"- {c}\n" for c in p.get("adjuntos") or [])
    return f"""MODO PEDIDO-TRIAJE
Pedido {n} de {nombre} (Discord), hilo {p['thread']}.
Lo que pide (textual, incluidas las aclaraciones):
{p['text']}
""" + (f"""ADJUNTOS (ábrelos con Read antes de buscar; las capturas muestran exactamente lo que la persona ve y los documentos
traen el detalle de lo que pide):
{capturas}""" if capturas else "")


def _registrar_hilo(*a):
    """26-nov (Jerry sin Discord): anota la clave de un hilo abierto con la API (pedido:<n>, reunion:<id>, spec:req:<id>) para
    el diario de novedades de la Torre. Nunca rompe la pasada."""
    try:
        fd.registrar_hilo(*a)
    except Exception:
        pass


def _norm(x):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (x or "").lower()) if unicodedata.category(c) != "Mn")


def invitados(st, out):
    """Personas invitadas por nombre (st["invitados"]): cuando entran al servidor, se autorizan solas. Si el nombre
    coincide con más de una persona, no autoriza a nadie y le pregunta a Juan."""
    pend = st.get("invitados") or {}
    if not pend:
        return
    guild = fd.api("GET", f"/channels/{st['channel']}")["guild_id"]
    for nombre, info in list(pend.items()):
        partes = _norm(nombre).split()
        ms = fd.api("GET", f"/guilds/{guild}/members/search?query={urllib_quote(nombre.split()[0])}&limit=20")
        hits = [m for m in ms if not m["user"].get("bot") and m["user"]["id"] not in st["users"] and all(
            p in _norm(" ".join(filter(None, [m["user"].get("username"), m["user"].get("global_name"), m.get("nick")]))) for p in partes)]
        if len(hits) == 1:
            u = hits[0]["user"]
            st["users"][u["id"]] = nombre
            pend.pop(nombre)
            fd.post(st["channel"], f"<@{u['id']}>, ya puedes pedirme cosas acá: escribe lo que necesitas (por ejemplo, cambiar un "
                    "texto o un ajuste chico) y te abro un hilo. Juan aprueba cada cambio antes de que salga.", mention=u["id"])
            out.append(f"autorizado: {nombre} ({u.get('username')})")
        elif len(hits) > 1 and not info.get("avisado"):
            info["avisado"] = True
            fd.post(st["channel"], f"Hay {len(hits)} personas que coinciden con «{nombre}»: "
                    + ", ".join(h["user"].get("username") for h in hits) + ". Juan, dime cuál autorizo.", mention=st["approver"])


AGRUPAR_S, ESPERA_S = 120, 45   # mensajes seguidos (texto + archivo suelen llegar separados) = un solo pedido


def _ts_msg(m):
    from datetime import datetime
    return datetime.fromisoformat(m["timestamp"]).timestamp()


def nuevos_mensajes(st, out):
    ch = st["channel"]
    q = f"?limit=50" + (f"&after={st['last_id']}" if st.get("last_id") else "")
    msgs = sorted(fd.api("GET", f"/channels/{ch}/messages{q}"), key=lambda m: int(m["id"]))
    i = 0
    while i < len(msgs):
        m = msgs[i]
        a = m["author"]
        if a.get("bot") or m.get("type") not in (0, 19):
            st["last_id"] = m["id"]; i += 1
            continue
        if a["id"] not in st["users"]:
            if a["id"] != st.get("approver"):
                fd.api("PUT", f"/channels/{ch}/messages/{m['id']}/reactions/%F0%9F%9A%AB/@me")  # 🚫
            st["last_id"] = m["id"]; i += 1
            continue
        # junta los mensajes seguidos de la misma persona (≤ 2 min del primero, sin otro autor en el medio)
        grupo = [m]
        while i + len(grupo) < len(msgs) and msgs[i + len(grupo)]["author"]["id"] == a["id"] \
                and _ts_msg(msgs[i + len(grupo)]) - _ts_msg(m) <= AGRUPAR_S:
            grupo.append(msgs[i + len(grupo)])
        if time.time() - _ts_msg(grupo[-1]) < ESPERA_S and time.time() - _ts_msg(m) < AGRUPAR_S:
            break   # puede estar por llegar el resto (p. ej. el archivo): se toma en la próxima pasada
        i += len(grupo)
        st["last_id"] = grupo[-1]["id"]
        texto = "\n".join((g.get("content") or "").strip() for g in grupo if (g.get("content") or "").strip()) \
            or ("(solo envió adjuntos)" if any(g.get("attachments") for g in grupo) else "")
        if not texto:
            continue
        st["seq"] += 1
        n = st["seq"]
        th = fd.api("POST", f"/channels/{ch}/messages/{m['id']}/threads",
                    {"name": f"Pedido {n}: {re.sub(r'\s+', ' ', texto)[:80]}", "auto_archive_duration": 1440})
        p = {"msg": m["id"], "thread": th["id"], "user": a["id"], "text": texto, "status": "triaje",
             "at": int(time.time()), "visto": m["id"]}
        _registrar_hilo(th["id"], "pedidos-fischer", f"pedido:{n}", f"Pedido {n}")   # 26-nov: el hilo en el diario de la Torre
        try:
            p["adjuntos"] = [r for g in grupo for r in bajar_adjuntos(n, g)]
        except Exception as e:
            out.append(f"pedido {n}: no pude bajar los adjuntos ({str(e)[:100]})")
        st["pedidos"][str(n)] = p
        p["card"] = card(f"[pedido-{n}] {re.sub(r'\s+', ' ', texto)[:90]}", triaje_body(n, p, st), f"pedido-{n}-triaje")
        fd.post(th["id"], f"Recibido (pedido {n}). Reviso qué hay que tocar y si es un cambio chico; te cuento acá.")
        out.append(f"pedido {n} de {st['users'][a['id']]}: {texto[:80]}")
        try:
            fd.dm(st["approver"], f"**{st['users'][a['id']]}** pidió algo en #pedidos-fischer (pedido {n}):\n> {texto[:600]}\n"
                  f"Lo estoy analizando; cuando el cambio esté listo te escribo acá para que lo apruebes. "
                  f"{fd.enlace(m.get('guild_id') or _guild(st), th['id'])}")
        except Exception as e:
            out.append(f"pedido {n}: no pude avisar por DM ({str(e)[:100]})")


EN_CURSO = ("implementando", "aprobar", "desplegando", "mergeado", "en_produccion", "trabado")


def ajustes(st, out):
    """Si quien pidió escribe en el hilo de un pedido que ya está en marcha, no se pierde: es un AJUSTE, un pedido nuevo
    (mismo hilo) que pasa por triaje, aprobación y deploy sin interrumpir al anterior."""
    for n, p in list(st["pedidos"].items()):
        if p.get("status") not in EN_CURSO or not p.get("thread"):
            continue
        msgs = fd.api("GET", f"/channels/{p['thread']}/messages?limit=50&after={p.get('visto_ajustes') or p.get('visto') or p['thread']}")
        if msgs:
            p["visto_ajustes"] = max(msgs, key=lambda m: int(m["id"]))["id"]
        for m in sorted(msgs, key=lambda m: int(m["id"])):
            if m["author"]["id"] != p.get("user") or not ((m.get("content") or "").strip() or m.get("attachments")):
                continue
            st["seq"] += 1
            k = st["seq"]
            texto = (m.get("content") or "").strip() or "(solo envió un adjunto)"
            q = {"msg": m["id"], "thread": p["thread"], "user": p["user"], "status": "triaje", "at": int(time.time()),
                 "visto": m["id"], "ajuste_de": n,
                 "text": f"AJUSTE al pedido {n} (que ya está {p['status']}). Pedido original: {p.get('text', '')[:600]}\n\nAjuste: {texto}"}
            try:
                q["adjuntos"] = bajar_adjuntos(k, m)
            except Exception:
                pass
            st["pedidos"][str(k)] = q
            q["card"] = card(f"[pedido-{k}] ajuste de pedido {n}: {re.sub(r'\s+', ' ', texto)[:70]}", triaje_body(str(k), q, st),
                             f"pedido-{k}-triaje")
            fd.post(p["thread"], f"Lo tomo como un ajuste (pedido {k}); el pedido {n} sigue su curso. Te cuento acá.")
            try:
                fd.dm(st["approver"], f"**{st['users'].get(p['user'], p['user'])}** pidió un ajuste al pedido {n} (pedido {k}):\n> {texto[:400]}")
            except Exception:
                pass
            out.append(f"pedido {k}: ajuste del pedido {n}")


def aclaraciones(st, out):
    for n, p in st["pedidos"].items():
        if p.get("status") != "aclarar":
            continue
        msgs = fd.api("GET", f"/channels/{p['thread']}/messages?limit=50&after={p.get('visto', p['thread'])}")
        resp = [m for m in sorted(msgs, key=lambda m: int(m["id"])) if m["author"]["id"] == p["user"]
                and (m.get("content") or m.get("attachments"))]
        if msgs:
            p["visto"] = max(msgs, key=lambda m: int(m["id"]))["id"]
        if not resp:
            continue
        p["text"] += "\n\nAclaración: " + "\n".join(m["content"] for m in resp)
        for m in resp:
            try:
                p.setdefault("adjuntos", []).extend(bajar_adjuntos(n, m))
            except Exception:
                pass
        p["status"] = "triaje"
        p["card"] = card(f"[pedido-{n}] {re.sub(r'\s+', ' ', p['text'])[:90]}", triaje_body(n, p, st),
                         f"pedido-{n}-triaje-{p['visto']}")
        fd.post(p["thread"], "Gracias, con eso lo retomo.")
        out.append(f"pedido {n}: aclaración recibida")


def reaccionaron(p, emoji, quien):
    """La reacción del aprobador vale en el mensaje de aprobación del hilo o en el DM que le mandó Fischer."""
    lugares = [(p.get("thread"), p.get("approval_msg")), (p.get("dm_canal"), p.get("dm_msg"))]
    for ch, msg in lugares:
        if not (ch and msg):
            continue
        try:
            us = fd.api("GET", f"/channels/{ch}/messages/{msg}/reactions/{urllib_quote(emoji)}")
        except RuntimeError:
            continue
        if any(u["id"] == quien for u in us):
            return True
    return False


_GUILD = []


def _guild(st):
    if not _GUILD:
        _GUILD.append(fd.api("GET", f"/channels/{st['channel']}")["guild_id"])
    return _GUILD[0]


def dm_aprobacion(st, out):
    """Cuando un pedido queda listo para aprobar, se lo manda a Juan por DM con ✅/❌ (vale reaccionar ahí)."""
    for n, p in st["pedidos"].items():
        if p.get("status") != "aprobar" or not p.get("approval_msg") or p.get("dm_msg"):
            continue
        quien = st["users"].get(p.get("user"), p.get("user"))
        try:
            m = fd.dm(st["approver"], f"**Pedido {n} de {quien} listo para aprobar**\n> {p.get('text', '')[:400]}\n"
                      f"PR: {p.get('pr', '-')}\nDetalle y antes/después: {fd.enlace(_guild(st), p['thread'], p['approval_msg'])}\n"
                      "✅ lo mergeo y se despliega · ❌ lo descarto (puedes reaccionar acá mismo).")
            fd.reaccionar(m["channel_id"], m["id"], OK)
            fd.reaccionar(m["channel_id"], m["id"], NO)
            p.update(dm_canal=m["channel_id"], dm_msg=m["id"])
            out.append(f"pedido {n}: aviso de aprobación por DM")
        except Exception as e:
            out.append(f"pedido {n}: no pude mandar el DM ({str(e)[:100]})")


def urllib_quote(s):
    from urllib.parse import quote
    return quote(s)


def aprobaciones(st, out):
    for n, p in st["pedidos"].items():
        if p.get("status") != "aprobar" or not p.get("approval_msg"):
            continue
        repo, pr = p["repo_full"], p["pr"].rsplit("/", 1)[1]
        if reaccionaron(p, OK, st["approver"]):
            import deploy_ledger
            corriendo = deploy_ledger.en_curso(repo.split("/")[-1])
            if corriendo:   # cola de merges: no se mergea mientras el repo está desplegando (choque de TOOL_REGISTRY)
                if not p.get("aviso_cola"):
                    fd.post(p["thread"], f"Aprobado. Espero a que termine el deploy en curso ({corriendo[0]}) y lo mergeo.")
                    p["aviso_cola"] = True
                continue
            sh("gh", "pr", "ready", pr, "-R", repo)
            rc, o = sh("gh", "pr", "merge", pr, "-R", repo, "--merge", "--admin", "--match-head-commit", p["sha"])
            if rc != 0:
                fd.post(p["thread"], f"No pude mergear el PR: {o.strip()[-300:]}")
                p["status"] = "trabado"
                continue
            rc, mc = sh("gh", "pr", "view", pr, "-R", repo, "--json", "mergeCommit", "--jq", ".mergeCommit.oid")
            p.update(status="mergeado", merge=mc.strip(), merged_at=int(time.time()))
            if _regla(p) in ("frontend-library", "conversations", "accounts", "communities", "super-agents"):   # 17-nov: por la regla
                # salida a producción automática (decisión de Juan 13-oct): la hace el runner en una tarjeta propia
                p["release_card"] = card(f"[pedido-{n}] release a producción", "MODO PEDIDO-RELEASE\n", f"pedido-{n}-release")
                p.update(status="desplegando", deploy_avisado=True)
                fd.post(p["thread"], "Aprobado y mergeado. Ahora hago la release y lo despliego a producción; te cuento acá.")
            else:
                fd.post(p["thread"], "Aprobado y mergeado. Sigo el despliegue y aviso acá cuando termine.")
            out.append(f"pedido {n}: mergeado {p['pr']}")
        elif reaccionaron(p, NO, st["approver"]):
            sh("gh", "pr", "close", pr, "-R", repo, "--delete-branch", "--comment", "Descartado en Discord.")
            p["status"] = "descartado"
            fd.post(p["thread"], "Descartado: no se aplica este cambio.")
            out.append(f"pedido {n}: descartado")


LIBRERIAS = {"Funnelchat20/frontend-library"}   # no se despliegan al mergear: se publican con un tag de release


def despliegues(st, out):
    for n, p in st["pedidos"].items():
        if p.get("status") != "mergeado" or p.get("deploy_avisado") or not p.get("merge"):
            continue
        if p["repo_full"] in LIBRERIAS:
            fd.post(p["thread"], "Quedó mergeado en la librería de componentes. Para que lo veas en la plataforma falta que "
                    "publiquen una versión nueva de la librería y la actualicen en las apps; te aviso acá cuando eso pase.")
            fd.dm(st["approver"], f"Pedido {n} mergeado en {p['repo_full']}: falta publicar una versión (release) y actualizarla "
                  "en las apps para que se vea.")
            p["deploy_avisado"], p["esperando_release"] = True, True
            out.append(f"pedido {n}: mergeado en librería, falta release")
            continue
        rc, o = sh("gh", "run", "list", "-R", p["repo_full"], "--branch", "main", "--limit", "15",
                   "--json", "name,status,conclusion,headSha")
        try:
            runs = [r for r in json.loads(o) if r["headSha"] == p["merge"] and not r["name"].startswith("Notion")]
        except Exception:
            continue
        espera = time.time() - p["merged_at"]
        if runs and all(r["status"] == "completed" for r in runs) and espera > 120:
            malos = [r["name"] for r in runs if r["conclusion"] not in ("success", "skipped")]
            fd.post(p["thread"], ("Desplegado." if not malos else f"El despliegue falló en: {', '.join(malos)}. Lo revisa Juan."),
                    mention=None if not malos else st["approver"])
            p["deploy_avisado"] = True
            out.append(f"pedido {n}: deploy {'OK' if not malos else 'FALLÓ'}")
        elif not runs and espera > 1800:
            fd.post(p["thread"], "Mergeado. Este repo no tiene un despliegue automático que yo vea: sale en el próximo deploy.")
            p["deploy_avisado"] = True


def releases(st, out):
    """Pedidos mergeados en una librería: avisa cuando sale una release que incluye el commit."""
    for n, p in st["pedidos"].items():
        if not p.get("esperando_release"):
            continue
        rc, o = sh("gh", "release", "list", "-R", p["repo_full"], "--limit", "6", "--json", "tagName,publishedAt,isPrerelease")
        try:
            rels = sorted(json.loads(o), key=lambda r: r["publishedAt"])
        except Exception:
            continue
        for r in rels:
            if r["publishedAt"] < time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(p.get("merged_at", 0))):
                continue
            rc, c = sh("gh", "api", f"repos/{p['repo_full']}/compare/{p['merge']}...{r['tagName']}", "--jq", ".status")
            if c.strip() in ("ahead", "identical"):   # la release contiene el commit del pedido
                beta = " (beta)" if r.get("isPrerelease") else ""
                fd.post(p["thread"], f"Tu cambio salió en la versión {r['tagName']}{beta} de la librería. Lo vas a ver en la "
                        "plataforma cuando las apps actualicen a esa versión.")
                fd.dm(st["approver"], f"Pedido {n}: salió en {p['repo_full']} {r['tagName']}{beta}; falta actualizarla en las apps.")
                if not r.get("isPrerelease"):
                    p["esperando_release"] = False
                out.append(f"pedido {n}: release {r['tagName']}{beta}")
                break


# 17-nov (plan v3 §2.3 e, S3): patrón único de migraciones en los 6 lugares; ve también alembic_postgres/versions de super-agents
MIGR_RE = re.compile(r"(^|/)(database/migrations|alembic[^/]*/versions|migrations)/")


def tareas_req(st, out):
    """Tareas de un REQ escalado desde un pedido: deploy automático de lo que no tiene riesgo; PR con explicación de lo que sí."""
    if not (HOME / "pipeline" / "state" / "tareas-req-on").exists():
        return   # se activa después de reiniciar el runner con release_flow por tarea
    specs = (fd.leer("specs").get("specs") or {})
    for k, s in specs.items():
        if not k.startswith("pedido:") or s.get("status") != "aprobada":
            continue
        n = k.split(":", 1)[1]
        p = st["pedidos"].get(n)
        if not p:
            continue
        hechas = p.setdefault("tareas_req", {})
        tareas, cards = s.get("tareas") or [], s.get("impl_cards") or []
        for i, cid in enumerate(cards):
            if hechas.get(cid) in ("desplegando", "en_produccion", "revision_humana", "trabada", "sin_pr"):
                continue
            rc, o = sh("hermes", "kanban", "show", cid, "--json")
            try:
                t = json.loads(o).get("task", {})
            except Exception:
                continue
            repo = _regla(tareas[i]) if i < len(tareas) else "?"   # 17-nov (plan v3 §4.7): la regla de la tarea
            parte = f"la parte {i + 1} de {len(cards)} ({repo}: {tareas[i]['titulo'][:70] if i < len(tareas) else ''})"
            if t.get("status") in ("blocked", "triage"):
                motivo = re.sub(r"^\[kiro-runner\]\s*", "", re.sub(r"\s+", " ", t.get("last_failure_error") or "")).strip()[:250]
                fd.post(p["thread"], f"Se me trabó {parte}. Juan lo revisa.")
                fd.dm(st["approver"], f"Pedido {n}: se trabó {parte}: {motivo or 'ver tarjeta ' + cid}")
                hechas[cid] = "trabada"
                continue
            if t.get("status") != "done":
                continue
            m = re.search(r"https://github\.com/(\S+?)/pull/(\d+)", t.get("result") or "")
            if not m:
                fd.post(p["thread"], f"Terminé {parte}, pero no quedó un PR: Juan lo revisa.")
                hechas[cid] = "sin_pr"
                continue
            repo_full, num, url = m.group(1), m.group(2), m.group(0)
            rc, o = sh("gh", "pr", "view", num, "-R", repo_full, "--json", "files", "--jq", "[.files[].path]")
            archivos = json.loads(o or "[]") if rc == 0 else []
            migs = [f for f in archivos if MIGR_RE.search(f)]
            try:
                gk = json.loads((HOME / "pipeline" / "state" / "gatekeeper" / f"{cid}.json").read_text())
            except Exception:
                gk = {}
            riesgo = []
            # 17-nov (plan v3 §2.3 d, S4): ningún PR del monorepo se mergea por este camino (--admin sin persona). El freno por
            # nombre de repo de abajo no lo veía: el repo es «Funnelchat» para todas las apps, wapi-go incluida.
            if repo_full.lower() == MONO.lower():
                riesgo.append("monorepo: lo revisa Juan")
            # 22-oct (revisión al sumar wha-link): este camino mergea con --admin sin persona. wha-link (redirector público) y
            # wapi/wapi-gateway (críticos) entran como tareas de un REQ por FEATURE_REPOS, y merge-auto los deja siempre a una
            # persona; acá no había ningún freno por repo. Hoy está apagado (state/tareas-req-on), pero al prenderlo saldrían solos.
            elif repo_full.split("/")[-1] in ("wha-link", "wapi", "wapi-gateway"):
                riesgo.append(f"{repo_full.split('/')[-1]} nunca se mergea solo: lo aprueba una persona")
            if migs:
                riesgo.append(f"trae una migración de base de datos ({', '.join(f.rsplit('/', 1)[-1] for f in migs[:2])}) "
                              "que cambia datos de producción: hay que revisarla y correrla con cuidado")
            if gk.get("decision") not in (None, "auto") and not migs:
                riesgo.append("el control de riesgo la marcó para revisión de una persona ("
                              + ", ".join(r["regla"] for r in gk.get("reglas") or [])[:150] + ")")
            deps = [cards[j] for j in (tareas[i].get("depende_de") or []) if j < len(cards)] if i < len(tareas) else []
            if not riesgo and any(hechas.get(d) not in ("en_produccion",) for d in deps):
                if any(hechas.get(d) in ("revision_humana", "trabada", "sin_pr") for d in deps):
                    riesgo.append("depende de otra parte que todavía no puede salir")
                else:
                    continue   # espera a que salga la parte de la que depende
            if riesgo:
                fd.post(p["thread"], f"{parte.capitalize()} quedó lista en el PR {url} (repo {repo_full}), pero no se puede "
                        f"mergear sola porque {' y '.join(riesgo)}. La revisa una persona antes de que salga.")
                fd.dm(st["approver"], f"**Pedido {n}** · {parte} → PR {url} para revisión: {' y '.join(riesgo)}.")
                hechas[cid] = "revision_humana"
                out.append(f"pedido {n}: {cid} a revisión humana")
                continue
            import deploy_ledger
            if deploy_ledger.en_curso(repo_full.split("/")[-1]):
                continue   # cola de merges: se reintenta en la próxima pasada
            sh("gh", "pr", "ready", num, "-R", repo_full)
            rc, o = sh("gh", "pr", "merge", num, "-R", repo_full, "--merge", "--admin")
            if rc != 0:
                fd.dm(st["approver"], f"Pedido {n}: no pude mergear {url}: {o.strip()[-200:]}")
                hechas[cid] = "trabada"
                continue
            rcard = card(f"[pedido-{n}] release a producción ({repo_full.split('/')[-1]})",
                         f"MODO PEDIDO-RELEASE\nREPO: {repo_full.split('/')[-1]}\nPR: {url}\nTAREA: {cid}\n", f"pedido-{n}-release-{cid}")
            hechas[cid] = "desplegando"
            fd.post(p["thread"], f"{parte.capitalize()} no tiene riesgo: la mergeé ({url}) y la estoy desplegando a producción.")
            out.append(f"pedido {n}: {cid} mergeada, release {rcard}")


def tarjetas(st, out):
    for n, p in st["pedidos"].items():
        card_id = p.get("release_card") if p.get("status") == "desplegando" else p.get("card")
        if p.get("status") not in ("triaje", "implementando", "desplegando") or not card_id:
            continue
        rc, o = sh("hermes", "kanban", "show", card_id, "--json")
        try:
            t = json.loads(o).get("task", {})
        except Exception:
            continue
        if t.get("status") in ("blocked", "triage") and not p.get("aviso_bloqueo") == card_id:
            motivo = re.sub(r"\s+", " ", (t.get("last_failure_error") or "")).strip()
            motivo = re.sub(r"^\[kiro-runner\]\s*", "", motivo)[:300] or "ver la tarjeta"
            fd.post(p["thread"], f"Se me trabó este pedido ({motivo}). Lo dejo para que lo vea Juan.", mention=st["approver"])
            p["status"], p["aviso_bloqueo"] = "trabado", card_id
            out.append(f"pedido {n}: trabado")


SPEC_APROBADA = """SPEC APROBADA (Product Owner, aprobada por Juan en Discord): es el alcance acordado. Sus criterios de
aceptación mandan sobre el texto del issue; los criterios generales de más abajo (tests que fallan sin el arreglo, cambio
mínimo, sin push) siguen valiendo.
{spec}

"""
# 14-nov (Juan: «completo para el issue, dejemos soluciones completas»): en los repos de ALCANCE_COMPLETO la spec dice CÓMO y el
# issue dice QUÉ. La cabecera de siempre («sus criterios mandan sobre el texto del issue… cambio mínimo») hacía que el recorte del
# PO fuera el alcance del programador: Guilherme dejó 93 puntos abiertos en 22 PRs de fun-api. Copia propia del interruptor (el
# runner y github-watch tienen la suya; no se importan entre sí): con state/alcance-completo-off vuelve la cabecera de siempre.
ALCANCE_COMPLETO = {"fun-api"}
SPEC_APROBADA_COMPLETO = """SPEC APROBADA (Product Owner, aprobada en Discord): dice CÓMO se resuelve. QUÉ se entrega lo dice el issue, que va completo
más abajo: la tabla «Pedidos del issue» de la spec lista cada pedido con su estado. Todo lo que está IN SCOPE se entrega; si
un pedido del issue no figura en la tabla, también entra al alcance y lo dices en tus notas. Los criterios generales de más
abajo (tests que fallan sin el arreglo, sin push) siguen valiendo.
{spec}

"""


def alcance_completo(repo):
    return repo in ALCANCE_COMPLETO and not (HOME / "pipeline" / "state" / "alcance-completo-off").exists()


def spec_aprobada(repo):
    """Cabecera de la tarjeta para programar una spec aprobada, según el repo (14-nov)."""
    return SPEC_APROBADA_COMPLETO if alcance_completo(repo) else SPEC_APROBADA


FEATURE_TAREA = """ROADMAP: {url}
FEATURE DEL ROADMAP (aprobada por Juan en Discord): {titulo}
Esta tarjeta es la tarea {i} de {n}: {tarea}
Criterios de ESTA tarea (el alcance; lo demás de la feature lo hacen las otras tareas):
{criterios}
{depende}
SPEC APROBADA DE LA FEATURE (contexto completo):
{spec}

Reglas:
- Haz SOLO esta tarea, con el cambio mínimo y en el estilo del código vecino.
- Tests nuevos que FALLEN sin el cambio y pasen con él (Pest/PHPUnit en back/tests para Laravel, pytest para Python).
- No modifiques ni borres tests existentes salvo que un criterio pida cambiar ese comportamiento.
- Si algo necesita una decisión de producto, resuelve la parte segura y deja la duda escrita en el resumen.
- Deja el commit en la rama actual; no hagas push ni abras PRs: el pipeline sube la rama y abre el PR en borrador.
"""
_GW = []


def gw():
    """github-watch como módulo (preparar_tarea, worktrees de cada repo)."""
    if not _GW:
        import importlib.util
        sp = importlib.util.spec_from_file_location("gw", HOME / ".hermes" / "scripts" / "github-watch.py")
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        _GW.append(m)
    return _GW[0]


def crear_tareas_feature(k, s):
    """Una tarjeta por tarea de la feature, en orden; las dependencias entre repos van con --parent."""
    ids, tareas = [], s.get("tareas") or []
    titulo = s["title"].split("] ", 1)[-1]
    for i, t in enumerate(tareas):
        # v1: roadmap-<n>-<i>. Versiones siguientes: rama propia (-v2-<i>) para no pisar los PRs de la versión anterior,
        # salvo que el PO pida explícitamente continuar uno ("rama": "agent/..."): entonces se programa encima de ese PR.
        v = int(s.get("version") or 1)
        # el id del roadmap (hex) se corta a 8 como siempre; los nombres propios (mejora:, req:, reunion:) van enteros: con 8
        # caracteres "main-verde-conversations" y "main-verde-accounts" chocaban y se pisaban las tareas (16-oct)
        base = s['n'][:8] if re.fullmatch(r"[0-9a-f]{8,}", str(s['n'])) else re.sub(r"[^a-z0-9-]", "-", str(s['n']).lower())[:32]
        nombre = f"roadmap-{base}-{i}" if v <= 1 else f"roadmap-{base}-v{v}-{i}"
        rama = str(t.get("rama") or "")
        if rama.startswith("agent/"):
            nombre = rama.split("/", 1)[1]
        else:
            rama = f"agent/{nombre}"
        # 17-nov (plan v3 §4.7): por la regla; una regla cortada sin la entrada abierta levanta Pausada (no llega acá: _t_aprobar
        # deja antes la spec en pausada_mono)
        ws, encabezado = gw().preparar_tarea(_regla(t), rama, nombre)
        dep = [ids[j] for j in t.get("depende_de") or [] if j < len(ids) and ids[j]]
        cuerpo = encabezado + FEATURE_TAREA.format(
            url=s["url"], titulo=titulo, i=i + 1, n=len(tareas), tarea=t["titulo"],
            criterios="\n".join(f"- {c}" for c in t.get("criterios") or []),
            depende=("Va después de: " + ", ".join(f"tarea {j + 1} ({tareas[j]['repo']}: {tareas[j]['titulo']})"
                                                   for j in t.get("depende_de") or []) + "\n") if t.get("depende_de") else "",
            spec=s.get("spec", ""))
        pref = f"[pedido-{k.split(':', 1)[1]} · {t['repo']}]" if k.startswith("pedido:") else f"[{t['repo']} · roadmap]"
        args = ["hermes", "kanban", "create", f"{pref} {t['titulo'][:80]}", "--assignee", "kiro-coder",
                "--workspace", f"dir:{ws}", "--body-file", "-", "--idempotency-key", f"{nombre}-v{s.get('version', 1)}",
                "--max-runtime", "3h", "--priority", "7", "--json"]
        for p in dep:
            args += ["--parent", p]
        rc, o = sh(*args, inp=cuerpo)
        cid = kanban_id(o)
        if rc != 0 or not cid:
            raise RuntimeError(f"no pude crear la tarea {i + 1} ({t['repo']}): {o.strip()[-200:]}")
        ids.append(cid)
    return ids


def traza(de, a, resultado, **detalle):
    """Traspaso entre perfiles (mismo archivo que kiro-runner): aquí, la decisión de Juan sobre una spec o un pedido."""
    try:
        with (HOME / "pipeline" / "state" / "trazas.jsonl").open("a") as fh:
            fh.write(json.dumps({"ts": int(time.time()), "tarjeta": None, "de": de, "a": a, "resultado": resultado, **detalle},
                                ensure_ascii=False) + "\n")
    except Exception:
        pass


def kanban_id(out):
    try:
        d = json.loads(out[out.find("{"):])
        return d.get("id") or d.get("task_id") or (d.get("task") or {}).get("id")
    except Exception:
        return None


def reacciono(sp, th, am, emoji, ap):
    """Vale la reacción en el mensaje de aprobación del hilo o en el mensaje del canal que abre el hilo (mismo id)."""
    _cuenta("discord_get")   # 7-nov (B89): medición (mismas consultas que antes, en el mismo orden)
    if fd.reaccionaron(th, am, emoji, ap):
        return True
    _cuenta("discord_get")
    return fd.reaccionaron(sp["channel"], th, emoji, ap)


def autorizar_cards(k, ids):
    """Si la spec está autorizada (state/autorizadas.json), sus tareas nuevas también lo quedan."""
    f = HOME / "pipeline" / "state" / "autorizadas.json"
    try:
        a = json.loads(f.read_text())
    except Exception:
        return
    if k in (a.get("specs") or []):
        a["cards"] = sorted(set(a.get("cards") or []) | {i for i in ids if i})
        f.write_text(json.dumps(a, ensure_ascii=False, indent=1))


def spec_autorizada(k):
    try:
        return k in (json.loads((HOME / "pipeline" / "state" / "autorizadas.json").read_text()).get("specs") or [])
    except Exception:
        return False


# 7-nov (B89): pedidos-watch tenía el lock de specs.json unos 660 de sus ~700 s por pasada (≈1.040 GETs a Discord y 152
# «kanban show» con el lock tomado) y merge-auto y github-watch lo esperaban. Ahora se lee una foto, se sondea sin el lock y cada
# cambio se aplica en un lock corto que antes comprueba que la spec sigue igual (patrón de aprobador-specs.py). Los efectos de la
# transición (tarjetas, aviso en Discord, traza) van dentro de ese lock corto, como antes: si otro proceso movió la spec mientras
# se sondeaba, no se aplica nada y se reintenta en la próxima pasada; así ninguna transición se pierde ni se aplica dos veces.
HUELLA = ("status", "version", "thread", "approval_msg", "visto", "auto_ok", "vuelve_al_po", "card", "aviso_bloqueo",
          "impl_card", "impl_cards", "cancelada_juan", "tipo")
CANCELAR_DIAS, DESCARTADA_PO_DIAS = 7, 14


class _SpecCambio(Exception):
    """La spec cambió entre la foto y el lock corto: se sale sin guardar."""


@contextmanager
def _lock_specs():
    """7-nov (B89): fd.estado("specs") midiendo la espera (incluye leer el JSON) y el tiempo con el lock (incluye guardarlo)."""
    t0, t1 = time.monotonic(), None
    try:
        with fd.estado("specs") as sp:
            t1 = time.monotonic()
            yield sp
    finally:
        try:
            m, fin = _MED["lock_specs"], time.monotonic()
            m["veces"] += 1
            m["espera"] += (t1 or fin) - t0
            if t1:
                m["tenido"] += fin - t1
                m["max_tenido"] = max(m["max_tenido"], fin - t1)
        except Exception:
            pass


def _leer_specs():
    """7-nov (B89): la foto de specs.json (lock solo mientras se lee)."""
    t0 = time.monotonic()
    try:
        return fd.leer("specs")
    finally:
        _MED["lock_specs"]["leer"] += time.monotonic() - t0


# 7-nov (B89, rev2): una nota de Juan en el hilo no se descarta porque el aprobador marcó auto_ok (o vuelve_al_po) mientras se
# leía el hilo: la nota manda y deja sin efecto lo que el aprobador decidió para la versión vieja (ver _t_mensajes)
HUELLA_NOTA = tuple(c for c in HUELLA if c not in ("auto_ok", "vuelve_al_po"))


def _huella(s, campos=HUELLA):
    return [s.get(c) for c in campos]


def _aplicar(k, s0, fn, out, huella=HUELLA):
    """7-nov (B89): `fn(sp, k, spec, out)` sobre la spec viva, en un lock corto y solo si su huella es la de la foto `s0`.
    Devuelve False si cambió (no se guarda nada; se reintenta en la próxima pasada)."""
    try:
        with _lock_specs() as sp:
            cur = sp["specs"].get(k)
            if cur is None or _huella(cur, huella) != _huella(s0, huella):
                raise _SpecCambio(k)
            fn(sp, k, cur, out)
        _cuenta("aplicadas", grupo="specs")
        return True
    except _SpecCambio:
        _cuenta("cambiadas", grupo="specs")
        return False


def _tareas_kanban():
    """7-nov (B89): todas las tarjetas, archivadas incluidas (vienen con status «archived», como en show), con un solo
    «kanban list --json --archived» (~2 s) en vez de un «show» por tarjeta (~1,2 s cada uno). Trae status, result y
    last_failure_error, los mismos campos que show. None si falla: se usa show."""
    rc, o = sh("hermes", "kanban", "list", "--json", "--archived")
    if rc != 0 or "[" not in o:
        return None
    try:
        ts, _ = json.JSONDecoder().raw_decode(o[o.find("["):])
        return {t["id"]: t for t in ts if isinstance(t, dict) and t.get("id")}
    except Exception:
        return None


def _tarea(cid, tareas):
    """La tarjeta `cid` del list o, si el list falló o no la trae, con show como antes (None si show tampoco la da)."""
    if tareas is not None:
        if cid in tareas:
            return tareas[cid]
        # 7-nov (B89): con --archived una tarjeta que no viene es rara (el 7-nov, 0 de 468): se pregunta con show en vez de
        # darla por archivada, para que un list incompleto no apague en silencio los avisos; el contador la deja a la vista.
        _cuenta("fuera_del_list", grupo="specs")
    rc, o = sh("hermes", "kanban", "show", cid, "--json")
    try:
        return json.loads(o).get("task", {})
    except Exception:
        return None


MA_F = HOME / "pipeline" / "state" / "merge-auto.json"
MA_FINALES = ("en_produccion", "cerrado", "deploy_fallo", "sin_pr")   # «humano» no: el rescate y ok-juan lo reviven


def _registros_ma():
    """{tarjeta: registro} de merge-auto.json (solo lectura, sin lock), o None si no se pudo leer."""
    try:
        d = json.loads(MA_F.read_text())
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def _cancelable(s, tareas, ahora, ma=None):
    """7-nov (B89): la ❌ después de la aprobación automática se busca solo mientras sirve: aprobada hace menos de 7 días,
    con alguna tarjeta sin terminar o con su PR todavía en merge-auto (archivar la tarjeta lo saca de merge-auto)."""
    if tareas is None or ma is None or not s.get("aprobada_at"):
        return True   # sin el list, sin merge-auto.json o sin fecha no se sabe: se busca, como antes
    if ahora - s["aprobada_at"] < CANCELAR_DIAS * 86400:
        return True
    ids = s.get("impl_cards") or ([s["impl_card"]] if s.get("impl_card") else [])
    prs = set()
    for c in ids:
        t = _tarea(c, tareas)
        if t is None or t.get("status") not in ("done", "archived"):   # viva o desconocida: se busca, como antes
            return True
        r = ma.get(c) if isinstance(ma.get(c), dict) else {}
        if t.get("status") == "done" and r.get("estado") not in MA_FINALES:
            return True   # el PR sigue en merge-auto: la ❌ todavía lo frena
        if r.get("pr"):
            prs.add(r["pr"])
    return any(isinstance(v, dict) and v.get("pr") in prs and v.get("estado") not in MA_FINALES for v in ma.values())


def _motivo_pausa_mono(s):
    """17-nov (plan v3 §2.4, C3 y C9): ¿la spec aprobada toca una app cortada que hoy no puede trabajar en el monorepo?
    Feature: alguna tarea de una regla cortada sin la entrada abierta (state/mono-entrada-<app>) o de NUNCA. Issue: regla
    cortada con el workspace fuera del monorepo (el clon viejo congelado) o no trabajable (lanzar=True, tope=False: en el
    piloto, el ✅ de Juan a una spec del monorepo sí la programa). Devuelve el motivo, o None si se puede programar."""
    if s.get("tipo") == "feature":
        for t in s.get("tareas") or []:
            r = _regla(t)
            if not _cortada(r):
                continue
            if am is None:
                return f"{r}: sin apps_mono las apps cortadas quedan en pausa"
            try:
                if am.nunca(r):
                    return f"{r}: solo con Juan"
                if not am.entrada_abierta(r):
                    return f"{r}: {am.estado(r)} (sin state/mono-entrada-{am.app(r) or r})"
            except Exception as e:
                return f"{r}: error de apps_mono ({str(e)[:80]})"
        return None
    r = _regla(s)
    if not _cortada(r):
        return None
    if am is None:
        return f"{r}: sin apps_mono las apps cortadas quedan en pausa"
    try:
        if not am.en_mono(s.get("workspace") or ""):
            return f"{r}: su carpeta ({s.get('workspace')}) es el clon viejo, congelado; se rehace en el monorepo"
        ok, motivo = am.trabajable(r, lanzar=True, tope=False)
        return None if ok else f"{r}: {motivo}"
    except Exception as e:
        return f"{r}: error de apps_mono ({str(e)[:80]})"


def _pausar_mono(k, s, motivo, out):
    """La spec queda «pausada_mono» sin crear ninguna tarjeta (nunca en el clon viejo; ninguna feature a medias). Un solo aviso
    en su hilo. La retoma lanzar_issues.py --rehacer <clave> o, cuando sus apps tengan la entrada abierta, _transiciones."""
    s.update(status="pausada_mono", nota_mono=motivo, pausada_at=int(time.time()))
    traza("juan", "pausa", "spec en pausada_mono", spec=k, motivo=motivo)
    if not s.get("aviso_mono") and s.get("thread"):
        fd.post(s["thread"], f"Aprobada, pero queda en pausa: {motivo}. La retoma `lanzar_issues.py --rehacer {k}` (o sola, "
                             "cuando la app tenga abierta la entrada del monorepo).")
        s["aviso_mono"] = True
    out.append(f"spec {k}: aprobada, en pausada_mono ({motivo[:120]})")


def _t_aprobar(sp, k, s, out):
    """✅ de Juan o auto_ok del aprobador: tarjeta(s) para programar con la spec aprobada (igual que antes)."""
    ap, th = sp.get("approver"), s.get("thread")
    if s.get("auto_ok") and s.get("ajustes_aprobador") and "AJUSTES DEL APROBADOR" not in (s.get("spec") or ""):
        s["spec"] = (s.get("spec") or "") + "\n\nAJUSTES DEL APROBADOR DE SPECS (tenlos en cuenta además de la spec):\n" + s["ajustes_aprobador"]
    # 17-nov (plan v3 §2.4): antes de crear nada, una app cortada que no puede trabajar en el monorepo deja la spec en pausa
    motivo = _motivo_pausa_mono(s)
    if motivo:
        _pausar_mono(k, s, motivo, out)
        return
    if s.get("tipo") == "feature":
        try:
            ids = crear_tareas_feature(k, s)
        except Exception as e:
            fd.post(th, f"No pude crear las tareas: {str(e)[:300]}", mention=ap)
            s["status"] = "trabada"
            return
        s.update(status="aprobada", impl_cards=ids, aprobada_at=int(time.time()))
        autorizar_cards(k, ids)
        traza("juan", "programador", "spec aprobada", spec=k, tarjetas=ids, espera_min=round((time.time() - (s.get("po_at") or time.time())) / 60))
        fd.post(th, "Aprobada. La programo en " + str(len(ids)) + " tarea(s), cada una con su PR en borrador: "
                + ", ".join(f"`{c}`" for c in ids))
        if k.startswith("pedido:"):   # avisar en el hilo de quien lo pidió
            try:
                hp = fd.leer()["pedidos"].get(k.split(":", 1)[1], {}).get("thread")
                if hp:
                    fd.post(hp, f"Juan aprobó la especificación. Lo estoy programando en {len(ids)} parte(s); cada una "
                            "queda en un PR para revisión. Te cuento acá cuando estén.")
            except Exception:
                pass
        out.append(f"spec {k}: aprobada, {len(ids)} tareas")
        return
    # 30-oct (B61): con s["key"] a secas («issue-<repo>-<n>», la misma clave de la tarjeta original del issue)
    # kanban devolvía la tarjeta vieja ya cerrada y la spec aprobada nunca se programaba (8 casos). Clave por versión.
    rc, o = sh("hermes", "kanban", "create", s["title"], "--assignee", "kiro-coder", "--workspace",
               f"dir:{s['workspace']}", "--body-file", "-", "--idempotency-key",
               f"{s['key']}-impl-v{s.get('version', 1)}", "--max-runtime", "3h",
               "--priority", "7", "--json", inp=spec_aprobada(_regla(s)).format(spec=s.get("spec", "")) + s["body"])   # 14-nov; 17-nov: regla
    cid = kanban_id(o)
    if rc != 0 or not cid:
        fd.post(th, f"No pude crear la tarjeta para programar: {o.strip()[-300:]}", mention=ap)
        s["status"] = "trabada"
        return
    s.update(status="aprobada", impl_card=cid, aprobada_at=int(time.time()))
    traza("juan", "programador", "spec aprobada", spec=k, tarjetas=[cid], espera_min=round((time.time() - (s.get("po_at") or time.time())) / 60))
    fd.post(th, f"Aprobada. La programo con esta spec (tarjeta `{cid}`).")
    out.append(f"spec {k}: aprobada, tarjeta {cid}")


def _t_cancelar(sp, k, s, out):
    """❌ de Juan después de la aprobación automática: archiva sus tareas."""
    ids = s.get("impl_cards") or ([s["impl_card"]] if s.get("impl_card") else [])
    if ids:
        rc, o = sh("hermes", "kanban", "archive", *ids)
        # 7-nov (B89, rev2): archive falla también con una tarjeta que ya estaba archivada; solo es error si alguna sigue viva.
        # Entonces no se guarda: la tarjeta viva hace que la ❌ se vuelva a mirar y se reintenta en la próxima pasada
        vivas = [c for c in ids if (_tarea(c, None) or {}).get("status") != "archived"] if rc != 0 else []
        if vivas:
            raise RuntimeError(f"no pude archivar {vivas}: {o.strip()[-150:]}")
    s.update(status="descartada", cancelada_juan=True, motivo="Juan la descartó después de la aprobación automática")
    traza("juan", "fin", "spec cancelada tras aprobación automática", spec=k, tarjetas=ids)
    # 7-nov (B89): el archive ya se hizo; si el aviso falla se guarda igual y se avisa en la salida del cron. Antes se
    # reintentaba todo en la pasada siguiente, pero con el filtro de 7 días una spec vieja ya archivada no se vuelve a mirar.
    try:
        fd.post(s.get("thread"), "Cancelada por Juan: archivé sus tareas (" + (", ".join(f"`{c}`" for c in ids) or "ninguna") + ").")
    except Exception as e:
        out.append(f"spec {k}: cancelada por Juan tras la aprobación automática, pero no pude avisar en el hilo: {str(e)[:150]}")
        return
    out.append(f"spec {k}: cancelada por Juan tras la aprobación automática")


def _t_vuelve_al_po(sp, k, s, out):
    """El aprobador de specs respondió las preguntas del PO: mismo camino que una respuesta de Juan en el hilo.
    16-nov (B104): con vuelve_al_po == "dm" las respondió el autor por DM (dm_bandeja.py): la traza y la salida lo dicen."""
    dm = s.pop("vuelve_al_po", None) == "dm"
    traza("autor" if dm else "aprobador", "po", "nota: rehacer spec", spec=k)
    s["status"] = "po"
    s["card"] = card(f"[spec {k}] {s['title'].split('] ', 1)[-1][:85]}", f"MODO SPEC\nSPEC: {k}\n",
                     f"spec-{s['repo']}-{s['n']}-ap{int(time.time())}")
    out.append(f"spec {k}: " + ("el autor respondió las preguntas por DM" if dm else "el aprobador respondió las preguntas")
               + ", vuelve al PO")


REHACER_REINTENTO_S = 3600   # 17-nov: una pausada_mono que no se pudo rehacer se reintenta cada hora, no en cada pasada


def _reglas_abiertas(s):
    """17-nov (plan v3 §2.4): ¿todas las reglas cortadas de la spec (la de la issue o las de sus tareas) tienen la entrada
    abierta? Sin apps_mono o sin ninguna regla cortada, no. Tras un intento fallido, espera REHACER_REINTENTO_S."""
    if am is None or time.time() - (s.get("rehacer_intento_at") or 0) < REHACER_REINTENTO_S:
        return False
    reglas = {_regla(t) for t in s.get("tareas") or []} if s.get("tipo") == "feature" else {_regla(s)}
    reglas = {r for r in reglas if _cortada(r)}
    try:
        return bool(reglas) and all(am.entrada_abierta(r) for r in reglas)
    except Exception:
        return False


def _t_rehacer_mono(sp, k, s, out):
    """17-nov (plan v3 §2.4): pausada_mono con sus apps abiertas → gw().rehacer_spec sobre la spec viva (el lock de specs ya
    está tomado: rehacer_spec no lo vuelve a tomar). Si falla, queda la nota y se reintenta en una hora."""
    try:
        msg = gw().rehacer_spec(k, s=s, pw=sys.modules.get(__name__))
    except Exception as e:
        s.update(rehacer_intento_at=int(time.time()), nota_mono=f"no pude retomarla en el monorepo: {str(e)[:250]}")
        out.append(f"spec {k}: pausada_mono, no pude retomarla: {str(e)[:150]}")
        return
    s.pop("rehacer_intento_at", None)
    out.append(msg)


def _t_descartar(sp, k, s, out):
    s.update(status="descartada", motivo="Juan la descartó en Discord")
    traza("juan", "fin", "spec descartada", spec=k)
    fd.post(s.get("thread"), "Descartada: no la programo.")
    out.append(f"spec {k}: descartada")


def _t_mensajes(msgs):
    """Mensajes nuevos del hilo (leídos fuera del lock): avanza `visto` y, si Juan escribió, la spec vuelve al PO."""
    def fn(sp, k, s, out):
        ap, th = sp.get("approver"), s.get("thread")
        s["visto"] = max(msgs, key=lambda m: int(m["id"]))["id"]
        resp = [m for m in sorted(msgs, key=lambda m: int(m["id"]))
                if m["author"]["id"] == ap and (m.get("content") or "").strip()]
        if resp:
            for c in ("auto_ok", "auto_motivo", "ajustes_aprobador", "vuelve_al_po"):   # 7-nov (B89, rev2): la nota de Juan manda
                s.pop(c, None)
            # 16-nov (B104): Juan habló después de la respuesta por DM del autor: el aprobador vuelve a poder aprobar solo
            da = s.get("dm_autor")
            if isinstance(da, dict) and da.get("sin_juan") and any(_ts_msg(m) > (da.get("respondida_at") or 0) for m in resp):
                da.pop("sin_juan", None)
            s.setdefault("notas", []).append("\n".join(m["content"] for m in resp))
            traza("juan", "po", "nota: rehacer spec", spec=k)
            s["status"] = "po"
            s["card"] = card(f"[spec {k}] {s['title'].split('] ', 1)[-1][:85]}", f"MODO SPEC\nSPEC: {k}\n",
                             f"spec-{s['repo']}-{s['n']}-{s['visto']}")
            fd.post(th, "Gracias, rehago la spec con eso.")
            out.append(f"spec {k}: nota de Juan, vuelve al PO")
    return fn


def _t_po_trabada(t):
    """La tarjeta del PO se bloqueó (estado leído fuera del lock): se avisa una vez."""
    def fn(sp, k, s, out):
        motivo = re.sub(r"^\[kiro-runner\]\s*", "", re.sub(r"\s+", " ", t.get("last_failure_error") or "")).strip()[:300]
        fd.post(s.get("thread") or sp["channel"], f"El PO se trabó con {k} ({motivo or 'ver la tarjeta ' + s['card']}).",
                mention=sp.get("approver"))
        s.update(status="trabada", aviso_bloqueo=s["card"])
        out.append(f"spec {k}: trabada")
    return fn


def _sondear(sp0, k, s, tareas, ahora, out, ma=None):
    """Las mismas preguntas que antes, en el mismo orden, pero sin el lock; si hay algo que hacer, se aplica con _aplicar."""
    ap = sp0.get("approver")
    est, th, am = s.get("status"), s.get("thread"), s.get("approval_msg")
    # 26-nov (paso 2, Jerry sin Discord): con state/discord-solo-github el ✅/❌ y las respuestas de Juan llegan por la Torre
    # (~/pipeline/jerry-orden.py spec.decidir / spec.responder): no se lee nada de Discord; sigue el aviso del PO trabado
    sin_discord = fd.solo_github()
    if sin_discord and est != "po":
        return
    if est == "aprobar" and th and am and reacciono(sp0, th, am, OK, ap):
        _aplicar(k, s, _t_aprobar, out)
        return
    if est == "aprobada" and s.get("auto_ok") and th and am and not s.get("cancelada_juan"):
        if not _cancelable(s, tareas, ahora, ma):
            _cuenta("cancelar_saltadas", grupo="specs")
            return
        _cuenta("cancelar_revisadas", grupo="specs")
        if reacciono(sp0, th, am, NO, ap):
            _aplicar(k, s, _t_cancelar, out)
        return
    if est in ("aprobar", "aclarar") and th and am and reacciono(sp0, th, am, NO, ap):
        _aplicar(k, s, _t_descartar, out)
        return
    if est in ("aprobar", "aclarar", "descartada_po", "trabada") and th:
        # 7-nov (B89): los hilos de descartada_po se leen hasta los 14 días (105 hilos el 7-nov, todos de más de 7 días, y
        # ninguna respuesta de Juan al PO en 14 días; el ciclo de bugs de B88 las sigue por GitHub).
        if est == "descartada_po" and ahora - (s.get("po_at") or s.get("at") or ahora) > DESCARTADA_PO_DIAS * 86400:
            _cuenta("hilos_saltados", grupo="specs")
            return
        _cuenta("hilos_leidos", grupo="specs")
        _cuenta("discord_get")
        msgs = fd.api("GET", f"/channels/{th}/messages?limit=50&after={s.get('visto') or th}")
        if msgs:
            _aplicar(k, s, _t_mensajes(msgs), out, huella=HUELLA_NOTA)
        return
    if est == "po" and s.get("card") and s.get("aviso_bloqueo") != s["card"]:
        _cuenta("po_revisadas", grupo="specs")
        t = _tarea(s["card"], tareas)
        if t and t.get("status") in ("blocked", "triage") and tareas is not None:
            t = _tarea(s["card"], None)   # 7-nov (B89, rev2): el list es de hace minutos; antes de avisar se confirma con show
        if t and t.get("status") in ("blocked", "triage"):
            _aplicar(k, s, _t_po_trabada(t), out)


def _error_de_red(e):
    """7-nov (B89): ¿Discord o la red caídos? Sin conexión o timeout (OSError: URLError, TimeoutError, ConnectionError),
    5xx o 429 persistente cortan el sondeo; un 4xx (hilo borrado: 404 Unknown Channel) es de una sola spec y no se arregla
    solo, así que no debe dejar sin revisar, pasada tras pasada, a las specs que vienen después."""
    if isinstance(e, OSError):
        return True
    m = re.match(r"discord [A-Z]+\b.*?: (\d{3})\b", str(e))
    return "rate limit persistente" in str(e) or bool(m and m.group(1).startswith("5"))


def _transiciones(todas, out, errores):
    """7-nov (B89): las transiciones que no necesitan consultar nada (aprobar con auto_ok -> tarjeta; aclarar con
    vuelve_al_po -> PO). Antes esperaban a que se sondearan las 600 specs: una spec aprobada tardaba 12,6 min en ser tarjeta."""
    hechas = set()
    for k, s in todas:
        est, th, amsg = s.get("status"), s.get("thread"), s.get("approval_msg")   # 17-nov: amsg (am es apps_mono)
        if est == "aprobar" and th and amsg and s.get("auto_ok"):
            fn = _t_aprobar
        elif est == "aclarar" and th and s.get("vuelve_al_po"):
            fn = _t_vuelve_al_po
        elif est == "pausada_mono" and _reglas_abiertas(s):
            # 17-nov (plan v3 §2.4): cuando TODAS sus apps cortadas tienen la entrada abierta (state/mono-entrada-<app>), se
            # retoma sola en el monorepo. Mientras no exista ningún mono-entrada-<app>, no hace nada
            fn = _t_rehacer_mono
        else:
            continue
        hechas.add(k)
        try:
            _aplicar(k, s, fn, out)
        except Exception as e:   # una spec caída no frena a las demás (antes se perdía toda la pasada)
            errores.append(f"{k}: {str(e)[:150]}")
    return hechas


def specs(out, solo_pedidos=False):
    def foto():
        sp = _leer_specs()
        return sp, [(k, s) for k, s in (sp.get("specs") or {}).items()
                    # en modo solo-pedidos solo avanzan los REQ de #pedidos-fischer y las specs autorizadas por Juan
                    if not (solo_pedidos and not k.startswith(("pedido:", "req:")) and not spec_autorizada(k))]
    sp0, todas = foto()
    if not sp0.get("channel"):
        return
    errores = []
    t0 = time.monotonic()
    hechas = _transiciones(todas, out, errores)   # 7-nov (B89): primero
    _MED["pasos"]["specs_transiciones"] = round(time.monotonic() - t0, 2)
    t0, seguidos, ahora = time.monotonic(), 0, time.time()
    tareas, ma = _tareas_kanban(), _registros_ma()
    for k, s in todas:
        if k in hechas:
            continue
        if seguidos >= 3:   # Discord o la red no responden: se sigue en la próxima pasada
            errores.append("corté el sondeo tras 3 errores de red seguidos")
            break
        try:
            antes = _MED["llamadas"].get("discord_get", 0)
            _sondear(sp0, k, s, tareas, ahora, out, ma)
            if _MED["llamadas"].get("discord_get", 0) > antes:   # solo una respuesta de Discord prueba que la red está bien
                seguidos = 0
        except Exception as e:
            seguidos = seguidos + 1 if _error_de_red(e) else 0   # un 4xx es de esa spec: Discord respondió
            errores.append(f"{k}: {str(e)[:150]}")
    _MED["pasos"]["specs_sondeo"] = round(time.monotonic() - t0, 2)
    # 7-nov (B89): el sondeo tarda minutos; lo que el aprobador aprobó mientras tanto pasa a tarjeta ahora y no en la próxima
    # pasada. Lo que ya se intentó arriba (hecho, cambiado o con error) queda para la próxima, como siempre.
    t0 = time.monotonic()
    try:
        _transiciones([(k, s) for k, s in foto()[1] if k not in hechas], out, errores)
    except Exception as e:
        errores.append(f"segunda vuelta: {str(e)[:150]}")
    _MED["pasos"]["specs_transiciones"] += round(time.monotonic() - t0, 2)
    if errores:
        out.append(f"error en specs: {errores[0][:200]}" + (f" (y {len(errores) - 1} más)" if len(errores) > 1 else ""))


SEG_F = HOME / "pipeline" / "state" / "seguimiento.json"
TRAZAS_F = HOME / "pipeline" / "state" / "trazas.jsonl"


def _parte(s, cid):
    """'la parte 2 de 3 (accounts: título)' para una tarjeta de implementación de la spec."""
    cards, tareas = s.get("impl_cards") or [], s.get("tareas") or []
    if cid not in cards:
        return "la tarea"
    i = cards.index(cid)
    t = tareas[i] if i < len(tareas) and isinstance(tareas[i], dict) else {}
    return f"la parte {i + 1} de {len(cards)} ({t.get('repo', '?')}: {str(t.get('titulo', ''))[:80]})"


def _hito(e, s):
    """Mensaje simple para quien sigue una spec, o None si el evento no es un hito que valga la pena contar."""
    de, a, res = e.get("de"), e.get("a"), str(e.get("resultado") or "")
    tit = re.sub(r"^\[[^\]]+\]\s*", "", s.get("title") or "")
    parte = _parte(s, e.get("tarjeta"))
    if de == "po":
        if res == "listo":
            return f"📋 **{tit}**: el PO terminó la especificación ({e.get('tareas') or '?'} partes). Ahora Juan la tiene que aprobar."
        if res == "aclarar":
            return (f"📋 **{tit}**: el PO revisó la tarea y, antes de arrancar, Juan tiene que decidir algunas cosas.\n"
                    f"En corto: {str(s.get('resumen') or '')[:700]}")
        if res in ("rechazar", "duplicado"):
            return f"📋 **{tit}**: el PO la marcó como «{res}». {str(s.get('resumen') or '')[:500]}"
    if de == "juan" and res == "spec aprobada":
        partes = "\n".join(f"  {i + 1}. {t.get('repo')}: {str(t.get('titulo', ''))[:90]}"
                           for i, t in enumerate(s.get("tareas") or []) if isinstance(t, dict))
        return f"✅ **{tit}**: Juan aprobó. Arrancan {len(e.get('tarjetas') or [])} partes:\n{partes}"
    if de == "analista":
        return f"🔨 **{tit}**: empezó {parte}."
    if de == "revisor" and (res == "APROBADO" or res.startswith("afinamientos")):
        return f"👀 **{tit}**: {parte} pasó la revisión de código (ronda {e.get('ronda', '?')})."
    if de == "qa" and res in ("ok", "fallo"):
        return f"🎥 **{tit}**: QA de {parte}: {e.get('ok', 0)} de {e.get('pasos', 0)} pasos se ven bien en pantalla."
    if de == "entrega" and e.get("pr"):
        return f"📦 **{tit}**: {parte} quedó lista para revisión en {e['pr']}"
    if de == "pipeline" and res == "no converge":
        return f"⚠️ **{tit}**: {parte} se trabó después de {e.get('rondas', '?')} rondas. Juan la revisa."
    if de == "release" and a == "produccion" and res == "desplegada":
        return f"🚀 **{tit}**: ¡en producción! {str(e.get('detalle') or '')[:300]}"
    return None


def seguimiento(out):
    """Seguidores de una spec (campo `seguidores` en specs.json): un DM en lenguaje simple por cada hito del proceso,
    leído de las trazas (PO, aprobación, cada parte, revisión, QA con su video, PR, bloqueo, producción)."""
    specs_ = {k: s for k, s in (fd.leer("specs").get("specs") or {}).items() if s.get("seguidores")}
    if not specs_ or not TRAZAS_F.exists():
        return
    try:
        seg = json.loads(SEG_F.read_text())
    except Exception:
        seg = {"pos": 0}
    tam = TRAZAS_F.stat().st_size
    if seg.get("pos", 0) > tam:
        seg["pos"] = 0
    with TRAZAS_F.open() as fh:
        fh.seek(seg.get("pos", 0))
        nuevas = fh.read()
        seg["pos"] = fh.tell()
    por_persona = {}
    for linea in nuevas.splitlines():
        try:
            e = json.loads(linea)
        except Exception:
            continue
        for k, s in specs_.items():
            if e.get("spec") != k and e.get("tarjeta") not in ([s.get("card")] + list(s.get("impl_cards") or [])):
                continue
            txt = _hito(e, s)
            if not txt:
                continue
            video = None
            if e.get("de") == "qa" and e.get("tarjeta"):
                v = HOME / "pipeline" / "state" / "qa" / e["tarjeta"] / "demo.mp4"
                video = v if v.exists() else None
            for u in s["seguidores"]:
                if f"{k}|{u}" not in seg.setdefault("presentados", []):
                    seg["presentados"].append(f"{k}|{u}")
                    nombre = ((fd.leer().get("users") or {}).get(u) or "").split(" ")[0]
                    tit = re.sub(r"^\[[^\]]+\]\s*", "", s.get("title") or "")
                    por_persona.setdefault(u, []).append((
                        f"Hola{' ' + nombre if nombre else ''} 👋 Juan pidió que Fischer arranque «{tit}» ({s.get('url', '')}). "
                        "Te voy contando por acá cómo avanza: el análisis del PO, las decisiones de Juan, cada parte que se "
                        "programa, el video de cómo se ve y cuándo sale a producción.", None))
                por_persona.setdefault(u, []).append((txt, video))
    for u, items in por_persona.items():
        if fd.solo_github():   # 26-nov (paso 2): al diario de la Torre (tema «mensajes»), no por DM de Discord
            try:
                fd.dm(u, "\n".join(t for t, _ in items)[:1900])
                for _, v in items:
                    if v:
                        fd.post_file(f"dm_{u}", v, "Así se ve funcionando:")
                out.append(f"seguimiento: {len(items)} aviso(s) a {u} (al diario)")
            except Exception as ex:
                out.append(f"seguimiento: no pude anotar los avisos a {u}: {str(ex)[:150]}")
            continue
        try:
            ch = fd.api("POST", "/users/@me/channels", {"recipient_id": str(u)})["id"]
            m = fd.post(ch, "\n".join(t for t, _ in items)[:1900])
            getattr(fd, "registrar_dm", lambda *a: None)(u, ch, (m or {}).get("id"))   # 16-nov (B104): la bandeja lee la respuesta
            for _, v in items:
                if v:
                    fd.post_file(ch, v, "Así se ve funcionando:")
            out.append(f"seguimiento: {len(items)} aviso(s) a {u}")
        except Exception as ex:
            out.append(f"seguimiento: no pude avisar a {u}: {str(ex)[:150]}")
    SEG_F.write_text(json.dumps(seg))


PREV_F = HOME / "pipeline" / "state" / "previews.json"
PREV_DIR = HOME / "pipeline" / "state" / "previews"
PREVIEW_DOMS = ("conversations", "accounts", "communities")   # los que fcdev levanta con worktree aislado


def _slug_spec(k):
    return re.sub(r"[^a-z0-9]+", "-", k.lower().replace("roadmap:", "rm-").replace("pedido:", "pd-"))[:16].strip("-")


def _aviso_preview(s, ds):
    tit = re.sub(r"^\[[^\]]+\]\s*", "", s.get("title") or "")
    lineas = [f"🧪 **Entorno de prueba listo** para «{tit}» (todas sus ramas juntas, nada desplegado):"]
    for d in ds:
        lineas.append(f"**{d['dominio']}** · ramas: {', '.join(d['ramas'])} · back aislado en :{d['back']}")
        for f in d["fronts"]:
            quien = "dueño (pago@test.com)" if f["quien"] == "dueno" else "agente sin admin (agente@test.com)"
            lineas.append(f"  · {f['app']} como {quien}: http://127.0.0.1:{f['puerto']}")
    lineas.append("Para entrar (privado, por túnel SSH), en tu máquina:\n```\n" + ds[0]["tunel"] + "\n```")
    lineas.append("La sesión ya viene iniciada. Clave de los usuarios de prueba: test123. Usa la base LOCAL de desarrollo, "
                  "no producción. Se rehace solo si llegan ajustes y se desarma cuando los PRs se mergean o cierran.")
    return "\n".join(lineas)


def _preview_construccion(slug, e):
    """(listos, error) de un entorno que se está armando: lee lo que dejó preview.sh (sin llamadas lentas)."""
    listos, error = [], ""
    for dom in e.get("doms", []):
        nombre = f"{slug}-{dom[:4]}"
        try:
            d = json.loads((PREV_DIR / f"{nombre}.json").read_text())
        except Exception:
            d = None
        if d and d.get("ts", 0) >= e["desde"]:
            listos.append(d)
            continue
        salida = (PREV_DIR / f"{nombre}.out").read_text() if (PREV_DIR / f"{nombre}.out").exists() else ""
        m = re.search(r'\{"error": "([^"]+)"\}', salida)
        if m:
            error = f"{dom}: {m.group(1)}"
    return listos, error


def _preview_firma(por_dom):
    return json.dumps(sorted((d, sorted(v)) for d, v in por_dom.items()))


def _preview_hay_accion(k, e, por_dom, abiertos):
    """7-nov (B89): ¿previews() tiene algo que hacer con esta spec? (mismas condiciones que _preview_accion)."""
    if not abiertos:
        return e.get("estado") in ("listo", "construyendo", "error")
    if not por_dom:
        return False
    if e.get("firma") != _preview_firma(por_dom) and e.get("estado") != "construyendo":
        return True
    if e.get("estado") == "construyendo":
        listos, error = _preview_construccion(_slug_spec(k), e)
        return bool(error) or len(listos) == len(e.get("doms", []))
    return False


def _preview_accion(prs, e, por_dom, abiertos):
    """Lo que previews() hacía con una spec después de mirar sus PRs (igual que antes); corre en el lock corto de _aplicar."""
    def fn(sp, k, s, out):
        lst = s.setdefault("prs", [])
        for url in prs:   # las URLs nuevas que se leyeron del list, en el mismo orden
            if url not in lst:
                lst.append(url)
        if por_dom is None:
            return   # solo cambió la lista de PRs
        slug, th = _slug_spec(k), s.get("thread")
        if not abiertos:
            if e.get("estado") in ("listo", "construyendo", "error"):
                for dom in e.get("doms", []):
                    subprocess.Popen(["setsid", str(HOME / "pipeline" / "preview.sh"), "down", f"{slug}-{dom[:4]}", dom],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                # 7-nov (B89): prs_abajo = con qué PRs se desarmó; mientras no aparezca uno nuevo, no se vuelven a mirar
                e.update(estado="abajo", prs_abajo=sorted(prs))
                if th:
                    fd.post(th, "🧹 Los PRs se mergearon o cerraron: desarmé el entorno de prueba.")
                out.append(f"preview {k}: desarmado")
            return
        if not por_dom:
            return
        firma = _preview_firma(por_dom)
        if e.get("firma") != firma and e.get("estado") != "construyendo":
            for dom, ramas in por_dom.items():
                nombre = f"{slug}-{dom[:4]}"
                subprocess.Popen(["setsid", str(HOME / "pipeline" / "preview.sh"), "up", nombre, dom, *[r for r, _ in ramas]],
                                 stdout=open(PREV_DIR / f"{nombre}.out", "w"), stderr=subprocess.STDOUT, start_new_session=True)
            e.update(firma=firma, estado="construyendo", desde=int(time.time()), doms=list(por_dom), slug=slug)
            traza("preview", "construyendo", "arma el entorno de prueba", spec=k, ramas=[r for v in por_dom.values() for r, _ in v])
            out.append(f"preview {k}: armando ({', '.join(por_dom)})")
            return
        if e.get("estado") == "construyendo":
            listos, error = _preview_construccion(slug, e)
            if error:
                e.update(estado="error", error=error)
                fd.dm(sp.get("approver") or fd.leer().get("approver"), f"🧪 No pude armar el entorno de prueba de {k}: {error}")
                traza("preview", "persona", "error", spec=k, error=error)
                out.append(f"preview {k}: error {error}")
            elif len(listos) == len(e.get("doms", [])):
                e.update(estado="listo", listo=int(time.time()))
                txt = _aviso_preview(s, listos)
                if th:
                    fd.post(th, txt[:1900])
                ap = sp.get("approver") or fd.leer().get("approver")
                if ap:
                    fd.dm(ap, txt[:1900])
                tit = re.sub(r"^\[[^\]]+\]\s*", "", s.get("title") or "")
                for u in s.get("seguidores") or []:
                    if u != ap:
                        try:   # 7-nov (B89, rev2): un seguidor con los DM cerrados no puede repetir el aviso en cada pasada
                            fd.dm(u, f"🧪 Ya hay un entorno de prueba de «{tit}» con todo junto (sin desplegar). "
                                     "Juan tiene el acceso; pídeselo para verlo funcionando.")
                        except Exception as ex:
                            out.append(f"preview {k}: no pude avisar a {u}: {str(ex)[:100]}")
                traza("preview", "persona", "listo", spec=k, puertos=[f["puerto"] for d in listos for f in d["fronts"]])
                out.append(f"preview {k}: listo")
    return fn


def previews(out):
    """Entorno de prueba de cada spec entregada: cuando todas sus tareas terminaron con PR, Hermes arma un worktree fcdev con
    todas las ramas de la spec juntas (back aislado + fronts como dueño y como agente sin admin) y avisa cómo entrar. Se
    rehace si cambian las ramas (ajustes de una v2) y se desarma cuando los PRs se cierran o se mergean.
    7-nov (B89): sin el lock de specs mientras se consulta (un solo «kanban list» y los «gh pr view»); lo que cambia se aplica
    en un lock corto con la misma comprobación que specs(). Las specs con el entorno desarmado y sin PRs nuevos se saltan."""
    if (HOME / "pipeline" / "state" / "previews-off").exists():
        return
    PREV_DIR.mkdir(parents=True, exist_ok=True)
    try:
        est = json.loads(PREV_F.read_text())
    except Exception:
        est = {}
    sp0, errores = _leer_specs(), []
    candidatas = [(k, s) for k, s in (sp0.get("specs") or {}).items() if s.get("status") == "aprobada" and s.get("impl_cards")]
    tareas = _tareas_kanban() if candidatas else None
    for k, s in candidatas:
        try:
            _cuenta("previews_revisadas", grupo="specs")
            prs, listas = list(s.get("prs") or []), True
            for cid in s["impl_cards"]:
                t = _tarea(cid, tareas)
                if t is None:
                    listas = False
                    continue
                if t.get("status") != "done":
                    listas = False
                    continue
                m = re.search(r"https://github\.com/(\S+?)/pull/(\d+)", t.get("result") or "")
                if m and m.group(0) not in prs:
                    prs.append(m.group(0))
            e = est.setdefault(k, {})
            cambio_prs = s.get("prs") != prs   # también si faltaba la lista (antes se creaba vacía)
            por_dom = abiertos = None
            if listas and prs:
                if e.get("estado") == "abajo" and e.get("prs_abajo") == sorted(prs):
                    _cuenta("previews_saltadas_abajo", grupo="specs")
                else:
                    por_dom, abiertos = {}, 0
                    for url in prs:
                        m = re.search(r"github\.com/(\S+?)/pull/(\d+)", url)
                        rc, o = sh("gh", "pr", "view", m.group(2), "-R", m.group(1), "--json", "state,headRefName,headRefOid")
                        try:
                            p = json.loads(o)
                        except Exception:
                            continue
                        if p.get("state") != "OPEN":
                            continue
                        abiertos += 1
                        dom = m.group(1).split("/")[-1]
                        if dom in PREVIEW_DOMS and p["headRefName"] not in [r for r, _ in por_dom.get(dom, [])]:
                            por_dom.setdefault(dom, []).append((p["headRefName"], p["headRefOid"][:9]))
                    if not abiertos and e.get("estado") == "abajo":
                        e["prs_abajo"] = sorted(prs)   # las desarmadas antes del 7-nov: se anota una vez y desde ahí se saltan
                    if not _preview_hay_accion(k, e, por_dom, abiertos):
                        por_dom = None
            if cambio_prs or por_dom is not None:
                e_antes = json.loads(json.dumps(e))
                try:
                    _aplicar(k, s, _preview_accion(prs, e, por_dom, abiertos), out)
                except Exception:
                    e.clear()
                    e.update(e_antes)   # como antes: si falló a medias, en la próxima pasada se vuelve a intentar entera
                    raise
        except Exception as ex:   # una spec caída no frena a las demás ni impide guardar previews.json
            errores.append(f"{k}: {str(ex)[:150]}")
    PREV_F.write_text(json.dumps(est, ensure_ascii=False, indent=1))
    if errores:
        out.append(f"error en previews: {errores[0][:200]}" + (f" (y {len(errores) - 1} más)" if len(errores) > 1 else ""))


REUNIONES_DIR = HOME / "pipeline" / "reuniones"
MEET_RE = re.compile(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}")
MEDIA_EXT = (".mp3", ".m4a", ".wav", ".ogg", ".opus", ".webm", ".mp4", ".mov", ".mkv", ".aac", ".flac",
             ".txt", ".vtt", ".srt", ".md", ".docx")


def _lanzar_reunion(rid, fuente, hilo):
    return subprocess.run(["systemd-run", "--user", "--collect", f"--unit=fischer-reunion-{rid}",
                           "--setenv=HOME=" + str(HOME), "python3", str(REUNIONES_DIR / "reunion.py"), rid, fuente, hilo],
                          capture_output=True, text=True, env=ENV)


def reuniones(out):
    """#reuniones: un link de Meet de un usuario autorizado -> Fischer entra, graba, transcribe y el PO saca los
    requerimientos (reunion.py, en segundo plano). Un archivo de audio/video/transcripción -> lo mismo sin entrar.
    `sal` en el hilo de una reunión en curso -> el bot sale de la llamada. Estado en state/reuniones.json."""
    if fd.solo_github():
        return   # 26-nov (paso 2): las reuniones se piden y se cortan desde la Torre (jerry-orden.py reunion.entrar/salir)
    canal = json.loads((HOME / "pipeline" / "state" / "discord-channels.json").read_text()).get("reuniones")
    if not canal:
        return
    with fd.estado("reuniones") as st:
        st.setdefault("reuniones", {})
        ped = fd.leer("pedidos")
        ok = set((ped.get("users") or {}).keys()) | {ped.get("approver")}
        q = "?limit=50" + (f"&after={st['last_id']}" if st.get("last_id") else "")
        for m in sorted(fd.api("GET", f"/channels/{canal}/messages{q}"), key=lambda m: int(m["id"])):
            st["last_id"] = m["id"]
            a = m["author"]
            if a.get("bot") or m.get("type") not in (0, 19):
                continue
            if a["id"] not in ok:
                fd.api("PUT", f"/channels/{canal}/messages/{m['id']}/reactions/%F0%9F%9A%AB/@me")  # 🚫
                continue
            links = MEET_RE.findall(m.get("content") or "")
            adj = [x for x in m.get("attachments") or [] if Path(x.get("filename") or "").suffix.lower() in MEDIA_EXT]
            if not links and not adj:
                fd.api("POST", f"/channels/{canal}/messages", {"content": "Pásame un link de Google Meet (meet.google.com/xxx-yyyy-zzz) "
                       "o un archivo de audio, video o transcripción.", "message_reference": {"message_id": m["id"]},
                       "allowed_mentions": {"users": []}})
                continue
            fuente = links[0] if links else None
            rid = time.strftime("%m%d-%H%M") + "-" + (fuente.rsplit("/", 1)[1] if fuente else "archivo")
            th = fd.api("POST", f"/channels/{canal}/messages/{m['id']}/threads",
                        {"name": f"Reunión {rid}", "auto_archive_duration": 1440})
            _registrar_hilo(th["id"], "reuniones", f"reunion:{rid}", f"Reunión {rid}")   # 26-nov
            if not fuente:
                import urllib.request
                x = adj[0]
                d = REUNIONES_DIR / rid
                d.mkdir(parents=True, exist_ok=True)
                f = d / ("fuente-" + re.sub(r"[^\w.-]", "_", x["filename"]))
                req = urllib.request.Request(x["url"], headers={"User-Agent": "fischer-reuniones"})
                f.write_bytes(urllib.request.urlopen(req, timeout=300).read())
                fuente = str(f)
            r = _lanzar_reunion(rid, fuente, th["id"])
            if r.returncode:
                fd.post(th["id"], f"No pude lanzar el proceso: {(r.stderr or r.stdout)[-300:]}")
                continue
            st["reuniones"][rid] = {"thread": th["id"], "fuente": fuente, "user": a["id"], "at": int(time.time()), "visto": th["id"]}
            fd.post(th["id"], "Voy a la reunión. Cuando me admitan, grabo; al terminar transcribo y el PO saca los requerimientos."
                    if links else "Recibido. Lo transcribo y el PO saca los requerimientos.")
            out.append(f"reunión {rid} pedida por {(ped.get('users') or {}).get(a['id'], 'Juan')}")
        # `sal` en el hilo de una reunión de las últimas 4 h
        for rid, r in st["reuniones"].items():
            if time.time() - r["at"] > 4 * 3600 or not r["fuente"].startswith("https://"):
                continue
            for m in sorted(fd.api("GET", f"/channels/{r['thread']}/messages?limit=20&after={r['visto']}"), key=lambda m: int(m["id"])):
                r["visto"] = m["id"]
                if m["author"]["id"] in ok and re.fullmatch(r"\s*(sal|salir|sal de la (llamada|reuni[oó]n))\s*[.!]?\s*", (m.get("content") or "").lower()):
                    (REUNIONES_DIR / rid / "stop").touch()
                    fd.post(r["thread"], "Salgo de la llamada (tarda hasta 15 s).")


MODO_CONVERSACION = """MODO CONVERSACIÓN CON JUAN (canal #requerimientos): es una idea para conversar, no un pedido cerrado.
- Si todavía NO hay notas de Juan: responde con decisión «aclarar». En el resumen, cuenta en dos líneas cómo entendiste la idea.
  Mira el código y el roadmap y propone de 2 a 3 maneras de hacerla como preguntas con opciones: qué incluye cada una, en qué
  repos, cuánto trabajo lleva y qué riesgo tiene. Marca tu recomendación y di por qué.
- Si Juan ya respondió (hay notas): sigue la conversación. Si quedó claro qué hacer, escribe la spec («listo») y divide el
  trabajo; si no, pregunta solo lo que falta.
- Si alguna opción necesita migraciones de base de datos, dilo como una decisión de Juan."""


def requerimientos(out):
    """#requerimientos (29-oct, Juan: «escribo una idea y hablo con el PO para buscar la mejor manera de hacerlo»). Cada mensaje
    de un usuario autorizado abre un hilo y una spec «feature» (clave req:<id del mensaje>) con ese hilo. El PO responde ahí,
    primero con opciones (MODO_CONVERSACION); las respuestas de Juan en el hilo vuelven al PO (specs()); con ✅ se divide en
    tareas igual que el roadmap. El aprobador automático no contesta estas specs: las decide Juan. Se enciende con
    state/requerimientos-on (el runner del principal necesita B55 para publicar en hilos fuera de #specs-fischer)."""
    if not (HOME / "pipeline" / "state" / "requerimientos-on").exists() or fd.solo_github():
        return   # 26-nov (paso 2): sin Discord no se leen ideas de #requerimientos
    canal = json.loads((HOME / "pipeline" / "state" / "discord-channels.json").read_text()).get("requerimientos")
    if not canal:
        return
    with fd.estado("requerimientos") as st:
        ped = fd.leer("pedidos")
        ok = set((ped.get("users") or {}).keys()) | {ped.get("approver")}
        q = "?limit=50" + (f"&after={st['last_id']}" if st.get("last_id") else "")
        for m in sorted(fd.api("GET", f"/channels/{canal}/messages{q}"), key=lambda m: int(m["id"])):
            st["last_id"] = m["id"]
            a = m["author"]
            if a.get("bot") or m.get("type") not in (0, 19):
                continue
            if a["id"] not in ok:
                fd.api("PUT", f"/channels/{canal}/messages/{m['id']}/reactions/%F0%9F%9A%AB/@me")  # 🚫
                continue
            texto = (m.get("content") or "").strip()
            adj = [x.get("url") for x in m.get("attachments") or [] if x.get("url")]
            if not texto and not adj:
                continue
            key = f"req:{m['id']}"
            titulo = re.sub(r"\s+", " ", texto.splitlines()[0] if texto else "requerimiento con adjuntos").strip()[:90]
            th = fd.api("POST", f"/channels/{canal}/messages/{m['id']}/threads", {"name": titulo[:95] or "requerimiento",
                                                                                  "auto_archive_duration": 10080})
            _registrar_hilo(th["id"], "requerimientos", f"spec:{key}", titulo)   # 26-nov
            quien = (ped.get("users") or {}).get(a["id"]) or "Juan"
            body = (f"Idea de {quien} en Discord (#requerimientos), para conversarla con el PO y encontrar la mejor manera de hacerla.\n"
                    f"Lo que escribió (textual):\n{texto}\n\n"
                    + ("Adjuntos (links de Discord):\n" + "\n".join(f"- {u}" for u in adj) + "\n\n" if adj else "")
                    + MODO_CONVERSACION + "\n")
            fd.actualizar_spec(key, status="po", tipo="feature", title=f"[req] {titulo}", body=body,
                               url=f"Discord #requerimientos (hilo {th['id']})", repo="varios", n=m["id"], at=int(time.time()),
                               notas=[], thread=th["id"], origen="requerimientos")
            cid = card(f"[spec {key}] {titulo[:80]}", f"MODO SPEC\nSPEC: {key}\n", f"spec-req-{m['id']}", priority=8)
            fd.actualizar_spec(key, card=cid)
            fd.post(th["id"], "Recibido. El PO lo mira contra el código y el roadmap y te propone acá 2 o 3 maneras de hacerlo, "
                    "con su recomendación. Respóndele en este hilo.")
            out.append(f"requerimiento {key} de {quien}: {titulo[:60]} (tarjeta {cid})")


def bandeja_dm(out, solo_pedidos):
    """16-nov (B104): bandeja de DMs de Jerry 2.0 (dm_bandeja.py). Va antes de specs: una respuesta por DM a las preguntas
    del PO deja la spec con vuelve_al_po y specs() la devuelve al PO en esta misma pasada. Escribe specs.json con el mismo
    lock corto de esta pasada (_lock_specs). Nunca rompe la pasada; state/dm-bandeja-off la apaga."""
    try:
        import dm_bandeja
    except Exception as e:
        out.append(f"error en bandeja: no pude cargar dm_bandeja ({str(e)[:120]})")
        return
    dm_bandeja.bandeja(out, solo_pedidos=solo_pedidos, lock_specs=_lock_specs)


def _anotar_tiempos(total):
    """7-nov (B89): una línea por pasada en state/pedidos-tiempos.jsonl (segundos por paso, lock de specs, llamadas lentas y
    cuántas specs se revisaron o se saltaron). Al pasar de 2 MB se rota a .1: nunca ocupa más de ~4 MB. Nunca tumba la pasada."""
    try:
        if TIEMPOS_F.exists() and TIEMPOS_F.stat().st_size > TIEMPOS_MAX:
            TIEMPOS_F.replace(TIEMPOS_F.with_name(TIEMPOS_F.name + ".1"))
        linea = {"ts": int(time.time()), "seg": round(total, 1), "pasos": _MED["pasos"],
                 "lock_specs": {c: round(v, 2) if isinstance(v, float) else v for c, v in _MED["lock_specs"].items()},
                 "llamadas": _MED["llamadas"], "specs": _MED["specs"]}
        with TIEMPOS_F.open("a") as fh:
            fh.write(json.dumps(linea, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"pedidos-watch: no pude anotar los tiempos: {e}", file=sys.stderr)


def main():
    st_dir = HOME / "pipeline" / "state"
    solo_pedidos = (st_dir / "stop-all").exists() and (st_dir / "solo-pedidos").exists()
    if (st_dir / "stop-all").exists() and not solo_pedidos:
        return  # freno único (~/pipeline/fischer frena)
    out = []
    t_pasada = t0 = time.monotonic()
    with fd.estado() as st:
        _MED["pasos"]["espera_lock_pedidos"] = round(time.monotonic() - t0, 2)   # 7-nov (B89)
        pasos = (invitados, nuevos_mensajes, aclaraciones, ajustes, dm_aprobacion, aprobaciones, despliegues, releases, tareas_req, tarjetas) if st.get("channel") and st.get("approver") else ()
        if fd.solo_github():   # 26-nov (paso 2): #pedidos-fischer no se lee (sin uso desde el 13-oct); lo demás avisa al diario
            pasos = tuple(x for x in pasos if x not in (invitados, nuevos_mensajes, aclaraciones, ajustes, dm_aprobacion, aprobaciones))
        for paso in pasos:
            try:
                paso(st, out)
            except Exception as e:  # un paso caído no frena a los demás
                out.append(f"error en {paso.__name__}: {str(e)[:200]}")
    _MED["pasos"]["pedidos"] = round(time.monotonic() - t0, 2)
    for nombre, paso in (("bandeja", lambda: bandeja_dm(out, solo_pedidos)),   # 16-nov (B104): antes de specs
                         ("specs", lambda: specs(out, solo_pedidos=solo_pedidos)), ("seguimiento", lambda: seguimiento(out)),
                         ("previews", lambda: previews(out)), ("reuniones", lambda: reuniones(out)),
                         ("requerimientos", lambda: requerimientos(out))):
        t0 = time.monotonic()
        try:
            paso()
        except Exception as e:
            out.append(f"error en {nombre}: {str(e)[:200]}")
        _MED["pasos"][nombre] = round(time.monotonic() - t0, 2)   # 7-nov (B89)
    _anotar_tiempos(time.monotonic() - t_pasada)
    if out:
        print("**Fischer · pedidos**\n" + "\n".join(f"- {x}" for x in out))


if __name__ == "__main__":
    try:
        fd.salida_al_diario("vigilante")   # 26-nov (paso 2): lo que el cron mandaba a #vigilante, también al diario
    except Exception:
        pass
    try:
        main()
    except Exception:  # que el error se vea en la salida del cron (stdout), no se pierda en stderr
        import traceback
        print("**Fischer · pedidos** error:\n```\n" + traceback.format_exc()[-1500:] + "\n```")
