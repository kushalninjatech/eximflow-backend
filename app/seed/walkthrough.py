"""The prototype's walkthrough, driven through the API (ADR 0064): Onboarding → Operations →
Inbox → Orders (AI analysis) → Approvals → Shipments → Shipment file → Document review →
Payments → Purser (the five suggested prompts) → Automations, printing a readable transcript.

Runs on the seeded Meridian Exports workspace, in-process (with the scripted fake provider for
the AI steps) or against a running server (AI steps are skipped: there is no model to script).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.clients.llm.base import LLMRequest, ToolResultPart
from app.clients.llm.fake import FakeReply
from app.core import clock
from app.seed.demo import DemoClient
from app.seed.demo_ai import DemoAI, requirement

Out = Callable[[str], None]


@dataclass
class Transcript:
    """What the walkthrough saw: printed lines and the facts a test checks."""

    out: Out
    lines: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)

    def say(self, line: str = "") -> None:
        self.lines.append(line)
        self.out(line)

    def section(self, title: str) -> None:
        self.say("")
        self.say(f"== {title} " + "=" * max(0, 72 - len(title)))


# ---------------------------------------------------------------- scripted Purser turns


def _results(request: LLMRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for message in request.messages:
        for part in message.parts:
            if isinstance(part, ToolResultPart):
                out.append(json.loads(part.content.split("\n", 1)[0]))
    return out


def _records(request: LLMRequest, kind: str) -> list[dict[str, str]]:
    return [r for res in _results(request) for r in res.get("records", []) if r["type"] == kind]


def _cite(kind: str, record_id: str) -> str:
    return f"[[{kind}:{record_id}]]"


def _call(*tools: tuple[str, dict[str, Any]]) -> FakeReply:
    return FakeReply(output="", tool_calls=list(tools))


def _say(text: str) -> FakeReply:
    return FakeReply(output=text)


def _quarter(day: date) -> tuple[date, date, str]:
    q = (day.month - 1) // 3
    start = date(day.year, q * 3 + 1, 1)
    end = (date(day.year + (q == 3), (q * 3 + 3) % 12 + 1, 1)) - timedelta(days=1)
    return start, end, f"Q{q + 1}"


# ---------------------------------------------------------------- the walkthrough


class Walkthrough:
    def __init__(self, api: DemoClient, ai: DemoAI | None, out: Out = print) -> None:
        self.api = api
        self.ai = ai
        self.t = Transcript(out)

    async def run(self) -> Transcript:
        for step in (
            self.onboarding,
            self.operations,
            self.inbox,
            self.orders,
            self.approvals,
            self.shipments,
            self.shipment_file,
            self.document_review,
            self.payments,
            self.purser,
            self.automations,
            self.trade_finance,
            self.customs,
            self.buying_and_stock,
            self.masters,
            self.work,
        ):
            await step()
        self.t.section("Done")
        self.t.say(f"{len(self.t.facts)} checks recorded; skipped: {self.t.skipped or 'none'}")
        return self.t

    # ---------------------------------------------------------------- 1. onboarding

    async def onboarding(self) -> None:
        t, api = self.t, self.api
        t.section("1. Onboarding")
        me = await api.get("me")
        ws = me["tenant"]
        t.say(f"Signed in as {me['full_name']} ({me['role']}) at {ws['name']}")
        t.say(
            f"Company: {ws['country']}, base currency {ws['base_currency']}, time zone "
            f"{ws['timezone']}, fiscal year from month {ws['fiscal_year_start_month']}"
        )
        members = await api.get("workspace/members")
        t.say("Team: " + ", ".join(f"{m['full_name']} ({m['role']})" for m in members))
        integrations = (await api.get("integrations"))["providers"]
        t.say(
            "Channels: "
            + ", ".join(
                f"{p['label']} ({'connected' if p['connected'] else 'not connected'})"
                for p in integrations
            )
        )
        parties = (await api.get("parties", limit=200))["items"]
        products = (await api.get("products", limit=200))["items"]
        t.say(f"Imported master data: {len(parties)} parties, {len(products)} products")
        packs = (await api.get("rule-packs", limit=50))["items"]
        t.say("Trade lanes covered by rule packs: " + ", ".join(sorted(p["code"] for p in packs)))
        t.facts["workspace"] = ws["name"]
        t.facts["parties"] = len(parties)

    # ---------------------------------------------------------------- 2. operations

    async def operations(self) -> None:
        t = self.t
        t.section("2. Operations summary")
        s = await self.api.get("operations/summary")
        t.say(f"Decisions waiting: {s['decisions']['count']}")
        t.say(f"Overnight: {s['overnight']['total']} things done by automations")
        for a in s["overnight"]["by_automation"]:
            t.say(f"  - {a['name']}: {a['count']}")
        t.say(f"At risk: {s['at_risk']['count']} shipments")
        for r in s["at_risk"]["shipments"][:5]:
            t.say(f"  - {r['ref']} [{r['risk_label']}] {r['reason'] or ''}")
        t.say("Next cut-offs:")
        for c in s["next_cutoffs"][:5]:
            t.say(f"  - {c['ref']} {c['label']} in {c['seconds_left'] // 3600} h")
        docs = s["documents"]
        t.say(
            f"Documents: {docs['ready']} ready, {docs['in_review']} in review, "
            f"{docs['awaited']} awaited, {docs['mismatches']} mismatches"
        )
        t.say(f"Receivables: {s['receivables']['message']}")
        t.say("AI at work:")
        for e in s["ai_feed"][:5]:
            t.say(f"  - {e['line']}")
        t.facts["decisions"] = s["decisions"]["count"]
        t.facts["receivables_available"] = s["receivables"]["available"]

    # ---------------------------------------------------------------- 3. inbox

    async def inbox(self) -> None:
        t, api = self.t, self.api
        t.section("3. Inbox")
        threads = (await api.get("inbox/threads", limit=50))["items"]
        for th in threads:
            flags = f" HELD ({th['hold_reason']})" if th["held"] else ""
            t.say(
                f"- [{th['channel']}] {th['subject'] or '(WhatsApp)'} — {th['link_status']}{flags}"
            )
        held = next(th for th in threads if th["held"])
        detail = await api.get(f"inbox/threads/{held['id']}")
        t.say(f"Held: '{held['subject']}', flags {', '.join(held['risk_flags'])}")
        for d in detail.get("risk_details", [])[:3]:
            t.say(f"  why: {d['detail']}")
        bl = next(th for th in threads if (th["subject"] or "").startswith("Draft BL"))
        analysis = await api.get(f"inbox/threads/{bl['id']}/analysis")
        latest = analysis["latest"] or {}
        t.say(f"BL draft thread linked to its shipment: {bl['shipment_id'] is not None}")
        t.say(f"  AI summary: {analysis['summary']} (intent {latest.get('intent')})")
        t.facts["held_subject"] = held["subject"]
        t.facts["bl_linked"] = bl["shipment_id"] is not None

    # ---------------------------------------------------------------- 4. orders (AI analysis)

    async def orders(self) -> None:
        t, api = self.t, self.api
        t.section("4. Orders — AI analysis of an RFQ")
        reqs = {r["ref"]: r for r in (await api.get("orders/requirements", limit=200))["items"]}
        t.say("Requirements: " + ", ".join(sorted(reqs)))
        rfq = reqs[max(reqs)]
        if self.ai is None:
            t.skipped.append("orders.analyse")
            t.say("(skipped: re-running AI analysis needs the in-process fake provider)")
            analysis = await api.get(f"orders/requirements/{rfq['id']}/analysis")
        else:
            self.ai.push(
                "requirement_extract",
                requirement(
                    product="Cumin seeds Singapore quality 99%",
                    quantity="25000",
                    unit="KG",
                    incoterm="CFR",
                    place="Jebel Ali",
                    country="AE",
                    port_place="Jebel Ali",
                    payment="30 days from BL",
                    payment_days=30,
                    method="open_account",
                    documents=["certificate of origin", "phytosanitary certificate"],
                ),
            )
            analysis = await api.post(f"orders/requirements/{rfq['id']}/analyse", expect=(200,))
        t.say(f"{rfq['ref']} analysis: {analysis['status']}")
        for key, f in sorted(analysis["fields"].items()):
            quote = f["evidence"][0]["quote"] if f["evidence"] else ""
            t.say(
                f"  {key:<20} {f['status']:<11} {f['value'] or '-'} "
                f"(conf {f['confidence']}) {quote!r}"
            )
        for m in analysis["product_matches"][:2]:
            t.say(f"  catalogue match: {m['name']} ({m['method']}, {m['score']:.2f})")
        for d in analysis["required_documents"][:6]:
            t.say(f"  required document: {d['name']} ({'; '.join(d['reasons'])[:80]})")
        if analysis["gap_labels"]:
            t.say(f"  gaps: {', '.join(analysis['gap_labels'])}")
        t.facts["analysis_status"] = analysis["status"]

    # ---------------------------------------------------------------- 5. approvals

    async def approvals(self) -> None:
        t, api = self.t, self.api
        t.section("5. Approvals")
        page = await api.get("approvals", limit=200)
        counts = page["counts"]
        t.say(
            f"All {counts['all']} · Deadline risk {counts['deadline_risk']} · Money "
            f"{counts['money']} · Decisions {counts['decisions']}"
        )
        for a in page["items"][:12]:
            t.say(f"- [{a['automation']}] {a['summary']}")
        [savannah] = (await api.get("parties", q="Savannah Auto Parts"))["items"]
        po_ack = next(
            (
                a
                for a in page["items"]
                if a["automation"] == "smart_inbox"
                and (a.get("recipient") or {}).get("party_id") == savannah["id"]
            ),
            None,
        )
        if po_ack is None:
            t.say("(the PO acknowledgement was approved in an earlier run)")
            t.facts["approved_status"] = "already_approved"
            return
        t.say(f"Reasoning: {po_ack['reasoning']['trigger']}")
        edited = po_ack["payload"]["body"] + "\n\nWe will send the proforma invoice tomorrow."
        done = await api.post(
            f"approvals/{po_ack['id']}/approve",
            {"edits": {"body": edited}},
            expect=(200,),
        )
        # No "allow similar": a message to a customer has no autonomy gate, so it always waits
        # for a person (ADR 0213, ADR 0210 §5.1).
        t.say(f"Approved with edits: {done['status']}; similar messages still wait for a person")
        t.facts["approved_status"] = done["status"]

    # ---------------------------------------------------------------- 6. shipments

    async def shipments(self) -> None:
        t, api = self.t, self.api
        t.section("6. Shipments — board by phase, calendar week")
        board = await api.get("shipments", group_by="phase", show_empty="true", limit=200)
        for g in board["groups"]:
            refs = ", ".join(r["ref"] for r in g["items"][:4])
            t.say(f"{g['label']:<15} {g['count']:>3}  {refs}{' …' if g['count'] > 4 else ''}")
        iso = clock.now().date().isocalendar()
        week = f"{iso.year}-W{iso.week:02d}"
        cal = await api.get("shipments/calendar", week=week)
        t.say(f"Calendar {cal['week']} ({cal['timezone']}):")
        for day in cal["days"]:
            labels = ", ".join(f"{e['ref']} {e['label']}" for e in day["items"][:4])
            t.say(f"  {day['date']}: {labels or '-'}")
        t.facts["board_groups"] = {g["key"]: g["count"] for g in board["groups"]}

    # ---------------------------------------------------------------- 7. shipment file

    async def shipment_file(self) -> None:
        t, api = self.t, self.api
        t.section("7. Shipment file — EXP-0409")
        found = (await api.get("shipments", q="EXP-0409"))["items"]
        s = await api.get(f"shipments/{found[0]['id']}")
        self._shipment = s
        b = s["current_booking"]
        t.say(
            f"{s['ref']} {s['customer_name']} · {s['pol']} → {s['pod']} · {s['phase_label']} · "
            f"risk {s['risk_level']}"
        )
        t.say(
            "Status: "
            + " · ".join(
                f"{name} {s['tracks'][key]['label']}"
                for key, name in (
                    ("ops", "Operations"),
                    ("documents", "Documents"),
                    ("money", "Money"),
                    ("regulatory", "Regulatory"),
                )
            )
        )
        t.say(f"Booking {b['booking_number']} on {b['vessel_name']} {b['voyage_no']}")
        for c in s["cutoffs"]:
            t.say(f"  cut-off {c['label']}: {c['at']}{' (done)' if c['done'] else ''}")
        reqs = await api.get(f"shipments/{s['id']}/requirements")
        t.say("Required documents:")
        for r in reqs["documents"]:
            t.say(f"  {r['document_type_code']:<10} {r['status_label']:<14} by {r['provider']}")
        timeline = await api.get(f"shipments/{s['id']}/timeline")
        t.say("Timeline:")
        for item in timeline["items"][:8]:
            t.say(f"  {item['at']} {item['label']}")
        t.facts["file_requirements"] = len(reqs["documents"])

    # ---------------------------------------------------------------- 8. document review

    async def document_review(self) -> None:
        t, api = self.t, self.api
        t.section("8. Document review — the BL draft")
        sid = self._shipment["id"]
        [bl] = (await api.get("documents", shipment_id=sid, document_type_code="BL_DRAFT"))["items"]
        fields = await api.get(f"documents/{bl['id']}/fields")
        hs: dict[str, Any] | None = None
        for g in fields["groups"]:
            for f in g["fields"]:
                ev = f["evidence"][0] if f["evidence"] else {}
                where = f"p{ev['page_number']} boxed" if ev.get("bbox") else "quote"
                t.say(
                    f"  {f['key']:<28} {str(f['value'])[:40]:<40} {f['status']:<13} "
                    f"conf {f['confidence']} {where}"
                )
                if f["key"] == "goods.hs_code":
                    hs = f
        found = (await api.get("discrepancies", shipment_id=sid))["items"]
        for d in found:
            t.say(f"  mismatch [{d['severity']}] {d['explanation']}")
        assert hs is not None
        fixed = await api.call(
            "PATCH",
            f"documents/{bl['id']}/fields/goods.hs_code",
            {"value": "29141100", "reason": "Forwarder confirmed the HS code from our invoice"},
            headers={"If-Match": f'W/"{hs["version"]}"'},
        )
        t.say(f"Corrected goods.hs_code: {hs['value']} → {fixed['value']} ({fixed['status']})")
        t.facts["mismatches"] = sorted(d["rule_key"] for d in found)
        t.facts["corrected"] = fixed["status"]

    # ---------------------------------------------------------------- 9. payments

    async def payments(self) -> None:
        t, api = self.t, self.api
        t.section("9. Payments — ageing and a matched payment")
        s = await api.get("payments/summary", user="finance")
        for b in s["ageing"]:
            t.say(f"  {b['label']:<16} {b['currency']} {b['amount']:>14} ({b['count']})")
        board = await api.get("invoices", group_by="bucket", show_empty="true", user="finance")
        for g in board["groups"]:
            t.say(f"  {g['label']:<16} {g['count']} invoice(s)")
        payments = (await api.get("payments", limit=50, user="finance"))["items"]
        matched = None
        for p in payments:
            detail = await api.get(f"payments/{p['id']}", user="finance")
            if any(Decimal(str(a.get("bank_charges") or 0)) for a in detail.get("allocations", [])):
                matched = detail
                break
        assert matched is not None
        a = matched["allocations"][0]
        t.say(
            f"Payment {matched['bank_reference']}: {matched['currency']} {matched['amount']} "
            f"applied to {a.get('invoice_ref') or a['invoice_id']} with bank charges "
            f"{a['bank_charges']}"
        )
        t.facts["bank_charges"] = a["bank_charges"]

    # ---------------------------------------------------------------- 10. Purser

    async def purser(self) -> None:
        t, api = self.t, self.api
        t.section("10. Purser — the five suggested prompts")
        if self.ai is None:
            t.skipped.append("purser")
            t.say("(skipped: Purser answers need the in-process fake provider)")
            return
        products = {p["sku"]: p["id"] for p in (await api.get("products", limit=200))["items"]}
        claims = (await api.get("incentives", user="finance"))["items"]
        declared = min(date.fromisoformat(c["declaration_date"]) for c in claims)
        q_from, q_to, q_name = _quarter(declared)
        today = clock.now().date()
        jan = date(today.year + (today.month > 1), 1, 1)
        ai = self.ai

        def vessel(req: LLMRequest) -> FakeReply:
            ships = _records(req, "shipment")[:2]
            refs = " ".join(f"{s['label']} {_cite('shipment', s['id'])}" for s in ships)
            return _say(f"These could miss the vessel: {refs}.")

        def price_list(req: LLMRequest) -> FakeReply:
            [approval] = _records(req, "approval")
            return _say(
                f"The January price list is waiting in Approvals {_cite('approval', approval['id'])}."
            )

        def incentives(req: LLMRequest) -> FakeReply:
            cites = " ".join(
                _cite("incentive_claim", c["id"]) for c in _records(req, "incentive_claim")
            )
            return _say(
                f"{q_name}: RoDTEP claims pending, one blocked by the shipping bill {cites}."
            )

        def quotes(req: LLMRequest) -> FakeReply:
            fq = _records(req, "freight_quote")
            return _say(
                f"BlueWave is the better value on Mundra-Hamburg {_cite('freight_quote', fq[0]['id'])}."
            )

        def delayed_details(req: LLMRequest) -> FakeReply:
            sid = _records(req, "shipment")[0]["id"]
            return _call(("get_shipment", {"shipment_id": sid}))

        def delayed(req: LLMRequest) -> FakeReply:
            sid = _records(req, "shipment")[0]["id"]
            return _say(
                f"EXP-0411 is on hold: the phytosanitary certificate was rejected {_cite('shipment', sid)}."
            )

        prompts: list[tuple[str, list[Any]]] = [
            ("What could miss the vessel?",
             [_call(("list_cutoffs", {"within_days": 7}),
                    ("search_shipments", {"risk": ["blocking"]})), vessel]),
            ("Draft January price list",
             [_call(("draft_document", {
                 "kind": "price_list", "title": f"January {jan.year} price list",
                 "currency": "EUR", "valid_from": jan.isoformat(),
                 "valid_to": (jan + timedelta(days=30)).isoformat(),
                 "product_ids": [products["CHM-ACE-995"], products["TEX-CY-30"]],
                 "reason": "Asked for the January price list."})), price_list]),
            (f"Incentives pending for {q_name}",
             [_call(("query_metrics", {"metric": "incentive_claims_pending",
                                       "period_from": q_from.isoformat(),
                                       "period_to": q_to.isoformat()})), incentives]),
            ("Compare forwarder quotes",
             [_call(("query_metrics", {"metric": "freight_quote_comparison"})), quotes]),
            ("Why was EXP-0411 delayed?",
             [_call(("search_shipments", {"q": "EXP-0411"})), delayed_details, delayed]),
        ]  # fmt: skip
        answers: dict[str, dict[str, Any]] = {}
        for question, script in prompts:
            ai.push("purser_planner", *script)
            conversation = await api.post("purser/conversations", {})
            msg = await api.post(
                f"purser/conversations/{conversation['id']}/messages",
                {"content": question},
                expect=(200,),
            )
            tools = ", ".join(f"{c['name']}:{c['status']}" for c in msg["tool_calls"])
            cites = ", ".join(f"{c['type']} {c['label']}" for c in msg["citations"])
            t.say(f"Q: {question}")
            t.say(f"A: {msg['content']}")
            t.say(f"   tools {tools} · cites {cites or '-'}")
            answers[question] = msg
        t.facts["purser"] = {
            q: (m["status"], len(m["citations"]), [c["status"] for c in m["tool_calls"]])
            for q, m in answers.items()
        }

    # ---------------------------------------------------------------- 11. automations

    async def automations(self) -> None:
        t, api = self.t, self.api
        t.section("11. Automations")
        for a in await api.get("automations"):
            stats = a["stats"]
            t.say(
                f"{a['name']:<18} {a['level_label']:<16} pending {stats['pending']:>2} · "
                f"decided {stats['decided']:>2} · policies {len(a['policies'])}"
            )
        suggestions = await api.get("automations/suggestions")
        for s in suggestions:
            t.say(f"  suggestion: {s}")
        memory = (await api.get("memory", status="proposed", limit=20))["items"]
        t.say(f"Learned facts awaiting confirmation: {len(memory)}")
        for m in memory:
            t.say(f"  - {m['text']}")
        t.facts["proposed_memory"] = len(memory)

    # ---------------------------------------------------------------- 12-16. seed module screens

    async def _visit(self, key: str, label: str, url: str, **params: Any) -> list[dict[str, Any]]:
        """List a screen, say how many rows it has and record the count."""
        body = await self.api.get(url, limit=50, **params)
        rows: list[dict[str, Any]] = body if isinstance(body, list) else body["items"]
        self.t.say(f"{label}: {len(rows)}")
        self.t.facts[key] = len(rows)
        return rows

    async def _open(self, url: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Open the first row's detail, as the screen does when a row is clicked."""
        if not rows:
            return None
        detail: dict[str, Any] = await self.api.get(f"{url}/{rows[0]['id']}")
        return detail

    async def trade_finance(self) -> None:
        t = self.t
        t.section("12. Trade finance — letters of credit, bank submissions")
        lcs = await self._visit("letters_of_credit", "Letters of credit", "letters-of-credit")
        for lc in lcs[:4]:
            t.say(f"  - {lc.get('lc_number')} {lc.get('status')}")
        await self._open("letters-of-credit", lcs)
        subs = await self._visit("bank_submissions", "Bank submissions", "bank-submissions")
        await self._open("bank-submissions", subs)

    async def customs(self) -> None:
        t = self.t
        t.section("13. Customs — declarations")
        rows = await self._visit("customs_declarations", "Declarations", "customs-declarations")
        for d in rows[:4]:
            t.say(f"  - {d.get('reference') or d['id']} {d.get('status')}")
        await self._open("customs-declarations", rows)

    async def buying_and_stock(self) -> None:
        t = self.t
        t.section("14. Buying and stock — goods receipts, lots, inspections, vendor bills")
        receipts = await self._visit("goods_receipts", "Goods receipts", "goods-receipts")
        await self._open("goods-receipts", receipts)
        lots = await self._visit("lots", "Lots", "lots")
        await self._open("lots", lots)
        inspections = await self._visit("inspections", "Inspections", "inspections")
        await self._open("inspections", inspections)
        bills = await self._visit("vendor_bills", "Vendor bills", "vendor-bills")
        await self._open("vendor-bills", bills)
        await self._visit("outgoing_payments", "Outgoing payments", "outgoing-payments")

    async def masters(self) -> None:
        t = self.t
        t.section("15. Masters — price lists, registrations")
        lists = await self._visit("price_lists", "Price lists", "price-lists")
        for p in lists[:4]:
            t.say(f"  - {p.get('name')}")
        await self._open("price-lists", lists)
        regs = await self._visit("registrations", "Registrations", "registrations")
        await self._open("registrations", regs)

    async def work(self) -> None:
        t = self.t
        t.section("16. Work — tasks, screenings, skills, samples")
        tasks = await self._visit("tasks", "Tasks", "tasks")
        await self._open("tasks", tasks)
        screenings = await self._visit("screenings", "Screenings", "screenings")
        await self._open("screenings", screenings)
        skills = await self._visit("skills", "Skills", "skills")
        await self._open("skills", skills)
        samples = await self._visit("samples", "Samples", "samples")
        await self._open("samples", samples)
