#!/usr/bin/env python3
"""Cronómetro de los encargos (25-nov, Juan: «un cronómetro de los encargos con las trazas de qué pasa en cada parte para ir
optimizando»). Lee lo que anota cronometro.sh (BASH_ENV del agente: un par de líneas por comando en
~/encargos/<id>/.trazas.tsv), estado.json y encargo.log, y dice en qué se fue el tiempo de cada encargo:

  espera_turno  desde que se creó hasta que arrancó el agente (MAX_PARALELO / MAX_TOTAL)
  agente        lo que corrieron los intentos (Kiro o Claude Code), repartido en:
     tests, espera_ci (sleep, gh run watch, --watch), revision_merge_deploy (revisar-pr, mergear-pr, gh workflow run…),
     build (build, tsc, lint), instalar (composer/pnpm install…), docker (levantar el entorno), evidencia (qa-record,
     playwright, ffmpeg), git_gh, leer_editar, otro
     y modelo: el tiempo del agente sin ningún comando corriendo (pensar, escribir, la API de Kiro o de Claude)
  entrega       desde que terminó el agente hasta que salió la entrega (esperas de WhatsApp y del grupo)

Uso:
  cronometro.py encargo <id> [--todos]   resumen y comandos más largos (--todos: la línea de tiempo entera)
  cronometro.py dia [AAAA-MM-DD]         los encargos que terminaron ese día (UTC; por defecto, hoy)
  cronometro.py json <id>                el resumen en JSON (lo mismo que encargo.py guarda en estado.json «tiempos»)
Solo lee. Solo la biblioteca estándar.
"""
import json
import re
import sys
import time
from pathlib import Path

HOME = Path.home()
BASE = HOME / "encargos"
TRAZAS = ".trazas.tsv"

# en orden: la primera que calza gana (un `cd x && git commit && docker exec … pest` es de tests)
CATEGORIAS = [
    ("espera_ci", re.compile(r"\bsleep\s+\d{2,}|\bgh\s+run\s+watch\b|\bgh\s+pr\s+checks\b[^|;&]*--watch|\bgh\s+run\s+view\b[^|;&]*--exit-status")),
    ("revision_merge_deploy", re.compile(r"revisar-pr\.py|mergear-pr\.sh|\bgh\s+pr\s+merge\b|\bgh\s+workflow\s+run\b|\bgh\s+release\s+create\b|pasada-prs|release_prod")),
    ("tests", re.compile(r"\b(pest|phpunit|paratest|pytest|vitest|jest)\b|artisan\s+test\b|\bgo\s+test\b|node\s+--test\b|"
                         r"\b(pnpm|npm|yarn)\s+(run\s+)?test\b|\bfctest\b|suite-regression|\bmake\s+test|playwright\s+test")),
    ("evidencia", re.compile(r"qa-record\.sh|\bplaywright\b|\bffmpeg\b|flota-captura|antes-despues")),
    ("build", re.compile(r"\b(pnpm|npm|yarn)\s+(run\s+)?(build|lint|typecheck)\b|\bnext\s+build\b|\bvite\s+build\b|\btsc\b|"
                         r"\beslint\b|\bpint\b|\bruff\b|\bmypy\b|\bgo\s+(build|vet)\b|typegen")),
    ("instalar", re.compile(r"\bcomposer\s+(install|update|require)\b|\b(pnpm|npm|yarn)\s+(install|i|ci|add)\b|\buv\s+(sync|pip)\b|"
                            r"\bpip3?\s+install\b|\bgo\s+mod\s+download\b")),
    ("docker", re.compile(r"\bdocker\s+(run|compose|network|volume|build|pull|start|rm)\b|\bfcdev\b|slot\.py")),
    ("git_gh", re.compile(r"\bgit\b|\bgh\b")),
    ("leer_editar", re.compile(r"^\s*(cd\s+\S+\s*(&&|;)\s*)*(?:(?:cat|sed|grep|rg|ls|head|tail|find|wc|echo|printf|jq|diff|stat|tree)\b"
                               r"|python3\s+-\s*<<)")),
]
ORDEN = ["tests", "espera_ci", "revision_merge_deploy", "build", "instalar", "docker", "evidencia", "git_gh", "leer_editar",
         "otro", "modelo", "sin_trazas"]


