# ADR 0706: Platform AI override per workspace

Status: accepted, 2026-12-10 (ticket #716; owner decision 2026-12-09)

## Context

The owner wants an "AI switch per workspace": a platform operator turns all AI, or one or more AI
features, off for one customer (for example while a cost spike is investigated), overriding the
workspace's own AI settings (ADR 0080, ADR 0212). Manual work must carry on (CLAUDE.md hard rule
12), and removing the override must restore the workspace's own settings untouched.

## Decision

1. **Storage.** A global table `ops_workspace_ai_overrides` (migration 0708): one row per
   workspace (`workspace_id` is the primary key, FK `tenants.id` ON DELETE CASCADE), `all_off`,
   `features_off varchar(40)[]`, `reason` (required), `set_by`, `set_at`, and
   `CHECK (all_off OR cardinality(features_off) > 0)`. No row = no override. It is global (no
   RLS) because it is EximFlow's setting, not the workspace's; tenant sessions read only their own
   row, by `app.tenant_id` (`AIFeatureSettingRepository.platform_off()`), and only `/ops/v1`
   writes it. The app role has SELECT, INSERT, UPDATE and DELETE (clearing deletes the row). The
   workspace's own `ai_feature_settings` rows are never touched.
2. **Order of reasons in `decide()`** (first that applies wins):
   deployment off (`ai_off_for_deployment`) → feature off for the deployment →
   **`platform_override`** → workspace off → feature off for the workspace → shadow (deployment,
   workspace) → `credits_exhausted` / `credits_cap_reached` (#709) → `allowance_exhausted` → on.
   The deployment still wins: an override cannot say more than "off". `master_decision` returns
   `platform_override` when all AI is overridden, and the workspace-wide mode reads `off`.
3. **Shadow.** The override stops shadow too: platform says off means off. A feature in shadow
   for the deployment or the workspace is `off` with reason `platform_override` while overridden.
4. **Effect.** AI-only endpoints answer 409 `ai_feature_disabled` with
   `details.reason = "platform_override"` and the message "{name} is turned off for this workspace
   by EximFlow. {manual} Contact us to turn it back on."; `GET /ai/features` shows the reason
   ("Off: turned off by EximFlow"). Workers and the model router's backstop see the same decision
   (`AIFeatureGate`, `AIRunService.feature_decision`). The override is read once per decision
   (once per `AIFeatureService` instance, like the allowance and credit pauses).
5. **API.** `GET/PUT /ops/v1/workspaces/{id}/ai-override` (any operator reads; role `operator`
   writes). `mode` is `none`, `all_off` or `features_off` (with valid `AIFeature` keys; onboarding
   import may be listed); a reason (1–500) is required unless `none`. `none` with no row is a no-op.
   The platform workspace, unknown and deleted workspaces answer 404 `workspace_not_found`. #715's
   workspace detail carries `ai_override`.
6. **Audit.** Every write, in the target workspace's own transaction (as the system): an
   `ops_audit` row (`workspace.ai_override_set` / `workspace.ai_override_cleared`, with before,
   after and reason), a tenant audit row (subject `ai_override`) and the event
   `workspace.ai_override_changed`, so the workspace's audit log shows when EximFlow changed it.
   All commit or roll back together.

## Consequences

- One extra primary-key read per AI decision (cached per request).
- The frontend handles the new reason with the existing `ai_feature_disabled` code (FE #267 adds
  the operator console section).
- Usage limits (#717) and suspension (#715) are separate controls; a suspended workspace is
  locked out before any AI decision.
