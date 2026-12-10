# 0130 · Locations and legal entities: one workspace, several companies across countries

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0003 (global scope, packs), 0006 (RLS), 0009 (request transaction), 0077 (roles),
  0078 (company profile, registrations), 0079 (bank accounts)
- Screens: SET-05 (locations), SET-18 (legal entities, new), SO-02, PO-02

## Context

An Indian manufacturer with a Dubai trading arm, or an EU importer with a UK subsidiary, runs one
back office over several legal entities. Each entity has its own legal name and address, its own
registrations (IEC/GSTIN vs. TRN), bank accounts, base currency, country pack and invoice series
(GST requires consecutive numbers per registration). A sale from one entity to another is a
purchase for the other and must not be counted twice in group figures. Entities also have
branches, plants and warehouses, each with an address, a time zone and (in India) a GSTIN per
state.

Tenancy stays per workspace: RLS, keys and cells are unchanged (ADR 0003). An entity is a
partition *inside* a workspace.

## Decision

### 1. Legal entities

`legal_entities` (tenant table): `code` (short, unique among live entities: `IN`, `DXB`),
legal and trade name, registered address, `country` (its country pack), `base_currency`,
`timezone`, `fiscal_year_start_month`, `is_default`, `party_id` (the party that stands for this
entity when another entity trades with it) and the usual archive/version/audit columns.

- **Every workspace has exactly one default entity** (partial unique index). Migration 0070
  creates it for every existing tenant from the tenant's company profile; provisioning creates it
  for new ones; and the SQL function `default_legal_entity(tenant)` creates it on demand from the
  `tenants` row, so no insert can ever lack one.
- **The default entity mirrors the workspace profile.** `PATCH /workspace` copies legal and trade
  name, address, country, base currency, time zone and fiscal year to the default entity;
  `PATCH /entities/{default}` writes them back to the tenant. Other entities have only their own
  profile. Workspace-level reports keep using the tenant's base currency (= the default entity's).
- Archiving an entity is refused for the default one (409 `entity_default`) and while open work
  belongs to it (409 `has_dependents`, ADR 0074).
- Registrations and company bank accounts belong to an entity (`entity_id`); a registration may
  also belong to a location (`location_id`). Single-instance registration types (an IEC, a TRN)
  are single per entity, not per workspace. The default company bank account is per entity and
  currency.

### 2. Every transactional record belongs to an entity

`entity_id` (NOT NULL, FK) is added to the transactional headers: requirements, quotations, sales
orders, purchase orders, shipments, invoices, invoice notes, payments received, inward
remittances, letters of credit, customs jobs, customs declarations, bank submissions, incentive
claims, order advances, outgoing payments, samples, buyer purchase orders, LC terms sheets,
goods receipts, lots and supplier bills; and to registrations, company bank accounts and
locations. A goods receipt or supplier bill follows its purchase order, a lot its receipt (opening
stock: its location); lot allocations and stock movements follow their lot. Lines and other children belong to
their header. (Buyer POs and LC terms sheets belong to a sales order; they carry the column so a
member limited to some entities can't open another entity's by id.)

A `BEFORE INSERT` trigger (`set_entity_id(parent_table, fk_column, …)`) fills a missing
`entity_id`, in this order:

1. the value the caller gave (validated by the service where the API accepts it);
2. the entity of the parent named by the row (a quotation's requirement or previous revision, a
   sales order's quotation, a shipment's sales order or LC, an invoice's shipment or order, a
   payment's bank account, a declaration's shipment…): **a record follows its parent**;
3. the caller's chosen entity (`app.entity_id`, set like `app.tenant_id` with `SET LOCAL`);
4. the workspace's default entity.

So every module keeps inserting as before and gets the right entity; existing rows are backfilled
to the default entity. The entity of a record never changes after insert (a record in the wrong
entity is cancelled and re-created).

Why a trigger and not service code: 15 modules insert these rows (services, imports, seeds,
coordinators, timers). One database rule can't be forgotten by any of them, and the parent rule
must hold for rows created by automations as much as by people.

### 3. Choosing the entity, and members limited to entities

- `X-Entity-Id` request header (the frontend's entity switcher) sets the caller's chosen entity:
  new records without a parent land there, and numbering uses its series. It does not filter
  reads; lists that need a per-entity view filter by `entity_id`.
- `membership_entities` (membership, entity): a member with rows there may only work in those
  entities (no rows = every entity). Owners can't be limited. `PUT /workspace/members/{id}/entities`
  (`members:manage`) sets the list; the first one is the member's home entity (their default when
  they send no header). A header naming another entity is 403 `entity_forbidden`.
- **Enforcement is in the ORM, not in each module.** `tenant_session` puts the member's entities in
  `session.info`; a `do_orm_execute` listener adds `entity_id IN (…)` to every ORM SELECT on an
  entity-scoped model (`with_loader_criteria`, including joins, subqueries and `session.get`), and
  an `after_flush` listener refuses (403 `entity_forbidden`) any inserted row whose entity is
  outside the list. RLS is unchanged: this is an authorisation filter inside the tenant, applied
  only to restricted members. Code that must see across entities (the credit exposure of a
  customer is group-wide, ADR 0132) opts out with `execution_options(entity_scope=False)` and
  returns aggregates only. Raw SQL (`text()`) is not filtered; no entity-scoped read uses it.
