"""18-nov: el hilo que abre correo-jerry.py con las notas de Gemini dice adónde van los requerimientos (tablero de la Torre,
o #specs-fischer con state/requerimientos-off). Sin red: Discord, DKIM y systemd-run son falsos.
CORREO_JERRY=<ruta> para probar otra copia (por defecto, la de esta carpeta)."""
import importlib.util
import os
import sys
import types
from contextlib import contextmanager
from email.message import EmailMessage
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("CORREO_JERRY") or AQUI / "correo-jerry.py")


class FD:
    def __init__(self):
        self.hilos, self.st, self.claves, self.diario, self.falla = [], {}, [], [], None

    def hilo(self, canal, texto, nombre, mention=None, clave=None, **diario):
        """26-nov (Jerry sin Discord): clave (reunion:<id>) y lo que va al diario (texto_diario/titulo_diario)."""
        if self.falla:
            raise self.falla
        self.hilos.append(texto)
        self.claves.append(clave)
        self.diario.append(diario)
        return None, {"id": "th1"}

    def clave_reunion(self, rid, privada=None):
        return f"reunion:{rid[:11]}-privada-x" if privada else f"reunion:{rid}"

    @contextmanager
    def estado(self, nombre):
        yield self.st

    def post(self, *a, **k):
        pass


@pytest.fixture
def cj(tmp_path, monkeypatch):
    fd = FD()
    monkeypatch.setitem(sys.modules, "fischer_discord", fd)
    spec = importlib.util.spec_from_file_location("correo_jerry_notas_bajo_prueba", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    st = tmp_path / "state"
    st.mkdir()
    (st / "discord-channels.json").write_text('{"reuniones": "c1"}')
    monkeypatch.setattr(m, "STATE", st)
    monkeypatch.setattr(m, "REUNIONES", tmp_path / "reuniones")
    monkeypatch.setattr(m, "SECO", False)
    monkeypatch.setattr(m, "dkim_ok", lambda msg, dom, subdominios=False: True)
    monkeypatch.setattr(m, "log", lambda s: None)
    m.lanzados = []
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **k: m.lanzados.append(cmd) or types.SimpleNamespace(returncode=0,
                                                                                                             stdout="", stderr=""))
    m.fd_falso = fd
    if hasattr(m, "es_privada"):   # 26-nov: aquí no hay reunion.py; las privadas se prueban aparte
        m.es_privada_real = m.es_privada
        monkeypatch.setattr(m, "es_privada", lambda t: False)
    return m


def notas():
    msg = EmailMessage()
    msg["From"] = "Gemini <gemini-notes@google.com>"
    msg["Subject"] = "Notas: “Revisión Semanal”, 18 nov 2026"
    msg["Message-ID"] = "<n1@google.com>"
    msg.set_content("Resumen\n" + " ".join(f"palabra{i}" for i in range(50))
                    + "\nhttps://docs.google.com/document/d/A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0U1v2/edit?tab=t.abc\n")
    return msg


def test_el_hilo_dice_tablero_de_la_torre(cj):
    st = {"notas": {}}
    cj.notas_gemini(1, notas(), st)
    assert "tablero de requerimientos de la Torre" in cj.fd_falso.hilos[0] and "#specs-fischer" not in cj.fd_falso.hilos[0]
    assert len(cj.lanzados) == 1 and cj.lanzados[0][-2].endswith("notas-gemini.txt") and cj.lanzados[0][-1] == "th1"
    assert "Documento: https://docs.google.com/document/d/" in next(cj.REUNIONES.glob("*/notas-gemini.txt")).read_text()


def test_con_el_tablero_apagado_vuelve_el_texto_de_antes(cj):
    (cj.STATE / "requerimientos-off").touch()
    cj.notas_gemini(1, notas(), {"notas": {}})
    assert "cada uno va a #specs-fischer para el ✅ de Juan." in cj.fd_falso.hilos[0]


