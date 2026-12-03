"""Country packs on the settings screen (SET-11; ADR 0105): which packs a workspace uses (its home
country's, always on, plus destination packs it enables) and each pack's effective-dated
parameters, realisation and remittance schemes, incentive programmes and v2 facts with their
provenance (ADR 0230). Packs are code (ADR 0012); only the workspace's choice of destination packs
is stored."""

from __future__ import annotations

import builtins
from datetime import date
from typing import TYPE_CHECKING

from app.core import copy
from app.core.constants import AuditAction
from app.core.exceptions import NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.models.country_pack import WorkspaceCountryPack
from app.models.tenant import Tenant
from app.packs.base import (
    ClaimWindow,
    CountryPack,
    IncentiveProgram,
    PackParameter,
    RealisationPeriod,
)
from app.packs.coverage import coverage
from app.packs.registry import GLOBAL_CODE, get_pack, has_deep_pack, list_packs
from app.packs.tariff_registry import tariff_data
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.country_packs import WorkspaceCountryPackRepository
from app.repositories.identity import TenantRepository
from app.schemas.country_pack import (
    CapabilityRead,
    CertificateInfo,
    ClaimStepInfo,
    ClaimTypeInfo,
    ClaimWindowInfo,
    CountryPackDetail,
    CountryPackList,
    CountryPackSummary,
    NamedCode,
    ParameterRead,
    ProgrammeInfo,
    PurposeInfo,
    RealisationInfo,
    ReliefInfo,
    RemittanceInfo,
    StageInfo,
    WorkspacePacksUpdate,
)
from app.services.pack_facts import pack_facts
from app.services.payments_support import tenant_today

SUBJECT = "tenant"


def _current(start: date | None, end: date | None, today: date) -> bool:
    return (start is None or start <= today) and (end is None or today <= end)


def _period_parameter(p: RealisationPeriod, today: date) -> ParameterRead:
    return ParameterRead(
        key="realisation_period" + (f"_{p.currency.lower()}" if p.currency else ""),
        label=f"Realisation period, from the {p.basis}",
        value=str(p.months),
        unit="months",
        effective_from=p.effective_from,
        effective_to=p.effective_to,
        applies_to=f"exports invoiced in {p.currency}" if p.currency else "exports",
        current=_current(p.effective_from, p.effective_to, today),
        sources=list(p.sources),
        verify=p.verify,
    )


def _parameter(p: PackParameter, today: date) -> ParameterRead:
    return ParameterRead(
        key=p.key,
        label=p.label,
        value=p.value,
        unit=p.unit,
        effective_from=p.effective_from,
        effective_to=p.effective_to,
        applies_to=p.applies_to,
        current=_current(p.effective_from, p.effective_to, today),
        sources=list(p.sources),
        verify=p.verify,
    )


def _window(w: ClaimWindow, today: date) -> ClaimWindowInfo:
    by = w.next_year_by
    return ClaimWindowInfo(
        anchor=w.anchor.value,
        months=w.months,
        days=w.days,
        next_year_by=f"{by[0]:02d}-{by[1]:02d}" if by else None,
        basis=w.basis,
        effective_from=w.effective_from,
        effective_to=w.effective_to,
        current=_current(w.effective_from, w.effective_to, today),
        lapses=w.lapses,
        verified=w.verified,
        verify=w.verify,
        sources=list(w.sources),
    )


def _programme(p: IncentiveProgram, today: date) -> ProgrammeInfo:
    relief = p.relief
    return ProgrammeInfo(
        code=p.code,
        name=p.name,
        declaration_fields=list(p.declaration_fields),
        kind=p.kind.value,
        direction=p.direction.value,
        effective_from=p.effective_from,
        effective_to=p.effective_to,
        in_force=p.in_force(today),
        windows=[_window(w, today) for w in p.windows],
        claim_types=[
            ClaimTypeInfo(
                code=t.code,
                name=t.name,
                basis=t.basis,
                records=list(t.records),
                windows=[_window(w, today) for w in t.windows],
                notes=list(t.notes),
            )
            for t in p.claim_types
        ],
        steps=[ClaimStepInfo(name=s.name, by=s.by, detail=s.detail) for s in p.steps],
        records=list(p.records),
        relief=ReliefInfo(
            authorisation_label=relief.authorisation_label,
            authorisation_fact=relief.authorisation_fact,
            debit=relief.debit,
            discharge=relief.discharge,
            closing=relief.closing,
            sources=list(relief.sources),
        )
        if relief
        else None,
        notes=list(p.notes),
        sources=list(p.sources),
        verified=p.verified,
        verify=p.verify,
        scrip=_scrip_terms(p),  # --- #315 scrips
    )


