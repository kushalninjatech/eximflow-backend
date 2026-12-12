"""Approvals and autonomy: the fixed value sets and the action catalogue (BUILD_PROMPT §10).

Pure data. Every value here is mirrored by a CHECK constraint in migration 0012 (ADR 0006).
The NEVER_AUTOMATIC set is the product's hard safety line (CLAUDE.md rule 2): no autonomy policy,
however it is written, can make these actions automatic. The database enforces it too.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.core.constants import Channel
from app.core.integration_constants import ThreadChannel


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    EDITED_AND_APPROVED = "edited_and_approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    # An automatic ("done for you") action undone inside its undo window.
    CANCELLED = "cancelled"


APPROVED_STATUSES: Final = frozenset({ApprovalStatus.APPROVED, ApprovalStatus.EDITED_AND_APPROVED})


class ApprovalRoute(StrEnum):
    """How a proposal was handled: a person must approve, or it ran under a policy."""

    REQUIRE_APPROVAL = "require_approval"
    AUTO_WITH_UNDO = "auto_with_undo"
    # A person wrote and sent it themselves (composer, inbox reply): their send is the approval
    # (ADR 0096). Recorded as decided by them, never by a policy.
    SENT_BY_PERSON = "sent_by_person"


class ApprovalTab(StrEnum):
    """The Approvals screen's tabs (BUILD_PROMPT §1.4); counts are returned for each."""

    ALL = "all"
    DEADLINE_RISK = "deadline_risk"
    MONEY = "money"
    DECISIONS = "decisions"


class RouteReason(StrEnum):
    NEVER_AUTOMATIC = "never_automatic"
    FIRST_CONTACT = "first_contact"
    SENSITIVE_RECIPIENT = "sensitive_recipient"
    RISK_FLAGS = "risk_flags"
    NO_POLICY = "no_policy"
    POLICY_MISMATCH = "policy_mismatch"
    ALWAYS_ASK = "always_ask"
    LOW_CONFIDENCE = "low_confidence"
    CONDITIONS_NOT_MET = "conditions_not_met"
    POLICY_ALLOWS = "policy_allows"
    SENT_BY_PERSON = "sent_by_person"
    # It would have run on its own, but this month's allowance for automatic actions is used up
    # and the workspace chose to pause (ADR 0214): a person approves it instead.
    ALLOWANCE_EXHAUSTED = "allowance_exhausted"
    # Earned autonomy v2 (ADR 0213, ADR 0210 §5.1-5.2).
    # Triggered by what a reader took from outside the company (or nobody said where it came
    # from), and the action doesn't allow an untrusted trigger.
    UNTRUSTED_TRIGGER = "untrusted_trigger"
    # The words were not our own template (or nobody said who wrote them): in v1 a person reads
    # every message a model worded.
    AI_FREE_TEXT = "ai_free_text"
    # No autonomy gate exists for this action and recipient class (or for the policy's level):
    # it can't run on its own whatever the policy says.
    NO_GATE = "no_gate"
    # --- #30 autonomy demotion: contract values for the caps ticket (ADR 0459, migration 0592).
    # It would have run on its own, but this policy's daily cap is reached.
    POLICY_DAILY_CAP = "policy_daily_cap"
    # It would have run on its own, but the workspace's daily cap is reached.
    WORKSPACE_DAILY_CAP = "workspace_daily_cap"
    # Far more automatic actions today than usual: held for a person.
    ANOMALY_HOLD = "anomaly_hold"


class AutonomyLevel(StrEnum):
    ALWAYS_ASK = "always_ask"
    # Automatic only when calibrated confidence >= the policy threshold and there are no risk flags.
    ASK_IF_UNSURE = "ask_if_unsure"
    # Automatic, logged, with an undo window before anything is sent.
    ACT_THEN_TELL = "act_then_tell"


# Most cautious first; earned-autonomy suggestions move one step along this ladder.
LEVEL_LADDER: Final = (
    AutonomyLevel.ALWAYS_ASK,
    AutonomyLevel.ASK_IF_UNSURE,
    AutonomyLevel.ACT_THEN_TELL,
)


