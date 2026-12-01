# 0016 · Quarantined readers and PII redaction

- Status: accepted
- Date: 2026-12-01
- Extends: CLAUDE.md hard rules 3 and 10, BUILD_PROMPT §6.3, §7 (PII policy), §12

## Decision

1. **Readers are the only model calls that see untrusted content.** A `Reader` subclass names a
   structured task and an output model. It calls `ModelRouter.run`, whose request type has no tools
   field, so a reader cannot act. It can only return data.
2. **Delimiting.** Each untrusted item is wrapped in a block:

   ```
   <<<UNTRUSTED_DATA id=<nonce> source="email">>>
   …text…
   <<<END_UNTRUSTED_DATA id=<nonce>>>
   ```

   - The nonce is 64 random bits per call, so content can't predict or forge the closing line.
   - Anything inside the content that looks like a boundary (`<<<UNTRUSTED_DATA`, any case or
     spacing) is defanged by replacing `<` with `‹`.
   - Attributes are sanitised to `[A-Za-z0-9_.:-]`.
   - Text is capped at 60,000 characters, and the block is flagged when truncated.
   - Trusted context comes only from master data. Message text never fills a prompt variable.
3. **Typed output.** Output models use `extra="forbid"`. A model that obeys an injection and adds
   fields like `send_to` or `approve` fails validation. After the retry and fallbacks the result is
   `needs_review` with no output, so nothing is acted on. The intent schema also reports
   `contains_instructions_to_ai` and `mentions_bank_details_change` as signals for the fraud checks
   in intake.
4. **Evidence.** Reader outputs carry verbatim quotes. `evidence_found()` checks them
   deterministically against the source text, and the result feeds `evidence_quality` in the
   confidence score (hard rule 5).
5. **PII redaction before every model call**, unless the task sets `allow_bank_details: true` (for
   example, reading a payment advice). What gets replaced:
   - IBANs, after a mod-97 check, taking the longest valid prefix;
   - account numbers: 6–20 digits after an account keyword in English, German, Spanish,
     Portuguese, French, Dutch, Hindi, Arabic, Chinese or Japanese, with keywords matched as whole
     words;
   - card numbers that pass the Luhn check.

   SWIFT/BIC codes are kept. The counts are returned on `RouterResult.redactions`. Logs were already
   redacted by key in `app/core/logging.py`. Prompt and response bodies go to Langfuse only when
   content capture is enabled.

## Consequences

- An injected instruction can at worst produce a wrong, but schema-valid, classification. Deciders
  treat that as a probabilistic input checked against master data, and no reader output names a
  recipient, an amount or an account.
- Redaction can hide a number a task legitimately needs. Such tasks must opt in explicitly in
  `tasks.yaml`, where reviewers can see it.
