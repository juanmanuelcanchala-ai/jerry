# Instalar en hermes: el correo de Jerry para el equipo

Pedido de Juan (17-nov): Francisco le preguntó a Jerry por WhatsApp «¿Tienes un correo al cual pueda enviarte dudas?» y la
bandeja no supo responder. Juan: «yo ya te di jerry@funnelchat.com para que tengas acceso y de todo».

Con este cambio:

- La bandeja (DMs y grupos) dice que el correo de Jerry es jerry@funnelchat.com.
- `correo-jerry.py` convierte cada correo del equipo a jerry@funnelchat.com en un encargo.
- `encargo.py` contesta ese encargo por correo, en el mismo hilo.

Todo se hizo en local. No se tocó hermes y no se mandó nada por WhatsApp, Discord ni correo. No hay migraciones ni commits.
El diseño y las decisiones están en `NOTAS.md`. Una revisión de seguridad y otra de corrección encontraron 19 problemas;
están todos arreglados, cada uno con su prueba (§9 y `NOTAS.md` §8). Suite: 559 de 560 (solo falla la prueba de la hora).

## 1. Archivos y huellas

| Archivo (`correo-equipo/nuevo/`) | Destino en hermes                      | sha1 de origen (lo que corre hoy)          | sha1 nuevo                                 |
| -------------------------------- | -------------------------------------- | ------------------------------------------ | ------------------------------------------ |
| `encargo.py`                     | `~/pipeline/encargo.py`                | `039dbd2e66a8a41183949ea57d8cc78185142f18` | `832b073821c41f699817abe9e05ea24c7cc8fb3d` |
| `dm_bandeja.py`                  | `~/.hermes/scripts/dm_bandeja.py`      | `ac78e6f086ec6685c9416822123c18e5d2448624` | `e7442106b6f697d28e8f1053eba6cdafe69acb97` |
| `correo-jerry.py`                | `~/pipeline/reuniones/correo-jerry.py` | `20f8a3a91a5eac3681484d99f537429d47fd42a3` | `9a4df8e081cf2711a9b12877ceeb615e039a2d2a` |

Son las huellas después de los arreglos de la revisión. Las de la primera versión (`6b242e34…`, `507c8081…`,
`b3868239…`) ya no valen: si alguien copió esa versión a staging, hay que volver a copiar.

sha256 nuevos (por si el control de integridad los pide):

- `encargo.py`: `e32e493ea0433e5c72b4a97b441d9d686039703aabaea4f09af27e18aa89e304`
- `dm_bandeja.py`: `9330886859fee29d143bbea66655a4508cd371d9a21655ea828da2b7d78de21f`
- `correo-jerry.py`: `18628a527f93538ec243b01a33e0196fba5968325e2e006476d7b31fed25e130`

**No van a hermes:**

- Las pruebas: `test_correo_equipo.py`, `test_encargo_correo.py`, `test_bandeja_correo.py`, `test_correo_hallazgos.py` y
  `test_correo_aviso_juan.py`.
- `personas.json` de esta carpeta. Es la copia de las pruebas, con una `_nota_email` agregada. El campo `email` de las
  personas reales se agrega en hermes (§6).

Si en hermes alguno de los tres archivos no tiene la huella de origen, alguien lo cambió después de la copia. En ese caso no
instales: primero hay que juntar los cambios.

**Estado nuevo.** `~/pipeline/state/correo-jerry.json` gana la clave `equipo`:

- `lanzados`: lo que ya es un encargo, por `mail:<Message-ID>`, 30 días.
- `dia`: topes por remitente, y los del día entre todos (`<fecha>|*total`, `*sin_ficha`, `*a_juan`, `*desconocidos`).
- `reintentar`: lo que no se pudo lanzar.
- `descartados`: cuenta por motivo.
- `avisos`: los avisos a Juan que salieron directo con la bandeja apagada (3 días).

Y en la raíz, `en_curso`: el correo que se está procesando (si una corrida se corta ahí dos veces, se salta).

El código de antes ignora esa clave, así que no hace falta migrar nada.

Archivos nuevos en hermes:

