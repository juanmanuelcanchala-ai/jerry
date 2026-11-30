# Checklist del revisor de front

Para todo PR que toque `.tsx`, `.jsx` o `.css` de un front de FunnelChat. Un punto **Bloqueante** impide aprobar; una **Sugerencia** va como comentario y no frena el PR. Si falta la evidencia visual, el veredicto es «No verificado» hasta que llegue.

## Preparación

```bash
# en la raíz del monorepo
F=apps/accounts/front/dashboard          # carpeta del front del PR
CSS=$F/src/index.css                     # backoffice, panel y manage: $F/src/app/globals.css; librería: $F/stories/index.css
D() { git diff origin/main...HEAD -U0 -- "$F" ':(exclude)*.test.*' | grep -E '^[+][^+]'; }                       # líneas agregadas
DX() { git diff origin/main...HEAD -U0 -- "$F" ':(exclude)*.test.*' ":(exclude)$CSS" | grep -E '^[+][^+]'; }   # sin el CSS de tokens
```

Los grep son detectores: cada resultado se mira a mano, y el JSX partido en varias líneas se les escapa, así que también hay que leer el diff. Un resultado que coincide con una «Excepción» del punto se descarta. Qué tiene cada front (variantes, tokens, si lucide pone `aria-hidden` solo, dónde está la regla de borde sin capa) está en `fronts.md`; los errores conocidos con su corrección, en `antipatrones.md`.

## Evidencia

1. **Bloqueante. PR de front sin captura o video del antes y después: va a «No verificado».** Cómo: el PR (o su aviso) trae una imagen «ANTES (main)» / «DESPUÉS» lado a lado si el cambio es puntual, o un video de 60 s como máximo si es un flujo de 3 pasos o más. Sin eso no se aprueba ni se rechaza: se marca «No verificado» y se pide. Si el front no se pudo levantar (dashboard necesita `VITE_DEV_TOKEN`, ver `SKILL.md` sección 6) y el PR lo declara, también queda en «No verificado», sin que cuente contra quien programó: las capturas las toma QA o el orquestador.
2. **Bloqueante. La evidencia no muestra lo que cambia.** Cómo: la captura es de la pantalla tocada y el cambio se ve; si toca color, también en oscuro; si toca layout, también a unos 375 px; si toca un tooltip o un estado, se ve abierto o en ese estado.

## Primitivos y tokens

3. **Bloqueante. Hex nuevo en una clase o en un estilo.**
   ```bash
   D | grep -E '(bg|text|border|ring|fill|stroke|outline|from|via|to|shadow|divide|placeholder|caret|accent)-[[]#'
   DX | grep -E '#[0-9a-fA-F]{3,8}'
   ```
   El segundo deja fuera el CSS de tokens, donde un token nuevo se define en hex (como los `dash-*` de dashboard); en ese archivo, mira a mano que el hex nuevo sea solo la definición de un token en `:root` / `.dark`. Excepciones: preview que imita a WhatsApp, marcas de terceros (Google, Calendly), el relleno de marca con texto blanco de la librería (`stories/index.css:71-73`), la definición de un token (`--dash-accent: #6564DB`) y los chips de cola de `DeviceCard` (`bg-[#FFE2E1] text-[#FE2F2F]`, fijados por `DeviceCard.test.tsx:252`).
4. **Bloqueante. Clase con un token que no existe en ese front** (no da error: simplemente no pinta). Lista de candidatos:
   ```bash
   D | grep -oE '(bg|text|border|ring|fill|stroke|outline|from|to)-[a-z][a-z0-9-]*' | cut -d- -f2- | sort -u \
     | grep -vE '^(xs|sm|base|lg|[0-9]?xl|white|black|transparent|current|inherit|left|right|center|start|end|wrap|nowrap|ellipsis|clip|balance|pretty|dashed|dotted|solid|double|none|inset|offset-[0-9]+|[a-z]+-[0-9]{2,3}|[trblxyse]-?|[trblxyse]-[0-9]+)$' \
     | while read -r t; do git show HEAD:"$CSS" | grep -qE -- "--color-${t}[[:space:]]*:" || echo "sin definir: $t"; done
   ```
   La búsqueda va anclada al nombre completo (`--color-success:`): sin el ancla, `--color-success-text` haría pasar `success` en dashboard. Conocidos: en dashboard no existen popover, ring, accent, destructive, secondary, input ni success; en conversations, `fc-accent-blue`; en chat, `fc-*`, `warning-bg/-text/-border` y `destructive-light`; en stats, `bg-chart-N`; en manage, ningún token de marca ni de estado salvo destructive.
