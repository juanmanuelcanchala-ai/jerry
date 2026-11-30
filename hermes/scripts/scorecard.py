#!/usr/bin/env python3
"""Marcador de calidad de los fixes de Fischer (lo usa daily-report.py; también corre solo: scorecard.py [--dry]).

Para cada issue que Fischer entregó como resuelta mira qué pasó después en GitHub y le pone nota:
  A  único que lo resolvió (o mejor que el equipo), fix correcto y mínimo, test que prueba el bug
  B  correcto, pero el equipo lo hizo igual o mejor en algo
  C  causa parcial o fix incompleto
  D  causa equivocada, diagnóstico sin código o trabajo perdido (issue cerrada antes de entregar)
  ?  sin comparar todavía (nadie más la tocó): nota provisional, se re-evalúa cuando cambie la issue
Reglas deterministas primero; si hay un PR del equipo para la misma issue, Kiro (solo lectura) compara los dos diffs.
Historial en ~/pipeline/state/scorecard.json y una línea por día en ~/pipeline/reportes/scorecard.csv.
"""
import json, os, re, subprocess, sys, time, calendar
from pathlib import Path

HOME = Path.home()
STATE_F = HOME / "pipeline" / "state" / "scorecard.json"
CSV_F = HOME / "pipeline" / "reportes" / "scorecard.csv"
ENTREGAS = HOME / "pipeline" / "entregas"
PROMPTS = HOME / "pipeline" / "state" / "prompts"
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
# 17-nov (cuenta propia, Juan: «que todo salga desde Jerry»): antes ME = "juanmanuelcanchala-ai" y se saltaba TODO PR de esa
# cuenta. Un PR es de Fischer/Jerry 2.0 si lo abrió una de sus cuentas (la de Juan, histórica, o jerry-funnelchat) en una rama
# agent/* o hermes/* (B79, misma regla que kiro-runner.pr_de_jerry). Los de Juan en otras ramas y los de Jerry 1.0 son del equipo.
JERRY_LOGINS = frozenset({"jerry-funnelchat", "juanmanuelcanchala-ai"})
RAMAS_JERRY = ("agent/", "hermes/")


def pr_de_jerry(p):
    login = str((p.get("author") or {}).get("login") or "").lower()
    return login in JERRY_LOGINS and str(p.get("headRefName") or "").startswith(RAMAS_JERRY)

REPO_DIR = {"nova": HOME / "repos" / "nova", "super-agents": HOME / "Funnelchat" / "super-agents",
            "conversations": HOME / "Funnelchat" / "conversations", "accounts": HOME / "Funnelchat" / "accounts",
            "communities": HOME / "Funnelchat" / "communities"}
MAX_KIRO = 4  # comparaciones con Kiro por corrida (créditos)


def run(args, inp=None, cwd=None, timeout=600):
    r = subprocess.run(args, input=inp, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout


def gh_json(*a):
    rc, out = run(["gh", *a])
    try:
        return json.loads(out) if rc == 0 and out.strip() else None
    except Exception:
        return None


def iso_ts(s):
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) if s else 0


def deliveries():
    """Tarjetas terminadas como resueltas ('PR: ...') o bloqueadas como diagnóstico sin código."""
    rc, out = run(["hermes", "kanban", "list", "--json"])
    d = json.loads(out or "[]")
    for t in (d if isinstance(d, list) else d.get("tasks", [])):
        m = re.match(r"^\[(?:verificar\] \[)?([\w-]+)#(\d+)\]", t["title"])
        if not m or m.group(1) not in REPO_DIR:
            continue
        res = t.get("result") or ""
        diag = t["status"] == "blocked" and "diagnóstico sin cambios de código" in (t.get("last_failure_error") or res)
        if not (t["status"] == "done" and res.startswith("PR:")) and not diag:
            continue
        yield {"key": f"{m.group(1)}#{m.group(2)}", "repo": m.group(1), "n": m.group(2), "card": t["id"],
               "at": float(t.get("completed_at") or t.get("created_at") or 0), "result": res, "diag": diag,
               "verificar": t["title"].startswith("[verificar]")}


