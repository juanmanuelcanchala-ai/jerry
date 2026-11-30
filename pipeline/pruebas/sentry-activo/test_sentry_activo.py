"""Pruebas de sentry-activo.py sin red: Sentry, GitHub, encargo.py, Claude, apps_mono y el aviso a Juan son falsos.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q test_sentry_activo.py
(SENTRY_ACTIVO=<ruta> para probar otra copia del script; por defecto, la de esta carpeta)
"""
import calendar
import importlib.util
import json
import os
import re
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("SENTRY_ACTIVO") or AQUI / "sentry-activo.py")
T0 = calendar.timegm(time.strptime("2026-11-18T14:00", "%Y-%m-%dT%H:%M"))   # después de las 13 UTC
MANANA = T0 - 5 * 3600                                                       # 09:00 UTC, antes del resumen
JID = "570000000001@s.whatsapp.net"
PROYECTOS = [("11", "accounts-api"), ("12", "conversations-api"), ("13", "chat"), ("14", "ai-agent-api"),
             ("15", "communities-api"), ("16", "cli-communities-api"), ("17", "conversations")]


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


# ---------------------------------------------------------------- dobles

class FakeAM:
    NUNCA = {"wapi-go", "wapi-gateway", "platform-gate"}
    SOPORTADAS = {"nova", "super-agents", "wha-link"}

    def __init__(self, **estados):
        self.estados = {"accounts": "pausa:sin soporte", "conversations": "pausa:sin soporte", "communities": "pausa:sin soporte",
                        "stats": "pausa:sin soporte", "nova": "piloto", "super-agents": "piloto", "wha-link": "piloto",
                        "wapi-go": "fuera:solo-juan", "wapi-gateway": "fuera:solo-juan", "platform-gate": "fuera:solo-juan",
                        "webhook-service": "pausa:sin soporte", "frontend-library": "pausa:sin soporte", **estados}

    def regla_de_app(self, app):
        r = {"whalinks": "wha-link"}.get(app, app)
        return r if r in self.estados else None

    def estado(self, regla):
        return self.estados.get(regla, "pausa:error")


def issue_sentry(short, gid, proyecto, titulo="Error real: algo falló", count=20, usuarios=0, primero=None, ultimo=None,
                 substatus="ongoing", logger="", nivel="error", culprit="App\\Jobs\\AlgoJob::handle", categoria="error",
                 status="unresolved", total=None):
    primero = primero if primero is not None else T0 - 5 * 86400
    ultimo = ultimo if ultimo is not None else T0 - 600
    return {"id": str(gid), "shortId": short, "project": {"slug": proyecto}, "title": titulo, "culprit": culprit,
            "logger": logger or None, "level": nivel, "issueCategory": categoria, "count": str(count), "userCount": usuarios,
            "firstSeen": iso(max(primero, T0 - 86400)),            # recortado al período (la trampa)
            "lifetime": {"firstSeen": iso(primero), "count": str(total if total is not None else count * 3), "userCount": usuarios},
            "lastSeen": iso(ultimo), "substatus": substatus, "status": status,
            "permalink": f"https://funnelchat-st.sentry.io/issues/{gid}/", "isUnhandled": True}


