"""Contexto de una corrida: configuración, rutas, log, bases de solo lectura (perezosas) y cuentas internas."""

import datetime as dt
import json
import os
import sys

from . import internas as internas_mod
from . import util

RAIZ = os.path.dirname(os.path.abspath(__file__))


def cargar_cfg():
    return json.load(open(os.path.join(RAIZ, "config.json")))


def expandir(p):
    return os.path.expanduser(p)


class Ctx:
    def __init__(self, estado=None, log_archivo=None, prueba=False, cfg=None):
        self.cfg = cfg or cargar_cfg()
        self.raiz = RAIZ
        self.estado = expandir(estado or self.cfg["rutas"]["estado"])
        self.log_archivo = expandir(log_archivo) if log_archivo else None
        self.prueba = prueba
        self._bases = {}
        self._internas = None
        self.ahora = dt.datetime.now(dt.timezone.utc)
        os.makedirs(self.estado, exist_ok=True)

    def ruta(self, clave):
        return expandir(self.cfg["rutas"][clave])

    def dato(self, rel):
        return os.path.join(self.raiz, rel)

    def log(self, m):
        linea = "%s %s" % (dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), m)
        print(linea, file=sys.stderr, flush=True)
        if self.log_archivo:
            try:
                os.makedirs(os.path.dirname(self.log_archivo), exist_ok=True)
                with open(self.log_archivo, "a") as fh:
                    fh.write(linea + "\n")
            except OSError:
                pass

    def base(self, nombre):
        from .sqlro import Base

        if nombre not in self._bases:
            self._bases[nombre] = Base(nombre, tope_ms=self.cfg["medicion"]["tope_ms"],
                                       cache_explain=os.path.join(self.estado, "explain-cache.json"), log=self.log)
        return self._bases[nombre]

    def internas(self):
        if self._internas is None:
            self._internas = internas_mod.cargar(self.base("users"), self.cfg)
            self.log("internas: %d cuentas (%d titulares)" % (self._internas["cuentas"], self._internas["titulares"]))
        return self._internas

    def il(self):
        return internas_mod.sql_lista(self.internas())

    def cerrar(self):
        for b in self._bases.values():
            b.cerrar()
        self._bases = {}


def semana(lunes, cfg):
    """Info de la semana a medir: lunes, [a, b) UTC, corte de la medición (lunes siguiente 05:30 Bogotá)."""
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    a, b = util.rango_utc(lunes)
    corte = b + dt.timedelta(hours=cfg["medicion"]["corte_horas_despues_del_lunes"])
    return {"lunes": lunes, "a": a, "b": b, "corte": corte, "A": util.sql_ts(a), "B": util.sql_ts(b),
            "CORTE": util.sql_ts(corte)}