def our_patch(x):
    for name in (f"{x['repo']}-{x['n']}.patch", f"conv-{x['n']}.patch" if x["repo"] == "conversations" else ""):
        f = ENTREGAS / name
        if name and f.exists():
            return f.read_text(errors="replace")
    br = re.search(r"`(agent/[\w./-]+)`", x["result"])
    if br:
        rc, out = run(["git", "diff", f"origin/main...{br.group(1)}"], cwd=REPO_DIR[x["repo"]])
        return out if rc == 0 else ""
    return ""


def team_prs(x):
    """PRs de otras personas que cierran o mencionan la issue."""
    prs = gh_json("pr", "list", "-R", f"Funnelchat20/{x['repo']}", "--state", "all", "--search", f"{x['n']} in:title,body",
                  "--limit", "20", "--json", "number,state,author,createdAt,mergedAt,title,body,closingIssuesReferences,headRefName") or []
    out = []
    for p in prs:
        refs = {r["number"] for r in p.get("closingIssuesReferences") or []}
        if pr_de_jerry(p):
            continue
        if int(x["n"]) in refs or re.search(rf"#{x['n']}\b", f"{p.get('title')} {p.get('body')}"):
            out.append(p)
    return out


def kiro_compare(x, ours, theirs, pr):
    PROMPTS.mkdir(parents=True, exist_ok=True)
    f = PROMPTS / f"score-{x['repo']}-{x['n']}.md"
    f.write_text(f"""Compara dos arreglos de la issue {x['key']} de Funnelchat20/{x['repo']}.
FISCHER (agente automático) entregó este parche:
{ours[:45000]}

EL EQUIPO (PR #{pr['number']} de {pr['author']['login']}, {pr['state'].lower()}) hizo esto:
{theirs[:45000]}

Califica el de FISCHER con esta rúbrica: A = mejor que el del equipo o igual de correcto y más mínimo, con test que prueba el bug;
B = correcto pero el del equipo es igual o mejor en algo; C = causa parcial o incompleto (le faltan orígenes/escenarios);
D = causa equivocada. Responde SOLO un JSON en una línea: {{"nota":"A|B|C|D","misma_causa":true|false,"motivo":"una frase",
"leccion":"una frase accionable para el pipeline o vacío"}}""")
    rc, out = run(["kiro-cli", "chat", "--no-interactive", "--wrap", "never", "--agent-engine", "v1", "--model", "claude-opus-5.5",
                   "--trust-tools=read", f"Lee {f} entero y sigue sus instrucciones. Responde solo el JSON."],
                  cwd=REPO_DIR[x["repo"]], timeout=1800)
    out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out or "")
    m = re.findall(r"\{[^{}]*\"nota\"[^{}]*\}", out)
    try:
        return json.loads(m[-1]) if m else None
    except Exception:
        return None


def grade(x, prev, kiro_left):
    """-> (registro, usó_kiro)"""
    st = gh_json("issue", "view", x["n"], "-R", f"Funnelchat20/{x['repo']}", "--json", "state,closedAt,stateReason") or {}
    closed_at = iso_ts(st.get("closedAt"))
    prs = team_prs(x)
    sig = f"{st.get('state')}|{','.join(str(p['number']) + p['state'] for p in prs)}"
    if prev and prev.get("manual") and not prev.get("sig"):
        return {**prev, "sig": sig}, False  # nota puesta a mano: se respeta hasta que la issue cambie
    if prev and prev.get("sig") == sig and prev.get("nota") != "?":
        return prev, False
    base = {"entrega": int(x["at"]), "card": x["card"], "sig": sig, "evaluado": int(time.time()),
            "equipo": [f"#{p['number']} {p['author']['login']} {p['state'].lower()}" for p in prs]}
    ours = our_patch(x)
    if x["diag"] or not ours.strip() or not re.search(r"^diff --git", ours, re.M):
        return {**base, "nota": "D", "motivo": "diagnóstico sin código presentado como resuelto", "tipo": "diagnostico"}, False
    if closed_at and closed_at < x["at"]:
        return {**base, "nota": "D", "motivo": "la issue se cerró antes de que Fischer entregara", "tipo": "perdido"}, False
    if x["verificar"]:
        return {**base, "nota": "N/A", "motivo": "verificación de trabajo existente, no fix propio", "tipo": "verificacion"}, False
    pr = next((p for p in prs if p["state"] == "MERGED"), None) or (prs[0] if prs else None)
    if pr and kiro_left > 0:
        rc, theirs = run(["gh", "pr", "diff", str(pr["number"]), "-R", f"Funnelchat20/{x['repo']}"])
        v = kiro_compare(x, ours, theirs or "", pr) if theirs.strip() else None
        if v:
            rehecho = iso_ts(pr.get("createdAt")) > x["at"]
            return {**base, "nota": v.get("nota", "?"), "motivo": v.get("motivo", ""), "leccion": v.get("leccion", ""),
                    "misma_causa": v.get("misma_causa"), "tipo": "rehecho" if rehecho else "comparado"}, True
    if pr:
        return {**base, "nota": "?", "motivo": f"pendiente de comparar con el PR #{pr['number']}", "tipo": "pendiente"}, False
    tests = bool(re.search(r"^\+\+\+ b/.*(tests?/|Test\.php|test_)", ours, re.M))
    size = len(re.findall(r"^\+(?!\+\+)", ours, re.M))
    nota = "A" if tests and size < 400 else ("B" if tests else "C")
    return {**base, "nota": f"{nota}?", "motivo": f"sin comparar: {'con' if tests else 'sin'} test, {size} líneas nuevas",
            "tipo": "sin_comparar"}, False