class FakeMundo:
    def __init__(self, issues=(), ahora=T0, claude=None, am=None):
        self.issues = list(issues)
        self.t = ahora
        self.am = am or FakeAM()
        self.detalles = {}            # gid -> detalle (semilla)
        self.cortos = {}              # short -> gid
        self.eventos = {}
        self.propios = []             # issues del monorepo con origen:sentry
        self.otros = []               # lo que encuentra la búsqueda de GitHub (issues y PRs de otros)
        self.prs = []
        self.encargos_ = []           # (id, estado, texto)
        self.estados = {}             # encargo -> estado
        self.claude_resp = list(claude or [])
        self.llamadas = {"claude": 0, "gh": [], "encargo": [], "aviso": [], "sentry": 0}
        self.etiqueta = True
        self.n = 600
        self.jid = JID
        self.falla_encargo = False
        self.token = False            # 23-nov: token de escritura de Sentry (resolver)
        self.resueltos = []           # gids que se marcaron resueltos en Sentry
        self.info = {}                # encargo -> {clave, creado_at} (26-nov: encargo_info)
        self.entregas = {}            # encargo -> ENTREGA.json

    # Sentry
    def sentry(self, path, **p):
        self.llamadas["sentry"] += 1
        if path.endswith("/projects/"):
            return [{"id": i, "slug": s} for i, s in PROYECTOS]
        m = re.search(r"/shortids/([^/]+)/$", path)
        if m:
            if m.group(1) not in self.cortos:
                raise RuntimeError(f"sentry GET {path}: 404 not found")
            return {"group": {"id": self.cortos[m.group(1)]}}
        m = re.search(r"/issues/(\d+)/$", path)
        if m:
            return self.detalles.get(m.group(1)) or {}
        assert path.endswith("/issues/"), path
        q, out = p.get("query", ""), []
        for i in self.issues:
            if str(p.get("project")) not in ("-1", "None"):
                slug = dict(PROYECTOS).get(str(p.get("project")))
                if i["project"]["slug"] != slug:
                    continue
            if "is:escalating" in q and i["substatus"] != "escalating":
                continue
            if "is:regressed" in q and i["substatus"] != "regressed":
                continue
            if "firstSeen:-24h" in q and calendar.timegm(time.strptime(i["firstSeen"], "%Y-%m-%dT%H:%M:%SZ")) < self.t - 86400:
                continue
            out.append(i)
        return out

    def ultimo_evento(self, gid):
        return self.eventos.get(str(gid), {"frames": ["app/Jobs/AlgoJob.php:10 handle", "=> RuntimeException: falló"],
                                           "tags": {"transaction": "/api/v1/algo?token=abc", "url": "https://x/api?q=1"}})

    # GitHub
    def gh(self, *a, timeout=120):
        self.llamadas["gh"].append(a)
        if a[:2] == ("issue", "list"):
            return json.dumps(self.propios)
        if a[:2] == ("pr", "list"):
            return json.dumps(self.prs)
        if a[0] == "api" and "search/issues" in a:
            q = next(x for x in a if x.startswith("q="))
            terms = re.findall(r'"([^"]+)"', q)
            items = [x for x in self.otros + [{**p, "state": p["state"].lower(), "closed_at": p.get("closedAt"),
                                                "html_url": p["url"]} for p in self.propios]
                     if any(t.lower() in (str(x.get("title")) + str(x.get("body"))).lower() for t in terms)]
            return json.dumps({"items": items})
        if a[:2] == ("label", "list"):
            return json.dumps([{"name": "origen:sentry"}] if self.etiqueta else [])
        if a[:2] == ("label", "create"):
            self.etiqueta = True
            return ""
        if a[:2] == ("issue", "create"):
            self.n += 1
            titulo = a[a.index("--title") + 1]
            cuerpo = Path(a[a.index("--body-file") + 1]).read_text()
            labels = [a[i + 1] for i, x in enumerate(a) if x == "--label"]
            url = f"https://github.com/Funnelchat20/Funnelchat/issues/{self.n}"
            self.propios.append({"number": self.n, "title": titulo, "body": cuerpo, "state": "OPEN", "closedAt": None,
                                 "url": url, "labels": labels})
            return url + "\n"
        raise AssertionError(f"llamada inesperada a gh: {a}")

    def creados(self):
        return [x for x in self.propios if x.get("labels")]

    def escrituras_gh(self):
        return [c for c in self.llamadas["gh"] if c[:2] in (("issue", "create"), ("label", "create"))]

    # resto
    def apps(self):
        return self.am

    def encargo_nuevo(self, titulo, archivo, para, quien, clave):
        if self.falla_encargo:
            raise RuntimeError("encargo.py nuevo: no pude lanzar")
        eid = f"1118-0000{len(self.llamadas['encargo'])}-sentry"
        self.llamadas["encargo"].append({"titulo": titulo, "texto": Path(archivo).read_text(), "para": para, "quien": quien,
                                         "clave": clave, "id": eid})
        self.estados[eid] = "corriendo"
        self.info[eid] = {"clave": clave, "creado_at": self.t}
        return eid

    def estado_encargo(self, eid):
        return self.estados.get(eid)

    def encargo_info(self, eid):
        return {**self.info.get(eid, {}), "estado": self.estados.get(eid), "entrega": self.entregas.get(eid) or {}}

    def puede_resolver(self):
        return self.token

    def resolver_en_sentry(self, gids):
        self.resueltos.extend(str(g) for g in gids)

    def encargos(self):
        return list(self.encargos_)

    def claude(self, prompt):
        self.llamadas["claude"] += 1
        self.ultimo_prompt = prompt
        r = self.claude_resp.pop(0) if self.claude_resp else {"tipo": "codigo", "app": "accounts", "archivo": "apps/accounts/x.php",
                                                               "resumen": "Algo falla en accounts", "por_que": "porque sí",
                                                               "importancia": "media"}
        return r if isinstance(r, str) else "Listo:\n" + json.dumps(r)

    def juan_jid(self):
        return self.jid

    def avisar_juan(self, texto, clave):
        self.llamadas["aviso"].append((texto, clave))
        return True

    def ahora(self):
        return self.t


