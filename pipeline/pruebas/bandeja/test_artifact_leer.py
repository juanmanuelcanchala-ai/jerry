"""artifact-leer.py (25-nov): artifacts de claude.ai para los encargos de Jerry 2.0, sin red (Claude falso)."""
import importlib.util
import json
import os
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))


def _modulo(nombre, archivo):
    spec = importlib.util.spec_from_file_location(nombre, str(AQUI / archivo))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


al = _modulo("artifact_leer", "artifact-leer.py")
LINK = "Agencias — Mockups: https://claude.ai/artifact/AAAAAAAAAAAAAAAAAAAA03?sk=BBBBBBBBBBBBBBBBBBBB01#page-dcb81aee8d83"
DC = ('<!doctype html><html><head><title>t</title><script src="./support.js"></script></head><body><x-dc>'
      '<helmet><style>body{{margin:0}}</style></helmet><div><h1>{h}</h1><button>{b}</button></div></x-dc>'
      '<script type="text/x-dc" data-dc-script>class Component extends DCLogic {{}}</script></body></html>')


def _claude(archivos=None, resumen="", rc=0, fuera=None, error=""):
    """Un correr_claude falso: deja los archivos en la carpeta (o fuera de ella) y responde como el lector."""
    vistos = {}

    def correr(url, carpeta):
        vistos["url"], vistos["carpeta"] = url, carpeta
        rutas = []
        for nombre, texto in (archivos or {}).items():
            p = Path(fuera or carpeta) / nombre
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(texto)
            rutas.append(str(p))
        r = {"titulo": "Agencias — Mockups", "tipo": "Design", "archivos": rutas, "resumen": resumen, "error": error}
        return rc, "Listo.\n" + json.dumps(r, ensure_ascii=False)
    return correr, vistos


def _log(tmp_path, monkeypatch):
    monkeypatch.setattr(al, "LOG", tmp_path / "logs" / "artifact-leer.log")
    return tmp_path / "logs" / "artifact-leer.log"


def test_artifact_link_se_limpia():
    assert al.limpiar_link(LINK) == "https://claude.ai/artifact/AAAAAAAAAAAAAAAAAAAA03?sk=BBBBBBBBBBBBBBBBBBBB01"
    assert al.limpiar_link("mira https://claude.ai/code/artifact/11111111-2222-4333-8444-55555555b578 ya") == \
        "https://claude.ai/code/artifact/11111111-2222-4333-8444-55555555b578"
    assert al.limpiar_link("https://claude.ai/public/artifacts/11111111-2222-4333-8444-55555555b578").endswith("b578")
    assert al.limpiar_link("https://claude.ai/chat/11111111-2222-4333-8444-55555555b578") is None
    assert al.limpiar_link("https://evil.example/artifact/AAAAAAAAAAAAAAAAAAAA03") is None


def test_artifact_no_soportado_no_llama_a_claude(tmp_path):
    correr, vistos = _claude()
    r = al.bajar("https://docs.google.com/document/d/abc", tmp_path, correr=correr)
    assert r["estado"] == "no_soportado" and not vistos


def test_artifact_lienzo_ok_con_contenido_en_orden(tmp_path, monkeypatch):
    log = _log(tmp_path, monkeypatch)
    canvas = {"v": 3, "title": "Agencias — Mockups", "order": ["Main.dc.html", "Crear.dc.html"],
              "boards": {"Main.dc.html": {"title": "1 · Clientes"}, "Crear.dc.html": {"title": "3 · Crear workspace"}}}
    correr, vistos = _claude({"canvas.json": json.dumps(canvas),
                              "Crear.dc.html": DC.format(h="Crear workspace de cliente", b="Pagar y crear"),
                              "Main.dc.html": DC.format(h="Agencia", b="Crear workspace de cliente")})
    r = al.bajar(LINK, tmp_path / "enc", correr=correr)
    assert r["estado"] == "ok" and r["n_archivos"] == 3 and r["titulo"] == "Agencias — Mockups"
    assert vistos["url"].endswith("?sk=BBBBBBBBBBBBBBBBBBBB01") and "#page" not in vistos["url"]
    assert Path(vistos["carpeta"]).name == "artifact-AAAAAAAAAAAAAAAAAAAA03"
    t = Path(r["contenido"]).read_text()
    assert t.index("## 1 · Clientes") < t.index("## 3 · Crear workspace") and "Pagar y crear" in t
    assert "margin:0" not in t and "DCLogic" not in t
    assert "BBBBBBBBBBBBBBBBBBBB01" not in log.read_text() and " ok 3 archivos" in log.read_text()


