# 0133 · Product specifications, versions in force and deterministic pass/fail

- Status: accepted
- Date: 2026-12-02
- Implements: Build Map row 49 (specifications for certificates of analysis); PRD-03e, PRD-06;
  CORE_PRODUCT_CHECKLIST §4.3
- Extends: ADR 0074 (archive), 0081 (paths), 0082 (product master)

## Context

A certificate of analysis (CoA) prints a batch's results against what the product grade must
meet. Buyers judge a batch by it, and a supplier's CoA is checked against our own limits before we
accept goods. The limits change over time (a tighter water limit agreed with a buyer from a date),
and an old CoA must stay explainable against the version it was tested to.

## Decision

1. **Specifications are versioned per product grade** (`product_specs`: grade, revision 1..n,
   title, `effective_from`/`effective_to` inclusive, status, `based_on_id`; parameters in
   `product_spec_parameters`). Without a grade the product's grade is used, else "Standard".
   - A draft changes freely (`PATCH`, parameters replaced as a set).
   - `PATCH {status: active}` puts a draft in force; it needs `effective_from` (422) and at least
     one parameter (409). The version in force for the grade becomes `superseded` and ends the day
     before (409 when the new one doesn't start after it). One version in force per grade (partial
     unique index).
   - Active and superseded versions are **frozen** (409 `spec_frozen`), except their title and
     notes: inspections were judged against them. A new version is created instead
     (`based_on_spec_id` copies the parameters).
   - `DELETE` archives; refused (409 `has_dependents`) while inspections that aren't cancelled
     use the version. Writes are audited on the product (`spec.<id>.<field>`, with each parameter
     as a printed line) with `product.spec_*` events, like packings (ADR 0082).
2. **Parameters**: name (unique per version, ignoring case and spacing), test method, kind
   `numeric` (min/max, each inclusive or not, target, typical, `round_to` 0–8 decimals) or `text`
   (accepted answers), unit as printed on CoAs (`%`, `ppm`, `mg/kg`, `°C`, `Hazen`...),
   `required`. Limits are `NUMERIC(24,10)` and travel as strings.
3. **Pass/fail is pure and deterministic** (`app/services/quality/evaluation.py`):
   - A result is read as a **range**: `99.82` a single value, `< 0.05`/`NMT 0.05` everything below,
     `>= 98`/`NLT 98` everything above. It passes when the whole range is inside the limits,
     fails when none of it is, and otherwise is `not_evaluated` (`straddles_limit`): a detection
     limit above a maximum can't be judged, so a person decides. Nothing is guessed.
   - Numbers are read strictly: a dot is the decimal mark; a comma only separates thousands in a
     number that also has a decimal part. `0,5` and `1,500` are ambiguous and refused
     (`unreadable`).
   - With `round_to`, an exact value is rounded half up before comparing (the pharmacopoeia
     rounding rule); detection limits are never rounded.
   - Text results pass when they equal an accepted answer ignoring case, spacing and `.,;:!`;
     otherwise they fail. A parameter without limits or answers is only `reported`.
   - The inspection outcome: any failure fails; any undecided result, or a required parameter
     without a result, is `incomplete`; otherwise `pass`.
   Boundaries, inclusivity, detection limits, rounding and units are covered by parametrised and
   property tests (`tests/services/quality/test_evaluation.py`).
4. **Units convert exactly inside a family, or not at all** (`measures.py`): mass fraction (`%`,
   `g/100 g`, `g/kg`, `ppm` = `mg/kg`, `mg/100 g`, `ppb` = `µg/kg`), concentration in a liquid
   (`g/L`, `g/100 mL`, `mg/L`, `µg/L`) and temperature (`°C`, `°F`, `K`, affine). A mass fraction
   never converts to a concentration (that needs a density); `% v/v` is not `%`. Other units
   (Hazen, CFU/g) compare by spelling only. Rec 20 codes are accepted where one exists (`P1`, `59`,
   `CEL`...). A unit in the result text that disagrees with the unit given is `unit_conflict`.

## Consequences

- Inspections stay reproducible: the parameters they were judged against never change.
- A result a person can't express in these rules (a range `0.2 - 0.4`, `ND` without a limit) is
  left for their decision rather than passed.
