"""Aggregates all v1 endpoint routers."""

from fastapi import APIRouter, Depends

from app.api.ratelimits import webhook_limit
from app.api.v1.endpoints import (
    access,
    activity,
    advances,
    ai_accuracy,
    ai_features,
    ai_usage,
    api_keys,
    approvals,
    automations,
    bank_submissions,
    buyer_pos,
    buying,
    checks,
    comments,
    company,
    compose,
    consistency,
    country_packs,
    credit,
    custom_roles,
    customs,
    dashboards,
    desk_cases,
    dev,
    document_editor,
    document_templates,
    documents,
    entities,
    exports,
    extraction,
    files,
    follow_ups,
    freight_quotes,
    health,
    imports,
    inbox,
    inbox_actions,
    inbox_ai,
    inspections,
    integrations,
    interactions,
    lc_terms_sheets,
    letters_of_credit,
    locations,
    memory,
    messages,
    notifications,
    onboarding,
    operations,
    order_shipments,
    orders,
    outbox,
    outgoing_payments,
    parties,
    party_banking,
    party_document_requirements,
    party_kyc,
    party_merge,
    payments,
    price_lists,
    product_catalog,
    product_quality,
    products,
    purser,
    reference,
    remittances,
    reports,
    rule_packs,
    sales,
    samples,
    screening,
    search,
    shipment_documents,
    shipments,
    skills,
    stream,
    tally,
    tally_bridge,
    tasks,
    tracking,
    views,
    webhook_subscriptions,
    workspace,
)
from app.api.webhooks import clerk as clerk_webhooks
from app.api.webhooks import composio as composio_webhooks
from app.api.webhooks import tracking as tracking_webhooks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(reference.router)
api_router.include_router(workspace.router)
api_router.include_router(access.router)
api_router.include_router(custom_roles.router)
api_router.include_router(api_keys.router)
api_router.include_router(webhook_subscriptions.router)
api_router.include_router(company.router)
api_router.include_router(onboarding.router)
api_router.include_router(entities.router)
api_router.include_router(locations.router)
api_router.include_router(credit.router)
api_router.include_router(party_kyc.router)
api_router.include_router(party_merge.router)
api_router.include_router(parties.router)
api_router.include_router(party_banking.router)
api_router.include_router(party_document_requirements.router)
api_router.include_router(screening.router)
api_router.include_router(products.router)
api_router.include_router(product_catalog.router)
api_router.include_router(product_quality.router)
api_router.include_router(inspections.router)
api_router.include_router(price_lists.router)
api_router.include_router(activity.router)
api_router.include_router(operations.router)
api_router.include_router(documents.registry_router)
# Before documents.router: `/documents/generate` must not be read as a document id.
api_router.include_router(compose.router)
api_router.include_router(document_templates.router)
api_router.include_router(documents.router)
api_router.include_router(document_editor.router)
api_router.include_router(extraction.router)
api_router.include_router(shipments.router)
api_router.include_router(shipment_documents.router)
api_router.include_router(tracking.router)
api_router.include_router(freight_quotes.router)
api_router.include_router(views.router)
api_router.include_router(orders.router)
api_router.include_router(order_shipments.router)
api_router.include_router(sales.router)
api_router.include_router(sales.costing_router)
api_router.include_router(rule_packs.router)
api_router.include_router(checks.router)
api_router.include_router(consistency.router)
api_router.include_router(customs.router)
api_router.include_router(bank_submissions.router)
api_router.include_router(letters_of_credit.router)
api_router.include_router(approvals.router)
api_router.include_router(automations.router)
api_router.include_router(ai_features.router)
api_router.include_router(ai_accuracy.router)
api_router.include_router(ai_usage.router)
api_router.include_router(desk_cases.router)
api_router.include_router(outbox.router)
api_router.include_router(follow_ups.router)
api_router.include_router(stream.router)
# Before integrations.router: `/integrations/tally/...` is its own resource, not a provider.
api_router.include_router(tally.router)
api_router.include_router(integrations.router)
# The Windows Tally bridge's routes: its own key, no user token (ADR 0115).
api_router.include_router(tally_bridge.router)
api_router.include_router(inbox.router)
api_router.include_router(inbox_actions.router)
api_router.include_router(messages.router)
api_router.include_router(inbox_ai.inbox_router)
api_router.include_router(inbox_ai.orders_router)
api_router.include_router(purser.router)
api_router.include_router(memory.router)
api_router.include_router(skills.router)
api_router.include_router(imports.router)
# The record framework: sub-resources every record page gets (ADR 0075).
api_router.include_router(tasks.router)
api_router.include_router(comments.router)
api_router.include_router(files.router)
api_router.include_router(files.links_router)
api_router.include_router(interactions.router)
api_router.include_router(notifications.router)
api_router.include_router(exports.router)
api_router.include_router(reports.router)
api_router.include_router(search.router)
for payments_router in payments.routers:
    api_router.include_router(payments_router)
