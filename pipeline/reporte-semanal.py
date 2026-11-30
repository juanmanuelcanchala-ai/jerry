#!/usr/bin/env python3
"""Reporte semanal POR DOMINIO de FunnelChat (pedido de Juan, 23-nov): lo arma Jerry 2.0 (PO) cada lunes y sale como PDF
al grupo «FUNNELCHAT - EQUIPO» (modo equipo) con un pie de 5-6 cifras. Nunca por desarrollador.

Determinista: no usa LLM ni cupo de Claude. Producción SOLO LECTURA (sqlro.py). Nada se instala ni se activa desde aquí.

Uso (en hermes, con el Python que tiene pymysql):
  ~/.local/share/venv-contactos/bin/python -I reporte-semanal.py medir   [--semana AAAA-MM-DD] [--semanas 6] [--fuentes ia,api]
  ~/.local/share/venv-contactos/bin/python -I reporte-semanal.py armar   [--semana AAAA-MM-DD] [--salida DIR]
  ~/.local/share/venv-contactos/bin/python -I reporte-semanal.py enviar  [--semana AAAA-MM-DD] [--seco]
  ~/.local/share/venv-contactos/bin/python -I reporte-semanal.py todo    [--semana AAAA-MM-DD] [--seco]
  ~/.local/share/venv-contactos/bin/python -I reporte-semanal.py importar-historia --desde DIR
Comunes: --estado DIR (fotos; por defecto ~/pipeline/state/reporte-semanal), --log ARCHIVO.
--semana es el LUNES de la semana reportada (por defecto, la última semana cerrada en hora Bogotá).
Interruptores (~/pipeline/state/): reporte-semanal-off (no mide ni envía) > reporte-semanal-prueba (solo a Juan) > grupo.
"""

import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reporte_semanal import contexto, corrida, util  # noqa: E402


def _apagado(ctx):
    return os.path.exists(ctx.ruta("interruptor_off"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("accion", choices=["medir", "armar", "enviar", "todo", "importar-historia"])
    ap.add_argument("--semana", help="lunes de la semana reportada (AAAA-MM-DD)")
    ap.add_argument("--semanas", type=int, default=1, help="medir también las N-1 semanas anteriores")
    ap.add_argument("--fuentes", help="solo estas fuentes (coma)")
    ap.add_argument("--forzar", action="store_true", help="vuelve a medir fuentes que ya están en ok")
    ap.add_argument("--intentos", type=int)
    ap.add_argument("--estado")
    ap.add_argument("--log")
    ap.add_argument("--salida", help="carpeta del HTML, el PDF y el mensaje (armar)")
    ap.add_argument("--seco", action="store_true", help="arma el PDF y dice lo que mandaría, sin mandar nada")
    ap.add_argument("--desde", help="carpeta con los JSON de la investigación (importar-historia)")
    a = ap.parse_args(argv)
    ctx = contexto.Ctx(estado=a.estado, log_archivo=a.log or None)
    if a.accion != "armar" and _apagado(ctx) and not a.seco:
        ctx.log("reporte-semanal-off: no mido ni envío")
        return 0
    lunes = dt.date.fromisoformat(a.semana) if a.semana else util.semana_cerrada()
    if lunes.weekday() != 0:
        ap.error("--semana tiene que ser un lunes")
    try:
        if a.accion in ("medir", "todo"):
            semanas = util.semanas_hasta(lunes, a.semanas)
            ini, _ = util.rango_utc(semanas[0])
            _, fin = util.rango_utc(semanas[-1])
            ctx.ventana_issues = (ini, fin)
            for s in semanas:
                corrida.medir_semana(ctx, s, fuentes=a.fuentes.split(",") if a.fuentes else None, forzar=a.forzar,
                                     intentos=a.intentos)
            # Las semanas del evolutivo que quedaron con un hueco que se destraba solo (Nova antes del PR #1100) se
            # vuelven a medir, solo en esas fuentes: así la variación contra la semana anterior sale en la misma corrida.
            for s in util.semanas_hasta(lunes, 6):
                if s not in semanas:
                    corrida.medir_semana(ctx, s, intentos=1, solo_reintentar=True)
        if a.accion in ("armar", "todo", "enviar"):
            from reporte_semanal import armado

            res = armado.armar(ctx, lunes, salida=a.salida)
            ctx.log("armado: %s" % res)
            if a.accion in ("todo", "enviar"):
                from reporte_semanal import entrega

                entrega.entregar(ctx, lunes, res, seco=a.seco)
        if a.accion == "importar-historia":
            from reporte_semanal import historia

            historia.importar(ctx, a.desde)
    finally:
        ctx.cerrar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
