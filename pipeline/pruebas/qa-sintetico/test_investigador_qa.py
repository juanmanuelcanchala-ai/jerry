"""28-nov: el Investigador toma las caídas del QA sintético (fuente «qa-sintetico» en state/incidentes.jsonl).

Carga ~/pipeline/investigador.py (o INVESTIGADOR=<ruta> para probar una copia) con dobles de aws_ro, deploy_ledger,
fischer_discord, sentry_ro, lanzar_sentry y hallazgo: no habla con Sentry, AWS, Discord, GitHub ni Claude, y no escribe en
state/ (todo va a una carpeta temporal).
"""
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

RUTA = Path(os.environ.get("INVESTIGADOR") or Path.home() / "pipeline" / "investigador.py")
T = 1795860000  # 28-11-2026 10:00 UTC


class Sentry(types.ModuleType):
    ORG = "org"

    def get(self, *a, **k):
        raise AssertionError("una caída del QA sintético no se busca en Sentry")

    def ultimo_evento(self, *a, **k):
        raise AssertionError("una caída del QA sintético no se busca en Sentry")

    def issues(self, *a, **k):
        return []


@pytest.fixture
def inv(tmp_path, monkeypatch):
    ledger = []
    dobles = {
        "aws_ro": types.ModuleType("aws_ro"),
        "deploy_ledger": types.ModuleType("deploy_ledger"),
        "fischer_discord": types.ModuleType("fischer_discord"),
        "sentry_ro": Sentry("sentry_ro"),
        "lanzar_sentry": types.ModuleType("lanzar_sentry"),
        "hallazgo": types.ModuleType("hallazgo"),
        "centinela": types.ModuleType("centinela"),
    }
    dobles["deploy_ledger"].leer = lambda: ledger
    dobles["fischer_discord"].leer = lambda *a: {}
    dobles["fischer_discord"].post = lambda *a, **k: None
    lanzados = []
    dobles["lanzar_sentry"].lanzar = lambda *a: lanzados.append(a) or ("sentry:" + a[0], "card-1")
    dobles["hallazgo"].anotar = lambda *a, **k: None
    dobles["centinela"].PROYECTOS = {}
    for n, mod in dobles.items():
        monkeypatch.setitem(sys.modules, n, mod)
    sp = importlib.util.spec_from_file_location("investigador_prueba", str(RUTA))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m.ST = tmp_path
    m.INC_F = tmp_path / "incidentes.jsonl"
    m.EST_F = tmp_path / "investigador.json"
    m.REP_D = tmp_path / "investigador"
    m._ledger, m._lanzados, m._avisos = ledger, lanzados, []
    monkeypatch.setattr(m, "avisar", lambda texto, mencion=False: m._avisos.append((texto, mencion)))
    monkeypatch.setattr(m, "ya_trabajado", lambda iid, repo: "")
    return m


def corrida_que_fallo(tmp_path):
    """Lo que deja qa-sintetico.py de un intento fallido: resultado.json, guion.js y la captura del paso."""
    sal = tmp_path / "qa-sintetico" / "corridas" / "20261128-103000" / "etiquetas" / "intento-2"
    sal.mkdir(parents=True)
    (sal / "resultado.json").write_text(json.dumps({
        "pasos": [{"nombre": "Lista las etiquetas", "ok": True},
                  {"nombre": "Crea la etiqueta", "ok": False, "error": "no apareció la fila 3001234567"}],
        "errores": ["500 POST https://conversations-api.funnelchat.app/v1/tags"]}))
    (sal / "guion.js").write_text('const QA_SELLO="p1030";\n// prelude\n// flujo: etiquetas\nawait paso("Crea la etiqueta", ...);\n')
    (sal / "paso-2.png").write_bytes(b"png")
    return sal


def linea_qa(sal, estado="falla", issue="qa-sintetico-etiquetas-20261128-1030", ts=T):
    return {"ts": ts, "fuente": "qa-sintetico", "issue": issue, "proyecto": "qa-sintetico-etiquetas", "repo": "conversations",
            "titulo": "QA sintético: «Etiquetas» falla en «Crea la etiqueta»: no apareció la fila", "eventos": 2, "usuarios": 0,
            "link": str(sal / "paso-2.png"), "razon": "flujo crítico que andaba y falló 2 veces seguidas", "estado": estado,
            "flujo": "etiquetas", "apps": ["conversations"], "paso": "Crea la etiqueta", "error": "no apareció la fila",
            "captura": str(sal / "paso-2.png"), "video": None,
            "deploy": {"app": "conversations", "sha": "bbbbbbbbb", "fin": "2026-11-28T09:00:00Z", "run_id": 7},
            "ultimo_ok": "2026-11-27T10:30:00Z"}


def escribir(m, *lineas):
    m.INC_F.write_text("".join(json.dumps(l) + "\n" for l in lineas))


