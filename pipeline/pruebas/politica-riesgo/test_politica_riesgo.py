"""27-nov (Juan: «esas reglas de riesgo revisa si en verdad son tan críticas, si no quítalas también para acelerar»):
crítico solo para el código que cobra, autentica, da permisos o despliega, y las migraciones. Lo que antes salía crítico
por una palabra en la ruta (.env.example, LimitSelectTime.php, guías .md de Nova, la página de login del front, el
README de un ejemplo OAuth) ya no. Sin red: mira solo las reglas `rutas` de la política, como gatekeeper.decidir.

    python3 -m pytest -q ~/pipeline/pruebas/politica-riesgo        # la instalada
    POLITICA=<candidata.yml> python3 -m pytest -q ~/pipeline/pruebas/politica-riesgo
"""
import os
import re
from pathlib import Path

import pytest
import yaml

POL = yaml.safe_load(Path(os.environ.get("POLITICA") or Path.home() / "pipeline" / "risk-policy.yml").read_text())
NIV = POL["niveles"]
REGLAS = [(r["nombre"], r["nivel"], re.compile(r["rutas"])) for r in POL["reglas"] if r.get("rutas")]


def nivel(ruta):
    return max((lv for _, lv, rx in REGLAS if rx.search(ruta)), key=NIV.index, default="bajo")


CRITICOS = [
    # plata
    "apps/accounts/back/app/Modules/Payment/Jobs/Stripe/InvoicePaymentSucceededJob.php",
    "apps/accounts/back/app/Modules/Payment/Services/Onboarding/PayCheckoutService.php",
    "apps/accounts/back/app/Modules/Payment/Jobs/Hotmart/PurchaseApprovedJob.php",
    "apps/accounts/back/app/Modules/Wallet/Services/WalletSpendAlerts.php",
    "apps/conversations/back/routes/api/payments.php",
    "apps/accounts/back/app/Modules/User/Services/Billing/Actions/CancelSubscriptionAction.php",
    "apps/accounts/back/app/Modules/User/Http/Controllers/Billing/BillingUpdateAddOnController.php",
    "apps/accounts/back/app/Modules/Workspace/Jobs/ReconcileSignUpWorkspaceBillingJob.php",
    "apps/conversations/back/app/Modules/Message/Services/WhatsappCost/WalletDebitDispatcher.php",
    "apps/pay/src/app/api/checkout/start/route.ts",
    "apps/nova/nova/backend/app/ventas/hotmart.py",
    # quién entra y qué puede
    "apps/accounts/back/app/Modules/Payment/Http/Controllers/Onboarding/OnboardingLoginController.php",
    "apps/accounts/back/app/Modules/User/Support/SystemPassword.php",
    "apps/accounts/back/app/Modules/User/Actions/Auth/IssueBackofficeOtpAction.php",
    "apps/accounts/back/app/Modules/Message/Policies/TemplatePolicy.php",
    "apps/conversations/back/app/Modules/Shared/Http/Middleware/VerifySuperAgentsInternalKey.php",
    "apps/accounts/back/app/Modules/Device/Http/Middleware/HideForeignDevicesFromApiKeys.php",
    "apps/communities/back/app/Modules/Shared/Middleware/CheckAccessToken.php",
    "apps/accounts/back/app/Modules/Audit/Http/Middleware/RecordStaffAccess.php",
    "apps/backoffice/src/app/api/auth/otp/route.ts",
    # despliegue y secretos reales
    ".github/workflows/accounts-deploy.yml",
    "apps/ads/infra/desplegar.sh",
    "apps/ads/infra/docker-compose.yml",
    "apps/conversations/back/.env.production.encrypted",
    "apps/conversations/back/.env",
    "CODEOWNERS",
    # migraciones (Juan, 17-oct: extremadamente peligrosas)
    "apps/accounts/back/database/migrations/users/2026_11_26_000001_record_account_6194_manual_payment.php",
    "apps/super-agents/back/python/alembic/versions/20261124100000_create_ai_group_agents.py",
    "apps/pay/supabase/migrations/0012_coupons.sql",
]

NO_CRITICOS = {
    # los que tenían frenados #1321, #1304 y #1421 el 27-nov
    "apps/nova/nova/backend/.env.example": "bajo",
    "apps/backoffice/.env.example": "bajo",
    "apps/conversations/back/app/Http/Middleware/LimitSelectTime.php": "alto",
    # docs, ejemplos y pantallas
    ".env.example": "bajo",
    "apps/conversations/back/.env.testing": "bajo",
    "apps/ads/infra/README.md": "bajo",
    "apps/nova/nova/backend/app/conectores_nativos/catalogo/_ejemplo_oauth2/README.md": "bajo",
    "apps/nova/nova/backend/app/conectores_nativos/catalogo/_ejemplo_oauth2/manifest.json": "bajo",
    "apps/nova/nova/backend/app/conectores_nativos/catalogo/_ejemplo_oauth2/logo.svg": "bajo",
    "apps/nova/nova/backend/app/agent/guias/facturacion-de-super-agentes/GUIA.md": "bajo",
    "apps/accounts/back/app/Modules/User/Enums/FirstLoginForm/BusinessToolsEnum.php": "bajo",
    "apps/accounts/back/resources/views/emails/wallet_spend_alert.blade.php": "bajo",
    # quedan en alto: el revisor y el CI, no Juan
    "apps/ads/src/app/api/meta/oauth/callback/route.ts": "alto",
    "apps/conversations/back/app/Modules/Integration/CrmConnection/Adapters/GenericOAuthAdapter.php": "alto",
    "apps/conversations/back/app/Http/Middleware/ThrottleRequestsEvery15SecondsMiddleware.php": "alto",
    "apps/conversations/back/app/Modules/Broadcast/Http/Middleware/EnsureAudienceSelectionEnabled.php": "alto",
    "apps/accounts/back/app/Modules/User/Services/Billing/BillingDataService.php": "alto",
    "apps/accounts/back/app/Modules/User/Http/Resources/Billing/BillingDataResource.php": "alto",
    "apps/accounts/back/app/Modules/User/Services/Billing/FunnelchatInvoiceService.php": "alto",
    "apps/conversations/back/app/Modules/Broadcast/Services/BroadcastPaymentIssueBrake.php": "alto",
    "apps/nova/nova/Dockerfile": "alto",
    "apps/super-agents/back/python/docker-compose.prod.yml": "alto",
}


@pytest.mark.parametrize("ruta", CRITICOS)
def test_lo_que_cobra_autentica_despliega_o_migra_sigue_critico(ruta):
    assert nivel(ruta) == "critico"


@pytest.mark.parametrize("ruta,esperado", sorted(NO_CRITICOS.items()))
def test_una_palabra_en_la_ruta_ya_no_lo_vuelve_critico(ruta, esperado):
    assert nivel(ruta) == esperado


def test_las_pantallas_de_login_y_pagos_del_front_no_son_criticas():
    assert nivel("apps/backoffice/src/app/(auth)/login/page.tsx") == "bajo"
    assert NIV.index(nivel("apps/pay/src/components/checkout/CheckoutForm.tsx")) < NIV.index("alto")
