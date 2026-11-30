"""26-nov (Juan: «sí, aplica a, b, c y d»), lo que mostró la revisión del 26-nov:

a. Relanzar no hacía nada: la clave del encargo repetía la del encargo viejo y encargo.py devolvía ese (ya terminado).
b. Un encargo que terminaba sin PR dejaba el issue abierto y el item en «encargo» para siempre.
c. La caída del 23-nov (deploy sin APP_KEY) fueron 28 issues nuevos de conversations en 33 min y ~17 encargos.
d. Lo de importancia baja «para Juan» no salía en el resumen ni se trabajaba.

Usa los dobles de test_sentry_activo.py (misma carpeta). SENTRY_ACTIVO=<ruta> para probar una copia.
"""
import json

import pytest

from test_sentry_activo import FakeAM, FakeMundo, T0, iso, issue_sentry, reg, sa  # noqa: F401  (sa es el fixture)

CONV = {"tipo": "codigo", "app": "conversations", "archivo": "", "resumen": "500 en varias pantallas de conversations",
        "por_que": "-", "importancia": "alta"}
ACC = {"tipo": "codigo", "app": "accounts", "archivo": "", "resumen": "Algo falla en accounts", "por_que": "-",
       "importancia": "media"}
BAJA = {"tipo": "infra", "app": "accounts", "archivo": "", "resumen": "Un job lento de accounts", "por_que": "-",
        "importancia": "baja"}
G500 = "AxiosError: Request failed with status code 500"


