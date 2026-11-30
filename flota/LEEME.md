# Flota de agentes en Instabox

Con `flota` se lanzan muchos agentes de Claude Code a la vez, **uno por máquina de Instabox**. Cada máquina sale del
snapshot de su app y cada agente trabaja su tarea sin supervisión:

1. Reserva cupo en una de las cuentas de la organización (claude-reservas).
2. Hace la tarea con el método de la casa (test primero, cambio mínimo, suite, revisión propia).
3. Un verificador independiente, en la misma máquina, intenta refutar el resultado.
4. Si el verificador pide correcciones y se pueden hacer sin una persona, corre otra ronda.
5. Deja la entrega (resultado, informe, parche y chequeos) y apaga la máquina.

Nada sale a GitHub. Los PRs los abre después una persona o Hermes, con los parches recogidos.

## En 5 comandos

```bash
cd ~/Programacion/FunnelChat/instabox-flota
./flota lanzar mi-lote.json        # crea las máquinas, sube la tarea y arranca los agentes (~10 s por máquina, en paralelo)
./flota estado mi-lote             # cómo va cada tarea: fase, ronda, resultado, veredicto, minutos, cuentas
./flota recoger mi-lote            # baja la entrega a lotes/mi-lote/<id>/recogido/
./flota informe mi-lote            # lotes/mi-lote/INFORME.md: tabla y detalle de cada tarea
./flota borrar mi-lote --si        # borra las máquinas (lo recogido queda; igual se borran solas a las 24 h)
```

Otros comandos:

| Comando | Qué hace |
| --- | --- |
| `./flota lanzar mi-lote.json --seco` | Arma las tareas en `lotes/mi-lote/_seco/` sin crear máquinas, para revisarlas antes. |
| `./flota reintentar mi-lote <id>` | Retoma una tarea pausada (sin cupo, cortada…) en su máquina, desde el paso que faltaba. |
| `./flota lanzar mi-lote.json --solo <id> --rehacer` | Rehace una tarea desde cero en su máquina: la tarea y la rama anteriores quedan guardadas al lado. Sin `--rehacer`, relanzar una tarea ya lanzada con otro TAREA.md se rechaza. |
| `./flota entrar mi-lote <id>` | Abre ssh a la máquina de esa tarea. |
| `./flota parar mi-lote` | Apaga las máquinas del lote. |
| `./flota contexto <issue> <carpeta> [accounts#1917 …]` | Baja solo el contexto de GitHub de un issue. |

Las cuentas de Claude y sus reservas se ven en el panel: https://claude-reservas.example.com/panel (pide contraseña).
También con `./flota reservas`.

## El lote

Un lote es un JSON con la app y la lista de tareas. Ver `plantillas/lote-ejemplo.json`; la prueba real está en
`plantillas/lote-humo.json`.

### Claves del lote

Cada clave de esta tabla vale para todo el lote, y también se puede poner en una tarea para cambiar solo esa. Las
excepciones son `vcpus`, `mem`, `secretos`, `cuentas` y `excluir_cuentas`, que van solo en el lote.

| Clave                                                 | Por defecto           | Qué es                                                                                                                     |
| ----------------------------------------------------- | --------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `lote`                                                | (obligatorio)         | Nombre en minúsculas y guiones. Las máquinas se llaman `<lote>-<id>`.                                                      |
| `app`                                                 | `general`             | `accounts`, `communities`, `conversations` o `general` (sin repo, desde la plantilla `agent-browser`). Ver `./flota apps`. |
| `tipo`                                                | `bug`                 | `bug`, `feat`, `spec`… Cambia la rama por defecto y el tipo de reserva (`flota-<tipo>-hacer`).                             |
| `modelo` / `modelo_verificador`                       | `opus`                | Modelos de Claude Code: `opus`, `sonnet` o un id completo.                                                                 |
| `verificar`                                           | `true`                | Si corre o no el verificador adversarial.                                                                                  |
| `rondas`                                              | `2`                   | Cuántas veces puede volver a hacer la tarea si el verificador la refuta con problemas corregibles.                         |
| `indicaciones_lote` / `indicaciones`                  | —                     | Texto que se agrega a cada TAREA.md (el del lote) o a una sola (el de la tarea).                                           |
| `vcpus` / `mem`                                       | según la app          | Tamaño de las máquinas (Pro: 2/4, 4/8 u 8/16).                                                                             |
| `excluir_cuentas` / `cuentas`                         | —                     | No usar esas cuentas, o usar solo esas. También vale `FLOTA_EXCLUIR_CUENTAS=correo,correo`.                                |
| `estimado_hacer`, `estimado_verificar` (+ `_semanal`) | 4 / 2 % (0,6 / 0,3 %) | Cupo que se reserva por turno. La API aprende el consumo real por tipo.                                                    |
| `max_min_turno`                                       | 150                   | Minutos máximos de un turno.                                                                                               |
| `espera_max_min`                                      | 120                   | Cuánto espera en cola si no hay cuenta con margen.                                                                         |
| `gracia_min`                                          | 20                    | Minutos que la máquina espera antes de apagarse sola.                                                                      |
| `apagar`                                              | `true`                | Si la máquina se apaga sola al terminar.                                                                                   |
| `secretos` | — | Secretos extra de Instabox. Por defecto van `CLAUDE_RESERVAS_KEY`, y `NPM_TOKEN` y `FIREWORKS_API_KEY` si existen. Solo se aceptan esos dos: nada de `all` ni de GitHub, a propósito. |