- `~/pipeline/state/correo-jerry.lock`: una corrida a mano y la del timer no se pisan.
- `~/entrada/correo/<uid>/`: los adjuntos. Se borran solos a los 30 días.

## 2. Interruptores

| Interruptor (en `~/pipeline/state/`) | Qué hace                                                                                                                                                                                                                                              |
| ------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `correo-equipo-off` (nuevo)          | Todo vuelve a lo de antes. Los correos del equipo se cuentan y no se tocan, y Gemini y las invitaciones siguen igual. `encargo.py` no manda las entregas por correo: quedan para `encargo.py entregar <id>`. En `--seco`, igual muestra lo que haría. |
| `correo-sin-ficha-off` (nuevo)       | Las cuentas @funnelchat.com que no están en personas.json dejan de atenderse: quedan `desconocido` (y se le avisa a Juan) y `encargo.py` no les contesta. Las anotadas siguen igual.                                                                   |
| `correo-selectores.json` (nuevo, config) | No es un interruptor: la lista de selectores DKIM de Google Workspace que valen para @funnelchat.com. Sin el archivo, `["google"]`, el de Workspace por defecto.                                                                                     |
| `correo-jerry-off`                   | Apaga todo `correo-jerry.py`: Gemini, invitaciones y equipo. Sigue como antes.                                                                                                                                                                        |
| `encargos-off`                       | No se lanzan encargos. Un correo del equipo pasa a Juan y la persona recibe una respuesta, una vez por día.                                                                                                                                           |
| `dm-bandeja-off`, `wa-grupos-off`    | Sin cambios. La bandeja dice el dato del correo solo cuando contesta, y con `correo-equipo-off` dice que por ahora Jerry no contesta correos. Con `dm-bandeja-off`, los avisos de `correo-jerry.py` a Juan salen directo (como los de `encargo.py`).   |
| `wa-reuniones-off`                   | Sin cambios. Apaga las reuniones que se programan desde los grupos de WhatsApp. Las invitaciones por correo dependen de `correo-jerry-off`, no de este.                                                                                               |

## 3. Antes de instalar (en hermes, solo lectura)

```sh
sha1sum ~/pipeline/encargo.py ~/.hermes/scripts/dm_bandeja.py ~/pipeline/reuniones/correo-jerry.py
# 039dbd2e…  ac78e6f0…  20f8a3a9…
python3 -c 'import json,os; print(json.load(open(os.path.expanduser("~/pipeline/state/correo-jerry.json"))).get("ultimo_uid"))'
# el cursor: 10002 a las 21:25 UTC del 17-nov, o más si ya llegaron correos
systemctl --user list-timers fischer-correo-jerry --no-pager
ls -l ~/pipeline/reuniones/correo-jerry.py          # -rwxr-xr-x: el timer lo corre directo, con el python del venv
python3 ~/pipeline/encargo.py estado | tail -5      # encargos en curso (los que corren no se enteran del cambio)
```

## 4. Instalación (encargo.py primero)

El orden importa. El `correo-jerry.py` nuevo llama a `encargo.py nuevo --para=mail:… --asunto=…`, y el `encargo.py` viejo no
conoce esas opciones. Si se instalara al revés, el lanzamiento fallaría y quedaría en `reintentar`.

1. Poner el interruptor. Con él, el `correo-jerry.py` nuevo se porta igual que el de antes:

   ```sh
   touch ~/pipeline/state/correo-equipo-off
   ```

2. Respaldar, para poder volver atrás:

   ```sh
   cp -p ~/pipeline/encargo.py                   ~/pipeline/state/staging/encargo.py.antes-correo-equipo
   cp -p ~/.hermes/scripts/dm_bandeja.py         ~/pipeline/state/staging/dm_bandeja.py.antes-correo-equipo
   cp -p ~/pipeline/reuniones/correo-jerry.py    ~/pipeline/state/staging/correo-jerry.py.antes-correo-equipo
   cp -p ~/pipeline/state/correo-jerry.json      ~/pipeline/state/staging/correo-jerry.json.antes-correo-equipo
   cp -p ~/pipeline/state/personas.json          ~/pipeline/state/staging/personas.json.antes-correo-equipo
   ```

