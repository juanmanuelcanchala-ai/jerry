#!/usr/bin/env python3
"""Anota un hallazgo de vigilancia (Centinela/Sentry, operador) en state/produccion.jsonl para el informe de Fischer.
Uso: hallazgo.py <fuente> <titulo> <detalle> [accion] [impacto]   ·   desde Python: hallazgo.anotar(...)"""
import json, sys, time
from pathlib import Path

REGISTRO_F = Path.home() / "pipeline" / "state" / "produccion.jsonl"


def anotar(fuente, titulo, detalle, accion="", impacto=""):
    ev = {"ts": int(time.time()), "fecha": time.strftime("%Y-%m-%d %H:%M"), "evento": "hallazgo", "fuente": fuente,
          "titulo": titulo[:200], "detalle": detalle[:1200], "accion": accion[:300], "impacto": impacto[:300]}
    with REGISTRO_F.open("a") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return ev


if __name__ == "__main__":
    a = sys.argv[1:] + [""] * 5
    print(anotar(*a[:5])["titulo"])