class RecipientClass(StrEnum):
    REGULAR_FORWARDER = "regular_forwarder"
    CUSTOMER = "customer"
    SUPPLIER = "supplier"
    BANK = "bank"
    GOVERNMENT = "government"
    NEW_RECIPIENT = "new_recipient"
    OTHER = "other"
    # --- #332 drives: the workspace's own cloud drive (ADR 0418), not another party.
    OWN_STORAGE = "own_storage"


# Recipient classes that no policy may make automatic.
SENSITIVE_RECIPIENT_CLASSES: Final = frozenset(
    {RecipientClass.GOVERNMENT, RecipientClass.NEW_RECIPIENT}
)


class FeedbackKind(StrEnum):
    APPROVE_AS_IS = "approve_as_is"
    EDIT = "edit"
    REJECT = "reject"
    THUMBS_UP = "thumbs_up"
    THUMBS_DOWN = "thumbs_down"
    # A reviewer confirmed / corrected an AI-read document field (ADR 0042: field_corrections are
    # mirrored here so learning reads one table).
    FIELD_CONFIRMED = "field_confirmed"
    FIELD_CORRECTED = "field_corrected"


class AutomationKey(StrEnum):
    SMART_INBOX = "smart_inbox"
    DOCUMENT_READING = "document_reading"
    DOCUMENT_CHECK = "document_check"
    DOCUMENT_DRAFTING = "document_drafting"
    FOLLOW_UPS = "follow_ups"
    FREIGHT_QUOTES = "freight_quotes"
    LIVE_TRACKING = "live_tracking"
    COLLECTIONS = "collections"
    PURSER = "purser"
    # The four desks (ADR 0210 §4.1, ADR 0456).
    DOCUMENTATION_DESK = "documentation_desk"
    LOGISTICS_DESK = "logistics_desk"
    COLLECTIONS_DESK = "collections_desk"
    SALES_DESK = "sales_desk"
    # --- #138 AG4 wave base: replies to a party's AI system over channel `a2a` (ADR 0268).
    EXTERNAL_AGENTS = "external_agents"


# The `automation` of an approval recorded for a message a person sent themselves (ADR 0096). It is
# not an automation: no policy, no earned-autonomy stats and no AI feature belong to it.
MANUAL_AUTOMATION: Final = "manual"
# Every value `approvals.automation` may hold.
APPROVAL_AUTOMATIONS: Final = (*(k.value for k in AutomationKey), MANUAL_AUTOMATION)


class ActionType(StrEnum):
    # Outbound messages to a party contact.
    SEND_MESSAGE = "send_message"
    SEND_REMINDER = "send_reminder"
    SEND_DOCUMENT = "send_document"
    SEND_BUYER_UPDATE = "send_buyer_update"
    REQUEST_AMENDMENT = "request_amendment"
    SEND_PAYMENT_REMINDER = "send_payment_reminder"
    SUBMIT_SHIPPING_INSTRUCTIONS = "submit_shipping_instructions"
    # Internal decisions.
    FINALIZE_DOCUMENT = "finalize_document"
    SELECT_FREIGHT_QUOTE = "select_freight_quote"
    # Never automatic, whatever the policy (BUILD_PROMPT §10).
    MOVE_MONEY = "move_money"
    CHANGE_BANK_DETAILS = "change_bank_details"
    GOVERNMENT_FILING = "government_filing"
    ACCEPT_LC_AMENDMENT = "accept_lc_amendment"
    CHANGE_BUYER_COMMITMENT = "change_buyer_commitment"
    DELETE_DATA = "delete_data"
    # Internal decisions on what the AI learned (BUILD_PROMPT §11.2): always a person's call.
    CONFIRM_MEMORY = "confirm_memory"
    ADOPT_RULE = "adopt_rule"
    # A change to a record that AI read or worked out (ETD from a booking confirmation, a
    # container number from a BL draft). Applied inside our database by the approving person
    # through the record's single writer, at the version the AI saw (ADR 0210 §4.4, ADR 0211).
    APPLY_RECORD_CHANGE = "apply_record_change"
    # --- #349 import lc: submitting an LC application commits the credit line (ADR 0397).
    SUBMIT_LC_APPLICATION = "submit_lc_application"
    # --- #332 drives: copy a shipment's final documents to the workspace's own cloud drive
    # (ADR 0418). Data leaves EximFlow, so it goes through Approvals and the outbox.
    SAVE_TO_DRIVE = "save_to_drive"
    # --- #350 import lc presentations: waiving discrepancies commits payment (ADR 0397 §9).
    ACCEPT_LC_DISCREPANCIES = "accept_lc_discrepancies"
    # --- #138 AG4 wave base (ADR 0268): a booking request through a carrier's API commits
    # freight; confirming a party's AI system address decides who we exchange data with.
    SUBMIT_BOOKING_REQUEST = "submit_booking_request"
    VERIFY_AGENT_ENDPOINT = "verify_agent_endpoint"
    # --- #264 report schedules: a person approves, once per target, format, outside recipients
    # and content, a schedule that emails a report outside the company (standing approval).
    APPROVE_REPORT_SCHEDULE = "approve_report_schedule"


