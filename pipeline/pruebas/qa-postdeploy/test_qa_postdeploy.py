"""Pruebas de qa-postdeploy.py sin red (28-nov, QA después del deploy): gh, los encargos, los avisos y git son dobles.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q test_qa_postdeploy.py
(QA_POSTDEPLOY=<ruta> y PASADA_PRS=<ruta> para probar otras copias; por defecto, las de esta carpeta o las de ~/pipeline)
"""
import importlib.util
import json
import os
import shutil
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent


def _script(var, nombre):
    return Path(os.environ.get(var) or next((x for x in (AQUI / nombre, Path.home() / "pipeline" / nombre) if x.exists()),
                                            AQUI / nombre))


SCRIPT = _script("QA_POSTDEPLOY", "qa-postdeploy.py")
PASADA = _script("PASADA_PRS", "pasada-prs.py")
JUAN = "573000000101@s.whatsapp.net"
_REAL = time.time


def _hace(s):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_REAL() - s))


def _pr(n, autor="dev-alejandro", rama=None, archivos=("apps/conversations/back/app/X.php",), body="",
        merged=None):
    return {"number": n, "title": f"Arreglo {n}", "author": {"login": autor}, "headRefName": rama or f"fix/cosa-{n}",
            "mergedAt": merged or _hace(3600), "mergeCommit": {"oid": f"m{n:039d}"}, "files": [{"path": f} for f in archivos],
            "body": body, "state": "MERGED"}


@pytest.fixture
def q(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("qa_postdeploy_prueba", str(SCRIPT))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    home = tmp_path / "home"
    st = home / "pipeline" / "state"
    st.mkdir(parents=True)
    (home / "encargos").mkdir()
    for k, v in {"HOME": home, "PIPE": home / "pipeline", "STATE": st, "BASE": home / "encargos",
                 "RO": home / "repos" / "ro" / "Funnelchat", "EST_F": st / "qa-postdeploy.json",
                 "REG_F": st / "qa-postdeploy.jsonl", "LOCK_F": st / ".qa-postdeploy.lock",
                 "PASADA_F": st / "pasada-prs.json"}.items():
        monkeypatch.setattr(m, k, v)
    m.PRS, m.TAGS, m.INCLUYE, m.ENCARGOS, m.AVISOS, m.RUNS, m.JOBS = {}, {}, set(), [], [], {}, {}

    def gh_json(*a, timeout=90):
        if a[:2] == ("pr", "list"):
            return [{"number": n, "mergedAt": p["mergedAt"]} for n, p in m.PRS.items()]
        if a[:2] == ("pr", "view"):
            return m.PRS[int(a[2])]
        if a[0] == "api" and "matching-refs" in a[1]:
            return [{"ref": f"refs/tags/deploy-production-{k}", "object": {"sha": v, "type": "commit"}} for k, v in m.TAGS.items()]
        if a[:2] == ("run", "list"):
            return m.RUNS.get(a[a.index("--workflow") + 1], [])
        if a[:2] == ("run", "view"):
            return {"jobs": m.JOBS.get(a[2], [])}
        raise AssertionError(f"gh inesperado: {a}")

    def nuevo_encargo(titulo, texto, clave, extra):
        eid = f"1128-{len(m.ENCARGOS):06d}-x"
        m.ENCARGOS.append({"titulo": titulo, "texto": texto, "clave": clave, "extra": extra, "id": eid})
        _estado(m, eid, titulo=titulo, clave=clave, estado="en_cola")
        return eid

    monkeypatch.setattr(m, "gh_json", gh_json)
    monkeypatch.setattr(m, "incluye", lambda est, merge, sha: (merge, sha) in m.INCLUYE or merge == sha)
    monkeypatch.setattr(m, "nuevo_encargo", nuevo_encargo)
    monkeypatch.setattr(m, "avisar_juan", lambda t: m.AVISOS.append(t))
    monkeypatch.setattr(m, "juan_jid", lambda: JUAN)
    return m


def _estado(m, eid, **st):
    d = m.BASE / eid
    d.mkdir(exist_ok=True)
    viejo = json.loads((d / "estado.json").read_text()) if (d / "estado.json").exists() else {}
    (d / "estado.json").write_text(json.dumps({"id": eid, "creado_at": int(time.time()), **viejo, **st}))
    return d


def _entrega(m, eid, items, **st):
    d = _estado(m, eid, **st)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "x", "qa_prod": items}))
    return d


