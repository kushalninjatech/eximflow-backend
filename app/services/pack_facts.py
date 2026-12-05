"""Pack framework v2 facts as the API shows them (ADR 0230): each fact with its provenance and
whether it is in force on the workspace's date. Pure mapping; no database."""

from __future__ import annotations

from datetime import date

from app.packs.base import CountryPack
from app.packs.facts import (
    AdvanceFiling,
    CustomsValueRule,
    Deadline,
    DocumentLanguageRule,
    EInvoiceScheme,
    EvidenceRule,
    ExportControlRegime,  # --- #109
    ImportLevy,
    NumberingRule,
    PackCalendar,
    PackFact,
    Residency,
    ResidencyRule,
    RetentionRule,
    TaxTreatment,
)
from app.schemas.country_pack import (
    AdvanceFilingRead,
    CalendarRead,
    CustomsValueRead,
    DeadlineRead,
    DocumentLanguageRead,
    EInvoicePhaseRead,
    EInvoiceSchemeRead,
    EvidenceRead,
    ExportControlRegimeRead,  # --- #109
    FactRead,
    FilingDeadlineRead,
    ImportLevyRead,
    NumberingRuleRead,
    PackFactsRead,
    ResidencyRead,
    ResidencyRuleRead,
    RetentionRuleRead,
    TaxTreatmentRead,
)


def _fact(fact: PackFact, today: date) -> FactRead:
    p = fact.provenance
    return FactRead(
        status=p.status,
        sources=list(p.sources),
        verify=p.verify,
        effective_from=fact.effective_from,
        effective_to=fact.effective_to,
        current=fact.in_force(today),
        member_state=fact.member_state,
    )


def _deadline(d: Deadline | None) -> DeadlineRead | None:
    if d is None:
        return None
    return DeadlineRead(
        start=d.start,
        days=d.days,
        months=d.months,
        day_count=d.day_count,
        end_of_month=d.end_of_month,
        day_of_month=d.day_of_month,
        rule=d.rule,
    )


def _evidence(e: EvidenceRule | None, today: date) -> EvidenceRead | None:
    if e is None:
        return None
    return EvidenceRead(
        **_fact(e, today).model_dump(),
        documents=list(e.documents),
        any_of=[list(option) for option in e.any_of],
        deadline=_deadline(e.deadline),
        consequence=e.consequence,
    )


def tax_treatment(t: TaxTreatment, today: date) -> TaxTreatmentRead:
    return TaxTreatmentRead(
        **_fact(t, today).model_dump(),
        code=t.code,
        name=t.name,
        kind=t.kind,
        effect=t.effect,
        direction=t.direction,
        destinations=list(t.destinations),
        buyer_registered=t.buyer_registered,
        applies_when=t.applies_when,
        legal_basis=t.legal_basis,
        legend=t.legend,
        legend_required=t.legend_required,
        legend_verbatim=t.legend_verbatim,
        required_registrations=list(t.required_registrations),
        buyer_ids=list(t.buyer_ids),
        invoice_fields=list(t.invoice_fields),
        e_invoice=t.e_invoice,
        evidence=_evidence(t.evidence, today),
        notes=list(t.notes),
    )


def e_invoice_scheme(s: EInvoiceScheme, today: date) -> EInvoiceSchemeRead:
    return EInvoiceSchemeRead(
        **_fact(s, today).model_dump(),
        code=s.code,
        name=s.name,
        issued_through=s.issued_through,
        destinations=list(s.destinations),
        covers_exports=s.covers_exports,
        reference_label=s.reference_label,
        reference_pattern=s.reference_pattern.pattern if s.reference_pattern else None,
        phases=[
            EInvoicePhaseRead(
                starts=p.starts, scope=p.scope, threshold=p.threshold, currency=p.currency
            )
            for p in s.phases
        ],
        issue_deadline=_deadline(s.issue_deadline),
        foreign_buyer_id=s.foreign_buyer_id,
        self_billed_imports=s.self_billed_imports,
        foreign_supplier_id=s.foreign_supplier_id,
        notes=list(s.notes),
    )


def retention_rule(r: RetentionRule, today: date) -> RetentionRuleRead:
    return RetentionRuleRead(
        **_fact(r, today).model_dump(),
        code=r.code,
        name=r.name,
        years=r.years,
        start=r.start,
        legal_basis=r.legal_basis,
        document_types=list(r.document_types),
        direction=r.direction,
        notes=list(r.notes),
    )