def test_artifact_archivos_fuera_de_la_carpeta_se_copian(tmp_path, monkeypatch):
    _log(tmp_path, monkeypatch)
    afuera = tmp_path / "scratch"
    correr, _ = _claude({"index.html": DC.format(h="Hola", b="Entrar")}, fuera=afuera)
    r = al.bajar(LINK, tmp_path / "enc", correr=correr)
    assert r["estado"] == "ok" and r["archivos"] == [str(Path(r["carpeta"]) / "index.html")]
    assert "Entrar" in Path(r["contenido"]).read_text()


def test_artifact_solo_resumen(tmp_path, monkeypatch):
    _log(tmp_path, monkeypatch)
    correr, _ = _claude(resumen="Pantalla 1: lista de clientes con su plan.")
    r = al.bajar(LINK, tmp_path, correr=correr)
    assert r["estado"] == "ok" and r["solo_resumen"] and "lista de clientes" in Path(r["archivos"][0]).read_text()


def test_artifact_sin_acceso_y_sin_cupo(tmp_path, monkeypatch):
    _log(tmp_path, monkeypatch)
    correr, _ = _claude(error="Artifact not found or not shared with you")
    r = al.bajar(LINK, tmp_path, correr=correr)
    assert r["estado"] == "sin_acceso" and "organización" in r["que_hacer"] and "not shared" in r["detalle"]
    correr, _ = _claude(rc=75)
    assert al.bajar(LINK, tmp_path, correr=correr)["estado"] == "sin_cupo"


def test_artifact_no_hereda_la_cuenta_del_encargo(tmp_path, monkeypatch):
    visto = {}

    class R:
        returncode, stdout, stderr = 0, json.dumps({"result": "{}", "is_error": False}), ""

    def run(cmd, **kw):
        visto.update(cmd=cmd, env=kw["env"], entrada=kw["input"])
        return R()
    monkeypatch.setattr(al.subprocess, "run", run)
    for k in ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "ANTHROPIC_BASE_URL", "CLAUDE_RESERVA_ID"):
        monkeypatch.setenv(k, "del-encargo")
    al.correr_claude("https://claude.ai/artifact/abcdefgh", str(tmp_path))
    env, cmd = visto["env"], visto["cmd"]
    assert env["CLAUDE_CODE_ARTIFACT"] == "1" and not any(k in env for k in ("CLAUDE_CODE_OAUTH_TOKEN",
                                                                            "CLAUDE_CONFIG_DIR", "ANTHROPIC_BASE_URL",
                                                                            "CLAUDE_RESERVA_ID"))
    i = cmd.index("--tools")
    assert cmd[i + 1:i + 3] == ["Artifact", "ToolSearch"] and "Bash" not in cmd and "bypassPermissions" not in cmd
    assert "nunca uses publish, delete" in visto["entrada"] and str(tmp_path) in visto["entrada"]
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "del-encargo"   # el entorno del proceso no se toca


def test_artifact_regla_del_encargo():
    r = _modulo("encargo_artif", "encargo.py").REGLAS
    assert "python3 ~/pipeline/artifact-leer.py <link> --carpeta <tu carpeta>" in r and "CONTENIDO.md" in r
    assert "Descargar" in r and "nunca los abras en un navegador" in r
    assert "verificación anti-robots que no" not in r   # la regla vieja («no se pueden leer») ya no está