def _est(m):
    return json.loads(m.EST_F.read_text())


def _vuelta(m, mas_s=0, monkeypatch=None):
    if mas_s:   # segundos después de ahora (no se acumulan entre llamadas)
        monkeypatch.setattr(m.time, "time", lambda: _REAL() + mas_s)
    return m.pasada()


def _desplegar(m, n, tag="conversations-backend", sha=None):
    sha = sha or f"d{n:039d}"
    m.TAGS[tag] = sha
    m.INCLUYE.add((f"m{n:039d}", sha))
    return sha


def _arrancar(m, monkeypatch):
    """Primera vuelta (fija «desde») con «desde» en el pasado, para que entren los PRs de las pruebas."""
    m.pasada()
    est = _est(m)
    est["desde"] = _hace(6 * 3600)
    est["resultados_desde"] = 0
    m.EST_F.write_text(json.dumps(est))


# ------------------------------------------------------------------ partes y producción

def test_partes_de_por_carpeta(q):
    p = q.partes_de(["apps/conversations/back/app/X.php", "apps/conversations/front/chat/src/a.tsx",
                     "apps/super-agents/back/go/main.go", "apps/conversations/back/tests/XTest.php",
                     "packages/frontend-library/src/b.tsx", "docs/x.md", ".github/workflows/a.yml", "apps/nova/nova/x.py"])
    assert p == {"conversations": ["backend", "front:chat"], "super-agents": ["meta-api"], "*": ["front"], "nova": ["*"]}
    assert q.partes_de(["apps/accounts/AGENTS.md", "apps/accounts/back/tests/Feature/X.php", "README.md"]) == {}


def test_candidatos_tag(q):
    tags = {"conversations": {"backend": "a", "chat": "b", "conversations": "c"}, "communities": {"backend": "d",
            "frontend": "e", "workers": "f"}, "whalinks": {"app": "g"}}
    assert q.candidatos_tag("conversations", "front:chat", tags) == [("conversations-chat", "b")]
    assert q.candidatos_tag("communities", "front:src", tags) == [("communities-frontend", "e")]
    assert q.candidatos_tag("whalinks", "*", tags) == [("whalinks-app", "g")]
    assert q.candidatos_tag("nova", "*", tags) is None                       # sin tags: por las corridas
    assert ("communities-workers", "f") not in q.candidatos_tag("*", "front", tags)


def test_pr_de_otra_persona_se_verifica_cuando_llega_a_produccion(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1540] = _pr(1540)
    q.pasada()
    assert _est(q)["prs"]["1540"]["fase"] == "espera_deploy" and not q.ENCARGOS
    _desplegar(q, 1540)
    q.pasada()
    e = _est(q)["prs"]["1540"]
    assert e["fase"] == "en_prod" and list(e["en_prod"]) == ["conversations-backend"] and not q.ENCARGOS
    _vuelta(q, q.GRACIA_S + 5, monkeypatch)                                 # pasada la gracia del camino rápido
    [enc] = q.ENCARGOS
    assert enc["clave"].startswith("verificacion-prod-conversations-") and enc["titulo"] == "En producción (conversations): #1540"
    assert "--de-juan" in enc["extra"] and f"wa:{JUAN}" in enc["extra"] and "--prioridad" not in enc["extra"]
    t = enc["texto"]
    assert "#1540" in t and "dev-alejandro (otra persona)" in t and "api(" in t and "qa_prod" in t
    assert "evidencia_prod" in t and "NO lo mandes" in t and "no_verificable" in t and "conversations-api.funnelchat.app" in t
    assert _est(q)["prs"]["1540"]["fase"] == "lanzado"
    _vuelta(q, q.GRACIA_S + 60, monkeypatch)
    assert len(q.ENCARGOS) == 1                                              # una sola vez


