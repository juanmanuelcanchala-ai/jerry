---
name: funnelchat-frontend
description: Úsala SIEMPRE que crees, cambies o revises UI en un front de FunnelChat (archivos .tsx, .jsx o .css bajo apps/*/front, apps/backoffice, apps/nova/**/frontend o packages/frontend-library) y también al revisar un PR que los toque. FunnelChat usa shadcn por front; trae los primitivos y tokens reales de cada uno, las reglas de UI, casos resueltos y cómo verificar.
---

# FunnelChat frontend

Para quien programa o revisa UI en FunnelChat: programador (frontend-dev), revisor, QA y cualquier agente que toque pantallas. FunnelChat usa shadcn, pero **cada front tiene su propio kit**: los nombres se parecen, pero las variantes y los tokens cambian. Si esta skill choca con `funnelchat-design` o con `apps/super-agents/.claude/skills/orquestacion/panel.md`, mandan esta skill y el código de `origin/main` (esas guías están desactualizadas: `reference/antipatrones.md`, sección 19).

- `reference/fronts.md`: inventario de cada front (primitivos con variantes, tokens, i18n y tests).
- `reference/antipatrones.md`: errores reales con archivo:línea y cómo se corrigen.
- `reference/revisor.md`: checklist del PR, con Bloqueante o Sugerencia y cómo detectar cada punto.

## 1. Antes de tocar UI

1. Ubica el front en la tabla de la sección 2 y lee su ficha en `reference/fronts.md`.
2. Confirma lo que hay: `ls <front>/src/components/ui`, `components.json` (si existe) y el CSS de tokens.
3. Antes de usar un token, comprueba que existe en ESE front: `grep -n -- '--color-<token>' <css del front>`. Si no aparece, Tailwind 4 no genera la clase y el elemento queda sin color, sin ningún error.
4. Busca un componente que ya resuelva el caso (primitivo o del dominio) y usa su test vecino como modelo.

## 2. FunnelChat usa shadcn: reutiliza antes de crear

Orden: primitivo de `components/ui` del propio front → componente del dominio que ya existe → variante nueva en el primitivo, con su test → solo entonces algo nuevo. `@funnelchat-dev/frontend-library` les da a las apps layout, modales de plan y constantes, **no primitivos de UI**, y no puede importar los de una app.

