"""26-nov: respaldos de llamar_modelo cuando Claude no tiene cupo (Juan: «si claude-tarea no te deja abrir más sesiones, de
fallback ten claude-tarea kiro claude opus 5.5 xhigh» y «la api key de gemini … para mensajería y cosas ligeras»).
Claude (reserva llena: 75) → Kiro de solo lectura por claude-tarea → Gemini. Lo liviano (memorias): Gemini → Claude, sin
Kiro. Y kiro-solo-lectura.py: el agente de Kiro sin terminal, escritura ni web, con read/grep solo en sus carpetas."""
import base64
import json
import os
import subprocess
import sys
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import dm_bandeja as db  # noqa: E402
from test_dm_bandeja import e  # noqa: E402,F401 (e es un fixture)

AQUI = Path(__file__).parent


class _Proc:
    """Popen falso: cada llamada toma la próxima respuesta (rc, stdout) de la cola y anota el comando y el entorno."""
    cola, vistos = [], []

    def __init__(self, cmd, **kw):
        env = kw.get("env") or {}
        sis = env.get("JERRY_KIRO_SISTEMA")
        _Proc.vistos.append((cmd, env, Path(sis).read_text() if sis else None))
        self.returncode, self.pid = 0, 1
        self._r = _Proc.cola.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def communicate(self, timeout=None):
        self.returncode = self._r[0]
        return self._r[1], self._r[2] if len(self._r) > 2 else ""