def test_dos_prs_del_mismo_deploy_van_en_una_verificacion(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1540] = _pr(1540)
    q.PRS[1541] = _pr(1541, autor="jerry-funnelchat", rama="hermes/conversations-1292")
    sha = _desplegar(q, 1540)
    q.INCLUYE.add((f"m{1541:039d}", sha))
    q.pasada()
    _vuelta(q, q.GRACIA_S + 5, monkeypatch)
    [enc] = q.ENCARGOS
    assert enc["titulo"].endswith("#1540, #1541") and "de Jerry" in enc["texto"]


def test_lo_que_ya_verifica_el_camino_rapido_no_se_duplica(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1549] = _pr(1549, autor="jerry-funnelchat", rama="hermes/conversations-1546")
    _desplegar(q, 1549, tag="conversations-chat")
    _estado(q, "1128-152349-en-producci-n-conversations-15", titulo="En producción (conversations): #1549",
            clave="verificacion-prod-conversations-5a94ff8c5c2e", estado="corriendo")
    q.pasada()
    _vuelta(q, q.GRACIA_S + 5, monkeypatch)
    e = _est(q)["prs"]["1549"]
    assert not q.ENCARGOS and e["fase"] == "cubierto" and e["verificacion"] == "1128-152349-en-producci-n-conversations-15"


def test_deploy_del_camino_rapido_en_curso_espera(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1553] = _pr(1553, autor="jerry-funnelchat", rama="hermes/communities-1551",
                      archivos=("apps/communities/back/app/X.php",))
    _desplegar(q, 1553, tag="communities-backend")
    q.PASADA_F.write_text(json.dumps({"rapido": {"apps": {"communities": {"deploy": {"prs": [{"n": 1553}]}}}}}))
    q.pasada()
    _vuelta(q, q.GRACIA_S + 5, monkeypatch)
    assert not q.ENCARGOS and _est(q)["prs"]["1553"]["fase"] == "en_prod"
    q.PASADA_F.write_text(json.dumps({"rapido": {"apps": {"communities": {}}}}))   # el camino rápido no la lanzó
    _vuelta(q, q.GRACIA_S + 10, monkeypatch)
    assert len(q.ENCARGOS) == 1                                              # va la de este servicio


def test_apps_distintas_del_mismo_commit_van_juntas(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1522] = _pr(1522, autor="ai-funnelchat", archivos=("apps/pay/src/a.ts",))
    q.PRS[1526] = _pr(1526, archivos=("apps/accounts/back/app/X.php", "apps/backoffice/src/b.tsx"))
    sha = _desplegar(q, 1522, tag="pay-app")
    for tag in ("accounts-backend", "backoffice-frontend"):
        q.TAGS[tag] = sha
    q.INCLUYE.add((f"m{1526:039d}", sha))
    q.pasada()
    _vuelta(q, q.GRACIA_S + 5, monkeypatch)
    [enc] = q.ENCARGOS
    assert enc["titulo"] == "En producción (accounts+backoffice+pay): #1522, #1526"


def test_verificar_a_mano_y_despues_el_timer_procesa_el_resultado(q, monkeypatch):
    q.PRS[1540] = _pr(1540)
    _desplegar(q, 1540)
    assert q.verificar([1540], sin_entrega=True, forzar=False) == 0
    q.pasada()                                                               # primera vuelta del timer
    [enc] = q.ENCARGOS
    _entrega(q, enc["id"], [{"pr": q.url_pr(1540), "resultado": "no_verificable", "por_que_no": "webhook de Meta"}],
             estado="terminado")
    q.pasada()
    e = _est(q)["prs"]["1540"]
    assert e["resultado"] == "no_verificable" and e["por_que_no"] == "webhook de Meta" and e["prueba"] is True


def test_front_espera_su_parte_y_no_el_backend(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1526] = _pr(1526, archivos=("apps/accounts/front/dashboard/src/a.tsx", "apps/accounts/back/app/X.php"))
    _desplegar(q, 1526, tag="accounts-backend")
    q.pasada()
    e = _est(q)["prs"]["1526"]
    assert e["fase"] == "espera_deploy" and e["faltan"] == ["accounts-front:dashboard"]
    _desplegar(q, 1526, tag="accounts-dashboard", sha="x" * 40)
    q.pasada()
    assert _est(q)["prs"]["1526"]["fase"] == "en_prod"