def categoria(cmd):
    for nombre, rx in CATEGORIAS:
        if rx.search(cmd or ""):
            return nombre
    return "otro"


def _num(x):
    try:
        return float(str(x).replace(",", "."))   # EPOCHREALTIME sale con coma en algunos locales
    except (TypeError, ValueError):
        return None


def leer_trazas(d):
    """[{ini, fin (o None), rc, cwd, cmd, cat}] en orden de inicio. Un «i» sin su «f» queda con fin None."""
    f = Path(d) / TRAZAS
    if not f.is_file():
        return []
    abiertos, out = {}, []
    for linea in f.read_text(errors="replace").splitlines():
        p = linea.split("\t")
        if p[0] == "i" and len(p) >= 5:
            t = _num(p[1])
            if t is None:
                continue
            c = {"ini": t, "fin": None, "rc": None, "cwd": p[3], "cmd": "\t".join(p[4:]), "pid": p[2]}
            c["cat"] = categoria(c["cmd"])
            out.append(c)
            abiertos[p[2]] = c
        elif p[0] == "f" and len(p) >= 4:
            c = abiertos.pop(p[2], None)
            t = _num(p[1])
            if c is not None and t is not None:
                c["fin"] = max(t, c["ini"])
                c["rc"] = int(p[3]) if p[3].lstrip("-").isdigit() else None
    out.sort(key=lambda c: c["ini"])
    return out


_LOG_RX = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")


def _epoch_utc(s):
    import calendar
    return calendar.timegm(time.strptime(s, "%Y-%m-%d %H:%M:%S"))


def intentos(d, st):
    """[(ini, fin)] de cada intento del agente. Con «ini» en estado.json (desde el 25-nov) sale de ahí; si no, de encargo.log
    («arranco» y las líneas «intento N con …», que se escriben al terminar cada uno)."""
    its = [i for i in (st.get("intentos") or []) if isinstance(i, dict)]
    if its and all(isinstance(i.get("ini"), (int, float)) for i in its):
        return [(float(i["ini"]), float(i["ini"]) + float(i.get("seg") or 0)) for i in its]
    arranco, fines = None, []
    try:
        for linea in (Path(d) / "encargo.log").read_text(errors="replace").splitlines():
            m = _LOG_RX.match(linea)
            if not m:
                continue
            if m.group(2).startswith("arranco"):
                arranco = _epoch_utc(m.group(1))
                fines = []
            elif re.match(r"intento \d+ con ", m.group(2)):
                fines.append(_epoch_utc(m.group(1)))
    except OSError:
        return []
    if arranco is None:
        return []
    out, ini = [], arranco
    for f in fines:
        out.append((ini, max(f, ini)))
        ini = f
    if st.get("estado") == "corriendo":
        out.append((ini, time.time()))
    return out


def _union(tramos):
    tot, fin_prev = 0.0, None
    for a, b in sorted(tramos):
        if fin_prev is None or a > fin_prev:
            tot += b - a
            fin_prev = b
        elif b > fin_prev:
            tot += b - fin_prev
            fin_prev = b
    return tot


def _cortar(a, b, its):
    """Partes de [a, b] que caen dentro de algún intento."""
    out = []
    for x, y in its:
        lo, hi = max(a, x), min(b, y)
        if hi > lo:
            out.append((lo, hi))
    return out