| Front | Carpeta de primitivos y archivos | Lo que más muerde |
|---|---|---|
| accounts dashboard | `apps/accounts/front/dashboard/src/components/ui/`: Badge, Button, Card, Checkbox, Dialog, Input, Label, Popover, Select, Separator, Skeleton, Sonner, Switch, Table, Tabs, Textarea, Toast, Toaster, Tooltip (`.tsx`) | Tokens `dash-*`, `status-*`, `health-tooltip-*`. Badge: `success`, `warning`, `destructive`, `neutral` (y `badgeVariants` para un `<button>`; `neutral` es el gris de «pendiente», ≈1,9:1 en claro: no sirve para un contador). `TooltipContent` siempre con `className` (`bg-popover` no existe) y cada `Tooltip` dentro de un `TooltipProvider` del propio componente. Raíces `DialogRoot` y `PopoverRoot`. No hay DropdownMenu: usa `DeviceMenu.tsx` |
| accounts account | `apps/accounts/front/account/src/components/ui/`: Alert, AlertDialog, Badge, Button, Card, Checkbox, ColumnsDropdown, Dialog, DropdownMenu, Input, Label, NotFound, PhoneInput, Popover, RadioGroup, ResizeHandle, Select, Separator, SettingsTabs (+ `.css`), Skeleton, Slider, Sonner, Switch, Table, TablePagination, Tabs, Toast, Toaster, Tooltip, `selectStyles.ts`, `useToast.ts` | Tokens shadcn completos + `fc-*`. Badge: `default`, `secondary`, `destructive`, `outline` (sin success: usa `Alert` o los colores de `StatusBadge.tsx`). Tabs hechas a mano (`value` y `onValueChange` obligatorios). `modules/billingUnified` usa su CSS `.fcx` a propósito |
| accounts auth | `apps/accounts/front/auth/src/components/ui/`: PhoneInput (+ `.css`) | Sin shadcn, sin cva ni Radix: `.fc-input`, `.fc-btn-primary`, `.fc-btn-google` y las constantes de `components/passwordPages/styles.ts`. fallbackLng `en` |
| backoffice | `apps/backoffice/src/components/ui/`: badge, button, card, data-table, date-picker, input, misc, overlays, select (minúscula) | API propia: `<Badge tone>`, Button `primary/secondary/ghost/danger/danger-ghost/link`, tooltip `Tip`. Sin i18n (solo español). `muted` es color de texto. Tokens en `src/app/globals.css` |
| conversations | `apps/conversations/front/conversations/src/components/ui/`: Alert, AlertDialog, Avatar, Badge, Button, ButtonTextInput, Calendar, Card, Checkbox, CircularProgress, Collapsible, ColumnsDropdown, ContextMenu, Dialog, DropdownMenu, Input, Label, NotFound, PhoneInput, Popover, Progress, RadioGroup, ResizeHandle, ScrollArea, Select, Separator, Sheet, Skeleton, Slider, Sonner, Switch, Table, TablePagination, Tabs, Textarea, Toast, Toaster, Tooltip + dominio (AsyncFlowSelect, AsyncTagSelect, AsyncTemplateSelect, CountrySelect, DeviceCell, DeviceMultiSelector, DeviceSelector, TemplateQualityBadge, WhatsAppMessageInput) | Badge: `default`, `secondary`, `destructive`, `success`, `warning`, `outline`. `* { @apply border-border }` sin capa: un `border-<color>` no aplica. `fc-accent-blue` no existe. Toasts con `toast` de sonner |
| chat | `apps/conversations/front/chat/src/components/ui/`: Dialog, HintTooltip, KeyHint, Skeleton, alert-dialog, tooltip | NO hay Button, Badge, Input ni Popover. Botón de ícono: `HintTooltip` (nada de Radix Tooltip: en embed, Escape cierra el iframe). Sin `fc-*`, `warning-bg/-text/-border` ni `destructive-light`. Popover dentro de Dialog: `IN_DIALOG_POPOVER_Z` |
| communities | `apps/communities/front/src/components/ui/`: Alert, AlertDialog, Avatar, Badge, Button, Calendar, Card, Checkbox, CircularProgress, Collapsible, Dialog, DropdownMenu, EmojiCatalog, EmojiPicker, Input, Label, LazyChunkErrorBoundary, MarqueeText, NotFound, PhoneInput, Popover, Progress, RadioGroup, ReactionPicker, ScrollArea, Select, Separator, Sheet, Skeleton, Slider, Sonner, SortableTabs, Switch, Table, TablePagination, Tabs, Textarea, Toast, Toaster, Tooltip, `selectStyles.ts`, `table-horizontal-nav/` | Badge `success` y `warning` son GRISES (zinc): los colores están en `Alert.tsx`. Tiene `components.json`, pero `npx shadcn add` crea archivos en minúscula y con estilos ajenos. i18n por namespaces. No pases `z-*` a un `*Content` |
| stats | `apps/stats/front/src/components/ui/`: AlertDialog, Button, Dialog, DropdownMenu, Input, Label, NotFound, Popover, Select, Skeleton, Sonner, Toast, Toaster, Tooltip, chart | Sin Badge, Card, Tabs ni Switch (se copian de communities cambiando hex por tokens). Pill con tokens en `modules/stats/pages/Support/index.tsx:167-179`. Colores de gráfico con `hsl(var(--chart-N))`. Texto sobre morado: `text-fc-on-accent` |
| super-agents panel | `apps/super-agents/front/panel/src/components/ui/` (kebab-case): accordion, alert, alert-dialog, badge, button, calendar, card, checkbox, collapsible, context-editor/, data-table/, dialog, dropdown-menu, empty-state, form, input, label, plan-gate, popover, progress, searchable-multi-select, searchable-select, select, separator, sheet, skeleton, skeletons, slider, switch, table, tabs, textarea, timezone-select, toast, tooltip, upgrade-modal, use-confirm-dialog, write-button | shadcn new-york (Radix, `asChild`). `bg-primary` es casi negro: el morado es `fc-accent-purple`. Acción que muta: `WriteButton`. `Tooltip` trae su provider. Textos con next-intl |
| super-agents manage | `apps/super-agents/front/manage/src/components/ui/` (kebab-case): alert, alert-dialog, avatar, badge, breadcrumb, button, calendar, card, chart, checkbox, collapsible, command, dialog, dropdown-menu, form, input, input-group, label, popover, searchable-select, select, separator, sheet, sidebar, skeleton, switch, table, tabs, textarea, tooltip | shadcn base-nova sobre Base UI: se compone con `render={<Button />}`, nunca `asChild`. Sin tokens de marca ni de estado (solo `destructive`). Sin i18n |
| nova | `apps/nova/nova/frontend/src/components/ui/`: button, textarea, tooltip | Sin shadcn ni Radix. Aquí `bg-primary` SÍ es el morado. Tooltip propio `<Tooltip label side align>`. i18n propio con `useT()`. Sin Dialog ni Popover: agregarlos es una dependencia nueva (decisión humana) |
| frontend-library | `packages/frontend-library/stories/` (sin `components/ui`) | No es shadcn: headlessui, sin `cn` ni cva. Modal: `FunnelchatModalManager`; tooltip: `fc-tooltip-host` + `data-tooltip`; botones secundarios: `BTN_SECONDARY` y `BTN_GHOST`; relleno de marca: `PRIMARY_BUTTON` (`payment-failed-modal/PaymentFailedView.jsx:21-22`, local: `bg-[#6465DB] hover:bg-[#595bbf]` con texto blanco en los dos temas). No copies `BTN_PRIMARY` (`bg-fcl-brand text-white`: 3,5:1 en oscuro) ni `PRIMARY_CTA_CLASS` (`text-[14.5px]`, hover #5354C4): `antipatrones.md` §2, §9 y §14. Tokens `fcl-*`; z-index de `constants/layers.js`. Clases siempre completas, nunca armadas por partes |
| whalinks | `apps/whalinks/resources/views/` (Blade) | Tailwind 3 sin componentes; tokens en `resources/css/app.css`; textos con `__('messages.*')` |

## 3. Reglas de oro

1. **Nada de hex ni colores arbitrarios.** Primero la variante del primitivo, después el token del front; si el color no tiene token, se agrega una sola vez en el CSS (`:root`, `.dark` y `@theme`) y se usa por nombre. Nunca `text-[#6564DB] dark:text-[#a5a6f0]` ni «hex + `dark:token`»: el token ya cambia solo. Excepciones válidas: el preview que imita a WhatsApp, marcas de terceros (Google, Calendly) y, en la librería, el relleno `bg-[#6564DB]` con texto blanco (`stories/index.css:71-73`).
2. **Un solo lenguaje visual por fila.** Lo que convive en una fila usa el mismo componente (`Badge`, o `badgeVariants` si es clicable), la misma altura (20 px en dashboard: `py-0.5 text-xs`; un chip con borde compensa con `py-px`), el mismo peso y el mismo radio. Si un chip necesita otro aspecto (punteado, morado, tenue), es una **variante** del Badge con su caso de test en un archivo nuevo, no clases sueltas.
3. **Alineación.** Centra contra los chips, no contra la etiqueta. Si un lado tiene «etiqueta + chips» y el otro solo chips, la etiqueta va en su propia fila (o el contenedor usa `items-end`, si los dos lados miden lo mismo). Revisa la captura con zoom.
4. **Estados.** Todo bloque nuevo cubre vacío, cargando (`Skeleton` + texto `sr-only` con `role="status"`), error (`role="alert"` + reintento, como `SectionError`), deshabilitado (dice por qué: Tooltip sobre un envoltorio enfocable, como `ReadOnlyAction.tsx` de conversations) y sin permiso (`WriteButton` en panel; aviso de solo lectura en dashboard). Un bloque que ya existía no pierde los estados que tenía, y no se le inventan estados que su dato no tiene.
5. **i18n es, en y pt.** Texto visible, `aria-label`, `title`, `alt`, `placeholder` y toasts van con `t()` y la clave en los tres idiomas del MISMO front (hay tests de paridad). En es se trata de «tú», nunca de «vos». Solo backoffice y manage no tienen i18n.
6. **Dark mode.** Va por clase `.dark` en `<html>`, nunca por `prefers-color-scheme`. Los tokens traen su valor oscuro: no dupliques con `dark:`. Toda captura de un cambio de color se mira también en oscuro.
7. **Responsive, táctil y teclado.** Nada que solo aparezca con el mouse: tooltip con el primitivo del front (el de Radix abre con foco; `title` no es un tooltip), acciones con `group-hover` llevan también `focus-visible` o `focus-within`, y un `<div onClick>` es un `<button type="button">`. Prueba a unos 375 px y con Tab.
8. **Accesibilidad.** Íconos decorativos con `aria-hidden="true"` donde lucide no lo pone solo (dashboard, account, auth, conversations, chat, communities, stats y nova, y los íconos propios de la librería). Botón de solo ícono con `aria-label={t(...)}`. Ningún estado solo por color. Foco visible con un token que exista (`focus-visible:ring-dash-primary` en dashboard); `badgeVariants` no trae foco, así que un chip clicable lo suma.
9. **Textos de producto.** Cortos, en el tono de las claves que ya existen (p. ej. `{{count}} grupos en Funnelchat`), sin jerga técnica ni nombres de proveedor (en la UI se dice «Cloud API» o «QR»; conversations y chat lo prueban con `noProviderNames.i18n.test.ts`). Todo número dice qué cuenta.
10. **Evidencia antes/después.** Cambio puntual: una imagen con «ANTES (main)» y «DESPUÉS» lado a lado. Flujo de 3 pasos o más: video de 60 s como máximo. Sin evidencia, el revisor deja el PR en «No verificado». Si el front no se pudo levantar (dashboard sin token, sección 6), el PR lo dice.

## 4. Trampas que se repiten

- `cn()` siempre, no template strings: `tailwind-merge` deja la última clase, así un `className` reemplaza la del primitivo. Por eso mismo, `className="z-20"` en un `TooltipContent` le quita su capa y lo deja debajo de los diálogos.
- Capas: no inventes `z-[N]`. La pone el primitivo (overlays `z-[400]` y flotantes `z-[500]` en conversations, communities y stats; `z-[1000]` en Tooltip y Select de dashboard; `IN_DIALOG_POPOVER_Z` en chat; `constants/layers.js` en la librería).
- Nada de `!` ni `!important` para ganar estilos: arregla el primitivo o pasa la clase por `cn()`.
- Borde de color en dashboard, account, conversations, chat, communities, stats, panel y backoffice (no en nova ni manage, que la tienen en `@layer base`): una regla `*` de `border-color` sin `@layer` le gana a todo `border-<color>`, así que el borde siempre sale del color `--border` (archivo:línea de cada front en `fronts.md`). Para un borde de color: `ring-1 ring-inset ring-<token>`. Si el elemento ya trae `border` (el Badge de account, conversations, communities y panel), cámbialo por el ring sin mover el alto: `border-0 py-0.75 ring-1 ring-inset ring-<token>` (16 + 3 + 3 = 22 px, lo mismo que con borde). Un borde gris o punteado sin color sí sirve tal cual.
- Tooltip en dashboard: todo `<Tooltip>` va dentro de un `<TooltipProvider delayDuration={200}>` del mismo componente, como `ConnectionChips.tsx:114` y `:159`, `DeviceCard.tsx:621` y `DeviceHealthPanel.tsx:609`. Los tests que ya existen montan los componentes sin provider y Radix lanza «`Tooltip` must be used within `TooltipProvider`» (lo explica `DeviceHealthPanel.tsx:595-605`); el de `App.tsx:195` no alcanza.
- Tamaños: ningún front tiene escala `--text-*`. Usa `text-xs` o `text-sm`; nada de `text-[12.5px]` ni `text-[9px]` (backoffice ya usa `text-[13px]` como escala: respétala).
- Tests que fijan clases, textos o atributos de la tarjeta de un número (dashboard): `DeviceCard.test.tsx:238-239` (chip de cola conectado: texto `/^5$/`, sin rojo), `:252` (`/FE2F2F/` en el chip de cola rojo), `:279` (`getByText('7')`: la cifra sola en un nodo), `:295` (`getByRole('button', { name: /grupos/i })` mientras carga), `:522-538` (`w-full`, `rounded-[20px]`, `h-7`), `DeviceCard.grouping.test.tsx:123` (`border-dashed`), `ConnectionChips.test.tsx:57` (`text-status-error`), `SyncedGroupsChip.test.tsx:37` y `DeviceCard.syncedChip.test.tsx:75` (`title="Ver en Grupos"`).
- En accounts, frontend-dev no edita tests que ya existían (`apps/accounts/.claude/agents/frontend-dev.md:14`). Si una corrección pedida obliga a cambiar uno, esa parte queda fuera del PR: se avisa al orquestador y se pide el OK. Los casos nuevos van en archivos de test nuevos (`Badge.variants.test.tsx`, como ya hacen `ConnectionChips.tooltip.test.tsx` y `DeviceCard.syncedChip.test.tsx`), así no se modifica ninguno que ya existía.

## 5. Casos

### Caso 1. Fila «Conexiones» de la tarjeta de un número (dashboard)

Archivos: `apps/accounts/front/dashboard/src/modules/devices/components/DeviceCard.tsx`, `ConnectionChips.tsx`, `SyncedGroupsChip.tsx` y `src/components/ui/Badge.tsx`.

Qué estaba mal:
- Cuatro lenguajes en una fila. «+ Cloud API» es un `<button>` que copia a mano las clases del Badge (`ConnectionChips.tsx:123`: mismos `rounded-full px-2 py-0.5 text-xs font-semibold`) y les suma un borde punteado: por ese borde mide 22 px, contra 20 px del resto. «QR» es `<Badge variant="success">`. «75» es un `<button>` `bg-gray-100 rounded-full` de peso normal (`DeviceCard.tsx:828-834`). «Grupos sincronizados» es otro `<button>` de peso normal con `bg-[#6564DB]/15` (`SyncedGroupsChip.tsx:17-24`). En peso desentonan «75» y «Grupos sincronizados»; el chip de Meta, además, pinta un Badge con hex (`ConnectionChips.tsx:141`).
- El tooltip del «75» está hecho con `onMouseEnter` y un `div absolute z-50 bg-[#1A1A32]` (`DeviceCard.tsx:832-848`): no abre con teclado ni en táctil, y usa hex y un z suelto. «Grupos sincronizados» usa `title` como tooltip (`SyncedGroupsChip.tsx:20`).
- «75» no dice qué es, y su `aria-label` («Ver grupos») tapa la cifra. El `Loader2` (`DeviceCard.tsx:838`) no tiene `aria-hidden` ni texto de carga.
- El contenedor (`DeviceCard.tsx:781`) es `flex items-center justify-between`: a la izquierda va «etiqueta (unos 20 px) + chips» y a la derecha solo los contadores, que se centran contra todo el bloque y quedan unos 12 px más arriba que los chips.

Alcance: los cuatro chips de la fila y la alineación. No se tocan `components/ui/Button.tsx`, los mapas de estado (`hooks/useDeviceStatus.ts:16-31`, `DeviceCard.tsx:86-92`, `DeviceTableCells.tsx:31-34`), el Badge de suspendido (`DeviceCard.tsx:789`), la píldora de estado sin agrupar (`DeviceCard.tsx:807-821`) ni los chips de cola (`DeviceCard.tsx:854-882`; a lo sumo, el gris pasa a `muted`: paso 8). Cada uno de esos es otro issue.

Cómo queda bien. Es un cambio de estructura: los tramos marcados «sin cambios» se dejan como están en `main`.

```tsx
// Imports: badgeVariants (@/components/ui/Badge); Tooltip, TooltipContent, TooltipProvider y
// TooltipTrigger (@/components/ui/Tooltip); CHIP_TOOLTIP_CLASS (./ConnectionChips, paso 3).
// En el cuerpo del componente: const groups = device.groups_total; // null o undefined = cargando
<div className="flex flex-col gap-1">
  <span className="text-xs text-dash-text-muted">
    {/* la misma etiqueta de hoy (connections_label o status_label), sin cambios */}
  </span>
  <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-2">
    <div className="shrink-0">
      {/* ternario actual (suspendido / ConnectionChips / píldora de estado), sin cambios */}
    </div>
    <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
      {showGroupsCounter && (
        <TooltipProvider delayDuration={200}>
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                onClick={() => navigateGroups(device.id)}
                className={cn(
                  badgeVariants({ variant: 'muted' }),
                  'shrink-0 gap-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-dash-primary'
                )}
              >
                <Users size={12} aria-hidden="true" />
                {groups === null || groups === undefined ? (
                  <>
                    <Loader2 size={12} className="animate-spin" aria-hidden="true" />
                    <span className="sr-only">{t('devices.detail.groups_loading')}</span>
                  </>
                ) : (
                  <>
                    <span>{groups}</span>{' '}
                    <span>{t('devices.detail.groups_unit', { count: groups })}</span>
                  </>
                )}
              </button>
            </TooltipTrigger>
            <TooltipContent side="bottom" align="start" sideOffset={6} className={CHIP_TOOLTIP_CLASS}>
              {t('devices.detail.groups_tooltip')}
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      )}
      <SyncedGroupsChip device={device} onClick={() => navigateGroups(device.id)} />
      {/* chips de cola, sin cambios (paso 8) */}
    </div>
  </div>
</div>
```

Pasos:
1. **«75»**: `<button type="button">` con `cn(badgeVariants({ variant: 'muted' }), …)`. `muted` es una variante nueva de `Badge.tsx`: `bg-dash-bg text-dash-text-body` (≈4,5:1 en claro, como el gris de hoy; ≈7,8:1 en oscuro). No uses `neutral`: es `bg-dash-border text-dash-text-muted` (≈1,9:1 en claro) y es el aspecto de «pendiente / Sin conectar» (`ConnectionChips.tsx:150`, `Badge.test.tsx:29`), así que el contador se vería apagado.
2. **Texto del «75»**: la cifra en su propio `<span>` y la unidad en otro, sin `aria-label`. El nombre accesible queda «7 grupos», y siguen pasando `DeviceCard.test.tsx:279` (`getByText('7')`, que pide un nodo con la cifra sola) y `:295` (`getByRole('button', { name: /grupos/i })` mientras carga). Claves nuevas en es, en y pt: `devices.detail.groups_unit_zero`, `_one` y `_other` (es «grupos», «grupo», «grupos»; en «groups», «group», «groups»; pt «grupos», «grupo», «grupos») y `devices.detail.groups_loading` («Cargando grupos…», «Loading groups…», «Carregando grupos…»: tiene que nombrar los grupos). `_zero` hace falta: en pt, `Intl.PluralRules('pt').select(0)` da `one`, y con 0 grupos (el valor por defecto de los fixtures) diría «0 grupo». i18next busca `_zero` cuando `count === 0`, y `__coverage__.test.ts` pide la clave en los tres idiomas. Hoy solo existen `devices.detail.groups_tooltip` y `modals.device_settings.groups_count`.
3. **Tooltip del «75»**: el de `@/components/ui/Tooltip`, dentro de su propio `<TooltipProvider delayDuration={200}>` (paso 7), con `className={CHIP_TOOLTIP_CLASS}`. Hoy `CHIP_TOOLTIP_CLASS` es una `const` local de `ConnectionChips.tsx:17`, sin `export`: el PR le agrega `export` y la importa desde ahí, en vez de crear una quinta copia (eslint lo permite: `react-refresh/only-export-components` tiene `allowConstantExport: true`).
4. **Morado**: token `dash-accent` en `src/index.css`: `--color-dash-accent: var(--dash-accent)` en `@theme`, y `--dash-accent` con `#6564DB` en `:root` y `#a5a6f0` en `.dark`, con el formato de los demás `dash-*` (`index.css:101-106` y `:148-153`). Variante `accent` en `Badge.tsx`: `bg-dash-accent/10 text-dash-accent` (el tono de hoy, ≈4,2:1 en claro; subirlo es otro issue). La usan el chip de Meta (`ConnectionChips.tsx:141` pasa a `<Badge variant="accent">`) y `SyncedGroupsChip`, con `className={cn(badgeVariants({ variant: 'accent' }), 'shrink-0 gap-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-dash-primary')}`, CONSERVANDO `title`, `aria-label` y `data-testid="synced-groups-chip"`. Su `title` no pasa a Tooltip en este PR: `SyncedGroupsChip.test.tsx:37` y `DeviceCard.syncedChip.test.tsx:75` (que corre en la tarjeta y en la fila de la tabla) exigen `title="Ver en Grupos"`, y un `title` junto a un Tooltip mostraría dos a la vez. Queda como pendiente que se avisa: necesita el OK de quien cuida esos tests (y, cuando se haga, su propio `TooltipProvider`).
5. **«+ Cloud API» y «+ QR»**: un solo camino, la variante `dashed` en `Badge.tsx`: `border border-dashed bg-transparent py-px text-dash-text-muted`, sin color de borde (la regla global lo pinta con `--color-border`: `DeviceCard.tsx:581-613`). Se usa con `cn(badgeVariants({ variant: 'dashed' }), 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-dash-primary')` en `ConnectionChips.tsx:123`. `py-px` compensa el borde: 16 de texto + 2 de padding + 2 de borde = 20 px, lo mismo que los demás chips. `cn()` hace que `py-px` reemplace al `py-0.5` de la base (sin `cn`, quedan las dos clases). Sigue llevando `border-dashed` (`DeviceCard.grouping.test.tsx:123`).
6. **Foco y alineación**: `badgeVariants` no trae foco, por eso los tres chips clicables («75», «+ …» y «Grupos sincronizados») suman `focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-dash-primary`. En la misma fila, `ConnectionChips.tsx:162` usa `focus-visible:ring-ring`, un token que no existe en dashboard (cae a `currentColor`): pasa a `ring-dash-primary`. Alineación: la etiqueta en su propia fila, como arriba. Si el cambio tiene que ser mínimo, `items-end` en `DeviceCard.tsx:781`, que funciona porque, con el paso 5, chips y contadores miden 20 px.
7. **TooltipProvider**: el componente trae su propio `TooltipProvider`, porque los tests que ya existen lo montan sin provider y no se pueden editar. `DeviceCard.test.tsx` hace `render(<DeviceCard …/>)` a secas, `src/test/setup.ts` no pone ninguno y `makeDevice` usa `provider: 1`, así que el contador sale en casi todos esos tests: sin provider, Radix lanza «`Tooltip` must be used within `TooltipProvider`» y se caen las suites. El de `App.tsx:195` no alcanza. Así lo hacen ya `DeviceCard.tsx:621`, `ConnectionChips.tsx:114` y `:159` y `DeviceHealthPanel.tsx:609` (el porqué, en `DeviceHealthPanel.tsx:595-605`). No se agregan providers a tests que ya existen.
8. **Cola**: no es uno de los cuatro chips del caso. El chip rojo (`DeviceCard.tsx:873-881`) queda igual: `DeviceCard.test.tsx:252` exige `/FE2F2F/`. El gris (`:861-871`) puede pasar a `badgeVariants({ variant: 'muted' })` para que la fila tenga un solo peso, conservando `<span>{count}</span>` sin más texto (`DeviceCard.test.tsx:238` pide `/^5$/`), su `aria-label`, su `title` y su `data-testid`; si no, se deja igual. Sin Tooltip nuevo. El revisor los exceptúa (`revisor.md`, puntos 3, 10, 12 y 17).
9. **Tests**: los casos nuevos van en archivos nuevos: `Badge.variants.test.tsx` para `muted`, `accent` y `dashed`, y uno para el contador (nombre «7 grupos», «0 grupos», carga con texto, tooltip con hover y con foco). Antes del PR corre también los de la sección 4.

### Caso 2. Tooltip transparente en dashboard

Un `<TooltipContent>{texto}</TooltipContent>` copiado de account o conversations sale sin fondo en dashboard, porque su base usa `bg-popover`, que aquí no existe (`ConnectionChips.tsx:13-16` lo explica; `DeviceHealthPanel.tooltips.test.tsx:206-222` lo prueba). Bien: `className={CHIP_TOOLTIP_CLASS}` (oscuro, `bg-health-tooltip-bg`; hoy es una `const` local de `ConnectionChips.tsx:17`: agrégale `export` e impórtala desde ahí) o `bg-dash-card border-dash-border text-dash-text-body` (claro, `TemplatesTable.tsx:37`), con el `Tooltip` dentro de un `TooltipProvider delayDuration={200}` del mismo componente. En account, en cambio, puede ir sin `className`.

### Caso 3. Badge pintado porque la variante no sirve (communities, account, panel)

En communities, `variant="success"` y `variant="warning"` son grises (`bg-zinc-100`), así que cada uno le pega verdes, ámbar o hex encima (`groups/modals/ParticipantsModal.tsx:99` y `:108`, `campaigns/Detail/groupDetail/GroupAdminsList.tsx:84`; 43 casos). Bien: arreglar una vez `components/ui/Badge.tsx` con los colores de `Alert.tsx`, pero con el borde como ring, porque en communities la regla `*` de borde sin capa (`src/index.css:500-502`) le gana a `border-success/30` y compañía: success `border-0 py-0.75 ring-1 ring-inset ring-success/30 bg-success/10 text-success-text`; warning `border-0 py-0.75 ring-1 ring-inset ring-warning-border/30 bg-warning-bg text-warning-text`; destructive `border-0 py-0.75 ring-1 ring-inset ring-destructive/30 bg-destructive-light text-destructive` (`border-0 py-0.75` cambia el borde por el ring sin mover el alto de 22 px). Después, `<Badge variant="success">` sin colores, y el cambio va con su caso en un archivo de test nuevo. Hoy tres lugares usan success o warning, y los tres cambian de color: `groupChat/components/TemplateRequestCard.tsx:154` (success), `messagesToGroups/Form/SendingCapacityWarning.tsx:56` (ternario) y `groupChat/components/info/InviteTemplateSelector.tsx:231` (warning, en varias líneas: un grep de una línea no lo ve). Mismo problema en account (Badge sin success; colores de modelo: `StatusBadge.tsx:26`, sin su `border-success/20`, que tampoco pinta, y sin copiar sus labels sin i18n) y en panel (success con `green-*` crudos aunque existen `success` y `success-text`).

### Caso 4. Token que no existe

`text-fc-accent-blue` en conversations (`modules/contacts/List/columns.tsx:389` y `:418`, `modules/contacts/modals/EditContactForm.tsx:355`) y `bg-warning-bg` o `text-warning-text` copiados a chat (`modules/activeChat/components/ConversationSummaryModal.tsx:126`): compilan, pero no pintan nada. Bien: `grep -- '--color-fc-accent-blue' src/index.css` antes de usarlo; si no está, usar uno que exista (`fc-accent-purple`, `primary`, `muted-foreground`; en chat, `bg-warning/15 ring-1 ring-inset ring-warning/40 text-foreground`, con ring como `ChatStyleDialog.tsx:47`, porque en chat un `border-warning/40` no pinta) o definirlo en `:root`, `.dark` y `@theme`.

### Caso 5. Borde de color que no se ve

Ocho fronts tienen una regla `*` de `border-color` fuera de `@layer`: dashboard (la trae la librería compilada, `* { border-color: var(--color-border) }`, y además `src/index.css:182-184`), account (`src/index.css:356-358`), conversations (`:386-388`), chat (`:249-251`), communities (`:500-502`), stats (`:426-428`), panel (`src/app/globals.css:239-241`) y backoffice (`src/app/globals.css:117-119`, `* { border-color: var(--border) }`). Solo nova y manage la tienen dentro de `@layer base`. Le gana a cualquier `border-<color>`, y por eso aparecen parches con `!` (`BlockEditor.tsx:186`). Bien: `ring-1 ring-inset ring-<token>`, como `HEALTH_BADGE_RING_CLASS` (`deviceHealthLabels.ts:72-94`) o `ChatStyleDialog.tsx:47`; si el elemento ya trae `border`, `border-0` y el alto compensado (`py-0.75` en un Badge de `py-0.5`). En dashboard, `border-dash-border` no pinta su color, pero el borde se ve casi igual (`--color-border` es #D9DCE3 contra #DFE4EA; en oscuro, los dos son #27272a: `DeviceCard.tsx:595-597`). Pasar la regla a `@layer base` es un cambio visual global: solo con un OK explícito, y en dashboard hay que hacerlo en los dos lugares (librería y `src/index.css`).

## 6. Cómo verificar

**Tests (vitest + testing-library, junto al archivo):**

| Front | Comando |
|---|---|
| dashboard, account, auth, stats | `pnpm test` o `pnpm exec vitest run <archivo>` |
| conversations, chat, communities | `pnpm exec vitest run <archivo>` (no tienen script `test`) |
| nova | `npm test` (vitest 4; el archivo lleva `// @vitest-environment jsdom`) |
| panel | `pnpm test` (Jest; los de componentes llevan `/** @jest-environment jsdom */`) |
| backoffice, manage | sin tests: `pnpm lint` y `pnpm build` (backoffice además `npx next typegen && npx tsc --noEmit`) |
| frontend-library | `node --test 'stories/**/*.test.js'` y la story en Storybook (tema e idioma desde la barra) |

Qué cubrir (modelo: `ConnectionChips.tooltip.test.tsx` de dashboard):
- Nombre accesible con la información: `getByRole('button', { name: /75 grupos/ })`, no `getByText('75')`. Si un test viejo busca la cifra sola, deja la cifra en su propio nodo.
- Tooltip con mouse y con teclado: `await user.hover(chip)` y, después de `unhover`, `chip.focus()`; en los dos casos, `await screen.findByRole('tooltip')`. En dashboard el test monta el componente sin provider: el componente trae el suyo.
- Cada estado nuevo: cargando (`role="status"`), error (`role="alert"` + reintento), vacío, deshabilitado y sin permiso.
- Textos: corre el test de paridad del front (`src/locales/__coverage__.test.ts` en accounts y conversations; `src/i18n/parity.test.ts` en communities; `src/lib/i18n.test.ts` en stats). Chat no tiene uno global: corre `pnpm exec vitest run src/locales` y revisa a mano que cada clave nueva esté en es, en y pt. Corre también el de voseo: `src/locales/es.voseo.test.ts` (accounts), `src/locales/noVoseo.i18n.test.ts` (conversations y chat) y `src/messages/__tests__/es-neutral-spanish.test.ts` (panel).
- No pruebes clases salvo que la clase sea el contrato. Una variante nueva de Badge va con su caso en un archivo nuevo (`Badge.variants.test.tsx`), no editando `Badge.test.tsx`.

**Captura con el front corriendo:**
1. Levanta el front en su carpeta con `pnpm dev` (nova: `npm run dev`). Dashboard no tiene mocks en el navegador: hace falta `apps/accounts/front/dashboard/.env.local` con `VITE_ENVIRONMENT=staging` y `VITE_DEV_TOKEN=<token>` (cómo sacarlo: `.env.example:44-49`); sin token, `src/core/axios/api.ts:121-142` manda al login. El token sale de una sesión humana en staging: se le pide a una persona, nunca se inventa ni se sube al repo. Para Dispositivos, `pnpm dev:devices`. Los estados del Caso 1 dependen de los datos de la cuenta: «+ Cloud API» necesita un número con QR y sin Cloud API en la vista agrupada, y «Grupos sincronizados», la beta device_auto_sync y `sync_all_groups`. `frontend-dev.md:73` pide no correr el servidor de desarrollo si no se lo piden: esta skill lo pide solo para tomar las capturas, y si QA o el orquestador las toman, mejor. Sin token o sin esos datos, el PR lo dice y el revisor lo deja en «No verificado» sin culpar a quien programó.
2. La misma pantalla en `main` y en tu rama, en claro y en oscuro, en escritorio y a unos 375 px. Cambio puntual: una imagen con «ANTES (main)» y «DESPUÉS» lado a lado. Flujo de 3 pasos o más: video de 60 s como máximo.
3. Qué mirar en la captura:
   - La fila: mismos alto, radio, peso y tamaño de letra en todos los chips; contadores centrados con los chips, no con la etiqueta.
   - Color: nada fuera de la paleta; en oscuro, ningún texto oscuro sobre fondo oscuro ni bloques claros sueltos.
   - Tooltip: con fondo, por encima de diálogos y barras y sin recorte; también abre con Tab.
   - Texto: cada número dice qué cuenta; nada cortado ni sin traducir al cambiar el idioma (cookie `fc_locale`).
   - Foco visible al tabular y nada que solo aparezca con el mouse.
   - Estados: vacío, cargando y error se ven bien y en su lugar.

## 7. Qué NO hacer

- Rediseñar la pantalla o mover cosas que el issue no pide.
- Cambiar la identidad visual: colores de marca, radios (`rounded-[20px]` en los botones de account, conversations, communities, stats y panel), Inter o los tamaños base de los primitivos.
- Instalar componentes nuevos de shadcn sin necesidad. Solo communities, panel y manage tienen `components.json`, y en communities `npx shadcn add` crea archivos en minúscula con estilos ajenos. Si otro front ya tiene el primitivo, cópialo y cambia sus hex por los tokens del front destino.
- Tocar `packages/frontend-library` para resolver el caso de una app: la usan 9 fronts y no puede importar los primitivos de una app.
- Cambiar los valores por defecto de un primitivo compartido por un solo consumidor (lo explica `Tooltip.tsx` de dashboard): pasa `className` o agrega una variante.
- Agregar dependencias (Radix en nova, por ejemplo): es una decisión humana.
- Editar tests que ya existían para que pasen. Si la corrección pedida los rompe, esa parte queda fuera del PR y se pide el OK.
- Arreglar de paso reglas globales de CSS (la regla de borde sin capa, por ejemplo), el `Button` del front u otros chips y mapas de estado de la misma pantalla: cambian pantallas que nadie revisó.