NEVER_AUTOMATIC: Final = frozenset(
    {
        ActionType.MOVE_MONEY,
        ActionType.CHANGE_BANK_DETAILS,
        ActionType.GOVERNMENT_FILING,
        ActionType.ACCEPT_LC_AMENDMENT,
        ActionType.CHANGE_BUYER_COMMITMENT,
        ActionType.DELETE_DATA,
        ActionType.CONFIRM_MEMORY,
        ActionType.ADOPT_RULE,
        # --- #349 import lc
        ActionType.SUBMIT_LC_APPLICATION,
        # --- #350 import lc presentations
        ActionType.ACCEPT_LC_DISCREPANCIES,
        # --- #138 AG4 wave base (ADR 0268)
        ActionType.SUBMIT_BOOKING_REQUEST,
        ActionType.VERIFY_AGENT_ENDPOINT,
        # --- #264 report schedules
        ActionType.APPROVE_REPORT_SCHEDULE,
    }
)

# Not NEVER_AUTOMATIC, but with no automatic path in v1: no policy may raise them above
# `always_ask` and routing always asks a person. `apply_record_change` is applied as the person
# who approves it, so an automatic route has no one to apply it as (ADR 0211). Earned-autonomy
# gates (ADR 0213) may open a path later; until then this set is the guard.
PERSON_ONLY: Final = frozenset({ActionType.APPLY_RECORD_CHANGE})

# Outbox kind for every outbound message; other approved actions use `approval.<action_type>`.
MESSAGE_OUTBOX_KIND: Final = "message.send"

# Message payload fields a person may change when approving with edits.
MESSAGE_EDITABLE_FIELDS: Final = frozenset({"subject", "body", "attachments"})


@dataclass(frozen=True)
class ActionSpec:
    type: ActionType
    sends_message: bool
    # The approval must carry a money value and approvers' limits apply.
    affects_money: bool = False
    # A "decision" (Approvals tab) rather than a message.
    is_decision: bool = False
    # Applied inside our own database when approved (no external side effect, so no outbox
    # item): a registered `ApprovalApplier` carries it out in the approval's transaction.
    applies_internally: bool = False
    # May still run on its own when what triggered it was read from outside the company (ADR
    # 0210 §5.2). Only a template reminder to a contact already in master data: a crafted email
    # can at most make us send one extra templated reminder.
    tainted_trigger_allowed: bool = False

    @property
    def never_automatic(self) -> bool:
        return self.type in NEVER_AUTOMATIC

    @property
    def outbox_kind(self) -> str:
        return MESSAGE_OUTBOX_KIND if self.sends_message else f"approval.{self.type.value}"

    @property
    def editable_fields(self) -> frozenset[str]:
        return MESSAGE_EDITABLE_FIELDS if self.sends_message else frozenset()


