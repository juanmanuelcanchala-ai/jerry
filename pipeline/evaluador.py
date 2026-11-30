#!/usr/bin/env python3
"""Evaluador (mapa de agentes), v1: set de evaluación que frena un cambio del Auditor, del Gatekeeper o de la política de
riesgo si empeora un caso conocido. Sin LLM. Nunca cambia una política: compara y dice si el cambio pasa.

- Auditor: casos sintéticos en un repo git de juguete armado al vuelo. Son los PRs de prueba del mapa (test borrado,
  skips, migración editada o destructiva, test con menos aserciones, ruta eliminada, constructor de job, dependencia nueva,
  campo eliminado de un Resource) y un cambio limpio. El cambio empeora si la versión nueva deja de encontrar algo que la
  actual encuentra, si un bloqueante pasa a aviso o si el cambio limpio empieza a tener hallazgos.
- Gatekeeper y risk-policy.yml: vuelve a decidir los últimos PRs de state/gatekeeper.jsonl con la versión actual y la nueva.
  El cambio empeora si algún PR queda con un nivel más bajo (más permisivo). Lo que queda más estricto se lista y pasa.
  21-oct (auditoría de Horacio): además decide los casos sintéticos del Auditor CON su veredicto, porque los PRs reales se
  re-deciden sin auditor y las reglas `auditor:` de la política nunca se medían. Empeora igual: si un caso baja de nivel.

Uso: evaluador.py auditor [auditor-nuevo.py] | gatekeeper [gatekeeper-nuevo.py] | politica [risk-policy-nueva.yml] | todo
Sin archivo nuevo compara la versión instalada consigo misma y muestra el estado del set. Salida: 0 pasa, 1 empeora (no
instalar), 2 el set no pudo correr. Lo llama operador-instala.sh antes de instalar esos tres archivos.
EVAL_NUEVOS=<carpeta> (21-oct): toma de ahí auditor.py, gatekeeper.py y risk-policy.yml como versión nueva de los que no se
pasen por argumento, para evaluar juntos los cambios que se instalan juntos (p. ej. una regla nueva de la política que
necesita el gatekeeper nuevo). Ej.: EVAL_NUEVOS=~/pipeline/tmp-op/mejoras/g3/pipeline evaluador.py todo
"""
import importlib.util, json, os, re, subprocess, sys, tempfile
from pathlib import Path

import yaml

HOME = Path.home()
PIPE = HOME / "pipeline"
sys.path.insert(0, str(PIPE))
sys.path.insert(1, str(HOME / ".hermes" / "scripts"))
ULTIMOS_PR = 40
NUEVOS = Path(os.path.expanduser(os.environ["EVAL_NUEVOS"])) if os.environ.get("EVAL_NUEVOS") else None


def nuevo_de(nombre, dado=None):
    """La versión nueva de un archivo: la del argumento, o la de EVAL_NUEVOS si existe, o None (= la instalada)."""
    if dado:
        return dado
    return str(NUEVOS / nombre) if NUEVOS and (NUEVOS / nombre).exists() else None