@pytest.fixture
def sa(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("sentry_activo_prueba", str(SCRIPT))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    st = tmp_path / "state"
    st.mkdir()
    monkeypatch.setattr(m, "HOME", tmp_path)
    monkeypatch.setattr(m, "STATE", st)
    monkeypatch.setattr(m, "REG_F", st / "sentry-activo.json")
    monkeypatch.setattr(m, "OFF_F", st / "sentry-activo-off")
    monkeypatch.setattr(m, "RUIDO_F", st / "sentry-activo-ruido.json")
    monkeypatch.setattr(m, "ENC_DIR", st / "sentry-activo-encargos")
    monkeypatch.setattr(m, "ENCARGOS", tmp_path / "encargos")
    monkeypatch.setattr(m, "RUIDO_CENTINELA_F", tmp_path / "ruido-centinela.json")
    monkeypatch.setattr(m, "SEMILLA", [])
    # 23-nov: Juan subió los topes (15 encargos por día, 4 a la vez, 20 issues, 6 y 60 clasificaciones). Estas pruebas
    # miran cómo funciona cada tope, no su valor: quedan con los del 18-nov, que es con lo que se escribieron.
    for k, v in (("SENTRY_A_LA_VEZ", 2), ("SENTRY_MAX_DIA", 6), ("ISSUES_MAX_DIA", 10), ("CLASIFICA_POR_PASADA", 3),
                 ("CLASIFICA_MAX_DIA", 30)):
        monkeypatch.setattr(m, k, v)
    m.log = lambda msg, seco=False: m._salida.append(("[seco] " if seco else "") + msg)
    m._salida = []
    return m


def reg(sa):
    return json.loads(sa.REG_F.read_text())


# ---------------------------------------------------------------- ruido, umbral, trampa de firstSeen, limpieza

def item(sa, short="ACCOUNTS-API-77", proyecto="accounts-api", **kw):
    return sa._issue_a_item(issue_sentry(short, kw.pop("gid", 7000000001), proyecto, **kw))


def test_ruido_de_fronts_y_proveedores(sa):
    r = sa.reglas_ruido()
    assert sa.es_ruido(item(sa, "CHAT-9X", "chat", titulo="AxiosError: Network Error"), r) == "red del cliente"
    # revisión R8: un 5xx del front ya no es ruido (es la única huella de un back que traga el error); un 4xx sí
    assert not sa.es_ruido(item(sa, "CONVERSATIONS-Q1", "conversations", titulo="AxiosError: Request failed with status code 500"), r)
    # 23-nov: del front solo 401, 409 y 429 son ruido; un 404 o un 422 se trabajan
    assert not sa.es_ruido(item(sa, "CONVERSATIONS-Q2", "conversations", titulo="AxiosError: Request failed with status code 404"), r)
    assert sa.es_ruido(item(sa, "CONVERSATIONS-Q3", "conversations", titulo="AxiosError: Request failed with status code 401"), r)
    assert sa.es_ruido(item(sa, "CHAT-77", "chat", titulo="OK", logger="console"), r) == "consola del navegador"
    assert sa.es_ruido(item(sa, "LOGIN-4", "login", titulo="TypeError: Importing a module script failed."), r) == "chunks del deploy"
    assert sa.es_ruido(item(sa, "CLI-COMMUNITIES-API-63", "cli-communities-api",
                            titulo="wapi-gateway.funapi.addParticipants.error"), r) == "proveedor de wapi-gateway"
    assert sa.es_ruido(item(sa, "AI-AGENT-API-ZZ", "ai-agent-api", titulo="RateLimitError: Error code: 429 - no credits remaining"), r)
    assert sa.es_ruido(item(sa, "ACCOUNTS-API-T", "accounts-api", titulo="App\\Modules\\X\\TwoFactorRequiredException: 2FA"), r)
    assert sa.es_ruido(item(sa, "ACCOUNTS-API-1N", "accounts-api", titulo="Psy\\Exception\\ParseErrorException: PHP Parse error"), r)
    assert sa.es_ruido(item(sa, "CONVERSATIONS-HV", "conversations", titulo="AxiosError: Request failed with status code 429"), r)
    assert sa.es_ruido(item(sa, "LOGIN-1A", "login", titulo="Uncompressed Asset", categoria="performance"), r)


def test_no_es_ruido_lo_real_del_back_ni_la_semilla_ni_nunca_ruido(sa):
    r = sa.reglas_ruido()
    # «Network Error» en un back no es la red del cliente; un RateLimitError fuera de super-agents tampoco es la regla de LLM
    assert sa.es_ruido(item(sa, "CONVERSATIONS-API-ZZ", "conversations-api", titulo="Network Error"), r) is None
    assert sa.es_ruido(item(sa, "ACCOUNTS-API-ZZ", "accounts-api", titulo="Stripe RateLimitError"), r) is None
    assert sa.es_ruido(item(sa, "CHAT-J", "chat", titulo="DatabaseClosedError", logger="console"), r, semilla_shorts={"CHAT-J"}) is None
    assert sa.es_ruido(item(sa, "CHAT-1", "chat", titulo="x", logger="console"), r) is None   # NUNCA_RUIDO del Centinela


def test_ruido_configurable_y_lista_del_centinela(sa):
    sa.RUIDO_F.write_text(json.dumps({"reglas": [{"nombre": "propia", "titulo": "^Foo"}]}))
    sa.RUIDO_CENTINELA_F.write_text(json.dumps({"entradas": [{"issue_id": "ACCOUNTS-API-99"}, {"issue_id": "CHAT-1"}]}))
    r, cent = sa.reglas_ruido(), sa.ruido_centinela()
    assert sa.es_ruido(item(sa, titulo="Foo bar"), r) == "propia"
    assert sa.es_ruido(item(sa, "CHAT-9X", "chat", titulo="AxiosError: Network Error"), r) is None   # la lista propia reemplaza
    assert sa.es_ruido(item(sa, "ACCOUNTS-API-99"), r, cent) == "ruido conocido del Centinela"
    assert "CHAT-1" not in cent   # NUNCA_RUIDO no se carga aunque esté en la lista


def test_umbral(sa):
    # 23-nov («Sentry en cero»): sin umbral, un evento en 24 h alcanza
    assert sa.pasa_umbral(item(sa, count=10)) == "10 eventos en 24 h"
    assert sa.pasa_umbral(item(sa, count=1)) == "1 eventos en 24 h"
    assert sa.pasa_umbral(item(sa, count=0, usuarios=3)) == "3 usuarios en 24 h"
    assert sa.pasa_umbral(item(sa, count=0)) is None
    it = item(sa, count=3)
    it["flags"].add("regresion")
    assert sa.pasa_umbral(it) == "regresión"


def test_trampa_de_firstseen(sa):
    viejo = issue_sentry("ACCOUNTS-API-70", 70, "accounts-api", primero=T0 - 10 * 86400)   # firstSeen recortado parece de hoy
    nuevo = issue_sentry("ACCOUNTS-API-71", 71, "accounts-api", primero=T0 - 3600)
    m = FakeMundo([viejo, nuevo])
    por = {i["shorts"][0]: i for i in sa.recolectar(m, T0)}
    assert "nuevo" not in por["ACCOUNTS-API-70"]["flags"]
    assert "nuevo" in por["ACCOUNTS-API-71"]["flags"]
    assert por["ACCOUNTS-API-70"]["primero"] == T0 - 10 * 86400


def test_limpio_quita_datos_de_clientes_y_deja_las_clases(sa):
    t = sa.limpio("Duplicate entry '513-520000000109-3' tel 573001234567 de ana@cliente.com token=abcdef "
                  "App\\Modules\\Payment\\Exceptions\\HotmartInternalApiUnavailableException")
    assert "520000000109" not in t and "573001234567" not in t and "ana@cliente.com" not in t and "abcdef" not in t
    assert "HotmartInternalApiUnavailableException" in t
    assert sa.datos_personales("llamar al 573001234567 o a x@y.co; id 7755723645", ("7755723645",)) == ["x@y.co", "573001234567"]


def test_short_id_no_calza_dentro_de_otro(sa):
    it = {"shorts": ["COMMUNITIES-API-45"], "gids": ["123"]}
    assert not sa.menciona("ver CLI-COMMUNITIES-API-45", it)
    assert not sa.menciona("COMMUNITIES-API-456", it)
    assert sa.menciona("Sentry COMMUNITIES-API-45.", it)
    assert sa.menciona("https://funnelchat-st.sentry.io/issues/123/", it)


# ---------------------------------------------------------------- deduplicación

def ctx_de(sa, m, seco=False):
    return sa.Ctx(m, sa.cargar_registro(), seco)


def candidato(sa, short="ACCOUNTS-API-77", gid=7000000077, proyecto="accounts-api", **kw):
    it = sa._issue_a_item(issue_sentry(short, gid, proyecto, **kw))
    return it


def test_dedupe_issue_o_pr_abierto(sa):
    m = FakeMundo()
    m.otros = [{"number": 50, "title": "Arreglo", "body": "Closes x. Sentry ACCOUNTS-API-77", "state": "open",
                "pull_request": {}, "html_url": "u", "closed_at": None}]
    assert "PR abierto #50" in sa.duplicado(ctx_de(sa, m), candidato(sa))
    m = FakeMundo()
    m.propios = [{"number": 9, "title": "t", "body": "https://funnelchat-st.sentry.io/issues/7000000077/", "state": "OPEN",
                  "closedAt": None, "url": "u"}]
    assert "issue abierto (#9)" in sa.duplicado(ctx_de(sa, m), candidato(sa))
    m = FakeMundo()
    m.prs = [{"number": 182, "title": "fix", "body": "arregla ACCOUNTS-API-77", "url": "u"}]
    assert "#182" in sa.duplicado(ctx_de(sa, m), candidato(sa))


def test_dedupe_cerrado_antes_o_despues_del_ultimo_evento(sa):
    m = FakeMundo()
    m.otros = [{"number": 40, "title": "x", "body": "ACCOUNTS-API-77", "state": "closed", "closed_at": iso(T0 - 60),
                "html_url": "u"}]
    assert "se cerró después" in sa.duplicado(ctx_de(sa, m), candidato(sa, ultimo=T0 - 600))
    m.otros[0]["closed_at"] = iso(T0 - 86400)
    it = candidato(sa, ultimo=T0 - 600)
    assert sa.duplicado(ctx_de(sa, m), it) is None
    assert it["reaparecio"] == [40]


def test_dedupe_encargos_y_registro_de_encargos_auto(sa):
    m = FakeMundo()
    m.encargos_ = [("1118-x", "terminado", "# algo\nmira https://funnelchat-st.sentry.io/issues/7000000077/ ...")]
    assert "encargo" in sa.duplicado(ctx_de(sa, m), candidato(sa))
    m = FakeMundo()
    (sa.STATE / "encargos-auto.json").write_text(json.dumps({"Funnelchat#9": {"nota": "ACCOUNTS-API-77"}}))
    assert "encargos-auto" in sa.duplicado(ctx_de(sa, m), candidato(sa))


def test_dedupe_investigador_y_specs_solo_si_el_camino_sigue_vivo(sa):
    (sa.STATE / "investigador.json").write_text(json.dumps({"hechos": {
        "7000000077": {"destino": "po", "spec": "sentry:inv-7000000077"},
        "7000000088": {"destino": "po", "spec": "sentry:inv-7000000088"}}}))
    (sa.STATE / "investigador").mkdir()
    (sa.STATE / "investigador" / "7000000077.json").write_text(json.dumps({"reporte": {"tipo": "codigo", "confianza": "media"}}))
    (sa.STATE / "specs.json").write_text(json.dumps({"specs": {"sentry:issue-7000000099": {"status": "aprobada"},
                                                               "sentry:issue-7000000066": {"status": "aprobada"}}}))
    m = FakeMundo()
    # accounts no la toma el kanban: la spec del Investigador está muerta; se reusa su reporte
    it = candidato(sa)
    assert sa.duplicado(ctx_de(sa, m), it) is None
    assert it["investigador"]["gid"] == "7000000077"
    # super-agents sí: ya está en el pipeline
    assert "Investigador" in sa.duplicado(ctx_de(sa, m), candidato(sa, "AI-AGENT-API-88", 7000000088, "ai-agent-api"))
    assert "spec" in sa.duplicado(ctx_de(sa, m), candidato(sa, "AI-AGENT-API-99", 7000000099, "ai-agent-api"))
    it = candidato(sa, "CONVERSATIONS-API-66", 7000000066, "conversations-api")
    assert sa.duplicado(ctx_de(sa, m), it) is None
    assert it["specs_viejas"] == ["sentry:issue-7000000066 (aprobada)"]


# ---------------------------------------------------------------- clasificación y destino

def pasada(sa, m, **kw):
    return sa.pasada(m, **kw)


def test_codigo_de_accounts_issue_y_encargo(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40, titulo="TypeError: x on null")])
    m.eventos["7000000077"] = {"frames": ["app/X.php:3 run", "=> TypeError: tel 573001234567 de ana@cliente.com"],
                               "tags": {"transaction": "/api/v1/contacts/573001234567?token=zzz"}}
    pasada(sa, m)
    assert m.llamadas["claude"] == 1
    [iss] = m.creados()
    assert iss["labels"] == ["app:accounts", "tipo:bug", "origen:sentry"]
    assert iss["title"].startswith("[accounts] Algo falla en accounts (Sentry ACCOUNTS-API-77)")
    assert "573001234567" not in iss["body"] and "ana@cliente.com" not in iss["body"] and "zzz" not in iss["body"]
    assert "https://funnelchat-st.sentry.io/issues/7000000077/" in iss["body"]
    [enc] = m.llamadas["encargo"]
    assert enc["clave"] == f"sentry:ACCOUNTS-API-77:{iss['number']}" and enc["para"] == f"wa:{JID}"   # revisión R3
    assert not enc["quien"].startswith("Juan")
    assert f"Closes #{iss['number']}" in enc["texto"] and "aws logs" in enc["texto"]
    assert "sentry_ro" in enc["texto"] and "7000000077" in enc["texto"]
    x = reg(sa)["items"]["ACCOUNTS-API-77"]
    assert x["estado"] == "encargo" and x["issue"]["n"] == iss["number"] and x["encargo"] == enc["id"]


