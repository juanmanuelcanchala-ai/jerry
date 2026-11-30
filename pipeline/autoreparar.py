#!/usr/bin/env python3
"""Auto-reparador de Fischer: hace solo lo que el operador hacía a mano con tarjetas trabadas por causas CONOCIDAS que no son
del trabajo (ver ~/pipeline/lecciones-operacion.md, sección A). Cada 15 min (timer fischer-autoreparar).

- Triage o bloqueada por «no pude preparar … already used by worktree» (A1) → se reencola (tarjeta nueva, misma rama).
- Triage o bloqueada por «push falló … non-fast-forward» (A2) → se reencola pidiendo traer la rama remota antes de subir.
Como mucho 2 reencoladas automáticas por tarea (mismo título): si vuelve a trabarse, queda para el operador.
Avisa en #infra sin mención. Estado en ~/pipeline/state/autoreparar.json.

7-nov (B89, punto 6 del plan del 7-nov):
- La causa sale SOLO del último evento blocked/block_loop_detected; de un traceback del runner, solo de su última línea.
  Un traceback que no es una causa conocida es un bug del runner: no se desbloquea, se avisa en #infra.
- Sin cupo, timeout y «no converge» se retoman solo si la cuenta de Claude de la máquina dueña tiene margen
  (state/flota/<host>.json, la copia por minuto del limits.json de cada VPS).
- «No converge»: una segunda vuelta por título, reencolada con los bloqueantes de la última ronda, si la última ronda
  avanzó (pasó gates y fail-to-pass) y el repo no es fun-api, wapi ni wapi-gateway. Si no, aviso de 3 líneas.
- Toda tarjeta con más de 12 h en blocked o triage: aviso en #infra, una vez cada 24 h por tarjeta.
"""
import hashlib, json, re, socket, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
# 7-nov (B89): «--seco» muestra lo que haría (reencolar, desbloquear, avisos) sin tocar el kanban, Discord ni el estado:
# para probar una versión nueva en hermes antes de instalarla.
SECO = "--seco" in sys.argv
ST_F = HOME / "pipeline" / "state" / "autoreparar.json"
MAX_POR_TAREA = 2
# 7-nov (B89): el motivo de «no converge» (y «sin mejora neta», que es el mismo atasco detectado antes) se reconoce por
# su primera línea; va primero en CAUSAS para que un texto de tests dentro del feedback no lo confunda con otra causa.
NC_RE = re.compile(r"^\[kiro-runner\] (no converge tras \d+ rondas|sin mejora neta)")
CAUSA_RE = re.compile(r"\[causa=([\w-]+) ronda=(\d+) ok=([\w,-]*)\]")   # la línea fija nueva del runner (B89)
CAUSAS = [
    ("no_converge", NC_RE, "NO_CONVERGE"),
    # 17-oct: el proceso de Claude superó su tiempo (tarea grande): se retoma desde el estado guardado, no hace falta clonar
    ("timeout_claude", re.compile(r"TimeoutExpired: Command '\[.claude", re.S), "DESBLOQUEAR"),
    # 18-oct: con todas las cuentas de Claude sin cupo, 15 tareas cayeron con este error; no es del trabajo, se retoman
    ("sin_cuentas_claude", re.compile(r"ninguna cuenta de Claude disponible", re.S), "DESBLOQUEAR"),
    # 20-oct: el analista ya no sigue con un vacío de Kiro sin créditos: falla o bloquea, y se retoma cuando vuelve Claude
    ("analista_sin_modelo", re.compile(r"analista: (Claude sin cupo|Kiro no respondió bien)|no trajo VEREDICTO", re.S), "DESBLOQUEAR"),
    ("rama_tomada", re.compile(r"no pude preparar .* (already (used by worktree|checked out)|ya .* en)", re.S),
     "su rama estaba tomada por otro slot ocupado (lección A1). El trabajo ya hecho sigue en la rama: reutilízalo."),
    # 17-nov (paso 0 del monorepo): el repo viejo de una app cortada está congelado (ruleset «Congelado: se trabaja en el
    # monorepo»): un push ahí nunca va a pasar. No se reencola: se deja bloqueada y se avisa una vez.
    # 17-nov (plan v3 §2.7): re.I, porque el texto puede llegar como «congelado: se trabaja en el monorepo» (traceback, avisos)
    ("repo_congelado", re.compile(r"Cannot (update|create) (this protected )?ref|push declined due to repository rule violations|creations being restricted|Congelado: se trabaja en el monorepo", re.S | re.I), "NO_TOCAR"),
    ("push_rechazado", re.compile(r"push falló.*(non-fast-forward|rejected|tiene cambios que chocan)", re.S),
     "el push se rechazó porque la rama remota del PR tiene commits que la copia local no (lección A2). Antes de nada: "
     "git fetch origin && git merge origin/<esta-rama>, resolver conflictos conservando lo nuevo, gates y push a la misma rama "
     "(sin --force). No rehagas el arreglo. En nova: si chocan system_prompt.py o sus tests, conserva lo de las dos partes. Desde nova#1115 el texto del prompt está en app/agent/prompt/: un cambio a SYSTEM_PROMPT en system_prompt.py se rehace en el Fragmento que corresponde de esa carpeta. No vuelvas a poner el texto en system_prompt.py; "
     "soporte.index.json no se resuelve a mano, se regenera con `python scripts/indexar_soporte.py` desde nova/backend (17-oct)."),
    # 26-oct: con el steal de Hostinger en 30-45 % (24 y 25-oct) los gates, fail-to-pass y la suite de regresión pasaron su tiempo
    # y 30 tarjetas quedaron en triage: Fischer se quedó sin cola. Solo se reencolan con la CPU libre (CPU_LIBRE), si no vuelven a caer.
    ("timeout_gates", re.compile(r"TimeoutExpired: Command .*(gates\.sh|fail-to-pass\.sh|suite-regression\.sh)|timed out after \d+ seconds", re.S),
     "los gates o la suite pasaron su tiempo con la CPU saturada (steal alto de Hostinger); no fue por el trabajo. Retoma lo que ya está en la rama."),
    ("entorno_pruebas", re.compile(r"los gates no pueden correr por un problema del entorno de pruebas", re.S),
     "el entorno de pruebas falló (no el código). Retoma lo que ya está en la rama."),
]
CON_CPU = {"timeout_gates", "entorno_pruebas"}
# 7-nov (B89): t_165f4cfe se desbloqueó 4 min después de caer sin cupo y volvió a caer igual (59 h en triage). Estas causas
# se retoman solo si la cuenta de Claude de la máquina dueña tiene margen.
CON_CLAUDE = {"timeout_claude", "sin_cuentas_claude", "analista_sin_modelo", "timeout_gates", "no_converge"}
REPOS_EXCLUIDOS = {"fun-api", "wapi", "wapi-gateway", "wapi-go"}   # 7-nov (B89): ninguna acción automática nueva (regla de Juan); 17-nov: wapi-go (plan v3 §2.3 f)
FLOTA_D = HOME / "pipeline" / "state" / "flota"   # foto por minuto de cada VPS (jerry-console/agente/estado-flota.py)
FLOTA_VIEJA_S = 20 * 60
# Topes del runner: 97 % (CLAUDE_FIVE_MAX/WEEK_MAX). Con menos colchón una vuelta entera (USD 5-15) vuelve a caer por cupo.
MARGEN_5H, MARGEN_7D = 80, 90
OLVIDADA_H, REAVISO_H = 12, 24
REPARTO_F = HOME / "pipeline" / "state" / "reparto.json"
# Copia de kiro-runner.py (WT_REPO, DEL_PRINCIPAL, repo_de, regla_de_app, dueno): si cambian allá, se cambian aquí.
# 17-nov (plan v3 §4.6): apps_mono (en ~/.hermes/scripts) da la regla de una app del monorepo; sin él, whalinks → wha-link.
try:
    sys.path.append(str(HOME / ".hermes" / "scripts"))
    import apps_mono as am