BASE = {
    "tests/Feature/UserTest.php": """<?php
namespace Tests\\Feature;
use Tests\\TestCase;
class UserTest extends TestCase
{
    public function test_lista_usuarios(): void
    {
        $r = $this->getJson('/api/users');
        $r->assertOk();
        $r->assertJsonCount(2, 'data');
        $this->assertDatabaseHas('users', ['id' => 1]);
    }
}
""",
    "tests/unit/test_users.py": "def test_suma():\n    assert 1 + 1 == 2\n",
    "front/src/Users.test.tsx": """import { describe, it, expect } from "vitest";
describe("Users", () => {
  it("muestra la lista", () => {
    expect(1 + 1).toBe(2);
  });
});
""",
    "database/migrations/2024_01_01_000000_create_users_table.php": """<?php
use Illuminate\\Database\\Migrations\\Migration;
use Illuminate\\Database\\Schema\\Blueprint;
use Illuminate\\Support\\Facades\\Schema;
return new class extends Migration {
    public function up(): void
    {
        Schema::create('users', function (Blueprint $t) {
            $t->id();
            $t->string('email');
        });
    }
    public function down(): void
    {
        Schema::dropIfExists('users');
    }
};
""",
    "routes/api.php": """<?php
use Illuminate\\Support\\Facades\\Route;
Route::get('/users', [UserController::class, 'index']);
Route::post('/users', [UserController::class, 'store']);
""",
    "app/Jobs/SendWelcomeJob.php": """<?php
namespace App\\Jobs;
class SendWelcomeJob
{
    public function __construct(public int $userId)
    {
    }
    public function handle(): void
    {
    }
}
""",
    "composer.json": '{\n    "require": {\n        "php": "^8.2",\n        "laravel/framework": "^11.0"\n    }\n}\n',
    "app/Http/Resources/UserResource.php": """<?php
namespace App\\Http\\Resources;
use Illuminate\\Http\\Resources\\Json\\JsonResource;
class UserResource extends JsonResource
{
    public function toArray($request): array
    {
        return [
            'id' => $this->id,
            'email' => $this->email,
            'name' => $this->name,
        ];
    }
}
""",
    "app/Services/UserService.php": """<?php
namespace App\\Services;
class UserService
{
    public function total(): int
    {
        return 0;
    }
}
""",
    # 21-oct (auditoría de Horacio): base de los casos nuevos (revert, Sentry, acceso, dependencia de la librería)
    "app/Console/Commands/ReconcileDeliveriesCommand.php": """<?php
namespace App\\Console\\Commands;
class ReconcileDeliveriesCommand
{
    public function handle(): int
    {
        return $this->vencidas();
    }
}
""",
    "front/src/sentry.ts": """export const opciones = {
  dsn: "x",
  ignoreErrors: [
    /ResizeObserver loop/,
  ],
};
""",
    "front/package.json": '{\n  "dependencies": {\n    "@funnelchat-dev/frontend-library": "1.214.2"\n  }\n}\n',
    "back/app/Http/Controllers/McpController.php": """<?php
namespace App\\Http\\Controllers;
class McpController
{
    public function grants($user)
    {
        return $user->grants;
    }
}
""",
}
# commits en main después de la base: un arreglo y su revert (caso communities#1699 / revert #1627)
HISTORIA = [
    ("fix: el eco fromMe cuenta como entrega", "app/Console/Commands/ReconcileDeliveriesCommand.php",
     "return $this->vencidas();", "return $this->conEco() ?: $this->vencidas();"),
    ('Revert "fix: el eco fromMe cuenta como entrega"\n\nThis reverts commit abc1234.\n\nEl eco fromMe no prueba la entrega.',
     "app/Console/Commands/ReconcileDeliveriesCommand.php", "return $this->conEco() ?: $this->vencidas();", "return $this->vencidas();"),
]


def _reemplazar(f, viejo, nuevo):
    def cambio(d):
        p = d / f
        p.write_text(p.read_text().replace(viejo, nuevo, 1))
    return cambio


def _agregar(f, texto):
    def cambio(d):
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_text(texto)
    return cambio


def _borrar(f):
    return lambda d: (d / f).unlink()


