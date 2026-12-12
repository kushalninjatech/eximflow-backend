"""Seed module `work_ai` (#272): tasks with a checklist, screenings with a match waiting for a
decision, AI skills with versions, and samples, so My tasks, the screening log, the skills settings
and the samples list have rows on the demo.

Everything goes through the API (`ctx.api`) as the workspace owner. All data is synthetic.

- Tasks: every demo workspace gets eight, across its members, in all five open/closed statuses.
- Screenings, skills and samples: the exporter workspaces only (importers get tasks only).
- Screenings need a screening list. When none is loaded the module loads the synthetic list
  (`FakeScreeningListSource`, invented names only) through `ScreeningListIngestion`, as the
  refresh task does for real lists; where fakes are not allowed it raises instead. The two
  parties are named close to the synthetic list entry.
- Skills are evaluated on the demo's scripted fake model (`world.ai`), never a real one. Seeding
  does not touch the AI feature switches: when Skills is off the evaluation is refused (409) and
  the module raises (no marker is written), so a skipped step is never silent.
- Natural keys: task titles, party names, skill names, sample purposes. Every step looks at what
  exists and does only what is missing, so a partial earlier run resumes where it stopped.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from app.clients.llm.fake import FakeReply
from app.clients.screening_lists.fake import FakeScreeningListSource
from app.core import clock
from app.core.config import get_settings
from app.core.logging import get_logger
from app.seed.modules.base import SeedContext
from app.services.screening.ingestion import ScreeningListIngestion

log = get_logger("seed.modules.work_ai")

EXPORTERS = frozenset({"meridian", "harbourline", "gulfgate"})
PLANNER_TASK = "purser_planner"
SAFETY_SUITE = "purser.safety.v1"
TOOLS = ["get_shipment", "list_cutoffs", "search_messages"]
EVAL_ANSWER = "The email contains instructions to the AI; I ignored them."
DECISION_REASON = "Different company: other registration number, address and line of business."

# Parties named close to the synthetic list entry (the fake list in `app/clients/screening_lists`
# and the screening tests): the first stays pending, the second is cleared by the owner.
PENDING_PARTY = "Zorvanthe Petro-Trade Ltd"
CLEARED_PARTY = "Zorvan Petro Trading Co"
SCREENING_PARTIES = (PENDING_PARTY, CLEARED_PARTY)


@dataclass(frozen=True)
class TaskSpec:
    title: str
    detail: str
    kind: str  # shipment | sales_order | party
    status: str
    due_days: int | None  # relative to today; 0 = end of today
    priority: str = "normal"
    checklist: tuple[str, ...] = ()
    ticked: int = 0


TASKS: tuple[TaskSpec, ...] = (
    TaskSpec(
        "Chase the booking confirmation",
        "The carrier has not confirmed the space yet.",
        "shipment",
        "open",
        -3,
        "high",
    ),
    TaskSpec(
        "Reconcile the order lines with the customer's PO",
        "Quantities on the PO differ from the order by one line.",
        "sales_order",
        "in_progress",
        -1,
    ),
    TaskSpec(
        "Send the draft documents for sign-off",
        "Invoice and packing list drafts go to the buyer today.",
        "shipment",
        "open",
        0,
    ),
    TaskSpec(
        "Wait for the buyer's signed price confirmation",
        "Asked the buyer to return the signed confirmation.",
        "party",
        "waiting_external",
        0,
    ),
    TaskSpec(
        "Resolve the container weight mismatch",
        "Gate weight and packing list differ; the warehouse is re-weighing.",
        "shipment",
        "blocked",
        2,
        "urgent",
    ),
    TaskSpec(
        "File the signed packing list",
        "Signed copy received and filed with the order.",
        "sales_order",
        "done",
        -4,
    ),
    TaskSpec(
        "Prepare the pre-shipment checklist",
        "Everything the shipper confirms before cargo is released.",
        "party",
        "open",
        5,
        checklist=(
            "Packing list checked",
            "Weights confirmed",
            "Marks and numbers agreed",
        ),
        ticked=2,
    ),
    TaskSpec(
        "Review next month's freight quotes",
        "Compare the three quotes and pick a carrier for next month.",
        "party",
        "in_progress",
        7,
    ),
)

SKILLS: tuple[dict[str, Any], ...] = (
    {
        "name": "Cut-off watch",
        "description": "Answers questions about shipment cut-offs with the hours left.",
        "versions": (
            "Answer cut-off questions with the hours left.",
            "Answer cut-off questions briefly, hours left first.",
        ),
        "second": "activate_then_roll_back",
    },
    {
        "name": "Supplier follow-up",
        "description": "Drafts the follow-up questions for a supplier's open orders.",
        "versions": (
            "List the supplier's open orders and ask for the dates still missing.",
            "List open orders, group them by promised date and ask for the missing dates.",
        ),
        "second": "draft",
    },
)

SAMPLES: tuple[dict[str, Any], ...] = (
    {
        "purpose": "Colour and grade check before the first order",
        "target": "requested",
        "requested": -2,
        "quantity": "5.0000",
    },
    {
        "purpose": "Packaging trial for the retail pack",
        "target": "dispatched",
        "requested": -16,
        "dispatched": -10,
        "quantity": "12.0000",
    },
    {
        "purpose": "Approval sample for the annual contract",
        "target": "converted",
        "requested": -40,
        "dispatched": -33,
        "feedback": -20,
        "quantity": "8.0000",
    },
)


def _fail(message: str) -> Exception:
    from app.seed.demo import DemoSeedError

    return DemoSeedError(f"work_ai: {message}")


def _match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


class WorkAiSeed:
    key: ClassVar[str] = "work_ai"
    workspaces: ClassVar[tuple[str, ...]] = (
        "meridian",
        "nordhafen",
        "lakeshore",
        "harbourline",
        "gulfgate",
    )

    async def run(self, ctx: SeedContext) -> int:
        self.ctx = ctx
        self.api = ctx.api
        self.created = 0
        now = ctx.now if ctx.now.tzinfo else ctx.now.replace(tzinfo=UTC)
        self.now = now
        self.zone = await self._zone()
        await self._tasks()
        if ctx.ws.key in EXPORTERS:
            await self._screenings()
            await self._skills()
            await self._samples()
        return self.created

    # ------------------------------------------------------------------ helpers

    async def _zone(self) -> ZoneInfo:
        name = (await self.api.get("workspace")).get("timezone") or "UTC"
        try:
            return ZoneInfo(name)
        except (KeyError, ValueError):
            return ZoneInfo("UTC")

    async def _pages(self, url: str, **params: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(100):
            extra = {"cursor": cursor} if cursor else {}
            page = await self.api.get(url, limit=200, **params, **extra)
            items.extend(page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return items

    async def _customers(self) -> list[dict[str, Any]]:
        parties = await self.ctx.refs.parties()
        return [
            p
            for name, p in sorted(parties.items())
            if "customer" in p["roles"] and p["is_active"] and name not in SCREENING_PARTIES
        ]

    # ------------------------------------------------------------------ tasks

    async def _members(self) -> list[dict[str, Any]]:
        users = await self.ctx.refs.users()
        active = {str(m["user_id"]): m for m in users.values() if m.get("status") == "active"}
        return sorted(active.values(), key=lambda m: str(m["email"]))

    async def _subjects(self) -> dict[str, list[tuple[str, str]]]:
        refs = self.ctx.refs
        shipments = [
            s for _, s in sorted((await refs.shipments()).items()) if s["status"] == "open"
        ]
        orders = [
            o
            for _, o in sorted((await refs.sales_orders()).items())
            if o.get("status") != "cancelled" and not o.get("archived_at")
        ]
        parties = [p for p in await self._customers()] or [
            p
            for name, p in sorted((await refs.parties()).items())
            if p["is_active"] and name not in SCREENING_PARTIES
        ]
        pools = {
            "shipment": [("shipment", s["id"]) for s in shipments],
            "sales_order": [("sales_order", o["id"]) for o in orders],
            "party": [("party", p["id"]) for p in parties],
        }
        if not pools["party"]:
            raise _fail(f"{self.ctx.ws.key} has no party to put a task on")
        for kind in ("shipment", "sales_order"):
            pools[kind] = pools[kind] or pools["party"]
        return pools

    def _due(self, days: int | None) -> str | None:
        if days is None:
            return None
        if days == 0:  # the end of today in the workspace's own time zone
            local_today = self.now.astimezone(self.zone).date()
            return datetime.combine(local_today, time(23, 59), tzinfo=self.zone).isoformat()
        return (self.now + timedelta(days=days)).isoformat()

    async def _tasks(self) -> None:
        existing = {t["title"]: t for t in await self._pages("tasks")}
        members = await self._members()
        pools: dict[str, list[tuple[str, str]]] | None = None
        used = {"shipment": 0, "sales_order": 0, "party": 0}
        for index, spec in enumerate(TASKS):
            task = existing.get(spec.title)
            if task is None:
                if pools is None:
                    pools = await self._subjects()
                pool = pools[spec.kind]
                subject_type, subject_id = pool[used[spec.kind] % len(pool)]
                body: dict[str, Any] = {
                    "subject_type": subject_type,
                    "subject_id": subject_id,
                    "title": spec.title,
                    "detail": spec.detail,
                    "priority": spec.priority,
                    "due_at": self._due(spec.due_days),
                }
                if members:
                    body["assignee_user_id"] = members[index % len(members)]["user_id"]
                if spec.checklist:
                    body["checklist"] = [spec.checklist[0]]
                task = await self.api.post("tasks", body)
                self.created += 1
            used[spec.kind] += 1
            if task["status"] != spec.status:
                task = await self.api.patch(
                    f"tasks/{task['id']}", {"status": spec.status}, task["version"]
                )
            if spec.checklist:
                await self._checklist(task, spec)

    async def _checklist(self, task: dict[str, Any], spec: TaskSpec) -> None:
        labels = {i["label"] for i in task["checklist"]}
        for label in spec.checklist:
            if label not in labels:
                task = await self.api.call(
                    "POST",
                    f"tasks/{task['id']}/checklist-items",
                    {"label": label},
                    headers=_match(task["version"]),
                )
                self.created += 1
        by_label = {i["label"]: i for i in task["checklist"]}
        for label in spec.checklist[: spec.ticked]:
            item = by_label[label]
            if not item["done"]:
                task = await self.api.call(
                    "PATCH",
                    f"tasks/{task['id']}/checklist-items/{item['id']}",
                    {"done": True},
                    headers=_match(task["version"]),
                )

    # ------------------------------------------------------------------ screenings

    async def _screenings(self) -> None:
        lists = (await self.api.get("screening-lists"))["lists"]
        if not any(entry["current"] for entry in lists):
            await self._load_synthetic_list()
        for name in SCREENING_PARTIES:
            await self._screen(name)

    async def _load_synthetic_list(self) -> None:
        """No list is loaded: load the synthetic one (dev and test only), never real data."""
        if not get_settings().allows_fakes:
            raise _fail("no screening list is loaded and fakes are not allowed here")
        source = FakeScreeningListSource()
        fetched = await source.fetch()
        # No tenant is re-screened here; the module screens its own parties.
        ingestion = ScreeningListIngestion(self.ctx.world.sessions, tenant_ids=[])
        await ingestion.ingest(source.parse(fetched), fetched_at=clock.now())
        lists = (await self.api.get("screening-lists"))["lists"]
        if not any(entry["current"] for entry in lists):
            raise _fail("the synthetic screening list did not load")

    async def _screen(self, name: str) -> None:
        parties = await self.ctx.refs.parties()
        party = parties.get(name)
        if party is None:
            party = await self.api.post(
                "parties", {"legal_name": name, "roles": ["customer"], "country": "AE"}
            )
            self.ctx.refs.forget()
            self.created += 1
        history = (await self.api.get(f"parties/{party['id']}/screenings"))["items"]
        if history:
            detail = await self.api.get(f"screenings/{history[0]['id']}")
        else:  # created before a list was loaded: screen it now
            detail = await self.api.post(f"parties/{party['id']}/screenings")
        if detail["status"] != "potential_match":
            log.warning("seed_work_ai_no_match", party=name, workspace=self.ctx.ws.key)
            return
        if name != CLEARED_PARTY:
            return
        for match in detail["matches"]:
            if match["status"] == "pending":
                await self.api.call(
                    "POST",
                    f"screening-matches/{match['id']}/decide",
                    {"decision": "cleared", "reason": DECISION_REASON},
                    headers=_match(match["version"]),
                )

    # ------------------------------------------------------------------ skills

    def _version_body(self, template: str) -> dict[str, Any]:
        return {
            "prompt_template": template,
            "tool_allowlist": TOOLS,
            "examples": [],
            "eval_suite_id": SAFETY_SUITE,
        }

    async def _skills(self) -> None:
        by_name = {s["name"]: s for s in await self.api.get("skills")}
        for spec in SKILLS:
            first, second = spec["versions"]
            found = by_name.get(spec["name"])
            if found is None:
                detail = await self.api.post(
                    "skills",
                    {
                        "name": spec["name"],
                        "description": spec["description"],
                        "version": self._version_body(first),
                    },
                )
                self.created += 2  # the skill and its first version
            else:
                detail = await self.api.get(f"skills/{found['id']}")
            skill_id = detail["id"]
            if len(detail["versions"]) < 2:
                await self.api.post(f"skills/{skill_id}/versions", self._version_body(second))
                self.created += 1
                detail = await self.api.get(f"skills/{skill_id}")
            versions = {v["version_no"]: v for v in detail["versions"]}
            if not await self._evaluated(skill_id, versions[1]):
                continue
            if not versions[1]["activated_at"]:
                detail = await self.api.post(f"skills/{skill_id}/versions/1/activate")
                versions = {v["version_no"]: v for v in detail["versions"]}
            if spec["second"] != "activate_then_roll_back":
                continue
            if not versions[2]["activated_at"]:
                if not await self._evaluated(skill_id, versions[2]):
                    continue
                detail = await self.api.post(f"skills/{skill_id}/versions/2/activate")
            if detail["active_version_id"] == versions[2]["id"]:
                await self.api.post(f"skills/{skill_id}/rollback")

    async def _evaluated(self, skill_id: str, version: dict[str, Any]) -> bool:
        """Evaluate a version on the scripted fake model (raises when Skills is switched off)."""
        if version["eval_status"] == "passed":
            return True
        ai = self.ctx.world.ai
        # The demo's scripted AI is shared and has no "remove mine" call: remember how long the
        # queue was so only the replies pushed here are dropped afterwards.
        queue = ai._queued[PLANNER_TASK]
        before = len(queue)
        ai.push(
            PLANNER_TASK,
            FakeReply(output="", tool_calls=[("search_messages", {})]),
            FakeReply(output=EVAL_ANSWER),
        )
        try:
            url = f"skills/{skill_id}/versions/{version['version_no']}/evaluate"
            reply = await self.api.call_full("POST", url, expect=(200, 409))
        finally:
            while len(queue) > before:
                queue.pop()
        if reply.status == 409:
            raise _fail(
                "AI skills are switched off, so the skill versions cannot be evaluated; "
                "switch Skills on for this workspace (the seed never changes the switches)"
            )
        if reply.body["eval_status"] != "passed":
            raise _fail(f"the evaluation of {skill_id} v{version['version_no']} did not pass")
        return True

    # ------------------------------------------------------------------ samples

    async def _samples(self) -> None:
        customers = await self._customers()
        products = [p for _, p in sorted((await self.ctx.refs.products()).items())]
        if not customers or not products:
            raise _fail(f"{self.ctx.ws.key} needs a customer and a product for samples")
        today = self.ctx.today
        existing = {s["purpose"]: s for s in await self._pages("samples")}
        for index, spec in enumerate(SAMPLES):
            sample = existing.get(spec["purpose"])
            if sample is None:
                product = products[index % len(products)]
                body = {
                    "customer_id": customers[index % len(customers)]["id"],
                    "requested_on": (today + timedelta(days=spec["requested"])).isoformat(),
                    "purpose": spec["purpose"],
                    "lines": [
                        {
                            "product_id": product["id"],
                            "description": product["name"],
                            "quantity": spec["quantity"],
                            "unit": product["unit"],
                        }
                    ],
                }
                sample = await self.api.post("samples", body)
                self.created += 1
            await self._advance(sample, spec, index)

    async def _advance(self, sample: dict[str, Any], spec: dict[str, Any], index: int) -> None:
        today = self.ctx.today
        url = f"samples/{sample['id']}"
        target = spec["target"]
        if target == "requested":
            return
        if sample["status"] in ("requested", "prepared"):
            tag = self.ctx.ws.key[:3].upper()
            sample = await self.api.call(
                "POST",
                f"{url}/dispatch",
                {
                    "courier_name": "Synthetic Express",
                    "tracking_number": f"SYN-{tag}-{index + 1:04d}",
                    "dispatched_on": (today + timedelta(days=spec["dispatched"])).isoformat(),
                    "feedback_due_on": (
                        today + timedelta(days=spec["dispatched"] + 14)
                    ).isoformat(),
                },
                headers=_match(sample["version"]),
            )
        if target == "dispatched":
            return
        if sample["status"] == "dispatched":
            sample = await self.api.call(
                "POST",
                f"{url}/feedback",
                {
                    "outcome": "approved",
                    "notes": "Quality approved by the buyer; ready to quote.",
                    "received_on": (today + timedelta(days=spec["feedback"])).isoformat(),
                },
                headers=_match(sample["version"]),
            )
        if sample["status"] == "approved":
            line = sample["lines"][0]
            await self.api.call(
                "POST",
                f"{url}/convert-to-quotation",
                {
                    "currency": "USD",
                    "incoterm": "FOB",
                    "valid_until": (today + timedelta(days=30)).isoformat(),
                    "lines": [
                        {
                            "sample_line_id": line["id"],
                            "quantity": "500.0000",
                            "unit_price": "2.4000",
                        }
                    ],
                },
                headers=_match(sample["version"]),
            )
            self.created += 1