5. **Bloqueante. En dashboard, `TooltipContent` sin `className` o `Tooltip` sin `TooltipProvider` en el mismo componente.** Sin `className` sale transparente (`bg-popover` no existe ahí). Sin provider propio, los tests que montan el componente suelto se caen: Radix lanza «`Tooltip` must be used within `TooltipProvider`», y el de `App.tsx:195` no los cubre (lo explica `DeviceHealthPanel.tsx:595-605`). Un grep por línea no sirve: Prettier parte el `<TooltipContent` en varias líneas y el `className` queda abajo (como `DeviceCard.tsx:633-636`), así que se mira la etiqueta completa:
   ```bash
   T() { git diff --name-only --diff-filter=d origin/main...HEAD -- apps/accounts/front/dashboard | grep -E '\.tsx$' | grep -v '\.test\.'; }
   T | xargs -r perl -0ne 'while (/<TooltipContent\b[^>]*>/gs) { print "$ARGV: $&\n" unless $& =~ /className/ }'
   T | xargs -r grep -l '<Tooltip>' | xargs -r grep -L '<TooltipProvider'
   ```
   Miran los archivos enteros: quédate con lo que agregó el PR. En la captura: un tooltip sin fondo.
6. **Bloqueante. Chip o insignia a mano en un front que tiene Badge** (dashboard, account, conversations, communities, panel, manage, backoffice). `D | grep -E 'rounded-full' | grep -E 'px-[0-9.]+' | grep -E 'py-(0[.]5|px|0|1)( |"|$)'`. En chat, stats, nova y la librería (sin Badge): un solo shell de clases con mapa de estado a tokens, no uno nuevo por archivo.
7. **Bloqueante. Badge o Button con colores pisados por `className`.**
   ```bash
   D | grep -E '<(Badge|Button)[^>]*className=[^>]*(bg|text|border)-([[]#|[a-z]+-[0-9]{2,3}|fc-|dash-|status-|success|warning|destructive|primary|accent|muted)'
   ```
   Solo mira colores: `text-xs`, `text-[10px]`, `border-dashed` o `border-0` no cuentan. Lo correcto es la variante; si falta, se agrega al primitivo con su caso de test en un archivo nuevo. En dashboard no hay excepción: su Badge ya tiene variantes y las que falten (`muted`, `accent`, `dashed`) se agregan. Excepciones transitorias, las de `antipatrones.md`: en account y communities, `<Badge variant="outline">` con tokens de estado o de marca (`success`, `warning-*`, `destructive*`, `fc-accent-purple`, con el borde como ring) mientras su Badge no tenga esas variantes (§5); en stats, el CTA `<Button className="bg-fc-accent-purple text-fc-on-accent hover:bg-fc-accent-purple/90">` (§9).
8. **Sugerencia. `<button>` a mano que copia Button.** `D | grep -E '<button[^>]*className=[^>]*(bg-|rounded-[[]20px[]]|h-(8|9) )'`. Excepciones: chat no tiene Button; segmentados con `aria-pressed` y tarjetas seleccionables.
9. **Bloqueante. Primitivo, componente de shadcn o dependencia nuevos sin necesidad, o `packages/frontend-library` tocada por un caso de una app.** `git diff --stat origin/main...HEAD -- "$F/src/components/ui" "$F/package.json" "$F/components.json" packages/frontend-library`. Un primitivo nuevo se acepta si reemplaza copias que ya existen y trae su test. Una variante nueva en un primitivo que ya existe, con su test, es válida.

## Fila, alineación y textos

10. **Bloqueante. Una fila mezcla lenguajes visuales.** En la captura: chips de la misma fila con distinto alto, radio, peso o borde. En el diff: en la misma fila conviven `Badge` y un `<span>` o `<button>` estilado a mano, o `font-normal` junto a `font-semibold`. El chip `dashed` (borde punteado sin color, con `py-px`) es válido si mide lo mismo que los demás (20 px en dashboard). Excepción: los chips de cola de `DeviceCard` (fijados por `DeviceCard.test.tsx:238-252`).
11. **Bloqueante. Elementos desalineados.** En la captura, con zoom: chips y contadores de una fila comparten el eje vertical. En el diff: `D | grep -E 'items-center' | grep -E 'justify-between'` y mira si un hijo es «etiqueta + contenido» y el otro no (caso DeviceCard: la etiqueta va en su fila o el contenedor usa `items-end`, y para eso los dos lados miden lo mismo).
12. **Bloqueante. Número sin texto que diga qué es.** En la captura: ningún número solo dentro de un chip (salvo en una columna con encabezado). En el diff: un `aria-label` fijo (como «Ver grupos») en un control que muestra una cifra la tapa; la cifra tiene que estar en el nombre accesible. Excepción: los chips de cola de `DeviceCard` (`DeviceCard.test.tsx:238` fija el texto del gris en la cifra sola; su `aria-label` la incluye).
13. **Bloqueante. Texto sin i18n** (no aplica a backoffice ni manage). `D | grep -E '(aria-label|title|placeholder|alt)="[^"{]*[A-Za-zÁÉÍÓÚáéíóúñ]{3}'` y `D | grep -E '>[^<>{}]*[A-Za-zÁÉÍÓÚáéíóúñ]{3,}[^<>{}]*<'`. Después corre el test de paridad del front: `src/locales/__coverage__.test.ts` (accounts y conversations), `src/i18n/parity.test.ts` (communities), `src/lib/i18n.test.ts` (stats), `npm run typecheck` (nova) o `node --test 'stories/**/*.test.js'` (librería). Chat no tiene test de paridad global: corre `pnpm exec vitest run src/locales` (sus `*.i18n.test.ts`) y revisa a mano que cada clave nueva esté en `es.json`, `en.json` y `pt.json`. Una clave con plural en pt necesita `_zero` si «0» se leería en singular.
14. **Bloqueante. Voseo o nombre de proveedor en un texto.** Corre `src/locales/es.voseo.test.ts` (accounts), `src/locales/noVoseo.i18n.test.ts` y `src/locales/noProviderNames.i18n.test.ts` (conversations y chat) y `src/messages/__tests__/es-neutral-spanish.test.ts` (panel). En los demás: `git diff origin/main...HEAD -U0 -- "$F/src/locales" "$F/src/i18n" "$F/src/messages" | grep -iE '^[+].*(z-?api|funapi)'`. En la UI se dice «Cloud API» o «QR».