def test_parcial_se_verifica_pasado_el_plazo(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1536] = _pr(1536, archivos=("apps/pay/src/a.ts", "apps/accounts/back/app/X.php"))
    _desplegar(q, 1536, tag="pay-app")
    q.TAGS["accounts-backend"] = "z" * 40
    q.pasada()
    assert _est(q)["prs"]["1536"]["fase"] == "espera_deploy"
    _vuelta(q, q.ESPERA_PARCIAL_S + 5, monkeypatch)
    _vuelta(q, q.ESPERA_PARCIAL_S + q.GRACIA_S + 10, monkeypatch)
    [enc] = q.ENCARGOS
    assert "todavía no salió: accounts-backend" in enc["texto"] and "(pay)" in enc["titulo"]


def test_nova_por_la_corrida_de_deploy_ecs(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1518] = _pr(1518, autor="juanmanuelcanchala-ai", rama="feat/nova-memoria", archivos=("apps/nova/nova/backend/x.py",))
    q.pasada()
    assert _est(q)["prs"]["1518"]["fase"] == "espera_deploy"
    q.RUNS["nova-build-image.yml"] = [{"databaseId": 7, "conclusion": "success", "status": "completed",
                                       "createdAt": _hace(60), "headSha": f"m{1518:039d}", "url": "u7"}]
    q.JOBS["7"] = [{"name": "deploy-ecs", "conclusion": "success"}]
    q.pasada()
    e = _est(q)["prs"]["1518"]
    assert e["fase"] == "en_prod" and list(e["en_prod"]) == ["nova (deploy-ecs)"] and not e["de_jerry"]


def test_sin_deploy_en_3_dias_no_se_verifica(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1500] = _pr(1500, archivos=("apps/stats/src/a.ts",))
    q.TAGS["stats-frontend"] = "y" * 40
    q.pasada()
    _vuelta(q, q.ESPERA_MAX_S + 10, monkeypatch)
    assert _est(q)["prs"]["1500"]["fase"] == "sin_deploy" and not q.ENCARGOS


def test_solo_docs_no_espera_deploy(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1501] = _pr(1501, archivos=("docs/a.md", ".github/workflows/x.yml"))
    q.pasada()
    assert _est(q)["prs"]["1501"]["fase"] == "sin_cambios_desplegables"


# ------------------------------------------------------------------ resultados y acciones

def _verificado(q, monkeypatch, n, item, autor="jerry-funnelchat", rama=None, body="", **st):
    _arrancar(q, monkeypatch)
    q.PRS[n] = _pr(n, autor=autor, rama=rama or (f"hermes/conversations-{n}" if autor == "jerry-funnelchat" else None),
                   body=body)
    q.pasada()
    clave = st.pop("clave", f"verificacion-prod-conversations-{n}")
    return _entrega(q, f"1128-1{n}-ver", [{"pr": q.url_pr(n), **item}] if item else [],
                    titulo=f"En producción (conversations): #{n}", clave=clave, estado="terminado", entrega="entregado", **st)


def test_ok_queda_registrado_sin_acciones(q, monkeypatch):
    _verificado(q, monkeypatch, 1538, {"resultado": "ok", "como": "api GET /conversations con cursor ajeno → 200"})
    q.pasada()
    e = _est(q)["prs"]["1538"]
    assert e["resultado"] == "ok" and e["fase"] == "verificado" and "200" in e["como"]
    assert not q.ENCARGOS and not q.AVISOS
    ev = [json.loads(x) for x in q.REG_F.read_text().splitlines()]
    assert any(x["evento"] == "resultado" and x["pr"] == 1538 and x["resultado"] == "ok" for x in ev)