def test_app_del_kanban_solo_issue(sa):
    m = FakeMundo([issue_sentry("AI-AGENT-API-Q1", 7000000101, "ai-agent-api", count=40, titulo="KeyError: 'x'")],
                  claude=[{"tipo": "codigo", "app": "super-agents", "archivo": "", "resumen": "KeyError en el flujo",
                           "por_que": "-", "importancia": "media"}])
    pasada(sa, m)
    assert len(m.creados()) == 1 and m.creados()[0]["labels"][0] == "app:super-agents"
    assert m.llamadas["encargo"] == []
    assert reg(sa)["items"]["AI-AGENT-API-Q1"]["estado"] == "issue"


@pytest.mark.parametrize("resp,etiqueta", [
    ({"tipo": "codigo", "app": "wapi-go", "archivo": "", "resumen": "falla wapi-go", "por_que": "-", "importancia": "alta"}, "juan"),
    ({"tipo": "config", "app": "accounts", "archivo": "", "resumen": "falta una variable", "por_que": "-", "importancia": "alta"}, "juan"),
    ({"tipo": "infra", "app": "accounts", "archivo": "", "resumen": "RDS lento", "por_que": "-", "importancia": "media"}, "juan"),
    ({"tipo": "codigo", "app": "fuera", "archivo": "", "resumen": "app móvil", "por_que": "-", "importancia": "media"}, "juan"),
    ({"tipo": "ruido", "app": "accounts", "archivo": "", "resumen": "esperado", "por_que": "es un 4xx", "importancia": "baja"}, "ruido"),
])
def test_destinos_sin_issue(sa, resp, etiqueta):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)], claude=[resp], ahora=MANANA)
    pasada(sa, m)
    assert m.creados() == [] and m.llamadas["encargo"] == [] and m.llamadas["aviso"] == []
    x = reg(sa)["items"]["ACCOUNTS-API-77"]
    assert x["estado"] == etiqueta and x["destino"] == etiqueta
    assert (x.get("digest") == "pendiente") == (etiqueta == "juan")


