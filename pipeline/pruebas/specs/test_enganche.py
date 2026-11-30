"""El enganche de la spec doble en encargos-auto.py y en revisar-pr.py, sin red ni modelos: spec_doble.py, encargo.py, gh y
claude-tarea son falsos.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q test_enganche.py
(ENCARGOS_AUTO=<ruta> y REVISAR_PR=<ruta> para probar otras copias; por defecto, las de ~/pipeline)
"""
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent


def _script(var, nombre):
    return Path(os.environ.get(var) or next((x for x in (AQUI / nombre, Path.home() / "pipeline" / nombre) if x.exists()),
                                            AQUI / nombre))


ENCARGOS_AUTO = _script("ENCARGOS_AUTO", "encargos-auto.py")
REVISAR_PR = _script("REVISAR_PR", "revisar-pr.py")


def cargar(ruta, nombre):
    sp = importlib.util.spec_from_file_location(nombre, ruta)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


class R:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


# ---------------------------------------------------------------- encargos-auto

class Sub:
    """subprocess.run falso: spec_doble.py fondo y encargo.py nuevo (guarda el texto del encargo)."""

    def __init__(self, fondo_rc=0):
        self.fondo_rc = fondo_rc
        self.cmds = []
        self.textos = []

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        if cmd[1].endswith("spec_doble.py"):
            assert cmd[2:] == ["fondo", cmd[3], "--publicar"] and kw.get("timeout", 999) <= 30
            return R(self.fondo_rc, "jerry-spec-x" if not self.fondo_rc else "", "" if not self.fondo_rc else "Failed")
        if cmd[1].endswith("encargo.py"):
            self.textos.append(Path(cmd[cmd.index("--archivo") + 1]).read_text())
            return R(0, "1128-170000-issue\n")
        raise AssertionError(f"subprocess inesperado: {cmd}")

    def orden(self):
        return ["spec" if c[1].endswith("spec_doble.py") else "encargo" for c in self.cmds]


@pytest.fixture
def ea(tmp_path, monkeypatch):
    mod = cargar(ENCARGOS_AUTO, "encargos_auto_enganche")
    st = tmp_path / "state"
    st.mkdir()
    (tmp_path / "encargos").mkdir()
    sd = tmp_path / "spec_doble.py"
    sd.write_text("# falso\n")
    for k, v in {"HOME": tmp_path, "STATE": st, "BASE": tmp_path / "encargos", "REG": st / "encargos-auto.json",
                 "AVISOS": tmp_path / "avisar-en-prod.json", "SOPORTE_OFF": st / "encargos-auto-soporte-off",
                 "SOPORTE_CACHE": st / "encargos-auto-soporte.json", "TRANSFERIDAS": st / "mono-transferidas.json",
                 "KANBAN_DB": tmp_path / "kanban.db", "SECO": False, "SPEC_DOBLE": sd}.items():
        monkeypatch.setattr(mod, k, v)
    (st / "encargos-auto-soporte-off").write_text("")
    (st / "encargos-auto-requerimientos-off").write_text("")
    mod.logs = []
    monkeypatch.setattr(mod, "log", lambda s: mod.logs.append(s))
    am = types.SimpleNamespace(NUNCA={"wapi-go", "wapi-gateway", "platform-gate"}, SOPORTADAS={"nova"},
                               mapa=lambda: {"conversations": {"app": "conversations", "destino": "apps/conversations"}},
                               estado=lambda r: "pausa:sin soporte")
    monkeypatch.setitem(sys.modules, "apps_mono", am)

    def gh(*a, timeout=60):
        if a[:2] == ("issue", "view"):
            return {"number": int(a[2]), "title": "No carga el chat", "url": f"https://github.com/x/y/issues/{a[2]}",
                    "state": "OPEN", "labels": [{"name": "app:conversations"}]}
        if a[:2] == ("pr", "list"):
            return []
        raise AssertionError(f"gh inesperado: {a}")
    monkeypatch.setattr(mod, "gh", gh)
    (tmp_path / "avisar-en-prod.json").write_text(json.dumps({"Funnelchat#77": {
        "estado": "pendiente", "prometido_at": __import__("time").strftime("%Y-%m-%dT%H:%M"), "nombre": "Ana",
        "resumen": "no carga el chat"}}))
    return mod


def test_fuente1_lanza_la_spec_antes_del_encargo_y_el_texto_la_trae(ea, monkeypatch):
    s = Sub()
    monkeypatch.setattr(ea.subprocess, "run", s)
    ea.main()
    assert s.orden() == ["spec", "encargo"] and s.cmds[0][3] == "77"
    t = s.textos[0]
    assert "spec_doble.py esperar 77" in t and t.index("Spec doble:") < t.index("Tu trabajo:")
    assert "NO repitas el análisis" in t and "Diferencias con la spec" in t and "CA1" in t
    assert t.count("Tu trabajo:") == 1
    assert json.loads(ea.REG.read_text())["Funnelchat#77"]["encargo"] == "1128-170000-issue"


def test_spec_apagada_el_encargo_sale_como_antes(ea, monkeypatch):
    (ea.STATE / "spec-doble-off").write_text("")
    s = Sub()
    monkeypatch.setattr(ea.subprocess, "run", s)
    ea.main()
    assert s.orden() == ["encargo"] and "Spec doble" not in s.textos[0]


def test_si_no_se_puede_lanzar_la_spec_el_encargo_sale_igual(ea, monkeypatch):
    s = Sub(fondo_rc=1)
    monkeypatch.setattr(ea.subprocess, "run", s)
    ea.main()
    assert s.orden() == ["spec", "encargo"] and "Spec doble" not in s.textos[0]
    assert any("no pude lanzar la spec doble" in x for x in ea.logs)


