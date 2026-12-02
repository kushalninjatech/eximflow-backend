# Sanctions review of a flagged workspace

Sign-up screening (ADR 0120) refuses new workspaces in restricted jurisdictions and **flags** the
ones that need a person: `tenants.screening_status = 'review'`. A flagged workspace keeps working
until someone decides; nothing is deleted or suspended automatically.

## Find flagged workspaces

Run against the cell's database with the owner role (global tables, no tenant needed):

```sql
SELECT t.id, t.name, t.country, t.screening_jurisdiction, t.screened_at, t.screening_list_version
FROM tenants t WHERE t.screening_status = 'review' ORDER BY t.screened_at;

SELECT created_at, decision, source, action, jurisdiction, country, region, workspace_name,
       external_org_id
FROM signup_screenings WHERE workspace_id = '<tenant id>' ORDER BY created_at;
```

Refused sign-ups (no workspace was created) are the rows with `decision = 'refused'`.

## Decide

1. Read the entry's basis and sources in `app/packs/_global/sanctions.py` (dated list).
2. Check the workspace's registered address and registrations (`GET /workspace`,
   `GET /registrations` as a support user, or the tables), and whether the matched region is the
   sanctioned area (Donetsk/Luhansk/Kherson/Zaporizhzhia oblasts are only partly covered).
3. With compliance/counsel:
   - **Clear**: `UPDATE tenants SET screening_status = 'cleared' WHERE id = …` (keep
     `screening_jurisdiction`) and record the decision (ticket link). Re-screens never flag that
     jurisdiction again; a match on a different one flags the workspace again.
   - **Offboard**: suspend (`UPDATE tenants SET status = 'suspended' …`), tell the owner, then
     follow [tenant-export-delete.md](tenant-export-delete.md) for their data.
4. Never delete the `signup_screenings` rows: they are the evidence (the app role can't).

## When the list changes

Edit `app/packs/_global/sanctions.py` (new entry with basis and primary sources, bump
`LIST_VERSION`), get it reviewed, deploy. The daily beat `eximflow.maintenance.rescreen` (03:29)
flags existing workspaces; run it at once with
`uv run celery -A app.workers.celery_app call eximflow.maintenance.rescreen`.