def _spec(
    t: ActionType,
    *,
    sends: bool,
    money: bool = False,
    decision: bool = False,
    internal: bool = False,
    tainted: bool = False,
) -> ActionSpec:
    return ActionSpec(
        type=t,
        sends_message=sends,
        affects_money=money,
        is_decision=decision,
        applies_internally=internal,
        tainted_trigger_allowed=tainted,
    )


ACTIONS: Final[dict[ActionType, ActionSpec]] = {
    s.type: s
    for s in (
        _spec(ActionType.SEND_MESSAGE, sends=True),
        _spec(ActionType.SEND_REMINDER, sends=True, tainted=True),
        _spec(ActionType.SEND_DOCUMENT, sends=True),
        _spec(ActionType.SEND_BUYER_UPDATE, sends=True),
        _spec(ActionType.REQUEST_AMENDMENT, sends=True),
        _spec(ActionType.SEND_PAYMENT_REMINDER, sends=True),
        _spec(ActionType.SUBMIT_SHIPPING_INSTRUCTIONS, sends=True),
        _spec(ActionType.FINALIZE_DOCUMENT, sends=False, decision=True),
        _spec(ActionType.SELECT_FREIGHT_QUOTE, sends=False, money=True, decision=True),
        _spec(ActionType.MOVE_MONEY, sends=False, money=True, decision=True),
        # Approving verifies the party bank account it names (second person, ADR 0079).
        _spec(ActionType.CHANGE_BANK_DETAILS, sends=False, decision=True, internal=True),
        _spec(ActionType.GOVERNMENT_FILING, sends=False, decision=True),
        _spec(ActionType.ACCEPT_LC_AMENDMENT, sends=False, money=True, decision=True),
        _spec(ActionType.CHANGE_BUYER_COMMITMENT, sends=False, money=True, decision=True),
        _spec(ActionType.DELETE_DATA, sends=False, decision=True),
        _spec(ActionType.CONFIRM_MEMORY, sends=False, decision=True, internal=True),
        _spec(ActionType.ADOPT_RULE, sends=False, decision=True, internal=True),
        _spec(ActionType.APPLY_RECORD_CHANGE, sends=False, decision=True, internal=True),
        # --- #349 import lc: applied to the LC when approved; the LC amount is the money value.
        _spec(
            ActionType.SUBMIT_LC_APPLICATION, sends=False, money=True, decision=True, internal=True
        ),
        # --- #332 drives: carried out by the drive sender (`approval.save_to_drive` outbox kind).
        _spec(ActionType.SAVE_TO_DRIVE, sends=False),
        # --- #350 import lc presentations: applied to the presentation when approved.
        _spec(
            ActionType.ACCEPT_LC_DISCREPANCIES,
            sends=False,
            money=True,
            decision=True,
            internal=True,
        ),
        # --- #138 AG4 wave base (ADR 0268): the booking request goes out through the outbox
        # (`approval.submit_booking_request`, #157); the endpoint check is applied inside our
        # database by its `ApprovalApplier` (#156).
        _spec(ActionType.SUBMIT_BOOKING_REQUEST, sends=False, money=True, decision=True),
        _spec(ActionType.VERIFY_AGENT_ENDPOINT, sends=False, decision=True, internal=True),
        # --- #264 report schedules: applied to the schedule when decided (ADR 0393).
        _spec(ActionType.APPROVE_REPORT_SCHEDULE, sends=False, decision=True, internal=True),
    )
}