def main(dry=False):
    board = json.loads(STATE_F.read_text()) if STATE_F.exists() else {}
    kiro_left = MAX_KIRO
    for x in deliveries():
        rec, used = grade(x, board.get(x["key"]), kiro_left)
        kiro_left -= used
        board[x["key"]] = rec
    if not dry:
        STATE_F.write_text(json.dumps(board, indent=1, ensure_ascii=False))
    notas = [v["nota"].rstrip("?") for v in board.values()]
    comparables = [v for v in board.values() if v.get("tipo") in ("comparado", "rehecho", "perdido", "diagnostico")]
    ok = sum(1 for v in comparables if v["nota"] in ("A", "B"))
    s = {"total": len(board), "A": notas.count("A"), "B": notas.count("B"), "C": notas.count("C"), "D": notas.count("D"),
         "acierto_pct": round(100 * ok / len(comparables)) if comparables else None,
         "perdido": sum(1 for v in board.values() if v.get("tipo") == "perdido"),
         "rehecho": sum(1 for v in board.values() if v.get("tipo") == "rehecho"),
         "diagnosticos": sum(1 for v in board.values() if v.get("tipo") == "diagnostico")}
    if not dry:
        CSV_F.parent.mkdir(parents=True, exist_ok=True)
        new = not CSV_F.exists()
        with CSV_F.open("a") as fh:
            if new:
                fh.write("fecha,total,A,B,C,D,acierto_pct,perdido,rehecho,diagnosticos\n")
            fh.write(f"{time.strftime('%Y-%m-%d')},{s['total']},{s['A']},{s['B']},{s['C']},{s['D']},{s['acierto_pct']},"
                     f"{s['perdido']},{s['rehecho']},{s['diagnosticos']}\n")
    lecciones = [f"{k}: {v['leccion']}" for k, v in board.items() if v.get("leccion") and v.get("evaluado", 0) > time.time() - 86400]
    return s, board, lecciones


def section(s, board, lecciones):
    L = ["**Calidad de los fixes (marcador)**",
         f"- Notas: A {s['A']} · B {s['B']} · C {s['C']} · D {s['D']} (de {s['total']}; las «?» son provisionales)"
         + (f" · **acierto A+B: {s['acierto_pct']}%** de los comparables" if s["acierto_pct"] is not None else ""),
         f"- Trabajo perdido (cerrada antes de entregar): {s['perdido']} · rehecho por el equipo sin saber que Fischer lo tenía: "
         f"{s['rehecho']} · diagnósticos sin código: {s['diagnosticos']}"]
    nuevos = sorted(((k, v) for k, v in board.items() if v.get("evaluado", 0) > time.time() - 86400), key=lambda kv: kv[1]["nota"])
    L += [f"  - {k}: **{v['nota']}** · {v['motivo'][:120]}" for k, v in nuevos[:10]]
    if lecciones:
        L.append("- Lecciones propuestas (apruébalas para sumarlas a lecciones-revision.md):")
        L += [f"  - {x[:200]}" for x in lecciones[:5]]
    return L


if __name__ == "__main__":
    dry = "--dry" in sys.argv
    s, board, lec = main(dry)
    print("\n".join(section(s, board, lec)))
