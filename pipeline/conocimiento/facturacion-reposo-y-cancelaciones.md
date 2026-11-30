# Reposo («cuenta en reposo») y cancelaciones

Lo armé el 25-nov leyendo el código de `main` (9a9876f229). Juan pidió que Jerry sepa explicarlo después de que Mayra
(soporte) preguntara cómo poner una cuenta en reposo y cómo se cancela. Si algo no cuadra con lo que ves, manda el código
de `main`. Las rutas son de `apps/accounts/back` (B), `apps/accounts/front/account/src` (F) y
`apps/backoffice/src/features` (BO). El servicio central es `B/app/Modules/User/Services/Billing/BillingDormantService.php`.

## En corto, para soporte
- El reposo **ya existe y está en producción** (backend de accounts y backoffice). Lo **activa un asesor desde el
  backoffice**: ficha del usuario → menú **Facturación → «Poner en reposo»** (también en la pestaña Facturación). Para
  salir: **«Sacar de reposo»**. El cliente no lo activa solo: en la app, la oferta «Cuenta en reposo · $5/mes» del modal
  de cancelación solo abre el chat de soporte (Crisp) con el pedido.
- **Stripe:** no hace falta crear un plan. El reposo de Stripe ya es un producto propio («Cuenta en Reposo», 5 USD/mes,
  `price_XXXXXXXXXXXXXXXXXXXXXXXX` en producción, `B/config/services.php` ~380-394). Al poner en reposo, el sistema:
  - cancela la suscripción del plan;
  - crea la de reposo y cobra el primer mes a la tarjeta guardada (sin tarjeta: error `NO_PAYMENT_METHOD_AVAILABLE`);
  - pausa la cuenta por **60 días como máximo**.
- **Hotmart:** el reposo en FunnelChat no toca Hotmart: no cobra ni cancela nada allá. Soporte hace las dos cosas:
  1. En Hotmart, pasa al cliente a la oferta **«Cuenta en Reposo»** (5 USD; ya existe y está ligada al plan interno 241).
  2. En el backoffice, aprieta **«Poner en reposo»** (para Hotmart siempre se puede, y no vence solo).
- **Pago manual (cargado a mano, sin Stripe ni Hotmart):** no tiene flujo de reposo. El botón queda deshabilitado
  («Sin sub. activa»). Esto lo decide Juan caso a caso.
- No lo puede hacer un agente de la cuenta (solo el dueño) ni una cuenta que ya está en reposo.

## Qué pasa con la cuenta en reposo
- **Se conserva:**
  - los números (número, alias, imagen e historial de cada dispositivo) y los contactos y conversaciones: ningún paso
    del reposo los borra;
  - los extras (agentes y números adicionales), que quedan guardados en el plan pausado.
- **Se apaga:**
  - se desconectan los números de WhatsApp del dueño y de sus agentes;
  - se congelan los MACs;
  - los agentes no pueden entrar (403 `ACCOUNT_DORMANT`); el dueño sí;
  - los cambios de plan y de extras quedan bloqueados.
- **Al salir:**
  - **los números no se reconectan solos**: hay que volver a vincularlos (QR o API, según el caso);
  - el vencimiento de los MACs se corre lo que duró la pausa.

## Cómo termina el reposo
- **Stripe:**
  - Entre 6 y 8 días antes de los 60 días, el cliente recibe un aviso por WhatsApp (plantilla
    `funnelchat_dormant_ending_v2`).
  - Al día 60, un proceso diario (05:00) lo reactiva solo: vuelve al plan anterior, con el mismo ciclo y la oferta si
    sigue vigente, y lo cobra en el momento. Si el cobro falla, sigue en reposo y se reintenta cada día. Hoy el cliente
    no recibe aviso de esa falla (está pendiente en el código).
- **Salida antes de tiempo (Stripe):** con «Sacar de reposo» en el backoffice o con el banner «Reactivar mi plan» de la
  página de Facturación del cliente. Cancela la suscripción de reposo y vuelve a crear el plan con sus extras, cobrando
  en el momento. Si el cobro falla, la cuenta queda en reposo sin suscripción de reposo y hay que conciliarla a mano.
- **Hotmart:** solo sale desde el backoffice («Sacar de reposo»). Además, en Hotmart hay que volver a pasarlo a su plan.

## Cancelaciones (regla de Juan: el cliente solo la pide; la ejecuta un asesor en el backoffice)
1. **El cliente:**
   - Facturación → «Cancelar» abre un modal: motivo, una oferta para retenerlo y su teléfono.
   - Con los motivos «muy caro», «no lo uso» o «cerré el negocio», a los clientes de Stripe se les ofrece el reposo.
   - Al terminar el modal se crea una **solicitud pendiente** y se avisa al asesor. **Todavía no se cancela nada.**
2. **El asesor**, en el backoffice:
   - en «Solicitudes de facturación» confirma o desestima la solicitud;
   - o cancela directo desde la ficha del usuario (Facturación → cancelar).
3. **Según cómo paga el cliente:**
   - **Stripe:** la suscripción se cancela **al final del período ya pagado**.
   - **Hotmart:** se cancela en Hotmart en el momento, por su API.
   - **Pago manual:** solo se confirma la solicitud (no hay nada que cortar en una pasarela).
4. **Reposo o cancelación:** si el cliente quiere conservar todo sin pagar el plan, lo indicado es el reposo. Si quiere
   irse, es una cancelación. Las dos cosas las ejecuta siempre un asesor.

## Lo que NO hace Jerry
Jerry explica cómo funciona y dónde está cada botón. Poner o sacar de reposo, cancelar, cobrar o reembolsar lo hace un
asesor o Juan, nunca Jerry: son escrituras en producción y movimientos de dinero. Para ver el estado real de una cuenta
puedes usar `python3 ~/pipeline/bd-ro.py accounts …` (solo lectura).

## Dudas abiertas (para Juan; no las prometas como hechos)
- La reactivación automática a los 60 días no cancela la suscripción de reposo en Stripe (solo la salida manual lo
  hace). Si Stripe la sigue cobrando, la siguiente factura de reposo volvería a pausar la cuenta (Svc ~186-189;
  `InvoicePaymentSucceededJob.php` ~1451-1457).
- La reactivación automática no vuelve a agregar los extras (Svc ~444-446).
- Cancelar en Hotmart depende de que las credenciales de su API estén puestas en producción. Por defecto son un
  marcador `TODO_`, y si faltan da `HOTMART_API_NOT_CONFIGURED`.
- El modal del backoffice dice que el usuario «pierde el acceso a las funcionalidades», pero el código solo corta
  números, MACs y agentes. El dueño sigue entrando.