def resumen(d, st=None):
    """Lo que se guarda en estado.json «tiempos» (segundos enteros)."""
    d = Path(d)
    st = st if st is not None else json.loads((d / "estado.json").read_text())
    its = intentos(d, st)
    trazas = leer_trazas(d)
    ahora = time.time()
    # comando sin «f»: se cierra con el inicio del siguiente o el fin de su intento
    for k, c in enumerate(trazas):
        if c["fin"] is None:
            sig = trazas[k + 1]["ini"] if k + 1 < len(trazas) else None
            fin_int = next((y for x, y in its if x <= c["ini"] <= y), None)
            cand = [t for t in (sig, fin_int) if t is not None]
            c["fin"] = min(cand) if cand else min(ahora, c["ini"] + 60)
            c["sin_fin"] = True
    agente = sum(y - x for x, y in its)
    por = {}
    tramos = []
    for c in trazas:
        partes = _cortar(c["ini"], c["fin"], its) if its else [(c["ini"], c["fin"])]
        dur = sum(b - a for a, b in partes)
        c["seg"] = dur
        por[c["cat"]] = por.get(c["cat"], 0.0) + dur
        tramos += partes
    en_comandos = _union(tramos)
    if its and trazas:
        por["modelo"] = max(agente - en_comandos, 0.0)
    elif its:   # sin trazas no se sabe en qué se fue: no se lo atribuimos al modelo
        por["sin_trazas"] = agente
    creado = st.get("creado_at")
    ini_ag = its[0][0] if its else None
    fin_ag = st.get("claude_fin_at") or (its[-1][1] if its else None)
    term = st.get("terminado_at")
    largos = sorted(trazas, key=lambda c: -c["seg"])[:8]
    return {
        "v": 1,
        "total_s": round((term or ahora) - creado) if creado else None,
        "espera_turno_s": round(ini_ag - creado) if creado and ini_ag else None,
        "agente_s": round(agente),
        "entrega_s": round(term - fin_ag) if term and fin_ag else None,
        "intentos": len(its),
        "comandos": len(trazas),
        "sin_fin": sum(1 for c in trazas if c.get("sin_fin")),
        "con_trazas": bool(trazas),
        "por_categoria_s": {k: round(v) for k, v in sorted(por.items(), key=lambda x: ORDEN.index(x[0]) if x[0] in ORDEN else 99)},
        "largos": [{"cat": c["cat"], "seg": round(c["seg"]), "rc": c["rc"], "cmd": c["cmd"][:200]} for c in largos if c["seg"] >= 30],
    }


def _m(s):
    if s is None:
        return "—"
    s = int(s)
    return f"{s // 3600} h {s % 3600 // 60:02d} min" if s >= 3600 else (f"{s // 60} min" if s >= 60 else f"{s} s")


def linea_corta(r):
    """Una línea para encargo.log: «tiempos: agente 2 h 05 min = tests 95 min · modelo 20 min · …»."""
    cats = sorted(((k, v) for k, v in (r.get("por_categoria_s") or {}).items() if v > 0), key=lambda x: -x[1])
    # 25-nov: en un encargo corto (todo < 30 s) decía «sin trazas» aunque las tenía: entonces van las 3 primeras
    det = " · ".join(f"{k} {_m(v)}" for k, v in ([c for c in cats if c[1] >= 30] or cats[:3])[:6]) or "sin trazas"
    return f"tiempos: agente {_m(r.get('agente_s'))} = {det}; espera de turno {_m(r.get('espera_turno_s'))}"