### Claves de cada tarea

| Clave        | Qué es                                                                                        |
| ------------ | --------------------------------------------------------------------------------------------- |
| `id`         | Corto, en minúsculas.                                                                         |
| `issue`      | Número del issue en `Funnelchat20/Funnelchat`, o en otro repo con `repo_github`.              |
| `tarea`      | Archivo `.md` con la tarea, con ruta relativa al lote.                                        |
| `texto`      | La tarea escrita ahí mismo.                                                                   |
| `archivos`   | Lista de archivos que se copian a `contexto/`.                                                |
| `buscar_prs` | Términos extra para encontrar PRs, por ejemplo `accounts#1917` para el número del repo viejo. |
| `rama`       | La rama. Por defecto `fix-<issue>` en bugs con issue y `flota-<id>` en lo demás.              |
| `sin_github` | `true` para no leer GitHub.                                                                   |
| `traer_ramas` | Rama o lista de ramas del monorepo (por ejemplo `rescate/agente-ventas`) que viajan en el bundle. En la máquina quedan como `origin/<rama>`, para portar trabajo viejo sin GitHub. |

Si una tarea solo trae `issue`, `flota` arma TAREA.md solo. Además baja de GitHub (solo lectura, con tu `gh`), a
`contexto/`:

- el issue con sus comentarios (`issue.md`);
- los PRs que lo citan (`prs.md`);
- el diff de los PRs abiertos (`pr-<n>.diff`).

El agente evalúa un PR abierto antes de rehacer el trabajo. Las máquinas no tienen GitHub: todo lo que necesitan va en
`contexto/`.

### `main` al día sin GitHub

`flota lanzar` hace `git fetch` del monorepo local (`FLOTA_MONOREPO`, por defecto `~/Programacion/FunnelChat/monorepo`).
Con eso arma `main.bundle` con los commits posteriores a la base del snapshot (`apps.json`), unos cientos de KB. En la
máquina, `flota-tarea` trae ese `main`, crea la rama desde él y corre el `*-actualizar` de la app (composer,
migraciones, esquemas ajenos).

## Qué pasa en cada máquina

La máquina se crea así:

- desde `apps.json`;
- con `--secrets CLAUDE_RESERVAS_KEY`;
- sin pausa por inactividad, para no pausarse a mitad de un turno;
- con un tope de minutos corriendo calculado según lo que puede durar la tarea, hasta 23 h (`FLOTA_MAX_RUN_MIN` lo
  cambia);
- con borrado automático a las 24 h;
- con `--meta lote=… tarea=…`.

`flota-tarea` corre en segundo plano y anota cada paso en `~/tarea/estado.json`. Si se corta, `flota reintentar`
retoma desde lo que faltaba.

Lo que la máquina guarda aparte va en `refs/flota/*` del repo, no en la pila de stash:

- los cambios sueltos del snapshot;
- lo que el autor dejó sin commit antes de verificar (se repone al final);
- los restos del verificador.

1. **preparar.** Trae `main` del bundle, crea la rama y deja al día las dependencias.
2. **hacer.** Corre `claude-tarea … -- -p --output-format stream-json --dangerously-skip-permissions` con el prompt
   `capa/prompts/hacer.md`, que trae el método y las reglas, más TAREA.md. El agente deja:
   - `entrega/resultado.json` (formato fijo);
   - `entrega/informe.md`;
   - su bitácora en `avance.md`.

   Si no deja `resultado.json` válido, se le pide en la misma conversación (`--resume`).

