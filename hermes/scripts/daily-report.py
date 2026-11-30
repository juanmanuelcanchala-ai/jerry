#!/usr/bin/env python3
"""Reporte diario de Fischer (cron sin LLM, 23:59 hora de Colombia).
Qué se hizo en el día y métricas del pipeline para irlo afinando. Se envía a #reporte-diario
y se guarda en ~/pipeline/reportes/<fecha>.json para comparar con días anteriores."""
import json, os, re, subprocess, time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

HOME = Path.home()
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
STATE = HOME / "pipeline" / "state"
OUTDIR = HOME / "pipeline" / "reportes"
COL = timezone(timedelta(hours=-5))
# 23-nov: + el monorepo (desde el 17-nov los merges entran ahí; los repos viejos están archivados)
REPOS = ["Funnelchat", "nova", "conversations", "accounts", "communities", "super-agents", "stats", "whalinks-api", "new-frontend-library"]
# 23-nov: los encargos (~/pipeline/encargo.py) son el grueso del trabajo desde el corte al monorepo (360 en 7 días contra 136
# tarjetas) y el reporte solo contaba el kanban. Estados de encargo.py: en_cola, corriendo, pausado, entregando, terminado,
# sin_terminar, error_lanzar; «cancelado» lo pone el operador.
ENCARGOS = HOME / "encargos"
ENC_FALLA = ("sin_terminar", "error_lanzar")
ENC_ORIGEN = (("pasada-prs", "pasadas de PRs"), ("auto:", "encargos-auto"), ("novedad:", "novedades"), ("sentry:", "Sentry"))
PR_RE = re.compile(r"https://github\.com/Funnelchat20/[\w.-]+/pull/\d+", re.I)


def sh(*a, timeout=120):
    r = subprocess.run(a, env=ENV, capture_output=True, text=True, timeout=timeout)
    return r.stdout


def kb_json(*a):
    out = sh("hermes", "kanban", *a)
    try:
        return json.loads(out[out.index("{") if out.lstrip().startswith("{") else out.index("["):])
    except Exception:
        return {}


DRY = False


def lbl(title, n=80):
    """'[repo#N] Título' -> 'repo#N · Título'."""
    return re.sub(r"^\[([^\]]+)\]\s*", r"\1 · ", title)[:n]


def kind(title):
    if title.startswith("[revisar"):
        return "review"
    if title.startswith("[impacto"):
        return "impact"
    if title.startswith("[bench"):
        return "bench"
    if title.startswith("[spec"):
        return "spec"     # el PO escribió una spec: no es un issue resuelto
    return "issue"


def _pr(u):
    m = PR_RE.match(str(u or "").strip())
    return m.group(0).lower() if m else None