def cmd_encargo(eid, todos=False):
    d = BASE / eid
    st = json.loads((d / "estado.json").read_text())
    r = resumen(d, st)
    print(f"{eid} · {st.get('quien') or ''} · {st.get('estado')}")
    print(f"  total {_m(r['total_s'])} = espera de turno {_m(r['espera_turno_s'])} + agente {_m(r['agente_s'])} "
          f"({r['intentos']} intento/s, {r['comandos']} comandos) + entrega {_m(r['entrega_s'])}")
    ag = r["agente_s"] or 0
    for k, v in sorted(r["por_categoria_s"].items(), key=lambda x: -x[1]):
        print(f"    {k:<22} {_m(v):>12}  {100 * v / ag if ag else 0:5.1f} %")
    if not r["con_trazas"]:
        print("  (sin trazas: el encargo es de antes del cronómetro o corrió sin BASH_ENV)")
    if r["sin_fin"]:
        print(f"  {r['sin_fin']} comando(s) sin línea de fin (trap propio, exec o cortado): cerrados con el siguiente")
    print("  más largos:")
    for c in r["largos"]:
        print(f"    {_m(c['seg']):>12}  {c['cat']:<20} {c['cmd'][:130]}")
    if todos:
        print("  línea de tiempo (UTC):")
        for c in leer_trazas(d):
            fin = c["fin"] if c["fin"] is not None else c["ini"]
            print(f"    {time.strftime('%H:%M:%S', time.gmtime(c['ini']))} {_m(fin - c['ini']):>10} {c['cat']:<20} "
                  f"rc={c['rc']} {c['cmd'][:110]}")
    return 0


def cmd_json(eid):
    d = BASE / eid
    print(json.dumps(resumen(d), ensure_ascii=False, indent=1))
    return 0


def cmd_dia(fecha=None):
    fecha = fecha or time.strftime("%Y-%m-%d", time.gmtime())
    filas, tot = [], {}
    for f in sorted(BASE.glob("*/estado.json")):
        try:
            st = json.loads(f.read_text())
        except Exception:
            continue
        t = st.get("terminado_at")
        if not t or time.strftime("%Y-%m-%d", time.gmtime(t)) != fecha:
            continue
        try:
            r = resumen(f.parent, st)
        except Exception as x:
            print(f"  {f.parent.name}: no pude leerlo ({x})", file=sys.stderr)
            continue
        filas.append((f.parent.name, st.get("quien") or "", r))
        if r["con_trazas"]:
            for k, v in r["por_categoria_s"].items():
                tot[k] = tot.get(k, 0) + v
    if not filas:
        print(f"{fecha}: ningún encargo terminado")
        return 0
    con = [x for x in filas if x[2]["con_trazas"]]
    ag = sum(x[2]["agente_s"] or 0 for x in con)
    print(f"{fecha}: {len(filas)} encargos terminados, {len(con)} con trazas del cronómetro")
    print(f"  agente (con trazas): {_m(ag)}")
    for k, v in sorted(tot.items(), key=lambda x: -x[1]):
        print(f"    {k:<22} {_m(v):>12}  {100 * v / ag if ag else 0:5.1f} %")
    esp = [x[2]["espera_turno_s"] for x in filas if x[2]["espera_turno_s"] is not None]
    ent = [x[2]["entrega_s"] for x in filas if x[2]["entrega_s"] is not None]
    print(f"  espera de turno: {_m(sum(esp))} en total, la mayor {_m(max(esp) if esp else None)}")
    print(f"  entrega: {_m(sum(ent))} en total, la mayor {_m(max(ent) if ent else None)}")
    print("  por encargo (los de más de 15 min):")
    for eid, q, r in sorted(filas, key=lambda x: -(x[2]["total_s"] or 0)):
        if (r["total_s"] or 0) < 900:
            continue
        p = r["por_categoria_s"]
        top = " · ".join(f"{k} {_m(v)}" for k, v in sorted(p.items(), key=lambda x: -x[1])[:3] if v >= 60) or "sin trazas"
        print(f"    {eid[:44]:<45} {q[:14]:<15} total {_m(r['total_s']):>11}  {top}")
    return 0


def main(argv):
    if len(argv) >= 2 and argv[0] == "encargo":
        return cmd_encargo(argv[1], "--todos" in argv[2:])
    if len(argv) == 2 and argv[0] == "json":
        return cmd_json(argv[1])
    if argv and argv[0] == "dia" and len(argv) <= 2:
        return cmd_dia(argv[1] if len(argv) == 2 else None)
    print((__doc__ or "").split("Uso:")[-1].split("Solo lee")[0].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