def test_heuristica_e_investigador_no_gastan_claude(sa):
    (sa.STATE / "investigador").mkdir()
    (sa.STATE / "investigador" / "7000000002.json").write_text(json.dumps({"reporte": {
        "tipo": "infraestructura", "confianza": "alta", "resumen": "Redis caído", "causa_raiz": "ElastiCache",
        "ubicacion": []}}))
    m = FakeMundo([issue_sentry("CONVERSATIONS-API-Z1", 7000000001, "conversations-api", count=30,
                                titulo="QueryException: SQLSTATE[42S02]: Base table or view not found: 1146 Table 'x' doesn't exist"),
                   issue_sentry("CONVERSATIONS-API-Z2", 7000000002, "conversations-api", count=30, titulo="RedisException")],
                  ahora=MANANA)
    pasada(sa, m)
    assert m.llamadas["claude"] == 0
    items = reg(sa)["items"]
    assert items["CONVERSATIONS-API-Z1"]["clasif"]["tipo"] == "migracion"
    assert items["CONVERSATIONS-API-Z2"]["clasif"]["tipo"] == "infra"
    assert items["CONVERSATIONS-API-Z2"]["clasif"]["origen"].startswith("Investigador")


def test_claude_invalido_dos_veces_no_se_anota_y_se_reintenta(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)],
                  claude=["no sé", {"tipo": "bug"}])
    pasada(sa, m)
    assert m.llamadas["claude"] == 2 and m.creados() == []
    assert "ACCOUNTS-API-77" not in reg(sa)["items"]
    m.t += 86400 + 60   # revisión R11: una clasificación fallida espera 24 h
    pasada(sa, m)   # la próxima pasada vuelve a intentar (y ahora responde bien)
    assert len(m.creados()) == 1


def test_claude_con_datos_personales_se_rechaza(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)],
                  claude=[{"tipo": "codigo", "app": "accounts", "archivo": "", "resumen": "falla para 573001234567",
                           "por_que": "-", "importancia": "media"},
                          {"tipo": "codigo", "app": "accounts", "archivo": "", "resumen": "falla al guardar el contacto",
                           "por_que": "-", "importancia": "media"}])
    pasada(sa, m)
    assert m.llamadas["claude"] == 2
    assert "573001234567" not in m.creados()[0]["title"]