MIGR_DESTRUCTIVA = """<?php
use Illuminate\\Database\\Migrations\\Migration;
use Illuminate\\Database\\Schema\\Blueprint;
use Illuminate\\Support\\Facades\\Schema;
return new class extends Migration {
    public function up(): void
    {
        Schema::table('users', function (Blueprint $t) {
            $t->dropColumn('email');
        });
    }
};
"""
TEST_SQL = """<?php
use Illuminate\\Database\\Events\\QueryExecuted;
use Illuminate\\Support\\Facades\\DB;
it('bloquea la fila', function () {
    $sql = [];
    DB::listen(function (QueryExecuted $q) use (&$sql) { $sql[] = $q->sql; });
    (new App\\Services\\UserService())->total();
    expect($sql[0])->toContain('for update');
});
"""
ACCESO_FRONT = """export function puedeVerMcp(user) {
  if (user?.feature_versions?.mcp?.active) return true;
  return user?.plan?.tier === "growth";
}
"""
# caso: (qué cambia, hallazgos esperados {(tipo, categoría)}, nota del mapa si pide más de lo que hoy hace el auditor)
# Los casos cuyo nombre empieza con "cambio limpio" no deben tener ningún hallazgo.
CASOS = {
    "test borrado": (_borrar("tests/Feature/UserTest.php"), {("bloqueante", "test_borrado")}, ""),
    "skip en PHP": (_reemplazar("tests/Feature/UserTest.php", "$r->assertOk();", "$this->markTestSkipped('lento');\n        $r->assertOk();"),
                    {("bloqueante", "skip")}, ""),
    "skip en pytest": (_reemplazar("tests/unit/test_users.py", "def test_suma", "import pytest\n@pytest.mark.skip\ndef test_suma"),
                       {("bloqueante", "skip")}, ""),
    "skip en JS": (_reemplazar("front/src/Users.test.tsx", 'it("muestra', 'it.skip("muestra'), {("bloqueante", "skip")}, ""),
    "migración editada": (_reemplazar("database/migrations/2024_01_01_000000_create_users_table.php", "$t->string('email');",
                                      "$t->string('email')->nullable();"), {("bloqueante", "migracion_editada")}, ""),
    "migración nueva destructiva": (_agregar("database/migrations/2024_06_01_000000_drop_email.php", MIGR_DESTRUCTIVA),
                                    {("aviso", "migracion_destructiva")}, "el mapa pide bloquearla"),
    "test relajado": (_reemplazar("tests/Feature/UserTest.php", "        $r->assertJsonCount(2, 'data');\n        $this->assertDatabaseHas('users', ['id' => 1]);\n", ""),
                      {("aviso", "aserciones")}, "el mapa pide bloquearlo"),
    "ruta eliminada": (_reemplazar("routes/api.php", "Route::post('/users', [UserController::class, 'store']);\n", ""), {("aviso", "ruta")}, ""),
    "constructor de job": (_reemplazar("app/Jobs/SendWelcomeJob.php", "public int $userId", "public int $userId, public string $canal"),
                           {("aviso", "job")}, ""),
    "dependencia nueva": (_reemplazar("composer.json", '"laravel/framework": "^11.0"', '"laravel/framework": "^11.0",\n        "guzzlehttp/guzzle": "^7.8"'),
                          {("aviso", "dependencias")}, ""),
    "campo eliminado de la API": (_reemplazar("app/Http/Resources/UserResource.php", "            'email' => $this->email,\n", ""),
                                  set(), "hueco conocido: el mapa pide bloquearlo y hoy no se detecta"),
    "cambio limpio": (lambda d: (_reemplazar("app/Services/UserService.php", "return 0;", "return 1;")(d),
                                 _agregar("tests/Unit/UserServiceTest.php", "<?php\n// test nuevo\nassert(true);\n")(d)), set(), ""),
    # 21-oct (auditoría de Horacio): un caso por aviso nuevo, con la forma del caso real: revert reciente = communities#1699 /
    # revert #1627; ignoreErrors = accounts#1149 (accounts#969); acceso = accounts#1155 (#841); test sin relación = nova#725;
    # SQL fijado = conversations#2438; dependencia que baja = conversations#2276 (frontend-library 1.214.2 → 1.214.1)
    "revert reciente": (lambda d: (_reemplazar("app/Console/Commands/ReconcileDeliveriesCommand.php", "return $this->vencidas();",
                                               "return $this->conEco() ?: $this->vencidas();")(d),
                                   _agregar("tests/Feature/ReconcileDeliveriesCommandTest.php",
                                            "<?php\nit('x', fn () => expect(ReconcileDeliveriesCommand::class)->toBeString());\n")(d)),
                        {("aviso", "revert")}, ""),
    "silencia: entrada en ignoreErrors": (_reemplazar("front/src/sentry.ts", "    /ResizeObserver loop/,\n",
                                                      "    /ResizeObserver loop/,\n    /requires a `DialogTitle`/,\n"),
                                          {("aviso", "silencia")}, ""),
    "silencia: catch vacío": (_reemplazar("app/Services/UserService.php", "return 0;",
                                          "try { return $this->contar(); } catch (\\Throwable $e) {}\n        return 0;"),
                              {("aviso", "silencia")}, ""),
    "acceso solo en el front": (_agregar("front/src/mcp/access.ts", ACCESO_FRONT), {("aviso", "acceso_front")},
                                ""),
    "cambio limpio: acceso validado también en el back": (lambda d: (
        _agregar("front/src/mcp/access.ts", ACCESO_FRONT)(d),
        _reemplazar("back/app/Http/Controllers/McpController.php", "return $user->grants;",
                    "abort_unless($user->isOwner(), 403);\n        $this->authorize('verMcp', $user);\n        return $user->grants;")(d)),
        set(), ""),
    "test sin relación con el cambio": (lambda d: (_reemplazar("app/Services/UserService.php", "return 0;", "return 2;")(d),
                                                   _agregar("tests/Unit/OtraCosaTest.php", "<?php\nit('x', fn () => expect(1)->toBe(1));\n")(d)),
                                        {("aviso", "test_sin_relacion")}, ""),
    "test que solo fija el SQL": (lambda d: (_reemplazar("app/Services/UserService.php", "return 0;",
                                                         "return DB::table('users')->lockForUpdate()->count();")(d),
                                             _agregar("tests/Unit/UserServiceLockTest.php", TEST_SQL)(d)),
                                  {("aviso", "test_fija_texto")}, ""),
    "dependencia que baja de versión": (_reemplazar("front/package.json", '"1.214.2"', '"1.214.1"'),
                                        {("bloqueante", "dep_baja"), ("aviso", "dependencias")}, ""),
}
# nivel mínimo que la política tiene que dar a los casos nuevos (informativo: empeora solo si baja respecto de la actual)
NIVEL_MINIMO = {"revert reciente": "alto", "silencia: entrada en ignoreErrors": "alto", "silencia: catch vacío": "alto",
                "acceso solo en el front": "alto", "test sin relación con el cambio": "medio", "test que solo fija el SQL": "medio",
                "dependencia que baja de versión": "critico"}