def test_falla_de_jerry_lanza_correccion_hacia_adelante_sin_molestar_a_juan(q, monkeypatch):
    _verificado(q, monkeypatch, 1534, {"resultado": "falla", "como": "api PUT /flows/9 → 500",
                                       "detalle": "el webhook de 40 campos sigue dando 500", "rompe_prod": False})
    q.pasada()
    [fix] = q.ENCARGOS
    assert fix["clave"].startswith("fix-prod-1534-") and fix["extra"] == ["--de-juan", "--prioridad", "--sin-entrega",
                                                                          "--app", "conversations"]
    assert "hermes/conversations-fixprod-1534" in fix["texto"] and "origin/main" in fix["texto"]
    assert "Corrige hacia adelante #1534" in fix["texto"] and "sigue dando 500" in fix["texto"] and "no mergees" in fix["texto"]
    assert not q.AVISOS and _est(q)["prs"]["1534"]["fase"] == "corrigiendo"
    q.pasada()
    assert len(q.ENCARGOS) == 1                                              # una sola corrección


def test_falla_de_jerry_que_rompe_produccion_le_llega_a_juan(q, monkeypatch):
    _verificado(q, monkeypatch, 1541, {"resultado": "falla", "como": "video del tablero", "detalle": "el tablero no carga",
                                       "rompe_prod": True})
    q.pasada()
    assert len(q.ENCARGOS) == 1
    [a] = q.AVISOS
    assert a.startswith("Me bloquea: #1541") and "rompió producción" in a and q.ENCARGOS[0]["id"] in a


def test_falla_de_otra_persona_aviso_a_juan_sin_correccion(q, monkeypatch):
    _verificado(q, monkeypatch, 1540, {"resultado": "falla", "como": "logs de CloudWatch", "detalle": "los envíos CAPI siguen en 0"},
                autor="dev-alejandro")
    q.pasada()
    assert not q.ENCARGOS
    [a] = q.AVISOS
    assert a.startswith("⚠️ QA en producción: #1540 de dev-alejandro") and "CAPI siguen en 0" in a
    assert "verificación «En producción (conversations): #1540» que te mandé" in a
    q.pasada()
    assert len(q.AVISOS) == 1


def test_prueba_sin_entrega_no_dispara_nada(q, monkeypatch):
    _verificado(q, monkeypatch, 1538, {"resultado": "falla", "detalle": "x", "rompe_prod": True},
                clave="qa-prueba-conversations-abc-1")
    q.pasada()
    e = _est(q)["prs"]["1538"]
    assert e["resultado"] == "falla" and e["prueba"] is True and not q.ENCARGOS and not q.AVISOS


def test_interruptor_de_acciones(q, monkeypatch):
    (q.STATE / "qa-postdeploy-acciones-off").write_text("")
    _verificado(q, monkeypatch, 1534, {"resultado": "falla", "detalle": "x", "rompe_prod": True})
    q.pasada()
    assert _est(q)["prs"]["1534"]["resultado"] == "falla" and not q.ENCARGOS and not q.AVISOS


def test_sin_qa_prod_queda_sin_resultado(q, monkeypatch):
    _verificado(q, monkeypatch, 1529, None)
    q.pasada()
    assert _est(q)["prs"]["1529"]["resultado"] == "sin_resultado" and not q.ENCARGOS


def test_correccion_de_la_correccion_y_despues_juan(q, monkeypatch):
    _arrancar(q, monkeypatch)
    est = _est(q)
    est["prs"]["1534"] = {"cadena": 1, "de_jerry": True, "fase": "verificado"}
    q.EST_F.write_text(json.dumps(est))
    q.PRS[1600] = _pr(1600, autor="jerry-funnelchat", rama="hermes/conversations-fixprod-1534",
                      body="Corrige hacia adelante #1534")
    q.pasada()
    e = _est(q)["prs"]["1600"]
    assert e["fix_de"] == 1534 and e["cadena"] == 2
    _entrega(q, "1128-x-ver", [{"pr": q.url_pr(1600), "resultado": "falla", "detalle": "sigue igual"}],
             titulo="En producción (conversations): #1600", clave="verificacion-prod-conversations-x", estado="terminado")
    q.pasada()
    assert not q.ENCARGOS
    [a] = q.AVISOS
    assert a.startswith("Me bloquea: #1600") and "2 correcciones automáticas" in a


