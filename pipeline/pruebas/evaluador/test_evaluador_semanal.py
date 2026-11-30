"""Pruebas del evaluador semanal (28-nov) con datos fijos: sin red, sin GitHub, sin WhatsApp y sin tocar state/.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q ~/pipeline/pruebas/evaluador
(EVALUADOR_SEMANAL=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("EVALUADOR_SEMANAL") or next(
    (x for x in (AQUI / "evaluador-semanal.py", Path.home() / "pipeline" / "evaluador-semanal.py") if x.exists()),
    AQUI / "evaluador-semanal.py"))


@pytest.fixture()
def ev(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("evaluador_semanal_prueba", SCRIPT)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    # nada de lo que se prueba puede escribir en el state real ni mandar nada
    monkeypatch.setattr(m, "SALIDAS", tmp_path / "salidas")
    monkeypatch.setattr(m, "OFF", tmp_path / "evaluador-semanal-off")
    monkeypatch.setattr(m, "ST", tmp_path / "state")

    def no_mandar(*a, **k):
        raise AssertionError("intentó mandar un WhatsApp")
    monkeypatch.setattr(m, "bandeja", no_mandar)
    monkeypatch.setattr(m, "gh", no_mandar)
    return m


def T(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


# ------------------------------------------------------------------------------------------------- utilidades sueltas ---
def test_ventana_por_defecto_es_la_semana_cerrada_de_lunes_a_domingo(ev):
    v = ev.ventana(ahora=T("2026-11-30T12:15:00Z"))   # lunes 7:15 Bogotá
    assert (v["desde"], v["hasta"], v["parcial"]) == ("2026-11-23", "2026-11-29", False)
    assert v["ini"] == T("2026-11-23T05:00:00Z") and v["fin"] == T("2026-11-30T05:00:00Z")


def test_ventana_con_semana_y_parcial(ev):
    v = ev.ventana("2026-11-21", ahora=T("2026-11-28T17:00:00Z"))
    assert v["ini"] == T("2026-11-21T05:00:00Z") and v["fin_semana"] == T("2026-11-28T05:00:00Z") and not v["parcial"]
    v = ev.ventana("2026-11-23", ahora=T("2026-11-28T17:00:00Z"))
    assert v["parcial"] and v["fin"] == T("2026-11-28T17:00:00Z")
    a = ev.anterior(v)
    assert (a["desde"], a["fin"]) == ("2026-11-16", v["ini"])


def test_percentiles_y_formatos(ev):
    e = ev.estad(list(range(1, 11)) + [None])
    assert e["n"] == 10 and e["mediana"] == 5.5 and abs(e["p90"] - 9.1) < 1e-9 and e["max"] == 10
    assert ev.estad([])["mediana"] is None
    assert ev.dur(45) == "45 s" and ev.dur(25 * 60) == "25 min" and ev.dur(6.3 * 3600) == "6,3 h" and ev.dur(3 * 86400) == "3,0 días"
    assert ev.num_es(13558) == "13.558" and ev.pct(0.725) == "72 %" and ev.usd(271.2) == "271 USD" and ev.usd(4.346) == "4,35 USD"
    assert ev.ts_iso("2026-11-28T14:21Z") == T("2026-11-28T14:21:00Z")
    assert ev.ts_iso("2026-11-28T16:40:58.518+00:00") == T("2026-11-28T16:40:58Z")
    assert ev.ts_iso(1795875625) == 1795875625


def test_produccion_es_main_o_tag_nunca_una_rama(ev):
    assert ev.es_prod({"ambiente": "produccion", "ref": "main"})
    assert ev.es_prod({"ambiente": "produccion", "ref": "conversations-v1.21.12"})
    assert ev.es_prod({"ambiente": "produccion", "ref": "v1.6.100"})
    assert not ev.es_prod({"ambiente": "produccion", "ref": "feat/1948-group-blacklist-panel"})
    assert not ev.es_prod({"ambiente": "staging?", "ref": "main"})
    assert ev.app_de_repo("Funnelchat:nova") == "nova" and ev.app_de_repo("nova") == "nova" and ev.app_de_repo("Funnelchat") is None


def run(rid, app, sha, fin, concl="success", ref="main", amb="produccion", prev=None, wf="Deploy", ini=None):
    return {"repo": f"Funnelchat:{app}", "run_id": rid, "workflow": f"{app} · {wf}", "ref": ref, "sha": sha, "ambiente": amb,
            "conclusion": concl, "inicio": ini or fin, "fin": fin, "prev_sha": prev, "archivos": 1, "migraciones": []}


def test_deploys_nova_cuenta_una_vez_y_rojos_con_recuperacion(ev):
    led = ev.preparar_ledger([
        run(1, "nova", "n1", "2026-11-26T10:00:00Z", wf="Build & Push image (GHCR)"),
        run(2, "nova", "n1", "2026-11-26T10:05:00Z", wf="Build & Push MCP image (GHCR) + Deploy ECS"),
        run(3, "conversations", "a4", "2026-11-26T15:00:00Z", concl="failure"),
        run(4, "conversations", "a5", "2026-11-26T15:30:00Z"),
        run(5, "conversations", "zz", "2026-11-26T16:00:00Z", ref="feat/x"),
    ])
    oks = ev.deploys_ok(led)
    assert set(oks) == {("nova", "n1"), ("conversations", "a5")}
    assert oks[("nova", "n1")]["fin"] == T("2026-11-26T10:05:00Z")
    v = ev.ventana("2026-11-23", ahora=T("2026-12-01T00:00:00Z"))
    r = ev.deploys_rojos(led, v)
    assert len(r) == 1 and r[0]["recuperacion_s"] == 1800


def test_rollback_por_fecha_de_commit_y_por_comparar(ev):
    led = ev.preparar_ledger([
        run(1, "conversations", "nuevo", "2026-11-26T10:00:00Z"),
        run(2, "conversations", "viejo", "2026-11-26T11:00:00Z", ref="conversations-v1.21.5", prev="nuevo"),
        run(3, "communities", "c2", "2026-11-26T12:00:00Z", ref="communities-v2.37.1", prev="c1"),
    ])
    fechas = {"nuevo": T("2026-11-26T09:00:00Z"), "viejo": T("2026-11-20T09:00:00Z")}
    rb = ev.rollbacks(led, fechas, comparar=lambda a, b: "ahead")
    assert [(x["app"], x["sha"]) for x in rb] == [("conversations", "viejo")]
    rb = ev.rollbacks(led, {}, comparar=lambda a, b: "behind")
    assert {x["sha"] for x in rb} == {"viejo", "c2"}


def test_log_de_la_pasada(ev):
    lineas = [
        "2026-11-27 21:09:41 #1508: vuelve a Jerry (el revisor independiente dio «cambios») → 1127-210941-corregir-el-pr-1508-el-revisor",
        "2026-11-28 02:15:25 #1537: queda para Juan (nivel crítico de la política de riesgo (pagos y facturación (back)))",
        "2026-11-27 21:22:30 #1321: vuelve a Jerry (tiene conflictos con main) → 1127-212230-corregir-el-pr-1321-tiene-conf",
        "2026-11-28 15:21:51 #1549 (conversations): mergeado",
        "2026-11-28 15:23:49 conversations: #1549, #1550 en producción (https://github.com/Funnelchat20/funnelchat/actions/runs/46159474016, 2 min desde el merge)",
        "2026-11-28 15:23:49 [seco] #1: vuelve a Jerry (x) → y",
        "basura",
    ]
    e = ev.eventos_pasada(lineas)
    tipos = [(x["tipo"], x["pr"]) for x in e]
    assert tipos == [("vuelve", 1508), ("para_juan", 1537), ("vuelve", 1321), ("mergeado", 1549), ("en_prod", 1549), ("en_prod", 1550)]
    assert e[1]["motivo"] == "nivel crítico de la política de riesgo (pagos y facturación (back))"
    assert e[4]["run"] == 46159474016
    assert ev.motivo_ronda(e[0]["motivo"]) == "revisor" and ev.motivo_ronda("el CI está en rojo (Back — Pest)") == "CI"
    assert ev.motivo_ronda(e[2]["motivo"]) == "conflicto con main"
    assert ev.motivo_juan(e[1]["motivo"]) == "nivel crítico de la política"
    assert ev.motivo_juan("trae migraciones: nunca sale solo") == "migraciones"
    assert ev.motivo_juan("el revisor dice que pide aprobación: …") == "piden aprobación"
    assert ev.motivo_juan("la corrección automática (x) terminó sin cambiar el PR") == "correcciones agotadas"


@pytest.mark.parametrize("entrega,esperado", [
    ({"texto": "#1549 quedó bien en producción: https://… En los 10 min después del deploy, Sentry no tiene nada nuevo."}, "ok"),
    ({"texto": "#1538 ya está en producción y no rompió nada: https://…"}, "ok"),
    ({"texto": "PR #1531 de communities verificado en producción, sin errores nuevos"}, "ok"),
    ({"texto": "#1600 rompió el envío de plantillas en producción: propongo el revert de #1600."}, "falla"),
    ({"texto": "El cambio no quedó bien: el botón sigue sin aparecer."}, "falla"),
    ({"texto": "No pude verificarlo: el cambio necesita un envío real y la cuenta de QA no puede."}, "no_verificable"),
    ({"texto": "Desplegado.", "para_juan": "Errores 500 en /api/x desde el deploy"}, "falla"),
    ({"texto": "algo raro", "resultado_prod": "no_verificable"}, "no_verificable"),
    ({"texto": "Listo."}, "sin_clasificar"),
    ({}, "sin_dato"),
])
def test_clasificar_verificacion(ev, entrega, esperado):
    assert ev.clasificar_verificacion(entrega) == esperado


def sesion(d, nombre, cwd, creada, creditos, mtime=None):
    j = {"session_id": nombre, "cwd": cwd, "created_at": creada, "updated_at": creada, "title": "x",
         "session_state": {"conversation_metadata": {"user_turn_metadatas": [
             {"model": "claude-opus-5.5", "metering_usage": [{"value": c, "unit": "credit", "unitPlural": "credits"} for c in creditos]}]}}}
    p = d / f"{nombre}.json"
    p.write_text(json.dumps(j))
    if mtime:
        os.utime(p, (mtime, mtime))
    (d / f"{nombre}.jsonl").write_text("{}\n")


def test_creditos_de_kiro_por_encargo_revisor_y_otros(ev, tmp_path):
    ses, enc = tmp_path / "ses", tmp_path / "encargos"
    ses.mkdir()
    sesion(ses, "a", f"{enc}/1124-095000-issue-90", "2026-11-24T10:00:00Z", [1.5, 2.5])
    sesion(ses, "b", f"{enc}/1124-095000-issue-90/repo", "2026-11-24T10:05:00Z", [6])
    sesion(ses, "c", "/tmp/revisor-pr100-abc123", "2026-11-24T10:01:00Z", [30, 6])
    sesion(ses, "d", "/tmp", "2026-11-24T10:01:00Z", [99])                     # subagente: no se abre
    sesion(ses, "e", "/home/hermes/.cache/dm-bandeja-vacio", "2026-11-24T10:01:00Z", [2])
    sesion(ses, "f", f"{enc}/viejo", "2026-10-01T10:00:00Z", [500], mtime=T("2026-10-01T10:00:00Z"))   # antes de «desde»
    k = ev.creditos_kiro(ses, T("2026-11-01T00:00:00Z"), enc)
    assert k["encargos"] == {"1124-095000-issue-90": 10.0}
    assert k["revisor"] == [{"pr": 100, "ts": T("2026-11-24T10:01:00Z"), "cred": 36.0, "modelos": ["claude-opus-5.5"]}]
    assert [x["cred"] for x in k["otros"]] == [2.0] and k["sesiones"] == 4


def test_prs_de_un_encargo(ev):
    assert ev.prs_de_encargo({"titulo": "Issue #90 de conversations"},
                             {"prs": [{"clave": "Funnelchat#90", "pr": "https://github.com/Funnelchat20/funnelchat/pull/100"}]}) == [100]
    assert ev.prs_de_encargo({"titulo": "Pasada de PRs listos: #1, #2", "prs_anotados": []}, {}) == [1, 2]
    assert ev.prs_de_encargo({"titulo": "Corregir el PR #1508 (el revisor independiente dio «cambios»"}, {}) == [1508]
    assert ev.prs_de_encargo({"titulo": "En producción (conversations): #1549", "clave": "verificacion-prod-x"}, {}) == [1549]
    assert ev.prs_de_encargo({"titulo": "Issue #1546 de conversations"}, {}) == []   # el número es de la issue, no del PR


# --------------------------------------------------------------------------------------------- una semana completa ---
def pr(n, autor, rama, creado, mergeado, mergeo="jerry-funnelchat", app="conversations", titulo="arreglo", body="",
       commits=("jerry-funnelchat",), etiquetas=(), head=None, issues=(), revisiones=()):
    return {"n": n, "titulo": titulo, "body": body, "creado": T(creado), "mergeado": T(mergeado) if mergeado else None,
            "cerrado": T(mergeado) if mergeado else None, "estado": "MERGED" if mergeado else "OPEN", "rama": rama,
            "head": head or f"h{n}", "autor": autor, "mergeo": mergeo if mergeado else None, "merge_commit": f"m{n}",
            "apps": [app] if app else [], "app": app, "labels": [], "issues": list(issues),
            "autores_commit": sorted(commits), "revisiones": list(revisiones),
            "etiquetas": [{"tipo": t, "ts": T(ts), "label": l, "actor": "jerry-funnelchat"} for t, l, ts in etiquetas]}


def URL(n):
    return f"https://github.com/Funnelchat20/funnelchat/pull/{n}"


def encargo(eid, titulo, creado, terminado, prs=(), claude_usd=0.0, kiro=0.0, entrega=None, tiempos=None, clave=""):
    e = {"id": eid, "dir": "/x", "titulo": titulo, "clave": clave, "creado": T(creado), "terminado": T(terminado),
         "estado": "terminado", "quien": "Juan", "claude_usd": claude_usd, "con_claude": claude_usd > 0,
         "agente_s": (tiempos or {}).get("agente_s", 600), "tiempos": tiempos, "entrega": entrega or {}, "kiro_cred": kiro}
    e["tipo"] = None
    return e


@pytest.fixture()
def datos(ev):
    led = ev.preparar_ledger([
        run(901, "conversations", "p1", "2026-11-17T10:40:00Z"),
        run(902, "accounts", "p2", "2026-11-18T10:20:00Z"),
        run(903, "accounts", "p3", "2026-11-19T10:30:00Z"),
        run(1001, "conversations", "a1", "2026-11-24T10:25:00Z"),
        run(1002, "accounts", "b1", "2026-11-24T12:10:00Z", ini="2026-11-24T12:01:00Z"),
        run(1004, "conversations", "a3", "2026-11-24T12:35:00Z"),
        run(1003, "conversations", "a2", "2026-11-25T09:03:00Z"),
        run(1005, "nova", "n1", "2026-11-26T10:00:00Z", wf="Build & Push image (GHCR)"),
        run(1006, "nova", "n1", "2026-11-26T10:05:00Z", wf="Build & Push MCP image (GHCR) + Deploy ECS"),
        run(1007, "conversations", "a4", "2026-11-26T15:00:00Z", concl="failure"),
        run(1008, "conversations", "a5", "2026-11-26T15:30:00Z"),
        run(1009, "conversations", "rama", "2026-11-26T16:00:00Z", ref="feat/x"),
        run(1010, "conversations", "st", "2026-11-26T16:00:00Z", amb="staging?"),
    ])
    prs = {p["n"]: p for p in [
        pr(50, "jerry-funnelchat", "hermes/conversations-40", "2026-11-17T10:00:00Z", "2026-11-17T10:30:00Z"),
        pr(51, "jerry-funnelchat", "hermes/accounts-41", "2026-11-18T10:00:00Z", "2026-11-18T10:10:00Z", app="accounts"),
        pr(52, "jerry-funnelchat", "agent/accounts-42", "2026-11-19T09:00:00Z", "2026-11-19T10:00:00Z", app="accounts"),
        pr(100, "jerry-funnelchat", "hermes/conversations-90", "2026-11-24T10:00:00Z", "2026-11-24T10:20:00Z", head="s100b",
           issues=[{"n": 90, "creado": T("2026-11-24T09:50:00Z"), "autor": "jerry-funnelchat"}]),
        pr(101, "jerry-funnelchat", "agent/accounts-x", "2026-11-24T11:00:00Z", "2026-11-24T12:00:00Z", app="accounts",
           mergeo="juanmanuelcanchala-ai", head="s101"),
        pr(102, "dev-alejandro", "feat/x", "2026-11-25T08:00:00Z", "2026-11-25T09:00:00Z", mergeo="dev-alejandro",
           commits=("dev-alejandro",)),
        pr(103, "dev-alejandro", "revert-100-x", "2026-11-24T12:00:00Z", "2026-11-24T12:30:00Z",
           mergeo="dev-alejandro", titulo='Revert "arreglo (#100)"', body="Reverts Funnelchat20/Funnelchat#100",
           commits=("dev-alejandro",)),
        pr(104, "jerry-funnelchat", "hermes/communities-7", "2026-11-25T09:00:00Z", "2026-11-26T10:00:00Z", app="communities",
           etiquetas=[("LabeledEvent", "espera-juan", "2026-11-25T10:00:00Z")]),
        pr(105, "jerry-funnelchat", "hermes/conversations-8", "2026-11-26T09:00:00Z", "2026-11-26T09:30:00Z",
           commits=("jerry-funnelchat", "juanccollazos"), app=None),
        pr(106, "juanmanuelcanchala-ai", "fix/algo", "2026-11-26T09:00:00Z", "2026-11-26T09:30:00Z",
           mergeo="juanmanuelcanchala-ai", app=None),   # del operador, no de Jerry
    ]}
    esperando = [pr(107, "jerry-funnelchat", "hermes/accounts-9", "2026-11-27T09:00:00Z", None, app="accounts",
                    etiquetas=[("LabeledEvent", "espera-juan", "2026-11-27T10:00:00Z")])]
    produccion = [
        {"ts": T("2026-11-17T10:45:00Z"), "evento": "produccion", "pr": URL(50),
         "deploy": "conversations: conversations-deploy.yml → success https://github.com/Funnelchat20/funnelchat/actions/runs/901"},
        {"ts": T("2026-11-18T10:25:00Z"), "evento": "produccion", "pr": URL(51), "deploy": "accounts → success …/actions/runs/902"},
        {"ts": T("2026-11-19T10:35:00Z"), "evento": "produccion", "pr": URL(52), "deploy": "accounts → success …/actions/runs/903"},
        {"ts": T("2026-11-24T10:30:00Z"), "evento": "produccion", "pr": URL(100), "deploy": "… https://x/actions/runs/1001"},
        {"ts": T("2026-11-24T12:40:00Z"), "evento": "produccion", "pr": URL(103), "deploy": "… https://x/actions/runs/1004"},
        {"ts": T("2026-11-24T12:41:00Z"), "evento": "verificado", "pr": URL(100), "resultado": "sin_superficie"},
    ]
    pasada = ev.eventos_pasada([
        "2026-11-24 10:05:00 #100: vuelve a Jerry (el revisor independiente dio «cambios») → 1124-100500-corregir-el-pr-100",
        "2026-11-25 10:00:00 #104: queda para Juan (nivel crítico de la política de riesgo (pagos y facturación (back)))",
        "2026-11-25 09:03:30 conversations: #102 en producción (https://github.com/Funnelchat20/funnelchat/actions/runs/1003, 2 min desde el merge)",
    ])
    veredictos = [
        {"pr": 100, "sha": "s100a", "veredicto": "cambios", "ts": T("2026-11-24T10:05:00Z"),
         "hallazgos": [{"gravedad": "media"}], "requiere_aprobacion": None},
        {"pr": 100, "sha": "s100b", "veredicto": "aprobado", "ts": T("2026-11-24T10:15:00Z"), "hallazgos": []},
        {"pr": 101, "sha": "s101", "veredicto": "cambios", "ts": T("2026-11-24T11:30:00Z"),
         "hallazgos": [{"gravedad": "alta"}, {"gravedad": "baja"}], "requiere_aprobacion": "de Alejandro"},
    ]
    t_issue = {"v": 1, "total_s": 1300, "espera_turno_s": 30, "agente_s": 1200, "con_trazas": True,
               "por_categoria_s": {"tests": 300, "modelo": 900}}
    encs = [
        encargo("1124-095000-issue-90", "Issue #90 de conversations", "2026-11-24T09:50:00Z", "2026-11-24T10:10:00Z",
                kiro=50.0, entrega={"prs": [{"pr": URL(100)}]}, tiempos=t_issue),
        encargo("1124-100500-corregir-el-pr-100", "Corregir el PR #100 (el revisor independiente dio «cambios»",
                "2026-11-24T10:05:00Z", "2026-11-24T10:14:00Z", kiro=20.0),
        encargo("1124-102600-en-producci-n-conversations-100", "En producción (conversations): #100", "2026-11-24T10:26:00Z",
                "2026-11-24T10:40:00Z", claude_usd=1.5, clave="verificacion-prod-conversations-a1",
                entrega={"texto": "#100 rompió el envío de plantillas en producción: propongo el revert."}),
        encargo("1117-100000-issue-40", "Issue #40 de conversations", "2026-11-17T09:40:00Z", "2026-11-17T10:00:00Z",
                kiro=30.0, entrega={"prs": [{"pr": URL(50)}]}),
    ]
    for e in encs:
        e["tipo"] = ev.tipo_encargo(e)
        e["prs"] = ev.prs_de_encargo(e, e["entrega"])
    avisar = {
        "Funnelchat#90": {"pr_monorepo": URL(100), "reportado_at": T("2026-11-24T09:45:00Z"), "avisado_at": "2026-11-24T10:30Z",
                          "quien": "Ana"},
        "Funnelchat#40": {"pr_monorepo": URL(51), "prometido_at": "2026-11-18T09:58Z", "avisado_at": "2026-11-18T10:30Z"},
        "Funnelchat#41": {"pr_monorepo": URL(100), "reportado_at": T("2026-11-24T09:00:00Z"), "ya_en_produccion": [{"x": 1}],
                          "avisado_at": "2026-11-24T10:30Z"},
    }
    kiro = {"encargos": {}, "sesiones": 2, "otros": [],
            "revisor": [{"pr": 100, "ts": T("2026-11-24T10:04:00Z"), "cred": 36.0, "modelos": []},
                        {"pr": 100, "ts": T("2026-11-24T10:14:00Z"), "cred": 36.0, "modelos": []}]}
    return {"ahora": T("2026-12-01T00:00:00Z"), "errores": [], "desde": T("2026-11-16T05:00:00Z"), "ledger": led,
            "produccion": produccion, "pasada": pasada, "veredictos": veredictos, "encargos": encs, "avisar": avisar,
            "ok_juan": set(), "kiro": kiro, "prs": prs, "commits_main": [], "heads": {}, "esperando": esperando,
            "github": True, "comparar": None}


def semanas(ev):
    v = ev.ventana("2026-11-23", ahora=T("2026-12-01T00:00:00Z"))
    return v, ev.anterior(v)


def test_dora_de_una_semana(ev, datos):
    v, va = semanas(ev)
    act, ant = ev.calcular(datos, v), ev.calcular(datos, va)
    D = act["dora"]
    assert D["deploys"] == 6 and ant["dora"]["deploys"] == 3          # nova una vez; rama y staging fuera
    assert D["ramas_excluidas"] == 1 and D["rojos"] == 1 and D["recuperacion_rojos"]["mediana"] == 1800
    # lead time PR → producción: #100 25 min (run 1001), #101 70 min (siguiente deploy de accounts), #102 63 min (log),
    # #103 35 min (run 1004); #104-#106 sin deploy
    assert sorted(round(x / 60) for x in [25 * 60, 70 * 60, 63 * 60, 35 * 60]) == [25, 35, 63, 70]
    assert D["lead_pr"]["n"] == 4 and D["lead_pr"]["mediana"] == pytest.approx(49 * 60)
    assert D["sin_prod"] == 3
    assert ant["dora"]["lead_pr"]["mediana"] == pytest.approx(40 * 60)   # 40, 20 y 90 min
    # pedido → producción: Ana 40 min; el «ya estaba en producción» no cuenta
    assert D["pedido_prod"]["n"] == 1 and D["pedido_prod"]["mediana"] == pytest.approx(40 * 60)
    assert D["pedidos_meta"] == 0.0 and ant["dora"]["pedidos_meta"] == 0.0
    assert ant["dora"]["pedido_prod"]["mediana"] == pytest.approx(22 * 60)
    assert D["issue_prod"]["mediana"] == pytest.approx(35 * 60)
    # #100: revertido por #103 y con la verificación en falla = UN cambio fallido de 6 deploys; recuperación hasta el deploy
    # del revert (10:25 → 12:35)
    assert D["n_fallidos"] == 1 and D["cfr"] == pytest.approx(1 / 6)
    assert {f["por"] for f in D["fallidos"]} == {"revert", "verificación: no funciona en producción"}
    assert D["recuperacion"]["mediana"] == pytest.approx(130 * 60)
    conv = next(a for a in D["por_app"] if a["app"] == "conversations")
    assert conv["deploys"] == 4 and conv["fallidos"] == 1 and conv["rojos"] == 1


def test_aciertos_de_una_semana(ev, datos):
    v, va = semanas(ev)
    act, ant = ev.calcular(datos, v), ev.calcular(datos, va)
    A = act["aciertos"]
    assert A["jerry_mergeados"] == 4                                   # #106 (fix/ del operador) no es de Jerry
    assert A["sin_intervencion"] == 1 and A["pct_sin_intervencion"] == 0.25
    mot = {x["n"]: x["motivos"] for x in A["intervenciones"]}
    assert mot[101] == ["lo mergeó el operador"] and mot[104] == ["esperó a Juan"] and mot[105] == ["commits de juanccollazos"]
    assert ant["aciertos"]["pct_sin_intervencion"] == 1.0
    assert A["rondas"] == 1 and A["rondas_motivos"] == {"revisor": 1} and A["rondas_por_pr"] == 0.25
    assert ant["aciertos"]["rondas_por_pr"] is None                    # antes del camino rápido no se registraban
    assert A["veredictos"] == {"aprobado": 1, "cambios": 2, "bloqueo": 0} and A["hallazgos"] == {"media": 1, "alta": 1, "baja": 1}
    assert A["requiere_aprobacion"] == 1
    assert A["cambios_con_cambio"] == 1 and [x["pr"] for x in A["cambios_sin_cambio"]] == [101]
    assert A["cambios_sin_cambio"][0]["mergeado"]
    assert A["verificaciones"] == {"falla": 1} and A["verificaciones_auto"] == {"sin_superficie": 1}
    esperas = {x["pr"]: x for x in A["esperas"]}
    assert esperas[104]["espera_s"] == 24 * 3600 and esperas[104]["como"] == "salió"
    assert esperas[104]["motivo"] == "nivel crítico de la política"
    assert [x["pr"] for x in A["esperando_ahora"]] == [107]
    assert A["espera"]["mediana"] == 24 * 3600


def test_costo_de_una_semana(ev, datos):
    v, va = semanas(ev)
    C = ev.calcular(datos, v)["costo"]
    assert C["encargos"] == 3 and C["claude_usd"] == 1.5
    assert C["kiro_cred_encargos"] == 70.0 and C["kiro_cred_revisor"] == 72.0 and C["kiro_cred"] == 142.0
    assert C["usd_total"] == pytest.approx(1.5 + 142 * ev.USD_POR_CREDITO_KIRO)
    # PR #100 en producción: issue 50 + corrección 20 + verificación (1,5 USD) + revisor 72 créditos
    top = C["top_prs"][0]
    assert top["pr"] == 100 and top["kiro_cred"] == 142.0 and top["claude_usd"] == 1.5
    assert C["prs_con_costo"] == 1 and C["por_pr"]["mediana"] == pytest.approx(1.5 + 142 * ev.USD_POR_CREDITO_KIRO)
    assert C["top_encargos"][0]["id"] == "1124-095000-issue-90" or C["top_encargos"][0]["usd"] >= C["top_encargos"][1]["usd"]
    assert C["por_tipo"]["corrección de PR"]["kiro_cred"] == 20.0
    T_ = ev.calcular(datos, v)["tiempo"]
    assert T_["encargos"] == 1 and T_["categorias"] == {"modelo": 900, "tests": 300}


def test_hotfix_que_cita_un_pr_reciente_es_cambio_fallido(ev, datos):
    datos["prs"][108] = pr(108, "dev-alejandro", "hotfix/conversations-x", "2026-11-25T11:00:00Z", "2026-11-25T12:00:00Z",
                           mergeo="dev-alejandro", titulo="hotfix: la regresión de #102 en el envío",
                           body="Closes #90. El cambio de #102 rompió el envío.")
    datos["prs"][109] = pr(109, "dev-alejandro", "hotfix/sin-numero", "2026-11-26T11:00:00Z", "2026-11-26T12:00:00Z",
                           mergeo="dev-alejandro", titulo="hotfix urgente")
    datos["prs"][110] = pr(110, "jerry-funnelchat", "hermes/x", "2026-11-26T11:00:00Z", "2026-11-26T12:00:00Z",
                           titulo="mejora", body="Closes #102")   # «closes» cita una issue, no rompe nada
    prod = ev.mapa_prod(datos)
    f = ev.cambios_fallidos(datos, prod)
    por = {(x["pr"], x["por"]) for x in f}
    assert (102, "hotfix") in por and (None, "hotfix sin PR identificado") in por
    assert not any(x["arreglo"] == 110 for x in f)


def test_empeoro_dice_lo_peor_y_completa_hasta_tres(ev, datos):
    v, va = semanas(ev)
    act, ant = ev.calcular(datos, v), ev.calcular(datos, va)
    fr = ev.empeoro(act, ant)
    assert 3 <= len(fr) <= 5
    texto = " ".join(fr)
    assert "sin intervención humana bajaron de 100 % a 25 %" in texto
    assert "PR abierto a producción (mediana) subió de 40 min a 49 min" in texto
    # nada empeora contra sí misma: igual salen 3 frases (meta de 20 min, PRs esperando a Juan, falla en producción)
    fr2 = ev.empeoro(act, act)
    assert len(fr2) == 3 and "meta de 20 min" in fr2[0] and "#107" in fr2[1] and "falla" in fr2[2]


def test_mensaje_y_html(ev, datos):
    v, va = semanas(ev)
    act, ant = ev.calcular(datos, v), ev.calcular(datos, va)
    fr = ev.empeoro(act, ant)
    m = ev.mensaje(act, ant, fr)
    assert m.startswith("Evaluador semanal de Jerry (23-nov al 29-nov)")
    assert "Deploys a producción: 6 (antes 3)" in m and "Lo que empeoró:" in m and "créditos de Kiro" in m
    h = ev.armar_html(act, ant, fr, ["GitHub: caído"])
    assert "<h2>DORA</h2>" in h and "Lo que empeoró" in h and "Cambios fallidos" in h and "GitHub: caído" in h
    assert "SUPUESTO" in h and "#100" in h
    json.dumps({"a": act}, default=str)


# ------------------------------------------------------------------------------------------------------ main y envío ---
def test_seco_no_manda_y_el_interruptor_frena(ev, datos, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ev, "juntar", lambda desde, ahora=None, github=True, rutas=None: datos)
    monkeypatch.setattr(ev, "a_pdf", lambda h, p: (_ for _ in ()).throw(RuntimeError("sin chromium")))
    monkeypatch.setattr(ev, "enviar", lambda *a, **k: pytest.fail("en seco no se manda"))
    assert ev.main(["--semana", "2026-11-23", "--seco", "--salida", str(tmp_path / "s")]) == 0
    out = capsys.readouterr().out
    assert "Evaluador semanal de Jerry" in out and "[seco] no mando nada" in out
    assert (tmp_path / "s" / "evaluador.html").exists() and (tmp_path / "s" / "mensaje.txt").exists()
    ev.OFF.parent.mkdir(parents=True, exist_ok=True)
    ev.OFF.touch()
    monkeypatch.setattr(ev, "juntar", lambda *a, **k: pytest.fail("apagado no mide"))
    assert ev.main(["--semana", "2026-11-23"]) == 0


def test_manda_una_vez_por_semana(ev, datos, monkeypatch, tmp_path):
    monkeypatch.setattr(ev, "juntar", lambda desde, ahora=None, github=True, rutas=None: datos)
    monkeypatch.setattr(ev, "a_pdf", lambda h, p: (Path(p).write_bytes(b"%PDF" + b"0" * 6000), p)[1])
    enviados = []
    monkeypatch.setattr(ev, "enviar", lambda texto, doc, caption: enviados.append((texto, str(doc), caption)) or ["i1", "i2"])
    assert ev.main(["--semana", "2026-11-23"]) == 0
    assert len(enviados) == 1 and enviados[0][1].endswith("Evaluador_semanal_2026-11-23.pdf")
    assert json.loads((ev.SALIDAS / "enviados.json").read_text())["2026-11-23"]["ids"] == ["i1", "i2"]
    assert ev.main(["--semana", "2026-11-23"]) == 0 and len(enviados) == 1          # no repite
    assert ev.main(["--semana", "2026-11-23", "--forzar"]) == 0 and len(enviados) == 2


def test_enviar_va_solo_a_juan(ev, monkeypatch, tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "personas.json").write_text(json.dumps({"juan": {"rol": "approver", "whatsapp": ["+57 321 000 1111"]},
                                                                  "ana": {"rol": "equipo", "whatsapp": ["+57 300"]}}))
    llamadas = []

    class B:
        def wa_enviar(self, jid, texto):
            llamadas.append(("texto", jid))
            return {"id": "t1"}

        def wa_enviar_archivo(self, jid, ruta, como, caption=""):
            llamadas.append(("archivo", jid, como, Path(ruta).name))
            return {"id": "a1"}
    assert ev.enviar("hola", tmp_path / "x.pdf", "detalle", b=B(), espera=0) == ["t1", "a1"]
    assert llamadas == [("texto", "573210001111@s.whatsapp.net"), ("archivo", "573210001111@s.whatsapp.net", "document", "x.pdf")]


# ------------------------------------------------------------------------------------------ cambios de prompt o modelo ---
def test_cambios_de_prompt_de_la_semana(ev, datos, tmp_path):
    import hashlib
    d = tmp_path / "pipe"
    (d / "archivo-bak" / "pipeline").mkdir(parents=True)
    v1 = 'MODELOS = ("gpt-5.6-sol",)\nCHECKLIST = """revisa a"""\nX = 1\n'
    v2 = 'MODELOS = ("gpt-5.6-sol",)\nCHECKLIST = """revisa a\ny b"""\nX = 1\n'
    v3 = 'MODELOS = ("gpt-5.6-sol",)\nCHECKLIST = """revisa a\ny b"""\nX = 2\n'      # solo código: no es cambio de prompt
    v4 = 'MODELOS = ("gpt-5.6-terra",)\nCHECKLIST = """revisa a\ny b"""\nX = 2\n'  # cambia el modelo
    (d / "archivo-bak" / "pipeline" / "revisar-pr.py.bak-1120000000").write_text(v1)
    (d / "revisar-pr.py.bak-1124100000").write_text(v2)
    (d / "revisar-pr.py.bak-1125100000").write_text(v3)
    (d / "revisar-pr.py").write_text(v4)
    (d / "revisar-pr.py.bak-raro.tmp").write_text("no")
    h = {k: hashlib.sha1(x.encode()).hexdigest() for k, x in (("v1", v1), ("v2", v2), ("v3", v3), ("v4", v4))}
    idx = ev.indice_versiones([d, d / "archivo-bak" / "pipeline"])
    assert set(h.values()) <= set(idx)
    log = [f"2026-11-20 00:00:00 operador pipeline/revisar-pr.py {h['v1']}",
           f"2026-11-24 10:00:00 operador pipeline/revisar-pr.py {h['v2']}",
           f"2026-11-24 10:00:01 operador pipeline/otra-cosa.py {h['v1']}",
           f"2026-11-25 10:00:00 operador pipeline/revisar-pr.py {h['v3']}",
           f"2026-11-26 10:00:00 1126-x pipeline/revisar-pr.py {h['v4']}",
           f"2026-11-26 11:00:00 operador pipeline/revisar-pr.py {'f' * 40}"]
    v, _ = semanas(ev)
    c = ev.cambios_prompt(log, idx, v)
    assert [(x["cambiaron"], x["quien"]) for x in c] == [(["CHECKLIST"], "operador"), (["MODELOS"], "1126-x"), (None, "operador")]
    e = ev.efecto(datos, c[0])        # 24-nov 10:00: antes el «cambios» de las 10:05 no entra; después, los tres
    assert e["antes"].startswith("— con") and e["despues"] == "67 % con «cambios» o «bloqueo» (3 veredictos)"
    assert ev.constantes("def (:", ("X",)) is None


def test_verificacion_estructurada_de_qa_y_correccion_hacia_adelante(ev, datos):
    v, _ = semanas(ev)
    e = encargo("1126-100000-en-producci-n-accounts-101-102", "En producción (accounts): #101, #102", "2026-11-26T10:00:00Z",
                "2026-11-26T10:20:00Z", clave="verificacion-prod-accounts-b1",
                entrega={"texto": "⚠️ No funciona en producción: #101 …", "evidencia_prod": [{"pr": URL(102)}],
                         "qa_prod": [{"pr": URL(101), "resultado": "falla", "rompe_prod": True},
                                     {"pr": URL(102), "resultado": "ok"}]})
    p = encargo("1126-100000-qa-prueba", "En producción (QA): #50", "2026-11-26T10:00:00Z", "2026-11-26T10:20:00Z",
                clave="qa-prueba-x", entrega={"texto": "quedó bien"})
    for x in (e, p):
        x["tipo"] = ev.tipo_encargo(x)
        x["prs"] = ev.prs_de_encargo(x, x["entrega"])
    datos["encargos"] += [e, p]
    datos["qa_postdeploy"] = [
        {"ts": T("2026-11-26T10:25:00Z"), "evento": "resultado", "pr": 102, "resultado": "no_verificable",
         "verificacion": e["id"], "rompe_prod": False, "evidencia": []},
        {"ts": T("2026-11-26T10:25:00Z"), "evento": "resultado", "pr": 105, "resultado": "ok", "prueba": True},
    ]
    datos["prs"][111] = pr(111, "jerry-funnelchat", "hermes/accounts-fix", "2026-11-26T11:00:00Z", "2026-11-26T11:20:00Z",
                           app="accounts", body="Corrige hacia adelante #101: el plan no se guardaba.")
    vs = {(x["encargo"], x["pr"]): x for x in ev.verificaciones(datos)}
    assert vs[(e["id"], 101)]["resultado"] == "falla" and vs[(e["id"], 101)]["rompe_prod"]
    assert vs[(e["id"], 102)]["resultado"] == "no_verificable" and vs[(e["id"], 102)]["fuente"] == "qa-postdeploy"
    assert vs[(e["id"], 102)]["con_video"] and not any(k[0] == p["id"] for k in vs)
    A = ev.calcular(datos, v)["aciertos"]
    assert A["verificaciones"] == {"falla": 2, "no_verificable": 1} and A["verificaciones_rompen"] == [101]
    f = ev.cambios_fallidos(datos, ev.mapa_prod(datos))
    por = {(x["pr"], x["por"]) for x in f}
    assert (101, "corrección hacia adelante") in por and (101, "verificación: rompe producción") in por
    assert ev.tipo_encargo({"titulo": "Arreglo en producción de #101", "clave": "fix-prod-101"}) == "corrección en producción"
