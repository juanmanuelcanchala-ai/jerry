"""Pruebas del parche del runner (18-nov): reunion_flow manda los requerimientos al tablero de la Torre y no a #specs-fischer,
salvo con state/requerimientos-off o state/reunion-specs-on. No se importa kiro-runner.py entero (5000 líneas, servicios):
se sacan con ast REUNION_PROMPT, REUNION_SPECS_MAX, reunion_al_tablero y reunion_flow, y corren con dobles.
KIRO_RUNNER=<ruta> para probar otra copia (por defecto, la de esta carpeta)."""
import ast
import json
import os
import re
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("KIRO_RUNNER") or AQUI / "kiro-runner.py")
NOMBRES = {"REUNION_PROMPT", "REUNION_SPECS_MAX", "reunion_al_tablero", "reunion_flow"}

RESP = {"titulo": "Semanal", "resumen": "Se revisaron métricas.", "decisiones": ["seguir"], "requerimientos": [
    {"titulo": "Exportar tablero", "problema": "p", "pedido_por": "A", "prioridad": "Alta", "citas": ["[00:01:00] x"],
     "falta_definir": "", "estado": "pendiente", "evidencia": "", "propuesta": "spec", "app": "conversations", "tipo": "feature"},
    {"titulo": "Lista negra", "problema": "p", "pedido_por": "B", "prioridad": "Media", "citas": [], "falta_definir": "",
     "estado": "en_roadmap", "evidencia": "roadmap", "propuesta": "spec", "app": None, "tipo": "feature"},
    {"titulo": "Ya hecho", "problema": "p", "pedido_por": "B", "prioridad": "Baja", "citas": [], "falta_definir": "",
     "estado": "resuelto", "evidencia": "commit abc", "propuesta": "anotar", "app": "nova", "tipo": "mejora"},
    {"titulo": "Aclarar algo", "problema": "p", "pedido_por": "C", "prioridad": "sin decir", "citas": [], "falta_definir": "x",
     "estado": "pendiente", "evidencia": "", "propuesta": "aclarar", "app": "accounts", "tipo": "mejora"}]}


class FD:
    def __init__(self):
        self.posts, self.specs = [], {}

    def post(self, hilo, texto, **k):
        self.posts.append(texto)
        return {"id": "m"}

    def leer(self, nombre):
        return {"specs": dict(self.specs)}

    def actualizar_spec(self, clave, **campos):
        self.specs.setdefault(clave, {}).update(campos)

    def api(self, metodo, ruta, *a):
        return {"guild_id": "g1"}

    def enlace(self, guild, hilo):
        return f"https://discord.com/channels/{guild}/{hilo}"


def cargar(tmp_path, respuesta=RESP):
    arbol = ast.parse(SCRIPT.read_text())
    nodos = [n for n in arbol.body if (isinstance(n, ast.FunctionDef) and n.name in NOMBRES)
             or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in NOMBRES for t in n.targets))]
    assert {getattr(n, "name", None) or n.targets[0].id for n in nodos} == NOMBRES
    st = tmp_path / "state"
    st.mkdir(exist_ok=True)
    fd = FD()
    ns = {"json": json, "re": re, "time": time, "Path": Path, "HOME": tmp_path, "STATE": st, "FEATURE_REPOS": (),
          "ro_al_dia": lambda r: None, "analista": lambda wt, p: None, "fd": fd, "llamadas": {"kb": [], "run": [], "traza": []}}
    ns["kb"] = lambda *a: ns["llamadas"]["kb"].append(a)
    ns["traza"] = lambda *a, **k: ns["llamadas"]["traza"].append((a, k))

    def run(cmd, inp=None, **k):
        ns["llamadas"]["run"].append(cmd)
        return 0, '{"id": "t_spec"}'
    ns["run"] = run

    def agente_json(llamar, prompt, requeridos, valida):
        ns["prompt"] = prompt
        x = json.loads(json.dumps(respuesta))
        assert valida(x) == ""
        return x, json.dumps(x)
    ns["agente_json"] = agente_json
    exec(compile(ast.Module(body=nodos, type_ignores=[]), str(SCRIPT), "exec"), ns)
    d = tmp_path / "reuniones" / "1118-160422-notas-semanal"
    d.mkdir(parents=True)
    (d / "transcripcion.txt").write_text("Notas de Gemini …\n==== TRANSCRIPCIÓN COMPLETA ====\n00:00:00\nA: hola")
    (d / "contexto.json").write_text("{}")
    tarjeta = {"id": "t_reu", "body": f"MODO REUNION\nREUNION: {d}\nHILO: hilo-1\n"}
    return ns, fd, d, tarjeta


def test_con_el_tablero_no_hay_specs_ni_tarjetas(tmp_path):
    ns, fd, d, t = cargar(tmp_path)
    ns["reunion_flow"](t)
    assert fd.specs == {} and ns["llamadas"]["run"] == []
    assert not (ns["STATE"] / "autorizadas.json").exists()
    assert any(p.startswith("Van al tablero de requerimientos de la Torre (3)") for p in fd.posts)
    lista = next(p for p in fd.posts if p.startswith("**Requerimientos**"))
    assert lista.count("→ al tablero") == 3 and lista.count("→ anotado") == 1 and "al PO" not in lista
    kb = ns["llamadas"]["kb"][-1]
    assert kb[0] == "complete" and "al tablero de la Torre: 3" in kb[-1]
    x = json.loads((d / "requerimientos.json").read_text())
    assert x["requerimientos"][0]["app"] == "conversations" and x["requerimientos"][0]["tipo"] == "feature"
    assert "TRANSCRIPCIÓN COMPLETA" in ns["prompt"]      # la transcripción completa le llega al PO


@pytest.mark.parametrize("interruptor", ["requerimientos-off", "reunion-specs-on"])
def test_sin_el_tablero_vuelve_lo_de_antes(tmp_path, interruptor):
    ns, fd, d, t = cargar(tmp_path)
    (ns["STATE"] / interruptor).touch()
    ns["reunion_flow"](t)
    assert sorted(fd.specs) == ["reunion:1118-160422-notas-semanal-1", "reunion:1118-160422-notas-semanal-2"]
    assert len(ns["llamadas"]["run"]) == 2 and ns["llamadas"]["run"][0][:3] == ["hermes", "kanban", "create"]
    a = json.loads((ns["STATE"] / "autorizadas.json").read_text())
    assert a["specs"] == sorted(fd.specs)
    assert any("Pasan al PO" in p for p in fd.posts) and not any("Van al tablero" in p or "→ al tablero" in p for p in fd.posts)


def test_el_prompt_pide_app_y_tipo_y_se_puede_formatear(tmp_path):
    ns, _, _, _ = cargar(tmp_path)
    p = ns["REUNION_PROMPT"].format(transcripcion="T", contexto="C")
    assert '"app": "accounts|conversations|communities|stats|super-agents|nova|whalinks|webhook-service|wapi-go|null"' in p
    assert '"tipo": "feature|mejora|bug|otro"' in p and "TRANSCRIPCIÓN:\nT\n" in p


def test_sin_requerimientos_no_se_rompe(tmp_path):
    ns, fd, d, t = cargar(tmp_path, {**RESP, "requerimientos": []})
    ns["reunion_flow"](t)
    assert "No salieron requerimientos de producto de esta reunión." in fd.posts
    assert not any(p.startswith("Van al tablero") for p in fd.posts) and ns["llamadas"]["kb"][-1][0] == "complete"