def test_sin_spec_doble_instalada_no_la_lanza(ea, monkeypatch):
    ea.SPEC_DOBLE.unlink()
    s = Sub()
    monkeypatch.setattr(ea.subprocess, "run", s)
    ea.main()
    assert s.orden() == ["encargo"]


def test_seco_no_lanza_nada(ea, monkeypatch):
    monkeypatch.setattr(ea, "SECO", True)
    s = Sub()
    monkeypatch.setattr(ea.subprocess, "run", s)
    ea.main()
    assert s.cmds == [] and any("con la spec doble" in x for x in ea.logs)
    with pytest.raises(RuntimeError):
        ea.preparar_spec(77)


def test_fuentes_de_soporte_y_requerimientos_tambien_la_traen(ea, monkeypatch):
    s = Sub()
    monkeypatch.setattr(ea.subprocess, "run", s)
    monkeypatch.setattr(ea, "juan_jid", lambda: "1@s.whatsapp.net")
    c = {"n": 88, "clave": "Funnelchat#88", "fid": "FC-1", "rid": "r1"}
    assert ea.lanzar_encargo_soporte(c, "t", ea.PLANTILLA_SOPORTE[:200] + "\nTu trabajo: arreglar", "Soporte") == "1128-170000-issue"
    assert ea.lanzar_encargo_requerimiento(c, "t", "Issue …\nTu trabajo: implementarlo", "Producto") == "1128-170000-issue"
    assert s.orden() == ["spec", "encargo", "spec", "encargo"]
    for t in s.textos:
        assert "spec_doble.py esperar 88" in t and t.index("Spec doble:") < t.index("Tu trabajo:")


def test_con_spec_sin_tu_trabajo_va_al_final(ea):
    assert ea.con_spec("pedido libre", "BLOQUE\n") == "pedido libre\n\nBLOQUE\n"
    assert ea.con_spec("a\nTu trabajo: b", "") == "a\nTu trabajo: b"


# ---------------------------------------------------------------- revisar-pr

PR = {"number": 55, "title": "[accounts] login sin correo", "body": "Closes #12", "headRefOid": "f" * 40,
      "headRefName": "hermes/accounts-12", "baseRefName": "main", "files": [{"path": "apps/accounts/app/Login.php"}],
      "closingIssuesReferences": [{"number": 12}], "url": "https://github.com/x/y/pull/55"}
SPEC_MD = "<!-- jerry:spec-doble n=12 sha=abc -->\n## Spec de Jerry: doble (Claude Opus + GPT)\n- **CA1** entra sin correo"


@pytest.fixture
def rp(tmp_path, monkeypatch):
    mod = cargar(REVISAR_PR, "revisar_pr_enganche")
    st = tmp_path / "state"
    monkeypatch.setattr(mod, "ST", st)
    monkeypatch.setattr(mod, "VER", st / "veredictos")
    monkeypatch.setattr(mod, "SPECS", st / "specs-doble")
    mod.visto = {}

    def sh(*cmd, timeout=180, cwd=None, env=None):
        if cmd[:3] == ("gh", "pr", "view"):
            return 0, json.dumps(PR), ""
        if cmd[:3] == ("gh", "pr", "diff"):
            return 0, "diff --git a/x b/x\n", ""
        if cmd[:3] == ("gh", "issue", "view"):
            assert "comments" in cmd[-1]
            return 0, json.dumps({"number": 12, "title": "No entra", "body": "cuerpo de la issue",
                                  "comments": mod.comentarios}), ""
        if cmd[:3] == ("gh", "api", "user"):
            return 0, "jerry-funnelchat\n", ""
        if cmd[0] == str(mod.CLAUDE_TAREA):
            mod.visto["pr"] = (Path(cwd) / "PR.md").read_text()
            mod.visto["revision"] = (Path(cwd) / "REVISION.md").read_text()
            (Path(cwd) / "VEREDICTO.json").write_text(json.dumps({"veredicto": "aprobado", "resumen": "ok", "hallazgos": [],
                                                                  "critico": [], "requiere_aprobacion": None}))
            return 0, "", ""
        raise AssertionError(f"sh inesperado: {cmd}")
    monkeypatch.setattr(mod, "sh", sh)
    mod.comentarios = []
    monkeypatch.setattr(sys, "argv", ["revisar-pr.py", "55"])
    return mod


def test_revisor_recibe_la_spec_local(rp):
    rp.SPECS.mkdir(parents=True)
    (rp.SPECS / "issue-12.md").write_text(SPEC_MD)
    assert rp.main() == 0
    pr = rp.visto["pr"]
    assert "cuerpo de la issue" in pr and "### Spec doble de la issue #12" in pr and "**CA1** entra sin correo" in pr
    assert "<!-- jerry:spec-doble" not in pr
    assert "criterios de aceptación" in rp.visto["revision"] and "Fuera de alcance" in rp.visto["revision"]


def test_revisor_toma_la_spec_del_comentario_de_jerry_y_no_la_de_otro(rp):
    rp.comentarios = [{"author": {"login": "alguien"}, "body": SPEC_MD.replace("CA1** entra", "CA1** FALSA")},
                      {"author": {"login": "jerry-funnelchat"}, "body": SPEC_MD}]
    assert rp.main() == 0
    assert "**CA1** entra sin correo" in rp.visto["pr"] and "FALSA" not in rp.visto["pr"]


def test_revisor_sin_spec_queda_como_antes(rp):
    rp.comentarios = [{"author": {"login": "alguien"}, "body": SPEC_MD}]
    assert rp.main() == 0
    assert "Spec doble de la issue" not in rp.visto["pr"] and "cuerpo de la issue" in rp.visto["pr"]