3. Subir al staging (desde la PC) y comprobar las huellas en hermes:

   ```sh
   scp correo-equipo/nuevo/encargo.py correo-equipo/nuevo/dm_bandeja.py correo-equipo/nuevo/correo-jerry.py \
       hermes:~/pipeline/state/staging/
   ssh hermes 'sha1sum ~/pipeline/state/staging/{encargo.py,dm_bandeja.py,correo-jerry.py}'
   # 832b0738…  e7442106…  9a4df8e0…
   ```

4. Instalar `encargo.py`:

   ```sh
   ~/pipeline/operador-instala.sh ~/pipeline/state/staging/encargo.py ~/pipeline/encargo.py
   python3 -m py_compile ~/pipeline/encargo.py && echo compila
   sha1sum ~/pipeline/encargo.py                                         # 832b0738…
   python3 ~/pipeline/encargo.py nuevo --help | grep -- --asunto         # la opción nueva
   python3 ~/pipeline/encargo.py estado | tail -3                        # sigue listando como antes
   ```

5. Instalar `dm_bandeja.py`. El dato del correo entra en la próxima pasada del contestador; no hay que reiniciar nada.
   Mientras `correo-equipo-off` esté puesto, la bandeja dice «Por ahora Jerry no contesta correos» (no promete lo que
   todavía no se atiende); al sacarlo en §7, pasa a dar la dirección.

   ```sh
   ~/pipeline/operador-instala.sh ~/pipeline/state/staging/dm_bandeja.py ~/.hermes/scripts/dm_bandeja.py
   python3 -m py_compile ~/.hermes/scripts/dm_bandeja.py && echo compila
   sha1sum ~/.hermes/scripts/dm_bandeja.py                               # e7442106…
   cd ~/.hermes/scripts && python3 -c 'import dm_bandeja as db; print(db.DATO_CORREO in db.REGLAS, db.DATO_CORREO in db.REGLAS_GRUPOS, db.DATO_CORREO_OFF in db.reglas_correo(db.REGLAS))'
   # True True True   (el tercero es True mientras correo-equipo-off esté puesto)
   ```

6. Instalar `correo-jerry.py`, con el interruptor todavía puesto:

   ```sh
   ~/pipeline/operador-instala.sh ~/pipeline/state/staging/correo-jerry.py ~/pipeline/reuniones/correo-jerry.py
   ~/pipeline/reuniones/.venv/bin/python -m py_compile ~/pipeline/reuniones/correo-jerry.py && echo compila
   sha1sum ~/pipeline/reuniones/correo-jerry.py                          # 9a4df8e0…
   ls -l ~/pipeline/reuniones/correo-jerry.py                            # si perdió la «x»: chmod 755 (no cambia la huella)
   ```

   Recomendado (revisión H9): un tope de tiempo para el servicio. Es `Type=oneshot`, y ahí `RuntimeMaxSec` no aplica y
   `TimeoutStartSec` viene desactivado: una corrida colgada tendría el lock para siempre. Con el tope, systemd la corta, y
   el correo que la cortó dos veces se salta solo (`en_curso`) y se le avisa a Juan.

   ```sh
   systemctl --user cat fischer-correo-jerry.service | grep -i -E 'Type|Timeout'   # mirar antes
   mkdir -p ~/.config/systemd/user/fischer-correo-jerry.service.d
   printf '[Service]\nTimeoutStartSec=15min\n' > ~/.config/systemd/user/fischer-correo-jerry.service.d/tope.conf
   systemctl --user daemon-reload
   ```

   Esperar una vuelta del timer (5 min) y mirar su salida. Tiene que verse como antes: `otros sin tocar` y
   `equipo: {'apagado': n}`.

   ```sh
   journalctl --user -u fischer-correo-jerry --since -10min --no-pager | tail
   ```

## 5. Prueba en seco con el buzón real (solo lectura)

En seco:

- Se entra al buzón con `select(readonly=True)` y `BODY.PEEK[]`: nada queda marcado como leído.
- No se guarda estado ni adjuntos.
- No se lanza ningún encargo.
- No se manda ningún correo ni aviso.
- No se toma el lock: nunca frena al timer.