def test_el_link_del_documento_sale_entero_aunque_quoted_printable_lo_parta(cj):
    """18-nov: en los correos reales el html viene en quoted-printable y el link largo se parte con «=» + salto; el id
    del documento quedaba cortado (32 y 11 de 44). Ahora sale de la parte decodificada."""
    did = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd"
    assert len(did) == 43
    did += "Z"
    msg = EmailMessage()
    msg["From"] = "Gemini <gemini-notes@google.com>"
    msg["Subject"] = "Notas: “Revisión Semanal”, 18 nov 2026"
    msg["Message-ID"] = "<n2@google.com>"
    msg.set_content("Resumen\n" + " ".join(f"palabra{i}" for i in range(50)))
    relleno = "x" * 61   # empuja el link para que cruce el corte de 76 columnas
    msg.add_alternative(f"<html><body><p>{relleno}<a href=\"https://docs.google.com/document/d/{did}/edit?usp=meet_tnfm_email"
                        f"&amp;tab=t.abc\">Abrir notas de la reunión</a></p></body></html>", subtype="html", cte="quoted-printable")
    crudo = msg.as_string()
    assert f"document/d/{did}" not in crudo                         # el crudo trae el id partido (como en los reales)
    cj.notas_gemini(2, msg, {"notas": {}})
    t = next(cj.REUNIONES.glob("*/notas-gemini.txt")).read_text()
    assert f"Documento: https://docs.google.com/document/d/{did}\n" in t


# ---- 26-nov (Jerry sin Discord): clave del hilo, falla de Discord y reuniones privadas
def test_el_hilo_lleva_la_clave_de_la_reunion(cj):
    cj.notas_gemini(1, notas(), {"notas": {}})
    rid = next(cj.REUNIONES.glob("*/notas-gemini.txt")).parent.name
    assert cj.fd_falso.claves == [f"reunion:{rid}"] and cj.fd_falso.diario == [{}]


def test_si_no_se_puede_abrir_el_hilo_la_reunion_se_procesa_igual(cj):
    cj.fd_falso.falla = OSError("Discord caído (prueba)")
    st = {"notas": {}}
    cj.notas_gemini(1, notas(), st)
    rid = next(cj.REUNIONES.glob("*/notas-gemini.txt")).parent.name
    assert len(cj.lanzados) == 1 and cj.lanzados[0][-1] == f"reunion:{rid}"
    assert cj.fd_falso.st["reuniones"][rid]["thread"] == f"reunion:{rid}" and st["notas"]["<n1@google.com>"]["hilo"] == f"reunion:{rid}"


def test_una_privada_no_lleva_su_titulo_al_diario(cj, monkeypatch):
    monkeypatch.setattr(cj, "es_privada", lambda t: "1:1" in t)
    msg = notas()
    msg.replace_header("Subject", "Notas: “1:1 Persona desempeño”, 18 nov 2026")
    cj.notas_gemini(1, msg, {"notas": {}})
    assert "1:1 Laura" in cj.fd_falso.hilos[0]                      # Discord, como antes
    d = cj.fd_falso.diario[0]
    assert d["titulo_diario"] == "Reunión privada" and "Laura" not in d["texto_diario"]
    assert "-privada-" in cj.fd_falso.claves[0] and "laura" not in cj.fd_falso.claves[0]
    assert cj.lanzados[0][-1] == "th1"


def test_es_privada_usa_la_regla_de_reunion_py(cj, monkeypatch):
    assert cj.es_privada_real("Revisión Semanal") is True           # sin reunion.py: se trata como privada (solo el diario)
    if not (AQUI / "reunion.py").exists():
        pytest.skip("sin reunion.py junto a las pruebas")
    cj.REUNIONES.mkdir(parents=True, exist_ok=True)
    (cj.REUNIONES / "reunion.py").write_text((AQUI / "reunion.py").read_text())
    monkeypatch.setitem(sys.modules, "notion_ro", types.SimpleNamespace(consultar=lambda *a, **k: []))
    assert cj.es_privada_real("1:1 Persona desempeño") is True and cj.es_privada_real("Revisión Semanal") is False