def _num(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def encargos(since, prod=()):
    """Encargos de la ventana. nuevos: creados desde `since`; terminados: terminado_at desde `since` (fallidos aparte los que
    no se pudieron entregar); fallidos: sin_terminar/error_lanzar que cambiaron desde `since`; prs: los de «prs» del
    ENTREGA.json de los terminados (los PRs que anotó la entrega, los que cierran issues: no todo PR que abrió el encargo);
    prs_en_prod: eventos «produccion» de `prod` (los de la ventana) cuyo PR anotó un encargo de cualquier fecha.
    origen: de los nuevos, por la clave (pasadas, encargos-auto, novedades, Sentry) o por quién."""
    r = {"nuevos": 0, "terminados": 0, "fallidos": 0, "cancelados": 0, "en_curso": 0, "en_espera": 0, "prs": 0,
         "prs_en_prod": 0, "origen": Counter(), "fallas": []}
    prs_todos, prs_ventana = set(), set()
    for e in sorted(ENCARGOS.glob("*/estado.json")) if ENCARGOS.exists() else []:
        try:
            st = json.loads(e.read_text())
            mt = e.stat().st_mtime
        except Exception:
            continue
        if not isinstance(st, dict):   # un estado.json que es JSON pero no un objeto no tumba el reporte
            continue
        est, ent = st.get("estado"), str(st.get("entrega") or "")
        try:
            prs = {p for p in (_pr(x.get("pr")) for x in json.loads((e.parent / "ENTREGA.json").read_text()).get("prs") or []
                               if isinstance(x, dict)) if p}
        except Exception:
            prs = set()
        prs_todos |= prs
        if _num(st.get("creado_at")) >= since:
            r["nuevos"] += 1
            clave = str(st.get("clave") or "")
            r["origen"][next((n for p, n in ENC_ORIGEN if clave.startswith(p)),
                             "de Juan" if st.get("de_juan") else "del equipo")] += 1
        if est == "terminado" and _num(st.get("terminado_at")) >= since:
            if ent.startswith("falló"):
                r["fallidos"] += 1
                r["fallas"].append(f"{st.get('id') or e.parent.name}: no se pudo entregar")   # el error puede traer un número
            else:
                r["terminados"] += 1
            prs_ventana |= prs
        elif est in ENC_FALLA and mt >= since:
            r["fallidos"] += 1
            r["fallas"].append(f"{st.get('id') or e.parent.name}: {est}")
        elif est == "cancelado" and mt >= since:
            r["cancelados"] += 1
        elif est in ("corriendo", "entregando"):
            r["en_curso"] += 1
        elif est in ("en_cola", "pausado"):
            r["en_espera"] += 1
    r["prs"] = len(prs_ventana)
    r["prs_en_prod"] = len({p for p in (_pr(x.get("pr")) for x in prod if isinstance(x, dict) and x.get("evento") == "produccion")
                            if p in prs_todos})
    return r


def main():
    now = time.time()
    last_f = STATE / "daily-report-last"
    since = float(last_f.read_text()) if last_f.exists() else now - 86400
    since = max(since, now - 36 * 3600)
    day = datetime.now(COL).strftime("%Y-%m-%d")

    tasks = kb_json("list", "--json")
    tasks = tasks if isinstance(tasks, list) else tasks.get("tasks", [])
    tasks = [t for t in tasks if str(t.get("assignee", "")).startswith(("kiro-", "coder", "revisor"))]

    m = Counter()
    rounds, durations, blocked, done_issues, slow, impacts_hit, reviews_bloq = [], [], [], [], [], [], []
    causes = Counter()
    for t in tasks:
        ev_recent = (t.get("completed_at") or 0) >= since or (t.get("created_at") or 0) >= since or t.get("status") == "running"
        if not ev_recent:
            continue
        d = kb_json("show", t["id"], "--json")
        task = d.get("task", t)
        k = kind(task["title"])
        evs = d.get("events") or []
        cs = [c for c in d.get("comments") or [] if (c.get("created_at") or 0) >= since]
        status = task.get("status")
        res = (task.get("result") or "").strip()
        last_done = max([e.get("created_at", 0) for e in evs if e.get("kind") in ("completed", "done")] + [task.get("completed_at") or 0])
        last_block = max([e.get("created_at", 0) for e in evs if e.get("kind") == "blocked"] + [0])
        if (task.get("created_at") or 0) >= since and k == "issue" and not task["title"].startswith("[verificar"):
            m["issues_tomadas"] += 1
        for c in cs:
            b = c.get("body") or ""
            if "gates en rojo" in b:
                causes["gates (tests/lint) en rojo"] += 1
            if "revisión de Kiro" in b and "VEREDICTO: CAMBIOS" in b:
                causes["la revisión pidió cambios"] += 1
            if "suite completa en rojo" in b:
                causes["regresiones en la suite completa"] += 1
            if "fail-to-pass rc=1" in b:
                causes["tests que no prueban el bug"] += 1
        if k == "issue":
            if status == "done" and last_done >= since:
                if res.startswith("Obsoleta"):
                    m["issues_obsoletas"] += 1
                elif task["title"].startswith("[verificar"):
                    m["verificaciones_ok"] += 1
                else:
                    m["issues_resueltas"] += 1
                    r = max([int(x) for c in d.get("comments") or [] for x in re.findall(r"ronda (\d+)", c.get("body") or "")] or [1])
                    rounds.append(r)
                    claimed = min([e.get("created_at", 0) for e in evs if e.get("kind") == "claimed"] or [task.get("started_at") or last_done])
                    mins = max(1, int((last_done - claimed) / 60))
                    durations.append(mins)
                    slow.append((mins, task["title"]))
                    done_issues.append(f"{lbl(task['title'])} ({r} ronda{'s' if r > 1 else ''}, {mins} min)")
            elif status == "blocked" and last_block >= since:
                m["issues_bloqueadas"] += 1
                why = ""
                for e in reversed(evs):
                    if e.get("kind") == "blocked":
                        p = e.get("payload")
                        why = str(p.get("reason") if isinstance(p, dict) else p)
                        break
                why = re.sub(r"^\[kiro-runner\]\s*", "", why)
                if "Último feedback:" in why:
                    head, fb = why.split("Último feedback:", 1)
                    fb = next((l.strip(" -*#") for l in fb.splitlines() if len(l.strip(" -*#")) > 25 and not l.strip().startswith(("VEREDICTO", "Cambios"))), "")
                    why = head.strip().rstrip(".") + (f" → {fb}" if fb else "")
                why = why.split("\n")[0][:160]
                blocked.append(f"{lbl(task['title'], 70)}: {why}")
            elif status == "running":
                m["issues_en_curso"] += 1
            elif status == "ready":
                m["issues_en_cola"] += 1
        elif k == "review" and status == "done" and last_done >= since:
            m["prs_revisados"] += 1
            if "bloqueantes" in res:
                reviews_bloq.append(task["title"])
        elif k == "impact" and last_done >= since and status in ("done", "blocked"):
            m["merges_analizados"] += 1
            if res.startswith("Sin impacto"):
                m["impacto_sin"] += 1
            else:
                m["impacto_con"] += 1
                impacts_hit.append(re.sub(r"^\[impacto nova\]\s*", "", task["title"])[:80] + (" (bloqueado)" if status == "blocked" else ""))
    m["issues_en_cola"] = sum(1 for t in tasks if t.get("status") == "ready" and kind(t["title"]) == "issue")

    # créditos de Kiro: revisiones/análisis (log del runner) + implementación (log del gateway de Kiro)
    credits = 0.0
    for line in (HOME / "pipeline" / "kiro-runner.log").read_text(errors="ignore").splitlines()[-5000:]:
        mm = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) kiro .*?: ([\d.]+) creditos", line)
        if mm and datetime.strptime(mm.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() >= since:
            credits += float(mm.group(2))
    uf = HOME / ".claude-gateway" / "usage.jsonl"
    if uf.exists():
        for l in uf.read_text(errors="ignore").splitlines()[-5000:]:
            try:
                r = json.loads(l)
                if r.get("source") == "kiro" and datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).timestamp() >= since:
                    credits += float(r.get("credits") or 0)
            except Exception:
                pass
    try:
        lim = json.loads((STATE / "limits.json").read_text())
    except Exception:
        lim = {}
    kiro_month = (lim.get("kiro") or {}).get("last", {})

    # merges del equipo hoy (todas las ramas que entraron a main en los repos vigilados)
    since_iso = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    merges = Counter()
    for repo in REPOS:
        out = sh("gh", "pr", "list", "-R", f"Funnelchat20/{repo}", "--state", "merged", "--search", f"merged:>={since_iso}",
                 "--limit", "300", "--json", "number")
        try:
            merges[repo] = len(json.loads(out or "[]"))
        except Exception:
            pass

    # infra
    log = (HOME / "pipeline" / "kiro-runner.log").read_text(errors="ignore").splitlines()[-3000:]
    def in_win(l):
        mm = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", l)
        return mm and datetime.strptime(mm.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() >= since
    restarts = sum(1 for l in log if in_win(l) and "kiro-runner iniciado" in l)
    orphans = sum(int(x) for l in log if in_win(l) for x in re.findall(r"recuperé (\d+)", l))
    load = os.getloadavg()
    disk = sh("df", "-h", "/").splitlines()[-1].split()

    # comparación con el reporte anterior
    prev = sorted(OUTDIR.glob("*.json"))
    prev = json.loads(prev[-1].read_text()) if prev else {}

    def delta(key, val):
        if key not in prev:
            return ""
        dv = val - prev[key]
        return f" ({'+' if dv >= 0 else ''}{dv:g} vs. ayer)" if dv else " (= ayer)"

    first_ok = sum(1 for r in rounds if r == 1)
    data = {
        "fecha": day, **{k: v for k, v in m.items()},
        "rondas_media": round(sum(rounds) / len(rounds), 2) if rounds else 0,
        "primera_ronda_pct": round(100 * first_ok / len(rounds)) if rounds else 0,
        "minutos_mediana": median(durations) if durations else 0,
        "creditos_kiro": round(credits, 1), "merges_equipo": sum(merges.values()),
        "reinicios": restarts, "huérfanas_recuperadas": orphans, "causas": dict(causes),
    }

    L = [f"**Fischer · reporte del {day}**", ""]
    # Lo que de verdad salió: produccion.jsonl (lo escribe merge-auto en cada salida a producción)
    prod = []
    try:
        for l in (Path.home() / "pipeline" / "state" / "produccion.jsonl").read_text().splitlines():
            e = json.loads(l)
            if e.get("ts", 0) >= since:
                prod.append(e)
    except Exception:
        pass
    salidas = [e for e in prod if e.get("evento") == "produccion"]
    issues_prod = sorted({i for e in salidas for i in e.get("issues") or []})
    reqs = [e for e in prod if e.get("evento") == "req_finalizado"]
    L.append("**En producción** (lo que de verdad salió)")
    L.append(f"- Cambios: **{len(salidas)}** · issues de GitHub resueltos: **{len(issues_prod)}**"
             + (f" ({', '.join(issues_prod[:10])})" if issues_prod else "") + f" · requerimientos terminados: **{len(reqs)}**")
    L.append("")
    L.append("**Encargos** (pedidos del equipo y de Juan, pasadas de PRs y automáticos: hoy, el grueso del trabajo)")
    try:  # como las demás secciones: si falla, el reporte sale igual (y no guarda ceros que falseen el «vs. ayer»)
        enc = encargos(since, prod)
    except Exception as e:
        enc = None
        L.append(f"- (encargos no disponibles: {str(e)[:120]})")
    if enc:
        data.update({f"encargos_{k}": enc[k] for k in ("nuevos", "terminados", "fallidos", "cancelados", "prs", "prs_en_prod")})
        L.append(f"- Nuevos: **{enc['nuevos']}**{delta('encargos_nuevos', enc['nuevos'])} · terminados: **{enc['terminados']}**"
                 f"{delta('encargos_terminados', enc['terminados'])} · fallidos: **{enc['fallidos']}** · cancelados: {enc['cancelados']}"
                 f" · en curso: {enc['en_curso']} · esperando turno: {enc['en_espera']}")
        L.append(f"- PRs anotados en las entregas (los que cierran issues): **{enc['prs']}** · PRs de encargos que salieron a "
                 f"producción: **{enc['prs_en_prod']}**")
        if enc["origen"]:
            L.append("- Por origen: " + " · ".join(f"{k} {v}" for k, v in enc["origen"].most_common()))
        if enc["fallas"]:
            L.append("**Encargos que no terminaron** (~/encargos/<id>/encargo.log)")
            L += [f"- {x}" for x in enc["fallas"][:8]]
    L.append("")
    L.append("**Tarjetas de trabajo** (terminadas = PR abierto, todavía no en producción)")
    L.append(f"- Terminadas: **{m['issues_resueltas']}**{delta('issues_resueltas', m['issues_resueltas'])} · tomadas: {m['issues_tomadas']} · "
             f"bloqueadas: {m['issues_bloqueadas']} · saltadas por obsoletas: {m['issues_obsoletas']} · verificaciones OK: {m['verificaciones_ok']}")
    L.append(f"- En curso: {m['issues_en_curso']} · en cola: {m['issues_en_cola']}")
    for x in done_issues[:12]:
        L.append(f"  - {x}")
    if blocked:
        L.append("**Bloqueadas (te necesitan)**")
        L += [f"- {b}" for b in blocked[:8]]
    L.append("")
    L.append("**Métricas del pipeline**")
    if rounds:
        L.append(f"- Rondas por issue: **{data['rondas_media']}**{delta('rondas_media', data['rondas_media'])} · "
                 f"resueltas en la 1.ª ronda: **{data['primera_ronda_pct']}%**{delta('primera_ronda_pct', data['primera_ronda_pct'])}")
        L.append(f"- Tiempo por issue (mediana): **{data['minutos_mediana']} min**{delta('minutos_mediana', data['minutos_mediana'])}"
                 + (f" · la más lenta: {max(slow)[1][:60]} ({max(slow)[0]} min)" if slow else ""))
    if causes:
        L.append("- Rondas extra por: " + ", ".join(f"{k} ({v})" for k, v in causes.most_common()))
    L.append(f"- Créditos de Kiro hoy: **{data['creditos_kiro']}**{delta('creditos_kiro', data['creditos_kiro'])}"
             + (f" · mes: {kiro_month.get('used', 0):.0f}/{kiro_month.get('total', 0):.0f} ({kiro_month.get('pct', 0):.0f}%)" if kiro_month else "")
             + " (incluye implementación, revisiones de PRs y análisis de impacto)")
    c5 = (lim.get("claude_five_hour") or {}).get("pct")
    c7 = (lim.get("claude_seven_day") or {}).get("pct")
    if c7 is not None:
        L.append(f"- Claude: ventana 5 h {c5:.0f}% · semanal {c7:.0f}% (Fischer solo usa Claude para hablar contigo)")
    L.append("")
    L.append("**Equipo y Nova**")
    L.append(f"- Merges del equipo hoy: **{data['merges_equipo']}** (" + ", ".join(f"{r} {n}" for r, n in merges.most_common() if n) + ")")
    L.append(f"- Merges analizados para Nova: {m['merges_analizados']} · sin impacto: {m['impacto_sin']} · **la desactualizan o rompen: {m['impacto_con']}**")
    L += [f"  - {x}" for x in impacts_hit[:8]]
    L.append(f"- PRs de compañeros revisados: {m['prs_revisados']}" + (f" · con bloqueantes: {len(reviews_bloq)}" if reviews_bloq else ""))
    L.append("")
    try:  # marcador de calidad de los fixes (scorecard.py)
        import importlib.util
        spec = importlib.util.spec_from_file_location("scorecard", Path(__file__).with_name("scorecard.py"))
        sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
        sc_s, sc_board, sc_lec = sc.main(dry=DRY)
        L += sc.section(sc_s, sc_board, sc_lec)
        data["calidad"] = sc_s
        if sc_s.get("rehecho"):
            tips_pre = f"{sc_s['rehecho']} fix(es) de Fischer los rehízo el equipo: falta avisar en GitHub cuando hay parche listo"
            data.setdefault("avisos", []).append(tips_pre)
    except Exception as e:
        L.append(f"- (marcador de calidad no disponible: {str(e)[:120]})")
    try:  # comparación A/B de programadores (ab-report.py)
        import importlib.util
        spec = importlib.util.spec_from_file_location("abr", Path(__file__).with_name("ab-report.py"))
        abr = importlib.util.module_from_spec(spec); spec.loader.exec_module(abr)
        ab = abr.section()
        if ab:
            L += [""] + ab
            data["ab"] = abr.stats()[0]
    except Exception as e:
        L.append(f"- (comparación A/B no disponible: {str(e)[:120]})")
    try:  # evaluador del laboratorio: traspasos entre perfiles y gatekeeper en sombra
        lab = subprocess.run(["python3", str(Path.home() / "pipeline" / "trazas.py"), "--resumen", "--dias", "1"],
                             capture_output=True, text=True, timeout=120).stdout.strip()
        gk = subprocess.run(["python3", str(Path.home() / "pipeline" / "gatekeeper-sombra.py"), "--dias", "14"],
                            capture_output=True, text=True, timeout=300).stdout.strip()
        if lab or gk:
            L += ["", "**Laboratorio (mapa de agentes)**"] + [x for x in (lab + "\n" + gk).splitlines() if x.strip()][:30]
    except Exception as e:
        L.append(f"- (evaluador del laboratorio no disponible: {str(e)[:120]})")
    L.append("")
    try:  # 23-nov (alarmas): fotos de los VPS y vigilantes que fallan en silencio (~/pipeline/vigia-salud.py)
        import importlib.util
        spec = importlib.util.spec_from_file_location("vigia_salud", HOME / "pipeline" / "vigia-salud.py")
        vsa = importlib.util.module_from_spec(spec); spec.loader.exec_module(vsa)
        vs_r = vsa.seccion_reporte()
        L += vs_r["lineas"] + [""]
        data["vigilantes_fallando"], data["vps_sin_foto"] = vs_r["fallando"], vs_r["sin_foto"]
        if vs_r["fallando"]:
            data.setdefault("avisos", []).append(f"{len(vs_r['fallando'])} vigilante(s) fallan hace más de 24 h aunque su unidad "
                                                 "sale bien: " + ", ".join(vs_r["fallando"]))
        if vs_r["sin_foto"]:
            data.setdefault("avisos", []).append("VPS sin foto de estado: " + ", ".join(vs_r["sin_foto"]))
    except Exception as e:
        L += [f"- (vigilancia de Jerry no disponible: {str(e)[:120]})", ""]
    L.append("**Servidor**")
    L.append(f"- Reinicios del runner: {restarts} · tareas huérfanas recuperadas: {orphans} · carga {load[0]:.1f}/{os.cpu_count()} núcleos · disco {disk[2]} de {disk[1]}")
    # qué mirar mañana
    tips = []
    if causes and causes.most_common(1)[0][0] == "la revisión pidió cambios":
        tips.append("la revisión es la que más rondas cuesta: revisar si sus pedidos son corregibles en el diff")
    if causes.get("tests que no prueban el bug"):
        tips.append("Kiro escribe tests que no reproducen el bug: reforzar el encargo con el caso del issue")
    if m["issues_bloqueadas"] > m["issues_resueltas"]:
        tips.append("más bloqueadas que resueltas: hay decisiones tuyas pendientes en #bloqueados")
    if m["issues_obsoletas"]:
        tips.append(f"{m['issues_obsoletas']} issue(s) ya las resolvía alguien más: coordinar con el equipo qué toma Fischer")
    if enc and enc["fallidos"]:
        tips.append(f"{enc['fallidos']} encargo(s) no terminaron o no se entregaron: ver python3 ~/pipeline/encargo.py estado")
    tips += data.get("avisos", [])
    if restarts > 2:
        tips.append("muchos reinicios: revisar memoria y procesos colgados")
    if tips:
        L.append("")
        L.append("**Qué mirar mañana**")
        L += [f"- {t}" for t in tips]

    if not DRY:
        OUTDIR.mkdir(parents=True, exist_ok=True)
        (OUTDIR / f"{day}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False))
        last_f.write_text(str(now))

    # enviar en trozos a #reporte-diario. 26-nov (Jerry sin Discord): por jerry-aviso (diario de la Torre y, sin
    # state/discord-solo-github, Discord como antes); sin mapa de canales, por hermes send como antes
    try:
        cid = json.loads((STATE / "discord-channels.json").read_text())["reporte-diario"]
        target = f"discord:{cid}"
    except Exception:
        target = "discord"
    aviso = HOME / ".local" / "bin" / "jerry-aviso"
    chunk, chunks = "", []
    for line in L:
        if len(chunk) + len(line) + 1 > 1850:
            chunks.append(chunk)
            chunk = ""
        chunk += line + "\n"
    chunks.append(chunk)
    for c in chunks:
        if c.strip() and DRY:
            print(c)
        elif c.strip() and target != "discord" and aviso.exists():
            subprocess.run([str(aviso), "reporte-diario", "-"], input=c, env={**ENV, "NOVEDADES_EMISOR": "daily-report.py"},
                           capture_output=True, text=True, timeout=60)
        elif c.strip():
            subprocess.run(["hermes", "send", "-t", target, "-q"], input=c, env=ENV, capture_output=True, text=True, timeout=60)


if __name__ == "__main__":
    import sys
    DRY = "--dry" in sys.argv  # imprime el reporte sin enviarlo ni guardar estado
    main()