Con `correo-equipo-off` puesto, igual muestra lo que haría el paso del equipo.

```sh
cd ~/pipeline/reuniones
./correo-jerry.py --seco --desde-uid 10002 2>&1 | tee /tmp/seco-correo-equipo.txt
```

Cómo leer la salida (una línea por correo):

| Línea                                                                  | Qué significa                                                                                                                                                                             |
| ---------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `[seco] uid N de x@… (Nombre, fecha): lanzaría el encargo «Correo: …»` | Es del equipo y se atendería. Dice si va «de Juan», «con prioridad» o sin ella, y cuántos adjuntos se guardarían o se rechazarían.                                                        |
| `… no es para mí (motivo)`                                             | Se cuenta y no se toca. Los motivos: `sin_dkim`, `desconocido`, `buzon_de_rol`, `jerry_en_cc`, `automatico`, `lista`, `rebote_o_noreply`, `aviso_de_servicio`, `jerry`, `sin_from`, `direccion_repetida`, `cabeceras_repetidas`. Con `sin_dkim`, la línea dice qué firmas vio Gmail: `firmas DKIM válidas (dominio, selector): […]`. |
| `[seco] uid N: le avisaría a Juan de x@… (motivo)`                     | Una dirección no anotada con firma de su dominio, o un correo con la dirección de una persona pero sin firma: con el paso prendido, a Juan le llega un aviso (una vez por dirección y día, 5 por día como mucho). |
| `… acuse sin pedido, no lanzo nada`                                    | «Gracias», «ok» y parecidos.                                                                                                                                                              |
| `quedan N más: después sigue con --desde-uid M`                        | Se revisan de a 50.                                                                                                                                                                       |

**Ojo con `sin_dkim` en los correos de cuentas @funnelchat.com.** La regla exige DKIM pass firmado por el dominio del From
y, para funnelchat.com, con el selector de Google Workspace (`google`). Mirar las firmas que muestra la línea:

- `('funnelchat-com.<fecha>.gappssmtp.com', '<fecha>')`: si Google Workspace no tiene DKIM propio para el dominio, todos
  los correos internos salen `sin_dkim` hasta activarlo (arreglo abajo).
- `('funnelchat.com', 'google')`: está bien; si así sale `sin_dkim`, es otra cosa (mirar el motivo con `--procesar`).
- `('funnelchat.com', '<otro selector>')` en un correo que escribió una persona: Workspace usa otro prefijo. Va en
  `~/pipeline/state/correo-selectores.json`, por ejemplo `["fc2026"]`. No agregar nunca el selector de SES (una cadena
  larga al azar, junto a una firma de `amazonses.com`): con él, cualquiera que dispare un correo del producto se haría
  pasar por alguien del equipo.

Conviene mirar también un correo del producto (por ejemplo, registrarse en la landing con jerry@funnelchat.com en
staging): tiene que salir `buzon_de_rol` o `sin_dkim`, nunca «lanzaría».

Para mirar un caso:

```sh
./correo-jerry.py --seco --procesar <uid>
```

Arreglo, que hace Juan en la consola de Google Workspace: Apps → Google Workspace → Gmail → «Autenticar correo electrónico»
→ generar el registro DKIM, publicarlo en el DNS de funnelchat.com y activarlo. No se relajó la regla: aceptar otro dominio
firmante dejaría pasar un From falso.

Con Gmail personal (`d=gmail.com`) funciona desde el primer día.

Para una invitación de Calendar que haya llegado al buzón (las invitaciones también cambiaron, revisión H8):
`./correo-jerry.py --seco --procesar <uid>` tiene que decir «programaría …». Si dice «organizador fuera de FunnelChat o sin
DKIM», la invitación vino firmada solo por Google y con un From distinto del organizador: avisar, porque entonces las
invitaciones por correo dejan de programarse (las sigue tomando `agenda-jerry.py`).

## 6. Agregar los «email» a personas.json

El campo `email` es opcional y es una lista. Las direcciones van en minúscula, y una dirección anotada en dos personas no vale
para ninguna.

