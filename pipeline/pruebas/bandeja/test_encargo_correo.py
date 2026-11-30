"""17-nov: la entrega por correo de encargo.py (--para mail:<dirección>). Sin red: SMTP falso.

    uv run -q --no-project --with pytest --with pyyaml python -m pytest -q test_encargo_correo.py
"""
import json
import smtplib
import subprocess
import time
import types
from email.utils import parseaddr

import pytest

from test_dm_bandeja import e  # noqa: F401 (fixture que usa en)
from test_revision_encargos import en, _ns  # noqa: F401 (en es un fixture)

F_DIR = "francisco.prueba@gmail.com"
CITA = "<CAF-uno@mail.gmail.com>"


@pytest.fixture
def smtp(en, monkeypatch):
    """SMTP falso; la clave en ~/.hermes/secretos y personas con «email» en el state del encargo."""
    clave = en.BASE.parent / "GMAIL_JERRY_APP_PASSWORD"
    clave.write_text("abcd efgh ijkl mnop\n")
    en.CLAVE_CORREO = clave
    (en.STATE / "personas.json").write_text(json.dumps({
        "100000000000000313": {"nombre": "Francisco", "rol": "cmo", "email": [F_DIR]},
        "x1": {"nombre": "Uno", "email": ["compartida@gmail.com"]}, "x2": {"nombre": "Dos", "email": "compartida@gmail.com"}}))
    reg = types.SimpleNamespace(enviados=[], falla=None, logins=[])

    class Smtp:
        def __init__(self, host, port, timeout=None):
            assert (host, port) == ("smtp.gmail.com", 465) and timeout

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, c):
            reg.logins.append((u, c))
            if reg.falla:
                raise reg.falla

        def send_message(self, msg, from_addr=None, to_addrs=None):
            reg.enviados.append({"msg": msg, "from": from_addr, "to": list(to_addrs)})
            return {}
    monkeypatch.setattr(smtplib, "SMTP_SSL", Smtp)
    return reg


def _encargo(en, eid="1117-100000-informe", entrega=None, **st):
    d = en.BASE / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "ENTREGA.json").write_text(json.dumps(entrega or {"texto": "Hola, Francisco:\n\nTe mando el informe.\n\nJerry 2.0",
                                                            "archivos": []}))
    est = {"id": eid, "titulo": "Correo: Informe", "para": f"mail:{F_DIR}", "cita": CITA, "asunto": "Informe de ventas",
           "quien": "Francisco", "estado": "terminado", "creado_at": int(time.time()), **st}
    en.guardar(d, est)
    return d, est


# ---------------------------------------------------------------- nuevo

def test_nuevo_guarda_asunto_y_valida_el_destino(en, capsys):
    en.nuevo(_ns(para=f"mail:  {F_DIR.upper()} ", cita=CITA, asunto="Informe\r\nBcc: otro@x.com", clave=f"mail:{CITA}"))
    eid = capsys.readouterr().out.strip()
    st = en.leer(en.BASE / eid)
    assert st["para"] == f"mail:{F_DIR}" and st["cita"] == CITA and st["asunto"] == "Informe Bcc: otro@x.com"
    for malo in (f"mail:{F_DIR}, otro@gmail.com", "mail:jerry@funnelchat.com", "mail:no-es-correo", f"mail:{F_DIR}\nCc: x@y.com"):
        with pytest.raises(SystemExit):
            en.nuevo(_ns(para=malo))
    en.nuevo(_ns(para=f"mail:{F_DIR}", cita="<a@b>\r\nBcc: x@y.com", titulo="Otro"))
    eid = capsys.readouterr().out.strip().splitlines()[-1]
    assert en.leer(en.BASE / eid)["cita"] is None, "un Message-ID con saltos de línea no llega a In-Reply-To"