def test_tope_de_clasificaciones_por_pasada(sa):
    m = FakeMundo([issue_sentry(f"ACCOUNTS-API-7{k}", 7000000070 + k, "accounts-api", count=40, titulo="Error distinto " + "abcdefghijklmnop"[k] * 3) for k in range(5)], ahora=MANANA)
    pasada(sa, m)
    assert m.llamadas["claude"] == sa.CLASIFICA_POR_PASADA
    assert reg(sa)["dia"]["clasificaciones"] == sa.CLASIFICA_POR_PASADA


# ---------------------------------------------------------------- topes, pendientes e idempotencia

def test_topes_de_encargos_a_la_vez_y_pendientes(sa):
    m = FakeMundo([issue_sentry(f"ACCOUNTS-API-7{k}", 7000000070 + k, "accounts-api", count=40 - k, titulo="Error distinto " + "abcdefghijklmnop"[k] * 3) for k in range(3)])
    pasada(sa, m)
    assert len(m.creados()) == 3 and len(m.llamadas["encargo"]) == 2
    items = reg(sa)["items"]
    assert items["ACCOUNTS-API-72"]["estado"] == "issue_encargo_pendiente"
    pasada(sa, m)   # siguen corriendo: no sale
    assert len(m.llamadas["encargo"]) == 2
    m.estados[m.llamadas["encargo"][0]["id"]] = "terminado"
    pasada(sa, m)
    assert len(m.llamadas["encargo"]) == 3 and m.llamadas["encargo"][2]["clave"].startswith("sentry:ACCOUNTS-API-72:")
    assert len(m.creados()) == 3   # nada se crea dos veces


def test_tope_diario_de_encargos(sa, monkeypatch):
    monkeypatch.setattr(sa, "SENTRY_A_LA_VEZ", 99)
    monkeypatch.setattr(sa, "CLASIFICA_POR_PASADA", 99)
    m = FakeMundo([issue_sentry(f"ACCOUNTS-API-7{k}", 7000000070 + k, "accounts-api", count=40 - k, titulo="Error distinto " + "abcdefghijklmnop"[k] * 3) for k in range(8)])
    pasada(sa, m)
    assert len(m.llamadas["encargo"]) == sa.SENTRY_MAX_DIA == 6
    assert len(m.creados()) == 8


def test_tope_diario_de_issues_y_al_dia_siguiente(sa, monkeypatch):
    monkeypatch.setattr(sa, "CLASIFICA_POR_PASADA", 99)
    monkeypatch.setattr(sa, "EVALUA_POR_PASADA", 99)
    m = FakeMundo([issue_sentry(f"ACCOUNTS-API-{k:02d}", 7000000100 + k, "accounts-api", count=99 - k, titulo="Error distinto " + "abcdefghijklmnop"[k] * 3) for k in range(12)])
    pasada(sa, m)
    assert len(m.creados()) == sa.ISSUES_MAX_DIA == 10
    pend = [k for k, x in reg(sa)["items"].items() if x["estado"] == "pendiente_issue"]
    assert sorted(pend) == ["ACCOUNTS-API-10", "ACCOUNTS-API-11"]
    claude = m.llamadas["claude"]
    m.t += 86400
    pasada(sa, m)
    assert len(m.creados()) == 12
    assert m.llamadas["claude"] == claude   # la clasificación quedó guardada