- **Personas con cuenta @funnelchat.com.** Se atienden aunque no estén anotadas, pero sin prioridad, nombradas por su
  dirección y como mucho 3 encargos por día entre todas. Los buzones de rol (soporte@, system@, nova@, ventas@, info@…)
  no se atienden sin anotar. Anotarlas les da nombre, ficha, prioridad y su propio tope. Para atender solo las anotadas:
  `touch ~/pipeline/state/correo-sin-ficha-off`.
- **Alias con «+etiqueta».** `ana+algo@funnelchat.com` cuenta como Ana: no hace falta anotar los alias.
- **Direcciones personales (Gmail u otras).** Hay que anotarlas: si no, se descartan como `desconocido`.
- **Juan.** Su dirección tiene que estar en su entrada (rol `approver`). Solo así sus correos van como «de Juan»
  (`--de-juan`), con la misma autorización que su WhatsApp.

**No inventar direcciones: las dice Juan.** Lista para que Juan complete (claves de `~/pipeline/state/personas.json`):

| Clave                 | Persona            | Rol              | Correo(s) |
| --------------------- | ------------------ | ---------------- | --------- |
| `100000000000000313`  | Francisco          | cmo (cofundador) | ¿?        |
| `1000000000000000304` | Juan               | approver         | ¿?        |
| `100000000000000312`  | Horacio            | cto              | ¿?        |
| `1000000000000000315` | Ana                | po               | ¿?        |
| `wa-laura`            | Laura Alba      | soporte          | ¿?        |
| `wa-mayra`            | Mayra              | soporte          | ¿?        |
| `1000000000000000309` | Cristian Ruiz | dev              | ¿?        |
| `1000000000000000314` | Cristian Dato     | dev              | ¿?        |
| `100000000000000316`  | Martín             | dev              | ¿?        |
| `wa-alejandro`        | Alejandro          | dev              | ¿?        |
| `wa-alejo`            | Alejo Roca        | equipo           | ¿?        |
| `wa-nati`             | Nati Vela        | equipo           | ¿?        |

Si en hermes hay más personas que en esta lista, también se les puede agregar. Para verlas:

```sh
python3 -c 'import json,os; d=json.load(open(os.path.expanduser("~/pipeline/state/personas.json")))
[print(k, v.get("nombre"), v.get("rol"), v.get("email")) for k, v in d.items() if isinstance(v, dict)]'
```

Para agregar (el respaldo quedó en el paso 2 de §4). Se completa `CORREOS` con lo que diga Juan. El script agrega la nota del
campo y avisa si una dirección queda en dos personas:

```sh
python3 - <<'EOF'
import json, os
f = os.path.expanduser("~/pipeline/state/personas.json")
d = json.load(open(f))
CORREOS = {   # clave de personas.json: [direcciones que dio Juan]
    # "100000000000000313": ["…"],   # Francisco
    # "1000000000000000304": ["…"],  # Juan
}
d.setdefault("_nota_email", "17-nov: «email» (opcional) = lista de direcciones de la persona, en minúscula. Un correo a "
             "jerry@funnelchat.com desde una de ellas (con DKIM de su dominio; @funnelchat.com, con el de Google Workspace) "
             "se atiende como un pedido de esa persona; en el aprobador, como de Juan. Las cuentas @funnelchat.com sin anotar "
             "se atienden sin prioridad (no los buzones de rol). Una dirección en dos personas no vale para ninguna. Lo usan "
             "correo-jerry.py y encargo.py.")
for k, v in CORREOS.items():
    p = d[k]
    viejos = p.get("email") or []
    viejos = [viejos] if isinstance(viejos, str) else viejos
    p["email"] = sorted({x.strip().lower() for x in [*viejos, *v] if x.strip()})
vistos = {}
for k, p in d.items():
    for x in (p.get("email") or []) if isinstance(p, dict) else []:
        if x in vistos:
            print("OJO: repetida en", vistos[x], "y", k, "→", x)
        vistos[x] = k
tmp = f + ".tmp"
json.dump(d, open(tmp, "w"), ensure_ascii=False, indent=2)
os.replace(tmp, f)
print("listo:", {k: d[k].get("email") for k in CORREOS})
EOF
```