def _levy(lv: ImportLevy, today: date) -> ImportLevyRead:
    return ImportLevyRead(
        **_fact(lv, today).model_dump(),
        code=lv.code,
        name=lv.name,
        base=list(lv.base),
        rate=lv.rate,
        recoverable=lv.recoverable,
        base_uplift=lv.base_uplift,
        uplift_exempt_origins=list(lv.uplift_exempt_origins),
        uplift_exempt_when=lv.uplift_exempt_when,
    )


def customs_value(v: CustomsValueRule, today: date) -> CustomsValueRead:
    return CustomsValueRead(
        **_fact(v, today).model_dump(),
        basis=v.basis,
        description=v.description,
        legal_basis=v.legal_basis,
        levies=[_levy(lv, today) for lv in v.levies],
        specific_duty_basis=v.specific_duty_basis,
        notes=list(v.notes),
    )


def advance_filing(f: AdvanceFiling, today: date) -> AdvanceFilingRead:
    return AdvanceFilingRead(
        **_fact(f, today).model_dump(),
        code=f.code,
        name=f.name,
        direction=f.direction,
        filed_by=list(f.filed_by),
        system=f.system,
        applies_to=f.applies_to,
        deadlines=[
            FilingDeadlineRead(
                mode=d.mode,
                variant=d.variant,
                condition=d.condition,
                event=d.event,
                hours_before=d.hours_before,
                end_of_day_offset=d.end_of_day_offset,
                origins=list(d.origins),
                rule=d.rule,
            )
            for d in f.deadlines
        ],
        notes=list(f.notes),
    )


def calendar(c: PackCalendar, today: date) -> CalendarRead:
    return CalendarRead(
        **_fact(c, today).model_dump(),
        weekend=list(c.weekend),
        holiday_source=c.holiday_source,
        holiday_country=c.holiday_country,
        holiday_subdivision=c.holiday_subdivision,
        notes=list(c.notes),
    )


def _residency_rule(r: ResidencyRule, today: date) -> ResidencyRuleRead:
    return ResidencyRuleRead(
        **_fact(r, today).model_dump(),
        code=r.code,
        summary=r.summary,
        legal_basis=r.legal_basis,
        records_in_country=r.records_in_country,
        authorisation=r.authorisation,
        tenant_duty=r.tenant_duty,
    )


def residency(r: Residency | None, today: date) -> ResidencyRead | None:
    if r is None:
        return None
    return ResidencyRead(
        suggested_cells=list(r.suggested_cells),
        rules=[_residency_rule(rule, today) for rule in r.rules],
    )


def document_language(d: DocumentLanguageRule, today: date) -> DocumentLanguageRead:
    return DocumentLanguageRead(
        **_fact(d, today).model_dump(),
        document=d.document,
        languages=list(d.languages),
        rule=d.rule,
        conclusive=d.conclusive,
        translations_allowed=d.translations_allowed,
    )


def numbering_rule(n: NumberingRule, today: date) -> NumberingRuleRead:
    return NumberingRuleRead(
        **_fact(n, today).model_dump(),
        document=n.document,
        rule=n.rule,
        pattern=n.pattern.pattern if n.pattern else None,
        max_length=n.max_length,
        example=n.example,
    )


def pack_facts(pack: CountryPack, today: date) -> PackFactsRead:
    """Every v2 fact of the pack, in the pack's order, with `current` against `today`."""
    return PackFactsRead(
        tax_treatments=[tax_treatment(t, today) for t in pack.tax_treatments],
        e_invoice=[e_invoice_scheme(s, today) for s in pack.e_invoice],
        retention=[retention_rule(r, today) for r in pack.retention],
        customs_value=[customs_value(v, today) for v in pack.customs_value],
        advance_filings=[advance_filing(f, today) for f in pack.advance_filings],
        calendar=[calendar(c, today) for c in pack.calendar],
        residency=residency(pack.residency, today),
        document_languages=[document_language(d, today) for d in pack.document_languages],
        numbering=[numbering_rule(n, today) for n in pack.numbering],
        export_control_regimes=[  # --- #109
            export_control_regime(r, today) for r in pack.export_control_regimes
        ],
    )


# --- #109 export-control contracts
def export_control_regime(r: ExportControlRegime, today: date) -> ExportControlRegimeRead:
    return ExportControlRegimeRead(
        **_fact(r, today).model_dump(),
        code=r.code,
        name=r.name,
        authority=r.authority,
        list_name=r.list_name,
        list_version=r.list_version,
        code_pattern=r.code_pattern.pattern,
        not_listed_code=r.not_listed_code,
        general_licences=list(r.general_licences),
        legend_treatment=r.legend_treatment,
        notes=list(r.notes),
    )


# --- end #109