def test_verificaciones_viejas_no_se_procesan(q, monkeypatch):
    q.pasada()                                                               # resultados_desde = ahora
    _entrega(q, "1127-viejo", [{"pr": q.url_pr(1499), "resultado": "falla", "detalle": "x"}],
             titulo="En producción (accounts): #1499", clave="verificacion-prod-accounts-1", estado="terminado",
             creado_at=int(time.time()) - 86400)
    q.pasada()
    assert "1499" not in _est(q)["prs"] and not q.AVISOS


def test_seco_no_guarda_ni_lanza(q, monkeypatch):
    _arrancar(q, monkeypatch)
    q.PRS[1540] = _pr(1540)
    _desplegar(q, 1540)
    antes = q.EST_F.read_text()
    monkeypatch.setattr(q, "SECO", True)
    q.pasada()
    assert q.EST_F.read_text() == antes and not q.ENCARGOS


def test_apagado(q):
    (q.STATE / "qa-postdeploy-off").write_text("")
    q.pasada()
    assert not q.EST_F.exists()


def test_verificar_a_mano_sin_entrega(q, monkeypatch):
    q.PRS[1538] = _pr(1538, autor="jerry-funnelchat", rama="hermes/conversations-1373")
    q.PRS[1540] = _pr(1540)
    sha = _desplegar(q, 1540)
    q.INCLUYE.add((f"m{1538:039d}", sha))
    assert q.verificar([1538, 1540], sin_entrega=True, forzar=False) == 0
    [enc] = q.ENCARGOS
    assert enc["clave"].startswith("qa-prueba-conversations-") and "--sin-entrega" in enc["extra"]
    assert not any(x.startswith("--para") for x in enc["extra"]) and enc["titulo"].startswith("Prueba de QA: ")
    e = _est(q)["prs"]
    assert e["1538"]["prueba"] and e["1540"]["fase"] == "lanzado"


def test_verificar_a_mano_lo_que_no_esta_en_produccion(q):
    q.PRS[1600] = _pr(1600)
    assert q.verificar([1600], sin_entrega=True, forzar=False) == 1 and not q.ENCARGOS


# ------------------------------------------------------------------ el camino rápido usa la misma plantilla

def _pasada_prs(tmp_path, monkeypatch, con_qa):
    sp = importlib.util.spec_from_file_location("pasada_prs_qa", str(PASADA))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    pipe = tmp_path / "pp"
    pipe.mkdir()
    if con_qa:
        shutil.copy(SCRIPT, pipe / "qa-postdeploy.py")
    monkeypatch.setattr(m, "PIPE", pipe)
    monkeypatch.setattr(m, "juan_jid", lambda: JUAN)
    lanzados = []
    monkeypatch.setattr(m, "nuevo_encargo", lambda t, x, c, e: lanzados.append((t, x, c, e)) or "1128-v")
    return m, lanzados


def test_camino_rapido_con_la_plantilla_de_qa(tmp_path, monkeypatch):
    m, lanzados = _pasada_prs(tmp_path, monkeypatch, True)
    assert m.lanzar_verificacion("conversations", {"prs": [{"n": 1549, "titulo": "Enter salto de línea"}], "sha": "a" * 40},
                                 "https://run/1") == "1128-v"
    [(titulo, texto, clave, extra)] = lanzados
    assert titulo == "En producción (conversations): #1549" and clave.startswith("verificacion-prod-conversations-aaaa")
    assert "NO lo mandes" in texto and "evidencia_prod" in texto and "qa_prod" in texto and "api(" in texto
    assert "camino rápido" in texto and "https://run/1" in texto and "de Jerry" in texto
    assert f"wa:{JUAN}" in extra and "--de-juan" in extra


def test_camino_rapido_sin_qa_postdeploy_usa_la_de_siempre(tmp_path, monkeypatch):
    m, lanzados = _pasada_prs(tmp_path, monkeypatch, False)
    m.lanzar_verificacion("conversations", {"prs": [{"n": 1549, "titulo": "x"}], "sha": "a" * 40}, "https://run/1")
    [(_, texto, _, _)] = lanzados
    assert "NO lo mandes" in texto and "evidencia_prod" in texto and "qa_prod" not in texto