`personas.json` se lee en cada corrida: no hay que reiniciar nada. `encargo.py` también lo mira justo antes de mandar cada
respuesta.

## 7. Prender y revisar desde el uid 10002

1. Agregar los correos (§6) y repetir la prueba en seco (§5) hasta que lo que diga «lanzaría» sea lo esperado.
2. Sacar el interruptor:

   ```sh
   rm ~/pipeline/state/correo-equipo-off
   ```

3. Revisar a mano los correos que llegaron antes de instalar, que se contaron y no se tocaron. Se procesan de a 50 y no
   mueven el cursor (lo nuevo lo toma el timer). Correrlo dos veces no lanza dos veces:
   - el registro `lanzados` lo evita;
   - y, si no, la `--clave=mail:<Message-ID>` de `encargo.py`.

   ```sh
   cd ~/pipeline/reuniones
   ./correo-jerry.py --seco --desde-uid 10002      # otra vez, ya sin el interruptor: lo que va a hacer
   ./correo-jerry.py --desde-uid 10002             # de verdad
   # si dice «quedan N más: después sigue con --desde-uid M», repetir con M
   python3 ~/pipeline/encargo.py estado | grep -i correo
   ```

   Si el timer está corriendo en ese momento, la corrida a mano dice «hay otra corrida de correo-jerry en curso»: hay que
   repetirla en un minuto.

4. Primer correo real: que Juan (o Francisco) le escriba a jerry@funnelchat.com desde una dirección anotada, con Jerry en
   «Para».
   - Al rato del timer, `encargo.py estado` muestra el encargo.
   - Al terminar llega la respuesta en el mismo hilo: «Re: <asunto>», solo a quien escribió.
   - Si contesta en el hilo, el encargo nuevo trae lo de antes («Este correo sigue al encargo <id>»).
   - En `~/encargos/<id>/estado.json`, `entrega` dice `entregado` y `entregado` trae `["correo"]`.

5. Un pedido por WhatsApp o en un grupo: «¿tienes un correo para mandarte dudas?». La respuesta tiene que traer
   jerry@funnelchat.com tal cual (en los grupos, antes quedaba «jerryfunnelchat.com»).

Otros comandos útiles:

- Reprocesar un correo puntual (no lanza dos veces): `./correo-jerry.py --procesar <uid>`.
- Reintentar una entrega por correo que falló (red, clave): `python3 ~/pipeline/encargo.py entregar <id>`.
- Ver lo descartado: `python3 -c 'import json,os; print(json.load(open(os.path.expanduser("~/pipeline/state/correo-jerry.json")))["equipo"]["descartados"])'`.

## 8. Vuelta atrás

**Rápida, sin reinstalar:**

```sh
touch ~/pipeline/state/correo-equipo-off
```

`correo-jerry.py` vuelve a lo de antes, `encargo.py` no manda más entregas por correo y la bandeja deja de dar la
dirección («Por ahora Jerry no contesta correos»). Los encargos que estaban corriendo terminan, y su entrega queda en
`entrega` como «correo-equipo-off: no entregué», para `encargo.py entregar <id>`.

**Completa.** Se instala en orden inverso: primero `correo-jerry.py`, para que no lance encargos que el `encargo.py` viejo no
sabría entregar.

```sh
touch ~/pipeline/state/correo-equipo-off
~/pipeline/operador-instala.sh ~/pipeline/state/staging/correo-jerry.py.antes-correo-equipo ~/pipeline/reuniones/correo-jerry.py
~/pipeline/operador-instala.sh ~/pipeline/state/staging/dm_bandeja.py.antes-correo-equipo   ~/.hermes/scripts/dm_bandeja.py
~/pipeline/operador-instala.sh ~/pipeline/state/staging/encargo.py.antes-correo-equipo      ~/pipeline/encargo.py
sha1sum ~/pipeline/reuniones/correo-jerry.py ~/.hermes/scripts/dm_bandeja.py ~/pipeline/encargo.py
# 20f8a3a9…  ac78e6f0…  039dbd2e…
rm -f ~/.config/systemd/user/fischer-correo-jerry.service.d/tope.conf && systemctl --user daemon-reload   # si se puso
ls -l ~/pipeline/reuniones/correo-jerry.py      # con «x»
```