# What each automation may propose. Purser drafts on a person's request, so it may propose any
# action; every other automation proposes only its own job's actions.
AUTOMATION_ACTIONS: Final[dict[AutomationKey, frozenset[ActionType]]] = {
    AutomationKey.SMART_INBOX: frozenset({ActionType.SEND_MESSAGE}),
    AutomationKey.DOCUMENT_READING: frozenset({ActionType.FINALIZE_DOCUMENT}),
    AutomationKey.DOCUMENT_CHECK: frozenset(
        {ActionType.REQUEST_AMENDMENT, ActionType.SEND_MESSAGE}
    ),
    AutomationKey.DOCUMENT_DRAFTING: frozenset(
        {
            ActionType.SEND_DOCUMENT,
            ActionType.FINALIZE_DOCUMENT,
            ActionType.SUBMIT_SHIPPING_INSTRUCTIONS,
            ActionType.GOVERNMENT_FILING,
        }
    ),
    AutomationKey.FOLLOW_UPS: frozenset({ActionType.SEND_REMINDER, ActionType.SEND_MESSAGE}),
    AutomationKey.FREIGHT_QUOTES: frozenset(
        {ActionType.SELECT_FREIGHT_QUOTE, ActionType.SEND_MESSAGE}
    ),
    # Buyer updates, and the carrier/forwarder messages of a chosen recovery plan (ADR 0057);
    # carrier data that changes a record a person typed is proposed as a record change (ADR 0211).
    AutomationKey.LIVE_TRACKING: frozenset(
        {ActionType.SEND_BUYER_UPDATE, ActionType.SEND_MESSAGE, ActionType.APPLY_RECORD_CHANGE}
    ),
    # Payment reminders, and correction requests to the customs broker when a declaration
    # blocks an incentive claim (ADR 0045). Government filings stay drafted for a person.
    AutomationKey.COLLECTIONS: frozenset(
        {
            ActionType.SEND_PAYMENT_REMINDER,
            ActionType.REQUEST_AMENDMENT,
            ActionType.GOVERNMENT_FILING,
            # --- #349 import lc: a finance person submits an LC application (ADR 0397).
            ActionType.SUBMIT_LC_APPLICATION,
            # --- #350 import lc presentations: waiving discrepant documents (ADR 0397 §9).
            ActionType.ACCEPT_LC_DISCREPANCIES,
            ActionType.SEND_MESSAGE,  # --- #671 money-at-risk follow-ups a person asked for
        }
    ),
    # The four desks (ADR 0210 §4.1, ADR 0456). A government filing is always a proposal a person
    # approves (`NEVER_AUTOMATIC`), and so is a booking request to a carrier (#138, ADR 0268).
    AutomationKey.DOCUMENTATION_DESK: frozenset(
        {
            ActionType.REQUEST_AMENDMENT,
            ActionType.SEND_DOCUMENT,
            ActionType.SEND_MESSAGE,
            ActionType.SEND_REMINDER,
            ActionType.FINALIZE_DOCUMENT,
            ActionType.APPLY_RECORD_CHANGE,
            ActionType.GOVERNMENT_FILING,
        }
    ),
    AutomationKey.LOGISTICS_DESK: frozenset(
        {
            ActionType.SEND_REMINDER,
            ActionType.SEND_MESSAGE,
            ActionType.SUBMIT_SHIPPING_INSTRUCTIONS,
            ActionType.SEND_BUYER_UPDATE,
            ActionType.SELECT_FREIGHT_QUOTE,
            ActionType.APPLY_RECORD_CHANGE,
            # --- #138 AG4 wave base
            ActionType.SUBMIT_BOOKING_REQUEST,
        }
    ),
    AutomationKey.COLLECTIONS_DESK: frozenset(
        {ActionType.SEND_PAYMENT_REMINDER, ActionType.REQUEST_AMENDMENT, ActionType.SEND_MESSAGE}
    ),
    AutomationKey.SALES_DESK: frozenset(
        {ActionType.SEND_MESSAGE, ActionType.SEND_REMINDER, ActionType.SEND_DOCUMENT}
    ),
    AutomationKey.PURSER: frozenset(ActionType),
    # --- #138 AG4 wave base: replies to a party's AI system, over channel `a2a` only (ADR 0268).
    AutomationKey.EXTERNAL_AGENTS: frozenset(
        {ActionType.SEND_MESSAGE, ActionType.SEND_BUYER_UPDATE, ActionType.SEND_DOCUMENT}
    ),
}


def action_spec(action: ActionType) -> ActionSpec:
    return ACTIONS[action]


# Actions that may run on their own after an untrusted trigger: see
# `ActionSpec.tainted_trigger_allowed`.
TAINTED_TRIGGER_ALLOWED: Final = frozenset(
    t for t, s in ACTIONS.items() if s.tainted_trigger_allowed
)