## Accesibilidad, teclado y tema

15. **Bloqueante. Ícono decorativo sin `aria-hidden`** en dashboard, account, auth, conversations, chat, communities, stats y nova (lucide 0.462 y 0.474 no lo ponen) y en los íconos propios de la librería. `D | grep -E '<[A-Z][A-Za-z0-9]* [^>]*(size=[{]|size-[0-9]|h-[0-9.]+ w-[0-9.]+)' | grep -v aria-hidden`. En panel, manage y backoffice lucide lo pone solo; en la librería, heroicons también.
16. **Bloqueante. Botón de solo ícono sin nombre accesible.** `D | grep -E 'size="icon' | grep -v aria-label` y, en la captura, cualquier botón sin texto. El nombre va con `aria-label={t(...)}` (o `t.x` en nova).
17. **Bloqueante. Algo solo funciona con el mouse.**
   ```bash
   D | grep -E 'onMouseEnter|group-hover:' | grep -vE 'focus-within|focus-visible|group-focus|onFocus'
   D | grep -E '<(div|span|li|tr)[^>]*onClick' | grep -v 'role='
   D | grep -E '(^|[ <])title=[{"]'
   ```
   El tercero busca `title` usado como tooltip (solo aparece con el mouse): si el `title` es la única explicación visible de un control, se pide el Tooltip del front (en dashboard, Radix con su `TooltipProvider`). En `main` marca `SyncedGroupsChip.tsx:20` y `DeviceCard.tsx:759`, `:866` y `:929`. En el video: Tab llega, el foco se ve y el tooltip abre. Excepciones: los `onMouseEnter` de chat que mueven el `activeIndex` de una lista, y los `title` de `SyncedGroupsChip` y del chip de cola de `DeviceCard`, fijados por `SyncedGroupsChip.test.tsx:37`, `DeviceCard.syncedChip.test.tsx:75` y `DeviceCard.test.tsx:238-252` (pasarlos a Tooltip pide el OK de quien cuida esos tests).
18. **Bloqueante. Modo oscuro roto.** `D | grep -E '[[]#' | grep -v 'dark:'` y `D | grep -E 'prefers-color-scheme'`. En la captura en oscuro: ningún texto oscuro sobre fondo oscuro ni bloques claros sueltos.
19. **Bloqueante. Faltan estados en un bloque nuevo.** Si el PR CREA un bloque que carga datos o tiene acciones, el diff y las capturas cubren: cargando (`Skeleton` + texto con `role="status"`), error (`role="alert"` + reintento), vacío, deshabilitado con explicación y sin permiso (`WriteButton` en panel, aviso de solo lectura en dashboard). En un bloque que ya existía basta con que no pierda los estados que tenía (en el contador de grupos de `DeviceCard`: la carga, ahora con texto `sr-only`); no se piden estados que su dato no tiene. Para ver qué hay: `D | grep -E 'role="(status|alert)"|Skeleton|EmptyState|ErrorState|SectionError|SectionSkeleton|WriteButton'`.

## CSS y capas