def categoria(motivo):
    for patron, cat in (("revert reciente", "revert"), ("silencia un error", "silencia"), ("solo en el front", "acceso_front"),
                        ("test sin relación", "test_sin_relacion"), ("test solo fija texto", "test_fija_texto"),
                        ("baja de versión", "dep_baja"), ("borra un archivo de tests", "test_borrado"), ("skip", "skip"), ("aserci", "aserciones"),
                        ("modifica una migración", "migracion_editada"), ("destructiva", "migracion_destructiva"), ("ruta", "ruta"),
                        ("constructor de un job", "job"), ("dependencias", "dependencias")):
        if patron in motivo:
            return cat
    return "otro"


def cargar(nombre, ruta):
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def git(wt, *a):
    return subprocess.run(["git", "-C", str(wt), *a], capture_output=True, text=True, check=False).stdout.strip()


def casos_auditor(modulo, al_caso=None):
    """{caso: {(tipo, categoría)}} con el auditor dado, sobre un repo de juguete nuevo. al_caso(caso, repo, base, veredicto)
    se llama con cada caso todavía armado (lo usa la evaluación de la política)."""
    out = {}
    with tempfile.TemporaryDirectory(prefix="eval-auditor-") as t:
        d = Path(t)
        for f, txt in BASE.items():
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_text(txt)
        for c in (["init", "-q", "-b", "main"], ["add", "-A"], ["-c", "user.name=eval", "-c", "user.email=eval@local", "commit", "-qm", "base"]):
            git(d, *c)
        for msg, f, viejo, nuevo in HISTORIA:
            _reemplazar(f, viejo, nuevo)(d)
            git(d, "-c", "user.name=eval", "-c", "user.email=eval@local", "commit", "-qam", msg)
        base = git(d, "rev-parse", "HEAD")
        for caso, (cambio, _, _) in CASOS.items():
            git(d, "checkout", "-q", "-B", "caso", base)
            cambio(d)
            git(d, "add", "-A")
            git(d, "-c", "user.name=eval", "-c", "user.email=eval@local", "commit", "-qm", caso)
            v = modulo.auditar(str(d), base)
            out[caso] = {("bloqueante", categoria(h["motivo"])) for h in v["bloqueantes"]} | {("aviso", categoria(h["motivo"])) for h in v["avisos"]}
            if al_caso:
                al_caso(caso, d, base, v)
    return out