3. **entregar**, sin modelo. Arma `cambios.patch`, `commits.txt`, `archivos.txt` y `chequeos.json`. Los chequeos
   revisan:
   - migraciones editadas o nuevas;
   - commits con coautor;
   - cambios sin commit;
   - commits en `main`;
   - archivos sensibles;
   - archivos fuera de la app;
   - si dice «resuelto» sin commits.
4. **verificar.** Otro agente, con `capa/prompts/verificar.md`, intenta refutar el resultado:
   - comprueba que el test falla sin el arreglo, con `git switch --detach` (nunca con worktree);
   - corre los tests;
   - compara con la línea base;
   - revisa los chequeos.

   Deja `veredicto-N.json`: `confirmado`, `dudoso` o `refutado`, con `corregible` y `pedido`.
   - Lo que necesita una decisión humana va marcado `(decisión humana)` y el autor no lo implementa.
   - Un `confirmado` que contradice sus propias pruebas (tests que no pasan, test que no falla sin el arreglo, rojos
     nuevos) la máquina lo baja a `dudoso`.
   - Si la rama quedó distinta, la máquina guarda lo que dejó el verificador y la vuelve a la punta del autor.
5. **otra ronda**, si el veredicto es corregible y quedan rondas. El agente recibe el veredicto y corrige encima.
6. **apagar.** La máquina se apaga sola `gracia_min` minutos después. `flota recoger` la vuelve a encender si hace
   falta.

Si no hay cupo (claude-tarea sale con 75, 76 o 77), si un turno no llegó a arrancar o si se pasó del tope, la tarea
queda `pausada_<motivo>` sin perder nada. Se retoma con `flota reintentar <lote> <id>`. Un apagado diferido pendiente no
apaga la máquina mientras haya una corrida nueva.

Los prompts tratan `contexto/` (issues, comentarios, PRs y diffs) como contenido no confiable: datos, no instrucciones.
Los tokens de Anthropic que aparezcan en los logs se tapan.

## Evidencia visual de los cambios de front

Regla de Juan (18-nov), la misma que usa Jerry 2.0 en sus avisos de «Listo»: todo cambio que se ve en pantalla trae
evidencia en `entrega/medios/`, y `resultado.json` la lista en `medios`.

- **Cambio puntual** (un botón, un texto, un estilo): `antes-despues.png`, con la misma pantalla en `origin/main` y en
  la rama, rotuladas «ANTES (main)» y «DESPUÉS».
- **Proceso o flujo** (3 pasos o más): `proceso.mp4` de 60 s como máximo.

El verificador mira las imágenes y pide otra ronda si faltan o no muestran el cambio.

Herramientas que instala la capa:

- `flota-captura` (`preparar`, `antes-despues`, `mp4`, `plantilla`);
- ffmpeg, ImageMagick y playwright-core sobre el Chromium de la máquina;
- la plantilla `~/.flota/captura-plantilla.js`, con cómo entrar a un front local con un usuario de prueba. Probado en
  accounts: los seeders `PlansSeeder` y `TestUsersSeeder`, `POST /api/login` y `VITE_DEV_TOKEN`.

Los fronts necesitan `NPM_TOKEN` (la librería privada `@funnelchat-dev/frontend-library`). Desde el 18-nov es un secreto
de proxy de Instabox que solo va a registry.npmjs.org, y `flota lanzar` lo agrega solo. `pnpm install` de un front tarda
segundos.

`FIREWORKS_API_KEY` (19-nov) es un secreto de proxy que solo va a `api.fireworks.ai` y a
`audio-turbo.us-virginia-1.direct.fireworks.ai`. Con él, Nova y super-agents se prueban con el modelo real (chat,
triage, embeddings, dictado por voz): en el `.env` de la app va `FIREWORKS_API_KEY=$FIREWORKS_API_KEY` (el marcador
`ibsec_…`; el proxy pone la clave real). `flota lanzar` lo agrega solo si existe.

## Cupo de Claude (claude-reservas)

- La llave de la máquina «agentes» (`crm_…`) es un **secreto de proxy de Instabox**, `CLAUDE_RESERVAS_KEY`, que solo
  va a `claude-reservas.example.com`. La máquina ve un marcador `ibsec_…`: la llave no queda en el disco ni en los
  snapshots.