for remittances_router in remittances.routers:
    api_router.include_router(remittances_router)
# Advances, an order's money, statements (ADR 0121); payments out (0122); owner dashboard (0123).
for advances_router in advances.routers:
    api_router.include_router(advances_router)
api_router.include_router(outgoing_payments.router)
api_router.include_router(dashboards.router)

# Buying and stock: goods receipts, lots, stock, supplier bills (ADRs 0139-0141).
for buying_router in buying.routers:
    api_router.include_router(buying_router)
api_router.include_router(country_packs.router)
# Development and test only: 404 elsewhere (ADR 0120 §5).
api_router.include_router(dev.router)
# Sell extras: samples (ADR 0137).
api_router.include_router(samples.router)
api_router.include_router(buyer_pos.router)
api_router.include_router(lc_terms_sheets.router)
api_router.include_router(lc_terms_sheets.lc_router)
# Webhooks: per-provider, per-IP request limits (ADR 0066).
api_router.include_router(
    composio_webhooks.router, dependencies=[Depends(webhook_limit("composio"))]
)
api_router.include_router(clerk_webhooks.router, dependencies=[Depends(webhook_limit("clerk"))])
api_router.include_router(
    tracking_webhooks.router, dependencies=[Depends(webhook_limit("tracking"))]
)

# --- #236 fx contracts: forward contracts (ADR 0373).
from app.api.v1.endpoints import fx_contracts  # noqa: E402

api_router.include_router(fx_contracts.router)

# --- #17 nav counts
from app.api.v1.endpoints import me  # noqa: E402

api_router.include_router(me.router)

# --- #53 invoice tax treatment and e-invoice reference (ADR 0281)
from app.api.v1.endpoints import invoice_tax  # noqa: E402

api_router.include_router(invoice_tax.router)


# --- #57 e-invoicing scopes
from app.api.v1.endpoints import e_invoicing  # noqa: E402

api_router.include_router(e_invoicing.router)


# --- #42 master lists (ADR 0255)
from app.api.v1.endpoints import master_lists  # noqa: E402

api_router.include_router(master_lists.router)


# --- #239 insurance policies (ADR 0354)
from app.api.v1.endpoints import insurance_policies  # noqa: E402

api_router.include_router(insurance_policies.router)


# --- #302 buyer variants (ADR 0358)
from app.api.v1.endpoints import template_variants  # noqa: E402

api_router.include_router(template_variants.router)


# --- #55 support requests
from app.api.v1.endpoints import support  # noqa: E402

api_router.include_router(support.router)


# --- #297 relief ledgers (ADR 0376)
from app.api.v1.endpoints import licences  # noqa: E402

api_router.include_router(licences.router)


# --- #315 scrips: duty-credit scrips (ADR 0377).
from app.api.v1.endpoints import scrips  # noqa: E402

api_router.include_router(scrips.router)


# --- #283 realisation requests (ADR 0375)
from app.api.v1.endpoints import realisation_requests  # noqa: E402

api_router.include_router(realisation_requests.router)
# --- end #283


# --- #318 claims (ADR 0378)
from app.api.v1.endpoints import claims  # noqa: E402

api_router.include_router(claims.router)


# --- #185 playbooks (ADR 0390)
from app.api.v1.endpoints import playbooks  # noqa: E402

api_router.include_router(playbooks.router)


# --- #40 AI runs API (screen AI-13)
from app.api.v1.endpoints import ai_runs  # noqa: E402

api_router.include_router(ai_runs.router)


# --- #41 deadlines calendar (CAL-01)
from app.api.v1.endpoints import calendar  # noqa: E402

api_router.include_router(calendar.router)


# --- #45 exceptions across shipments
from app.api.v1.endpoints import exceptions  # noqa: E402

api_router.include_router(exceptions.router)


# --- #46 compliance calendar (CMP-01).
from app.api.v1.endpoints import compliance  # noqa: E402