# --- #315 scrips (ADR 0377)
from app.schemas.country_pack import ScripTermsInfo  # noqa: E402


def _scrip_terms(p: IncentiveProgram) -> ScripTermsInfo | None:
    terms = p.scrip
    if terms is None:
        return None
    return ScripTermsInfo(
        validity_months=terms.validity_months,
        validity_from=terms.validity_from,
        transferable=terms.transferable,
        sources=list(terms.sources),
        verified=terms.verified,
        verify=terms.verify,
    )


def capabilities(pack: CountryPack) -> list[CapabilityRead]:
    """The pack's depth per capability (ADR 0127). EU member states share the EU pack's."""
    return [
        CapabilityRead(
            key=c.capability.value,
            label=copy.PACK_CAPABILITY_LABELS[c.capability.value],
            depth=c.depth.value,
            depth_label=copy.PACK_DEPTH_LABELS[c.depth.value],
            basis=c.basis,
        )
        for c in coverage(pack, tariff_data(pack.country))
    ]


class CountryPackService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: WorkspaceCountryPackRepository,
        tenants: TenantRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._tenants = tenants
        self._audit = audit
        self._events = events

    async def _tenant(self) -> Tenant | None:
        return await self._tenants.get(self._ctx.tenant_id)

    @staticmethod
    def _home(tenant: Tenant | None) -> str:
        return (tenant.country if tenant is not None else GLOBAL_CODE).upper()

    def _summary(
        self, pack: CountryPack, home: str, enabled: set[str], tier: PackTier | None = None
    ) -> CountryPackSummary:
        from app.packs.coverage import TIER_LABELS  # --- #21 pack tiers

        is_home = pack.code == get_pack(home).code
        realisation = pack.realisation
        tier = tier or tier_of(pack)  # --- #21 pack tiers
        return CountryPackSummary(
            code=pack.code,
            name=pack.name,
            default_currency=pack.default_currency,
            home=is_home,
            enabled=is_home or pack.code in enabled,
            realises_proceeds=realisation is not None,
            incentive_programmes=len(pack.incentive_programs),
            parameters=len(pack.parameters) + (len(realisation.periods) if realisation else 0),
            capabilities=capabilities(pack),
            # --- #21 pack tiers
            tier=tier.tier,
            tier_label=TIER_LABELS[tier.tier],
            facts_verified=tier.facts_verified,
            facts_to_verify=tier.facts_to_verify,
        )

    async def list(self) -> CountryPackList:
        tenant = await self._tenant()
        home = self._home(tenant)
        stored = await self._repo.codes()
        enabled = {get_pack(code).code for code in stored}
        packs = [p for p in list_packs() if p.code != GLOBAL_CODE]
        items = [self._summary(p, home, enabled) for p in packs]
        items.sort(key=lambda s: (not s.home, not s.enabled, s.name))
        return CountryPackList(home=home, enabled=stored, items=items)

    async def get(self, code: str) -> CountryPackDetail:
        key = code.strip()
        if key != GLOBAL_CODE and not has_deep_pack(key) and key.upper() != "EU":
            raise NotFoundError(copy.PAYMENTS["pack_not_found"].format(code=key.upper()))
        pack = get_pack(key)
        tenant = await self._tenant()
        today = tenant_today(tenant)
        enabled = {get_pack(c).code for c in await self._repo.codes()}
        tier = tier_of(pack)  # --- #21 pack tiers
        summary = self._summary(pack, self._home(tenant), enabled, tier)
        realisation = pack.realisation
        remittance = pack.remittance
        parameters = [
            *(_period_parameter(p, today) for p in (realisation.periods if realisation else ())),
            *(_parameter(p, today) for p in pack.parameters),
        ]
        facts = pack_facts(pack, today)
        return CountryPackDetail(
            **summary.model_dump(),
            tax_treatments=facts.tax_treatments,
            e_invoice=facts.e_invoice,
            retention=facts.retention,
            customs_value=facts.customs_value,
            advance_filings=facts.advance_filings,
            calendar=facts.calendar,
            residency=facts.residency,
            document_languages=facts.document_languages,
            numbering=facts.numbering,
            export_control_regimes=facts.export_control_regimes,  # --- #109 (ADR 0284)
            fiscal_year_start_month=pack.fiscal_year_start_month,
            tariff=pack.tariff.name,
            tax_ids=[NamedCode(code=t.code, name=t.name) for t in pack.tax_ids],
            declarations=[NamedCode(code=d.code, name=d.name) for d in pack.declarations],
            registrations=[NamedCode(code=r.code, name=r.name) for r in pack.registration_types()],
            customs_systems=list(pack.customs_systems),
            programmes=[_programme(p, today) for p in pack.incentive_programs],
            realisation=RealisationInfo(
                name=realisation.name,
                stages=[
                    StageInfo(
                        code=s.code,
                        name=s.name,
                        recorded_by=s.recorded_by.value,
                        reference_label=s.reference_label,
                    )
                    for s in realisation.stages
                ],
                filing_name=realisation.filing_name,
                default_months=realisation.deadline_months,
                certificate=CertificateInfo(
                    name=realisation.certificate.name,
                    completes_stage=realisation.certificate.completes_stage,
                    sources=list(realisation.certificate.sources),
                    notes=list(realisation.certificate.notes),
                )
                if realisation.certificate
                else None,
                notes=list(realisation.notes),
            )
            if realisation
            else None,
            remittance=RemittanceInfo(
                name=remittance.name,
                short_name=remittance.short_name,
                reference_label=remittance.reference_label,
                bank_code_label=remittance.bank_code_label,
                branch_code_label=remittance.branch_code_label,
                purpose_codes=[
                    PurposeInfo(
                        code=p.code, name=p.name, certificate_eligible=p.certificate_eligible
                    )
                    for p in remittance.purpose_codes
                ],
                sources=list(remittance.sources),
                notes=list(remittance.notes),
            )
            if remittance
            else None,
            parameters_list=parameters,
            notes=list(pack.notes),
            sources=list(pack.sources),
            tier_rows=tier_rows(tier),  # --- #21 pack tiers
        )

    async def set_enabled(self, data: WorkspacePacksUpdate) -> CountryPackList:
        tenant = await self._tenant()
        home = self._home(tenant)
        wanted: builtins.list[str] = []
        for code in data.codes:
            if code != "EU" and not has_deep_pack(code):
                raise UnprocessableError(
                    copy.PAYMENTS["pack_not_found"].format(code=code),
                    details={"code": "pack_not_found", "pack": code},
                )
            if code == home:
                raise UnprocessableError(
                    copy.PAYMENTS["pack_is_home"].format(code=code),
                    details={"code": "pack_is_home", "pack": code},
                )
            if code not in wanted:
                wanted.append(code)
        before = await self._repo.codes()
        removed = [c for c in before if c not in wanted]
        added = [c for c in wanted if c not in before]
        if removed or added:
            await self._repo.remove(removed)
            for code in added:
                await self._repo.add(
                    WorkspaceCountryPack(
                        tenant_id=self._ctx.tenant_id,
                        pack_code=code,
                        created_by=self._ctx.actor_id,
                        updated_by=self._ctx.actor_id,
                    )
                )
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=self._ctx.tenant_id,
                summary="Destination country packs: " + (", ".join(sorted(wanted)) or "none"),
                changes={"country_packs": {"from": before, "to": sorted(wanted)}},
            )
            await self._events.append(
                self._ctx,
                type="workspace.country_packs_changed",
                subject_type=SUBJECT,
                subject_id=self._ctx.tenant_id,
                payload={
                    "added": added,
                    "removed": removed,
                    "label": copy.PAYMENT_EVENTS["workspace.country_packs_changed"],
                },
            )
        return await self.list()