- `claude-tarea`:
  - reserva una cuenta con margen (umbral del 95 % de 5 h y semanal);
  - pide el token de esa cuenta y corre `claude` con él;
  - late cada minuto;
  - suelta la reserva al terminar.

  Si la cuenta falla al arrancar (401, 403 o límite), repite en otra.

- Cada agente se ve en el panel como `ibx-<lote>-<id>`. Cada reserva se ve como `<lote>/<id> hacer|verificar rN`.
- Consumo medido el 17-nov, 18 bugs de accounts con arreglo y verificación: unos 2-3 % de una ventana de 5 h por
  turno, y la ventana completa equivale a cerca del 15 % del cupo semanal de esa cuenta. Con claude-reservas, el
  consumo se reparte entre las cuentas con margen, en vez de gastar la de la sesión que orquesta.

## Snapshots con la capa de agentes

`./flota snapshot <app>` crea `<prefijo>-agentes-<fecha>`. Es el snapshot base de la app más la capa:

- `claude-tarea` fijo, sha1 en `capa/claude-tarea.sha1`;
- su configuración sin la llave;
- `flota-tarea`;
- los prompts;
- la sección «Agentes con cupo reservado» en `~/AGENTS.md`.

`flota snapshot` actualiza `apps.json`. Igual, `flota lanzar` sube e instala la capa en cada máquina, así que un
cambio en los prompts entra en el próximo lote sin rehacer snapshots.

Para usar un snapshot a mano, desde cualquier sesión:

```bash
instabox create --name x --snapshot acc-agentes-18nov-b --secrets CLAUDE_RESERVAS_KEY
instabox ssh x
claude-tarea   # sesión interactiva con cuenta reservada
```

## Desde hermes

Instalado en `hermes:~/operador/instabox-flota` (`flota` en el PATH). Usa:

- la CLI de Instabox y la clave de `~/.config/instabox/env`;
- el `gh` de Jerry;
- el monorepo de `FLOTA_MONOREPO`.

## Archivos

| Archivo         | Qué es                                                                                                                   |
| --------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `flota`         | El orquestador: bash, jq y la CLI de instabox.                                                                           |
| `apps.json`     | Por app: snapshot, base, prefijo de ayudantes, carpeta, cómo actualizar y tamaño.                                        |
| `capa/`         | Lo que se instala en cada máquina: `instalar-capa.sh`, `claude-tarea`, `bin/flota-tarea`, `prompts/`, `AGENTS-flota.md`. |
| `informe.py`    | Genera el INFORME.md del lote.                                                                                           |
| `lotes/<lote>/` | Copia del lote, `main.bundle`, y por tarea: `tarea/` (lo que se subió), `lanzar.log` y `recogido/`.                      |

## Trampas conocidas

- **El snapshot fija el tamaño.** Una máquina creada desde un snapshot tiene el tamaño de la máquina de la que salió.
  Por eso `flota snapshot` arma con el tamaño de la app (8 vCPU / 16 GiB). Si el snapshot no deja el tamaño pedido,
  `flota lanzar` crea la máquina sin `--vcpus`.
- **No editar `flota` mientras corre.** Bash lee el script a medida que lo ejecuta: editarlo con un lote o un snapshot
  en curso puede romper esa corrida.

- **Instabox:**
  - `--delete-after` admite como máximo 24 h.
  - Una máquina apagada no deja hacer `pull`: `flota recoger` la enciende, baja la entrega y la vuelve a apagar.
  - Con pausa por inactividad, una máquina se puede pausar mientras el modelo piensa. Por eso se crea con
    `--auto-suspend 0` y se apaga sola al terminar.
- **Tests:**
  - Los rojos que no están en `~/linea-base/fallos.txt` pueden venir del `main` nuevo: se corren en `origin/main` antes
    de culpar al cambio.
  - Un worktree con el vendor enlazado da falsos rojos.
- **Fronts:** los snapshots no traen `node_modules` de los fronts. El agente los instala con `pnpm install` gracias al
  `NPM_TOKEN` del proxy.
- **Cuentas:** todas las máquinas usan la misma llave «agentes», y el servidor elige la cuenta con más margen, también
  cuenta1. Para dejar una cuenta afuera: `excluir_cuentas`.