Detalles de la vuelta atrás:

- **Encargos en cola.** Uno que todavía esté esperando turno con `--para mail:` ya cargó el código nuevo y entrega igual. Uno
  que se lance después con el `encargo.py` viejo no tiene a quién entregar («sin destinatario»), y se le avisa a Juan.
- **Estado.** No hace falta devolver `correo-jerry.json`: el código viejo ignora las claves `equipo` y `en_curso`.
- **personas.json.** El campo `email` no molesta al código viejo. Si se quiere sacar, está el respaldo
  `personas.json.antes-correo-equipo`.
- **El interruptor.** Con todo vuelto atrás se puede borrar: `rm ~/pipeline/state/correo-equipo-off`.

## 9. Hallazgos de la revisión

Detalle, pruebas y lo que queda sin cubrir: `NOTAS.md` §8. Todas las pruebas están en `test_correo_hallazgos.py`, salvo R3
(`test_bandeja_correo.py`) y R10 (`test_correo_aviso_juan.py`). Contra la copia sin arreglos fallan 74; con los arreglos,
pasan todas.

| Id | Gravedad | Veredicto | Arreglo | Prueba |
| -- | -------- | --------- | ------- | ------ |
| H1 | alta | Real | @funnelchat.com solo con el selector de Workspace; buzones de rol fuera; 3 por día sin ficha; `correo-sin-ficha-off` | `test_H1_*` (18) |
| H2 | alta | Real | El mismo selector para Juan: una firma de SES con su From es `sin_dkim` | `test_H2_*` (2) |
| H3 | media | Real | Authentication-Results leído como dice el RFC 8601 (sin comentarios ni comillas; d e i exactos) | `test_H3_*` (9) |
| H4 | media | Real | Sin «+etiqueta» para saber quién es; 20 por día entre todos y 3 sin ficha | `test_H4_*` (4) |
| H5 | baja | Real | `neutralizar_lo_pidio` con Unicode normalizado, en `encargo.py` y `correo-jerry.py` | `test_H5_*` (7) |
| H6 | media | Real | Lo reenviado va aparte, como de un tercero; HTML oculto fuera; REGLAS: Juan no autoriza texto ajeno | `test_H6_*` (5) |
| H7 | baja | Real (sin verificar en Gmail) | `cabeceras_repetidas` | `test_H7_*` (9) |
| H8 | media | Real, de antes | `dkim_ok` con el Authentication-Results de Gmail; notas con google.com exacto; invitaciones con From = organizador | `test_H8_*` (8) |
| H9 | media | Real | Recorte antes de toda regex; marcadores por línea; `en_curso` salta un correo que corta 2 veces; `TimeoutStartSec` | `test_H9_*` (4) |
| R1 | media | Real | En un hilo nuevo, el asunto también es el pedido | `test_R1_*` (7) |
| R2 | media | Real | El seguimiento en el hilo trae lo que se pidió y lo que contestó Jerry (misma persona) | `test_R2_*` (3) |
| R3 | media | Real | `reglas_correo()`: con `correo-equipo-off` la bandeja no promete el correo | `test_R3_*` (2) |
| R4 | media | Real | Aviso a Juan por direcciones no anotadas y correos sin firma de una persona (topes) | `test_R4_*` (3) |
| R5 | baja | Real | Estado guardado por correo; fetch con try | `test_R5_*` (1) |
| R6 | baja | Real | UTF-8 crudo en asunto y nombre de adjunto | `test_R6_*` (3) |
| R7 | baja | Real | Los .eml adjuntos van al encargo como de un tercero | `test_R7_*` (3) |
| R8 | baja | Real | Sin caracteres de control en el cuerpo ni en los argumentos | `test_R8_*` (1) |
| R9 | baja | Real | «RV:» no es una respuesta | `test_R9_*` (1) |
| R10 | baja | Real | Con `dm-bandeja-off`, el aviso a Juan sale directo | `test_R10_*` (2) |