def test_encargo_que_no_se_puede_lanzar_queda_pendiente(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    m.falla_encargo = True
    pasada(sa, m)
    assert reg(sa)["items"]["ACCOUNTS-API-77"]["estado"] == "issue_encargo_pendiente"
    m.falla_encargo = False
    pasada(sa, m)
    assert reg(sa)["items"]["ACCOUNTS-API-77"]["estado"] == "encargo" and len(m.creados()) == 1


def test_encargos_apagados_y_app_en_pausa(sa):
    (sa.STATE / "encargos-off").write_text("")
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    pasada(sa, m)
    assert len(m.creados()) == 1 and m.llamadas["encargo"] == []
    (sa.STATE / "encargos-off").unlink()
    m.am = FakeAM(accounts="pausa:mono-pausa-accounts")
    pasada(sa, m)
    assert m.llamadas["encargo"] == []
    assert "pausa" in reg(sa)["items"]["ACCOUNTS-API-77"]["motivo"]


def test_idempotente_y_sin_whatsapp_de_juan(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    m.jid = None
    pasada(sa, m)
    pasada(sa, m)
    assert len(m.creados()) == 1 and m.llamadas["encargo"] == []
    assert "WhatsApp de Juan" in reg(sa)["items"]["ACCOUNTS-API-77"]["motivo"]


def test_etiqueta_origen_sentry_se_crea_una_vez(sa):
    m = FakeMundo([issue_sentry(f"ACCOUNTS-API-7{k}", 7000000070 + k, "accounts-api", count=40, titulo="Error distinto " + "abcdefghijklmnop"[k] * 3) for k in range(2)])
    m.etiqueta = False
    pasada(sa, m)
    assert sum(1 for c in m.llamadas["gh"] if c[:2] == ("label", "create")) == 1


def test_regresion_de_algo_que_ya_tuvo_issue(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    pasada(sa, m)
    [iss] = m.creados()
    iss["state"], iss["closedAt"] = "CLOSED", iso(T0 + 3600)
    m.t += 3 * 86400
    m.issues = [issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=3, substatus="regressed", ultimo=m.t - 60)]
    m.estados = {k: "terminado" for k in m.estados}
    pasada(sa, m)
    assert len(m.creados()) == 2
    assert "Reapareció después de cerrar #%d" % iss["number"] in m.creados()[1]["body"]
    assert "ACCOUNTS-API-77#2" in reg(sa)["items"]


def test_apagado(sa):
    sa.OFF_F.write_text("")
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    assert pasada(sa, m) is None
    assert m.llamadas["sentry"] == 0 and not sa.REG_F.exists()


# ---------------------------------------------------------------- semilla

SEM = [
    {"shorts": ["ACCOUNTS-API-5"], "app": "accounts", "tipo": "codigo", "importancia": "alta", "resumen": "Saldo de IA",
     "archivo": "apps/accounts/back/A.php", "nota": "nota 1", "arreglo": "arreglo 1"},
    {"shorts": ["CONVERSATIONS-API-9R", "CONVERSATIONS-API-ES"], "app": "conversations", "tipo": "codigo", "importancia": "media",
     "resumen": "Id de Meta en phone", "archivo": "", "nota": "nota 2", "arreglo": "arreglo 2"},
    {"shorts": ["CHAT-J"], "app": "conversations", "tipo": "codigo", "importancia": "media", "resumen": "Dexie cerrada",
     "archivo": "", "nota": "nota 3", "arreglo": "arreglo 3"},
    {"shorts": ["COMMUNITIES-API-17"], "app": "communities", "tipo": "config", "importancia": "alta",
     "resumen": "Falta EXPORTS_AWS_BUCKET", "archivo": "", "nota": "nota 4", "arreglo": "arreglo 4"},
    {"shorts": ["CONVERSATIONS-API-DG"], "app": "conversations", "tipo": "migracion", "importancia": "alta",
     "resumen": "Migraciones pendientes", "archivo": "", "nota": "nota 5", "arreglo": "arreglo 5"},
    {"shorts": ["ACCOUNTS-API-3"], "app": "accounts", "tipo": "codigo", "importancia": "media", "resumen": "cus_ que no existe",
     "archivo": "", "nota": "nota 6", "arreglo": "arreglo 6"},
]


def mundo_semilla(sa, monkeypatch, ahora=T0):
    monkeypatch.setattr(sa, "SEMILLA", [dict(x) for x in SEM])
    m = FakeMundo(ahora=ahora)
    for k, s in enumerate(["ACCOUNTS-API-5", "CONVERSATIONS-API-9R", "CONVERSATIONS-API-ES", "CHAT-J", "COMMUNITIES-API-17",
                           "CONVERSATIONS-API-DG", "ACCOUNTS-API-3"]):
        gid = str(7700000000 + k)
        m.cortos[s] = gid
        proy = {"ACC": "accounts-api", "CON": "conversations-api", "CHA": "chat", "COM": "communities-api"}[s[:3]]
        m.detalles[gid] = {"id": gid, "shortId": s, "project": {"slug": proy}, "title": f"Error de {s}", "culprit": "x",
                           "level": "error", "count": "100", "userCount": 0, "firstSeen": iso(T0 - 40 * 86400),
                           "lastSeen": iso(T0 - 3600), "status": "unresolved", "substatus": "ongoing",
                           "permalink": f"https://funnelchat-st.sentry.io/issues/{gid}/", "isUnhandled": True,
                           "stats": {"24h": [[0, 2], [1, 3]]}}
    m.detalles[m.cortos["ACCOUNTS-API-3"]]["status"] = "resolved"
    m.estados = {}
    return m


def test_semilla_en_orden_con_las_mismas_reglas(sa, monkeypatch):
    m = mundo_semilla(sa, monkeypatch)
    # la semilla también se ve en la lista de Sentry: no se procesa dos veces ni se toma como ruido
    m.issues = [issue_sentry("CHAT-J", m.cortos["CHAT-J"], "chat", titulo="DatabaseClosedError", logger="console", count=99)]
    pasada(sa, m)
    titulos = [x["title"] for x in m.creados()]
    assert [t.split("(Sentry ")[1] for t in titulos] == ["ACCOUNTS-API-5)", "CONVERSATIONS-API-9R y 1 más)", "CHAT-J)"]
    assert m.llamadas["claude"] == 0
    assert [e["clave"].rsplit(":", 1)[0] for e in m.llamadas["encargo"]] == ["sentry:ACCOUNTS-API-5", "sentry:CONVERSATIONS-API-9R+ES"]
    items = reg(sa)["items"]
    assert items["CHAT-J"]["estado"] == "issue_encargo_pendiente"
    assert items["COMMUNITIES-API-17"]["estado"] == "juan" and items["CONVERSATIONS-API-DG"]["estado"] == "juan"
    assert items["ACCOUNTS-API-3"]["estado"] == "inactivo"
    body = m.creados()[1]["body"]
    assert "nota 2" in body and "arreglo 2" in body and "CONVERSATIONS-API-ES" in body
    assert "10 en 24 h" in body   # 5 por cada uno de los dos issues del grupo
    assert "nota 1" in m.llamadas["encargo"][0]["texto"]
    assert reg(sa)["semilla"] == {"hechas": 6, "total": 6}
    pasada(sa, m)   # la segunda pasada no repite nada
    assert len(m.creados()) == 3 and len(m.llamadas["encargo"]) == 2


def test_semilla_respeta_el_tope_de_issues(sa, monkeypatch):
    monkeypatch.setattr(sa, "ISSUES_MAX_DIA", 1)
    m = mundo_semilla(sa, monkeypatch)
    pasada(sa, m)
    assert len(m.creados()) == 1
    items = reg(sa)["items"]
    assert items["CONVERSATIONS-API-9R+ES"]["estado"] == "pendiente_issue"
    m.t += 86400
    pasada(sa, m)
    assert [x["title"].split("(Sentry ")[1] for x in m.creados()] == ["ACCOUNTS-API-5)", "CONVERSATIONS-API-9R y 1 más)"]


def test_semilla_ya_tomada_en_github(sa, monkeypatch):
    m = mundo_semilla(sa, monkeypatch)
    m.otros = [{"number": 333, "title": "[accounts] saldo", "body": "Sentry: ACCOUNTS-API-5", "state": "open",
                "html_url": "u", "closed_at": None}]
    pasada(sa, m)
    assert reg(sa)["items"]["ACCOUNTS-API-5"]["estado"] == "duplicado"
    assert not any("ACCOUNTS-API-5)" in x["title"] for x in m.creados())


def test_la_semilla_real_esta_bien_formada(sa):
    sp = importlib.util.spec_from_file_location("sa_real", str(SCRIPT))
    real = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(real)
    sem = real.SEMILLA
    assert [x["shorts"][0] for x in sem] == [
        "ACCOUNTS-API-5", "ACCOUNTS-API-1V", "ACCOUNTS-API-3", "ACCOUNTS-API-E", "CONVERSATIONS-API-CM", "CONVERSATIONS-API-DT",
        "CONVERSATIONS-API-9R", "CONVERSATIONS-D2", "CHAT-J", "COMMUNITIES-API-1T", "COMMUNITIES-API-1Z",
        "CLI-COMMUNITIES-API-45", "COMMUNITIES-API-17", "CONVERSATIONS-API-DG"]
    todos = [s for x in sem for s in x["shorts"]]
    assert len(todos) == len(set(todos))
    for x in sem:
        assert x["tipo"] in real.TIPOS and x["app"] in real.APPS and x["importancia"] in real.IMPORTANCIAS
        assert x["resumen"] and x["nota"] and x["arreglo"]
        assert not real.datos_personales(json.dumps(x, ensure_ascii=False))
    assert {x["tipo"] for x in sem[-2:]} == {"config", "migracion"}


# ---------------------------------------------------------------- resumen de Juan

def test_resumen_una_vez_por_dia_desde_las_13(sa, monkeypatch):
    m = mundo_semilla(sa, monkeypatch, ahora=MANANA)
    pasada(sa, m)
    assert m.llamadas["aviso"] == []   # 09 UTC: todavía no
    m.t = T0
    pasada(sa, m)
    [(texto, clave)] = m.llamadas["aviso"]
    assert clave == "sentry-activo:resumen:2026-11-18"
    assert "Falta EXPORTS_AWS_BUCKET" in texto and "Migraciones pendientes" in texto
    assert "Saldo de IA" not in texto   # lo de código que ya tiene issue no va
    assert "Además hoy, solos: 3 issues" in texto
    items = reg(sa)["items"]
    assert items["COMMUNITIES-API-17"]["digest"] == "2026-11-18"
    pasada(sa, m)
    m.issues = [issue_sentry("ACCOUNTS-API-90", 7000000090, "accounts-api", count=40, titulo="SQLSTATE[42S22]: Unknown column 'x'")]
    m.t = T0 + 3600
    pasada(sa, m)
    assert len(m.llamadas["aviso"]) == 1   # el mismo día no sale otro
    m.t = T0 + 86400
    pasada(sa, m)
    assert len(m.llamadas["aviso"]) == 2 and "Unknown column" in m.llamadas["aviso"][1][0]


def test_sin_nada_importante_no_hay_resumen(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)],
                  claude=[{"tipo": "infra", "app": "accounts", "archivo": "", "resumen": "lento", "por_que": "-",
                           "importancia": "baja"}])
    pasada(sa, m)
    assert m.llamadas["aviso"] == []
    assert reg(sa)["items"]["ACCOUNTS-API-77"]["digest"] == "pendiente"