except Exception:
    am = None
WT_REPO = {"nova-wt": "nova", "sa-wt": "super-agents", "fl-wt": "frontend-library", "frontend-library-wt": "frontend-library",
           "wapi-wt": "wapi", "wapi-gateway-wt": "wapi-gateway", "wha-link-wt": "wha-link",
           "funnelchat-mobile-wt": "funnelchat-mobile"}
DEL_PRINCIPAL = ("[spec", "[pedido-", "[impacto", "[revisar", "[feedback", "[reunion")
# Cabeceras del feedback del runner y comentarios «[kiro-runner] ronda N: …»: dan la etapa de un motivo viejo o cortado.
CAB_FEEDBACK = (("Los gates fallaron", "gates"), ("Tus tests no demuestran", "fail-to-pass"),
                ("El AUDITOR DE REGRESIÓN", "auditor"), ("El ATACANTE", "atacante"), ("Bloqueantes del revisor", "revisor"),
                ("La revisión no devolvió veredicto", "revisor"), ("La suite completa encontró", "suite"))
COM_RONDA = (("gates en rojo por el ENTORNO", None), ("gates en rojo", "gates"), ("fail-to-pass rc=1", "fail-to-pass"),
             ("fail-to-pass rc=", None), ("auditor de regresión", "auditor"), ("atacante", "atacante"),
             ("revisión de Kiro", "revisor"), ("el revisor solo plantea matices", None), ("suite completa en rojo", "suite"))