SENTRY = {"ts": T - 5000, "fuente": "sentry", "issue": "7863641212", "proyecto": "communities", "repo": "communities",
          "titulo": "rZ", "eventos": 24, "usuarios": 3, "link": "https://sentry/7863641212", "razon": "sin deploy"}


class Kr:
    def __init__(self, d):
        self.d, self.prompts, self.trazas = d, [], []

    def agente_json(self, fn, prompt, requeridos, validar):
        self.prompts.append(prompt)
        assert validar(self.d) == "", validar(self.d)
        return self.d, ""

    def traza(self, *a, **k):
        self.trazas.append(a)


def reporte(tipo="ruido", confianza="media"):
    return {"resumen": "el botón «Crear etiqueta» cambió de texto", "tipo": tipo, "repo": "conversations",
            "causa_raiz": "el front renombró el botón", "ubicacion": [{"archivo": "apps/conversations/front/x.tsx", "linea": 3,
                                                                     "por_que": "texto nuevo"}],
            "arreglo_en_main": "", "confianza": confianza, "por_que_confianza": "leí el front", "no_verificado": []}


def test_el_prompt_del_qa_reemplaza_la_entrada(inv):
    assert inv.PROMPT_QA != inv.PROMPT and "QA sintético" in inv.PROMPT_QA and "Centinela no pudo" not in inv.PROMPT_QA


def test_incidentes_toma_el_qa_mientras_cae_y_primero(inv, tmp_path):
    sal = corrida_que_fallo(tmp_path)
    vuelto = "qa-sintetico-chat-20261127-1030"
    escribir(inv, SENTRY, linea_qa(sal), linea_qa(sal, issue=vuelto), linea_qa(sal, "normalizado", issue=vuelto),
             {"fuente": "otra", "issue": "x"})
    xs = inv.incidentes()
    assert [x["issue"] for x in xs] == ["qa-sintetico-etiquetas-20261128-1030", "7863641212"]


def test_investigar_qa_sin_sentry_con_la_evidencia_de_la_corrida(inv, tmp_path):
    sal = corrida_que_fallo(tmp_path)
    inv._ledger += [{"repo": "Funnelchat:conversations", "ambiente": "produccion", "conclusion": "success",
                     "fin": "2026-11-28T09:00:00Z", "sha": "b" * 40},
                    {"repo": "Funnelchat:accounts", "ambiente": "produccion", "conclusion": "success",
                     "fin": "2026-11-28T09:10:00Z", "sha": "c" * 40}]
    kr = Kr(reporte())
    d, i, ev, motivo = inv.investigar(kr, linea_qa(sal))
    assert d and motivo == "" and i["userCount"] == 0 and i["status"] == "unresolved"
    assert "Crea la etiqueta" in ev and "FALLA" in ev and "500 POST" in ev and "// flujo: etiquetas" in ev
    assert "3001234567" not in ev                                  # limpio(): sin números largos
    assert "bbbbbbbbb" in ev and "ccccccccc" not in ev             # los deploys de la app, también los del monorepo
    assert "QA sintético" in kr.prompts[0] and "Funnelchat/apps" in kr.prompts[0]


def test_ruido_va_a_infra_con_la_captura_y_no_dice_sentry(inv, tmp_path):
    sal = corrida_que_fallo(tmp_path)
    linea = linea_qa(sal)
    est = {"hechos": {}}
    dia = {"fecha": "2026-11-28", "investigados": 0, "lanzados": 0}
    assert inv.investigar_uno(Kr(reporte()), est, dia, linea) is True
    h = est["hechos"][linea["issue"]]
    assert h["destino"] == "infra" and h["fuente"] == "qa-sintetico" and dia["investigados"] == 1
    texto, _ = inv._avisos[0]
    assert "QA sintético (captura): " + str(sal / "paso-2.png") in texto and "Sentry" not in texto
    assert (inv.REP_D / f"{linea['issue']}.json").exists()


def test_bug_de_codigo_va_al_po_como_spec(inv, tmp_path):
    sal = corrida_que_fallo(tmp_path)
    linea = linea_qa(sal)
    est = {"hechos": {}}
    dia = {"fecha": "2026-11-28", "investigados": 0, "lanzados": 0}
    inv.investigar_uno(Kr(reporte("codigo", "alta")), est, dia, linea)
    clave, titulo, texto, repo = inv._lanzados[0]
    assert clave == f"inv-{linea['issue']}" and repo == "conversations"
    assert texto.startswith("Bug de producción investigado") and "QA sintético (captura): " in texto and "Sentry:" not in texto
    assert est["hechos"][linea["issue"]]["destino"] == "po"


def test_sentry_sigue_igual(inv):
    assert inv.origen(SENTRY) == "Sentry"
    inv._ledger.append({"repo": "communities", "ambiente": "produccion", "conclusion": "success",
                        "fin": "2026-11-28T08:00:00Z", "sha": "d" * 40})
    assert "ddddddddd" in inv.deploys_antes("communities", T)
