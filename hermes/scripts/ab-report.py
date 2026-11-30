#!/usr/bin/env python3
"""Comparación Claude Code vs Kiro como programador (líneas 'ab' de kiro-runner.log). Uso: ab-report.py [--desde AAAA-MM-DD]"""
import re, sys
from pathlib import Path
from statistics import median

LOG = Path.home() / "pipeline" / "kiro-runner.log"
RX = re.compile(r"^(\S+) \S+ ab (\S+) impl=(\w+) estado=(\S+) rondas=(\d+) min=(\d+) claude_usd=([\d.]+) (.*)$")


def stats(desde=""):
    rows = [m.groups() for l in LOG.read_text(errors="replace").splitlines() if (m := RX.match(l)) and m.group(1) >= desde]
    out = {}
    for impl in ("claude", "kiro"):
        r = [x for x in rows if x[2] == impl and x[3] != "obsoleta"]
        done = [x for x in r if x[3] == "done"]
        out[impl] = {"tareas": len(r), "resueltas": len(done), "bloqueadas": sum(1 for x in r if x[3] in ("blocked", "triage")),
                     "exito_pct": round(100 * len(done) / len(r)) if r else None,
                     "rondas_media": round(sum(int(x[4]) for x in done) / len(done), 2) if done else None,
                     "primera_ronda": sum(1 for x in done if x[4] == "1"),
                     "min_mediana": median(int(x[5]) for x in done) if done else None,
                     "usd_equiv": round(sum(float(x[6]) for x in r), 2)}
    return out, rows


def section(desde=""):
    s, rows = stats(desde)
    if not rows:
        return []
    L = ["**Claude Code vs Kiro programando (A/B, mismo pipeline y mismo revisor)**"]
    for impl, name in (("claude", "Claude Code"), ("kiro", "Kiro")):
        x = s[impl]
        if not x["tareas"]:
            continue
        L.append(f"- {name}: {x['resueltas']}/{x['tareas']} resueltas ({x['exito_pct']}%) · no convergieron {x['bloqueadas']} · "
                 f"rondas {x['rondas_media']} · 1.ª ronda {x['primera_ronda']} · mediana {x['min_mediana']} min"
                 + (f" · costo equivalente ${x['usd_equiv']} (va contra el cupo de la suscripción)" if impl == "claude" else ""))
    return L


if __name__ == "__main__":
    desde = sys.argv[sys.argv.index("--desde") + 1] if "--desde" in sys.argv else ""
    print("\n".join(section(desde)) or "Sin tareas A/B todavía.")
    for r in stats(desde)[1][-20:]:
        print(" ", r[0], r[2], r[3], f"rondas={r[4]}", f"{r[5]} min", r[7][:60])
