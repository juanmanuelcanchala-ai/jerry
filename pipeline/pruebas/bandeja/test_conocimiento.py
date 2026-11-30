"""Regla del encargo para las notas de conocimiento de producto (25-nov: reposo y cancelaciones)."""
import importlib.util
from pathlib import Path

AQUI = Path(__file__).resolve().parent


def test_regla_de_conocimiento_en_el_encargo():
    spec = importlib.util.spec_from_file_location("encargo_conoc", str(AQUI / "encargo.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    r = m.REGLAS
    assert "~/pipeline/conocimiento/" in r and "reposo y cancelaciones" in r
    assert "nunca para ejecutar" in r and "vale el código" in r