class Mundo26(FakeMundo):
    """GitHub con issue view/close/reopen y pr view, y encargo.py que devuelve el encargo existente con la misma clave."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.vinculos = {}      # issue -> [PRs que lo cierran al mergearse]
        self.estado_pr = {}     # pr -> OPEN | MERGED | CLOSED
        self.cerrados = []      # (issue, comentario, razón)
        self.reabiertos = []
        self.viejo = None       # si está, encargo.py devuelve este encargo para cualquier clave

    def _issue(self, n):
        return next(x for x in self.propios if x["number"] == int(n))

    def gh(self, *a, timeout=120):
        if a[:2] == ("issue", "view"):
            campos = a[a.index("--json") + 1]
            if "closedByPullRequestsReferences" in campos:
                return json.dumps({"closedByPullRequestsReferences": [{"number": p} for p in self.vinculos.get(int(a[2]), [])]})
            e = self._issue(a[2])
            return json.dumps({"state": e["state"], "closedAt": e["closedAt"]})
        if a[:2] == ("pr", "view"):
            n = int(a[2])
            return json.dumps({"number": n, "state": self.estado_pr.get(n, "OPEN"), "mergeCommit": None, "files": []})
        if a[:2] == ("issue", "close"):
            e = self._issue(a[2])
            e["state"], e["closedAt"] = "CLOSED", iso(self.t)
            self.cerrados.append((int(a[2]), a[a.index("--comment") + 1], a[a.index("--reason") + 1] if "--reason" in a else None))
            return ""
        if a[:2] == ("issue", "reopen"):
            e = self._issue(a[2])
            e["state"], e["closedAt"] = "OPEN", None
            self.reabiertos.append(int(a[2]))
            return ""
        return super().gh(*a, timeout=timeout)

    def encargo_nuevo(self, titulo, archivo, para, quien, clave):
        if self.viejo:
            return self.viejo
        for eid, inf in self.info.items():   # como encargo.py: la misma clave no se lanza dos veces
            if inf.get("clave") == clave:
                return eid
        return super().encargo_nuevo(titulo, archivo, para, quien, clave)

    def sentry(self, path, **p):
        q = p.get("query") or ""
        if "lastSeen:+" in q:   # el barrido: solo lo que lleva N días sin eventos
            import calendar
            import re
            import time
            dias = int(re.search(r"lastSeen:\+(\d+)d", q).group(1))
            self.llamadas["sentry"] += 1
            return [i for i in self.issues
                    if calendar.timegm(time.strptime(i["lastSeen"], "%Y-%m-%dT%H:%M:%SZ")) < self.t - dias * 86400]
        return super().sentry(path, **p)

    def en_sentry(self, gid, ultimo, n24=1):
        self.detalles[str(gid)] = {"lastSeen": iso(ultimo), "stats": {"24h": [[int(ultimo), n24]]}}


@pytest.fixture
def s26(sa, tmp_path, monkeypatch):
    monkeypatch.setattr(sa, "CLON", tmp_path / "repos" / "Funnelchat")   # sin git del clon real
    return sa


def item_reg(sa, k):
    return reg(sa)["items"][k]


def editar_reg(sa, k, **campos):
    r = reg(sa)
    r["items"][k].update(campos)
    sa.REG_F.write_text(json.dumps(r))


# ---------------------------------------------------------------- a. relanzar de verdad

def test_relanzar_sale_con_clave_nueva_y_encargo_nuevo(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    sa.pasada(m)
    [enc] = m.llamadas["encargo"]
    [iss] = m.creados()
    n = iss["number"]
    m.estados[enc["id"]] = "terminado"
    iss["state"], iss["closedAt"] = "CLOSED", iso(T0 + 600)
    m.t = T0 + 3 * 3600
    m.en_sentry(7000000077, m.t - 60, 5)   # sigue más de 1 h después del cierre
    sa.pasada(m)
    assert m.reabiertos == [n]
    assert len(m.llamadas["encargo"]) == 2, sa._salida
    nuevo = m.llamadas["encargo"][1]
    assert nuevo["clave"] == f"sentry:ACCOUNTS-API-77:{n}:r1" and nuevo["id"] != enc["id"]
    assert f"Reapareció después de cerrar #{n}" in nuevo["texto"]
    x = item_reg(sa, "ACCOUNTS-API-77")
    assert x["estado"] == "encargo" and x["encargo"] == nuevo["id"] and x["relanzado_at"] == m.t


def test_encargo_que_ya_existia_no_cuenta_como_lanzado(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    sa.pasada(m)
    [enc] = m.llamadas["encargo"]
    [iss] = m.creados()
    m.estados[enc["id"]] = "terminado"
    iss["state"], iss["closedAt"] = "CLOSED", iso(T0 + 600)
    m.t = T0 + 3 * 3600
    m.en_sentry(7000000077, m.t - 60, 5)
    m.viejo = enc["id"]   # encargo.py devuelve el encargo viejo (la trampa de antes del 26-nov)
    sa.pasada(m)
    x = item_reg(sa, "ACCOUNTS-API-77")
    assert x["estado"] == "juan" and "ya existía" in x["motivo"] and enc["id"] in x["motivo"]
    assert any("ya existía" in t for t, _ in m.llamadas["aviso"])   # a las 17 UTC sale en el resumen, con el motivo
    assert reg(sa)["dia"]["encargos"] == 1   # no suma al tope del día
    assert len(m.llamadas["encargo"]) == 1


def _relanzamiento_perdido(sa, m, ultimo):
    """El estado que dejó el bug del 24-nov: issue reabierto, item en «encargo» con el encargo viejo ya terminado."""
    sa.pasada(m)
    [enc] = m.llamadas["encargo"]
    [iss] = m.creados()
    m.estados[enc["id"]] = "terminado"
    m.t = T0 + 2 * 86400
    editar_reg(sa, "ACCOUNTS-API-77", relanzamientos=1, relanzado_at=T0 + 86400, reaparecio=[iss["number"]])
    m.en_sentry(7000000077, ultimo, 3)
    return enc, iss


def test_relanzamiento_perdido_vuelve_a_la_cola(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    enc, iss = _relanzamiento_perdido(sa, m, ultimo=T0 + 2 * 86400 - 300)   # sigue fallando
    sa.pasada(m)
    assert len(m.llamadas["encargo"]) == 2, sa._salida
    assert m.llamadas["encargo"][1]["clave"] == f"sentry:ACCOUNTS-API-77:{iss['number']}:r1"
    assert item_reg(sa, "ACCOUNTS-API-77")["estado"] == "encargo" and not m.cerrados


def test_relanzamiento_perdido_que_ya_callo_se_cierra(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    enc, iss = _relanzamiento_perdido(sa, m, ultimo=T0 + 86400 - 600)   # nada en las últimas 25 h
    sa.pasada(m)
    assert len(m.llamadas["encargo"]) == 1
    [(n, com, razon)] = m.cerrados
    assert n == iss["number"] and "no registra el error desde" in com


# ---------------------------------------------------------------- b. encargo sin PR: se cierra el issue

def _con_entrega(sa, m, texto, prs=None, ultimo=T0 - 2 * 86400):
    sa.pasada(m)
    [enc] = m.llamadas["encargo"]
    [iss] = m.creados()
    m.estados[enc["id"]] = "terminado"
    m.entregas[enc["id"]] = {"texto": texto, "archivos": [], **({"prs": prs} if prs else {})}
    m.en_sentry(7000000077, ultimo, 0)
    m.t = T0 + 3600
    return enc, iss


def test_encargo_sin_pr_cierra_el_issue_y_despues_se_resuelve(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40, ultimo=T0 - 2 * 86400)])
    enc, iss = _con_entrega(sa, m, "Juan, revisé el issue: no abrí PR porque fue la caída del 23-nov (deploy sin APP_KEY). "
                                   "La clienta 573001234567 ya no lo ve.")
    sa.pasada(m)
    [(n, com, razon)] = m.cerrados
    assert n == iss["number"] and razon == "not planned"
    assert "caída del 23-nov" in com and "573001234567" not in com and "terminó sin un PR" in com
    x = item_reg(sa, "ACCOUNTS-API-77")
    assert x["cerrado_sin_pr"] == m.t and x["estado"] == "encargo"
    m.t += 2 * 3600
    sa.pasada(m)   # sin token: queda anotado
    assert m.resueltos == [] and item_reg(sa, "ACCOUNTS-API-77")["estado"] == "encargo"
    m.token = True
    m.t += 600
    sa.pasada(m)   # sin PR y 24 h sin eventos: no espera otras 24 h desde el cierre
    assert m.resueltos == ["7000000077"]
    assert item_reg(sa, "ACCOUNTS-API-77")["estado"] == "resuelto"
    assert len(m.cerrados) == 1   # no lo cierra dos veces


def test_encargo_con_pr_abierto_espera_el_merge(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    enc, iss = _con_entrega(sa, m, "PR listo.")
    m.vinculos[iss["number"]] = [901]
    m.estado_pr[901] = "OPEN"
    sa.pasada(m)
    assert m.cerrados == []


def test_encargo_con_pr_abierto_en_la_entrega_espera(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    enc, iss = _con_entrega(sa, m, "PR listo: https://github.com/Funnelchat20/funnelchat/pull/902",
                            prs=[{"clave": "Funnelchat#1", "pr": "https://github.com/Funnelchat20/funnelchat/pull/902"}])
    m.estado_pr[902] = "OPEN"
    sa.pasada(m)
    assert m.cerrados == []
    m.estado_pr[902] = "CLOSED"   # el PR se cerró sin mergear: el issue no puede quedar abierto para siempre
    m.t += 600
    sa.pasada(m)
    assert [c[0] for c in m.cerrados] == [iss["number"]]


def test_encargo_cubierto_por_un_pr_ya_mergeado_se_cierra(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    enc, iss = _con_entrega(sa, m, "Ya está cubierto por el PR https://github.com/Funnelchat20/funnelchat/pull/903, no abrí otro.")
    m.estado_pr[903] = "MERGED"
    sa.pasada(m)
    assert [c[0] for c in m.cerrados] == [iss["number"]]


def test_encargo_corriendo_no_se_toca(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    sa.pasada(m)
    m.t = T0 + 3600
    sa.pasada(m)
    assert m.cerrados == []


# ---------------------------------------------------------------- c. ráfagas: un solo issue y un solo encargo

def rafaga(m, n=5, base=T0 - 3 * 3600, pref="CONVERSATIONS-K", gid0=7000000200, proyecto="conversations", paso=240):
    for k in range(n):
        m.issues.append(issue_sentry(f"{pref}{k}", gid0 + k, proyecto, count=5 + k, titulo=G500, primero=base + k * paso,
                                     ultimo=base + k * paso + 600, culprit=f"/pantalla-{k}"))


def test_rafaga_va_en_un_solo_issue_y_encargo(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40, primero=T0 - 3 * 3600 + 60)],
                claude=[ACC, CONV])
    rafaga(m, 5)
    sa.pasada(m)
    creados = m.creados()
    assert len(creados) == 2, sa._salida   # la ráfaga y el de accounts (otra app: aparte)
    iss = next(i for i in creados if i["title"].startswith("[conversations]"))
    assert "y 4 más" in iss["title"]
    assert all(f"CONVERSATIONS-K{k}" in iss["body"] for k in range(5)) and "ráfaga" in iss["body"].lower()
    encs = [e for e in m.llamadas["encargo"] if "CONVERSATIONS" in e["clave"]]
    assert len(encs) == 1 and "ráfaga" in encs[0]["texto"].lower() and "causa común" in encs[0]["texto"]
    assert "Ráfaga" in m.ultimo_prompt or "ráfaga" in m.ultimo_prompt   # la clasificación también lo sabe
    items = reg(sa)["items"]
    [cab] = [x for x in items.values() if x.get("rafaga")]
    assert sorted(cab["shorts"]) == [f"CONVERSATIONS-K{k}" for k in range(5)]
    assert cab["shorts"][0] == "CONVERSATIONS-K4"   # la cabeza es la de más eventos
    assert len([k for k in items if k.startswith("CONVERSATIONS")]) == 1
    # uno que nace 10 min después de la última se suma, sin otro issue ni encargo
    m.issues.append(issue_sentry("CONVERSATIONS-K9", 7000000209, "conversations", count=2, titulo=G500,
                                 primero=T0 - 3 * 3600 + 4 * 240 + 600, ultimo=T0 - 3600))
    m.t += 1800
    sa.pasada(m)
    assert len(m.creados()) == 2 and len(m.llamadas["encargo"]) == 2
    assert "CONVERSATIONS-K9" in item_reg(sa, cab["clave"])["shorts"]


def test_dos_que_nacen_juntos_no_son_rafaga(s26):
    sa = s26
    m = Mundo26([], claude=[CONV, CONV])
    rafaga(m, 2)
    sa.pasada(m)
    assert len(m.creados()) == 2
    assert not [x for x in reg(sa)["items"].values() if x.get("rafaga")]


def test_rafaga_no_junta_lo_viejo_ni_lo_espaciado(s26):
    sa = s26
    m = Mundo26([], claude=[CONV] * 6)
    rafaga(m, 3, base=T0 - 5 * 86400)                                   # nacieron hace 5 días: no es una ráfaga nueva
    rafaga(m, 3, pref="CONVERSATIONS-M", gid0=7000000300, paso=3600)    # una por hora
    sa.pasada(m)
    assert not [x for x in reg(sa)["items"].values() if x.get("rafaga")]


def test_rafaga_cerrada_separa_lo_que_sigue(s26):
    sa = s26
    m = Mundo26([], claude=[CONV, {**CONV, "resumen": "El 500 de la pantalla 2"}])
    rafaga(m, 4)
    sa.pasada(m)
    [iss] = m.creados()
    [enc] = m.llamadas["encargo"]
    m.encargos_.append((enc["id"], "terminado", enc["texto"]))   # su ENCARGO.md nombra a todos los de la ráfaga
    m.estados[enc["id"]] = "terminado"
    m.entregas[enc["id"]] = {"texto": "Fue la caída del deploy de las 11:00; no abrí PR.", "archivos": []}
    for k in range(4):
        m.en_sentry(7000000200 + k, T0 - 2 * 3600)
    m.t = T0 + 3600
    sa.pasada(m)
    assert [c[0] for c in m.cerrados] == [iss["number"]]
    # 3 h después del cierre, K2 sigue; el resto calló
    m.t = T0 + 4 * 3600
    m.en_sentry(7000000202, m.t - 60, 3)
    m.issues[2] = issue_sentry("CONVERSATIONS-K2", 7000000202, "conversations", count=3, titulo=G500,
                               primero=T0 - 3 * 3600 + 2 * 240, ultimo=m.t - 60, culprit="/pantalla-2")
    m.token = True
    sa.pasada(m)
    cab = item_reg(sa, "CONVERSATIONS-K3")
    assert "CONVERSATIONS-K2" not in cab["shorts"] and cab["estado"] == "encargo"
    assert m.reabiertos == []   # la ráfaga no se relanza entera
    assert len(m.creados()) == 2, sa._salida   # K2 sale aparte: su propio issue y su encargo
    nuevo = m.creados()[1]
    assert "CONVERSATIONS-K2" in nuevo["title"] and f"Reapareció después de cerrar #{iss['number']}" in nuevo["body"]
    assert len(m.llamadas["encargo"]) == 2
    # al día siguiente, lo que calló de la ráfaga se resuelve en Sentry; K2 no
    m.t = T0 + 30 * 3600
    m.en_sentry(7000000202, m.t - 60, 3)
    sa.pasada(m)
    assert sorted(m.resueltos) == ["7000000200", "7000000201", "7000000203"]
    assert item_reg(sa, "CONVERSATIONS-K3")["estado"] == "resuelto"


# ---------------------------------------------------------------- d. lo de importancia baja

def test_baja_callada_7_dias_se_resuelve(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)], claude=[BAJA])
    sa.pasada(m)
    assert item_reg(sa, "ACCOUNTS-API-77")["estado"] == "juan"
    m.issues = []
    m.en_sentry(7000000077, T0 - 8 * 86400)
    m.t = T0 + 3600
    sa.pasada(m)   # sin token: queda y lo dice
    assert m.resueltos == [] and item_reg(sa, "ACCOUNTS-API-77")["estado"] == "juan"
    assert any("importancia baja" in l and "token" in l for l in sa._salida)
    m.token = True
    m.t += 13 * 3600
    sa.pasada(m)
    assert m.resueltos == ["7000000077"] and item_reg(sa, "ACCOUNTS-API-77")["estado"] == "resuelto"


def test_baja_que_sigue_va_a_encargo_cuando_sobra_cupo(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40, titulo="RuntimeException: job X")],
                claude=[BAJA])
    sa.pasada(m)
    assert not m.creados() and not m.llamadas["encargo"]   # sin datos de Sentry todavía: no decide nada
    m.en_sentry(7000000077, T0 + 3000, 12)
    m.t = T0 + 3600
    sa.pasada(m)
    [iss] = m.creados()
    [enc] = m.llamadas["encargo"]
    assert iss["title"].startswith("[accounts] Un job lento de accounts")
    x = item_reg(sa, "ACCOUNTS-API-77")
    assert x["estado"] == "encargo" and x["baja_encargo"] == m.t and x["issue"]["n"] == iss["number"]
    m.t += 3600
    sa.pasada(m)
    assert len(m.llamadas["encargo"]) == 1


def test_baja_de_red_o_timeout_no_va_a_encargo(s26):
    sa = s26
    m = Mundo26([issue_sentry("CHAT-5D", 7000000077, "chat", count=40, titulo="AxiosError: timeout of 60000ms exceeded")],
                claude=[{**BAJA, "app": "conversations"}])
    sa.pasada(m)
    m.en_sentry(7000000077, T0 + 3000, 12)
    m.t = T0 + 3600
    sa.pasada(m)
    assert not m.creados() and not m.llamadas["encargo"]


def test_baja_espera_si_hay_cola(s26):
    """Con encargos esperando en la cola (acá, de una app en pausa) lo de importancia baja no pasa adelante."""
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40, titulo="RuntimeException: job X"),
                 issue_sentry("COMMUNITIES-API-55", 7000000055, "communities-api", count=30, titulo="RuntimeException: otra")],
                claude=[BAJA, {**ACC, "app": "communities", "resumen": "Algo de communities"}],
                am=FakeAM(communities="pausa:monorepo-off"))
    sa.pasada(m)
    assert reg(sa)["items"]["COMMUNITIES-API-55"]["estado"] == "issue_encargo_pendiente"
    m.en_sentry(7000000077, T0 + 3000, 12)
    m.t = T0 + 3600
    sa.pasada(m)
    assert not [i for i in m.creados() if "job lento" in i["title"]] and not m.llamadas["encargo"]


def test_juan_que_agoto_los_relanzamientos_va_al_resumen_aunque_sea_baja(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)], claude=[BAJA])
    sa.pasada(m)
    editar_reg(sa, "ACCOUNTS-API-77", relanzamientos=2, motivo="sigue en Sentry después de 3 arreglos de #1")
    m.t = T0 + 86400
    sa.pasada(m)
    assert any("Un job lento de accounts" in t for t, _ in m.llamadas["aviso"])


def test_red_que_sigue_despues_de_cerrar_sin_pr_queda_como_ruido(s26):
    """Un timeout del navegador que el encargo miró sin encontrar causa no se vuelve a encargar: se apaga en los fronts."""
    sa = s26
    m = Mundo26([issue_sentry("CHAT-52", 7000000077, "chat", count=40, titulo="AxiosError: timeout of 60000ms exceeded",
                              ultimo=T0 - 2 * 86400)], claude=[{**CONV, "importancia": "media"}])
    sa.pasada(m)
    [enc] = m.llamadas["encargo"]
    [iss] = m.creados()
    m.estados[enc["id"]] = "terminado"
    m.entregas[enc["id"]] = {"texto": "No abrí PR: es un corte de red del cliente.", "archivos": []}
    m.en_sentry(7000000077, T0 - 2 * 86400, 0)
    m.t = T0 + 3600
    sa.pasada(m)
    assert [c[0] for c in m.cerrados] == [iss["number"]]
    m.t = T0 + 4 * 3600
    m.en_sentry(7000000077, m.t - 60, 4)   # el navegador sigue cortando
    sa.pasada(m)
    x = item_reg(sa, "CHAT-52")
    assert x["estado"] == "ruido" and "se apaga en los fronts" in x["motivo"]
    assert m.reabiertos == [] and len(m.llamadas["encargo"]) == 1
