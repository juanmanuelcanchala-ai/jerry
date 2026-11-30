"""27-nov (Juan: «se está demorando 51 minutos en salir, requiero bajarlo a 20 min máximo»; «apenas se despliega, que dé el
aviso de que ya salió a prod y luego mandarle el video»; el revisor frena y el PR vuelve solo a Jerry): el camino rápido de
pasada-prs.py. La puerta y el revisor corren mientras corre el CI; con todo en verde el servicio mergea y dispara el deploy;
con el deploy en verde corre prod-mono (el ✅) y lanza la verificación con video, que ya no frena a nadie.
    ~/pipeline/pruebas/correr.sh [<pasada-prs.py>] -- -q test_camino_rapido.py
Sin red: GitHub, git, gatekeeper, el revisor, los merges, los deploys y los encargos son dobles.
"""
import importlib.util
import json
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).parent
PY = AQUI / "pasada-prs.py"
JUAN = "573000000101@s.whatsapp.net"


def _checks(estado="verde"):
    if estado == "pendiente":
        return [{"__typename": "CheckRun", "name": "tests", "status": "IN_PROGRESS", "conclusion": None, "workflowName": "ci"}]
    concl = {"verde": "SUCCESS", "rojo": "FAILURE"}[estado]
    return [{"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": concl, "workflowName": "ci"}]


def _pr(n, app="conversations", ci="verde", oid=None, mergeable="MERGEABLE", body="", rama=None, labels=()):
    return {"number": n, "title": f"Arreglo {n}", "headRefName": rama or f"hermes/{app}-{n}", "headRefOid": oid or f"{n:040x}",
            "author": {"login": "jerry-funnelchat"}, "isDraft": False, "mergeable": mergeable, "body": body,
            "labels": [{"name": f"app:{app}"}, *({"name": x} for x in labels)], "statusCheckRollup": _checks(ci)}