# --- #21 pack tiers (ADR 0300). Imports are local so the module's import block stays as it was.
if TYPE_CHECKING:
    from app.packs.coverage import PackTier
    from app.schemas.country_pack import TierRowRead


def has_destination_rule_pack(pack: CountryPack) -> bool:
    """True when a shipped starter rule pack (`app/rules/starter/packs/`) lists documents for
    goods entering the pack's country: a country or region pack that covers it, with at least one
    rule on the destination side (or either side). `_global` rules don't count."""
    from app.core.rules_constants import GLOBAL_JURISDICTION, RuleSide
    from app.rules.regions import in_jurisdiction
    from app.rules.starter import starter_packs

    for starter in starter_packs():
        if starter.jurisdiction == GLOBAL_JURISDICTION:
            continue
        country = pack.country
        covers = (
            in_jurisdiction(country, starter.jurisdiction)
            if country is not None
            else starter.jurisdiction == pack.code
        )
        if covers and any(rule.side is not RuleSide.ORIGIN for rule in starter.rules):
            return True
    return False


def tier_of(pack: CountryPack) -> PackTier:
    from app.packs.coverage import pack_tier

    return pack_tier(pack, has_destination_rule_pack=has_destination_rule_pack(pack))


def tier_rows(tier: PackTier) -> list[TierRowRead]:
    from app.schemas.country_pack import TierRowRead

    return [
        TierRowRead(row=r.row, depth=r.depth.value, basis=r.basis, missing=r.missing)
        for r in tier.rows
    ]