def may_propose(automation: AutomationKey, action: ActionType) -> bool:
    return action in AUTOMATION_ACTIONS[automation]


# Risk flags raised by the platform itself (the outbound scanner adds its finding codes).
class RiskFlag(StrEnum):
    FIRST_CONTACT = "first_contact"
    SCAN_BLOCKED = "scan_blocked"
    # Drafted in Purser at a person's request: always goes to Approvals, whatever the policy
    # (ADR 0058). Purser drafts; it never sends.
    CHAT_DRAFT = "chat_draft"
    # The conversation had read messages or documents from outside the company earlier.
    UNTRUSTED_CONTEXT = "untrusted_context"
    # What triggered it was read from outside the company by a reader (ADR 0213): a person
    # checks it, unless the action allows an untrusted trigger (template reminders).
    UNTRUSTED_TRIGGER = "untrusted_trigger"
    # The words were written by a model rather than taken from our own template (ADR 0213).
    AI_FREE_TEXT = "ai_free_text"
    # Drafted from a voice note: a person checks what was understood (ADR 0210 §7).
    VOICE_ORIGIN = "voice_origin"
    # The words were machine-translated; a person checks the back-translation (ADR 0463).
    TRANSLATED = "translated"
    # --- #138 AG4 wave base (ADR 0268)
    # Drafted by the customer's own AI client over MCP (#152): a person checks it.
    EXTERNAL_CLIENT_DRAFT = "external_client_draft"
    # Exchanged with a party's AI system over A2A (#156 decides when it raises this).
    AGENT_CHANNEL = "agent_channel"


class RejectReasonCode(StrEnum):
    """Why a person rejected, undid or reported an AI action (ADR 0210 §5.3). Optional for a
    person; the first four are critical errors (they block a gate, and demote a policy in part 2
    of ADR 0213)."""

    WRONG_RECIPIENT = "wrong_recipient"
    WRONG_RECORD = "wrong_record"
    WRONG_FACT = "wrong_fact"
    WRONG_LANGUAGE = "wrong_language"
    DUPLICATE = "duplicate"
    NOT_NEEDED = "not_needed"
    TONE = "tone"
    OTHER = "other"


CRITICAL_REASON_CODES: Final = frozenset(
    {
        RejectReasonCode.WRONG_RECIPIENT,
        RejectReasonCode.WRONG_RECORD,
        RejectReasonCode.WRONG_FACT,
        RejectReasonCode.WRONG_LANGUAGE,
    }
)


class DecidedVia(StrEnum):
    """Where a person decided an approval (ADR 0210 §7): recorded by the channels that know."""

    WEB = "web"
    APP = "app"
    WHATSAPP = "whatsapp"
    MCP = "mcp"


class DemotionReason(StrEnum):
    """Why a policy was lowered to `always_ask` without a person asking (ADR 0213)."""

    # A rejection, an undo or a "this was wrong" report with a critical reason code (part 2).
    CRITICAL_ERROR = "critical_error"
    # The outbound scanner blocked an item this policy would have sent on its own (part 2).
    SCAN_BLOCKED = "scan_blocked"
    # Migration 0122: every level raised before gates existed was raised without evidence.
    GATE_RESET = "gate_reset"


# --- #332 drives: saving to the workspace's drive is proposed with the documents job (ADR 0418).
AUTOMATION_ACTIONS[AutomationKey.DOCUMENT_DRAFTING] = AUTOMATION_ACTIONS[
    AutomationKey.DOCUMENT_DRAFTING
] | frozenset({ActionType.SAVE_TO_DRIVE})


# --- #138 AG4 wave base: every value `approvals.channel` may hold. The message channels, plus
# `a2a` for an exchange with a party's AI system (ADR 0268). `a2a` is a thread channel, not a
# `Channel`: parties, contacts and compose never offer it.
APPROVAL_CHANNELS: Final = (*(c.value for c in Channel), ThreadChannel.A2A.value)
# --- end #138
