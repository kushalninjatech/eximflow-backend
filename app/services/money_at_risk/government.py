"""Owed by the government (#866, HOM-04): a read-only view over money at risk's lines (#661).

What counts: every line whose subject is an incentive claim of a money programme (incentive,
refund, drawback; a programme the pack no longer knows still joins as `other`) or a scrip. Groups
are pack data (the programme's name), never a country branch. One line per record; days waiting
from the declaration date (claim) or the issue date (scrip). No new rules, no writes."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, tzinfo
from decimal import Decimal
from typing import Final, cast

from app.core.copy import INCENTIVE_STATUS_LABELS, SCRIP_STATUS_LABELS
from app.core.copy.government_owed import GOVERNMENT_OWED_SCRIPS_LABEL
from app.core.money_at_risk_constants import MONEY_AT_RISK_MAX_ITEMS, MoneyAtRiskKind
from app.core.tenancy import TenantContext
from app.packs.base import MONEY_KINDS
from app.packs.registry import get_pack
from app.repositories.government_owed import ClaimFact, GovernmentOwedRepository, ScripFact
from app.repositories.identity import TenantRepository
from app.schemas.dashboard import GovernmentOwedBlock, GovernmentOwedOldest
from app.schemas.government_owed import (
    GovernmentOwed,
    GovernmentOwedGroup,
    GovernmentOwedLine,
    GovernmentProgrammeKind,
)
from app.schemas.money import MoneyFigure
from app.schemas.money_at_risk import MoneyAtRiskLine
from app.services.money_at_risk.service import MoneyAtRiskLines, MoneyAtRiskService
from app.services.money_figures import Amount, Figures
from app.services.payments_support import tenant_zone

CLAIM: Final = "incentive_claim"
SCRIP: Final = "scrip"
SCRIPS_GROUP: Final = "SCRIPS"
HREF: Final = "/money-at-risk?view=government"
_KIND_ORDER: Final = {k: n for n, k in enumerate(MoneyAtRiskKind)}


@dataclass(frozen=True)
class Built:
    total: MoneyFigure
    count: int
    oldest: GovernmentOwedLine | None
    groups: list[GovernmentOwedGroup]
    items: list[GovernmentOwedLine]
    truncated: bool


def _subject_id(line: MoneyAtRiskLine) -> tuple[str, uuid.UUID]:
    return (line.subject.type, line.subject.id)


def _one_per_record(lines: Sequence[MoneyAtRiskLine]) -> list[MoneyAtRiskLine]:
    """Two kinds on one record: the larger amount, a tie to the earlier kind."""
    kept: dict[tuple[str, uuid.UUID], MoneyAtRiskLine] = {}
    for line in lines:
        key = _subject_id(line)
        old = kept.get(key)
        if old is None or (-line.amount, _KIND_ORDER[line.kind]) < (
            -old.amount,
            _KIND_ORDER[old.kind],
        ):
            kept[key] = line
    return list(kept.values())


def _line(
    line: MoneyAtRiskLine,
    claims: Mapping[uuid.UUID, ClaimFact],
    scrips: Mapping[uuid.UUID, ScripFact],
    *,
    as_of: date,
    zone: tzinfo,
) -> tuple[GovernmentOwedLine, GovernmentProgrammeKind] | None:
    kind: GovernmentProgrammeKind
    if line.subject.type == SCRIP:
        scrip = scrips.get(line.subject.id)
        if scrip is None:
            return None
        group, label, kind = SCRIPS_GROUP, GOVERNMENT_OWED_SCRIPS_LABEL, "scrip"
        status, status_label = scrip.status, SCRIP_STATUS_LABELS.get(scrip.status, scrip.status)
        since = scrip.issued_on
    else:
        claim = claims.get(line.subject.id)
        if claim is None:
            return None
        programme = get_pack(claim.pack_code).incentive_program(claim.programme_code)
        if programme is not None and programme.kind not in MONEY_KINDS:
            return None
        group = claim.programme_code
        label = programme.name if programme is not None else claim.programme_code
        kind = cast(GovernmentProgrammeKind, programme.kind.value) if programme else "other"
        status = claim.status
        status_label = INCENTIVE_STATUS_LABELS.get(status, status)
        since = claim.declaration_date or claim.created_at.astimezone(zone).date()
    return (
        GovernmentOwedLine(
            key=line.key,
            kind=line.kind,
            kind_label=line.kind_label,
            group=group,
            group_label=label,
            currency=line.currency,
            amount=line.amount,
            base_amount=line.base_amount,
            status=status,
            status_label=status_label,
            waiting_since=since,
            days_waiting=max(0, (as_of - since).days),
            due_on=line.due_on,
            days_left=line.days_left,
            subject=line.subject,
            explanation=line.explanation,
            suggested_action=line.suggested_action,
        ),
        kind,
    )


def _amounts(lines: Collection[GovernmentOwedLine]) -> list[Amount]:
    return [Amount(i.currency, i.amount, 1) for i in lines]


def build_government_owed(
    lines: Sequence[MoneyAtRiskLine],
    claim_facts: Mapping[uuid.UUID, ClaimFact],
    scrip_facts: Mapping[uuid.UUID, ScripFact],
    *,
    as_of: date,
    fig: Figures,
    zone: tzinfo,
    groups: Collection[str] = (),
    cap: int = MONEY_AT_RISK_MAX_ITEMS,
    capped: bool = False,
) -> Built:
    """Pure: filter, one line per record, group, age and order; totals over every line."""
    wanted = [ln for ln in lines if ln.subject.type in (CLAIM, SCRIP)]
    built = [
        b
        for ln in _one_per_record(wanted)
        if (b := _line(ln, claim_facts, scrip_facts, as_of=as_of, zone=zone)) is not None
    ]
    kinds = {line.group: kind for line, kind in built}
    labels = {line.group: line.group_label for line, _ in built}
    owed = [line for line, _ in built]

    summaries: list[GovernmentOwedGroup] = []
    sums: dict[str, Decimal] = {}
    for code in kinds:
        members = [i for i in owed if i.group == code]
        sums[code] = sum((i.amount for i in members), Decimal(0))
        summaries.append(
            GovernmentOwedGroup(
                group=code,
                label=labels[code],
                programme_kind=kinds[code],
                count=len(members),
                total=fig.make(_amounts(members)),
                oldest_days=max(i.days_waiting for i in members),
            )
        )
    summaries.sort(
        key=lambda g: (
            g.total.base is None,
            -(g.total.base or Decimal(0)),
            -sums[g.group],
            g.group,
        )
    )

    shown = [i for i in owed if not groups or i.group in groups]
    shown.sort(
        key=lambda i: (
            -i.days_waiting,
            i.base_amount is None,
            -(i.base_amount or Decimal(0)),
            i.key,
        )
    )
    return Built(
        total=fig.make(_amounts(shown)),
        count=len(shown),
        oldest=shown[0] if shown else None,
        groups=summaries,
        items=shown[:cap],
        truncated=len(shown) > cap or capped,
    )


class GovernmentOwedService:
    def __init__(
        self, ctx: TenantContext, repo: GovernmentOwedRepository, tenants: TenantRepository
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._tenants = tenants

    async def _build(
        self,
        lines: Sequence[MoneyAtRiskLine],
        fig: Figures,
        as_of: date,
        groups: Collection[str],
        capped: bool = False,
    ) -> Built:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        wanted = [ln for ln in lines if ln.subject.type in (CLAIM, SCRIP)]
        claims = await self._repo.claim_facts(
            {ln.subject.id for ln in wanted if ln.subject.type == CLAIM}
        )
        scrips = await self._repo.scrip_facts(
            {ln.subject.id for ln in wanted if ln.subject.type == SCRIP}
        )
        return build_government_owed(
            wanted,
            claims,
            scrips,
            as_of=as_of,
            fig=fig,
            zone=tenant_zone(tenant),
            groups=groups,
            capped=capped,
        )

    async def owed(self, risk: MoneyAtRiskService, groups: Collection[str] = ()) -> GovernmentOwed:
        data = await risk.lines()
        built = await self._build(data.lines, data.fig, data.as_of, groups, data.capped)
        return _response(data, built)

    async def block(
        self, lines: Sequence[MoneyAtRiskLine], fig: Figures, as_of: date
    ) -> GovernmentOwedBlock:
        """The owner dashboard's block, over lines the dashboard already collected."""
        built = await self._build(lines, fig, as_of, ())
        oldest = built.oldest
        return GovernmentOwedBlock(
            total=built.total,
            count=built.count,
            oldest=(
                GovernmentOwedOldest(
                    subject=oldest.subject,
                    group_label=oldest.group_label,
                    days_waiting=oldest.days_waiting,
                    currency=oldest.currency,
                    amount=oldest.amount,
                )
                if oldest is not None
                else None
            ),
            href=HREF,
        )


def _response(data: MoneyAtRiskLines, built: Built) -> GovernmentOwed:
    return GovernmentOwed(
        generated_at=data.generated_at,
        as_of=data.as_of,
        base_currency=data.base_currency,
        rates=data.rates,
        missing_rates=data.missing_rates,
        total=built.total,
        count=built.count,
        oldest=built.oldest,
        groups=built.groups,
        items=built.items,
        truncated=built.truncated,
    )