@pytest.fixture
def cr(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("pasada_prs_rapido", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    home = tmp_path / "home"
    st = home / "pipeline" / "state"
    st.mkdir(parents=True)
    (home / "encargos").mkdir()
    (home / "entrada" / "instabox").mkdir(parents=True)
    for k, v in {"HOME": home, "PIPE": home / "pipeline", "STATE": st, "REG": st / "pasada-prs.json", "BASE": home / "encargos",
                 "ENTRADA_FLOTA": home / "entrada" / "instabox", "VER": st / "veredictos"}.items():
        monkeypatch.setattr(m, k, v)
    m.PRS, m.ARCHIVOS, m.NIVEL, m.ISSUES = [], {}, {}, {}
    m.REVISORES, m.VIVOS_PID, m.MERGES, m.MERGE_RC, m.DISPAROS = [], set(), [], {}, []
    m.ENCARGOS, m.A_JUAN, m.ETIQUETAS, m.PROD_MONO, m.LANZADAS = [], [], [], [], []
    m.RUNS, m.EN_CURSO, m.PROD_OK = {}, {}, set()

    def gh_json(*a, timeout=90):
        if a[:2] == ("pr", "list"):
            return m.PRS
        if a[:2] == ("pr", "view") and "closingIssuesReferences" in a:
            return {"closingIssuesReferences": [{"number": i} for i in m.ISSUES.get(int(a[2]), {})]}
        if a[:2] == ("issue", "view"):
            n = int(a[2])
            return {"body": next(b for issues in m.ISSUES.values() for i, b in issues.items() if i == n)}
        if a[:2] == ("pr", "view") and "mergeCommit,mergedAt,state" in a:
            return {"mergeCommit": {"oid": f"m{int(a[2]):039x}"}, "state": "MERGED"}
        if a[:2] == ("run", "list"):
            wf = a[a.index("--workflow") + 1]
            if "--branch" in a:
                return [{"conclusion": "success"}]
            return list(m.RUNS.get(wf, []))
        raise AssertionError(f"gh inesperado: {a}")

    def archivos_pr(n):
        if n in m.ARCHIVOS:
            return m.ARCHIVOS[n]
        pr = next(p for p in m.PRS if p["number"] == n)
        app = pr["labels"][0]["name"][4:]
        return [{"conversations": "apps/conversations/back/app/X.php", "accounts": "apps/accounts/back/app/X.php",
                 "nova": "apps/nova/nova/backend/app/x.py", "stats": "apps/stats/src/x.ts",
                 "super-agents": "apps/super-agents/back/python/x.py", "pay": "apps/pay/src/app/checkout/page.tsx",
                 "ads": "apps/ads/src/app/api/meta/route.ts"}[app]]

    def lanzar_revisor(n):
        m.REVISORES.append(n)
        pid = 10000 + len(m.REVISORES)
        m.VIVOS_PID.add(pid)
        return pid

    def mergear(n):
        m.MERGES.append(n)
        return m.MERGE_RC.get(n, (0, f"mergeado #{n}"))

    def nuevo_encargo(titulo, texto, clave, extra):
        eid = f"1127-{len(m.ENCARGOS):06d}-x"
        m.ENCARGOS.append({"titulo": titulo, "texto": texto, "clave": clave, "extra": extra, "id": eid})
        estado(m, eid, "en_cola")
        return eid

    def lanzar(sel, para_juan):
        m.LANZADAS.append((sel[0]["app"], [p["n"] for p in sel]))
        return None

    monkeypatch.setattr(m, "gh_json", gh_json)
    monkeypatch.setattr(m, "gh", lambda *a, **k: "f" * 40)
    monkeypatch.setattr(m, "archivos_pr", archivos_pr)
    monkeypatch.setattr(m, "nivel_riesgo", lambda n, oid: {"nivel": m.NIVEL.get(n, "bajo"), "reglas": ["regla x"]})
    monkeypatch.setattr(m, "prompt_nova", lambda n, oid: {"motivo": None, "espera": False, "ok": False, "medida": None})
    monkeypatch.setattr(m, "lanzar_revisor", lanzar_revisor)
    monkeypatch.setattr(m, "_vivo", lambda pid: pid in m.VIVOS_PID)
    monkeypatch.setattr(m, "mergear", mergear)
    monkeypatch.setattr(m, "disparar", lambda app, wf, comps: m.DISPAROS.append((app, wf, list(comps))))
    monkeypatch.setattr(m, "deploy_en_curso", lambda wf: m.EN_CURSO.get(wf, []))
    monkeypatch.setattr(m, "es_produccion", lambda app, run_id: run_id in m.PROD_OK)
    monkeypatch.setattr(m, "incluye", lambda sha, run_sha: bool(sha) and run_sha == sha)
    monkeypatch.setattr(m, "correr_prod_mono", lambda: m.PROD_MONO.append(time.time()))
    monkeypatch.setattr(m, "avisar_juan_fondo", lambda t: m.A_JUAN.append(t))
    monkeypatch.setattr(m, "etiquetar_espera_juan", lambda n: m.ETIQUETAS.append(n))
    monkeypatch.setattr(m, "nuevo_encargo", nuevo_encargo)
    monkeypatch.setattr(m, "lanzar", lanzar)
    monkeypatch.setattr(m, "juan_jid", lambda: JUAN)
    return m


def estado(m, eid, est):
    d = m.BASE / eid
    d.mkdir(exist_ok=True)
    (d / "estado.json").write_text(json.dumps({"id": eid, "estado": est}))


def veredicto(m, n, oid=None, v="aprobado", **extra):
    m.VER.mkdir(parents=True, exist_ok=True)
    oid = oid or f"{n:040x}"
    (m.VER / f"pr-{n}-{oid[:12]}.json").write_text(json.dumps({"veredicto": v, "resumen": "r", "modelo": "gpt-5.6-sol",
                                                               "hallazgos": extra.pop("hallazgos", []), **extra}))
    m.VIVOS_PID.clear()   # el revisor terminó


def rap(m):
    return json.loads(m.REG.read_text()).get("rapido") or {}


def fase(m, n):
    return (rap(m).get("prs") or {}).get(str(n), {}).get("fase")


def run(m, wf, rid, sha, status="completed", concl="success", event="workflow_dispatch", hace_s=0):
    m.RUNS.setdefault(wf, []).insert(0, {"databaseId": rid, "status": status, "conclusion": concl, "headSha": sha,
                                         "event": event, "url": f"https://run/{rid}",
                                         "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hace_s))})


# ---------------------------------------------------------------- de punta a punta

def test_de_punta_a_punta_sale_solo_con_el_aviso_apenas_despliega(cr):
    cr.PRS = [_pr(10, ci="pendiente")]
    assert cr.una_vuelta() == 0
    assert cr.REVISORES == [10] and fase(cr, 10) == "esperando_ci"   # el revisor arranca con el CI todavía corriendo
    assert rap(cr)["prs"]["10"]["puerta"]["comp"] == ["backend"]
    veredicto(cr, 10)
    cr.una_vuelta()
    assert cr.MERGES == [] and cr.REVISORES == [10]                  # CI pendiente: ni merge ni otro revisor
    cr.PRS = [_pr(10, ci="verde")]
    cr.una_vuelta()
    assert cr.MERGES == [10]
    assert cr.DISPAROS == [("conversations", "conversations-deploy.yml", ["backend"])]
    dep = rap(cr)["apps"]["conversations"]["deploy"]
    assert dep["prs"][0]["n"] == 10 and dep["sha"] == f"m{10:039x}"
    cr.PRS = []
    run(cr, "conversations-deploy.yml", 77, dep["sha"], status="in_progress", concl=None)
    cr.una_vuelta()
    assert not cr.PROD_MONO and rap(cr)["apps"]["conversations"]["deploy"]["run"] == 77
    cr.RUNS["conversations-deploy.yml"][0].update(status="completed", conclusion="success")
    cr.PROD_OK.add(77)
    cr.una_vuelta()
    assert len(cr.PROD_MONO) == 1                                    # el ✅ sale ya, sin esperar el timer de prod-mono
    (ver,) = cr.ENCARGOS
    assert ver["clave"].startswith("verificacion-prod-conversations-") and "--de-juan" in ver["extra"]
    assert f"wa:{JUAN}" in ver["extra"] and "NO lo mandes" in ver["texto"] and "evidencia_prod" in ver["texto"]
    a = rap(cr)["apps"]["conversations"]
    assert "deploy" not in a and a["ultimo"]["prs"] == [10] and a["ultimo"]["verificacion"] == ver["id"]
    assert cr.LANZADAS == []                                         # nada por la pasada con agente


def test_varios_prs_de_una_app_salen_juntos_en_un_deploy(cr):
    cr.PRS = [_pr(10), _pr(11)]
    cr.ARCHIVOS = {10: ["apps/conversations/back/a.php"], 11: ["apps/conversations/front/chat/src/b.tsx"]}
    cr.una_vuelta()
    veredicto(cr, 10)
    veredicto(cr, 11)
    cr.una_vuelta()
    assert cr.MERGES == [10, 11]
    assert cr.DISPAROS == [("conversations", "conversations-deploy.yml", ["backend", "chat"])]


def test_apps_distintas_salen_en_paralelo(cr):
    cr.PRS = [_pr(10), _pr(20, app="accounts")]
    cr.una_vuelta()
    veredicto(cr, 10)
    veredicto(cr, 20)
    cr.una_vuelta()
    assert sorted(a for a, *_ in cr.DISPAROS) == ["accounts", "conversations"]


def test_con_un_deploy_de_la_app_en_curso_espera_y_sale_en_el_siguiente(cr):
    cr.EN_CURSO["conversations-deploy.yml"] = [555]   # de una persona o de otra pasada
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    assert cr.MERGES == [] and fase(cr, 10) == "listo"
    cr.EN_CURSO.clear()
    cr.una_vuelta()
    assert cr.MERGES == [10]


def test_mientras_su_deploy_corre_la_app_no_mergea_otro(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    cr.PRS = [_pr(11)]
    cr.una_vuelta()
    veredicto(cr, 11)
    cr.una_vuelta()
    assert cr.MERGES == [10]                                         # el #11 espera el deploy del #10
    sha = rap(cr)["apps"]["conversations"]["deploy"]["sha"]
    run(cr, "conversations-deploy.yml", 1, sha)
    cr.PROD_OK.add(1)
    cr.una_vuelta()
    assert cr.MERGES == [10, 11]


# ---------------------------------------------------------------- deploys

def test_nova_no_se_dispara_y_toma_la_corrida_del_push(cr):
    cr.PRS = [_pr(30, app="nova")]
    cr.una_vuelta()
    veredicto(cr, 30)
    cr.una_vuelta()
    assert cr.MERGES == [30] and cr.DISPAROS == []
    sha = rap(cr)["apps"]["nova"]["deploy"]["sha"]
    run(cr, "nova-build-image.yml", 9, sha, event="push")
    cr.PROD_OK.add(9)
    cr.una_vuelta()
    assert len(cr.PROD_MONO) == 1 and cr.ENCARGOS[0]["clave"].startswith("verificacion-prod-nova-")


def test_pay_sale_con_el_push_de_su_deploy_como_nova(cr):
    cr.PRS = [_pr(31, app="pay")]
    cr.una_vuelta()
    veredicto(cr, 31)
    cr.una_vuelta()
    assert cr.MERGES == [31] and cr.DISPAROS == []                    # pay-deploy.yml corre solo con el push
    sha = rap(cr)["apps"]["pay"]["deploy"]["sha"]
    run(cr, "pay-deploy.yml", 11, sha, event="push")
    cr.PROD_OK.add(11)
    cr.una_vuelta()
    assert len(cr.PROD_MONO) == 1 and cr.ENCARGOS[0]["clave"].startswith("verificacion-prod-pay-")


def test_ads_sale_solo_como_las_demas(cr):
    # 27-nov (Juan: «quita eso del agents.md, ya no es necesario»): ads ya no pide el sí del responsable (#1495)
    cr.PRS = [_pr(32, app="ads")]
    cr.una_vuelta()
    assert cr.A_JUAN == [] and cr.REVISORES == [32] and cr.LANZADAS == []
    veredicto(cr, 32)
    cr.una_vuelta()
    assert cr.MERGES == [32] and cr.DISPAROS == []
    sha = rap(cr)["apps"]["ads"]["deploy"]["sha"]
    run(cr, "ads-deploy.yml", 12, sha, event="push")
    cr.PROD_OK.add(12)
    cr.una_vuelta()
    assert len(cr.PROD_MONO) == 1


def test_es_produccion_de_pay_y_ads_mira_su_job_de_deploy(cr, monkeypatch):
    sp = importlib.util.spec_from_file_location("pasada_prs_jobs", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    jobs = {"pay": ["Tipos, lint y tests", "Vercel (production)", "marcar / marcar"],
            "ads": ["Tipos, lint y tests", "EC2 (production)", "marcar / marcar"]}
    for app, nombres in jobs.items():
        monkeypatch.setattr(m, "gh_json", lambda *a, ns=nombres, **k: {"jobs": [{"name": x, "conclusion": "success"} for x in ns]})
        assert m.es_produccion(app, 1)
        monkeypatch.setattr(m, "gh_json", lambda *a, ns=nombres, **k: {"jobs": [{"name": x, "conclusion": "skipped"} for x in ns]})
        assert not m.es_produccion(app, 1)


def test_deploy_en_rojo_frena_la_app_avisa_a_juan_y_se_destraba_con_uno_en_verde(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    sha = rap(cr)["apps"]["conversations"]["deploy"]["sha"]
    run(cr, "conversations-deploy.yml", 5, sha, concl="failure")
    cr.una_vuelta()
    roto = rap(cr)["apps"]["conversations"]["roto"]
    assert "failure" in roto["motivo"] and len(cr.A_JUAN) == 1 and cr.A_JUAN[0].startswith("Me bloquea:")
    assert not cr.PROD_MONO and not cr.ENCARGOS
    cr.PRS = [_pr(11)]
    cr.una_vuelta()
    veredicto(cr, 11)
    cr.una_vuelta()
    assert cr.MERGES == [10]                                         # la app está frenada
    r = json.loads(cr.REG.read_text())
    r["rapido"]["apps"]["conversations"]["roto"]["at"] -= 600
    r["rapido"]["apps"]["conversations"]["roto"]["mirado"] = 0
    cr.REG.write_text(json.dumps(r))
    run(cr, "conversations-deploy.yml", 6, "otro", concl="success")   # alguien lo arregló y desplegó
    cr.PROD_OK.add(6)
    cr.una_vuelta()
    cr.una_vuelta()
    assert cr.MERGES == [10, 11]


def test_si_la_corrida_no_aparece_se_dispara_una_vez_mas(cr, monkeypatch):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    assert len(cr.DISPAROS) == 1
    r = json.loads(cr.REG.read_text())
    r["rapido"]["apps"]["conversations"]["deploy"]["desde"] -= cr.DEPLOY_ARRANQUE_S + 5
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    cr.una_vuelta()
    assert len(cr.DISPAROS) == 2


def test_componentes_de_cada_deploy(cr):
    c = cr.componentes
    assert c("accounts", ["apps/accounts/front/dashboard/src/a.tsx"]) == ("accounts-deploy.yml",
                                                                          ["deploy_dashboard", "deploy_devices"])
    assert c("super-agents", ["apps/super-agents/back/go/x.go", "apps/super-agents/front/panel/a.tsx"]) == \
        ("super-agents-deploy.yml", ["meta_api", "panel"])
    assert c("backoffice", ["apps/backoffice/src/a.tsx"]) == ("backoffice-deploy.yml", [])
    assert c("conversations", ["apps/conversations/docker/x.yml"]) is None          # sin deploy conocido
    assert c("nova", ["apps/nova/docs/x.md"]) is None                               # solo docs: nada que desplegar
    assert c("stats", ["apps/stats/src/x.ts"]) is None
    assert c("pay", ["apps/pay/src/app/checkout/page.tsx"]) == ("pay-deploy.yml", [])   # 27-nov: pay y ads, al monorepo
    assert c("ads", ["apps/ads/src/app/api/x/route.ts"]) == ("ads-deploy.yml", [])
    assert c("pay", ["apps/pay/README.md"]) is None


def test_una_app_sin_deploy_conocido_va_por_la_pasada_con_agente(cr):
    cr.PRS = [_pr(40, app="stats")]
    cr.una_vuelta()
    assert cr.LANZADAS == [("stats", [40])] and cr.REVISORES == [] and fase(cr, 40) == "lento"


# ---------------------------------------------------------------- el revisor

def test_el_revisor_que_no_pudo_se_reintenta_a_los_10_min_y_no_en_cada_vuelta(cr):
    cr.PRS = [_pr(10, ci="pendiente")]
    cr.una_vuelta()
    cr.VIVOS_PID.clear()                                              # terminó sin veredicto (sin cupo de Kiro)
    cr.una_vuelta()
    cr.una_vuelta()
    assert cr.REVISORES == [10]
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["10"]["rev"]["fin"] -= cr.REVISOR_REINTENTO_S
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    assert cr.REVISORES == [10, 10]


def test_tope_de_revisores_a_la_vez(cr):
    cr.PRS = [_pr(n, ci="pendiente") for n in range(10, 10 + cr.REVISORES_MAX + 2)]
    cr.una_vuelta()
    assert len(cr.REVISORES) == cr.REVISORES_MAX


def test_a_la_hora_sin_veredicto_juan_se_entera_una_vez(cr):
    cr.PRS = [_pr(10, ci="pendiente")]
    cr.una_vuelta()
    cr.VIVOS_PID.clear()
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["10"]["rev"]["at"] -= cr.REVISOR_AVISO_S + 1
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    cr.una_vuelta()
    assert len(cr.A_JUAN) == 1 and "no pudo revisarlo en 1 h" in cr.A_JUAN[0]


def test_cambios_del_revisor_vuelven_solos_a_jerry(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10, v="cambios", hallazgos=[{"gravedad": "alta", "archivo": "a.php", "que": "falta el where del workspace",
                                               "arreglo": "filtrar por workspace_id"}])
    cr.una_vuelta()
    assert cr.MERGES == [] and fase(cr, 10) == "corrigiendo"
    (c,) = cr.ENCARGOS
    assert c["clave"] == f"correccion-pr-10-{10:040x}"[:len('correccion-pr-10-') + 12]
    assert {"--de-juan", "--prioridad", "--sin-entrega"} <= set(c["extra"]) and "--para" not in c["extra"]
    assert "falta el where del workspace" in c["texto"] and "hermes/conversations-10" in c["texto"]
    assert "no mergees" in c["texto"] and "Ronda 1 de 2" in c["texto"]
    cr.una_vuelta()
    assert len(cr.ENCARGOS) == 1                                      # mientras corre, nada más


def test_la_correccion_que_termina_sin_push_queda_para_juan(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10, v="cambios")
    cr.una_vuelta()
    estado(cr, cr.ENCARGOS[0]["id"], "terminado")
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and cr.ETIQUETAS == [10]
    assert len(cr.A_JUAN) == 1 and cr.A_JUAN[0].startswith("Me bloquea") and "#10" in cr.A_JUAN[0]
    cr.una_vuelta()
    assert len(cr.A_JUAN) == 1                                        # una sola vez por head


def test_el_head_nuevo_de_la_correccion_se_vuelve_a_revisar_y_las_rondas_tienen_tope(cr):
    oids = iter(["a" * 40, "b" * 40, "c" * 40])
    oid = next(oids)
    cr.PRS = [_pr(10, oid=oid)]
    for ronda in (1, 2):
        cr.una_vuelta()
        veredicto(cr, 10, oid=oid, v="cambios")
        cr.una_vuelta()
        assert len(cr.ENCARGOS) == ronda and fase(cr, 10) == "corrigiendo"
        oid = next(oids)                                              # la corrección empujó
        cr.PRS = [_pr(10, oid=oid)]
    cr.una_vuelta()
    assert cr.REVISORES == [10, 10, 10]
    veredicto(cr, 10, oid=oid, v="cambios")
    cr.una_vuelta()
    assert len(cr.ENCARGOS) == 2 and fase(cr, 10) == "para_juan"
    assert "2 correcciones automáticas" in cr.A_JUAN[0]


def test_ci_rojo_espera_al_revisor_para_corregir_todo_en_una_ronda(cr):
    cr.PRS = [_pr(10, ci="rojo")]
    cr.una_vuelta()
    assert cr.ENCARGOS == []                                          # el revisor sigue corriendo
    veredicto(cr, 10, v="cambios", hallazgos=[{"gravedad": "media", "archivo": "b.php", "que": "sin prueba", "arreglo": "x"}])
    cr.una_vuelta()
    (c,) = cr.ENCARGOS
    assert "Checks en rojo: tests" in c["texto"] and "sin prueba" in c["texto"]


def test_conflicto_con_main_vuelve_a_jerry_con_lo_del_revisor(cr):
    cr.PRS = [_pr(10, mergeable="CONFLICTING")]
    cr.una_vuelta()
    assert cr.ENCARGOS == [] and fase(cr, 10) == "esperando_revisor"   # una sola ronda para todo
    veredicto(cr, 10, v="cambios", hallazgos=[{"gravedad": "alta", "archivo": "c.php", "que": "sin validar", "arreglo": "x"}])
    cr.una_vuelta()
    (c,) = cr.ENCARGOS
    assert "sin validar" in c["texto"]
    assert "conflictos con main" in c["titulo"] + c["texto"] and "git merge origin/main" in c["texto"]


def test_las_correcciones_a_la_vez_tienen_tope(cr):
    cr.PRS = [_pr(n, mergeable="CONFLICTING") for n in range(10, 10 + cr.CORRECCIONES_MAX + 2)]
    for p in cr.PRS:
        veredicto(cr, p["number"])
    cr.una_vuelta()
    assert len(cr.ENCARGOS) == cr.CORRECCIONES_MAX
    assert fase(cr, 10 + cr.CORRECCIONES_MAX) == "espera_correccion"


def test_la_correccion_que_mas_lleva_esperando_va_primero(cr, monkeypatch):
    # 27-nov: #1447 esperó 28 min detrás de PRs con número más bajo que pidieron corrección después
    monkeypatch.setattr(cr, "CORRECCIONES_MAX", 1)
    monkeypatch.setattr(cr, "CORRECCIONES_SIEMPRE", 1)
    cr.PRS = [_pr(5, mergeable="CONFLICTING"), _pr(20, mergeable="CONFLICTING"), _pr(10, ci="pendiente")]
    for n in (5, 20, 10):
        veredicto(cr, n)
    cr.una_vuelta()
    assert [c["clave"][:17] for c in cr.ENCARGOS] == ["correccion-pr-5-0"] and fase(cr, 20) == "espera_correccion"
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["20"]["pide_corr_at"] -= 100                     # #20 pide corrección antes que #10
    cr.REG.write_text(json.dumps(r))
    cr.PRS = [_pr(5, mergeable="CONFLICTING"), _pr(20, mergeable="CONFLICTING"), _pr(10, mergeable="CONFLICTING")]
    cr.una_vuelta()
    assert len(cr.ENCARGOS) == 1 and fase(cr, 10) == "espera_correccion"
    estado(cr, cr.ENCARGOS[0]["id"], "terminado")                     # la de #5 terminó y #5 se mergeó por otro lado
    cr.PRS = cr.PRS[1:]
    cr.una_vuelta()
    assert cr.ENCARGOS[1]["clave"].startswith("correccion-pr-20-") and fase(cr, 10) == "espera_correccion"


def test_la_tercera_correccion_no_se_come_los_lugares_de_los_pedidos(cr):
    for i in range(2):                                                # dos pedidos del equipo corriendo
        estado(cr, f"1127-pedido-{i}", "corriendo")
    cr.PRS = [_pr(n, mergeable="CONFLICTING") for n in range(10, 14)]
    for p in cr.PRS:
        veredicto(cr, p["number"])
    cr.una_vuelta()
    assert len(cr.ENCARGOS) == cr.CORRECCIONES_SIEMPRE == 2 and fase(cr, 12) == "espera_correccion"
    for i in range(2):
        estado(cr, f"1127-pedido-{i}", "terminado")
    cr.una_vuelta()
    assert len(cr.ENCARGOS) == cr.CORRECCIONES_MAX == 4                # libres los lugares: las 4 a la vez


def test_mergear_pr_sh_que_frena_queda_para_juan(cr):
    cr.MERGE_RC[10] = (3, "NO mergeo #10: toca migraciones")
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and cr.DISPAROS == [] and "migraciones" in cr.A_JUAN[0]


# ---------------------------------------------------------------- lo que queda para Juan

def test_migracion_queda_para_juan_sin_revisor(cr):
    cr.ARCHIVOS[10] = ["apps/conversations/back/database/migrations/2026_x.php"]
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and cr.REVISORES == [] and cr.ETIQUETAS == [10] and len(cr.A_JUAN) == 1
    assert "trae migraciones" in cr.A_JUAN[0]


def test_lo_que_la_pasada_ya_le_dijo_a_juan_no_se_repite(cr):
    cr.ARCHIVOS[10] = ["apps/conversations/back/database/migrations/2026_x.php"]
    cr.REG.write_text(json.dumps({"vistos": {"10": {"oid": f"{10:040x}", "res": "filtro", "det": "trae migraciones"}}}))
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and cr.A_JUAN == []


def test_nivel_critico_queda_para_juan_y_su_ok_lo_destraba(cr):
    cr.NIVEL[10] = "critico"
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and "nivel crítico" in cr.A_JUAN[0] and cr.REVISORES == []
    (cr.STATE / "ok-juan-prs.json").write_text(json.dumps({"prs": {"https://github.com/Funnelchat20/Funnelchat/pull/10": {
        "por": "Juan", "at": "2026-11-27"}}}))
    cr.una_vuelta()
    assert cr.REVISORES == [10]
    veredicto(cr, 10)
    cr.una_vuelta()
    assert cr.MERGES == [10]


def test_la_issue_que_pide_aprobacion_queda_para_juan(cr):
    cr.ISSUES[10] = {1436: "No cambia ningún contrato. No se despliega sin la aprobación de Alejandro y de Juan Manuel."}
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and "piden aprobación" in cr.A_JUAN[0] and "Alejandro" in cr.A_JUAN[0]


def test_el_revisor_que_dice_que_pide_aprobacion(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10, requiere_aprobacion="la issue pide el ok de Horacio")
    cr.una_vuelta()
    assert cr.MERGES == [] and fase(cr, 10) == "para_juan" and "Horacio" in cr.A_JUAN[0]


def test_aprobacion_re():
    sp = importlib.util.spec_from_file_location("pasada_prs_re", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    si = ["No se despliega sin la aprobación de Alejandro y de Juan Manuel.",
          "**Not to be merged or deployed without the written OK of Alejandro and Juan Manuel**",
          "Requiere aprobación de Horacio antes de salir", "do not merge yet", "no mergear hasta que Ana confirme",
          "No subir a producción sin el ok de Horacio"]
    no = ["Los usuarios entraban al panel sin autorización y veían datos de otro workspace.",
          "El dropdown no se despliega en Safari", "el endpoint respondía sin autorización correcta",
          "En producción los usuarios entraban sin autorización al panel", "sube el archivo sin la aprobación previa del cliente"]
    assert all(m.APROBACION_RE.search(t) for t in si)
    assert not any(m.APROBACION_RE.search(t) for t in no)


def test_marcas_fuertes_y_drafts_no_salen(cr):
    cr.PRS = [_pr(10, labels=("no-automerge",)), {**_pr(11), "isDraft": True}]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    assert cr.MERGES == [] and cr.REVISORES == [] and cr.A_JUAN == []


def test_la_flota_sin_aprobacion_espera(cr):
    (cr.ENTRADA_FLOTA / "pr-1127-x-pr10").mkdir()
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    assert fase(cr, 10) == "flota" and cr.REVISORES == []


def test_un_pr_que_tiene_una_pasada_con_agente_viva_no_se_toca(cr):
    estado(cr, "1127-pasada", "corriendo")
    cr.REG.write_text(json.dumps({"vistos": {"10": {"oid": f"{10:040x}", "res": "encargo", "encargo": "1127-pasada"}}}))
    cr.PRS = [_pr(10, mergeable="CONFLICTING")]
    cr.una_vuelta()
    assert cr.ENCARGOS == [] and cr.REVISORES == []


# ---------------------------------------------------------------- interruptores y fallas

def test_con_merge_rapido_off_todo_va_por_la_pasada_con_agente(cr):
    (cr.STATE / "merge-rapido-off").touch()
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    assert cr.LANZADAS == [("conversations", [10])] and cr.REVISORES == [] and "rapido" not in json.loads(cr.REG.read_text())


def test_una_vuelta_rota_no_lanza_pasadas_con_agente_y_juan_se_entera_una_vez(cr, monkeypatch):
    def roto(*a):
        raise RuntimeError("GitHub caído")
    monkeypatch.setattr(cr, "camino_rapido", roto)
    cr.PRS = [_pr(10)]
    for _ in range(cr.FALLAS_AVISO + 3):
        cr.una_vuelta()
    assert cr.LANZADAS == [] and len(cr.A_JUAN) == 1 and "falló" in cr.A_JUAN[0]


def test_en_seco_no_mergea_ni_lanza_ni_guarda(cr, monkeypatch):
    monkeypatch.setattr(cr, "SECO", True)
    cr.PRS = [_pr(10)]
    veredicto(cr, 10)
    assert cr.una_vuelta() == 0
    assert cr.MERGES == [] and cr.REVISORES == [] and cr.DISPAROS == [] and not cr.REG.exists()


def test_el_servicio_mira_cada_20_s():
    sp = importlib.util.spec_from_file_location("pasada_prs_vig", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    assert m.VIGILAR_S <= 20
