"""Pruebas de reunion.py (18-nov): notas de Gemini + transcripción completa, fuente.json y reuniones privadas. Sin red ni
Discord: fischer_discord, notion_ro, notas_doc y subprocess son falsos. REUNION_PY=<ruta> para probar otra copia."""
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("REUNION_PY") or AQUI / "reunion.py")
DOC = "https://docs.google.com/document/d/A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0U1v2"


def notas(titulo="Revisión Semanal de Métricas", fecha="18 nov 2026"):
    cuerpo = " ".join(f"palabra{i}" for i in range(60))
    return (f"Notas de Gemini de la reunión «{titulo}» ({fecha}). Las generó Google Meet y las mandó a los invitados de "
            f"la organización; los nombres entre corchetes son los responsables de cada próximo paso.\nDocumento: {DOC}\n\n"
            f"Resumen\n{cuerpo}\n")


class FD:
    def __init__(self):
        self.posts, self.archivos = [], []

    def post(self, hilo, texto, **k):
        self.posts.append((hilo, texto))
        return {"id": "m1"}

    def post_file(self, hilo, f, texto):
        self.archivos.append((hilo, Path(f).name, texto))


@pytest.fixture
def r(tmp_path, monkeypatch):
    fd = FD()
    monkeypatch.setitem(sys.modules, "fischer_discord", fd)
    monkeypatch.setitem(sys.modules, "notion_ro", types.SimpleNamespace(consultar=lambda *a, **k: []))
    spec = importlib.util.spec_from_file_location("reunion_bajo_prueba", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    st = tmp_path / "state"
    st.mkdir()
    monkeypatch.setattr(m, "AQUI", tmp_path / "reuniones")
    monkeypatch.setattr(m, "STATE", st)
    monkeypatch.setattr(m, "ESPERAS_TRANSCRIPCION", (0, 0))
    m.fd_falso = fd
    m.llamadas = []

    def run(cmd, **kw):
        m.llamadas.append(cmd)
        if cmd[:3] == ["hermes", "kanban", "create"]:
            return types.SimpleNamespace(returncode=0, stdout='{"id": "t_reu1"}', stderr="")
        if cmd[0] == "gh":
            return types.SimpleNamespace(returncode=0, stdout="[]", stderr="")
        if cmd == ["true"]:
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(f"llamada inesperada: {cmd}")
    monkeypatch.setattr(m.subprocess, "run", run)
    monkeypatch.delenv("REUNION_FORZAR", raising=False)
    return m


def doc_falso(monkeypatch, respuestas):
    llamadas = []

    def bajar(url):
        llamadas.append(url)
        return respuestas[min(len(llamadas), len(respuestas)) - 1]
    monkeypatch.setitem(sys.modules, "notas_doc", types.SimpleNamespace(transcripcion_del_doc=bajar))
    return llamadas


def correr(r, monkeypatch, texto, rid="1118-160422-notas-revision-semanal"):
    src = r.AQUI / rid
    src.mkdir(parents=True, exist_ok=True)
    f = src / "notas-gemini.txt"
    f.write_text(texto)
    monkeypatch.setattr(sys, "argv", ["reunion.py", rid, str(f), "hilo-1"])
    r.main()
    return src


def kanban(r):
    return [c for c in r.llamadas if c[:3] == ["hermes", "kanban", "create"]]


def test_notas_mas_transcripcion_completa(r, monkeypatch):
    trans = "00:00:00\nPersona A: hola\nPersona B: pidamos el botón\n00:05:00\nPersona A: listo"
    llam = doc_falso(monkeypatch, [{"estado": "ok", "texto": trans, "pestana": "Transcripción", "palabras": 11, "pestanas": 2}])
    texto = notas()
    d = correr(r, monkeypatch, texto)
    tr = (d / "transcripcion.txt").read_text()
    assert tr.startswith("Notas de Gemini") and "==== TRANSCRIPCIÓN COMPLETA" in tr and tr.rstrip().endswith("Persona A: listo")
    assert tr.index("Resumen") < tr.index("TRANSCRIPCIÓN COMPLETA")
    assert (d / "notas-gemini.txt").read_text() == texto
    assert llam == [DOC]
    fte = json.loads((d / "fuente.json").read_text())
    assert fte["fuente"] == "transcripcion" and fte["titulo"] == "Revisión Semanal de Métricas" and fte["fecha"] == "2026-11-18"
    assert fte["transcripcion"]["estado"] == "ok" and "texto" not in fte["transcripcion"] and "hola" not in json.dumps(fte)
    assert len(kanban(r)) == 1 and (d / "card").read_text() == "t_reu1"
    assert "transcripción completa" in r.fd_falso.archivos[0][2]


def test_sin_sesion_de_jerry_queda_como_antes(r, monkeypatch):
    doc_falso(monkeypatch, [{"estado": "sin_sesion", "palabras": 0, "pestanas": 0}])
    texto = notas()
    d = correr(r, monkeypatch, texto)
    assert (d / "transcripcion.txt").read_text() == texto
    assert json.loads((d / "fuente.json").read_text())["fuente"] == "gemini"
    assert "Son las notas de Gemini" in r.fd_falso.archivos[0][2] and len(kanban(r)) == 1


def test_reintenta_si_el_documento_todavia_no_tiene_la_pestana(r, monkeypatch):
    esperas = []
    monkeypatch.setattr(r, "ESPERAS_TRANSCRIPCION", (90, 180))
    monkeypatch.setattr(r.time, "sleep", lambda s: esperas.append(s))
    sin = {"estado": "sin_pestana", "palabras": 0, "pestanas": 1}
    llam = doc_falso(monkeypatch, [sin, sin, {"estado": "ok", "texto": "00:00:00\nA: x\n00:01:00\nB: y", "palabras": 6}])
    d = correr(r, monkeypatch, notas())
    assert len(llam) == 3 and esperas == [90, 180]
    assert "TRANSCRIPCIÓN COMPLETA" in (d / "transcripcion.txt").read_text()


def test_sin_pestana_despues_de_reintentar_usa_las_notas(r, monkeypatch):
    llam = doc_falso(monkeypatch, [{"estado": "sin_pestana", "palabras": 0, "pestanas": 1}])
    d = correr(r, monkeypatch, notas())
    assert len(llam) == 3 and json.loads((d / "fuente.json").read_text())["transcripcion"]["estado"] == "sin_pestana"


@pytest.mark.parametrize("titulo", ["1:1 Ana / Juan", "One on One semanal", "Revisión de desempeño Q4", "RRHH: nómina de noviembre",
                                    "Entrevista de trabajo backend", "Uno a uno con Laura"])
def test_reunion_privada_no_se_procesa(r, monkeypatch, titulo):
    llam = doc_falso(monkeypatch, [{"estado": "ok", "texto": "x", "palabras": 1}])
    d = correr(r, monkeypatch, notas(titulo))
    assert llam == [] and kanban(r) == [] and not (d / "transcripcion.txt").exists()
    assert json.loads((d / "omitida.json").read_text())["motivo"] == "privada"
    assert any("No proceso esta reunión" in t for _, t in r.fd_falso.posts)


@pytest.mark.parametrize("titulo", ["Revisión Semanal de Métricas", "Review Quincenal: Avances y Métricas",
                                    "Entrevista con cliente: clínica dental", "Reunión de personal de producto",
                                    "Sprint planning 11", "Médicos: flujo de agendamiento"])
def test_no_privadas(r, titulo):
    assert not r.es_privada(titulo)


def test_privada_forzada_se_procesa(r, monkeypatch):
    monkeypatch.setenv("REUNION_FORZAR", "1")
    doc_falso(monkeypatch, [{"estado": "sin_sesion", "palabras": 0}])
    correr(r, monkeypatch, notas("1:1 producto"))
    assert len(kanban(r)) == 1


def test_datos_de_la_cabecera(r):
    assert r.datos_notas(notas("Review Quincenal: Avances y Métricas", "17 nov 2026")) == (
        "Review Quincenal: Avances y Métricas", "2026-11-17", DOC)
    assert r.datos_notas("otra cosa") == (None, None, None)


def test_otro_txt_va_como_antes_con_fuente_transcripcion(r, monkeypatch, tmp_path):
    doc_falso(monkeypatch, [])
    f = tmp_path / "subida.txt"
    texto = "A: " + " ".join(f"w{i}" for i in range(40))
    f.write_text(texto)
    monkeypatch.setattr(sys, "argv", ["reunion.py", "r-archivo", str(f), "hilo-1"])
    r.main()
    d = r.AQUI / "r-archivo"
    assert (d / "transcripcion.txt").read_text() == texto
    assert json.loads((d / "fuente.json").read_text())["fuente"] == "transcripcion" and len(kanban(r)) == 1