api_router.include_router(compliance.router)


# --- #210 duplicate shipment
from app.api.v1.endpoints import shipment_duplicate  # noqa: E402

api_router.include_router(shipment_duplicate.router)


# --- #36 access requests
from app.api.v1.endpoints import access_requests  # noqa: E402

api_router.include_router(access_requests.router)


# --- #186 inland trips (ADR 0350)
from app.api.v1.endpoints import inland_trips  # noqa: E402

api_router.include_router(inland_trips.router)


# --- #255 commissions: commission agreements with sales representatives (ADR 0411).
from app.api.v1.endpoints import commission_agreements  # noqa: E402

api_router.include_router(commission_agreements.router)


# --- #214 share links (ADR 0391)
from app.api.v1.endpoints import share_links  # noqa: E402

api_router.include_router(share_links.router)


# --- #274 container load plan (ADR 0356)
from app.api.v1.endpoints import load_plan  # noqa: E402

api_router.include_router(load_plan.router)


# --- #241 bank facilities
from app.api.v1.endpoints import bank_facilities  # noqa: E402

api_router.include_router(bank_facilities.router)


# --- #235 supplier rfqs
from app.api.v1.endpoints import supplier_rfqs  # noqa: E402

api_router.include_router(supplier_rfqs.router)


# --- #233 shipping instructions draft (ADR 0353)
from app.api.v1.endpoints import si_drafts  # noqa: E402

api_router.include_router(si_drafts.router)


# --- #173 external users (ADR 0410)
from app.api.v1.endpoints import external_users  # noqa: E402

api_router.include_router(external_users.router)


# --- #199 split merge (ADR 0351)
from app.api.v1.endpoints import shipment_split  # noqa: E402

api_router.include_router(shipment_split.router)
# --- end #199


# --- #220 dg declaration (ADR 0352)
from app.api.v1.endpoints import dg_declarations  # noqa: E402

api_router.include_router(dg_declarations.router)


# --- #285 document sets (ADR 0357)
from app.api.v1.endpoints import document_sets  # noqa: E402

api_router.include_router(document_sets.router)


# --- #146 FTA origin worksheets (ADR 0287)
from app.api.v1.endpoints import origin  # noqa: E402

api_router.include_router(origin.router)


# --- #308 cases
from app.api.v1.endpoints import cases  # noqa: E402

api_router.include_router(cases.router)
api_router.include_router(cases.settings_router)


# --- #74 data-residency notes
from app.api.v1.endpoints import residency  # noqa: E402

api_router.include_router(residency.router)


# --- #316 leads
from app.api.v1.endpoints import lead_sources  # noqa: E402
from app.api.webhooks import lead_intake  # noqa: E402

api_router.include_router(lead_sources.router)
api_router.include_router(lead_intake.router)


# --- #294 returns (ADR 0413)
from app.api.v1.endpoints import returns  # noqa: E402

api_router.include_router(returns.router)
# --- end #294


# --- #317 origin certificates (ADR 0359)
from app.api.v1.endpoints import origin_certificates  # noqa: E402

api_router.include_router(origin_certificates.router)


# --- #325 legalisation (ADR 0361)
from app.api.v1.endpoints import legalisations  # noqa: E402

api_router.include_router(legalisations.router)
# --- end #325


# --- #284 guarantees
from app.api.v1.endpoints import bank_guarantees  # noqa: E402

api_router.include_router(bank_guarantees.router)


# --- #115 export-control API (ADR 0284)
from app.api.v1.endpoints import export_controls  # noqa: E402

api_router.include_router(export_controls.products_router)
api_router.include_router(export_controls.router)
# --- end #115


# --- #116 export-control checks (ADR 0284)
from app.api.v1.endpoints import export_control_decisions  # noqa: E402

api_router.include_router(export_control_decisions.router)
# --- end #116


# --- #301 job work (ADR 0414)
from app.api.v1.endpoints import job_work  # noqa: E402

api_router.include_router(job_work.router)
# --- end #301


# --- #56 read an LC from a PDF or scan
from app.api.v1.endpoints import ai_read_swift  # noqa: E402

api_router.include_router(ai_read_swift.router)
# --- end #56


# --- #98 web push (ADR 0432)
from app.api.v1.endpoints import push  # noqa: E402

api_router.include_router(push.router)
# --- end #98


# --- #332 drives: cloud drives (ADR 0418)
from app.api.v1.endpoints import drives  # noqa: E402