def test_nuevo_sin_asunto_funciona_como_antes(en, capsys):
    en.nuevo(_ns())   # el Namespace de las pruebas de antes no trae «asunto»
    eid = capsys.readouterr().out.strip()
    assert "asunto" not in en.leer(en.BASE / eid)


@pytest.mark.parametrize("asunto,re_", [("Informe", "Re: Informe"), ("Re: Informe", "Re: Informe"), ("RE: x", "RE: x"),
                                        ("rv: x", "Re: rv: x"), ("AW: x", "AW: x"), ("", "Re: tu correo a Jerry"),
                                        (None, "Re: tu correo a Jerry"),
                                        ("a\r\nBcc: x@y.com", "Re: a Bcc: x@y.com"), ("Fwd: x", "Re: Fwd: x")])
def test_asunto_respuesta(en, asunto, re_):
    assert en.asunto_respuesta(asunto) == re_


# ---------------------------------------------------------------- entregar

def test_entrega_un_correo_en_el_hilo_solo_a_esa_direccion(en, smtp, tmp_path):
    d, st = _encargo(en)
    (d / "informe.pdf").write_bytes(b"%PDF-1.4 x")
    fuera = tmp_path / "fc_secrets"
    fuera.write_text("TOKEN=...")
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "Hola, Francisco:\n\nTe mando el informe.",
                                                "archivos": [str(d / "informe.pdf"), str(fuera)]}))
    assert en.entregar(d, st) == "entregado"
    [r] = smtp.enviados
    m = r["msg"]
    assert r["to"] == [F_DIR] and r["from"] == "jerry@funnelchat.com" and smtp.logins == [("jerry@funnelchat.com", "abcdefghijklmnop")]
    assert m["To"] == F_DIR and m["Cc"] is None and m["Bcc"] is None and parseaddr(str(m["From"])) == ("Jerry 2.0", "jerry@funnelchat.com")
    assert m["Subject"] == "Re: Informe de ventas" and m["In-Reply-To"] == CITA and m["References"] == CITA
    assert m["Auto-Submitted"] == "auto-replied" and m["Message-ID"] == f"<encargo-{st['id']}@funnelchat.com>"
    assert m.get_body(("plain",)).get_content().startswith("Hola, Francisco:")
    assert [a.get_filename() for a in m.iter_attachments()] == ["informe.pdf"], "nada de afuera de la carpeta del encargo"
    assert en.leer(d)["entregado"] == ["correo"]
    assert en.entregar(d, en.leer(d)) == "entregado" and len(smtp.enviados) == 1, "idempotente"


def test_falla_del_smtp_queda_como_texto_sin_la_clave(en, smtp):
    d, st = _encargo(en)
    smtp.falla = smtplib.SMTPAuthenticationError(535, b"bad credentials abcdefghijklmnop")
    r = en.entregar(d, st)
    assert r.startswith("falló el correo:") and "abcdefghijklmnop" not in r and not smtp.enviados
    assert "correo" not in (en.leer(d).get("entregado") or [])
    smtp.falla = None
    assert en.entregar(d, en.leer(d)) == "entregado" and len(smtp.enviados) == 1


def test_reentregar_por_comando(en, smtp, capsys):
    d, st = _encargo(en)
    st["entrega"] = "falló el correo: timeout"
    en.guardar(d, st)
    en.reentregar(st["id"])
    assert capsys.readouterr().out.strip() == "entregado" and en.leer(d)["entrega"] == "entregado" and len(smtp.enviados) == 1
    en.reentregar(st["id"])
    assert len(smtp.enviados) == 1
    d2, st2 = _encargo(en, eid="1117-100001-corriendo", estado="corriendo")
    with pytest.raises(SystemExit):
        en.reentregar(st2["id"])


def test_interruptor_no_manda(en, smtp):
    (en.STATE / "correo-equipo-off").write_text("")
    d, st = _encargo(en)
    assert "correo-equipo-off" in en.entregar(d, st) and not smtp.enviados