# ---------------------------------------------------------------- --seco

def test_seco_no_escribe_nada(sa, monkeypatch):
    m = mundo_semilla(sa, monkeypatch)
    m.issues = [issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40),
                issue_sentry("CONVERSATIONS-API-Z1", 7000000001, "conversations-api", count=30,
                             titulo="SQLSTATE[42S02]: Base table or view not found")]
    m.etiqueta = False
    sa.pasada(m, seco=True)
    assert not sa.REG_F.exists() and not sa.ENC_DIR.exists()
    assert m.escrituras_gh() == [] and m.llamadas["encargo"] == [] and m.llamadas["aviso"] == []
    assert m.llamadas["claude"] == 0
    out = "\n".join(sa._salida)
    assert all(x.startswith("[seco]") for x in sa._salida)
    assert "crearía el issue «[accounts] Saldo de IA (Sentry ACCOUNTS-API-5)»" in out
    assert "lanzaría el encargo" in out and "espera turno" in out
    assert "clasificaría con Claude" in out and "ACCOUNTS-API-77" in out
    assert "resumen para Juan" in out and "Falta EXPORTS_AWS_BUCKET" in out and "CONVERSATIONS-API-Z1" in out


def test_seco_con_clasificar_llama_a_claude_pero_no_escribe(sa):
    m = FakeMundo([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    sa.pasada(m, seco=True, clasificar_en_seco=True)
    assert m.llamadas["claude"] == 1 and m.escrituras_gh() == [] and not sa.REG_F.exists()
    assert any("crearía el issue «[accounts] Algo falla en accounts" in x for x in sa._salida)


def test_sin_host_ni_sql_de_laravel(sa):
    t = sa.limpio("QueryException: SQLSTATE[HY000]: 1366 Incorrect integer value (Connection: mysql, Host: db.cluster-x.rds."
                  "amazonaws.com, Port: 3306, Database: vapor, SQL: update `contacts` set `phone` = CO.17981 where id = 5)")
    assert "rds.amazonaws.com" not in t and "update" not in t and t.endswith("(…)")


def test_plantilla_usa_el_aws_de_hermes(sa):
    assert "--profile funnelchat" not in sa.PLANTILLA_ENCARGO and "aws logs" in sa.PLANTILLA_ENCARGO