api_router.include_router(drives.router)
api_router.include_router(drives.shipments_router)
api_router.include_router(drives.documents_router)
# --- end #332


# --- #331 signing (ADR 0362)
from app.api.v1.endpoints import signing  # noqa: E402

api_router.include_router(signing.router)
# --- end #331


# --- #61 invitation preview (ACC-03)
from app.api.v1.endpoints import invitation_preview  # noqa: E402

api_router.include_router(invitation_preview.router)
# --- end #61


# --- #28 create workspace (ADR 0457)
from app.api.v1.endpoints import workspaces  # noqa: E402

api_router.include_router(workspaces.router)
# --- end #28


# --- #34 AI settings
from app.api.v1.endpoints import ai_settings  # noqa: E402

api_router.include_router(ai_settings.router)
# --- end #34


# --- #94 Draft with AI
from app.api.v1.endpoints import ai_drafts  # noqa: E402

api_router.include_router(ai_drafts.router)
# --- end #94


# --- #67 desks overview and next steps
from app.api.v1.endpoints import desks as desks_overview  # noqa: E402
from app.api.v1.endpoints import next_steps  # noqa: E402

api_router.include_router(desks_overview.router)
api_router.include_router(next_steps.router)
# --- end #67


# --- #350 import lc presentations
from app.api.v1.endpoints import lc_presentations_received  # noqa: E402

api_router.include_router(lc_presentations_received.router)
# --- end #350
# --- #339 government files
from app.api.v1.endpoints import gov_files  # noqa: E402

api_router.include_router(gov_files.router)
# --- end #339


# --- #651 alerts feed
from app.api.v1.endpoints import alerts  # noqa: E402

api_router.include_router(alerts.router)
# --- end #651


# --- #216 shipment costs
from app.api.v1.endpoints import shipment_costs  # noqa: E402

api_router.include_router(shipment_costs.router)
# --- end #216

# --- #714 platform holds
from app.api.v1.endpoints import workspace_access  # noqa: E402

api_router.include_router(workspace_access.router)
# --- end #714

# --- #329 accounting integrations
from app.api.v1.endpoints import accounting_integrations  # noqa: E402

api_router.include_router(accounting_integrations.router)
# --- end #329


# --- #710 AI credits for the workspace
from app.api.v1.endpoints import ai_credits  # noqa: E402

api_router.include_router(ai_credits.router)
# --- end #710

# --- #300 courier dispatches
from app.api.v1.endpoints import courier_dispatches  # noqa: E402

api_router.include_router(courier_dispatches.router)
# --- end #300

# --- #644 bill of materials
from app.api.v1.endpoints import bom  # noqa: E402

api_router.include_router(bom.router)
# --- end #644

# --- #252 insurance declarations
from app.api.v1.endpoints import insurance_declarations  # noqa: E402

api_router.include_router(insurance_declarations.router)
# --- end #252

# --- #35 holiday overrides
from app.api.v1.endpoints import calendar_holidays  # noqa: E402

api_router.include_router(calendar_holidays.router)
# --- end #35

# --- #264 report schedules
from app.api.v1.endpoints import report_schedules  # noqa: E402

api_router.include_router(report_schedules.router)
# --- end #264


# --- #182 portal session
from app.api.v1.endpoints import portal  # noqa: E402

api_router.include_router(portal.router)
# --- end #182


# --- #179 AI twins base: AI suggestions
from app.api.v1.endpoints import ai_suggestions  # noqa: E402

api_router.include_router(ai_suggestions.router)
# --- end #179


# --- #682 onboarding import API
from app.api.v1.endpoints import onboarding_imports  # noqa: E402

api_router.include_router(onboarding_imports.router)
# --- end #682


# --- #674 component demand
from app.api.v1.endpoints import component_demand  # noqa: E402

api_router.include_router(component_demand.router)
api_router.include_router(component_demand.orders_router)
# --- end #674

# --- #690 onboarding review
from app.api.v1.endpoints import onboarding_proposals  # noqa: E402

api_router.include_router(onboarding_proposals.router)
# --- end #690


# --- #223 margin
from app.api.v1.endpoints import margin  # noqa: E402

api_router.include_router(margin.router)
# --- end #223


# --- #692 onboarding template candidates
from app.api.v1.endpoints import onboarding_templates  # noqa: E402

api_router.include_router(onboarding_templates.router)
# --- end #692