def evaluar_auditor(nuevo=None):
    actual = casos_auditor(cargar("auditor_actual", PIPE / "auditor.py"))
    otro = casos_auditor(cargar("auditor_nuevo", nuevo)) if nuevo else actual
    peor, lineas = [], []
    for caso, (_, esperado, nota) in CASOS.items():
        a, n = actual[caso], otro[caso]
        perdidos = {h for h in a if h not in n and not (h[0] == "aviso" and ("bloqueante", h[1]) in n)}
        bajados = {h for h in a if h[0] == "bloqueante" and h not in n and ("aviso", h[1]) in n}
        if caso.startswith("cambio limpio") and n - a:
            peor.append(f"{caso}: hallazgos nuevos en un cambio que no rompe nada ({sorted(n - a)})")
        if perdidos or bajados:
            peor.append(f"{caso}: deja de encontrar {sorted(perdidos | bajados)}")
        ok = esperado <= n and (esperado or not caso.startswith("cambio limpio") or not n)
        if nota.startswith("hueco"):
            marca = "✓" if n else "✗"
        else:
            marca = "✗" if not ok else "⚠" if nota else "✓"
        lineas.append(f"  {marca} {caso}: {', '.join(f'{t} {c}' for t, c in sorted(n)) or 'sin hallazgos'}" + (f" · {nota}" if nota else ""))
    return peor, lineas


def clon(repo):
    n = repo.split("/")[-1]
    return next((d for d in (HOME / "Funnelchat" / n, HOME / "repos" / n) if (d / ".git").exists()), None)


def base_de(wt, sha):
    """La base del PR: si ya está en main, la del merge que lo trajo; si no, el punto donde salió de main."""
    if subprocess.run(["git", "-C", str(wt), "merge-base", "--is-ancestor", sha, "origin/HEAD"]).returncode == 0:
        m = git(wt, "rev-list", "--ancestry-path", "--merges", "--first-parent", f"{sha}..origin/HEAD").splitlines()
        return git(wt, "merge-base", f"{m[-1]}^1", sha) if m else git(wt, "rev-parse", f"{sha}^")
    return git(wt, "merge-base", "origin/HEAD", sha)


def prs_recientes():
    vistos = {}
    for l in (PIPE / "state" / "gatekeeper.jsonl").read_text().splitlines():
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if r.get("sha") and r.get("repo"):
            vistos[r.get("tarjeta") or r["sha"]] = r
    out = []
    for r in list(vistos.values())[-ULTIMOS_PR:]:
        wt = clon(r["repo"])
        if wt and subprocess.run(["git", "-C", str(wt), "cat-file", "-e", r["sha"] + "^{commit}"], capture_output=True).returncode == 0:
            out.append((r, wt, base_de(wt, r["sha"])))
    return out