20. **Bloqueante. `!`, `!important` o z-index suelto.**
   ```bash
   D | grep -E '!important|[]a-z0-9)]!( |"|'\''|`|$)|[ "'\''`]![a-z][a-z0-9]*-[a-z0-9.[]'
   D | grep -E '(^|[ "'\''`:])z-([0-9]+|[[][0-9]+[]])( |"|'\''|`|$)'
   D | grep -E 'Content[^>]*z-[0-9[]'
   ```
   El primero pide un guion después del `!` prefijo, así deja fuera las negaciones de JS (`!readOnly`, `!planBlocked`) y atrapa el sufijo antes de una comilla simple (`-bottom-0.5!'`, `DeviceCard.tsx:688`). El segundo marca todo z de la escala o arbitrario: mira cada uno en un `absolute` o `fixed` fuera de un primitivo (atrapa el `z-50` del tooltip a mano de `DeviceCard.tsx:845`). Excepciones documentadas: handles de React Flow en conversations (con tokens), `top-1/2!` del tooltip generado de manage y los `!important` ya comentados en el CSS de cada front.
21. **Bloqueante. Borde de color que no se va a ver** (dashboard, account, conversations, chat, communities, stats, panel y backoffice, por la regla `*` de `border-color` sin capa; archivo:línea en `fronts.md`. No aplica a nova ni manage).
   ```bash
   D | grep -oE 'border-([trblxyse]-)?([a-z]+-[0-9]{2,3}|[[]#[^]]*[]]|dash-[a-z-]+|fc-[a-z-]+|status-[a-z-]+|success|warning|destructive|primary|transparent)[^[:space:]"'\''`]*' \
     | grep -vE '^border-([trblxyse]-)?dash-border$' | sort | uniq -c
   ```
   Bloqueante cuando el color pedido es distinto del gris que pinta la regla (`status-*`, `warning`, `primary`, `transparent`, hex…; p. ej. `border-warning` en `DeviceCard.tsx:568`). En dashboard, `border-dash-border` y `border-border` quedan fuera: pintan `--color-border`, casi igual (#D9DCE3 contra #DFE4EA; iguales en oscuro); a lo sumo, Sugerencia «clase muerta». Un `border-dashed` sin color (la variante `dashed`) es válido. Lo correcto es `ring-1 ring-inset ring-<token>`; si el elemento trae `border`, con `border-0` y el alto compensado (`py-0.75` en un Badge de `py-0.5`). En la captura, el borde se ve.
22. **Sugerencia. Tamaño de texto arbitrario.** `D | grep -oE 'text-[[][0-9.]+px[]]' | sort | uniq -c`. Usar `text-xs` o `text-sm`; nunca `text-[8px]` ni `text-[9px]` en texto legible. En backoffice, `text-[13px]` es su escala.
23. **Sugerencia. Paleta cruda para estados o `className` armado con template string.** `D | grep -E '(bg|text|border|ring)-(gray|zinc|slate|neutral|red|amber|yellow|orange|green|emerald|blue|sky|indigo|purple|violet)-[0-9]{2,3}'` y `D | grep -E 'className=[{]`'`. Mejor tokens del front (o Badge/Alert con variante) y `cn()`. En la librería y en nova, la paleta con su par `dark:` es la receta aceptada cuando no hay token.

## Tests y alcance

24. **Bloqueante. Se editó un test que ya existía para que pase** (en accounts lo prohíbe `frontend-dev.md:14`; en los demás fronts, pide la justificación). `git diff --diff-filter=M --stat origin/main...HEAD -- '*.test.*' '*.spec.*'` y, si aparece alguno, su diff (`git diff origin/main...HEAD -- <archivo>`): cambiar o borrar una aserción que ya existía es Bloqueante. Los casos de una variante nueva van en un archivo de test nuevo junto al primitivo (`Badge.variants.test.tsx`, como `ConnectionChips.tooltip.test.tsx` o `DeviceCard.syncedChip.test.tsx`), así que no aparecen en esta lista. Además: el PR corre los tests del front (comandos en `fronts.md`) y una variante nueva de un primitivo trae su caso de test.
25. **Bloqueante. Fuera de alcance.** Rediseño de la pantalla, cambio de identidad visual (colores de marca, radios, Inter, tamaños base de los primitivos), una regla global de CSS cambiada de paso o los valores por defecto de un primitivo compartido cambiados por un solo consumidor. Cómo: `git diff --stat origin/main...HEAD` contra lo que pide el issue, mirando en especial `components/ui/` y el CSS de tokens. En el Caso 1 de `SKILL.md`, tocar `Button.tsx`, los mapas de estado, la píldora de estado sin agrupar o el chip rojo de la cola es fuera de alcance.

## Veredicto

- Sin evidencia antes/después: «No verificado» (también si el front no se pudo levantar y el PR lo declara).
- Si la corrección pedida obliga a cambiar un test que ya existe y el PR lo avisa sin editarlo: «No verificado» y se pide el OK humano para ese test; no se rechaza.
- Con algún Bloqueante: se piden cambios, citando `archivo:línea` y la corrección (`antipatrones.md`).
- Sin Bloqueantes: se aprueba; las Sugerencias quedan como comentarios.
