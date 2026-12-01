# 0036 · Deterministic intake security screen and hold policy

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.1 step 2, §12; CLAUDE.md hard rules 2, 3, 6

## Decision

Every inbound message is screened by pure code (`app/services/intake/screening.py`) before any
model sees it. Signals, each stored with its evidence on the thread (`risk_flags`, `risk_details`):

| Flag | Detection |
|---|---|
| `lookalike_domain` | Sender (and, for forwarded mail, the original sender) domain is not a party domain or the tenant's own mailbox domain, but its registrable name has the same skeleton (hyphens/dots removed, TR39 confusables and digit look-alikes mapped, IDN/punycode decoded, `rn`→`m`), is within Damerau-Levenshtein 1 (names ≤ 6 chars) or 2, or contains a known name with ≤ 6 extra characters. Known names shorter than 4 characters only match exactly. Free-mail domains are never protected names. |
| `bank_detail_change` | Phrase patterns in English, Hinglish/Hindi, Arabic (script and transliteration), Spanish, Portuguese, French, German, Turkish and Chinese. English "new … account" only allows bank-ish filler words, so "new order for account of …" does not match. A valid IBAN in the text (shared `app.validators.banking`) is added to the detail, masked to country + last four. |
| `urgency_pressure` | Deadline/immediacy/secrecy phrases in the same languages. |
| `risky_attachment` | Executables and scripts, macro-enabled Office files, document-looking double extensions, right-to-left-override names, executable MIME types; archives are flagged without a hold. |

**Hold policy (safer for money):** a bank-detail change is always held (hard rule 2), whoever sends
it. Lookalike domains and executable/macro attachments are held. Urgency alone and archives are
flagged, not held: trade mail is routinely urgent ("cut-off today"), and holding all of it would
train people to ignore holds. A held thread gets an audit entry and an `inbox.thread_held` event;
automations must not act on held threads. A thread is not matched to a party by sender domain when
the sender is a lookalike.

## Consequences

- False positives are cheap (a person looks), false negatives are expensive; patterns err on the
  side of flagging. The `decide`-tier model check from §8.1 comes with the intake workflow and can
  only add flags, never clear a deterministic one.
- Phrase lists are code; new languages are added with tests in `tests/services/intake/`.