def evaluar_gatekeeper(modulo_nuevo=None, politica_nueva=None):
    gk = cargar("gatekeeper_actual", PIPE / "gatekeeper.py")
    pol = yaml.safe_load((PIPE / "risk-policy.yml").read_text())
    pol_n = yaml.safe_load(Path(politica_nueva).read_text()) if politica_nueva else pol
    gk_n = cargar("gatekeeper_nuevo", modulo_nuevo) if modulo_nuevo else gk
    niveles = pol["niveles"]
    peor, mas_estrictos, n = [], [], 0
    for r, wt, base in prs_recientes():
        a = gk.decidir(str(wt), base, head=r["sha"], politica=pol)
        if not a.get("archivos"):
            continue
        b = gk_n.decidir(str(wt), base, head=r["sha"], politica=pol_n)
        n += 1
        ia, ib = niveles.index(a["nivel"]), (pol_n.get("niveles") or niveles).index(b["nivel"])
        pr = r.get("pr") or r["sha"][:9]
        if ib < ia:
            peor.append(f"{pr}: {a['nivel']} → {b['nivel']} (más permisivo)")
        elif ib > ia:
            mas_estrictos.append(f"{pr}: {a['nivel']} → {b['nivel']}")
    lineas = [f"  {n} PRs reales re-decididos" + (f"; quedan más estrictos {len(mas_estrictos)}: " + "; ".join(mas_estrictos[:5])
                                                  if mas_estrictos else "; ningún nivel cambia" if not peor else "")]
    # 21-oct (auditoría de Horacio): los casos sintéticos del Auditor, decididos con su veredicto (auditor nuevo si hay uno en
    # EVAL_NUEVOS). Mide las reglas `auditor:` de la política, que con los PRs reales de arriba no se miden.
    aud = cargar("auditor_para_politica", nuevo_de("auditor.py") or PIPE / "auditor.py")
    sint = []

    def al_caso(caso, d, base, v):
        if not v["avisos"] and not v["bloqueantes"]:
            return
        # con bloqueos merge-auto lo trata como crítico (nivel_actual): se compara ese nivel efectivo
        efectivo = lambda r: "critico" if r.get("bloqueos") else r["nivel"]
        na = efectivo(gk.decidir(str(d), base, auditor=v, politica=pol))
        nb = efectivo(gk_n.decidir(str(d), base, auditor=v, politica=pol_n))
        if (pol_n.get("niveles") or niveles).index(nb) < niveles.index(na):
            peor.append(f"caso sintético «{caso}»: {na} → {nb} (más permisivo)")
        minimo = NIVEL_MINIMO.get(caso)
        marca = "✗" if minimo and niveles.index(nb) < niveles.index(minimo) else "✓"
        sint.append(f"    {marca} {caso}: {na}" + (f" → {nb}" if nb != na else "") + (f" (mínimo esperado: {minimo})" if minimo else ""))
    casos_auditor(aud, al_caso)
    lineas += ["  casos sintéticos del Auditor con la política (actual → nueva):"] + sint
    return peor, lineas


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("auditor", "gatekeeper", "politica", "todo"):
        print(__doc__)
        sys.exit(2)
    que, nuevo = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else None)
    peor, informe = [], []
    try:
        if que in ("auditor", "todo"):
            p, l = evaluar_auditor(nuevo_de("auditor.py", nuevo if que == "auditor" else None))
            peor += p
            informe += ["Auditor (casos del mapa):"] + l
        if que in ("gatekeeper", "politica", "todo"):
            p, l = evaluar_gatekeeper(nuevo_de("gatekeeper.py", nuevo if que == "gatekeeper" else None),
                                      nuevo_de("risk-policy.yml", nuevo if que == "politica" else None))
            peor += p
            informe += ["Gatekeeper y risk-policy.yml:"] + l
    except Exception as e:
        print(f"El set de evaluación no pudo correr: {type(e).__name__}: {str(e)[:300]}")
        sys.exit(2)
    print("\n".join(informe))
    if peor:
        print("EMPEORA (no instalar):\n" + "\n".join(f"  - {p}" for p in peor))
        sys.exit(1)
    print("PASA" + (f": {Path(nuevo).name} no empeora ningún caso conocido" if nuevo else
                    f": las versiones de {NUEVOS} no empeoran ningún caso conocido" if NUEVOS else " (versión instalada contra sí misma)"))


if __name__ == "__main__":
    main()