@pytest.mark.parametrize("dest,ok", [(F_DIR, True), ("alguien@funnelchat.com", True), ("otra@gmail.com", False),
                                     ("compartida@gmail.com", False), ("jerry@funnelchat.com", False),
                                     ("x@funnelchat.com.malo.com", False), ("x@sub.funnelchat.com", False)])
def test_solo_a_una_direccion_autorizada(en, smtp, dest, ok):
    d, st = _encargo(en, para=f"mail:{dest}")
    r = en.entregar(d, st)
    assert (r == "entregado") is ok and bool(smtp.enviados) is ok


def test_adjuntos_que_no_entran_en_un_correo(en, smtp, monkeypatch):
    monkeypatch.setattr(en, "CORREO_ADJ_MAX", 100)
    d, st = _encargo(en)
    (d / "chico.pdf").write_bytes(b"x" * 60)
    (d / "grande.pdf").write_bytes(b"x" * 60)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "listo", "archivos": [str(d / "chico.pdf"), str(d / "grande.pdf")]}))
    r = en.entregar(d, st)
    assert r.startswith("entregado sin grande.pdf") and [a.get_filename() for a in smtp.enviados[0]["msg"].iter_attachments()] == ["chico.pdf"]


def test_sin_cita_va_sin_in_reply_to(en, smtp):
    d, st = _encargo(en, cita=None, asunto=None)
    assert en.entregar(d, st) == "entregado"
    m = smtp.enviados[0]["msg"]
    assert m["In-Reply-To"] is None and m["Subject"] == "Re: tu correo a Jerry"


def test_no_promete_el_aviso_de_produccion(en, smtp):
    d, st = _encargo(en, entrega={"texto": "listo", "prs": [{"clave": "Funnelchat#900",
                                                            "pr": "https://github.com/Funnelchat20/Funnelchat/pull/901"}]})
    assert en.anotar_prs(d, st) == [] and json.loads(en.AVISOS.read_text()) == {}
    assert "Por correo no se promete avisar" in en.REGLAS and "sin Markdown pesado" in en.REGLAS


# ---------------------------------------------------------------- correr: entrega y aviso a Juan

def _correr(en, monkeypatch, entrega, **st):
    d, est = _encargo(en, entrega=entrega, estado="en_cola", intentos=[], **st)
    (d / "ENTREGA.json").unlink()
    (d / "ENCARGO.md").write_text("# x\n")
    avisos = []
    monkeypatch.setattr(en, "avisar_juan", lambda t, espera=0: avisos.append(t))
    monkeypatch.setattr(en, "kr", lambda: types.SimpleNamespace(
        cuentas_disponibles=lambda: [{"alias": "cuenta2"}], claude_env=lambda c: {}, claude_falla_cuenta=lambda *a: False,
        claude_cmd=lambda c, cmd, *a: cmd, correr_en_grupo=lambda cmd, timeout=None, **kw: en.subprocess.run(cmd, **kw)))  # 26-nov: claude_cmd (21-nov, cuentas «reserva»), como el real con una cuenta normal

    def run(cmd, **kw):
        (d / "ENTREGA.json").write_text(json.dumps(entrega))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "ok"}), "")
    en.subprocess = types.SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)
    en.correr(est["id"])
    return en.leer(d), avisos


def test_correr_entrega_por_correo(en, smtp, monkeypatch):
    st, avisos = _correr(en, monkeypatch, {"texto": "Hola, Francisco: listo.", "archivos": []})
    assert st["estado"] == "terminado" and st["entrega"] == "entregado" and len(smtp.enviados) == 1 and not avisos


def test_correo_de_juan_que_no_sale_se_le_avisa(en, smtp, monkeypatch):
    smtp.falla = OSError("sin red")
    st, avisos = _correr(en, monkeypatch, {"texto": "listo", "archivos": []}, de_juan=True, quien="Juan")
    assert st["entrega"].startswith("falló el correo") and avisos and "falló el correo" in avisos[0]