@pytest.fixture
def r(tmp_path, monkeypatch, e):
    """Una cuenta «reserva»; claude-tarea, kiro-solo-lectura.py y la clave de Gemini falsos; urlopen falso."""
    sesiones = []
    kr = types.SimpleNamespace(registrar_sesion=lambda *a, **k: sesiones.append(a[:2] + (a[3],)),
                               cuentas_disponibles=lambda: [{"alias": "reserva", "dir": str(tmp_path / "c"), "reserva": True}],
                               claude_cmd=lambda c, cmd, *a: ["claude-tarea", "--no-esperar", "--", *cmd[1:]],
                               LIMITE_RE=db.re.compile("nunca"), CUENTA_RE=db.re.compile("nunca"))
    monkeypatch.setattr(db, "_kr", lambda: kr)
    monkeypatch.setattr(db, "subprocess", types.SimpleNamespace(Popen=_Proc, DEVNULL=-3, PIPE=-1,
                                                                TimeoutExpired=subprocess.TimeoutExpired))
    monkeypatch.setattr(db, "VACIO", tmp_path / "vacio")
    for n in ("CLAUDE_TAREA", "KIRO_SOLO_LECTURA", "GEMINI_CLAVE"):
        f = tmp_path / n
        f.write_text("clave-de-prueba\n" if n == "GEMINI_CLAVE" else "")
        monkeypatch.setattr(db, n, f)
    _Proc.cola, _Proc.vistos = [], []
    pedidos = []
    resp = {"codigo": 200, "texto": '{"accion": "ignorar"}'}

    class _Resp:
        def __init__(self, cuerpo):
            self.cuerpo = cuerpo

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return self.cuerpo

    def urlopen(req, timeout=None):
        pedidos.append((req.full_url, dict(req.header_items()), json.loads(req.data)))
        if resp["codigo"] != 200:
            raise urllib.error.HTTPError(req.full_url, resp["codigo"], "x", {}, None)
        return _Resp(json.dumps({"candidates": [{"content": {"parts": [{"text": "pensando…", "thought": True},
                                                                       {"text": resp["texto"]}]}}]}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return types.SimpleNamespace(sesiones=sesiones, pedidos=pedidos, resp=resp, tmp=tmp_path, e=e)


SIN_CUPO = (75, "", "claude-tarea: ninguna cuenta tiene margen ahora")


def test_sin_cupo_de_claude_contesta_kiro_opus_xhigh_de_solo_lectura(r):
    hist = r.tmp / "historial"
    hist.mkdir()
    _Proc.cola = [SIN_CUPO, (0, '```json\n{"accion": "ignorar"}\n```\n')]
    out = db.llamar_modelo("el pedido", reglas="REGLAS X", leer_dir=[str(hist)], buscar=True)
    assert json.loads(out[out.index("{"):out.rindex("}") + 1]) == {"accion": "ignorar"}
    (c1, _, _), (cmd, env, sis) = _Proc.vistos
    assert c1[0] == "claude-tarea" and cmd[0] == str(db.CLAUDE_TAREA)
    assert cmd[cmd.index("--proveedor") + 1] == "kiro" and cmd[cmd.index("--modelo") + 1] == "claude-opus-5.5"
    assert "--no-esperar" in cmd and cmd[-2:] == ["-p", "el pedido"] and "--kiro-unlock" not in cmd
    assert "--system-prompt" not in cmd and sis == "REGLAS X"   # las reglas van como prompt del agente, por archivo
    assert env["CLAUDE_RESERVAS_KIRO_BIN"] == str(db.KIRO_SOLO_LECTURA) and env["JERRY_KIRO_SOLO_LECTURA"] == "1"
    assert env["JERRY_KIRO_LEER"] == str(hist.resolve()) and env["JERRY_KIRO_BUSCAR"] == "1"
    assert env["JERRY_KIRO_ESFUERZO"] == "xhigh" and "FC_SECRETO" not in env and set(env) >= {"PATH", "HOME"}
    assert ("kiro", "claude-opus-5.5@kiro", 0) in r.sesiones and not r.pedidos   # Gemini no hizo falta


def test_sin_cupo_en_kiro_tampoco_contesta_gemini_sin_herramientas_y_con_las_carpetas_adentro(r):
    hist, imgs = r.tmp / "historial", r.tmp / "imagenes"
    hist.mkdir()
    imgs.mkdir()
    (hist / "historial.txt").write_text("[20-nov 10:00] Ana: el cliente es ClienteA\n")
    (imgs / "captura.png").write_bytes(b"\x89PNG\r\n\x1a\nfalso")
    (imgs / "otra.exe").write_bytes(b"MZ")
    _Proc.cola = [SIN_CUPO, (75, "", "Kiro: sin cupo")]
    assert db.llamar_modelo("el pedido", reglas="REGLAS X", leer_dir=[str(imgs), str(hist)], buscar=True) == '{"accion": "ignorar"}'
    [(url, headers, cuerpo)] = r.pedidos
    assert url.endswith("/models/gemini-3.8-flash:generateContent") and "clave" not in url
    assert headers["X-goog-api-key"] == "clave-de-prueba"
    assert cuerpo["systemInstruction"]["parts"][0]["text"] == "REGLAS X"
    assert cuerpo["generationConfig"]["responseMimeType"] == "application/json"
    partes = cuerpo["contents"][0]["parts"]
    assert partes[0]["text"] == "el pedido" and "sin herramientas" in partes[1]["text"]
    textos = "".join(p.get("text", "") for p in partes)
    assert "el cliente es ClienteA" in textos and "otra.exe" not in textos
    [img] = [p["inline_data"] for p in partes if "inline_data" in p]
    assert img["mime_type"] == "image/png" and base64.b64decode(img["data"]).startswith(b"\x89PNG")
    assert [s[0] for s in r.sesiones] == ["claude", "kiro", "gemini"] and r.sesiones[-1][2] == 0


def test_sin_ninguno_es_sin_cuenta_y_los_interruptores_apagan_cada_respaldo(r):
    _Proc.cola = [SIN_CUPO, (75, "")]
    r.resp["codigo"] = 429
    with pytest.raises(db.SinCuenta):
        db.llamar_modelo("p")
    assert len(r.pedidos) == 1
    r.resp["codigo"] = 200
    (r.e.st / "bandeja-kiro-off").write_text("")
    (r.e.st / "bandeja-gemini-off").write_text("")
    _Proc.vistos, _Proc.cola = [], [SIN_CUPO]
    with pytest.raises(db.SinCuenta):
        db.llamar_modelo("p")
    assert len(_Proc.vistos) == 1 and len(r.pedidos) == 1   # solo Claude
    (r.e.st / "bandeja-gemini-off").unlink()
    _Proc.cola = [SIN_CUPO]
    assert db.llamar_modelo("p") == '{"accion": "ignorar"}'   # sin Kiro, directo a Gemini


def test_un_pedido_que_no_entra_en_un_argumento_no_va_a_kiro(r):
    _Proc.cola = [SIN_CUPO]
    assert db.llamar_modelo("x" * (db.KIRO_PROMPT_MAX + 1)) == '{"accion": "ignorar"}'
    assert len(_Proc.vistos) == 1 and len(r.pedidos) == 1


def test_lo_liviano_va_primero_a_gemini_y_no_gasta_kiro(r):
    assert db.llamar_modelo("resumen", reglas="MEM", ligero=True) == '{"accion": "ignorar"}'
    assert not _Proc.vistos and len(r.pedidos) == 1   # ni Claude ni Kiro
    r.resp["codigo"] = 503
    _Proc.cola = [(0, json.dumps({"result": '{"memoria": "x"}'}))]
    assert db.llamar_modelo("resumen", reglas="MEM", ligero=True) == '{"memoria": "x"}'   # Gemini falló: Claude
    _Proc.cola = [SIN_CUPO]
    with pytest.raises(db.SinCuenta):
        db.llamar_modelo("resumen", reglas="MEM", ligero=True)
    assert all(c[0][0] == "claude-tarea" for c in _Proc.vistos)   # nunca Kiro


def test_las_memorias_de_chats_y_grupos_son_lo_liviano():
    import inspect
    for f in (db.chat_memoria, db.wg_memoria):
        assert "ligero=True" in inspect.getsource(f), f.__name__


# ---------------------------------------------------------------- kiro-solo-lectura.py (con un kiro-cli falso)

KIRO_FALSO = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
reg = {"args": a}
if "--agent" in a:
    f = os.path.join(os.environ["HOME"], ".kiro", "agents", a[a.index("--agent") + 1] + ".json")
    reg["agente"] = json.load(open(f))
open(os.environ["KIRO_LOG"], "a").write(json.dumps(reg) + "\n")
print("> listo")
'''


@pytest.fixture
def ks(tmp_path):
    fuente = AQUI / "kiro-solo-lectura.py"
    assert fuente.is_file(), "kiro-solo-lectura.py tiene que estar en correr.sh (o venir como candidato)"
    falso = tmp_path / "kiro-cli"
    falso.write_text(KIRO_FALSO)
    falso.chmod(0o755)
    home, log = tmp_path / "home", tmp_path / "kiro.log"
    home.mkdir()

    def correr(*args, **extra):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "JERRY_KIRO_REAL": str(falso), "KIRO_LOG": str(log), **extra}
        p = subprocess.run([sys.executable, str(fuente), *args], env=env, capture_output=True, text=True, timeout=60)
        regs = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        return p, regs
    return types.SimpleNamespace(correr=correr, home=home, tmp=tmp_path)


TAREA = ["chat", "--no-interactive", "--wrap", "never", "--agent", "claude-tarea-abc", "--model", "claude-opus-5.5", "hola"]


def test_ks_la_tarea_corre_con_un_agente_de_solo_lectura_en_sus_carpetas(ks):
    hist = ks.tmp / "historial"
    hist.mkdir()
    sis = ks.tmp / "reglas.md"
    sis.write_text("REGLAS DE LA BANDEJA")
    p, [reg] = ks.correr(*TAREA, JERRY_KIRO_SOLO_LECTURA="1", JERRY_KIRO_LEER=str(hist), JERRY_KIRO_BUSCAR="1",
                         JERRY_KIRO_SISTEMA=str(sis))
    assert p.returncode == 0, p.stderr
    a, ag = reg["args"], reg["agente"]
    assert a[a.index("--agent") + 1].startswith("jerry-solo-lectura-") and "claude-tarea-abc" not in a
    assert a[a.index("--effort") + 1] == "xhigh" and a[-1] == "hola" and a[a.index("--model") + 1] == "claude-opus-5.5"
    assert ag["tools"] == ["read", "grep"] and ag["allowedTools"] == [] and ag["mcpServers"] == {}
    assert ag["toolsSettings"] == {"read": {"allowedPaths": [str(hist.resolve())]}, "grep": {"allowedPaths": [str(hist.resolve())]}}
    assert ag["prompt"] == "REGLAS DE LA BANDEJA" and ag["includeMcpJson"] is False and ag["resources"] == []
    for malo in ("shell", "write", "web_fetch", "web_search", "delegate", "aws"):
        assert malo not in json.dumps(ag["tools"]), malo
    assert not list((ks.home / ".kiro" / "agents").glob("*.json"))   # el agente se borra al terminar


def test_ks_sin_carpetas_no_hay_ninguna_herramienta_y_sin_buscar_solo_read(ks):
    _, [reg] = ks.correr(*TAREA, JERRY_KIRO_SOLO_LECTURA="1")
    assert reg["agente"]["tools"] == [] and reg["agente"]["toolsSettings"] == {}
    _, [reg] = ks.correr(*TAREA, JERRY_KIRO_SOLO_LECTURA="1", JERRY_KIRO_LEER=str(ks.tmp), JERRY_KIRO_ESFUERZO="high")
    assert reg["agente"]["tools"] == ["read"] and reg["args"][reg["args"].index("--effort") + 1] == "high"


def test_ks_lo_que_no_es_una_tarea_pasa_tal_cual_y_sin_la_marca_no_corre_nada(ks):
    _, [reg] = ks.correr("whoami")
    assert reg == {"args": ["whoami"]}
    _, [reg] = ks.correr("chat", "--list-models", "--format", "json")
    assert reg["args"] == ["chat", "--list-models", "--format", "json"]
    p, regs = ks.correr(*TAREA)   # sin JERRY_KIRO_SOLO_LECTURA=1
    assert p.returncode == 2 and not regs and "no corro nada" in p.stderr


def test_ks_barre_agentes_viejos_de_llamadas_cortadas(ks):
    ag = ks.home / ".kiro" / "agents"
    ag.mkdir(parents=True)
    viejo, ajeno = ag / "jerry-solo-lectura-1-1.json", ag / "claude-tarea-abc.json"
    viejo.write_text("{}")
    ajeno.write_text("{}")
    os.utime(viejo, (1, 1))
    os.utime(ajeno, (1, 1))
    ks.correr(*TAREA, JERRY_KIRO_SOLO_LECTURA="1")
    assert not viejo.exists() and ajeno.exists()