def cpu_libre():
    try:
        s = json.loads((HOME / "pipeline" / "state" / "cpu-creditos.json").read_text())
        if not (s.get("steal_pct", 100) < 20 and s.get("pct", 0) >= 40 and not (HOME / "pipeline" / "state" / "cpu-ahorro").exists()):
            return False
        # 26-oct (B22): «Channel closed» en los gates de conversations era el OOM matando workers de vitest, no la CPU
        mi = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo") if l.split(":")[0] in ("MemAvailable", "SwapTotal", "SwapFree")}
        return mi.get("MemAvailable", 0) > 6 * 1024 * 1024 and mi.get("SwapFree", 0) > mi.get("SwapTotal", 0) * 0.2
    except Exception:
        return False


def kb(*a):
    if SECO and a and a[0] not in ("show", "list"):
        print("[seco] hermes kanban", *[str(x)[:120] for x in a])
        return 0, ""
    r = subprocess.run(["hermes", "kanban", *a], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def tarjetas():
    r = subprocess.run(["hermes", "kanban", "list", "--json"], capture_output=True, text=True)
    d = json.loads(r.stdout)
    return d.get("tasks", d) if isinstance(d, dict) else d


def show_json(cid):
    rc, o = kb("show", cid, "--json")
    try:
        return json.loads(o[o.find("{"):])
    except Exception:
        return {}


def ultimo_motivo(d):
    """7-nov (B89): (motivo, desde) del ÚLTIMO evento blocked o block_loop_detected. Antes se buscaba con regex en
    last_failure_error y en los 3 últimos comentarios y eventos, y un texto viejo podía decidir la causa."""
    evs = sorted(enumerate(d.get("events") or []), key=lambda x: (int(x[1].get("created_at") or 0), x[0]))
    for _, e in reversed(evs):
        p = e.get("payload")
        if e.get("kind") in ("blocked", "block_loop_detected") and isinstance(p, dict) and p.get("reason"):
            return str(p["reason"]), int(e.get("created_at") or 0)
    for c in reversed(d.get("comments") or []):
        if isinstance(c, dict) and str(c.get("body") or "").startswith("BLOCKED: "):
            return c["body"][len("BLOCKED: "):], int(c.get("created_at") or 0)
    return (d.get("task") or {}).get("last_failure_error") or "", 0


EXC_RE = re.compile(r"(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception|Expired|Exit|Interrupt)\b")


def texto_causa(motivo):
    """7-nov (B89): de un traceback del runner («[kiro-runner] error: …», que guarda traceback[-1500:]) cuenta solo la
    excepción final (su línea, en la columna 0, y lo que sigue): el resto es código cortado. (texto, es_traceback)."""
    if not motivo.startswith("[kiro-runner] error:"):
        return motivo, False
    lineas = [l.rstrip() for l in motivo.strip().splitlines() if l.strip()]
    for i in range(len(lineas) - 1, -1, -1):
        if EXC_RE.match(lineas[i]):
            return "\n".join(lineas[i:]), True
    return (lineas[-1] if lineas else motivo), True


def regla_de_app(app):
    """whalinks → wha-link; las demás apps se llaman igual que su regla (copia de kiro-runner.py, 17-nov)."""
    try:
        r = am.regla_de_app(app) if am else None
    except Exception:
        r = None
    return r or {"whalinks": "wha-link"}.get(app, app)


def repo_de(t):
    try:
        partes = Path(str(t.get("workspace_path") or "").rstrip("/")).relative_to(HOME).parts
    except ValueError:
        partes = ()
    # 17-nov (plan v3 §4.6): en el monorepo el «repo» es la regla: ~/repos/Funnelchat-wt/<regla>/… y ~/Funnelchat/mono-wt/<app>…
    if len(partes) >= 3 and partes[0] == "repos" and partes[1] == "Funnelchat-wt":
        return partes[2]
    if len(partes) >= 3 and partes[0] == "Funnelchat" and partes[1] == "mono-wt":
        return regla_de_app(partes[2].split("-slot")[0])
    if len(partes) >= 2 and partes[0] == "Funnelchat":
        return partes[1].removesuffix("-worktrees")
    if len(partes) >= 2 and partes[0] == "repos" and partes[1] != "ro":
        return WT_REPO.get(partes[1], partes[1].removesuffix("-wt"))
    return None


def repo_excluido(t):
    """7-nov (B89): ¿es de fun-api, wapi o wapi-gateway? Por el workspace o por el título («[wapi#12] …»)."""
    m = re.match(r"^\[([\w-]+)[#\s·\]]", t.get("title") or "")
    return next((r for r in (repo_de(t), m.group(1) if m else None) if r in REPOS_EXCLUIDOS), None)


def dueno(t):
    """Máquina que programa la tarjeta, con la regla de kiro-runner.dueno() sobre reparto.json. Para la reencolada se pasa
    created_at=ahora: es una tarjeta nueva y entra en el período «compartir» vigente (el hash del título la deja donde
    estaban su rama y su respaldo)."""
    try:
        r = json.loads(REPARTO_F.read_text())
        r["principal"]
    except Exception:
        return socket.gethostname()
    repo = repo_de(t)
    if (t.get("title") or "").startswith(DEL_PRINCIPAL) or repo is None:
        return r["principal"]
    creada = float(t.get("created_at") or 0)
    for c in sorted((c for c in r.get("compartir") or [] if creada and creada >= float(c.get("desde") or 0)),
                    key=lambda c: float(c.get("desde") or 0), reverse=True):
        hosts = (c.get("repos") or {}).get(repo)
        if hosts:
            hosts = hosts if isinstance(hosts, list) else [hosts]
            return hosts[int(hashlib.sha1(str(t.get("title") or t.get("id")).encode()).hexdigest(), 16) % len(hosts)]
    return (r.get("repos") or {}).get(repo) or r.get("resto") or r["principal"]


def margen_claude(host):
    """7-nov (B89): (hay_margen, explicación) según las cuentas de Claude de `host` en state/flota/<host>.json (cada VPS la
    manda cada minuto desde su limits.json y su claude-cuentas.json). Sin foto o con una foto vieja, no hay margen."""
    try:
        d = json.loads((FLOTA_D / f"{host}.json").read_text())
    except Exception:
        return False, f"no hay foto de cuentas de {host}"
    edad = time.time() - float(d.get("recibido") or d.get("ts") or 0)
    if edad > FLOTA_VIEJA_S:
        return False, f"la foto de cuentas de {host} tiene {int(edad / 60)} min"
    cu = d.get("cuentas") or {}
    apagadas, vistas = set(cu.get("claude_apagadas") or []), []
    for c in cu.get("claude") or []:
        if c.get("error") or c.get("sin_datos") or c.get("alias") in apagadas:
            continue
        p5, p7 = float(c.get("pct_5h") or 0), float(c.get("pct_7d") or 0)
        if p5 < MARGEN_5H and p7 < MARGEN_7D:
            return True, f"{c.get('alias')} de {host} en {p5:.0f} % (5 h) y {p7:.0f} % (semana)"
        vistas.append(f"{c.get('alias')} {p5:.0f} %/{p7:.0f} %")
    return False, f"{host} no tiene cuenta de Claude con margen ({', '.join(vistas) or 'ninguna utilizable'})"


def rondas_runner(d, hasta):
    """{ronda: [textos]} de los comentarios «[kiro-runner] ronda N: …» hasta el bloqueo."""
    out = {}
    for c in d.get("comments") or []:
        if not isinstance(c, dict) or int(c.get("created_at") or 0) > hasta:
            continue
        m = re.match(r"\[kiro-runner\] ronda (\d+): (.*)", str(c.get("body") or ""), re.S)
        if m:
            out.setdefault(int(m.group(1)), []).append(m.group(2))
    return out


def etapa_de_ronda(textos):
    etapa = None
    for b in textos:
        for p, k in COM_RONDA:
            if b.startswith(p):
                etapa = k or etapa
                break
    return etapa


def info_no_converge(motivo, d, hasta):
    """7-nov (B89): causa, ronda, etapas OK y si hubo progreso. Lee la línea fija nueva del runner; con un motivo viejo,
    la cabecera del feedback, y si vino cortado (18 de 64), el último comentario de etapa de la última ronda.
    Progreso = la última ronda pasó gates y fail-to-pass y se trabó después (auditor, atacante, revisor o suite). Los 30
    «no converge» con gates en rojo de 14 días fueron del 24 al 31-oct, con main en rojo y líneas base malas (B64-B81), y
    los destrabó el operador: eso lo mira él. «Sin mejora neta» (mismos bloqueantes dos rondas) y un atacante que repite
    lo mismo tampoco cuentan."""
    primera = motivo.split("\n", 1)[0]
    fb = motivo.split("Último feedback:", 1)[1].strip() if "Último feedback:" in motivo else ""
    rondas = rondas_runner(d, hasta)
    n = max(rondas) if rondas else 0
    m = CAUSA_RE.search(primera)
    if m:
        causa, ronda, ok, fuente = m.group(1), int(m.group(2)), [x for x in m.group(3).split(",") if x], "línea"
    else:
        ronda, ok = n, []
        causa = next((k for p, k in CAB_FEEDBACK if fb.startswith(p)), None) or ("revisor" if "VEREDICTO:" in fb else None)
        fuente = "cabecera"
        if "sin mejora neta" in primera:
            causa, fuente = "revisor", "sin mejora neta"
        if causa is None:
            causa, fuente = etapa_de_ronda(rondas.get(n, [])) or "desconocida", "comentarios"
    info = {"causa": causa, "ronda": ronda, "ok": ok, "fuente": fuente, "fb": fb, "progreso": True, "por_que": ""}
    if "sin mejora neta" in primera:
        info.update(progreso=False, por_que="los mismos bloqueantes siguieron abiertos dos rondas seguidas (sin mejora neta)")
    elif causa in ("gates", "fail-to-pass"):
        info.update(progreso=False, por_que=f"la última ronda no pasó {causa}: suele ser el entorno, main o la línea base")
    elif causa == "desconocida":
        info.update(progreso=False, por_que="no pude saber en qué etapa se trabó la última ronda")
    elif causa == "atacante":
        atk = [sorted(l for l in b.splitlines()[1:] if l.startswith("- ")) for r in sorted(rondas) for b in rondas[r]
               if b.startswith("atacante")]
        if len(atk) >= 2 and atk[-1] == atk[-2]:
            info.update(progreso=False, por_que="el atacante confirmó lo mismo que en su corrida anterior")
    return info


def bloqueantes_revisor(texto):
    """Bloqueantes del JSON del revisor (el comentario «revisión de Kiro» trae review[-2500:], que termina en ese JSON)."""
    for m in reversed(list(re.finditer(r'\{\s*"veredicto"', texto or ""))):
        try:
            j, _ = json.JSONDecoder().raw_decode(texto[m.start():])
            bl = [b for b in j.get("bloqueantes") or [] if isinstance(b, dict) and b.get("archivo") and b.get("fallo")]
        except Exception:
            continue
        if bl:
            return "Bloqueantes del revisor (corrige SOLO esto):\n" + "\n".join(
                f"- {b.get('archivo')}:{b.get('linea', '?')} — {b.get('fallo')} → {b.get('arreglo', '')}" for b in bl)
    return ""


def semilla(info, d, hasta):
    """Bloqueantes de la última ronda para la tarjeta nueva. El feedback del último BLOCKED si vino entero (línea nueva o
    cabecera conocida, sin recorte); si no, la lista completa del JSON del revisor o el comentario de esa etapa en la
    última ronda; en último caso, lo que haya del feedback."""
    fb = info["fb"]
    if fb and info["fuente"] in ("línea", "cabecera") and "caracteres omitidos" not in fb:
        return fb[:3000]
    rondas = rondas_runner(d, hasta)
    ultima = rondas.get(max(rondas), []) if rondas else []
    pref = {"gates": "gates en rojo", "fail-to-pass": "fail-to-pass", "auditor": "auditor", "atacante": "atacante",
            "revisor": "revisión de Kiro", "suite": "suite completa en rojo"}.get(info["causa"], "\0")
    for b in reversed(ultima):
        if b.startswith(pref):
            return (bloqueantes_revisor(b) if info["causa"] == "revisor" else "") or b[:3000]
    return fb[:3000]


def nota_del_operador(d, desde):
    """Alguien (no el runner ni autoreparar) comentó la tarjeta después del bloqueo: la está mirando una persona."""
    return any(isinstance(c, dict) and int(c.get("created_at") or 0) >= desde
               and not str(c.get("author") or "").startswith("kiro-runner")
               and not str(c.get("body") or "").startswith(("[autoreparar]", "BLOCKED:"))
               for c in d.get("comments") or [])


def reencolar(t, motivo_txt):
    if SECO:
        print(f"[seco] reencolaría {t['id']} «{t['title'][:80]}» con este agregado:\n{motivo_txt[:2500]}")
        return f"{t['id']}-seco"
    extra = f"\n\nREENCOLADA AUTOMÁTICAMENTE (autoreparar.py, {time.strftime('%d-%m %H:%M')}): la tarjeta anterior ({t['id']}) se trabó porque {motivo_txt}"
    r = subprocess.run(["hermes", "kanban", "create", t["title"], "--assignee", t["assignee"], "--workspace",
                        f"{t['workspace_kind']}:{t['workspace_path']}", "--body-file", "-", "--idempotency-key",
                        f"auto-{t['id']}-{int(time.time())}", "--max-runtime", "3h", "--priority",
                        str(max(int(t.get("priority") or 0), 7)), "--json"],
                       input=(t.get("body") or "") + extra, capture_output=True, text=True)
    o = r.stdout
    j = json.loads(o[o.find("{"):])
    nuevo = j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
    kb("comment", t["id"], f"[autoreparar] sigue en {nuevo}")
    kb("archive", t["id"])
    # si la tarjeta era parte de una spec, la spec sigue a la nueva (avisos al pedido, dependencias de merge-auto)
    try:
        import sys
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import fischer_discord as fd
        with fd.estado("specs") as st:
            for s in st["specs"].values():
                if t["id"] in (s.get("impl_cards") or []):
                    s["impl_cards"] = [nuevo if c == t["id"] else c for c in s["impl_cards"]]
                if s.get("impl_card") == t["id"]:
                    s["impl_card"] = nuevo
    except Exception as e:
        print("no pude actualizar la spec:", e)
    return nuevo


def avisar(texto):
    """Aviso en #infra sin mención. True si salió."""
    if SECO:
        print("[seco] aviso en #infra:\n" + texto)
        return True
    try:
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import fischer_discord as fd
        ch = json.loads((HOME / "pipeline" / "state" / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto)
        return True
    except Exception as e:
        print("no pude avisar:", e)
        return False


def guardar(st):
    if not SECO:
        ST_F.write_text(json.dumps(st, ensure_ascii=False, indent=1))


def no_converge(t, d, motivo, desde, st, ahora):
    """7-nov (B89): segunda vuelta automática de un «no converge», una sola por título. Devuelve ("accion", línea),
    ("aviso", clave, 3 líneas) o None (lo está mirando una persona)."""
    tid, titulo = t["id"], t["title"]
    info = info_no_converge(motivo, d, desde)
    host = dueno({**t, **(d.get("task") or {}), "created_at": ahora})
    repo = repo_excluido({**t, **(d.get("task") or {})})
    previa = st["no_converge"].get(titulo)
    cab = f"⏸️ `{tid}` {titulo[:90]}\nNo converge (causa={info['causa']}, ronda {info['ronda']}, {host}). "

    def aviso(clave, por_que, que_hacer):
        return ("aviso", f"{clave}:{tid}", cab + f"No la reencolo: {por_que}.\n{que_hacer}")
    if repo:
        return aviso("nc", f"el repo {repo} no recibe acciones automáticas", "La decide el operador (o Juan).")
    if previa:
        return aviso("nc", f"ya tuvo su segunda vuelta automática ({previa.get('de')} → {previa.get('a')}, "
                           f"{time.strftime('%d-%m %H:%M', time.gmtime(previa.get('ts', 0)))} UTC)",
                     "Retomarla a mano con instrucción (B88) o cerrarla.")
    antes = [e for e in d.get("events") or [] if e.get("kind") in ("blocked", "block_loop_detected")
             and int(e.get("created_at") or 0) < desde and NC_RE.search(str((e.get("payload") or {}).get("reason") or ""))]
    if antes:
        return aviso("nc", "esta misma tarjeta ya no había convergido antes y la retomaron: ya tuvo su segunda vuelta",
                     "Retomarla a mano con instrucción (B88) o cerrarla.")
    if st["por_titulo"].get(titulo, 0) >= MAX_POR_TAREA:
        return aviso("nc", f"ya se reencoló {st['por_titulo'][titulo]} veces por otras causas",
                     "Retomarla a mano con instrucción (B88) o cerrarla.")
    if nota_del_operador(d, desde):
        return None   # una persona comentó después del bloqueo: es suya (la alarma de 12 h sigue)
    if not info["progreso"]:
        return aviso("nc", info["por_que"], "Mirar la última ronda en la tarjeta: retomarla con instrucción (B88) o cerrarla.")
    ok, expl = margen_claude(host)
    if not ok:
        return aviso("nc-cupo", expl, "La reencolo sola en cuanto haya margen; si no llega, la mira el operador.")
    sem = semilla(info, d, desde)
    txt = (f"no convergió en {info['ronda'] or 'sus'} rondas (se trabó en: {info['causa']}). Es su segunda vuelta automática "
           "(B89, una por título): el trabajo ya hecho sigue en la rama, reutilízalo y no lo rehagas. Empieza por cerrar "
           "estos bloqueantes de la última ronda (corrige SOLO esto; si uno es un matiz del mismo mecanismo o pide algo fuera "
           f"del alcance de la spec, dilo en tu resumen en vez de agrandar el cambio):\n{sem}")
    nuevo = reencolar({**t, **(d.get("task") or {})}, txt)
    st["no_converge"][titulo] = {"ts": int(ahora), "de": tid, "a": nuevo}
    st["por_titulo"][titulo] = st["por_titulo"].get(titulo, 0) + 1
    st["hechas"] = (st["hechas"] + [tid])[-500:]
    guardar(st)   # «una vez por título» no se puede perder si algo falla después en esta pasada
    return ("accion", f"- {titulo[:90]} (no_converge, causa={info['causa']}; {expl}): {tid} → `{nuevo}`")


def olvidada(t, d, motivo, desde, st, ahora):
    """7-nov (B89): tarjeta con más de 12 h en blocked o triage (t_0f517c1d llevaba 179 h). (clave, línea) o None; avisa
    una vez cada 24 h por tarjeta."""
    desde = desde or int(float((d.get("task") or {}).get("created_at") or ahora))
    horas = (ahora - desde) / 3600
    clave = f"olv:{t['id']}"
    if horas < OLVIDADA_H or ahora - st["avisos"].get(clave, 0) < REAVISO_H * 3600:
        return None
    txt, es_tb = texto_causa(motivo)
    if NC_RE.search(motivo):
        i = info_no_converge(motivo, d, desde)
        resumen = f"no converge (causa={i['causa']}, ronda {i['ronda']})"
    else:
        resumen = re.sub(r"^\[kiro-runner\]\s*", "", (txt if es_tb else motivo).strip().split("\n", 1)[0])[:150]
    return clave, f"- `{t['id']}` {horas:.0f} h en {t.get('status')} · {t['title'][:80]} · {resumen or 'sin motivo'}"


def main():
    st = json.loads(ST_F.read_text()) if ST_F.exists() else {"por_titulo": {}, "hechas": []}
    st.setdefault("no_converge", {})   # 7-nov (B89): título -> {ts, de, a}; se borra a los 90 días
    st.setdefault("avisos", {})        # 7-nov (B89): «olv:|nc:|nc-cupo:|tb:<tid>» -> ts del último aviso; se borra a los 14 días
    ahora = time.time()
    st["no_converge"] = {k: v for k, v in st["no_converge"].items() if ahora - v.get("ts", 0) < 90 * 86400}
    st["avisos"] = {k: v for k, v in st["avisos"].items() if ahora - v < 14 * 86400}
    acciones, avisos, olvidadas = [], [], {}
    for t in tarjetas():
        if t.get("status") not in ("triage", "blocked"):
            continue
        try:
            d = show_json(t["id"])
            motivo, desde = ultimo_motivo(d)
            texto, es_tb = texto_causa(motivo)
        except Exception as e:
            print(time.strftime("%F %T"), "no pude leer el bloqueo de", t["id"], repr(e)[:300])
            continue
        full = d.get("task") or {}
        try:
            o = olvidada(t, d, motivo, desde, st, ahora)
            if o:
                olvidadas[t["id"]] = o
        except Exception as e:
            print(time.strftime("%F %T"), "alarma de olvidadas falló en", t["id"], repr(e)[:300])
        if t["id"] in st["hechas"]:
            continue
        conocida = False
        for nombre, rx, explicacion in CAUSAS:
            if not rx.search(texto):
                continue
            conocida = True
            if nombre == "no_converge":
                try:
                    r = no_converge(t, d, motivo, desde, st, ahora)
                    if r and r[0] == "accion":
                        acciones.append(r[1])
                        olvidadas.pop(t["id"], None)   # recién reencolada: ya no está olvidada
                    elif r and r[1] not in st["avisos"]:
                        avisos.append(r[1:])
                except Exception as e:
                    print(time.strftime("%F %T"), "no_converge falló en", t["id"], repr(e)[:300])
                break
            if explicacion == "NO_TOCAR":   # 17-nov (paso 0): repo congelado; se trabaja en el monorepo
                if f"cong:{t['id']}" not in st["avisos"]:
                    avisos.append((f"cong:{t['id']}", f"🧊 `{t['id']}` {t['title'][:90]}\nEl repo de esta app está congelado "
                                                       "(se trabaja en el monorepo): no la reencolo."))
                break
            n = st["por_titulo"].get(t["title"], 0)
            if n >= MAX_POR_TAREA:
                break   # ya se reencoló dos veces: que lo mire el operador
            if nombre in CON_CPU and not cpu_libre():
                break   # con la CPU saturada volvería a caer: espera a la pasada en que el steal baje
            if nombre in CON_CLAUDE and not (explicacion == "DESBLOQUEAR" and t.get("status") != "blocked"):
                # 7-nov (B89): sin cupo o timeout: solo si la máquina que la va a programar tiene Claude con margen
                try:
                    reenc = explicacion != "DESBLOQUEAR"   # la reencolada es una tarjeta nueva: se reparte como creada ahora
                    host = dueno({**t, **full, **({"created_at": ahora} if reenc else {})})
                    ok, expl = margen_claude(host)
                except Exception as e:
                    ok, expl = False, f"no pude mirar el cupo: {e!r}"[:200]
                if not ok:
                    print(time.strftime("%F %T"), t["id"], nombre, "espera cupo:", expl)
                    break
            if explicacion == "DESBLOQUEAR" and t.get("status") == "blocked":
                kb("comment", t["id"], f"[autoreparar] bloqueo conocido ({nombre}): se retoma desde el estado guardado.")
                kb("unblock", t["id"])
                nuevo = t["id"] + " (desbloqueada)"
            elif explicacion == "DESBLOQUEAR":
                break
            else:
                nuevo = reencolar({**t, **full}, explicacion)
            st["por_titulo"][t["title"]] = n + 1
            st["hechas"] = (st["hechas"] + [t["id"]])[-500:]
            acciones.append(f"- {t['title'][:90]} ({nombre}): {t['id']} → `{nuevo}`")
            olvidadas.pop(t["id"], None)
            break
        if es_tb and not conocida and f"tb:{t['id']}" not in st["avisos"]:
            # 7-nov (B89): un traceback que no es una causa conocida es un bug del runner: no se desbloquea, se avisa
            avisos.append((f"tb:{t['id']}", f"🐞 `{t['id']}` {t['title'][:90]}\nSe trabó por un error del runner, no por el "
                                            f"trabajo: `{(texto.splitlines() or [''])[0][:200]}`\nNo la desbloqueo: revisar "
                                            "el runner (~/pipeline/kiro-runner.log) antes de retomarla."))
    # una tarjeta con aviso propio en esta pasada no se repite en la lista de olvidadas (su recordatorio va en 24 h)
    con_aviso = {k.split(":", 1)[1] for k, _ in avisos}
    olvidadas = [o for tid, o in olvidadas.items() if tid not in con_aviso]
    guardar(st)
    if acciones:
        avisar("🔧 Auto-reparador: reencolé tareas trabadas por causas conocidas (no por el trabajo):\n" + "\n".join(acciones))
    try:
        # 7-nov (B89): avisos de «no converge» sin segunda vuelta, tracebacks del runner y tarjetas olvidadas. La marca de
        # «ya avisé» se guarda solo si el aviso salió.
        if avisos and avisar("⚠️ Auto-reparador: tarjetas trabadas que no retomo solo:\n\n" + "\n\n".join(a for _, a in avisos)):
            st["avisos"].update({k: int(ahora) for k, _ in avisos})
            st["avisos"].update({f"olv:{tid}": int(ahora) for tid in con_aviso})
        if olvidadas and avisar(f"⏰ Tarjetas con más de {OLVIDADA_H} h en blocked o triage (aviso una vez cada {REAVISO_H} h "
                                "por tarjeta):\n" + "\n".join(l for _, l in olvidadas)):
            st["avisos"].update({k: int(ahora) for k, _ in olvidadas})
        guardar(st)
    except Exception as e:
        print(time.strftime("%F %T"), "avisos B89 fallaron:", repr(e)[:300])
    print(time.strftime("%F %T"), len(acciones), "reencoladas,", len(avisos), "avisos,", len(olvidadas), "olvidadas")
    for a in acciones + [x for _, x in avisos] + [x for _, x in olvidadas]:
        print(a)


if __name__ == "__main__":
    main()