- Managing entities (create, edit, archive, members' entities) needs `settings:manage` and an
  unrestricted member; merging parties (ADR 0131) needs an unrestricted member.

### 4. Numbering per entity

`numbering_series.entity_id` (NULL = the workspace series). `NumberingService.next(key,
entity_id=)` uses the entity's own series for that key when it has one, else the workspace
series. An entity's series are set with `GET /entities/{id}/numbering-series` and
`PUT /entities/{id}/numbering-series/{key}` (same template rules, `If-Match`). Sales orders,
purchase orders (also those raised from an order), proformas, quotations, enquiries, invoices and
shipments pass the entity of the record they number; other series use the caller's chosen entity.

### 5. Inter-company trades

A sales order whose customer is another entity's party is inter-company.
`POST /orders/sales-orders/{id}/intercompany-purchase-order` creates the mirror purchase order in
the buying entity (supplier = the selling entity's party; same products, quantities, unit prices,
currency, Incoterm) and records the pair in `intercompany_links` (one link per order and per
purchase order). Credit checks skip inter-company orders (ADR 0132).

**No double counting:** `GET /entities/group-summary` reports per entity its open sales orders,
open purchase orders and receivables (each split into external and inter-company) in the entity's
base currency, and a consolidated line in the workspace base currency that **adds only the
external parts**; every conversion uses the newest recorded rate within 30 days and reports what
couldn't be converted (as the pipeline does, ADR 0089). Reports (B3A) use the same rule:
`IntercompanyRepository.entity_party_ids()` names the counterparties to leave out.

### 6. Locations

`locations` (tenant, entity-scoped): `code` (unique among live locations), name, kind (`head_office`,
`branch`, `plant`, `warehouse`, `other`), address (country required), time zone (IANA, defaults
to the entity's), phone/email, notes. `GET/POST /locations`, `GET/PATCH/DELETE
/locations/{location_id}` (`settings:manage` to write, `tenant:read` to read; `If-Match`;
`Idempotency-Key`; archive with 409 `has_dependents` while live registrations or open orders use
it). Its registrations come from `GET /registrations?location_id=`; a registration on a location
is validated by the location's country pack.

Records reference locations: sales orders `ship_from_location_id` and `bill_from_location_id`,
purchase orders `ship_to_location_id`, goods receipts and lots `location_id` (buy-stock's columns,
foreign keys since 0070, `NOT VALID` because rows written before locations existed can't point at
one). A location must be live and belong to the record's entity
(422 `location_invalid`; a trigger backs this up for writers that skip the service).

## Consequences

- Every new transactional table must add `entity_id` with the trigger (one line in its migration)
  or belong to a header that has it.
- A restricted member sees fewer rows everywhere through the same ORM filter; a module that reads
  entity-scoped tables with `text()` must filter by hand.
- Group figures are in the workspace base currency; per-entity figures in the entity's.
- Generated documents print the legal entity of their record: the company profile for the
  default entity, the entity's own name and address for the others, that entity's printable
  registrations and its default bank account of the document's currency, and they are numbered in
  its series. Printing a bill-from location's address and registrations (a GSTIN per state) is
  the documents team's next step (`ship_from_location_id`/`bill_from_location_id` are in place).
- **Purser (#613).** `human_ctx` carries the member's `entity_id` and `entity_scope`, and the
  toolbox opens every tool session and module-source call with the acting member's entities, so a
  hand-built tool context can't widen access. Purser's reads of tables without an entity
  (documents, message threads, discrepancies) keep a row only when every record it links to is in
  scope; an unlinked row (or one linked only to a party) stays visible. Pending approvals have no
  entity, so that metric is not available to a restricted member (as on the owner dashboard, #101),
  while parties, rule packs, memory items and freight quotes stay workspace-wide.
- **Linked records (#618).** The ADR 0130 listener applies #613's rule to documents, message
  threads (and their messages, read through their thread) and freight quotes: a restricted member
  sees a row only when every shipment or order it links to is in scope, and another entity's row is
  404. Unlinked rows (or rows linked only to a party) stay visible to every member. Freight quotes
  linked to another entity's shipment are no longer workspace-wide (amends the #613 bullet's last
  clause).
- **Approvals (#631).** `approvals.entity_id` (nullable, no trigger) is set when an approval is
  proposed: the proposer's entity, else its desk case's, else the entity of the record it is about
  (a document, discrepancy or conversation through its shipment or order); NULL means it belongs to
  no entity and every member sees it (migration 0611 backfills in the same order), and a restricted
  member gets 404 on another entity's. Purser's drafted quotation belongs to the drafter's chosen
  entity (a restricted member's home), else the workspace default.
