-- =====================================================================
-- EximFlow — PostgreSQL schema v0 (reference; convert to SQLAlchemy + Alembic per BUILD_PROMPT §4)
-- Merchant trading / sourcing company: customer requirement -> supplier
-- -> container booking -> docs -> customs -> shipment -> payment.
--
-- Design principles
--  1. SHIPMENT is the backbone ("deal file"). Everything hangs off it.
--  2. MASTER DATA lives once (parties, products, order lines, containers).
--     Our own docs (PI, CI, PL, CoO data) are GENERATED from it, so they
--     cannot disagree with each other.
--  3. THIRD-PARTY docs (BL draft, certificates, LC, booking confirmation)
--     are EXTRACTED into document_fields keyed by a canonical field
--     registry -> deterministic cross-checking across all docs + the LC.
--  4. REQUIRED DOCS are computed by a rules table (destination x HS x
--     product flags x packing x payment terms), not by an LLM.
--  5. Every agent action is logged; every outbound message/doc needs an
--     approval row before it is sent/finalised.
--  6. Multi-tenant from day 1 (tenant_id everywhere).
--
-- Standards this aligns to (field names/semantics):
--  - DCSA Booking 2.0 / Bill of Lading 3.0 (booking, SI, transport doc,
--    equipment, cut-offs) and DCSA Track & Trace event codes
--  - UCP 600 / ISBP 821 + SWIFT MT700 field tags for LCs
--  - IMDG Code ch. 5.4 for the Dangerous Goods Declaration
--  - IPPC ISPM-12 (phytosanitary) / ISPM-15 (wood packaging)
--  - UN/LOCODE for ports, ISO 3166 countries, ISO 4217 currencies,
--    ISO 6346 container numbers, Incoterms 2020
--  - India: ICEGATE shipping bill / LEO, e-BRC, IGST refund, RoDTEP
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS pg_trgm;    -- fuzzy matching on names/descriptions

-- ---------------------------------------------------------------------
-- 0. ENUMS
-- ---------------------------------------------------------------------
CREATE TYPE party_role AS ENUM (
  'customer','supplier','shipping_line','freight_forwarder','cha',
  'certifying_body','inspection_agency','bank','insurer','notify_party',
  'consignee','trucker','ectn_agent','other'
);
CREATE TYPE incoterm AS ENUM ('EXW','FCA','FAS','FOB','CFR','CIF','CPT','CIP','DAP','DPU','DDP');
CREATE TYPE payment_method AS ENUM ('advance','lc_sight','lc_usance','cad','dp','da','open_account','mixed');
CREATE TYPE transport_mode AS ENUM ('sea','air','road','rail','multimodal');
CREATE TYPE shipment_status AS ENUM (
  'planning','awaiting_cargo','booking_requested','booked','stuffing',
  'customs_filed','leo_granted','gated_in','loaded','sailed','transhipment',
  'arrived','discharged','delivered','closed','cancelled'
);
CREATE TYPE doc_status AS ENUM (
  'not_started','requested','draft','in_review','discrepancy','approved',
  'issued','submitted','accepted','rejected','not_required'
);
CREATE TYPE doc_source AS ENUM ('generated','received','extracted','manual');
CREATE TYPE task_status AS ENUM ('open','in_progress','waiting_external','blocked','done','cancelled');
CREATE TYPE actor_type AS ENUM ('human','agent','system');
CREATE TYPE channel AS ENUM ('email','whatsapp','portal','api','phone_note','internal');
CREATE TYPE msg_direction AS ENUM ('inbound','outbound');
CREATE TYPE approval_status AS ENUM ('pending','approved','rejected','edited_and_approved','expired');
CREATE TYPE check_severity AS ENUM ('info','warning','blocking');
CREATE TYPE compare_op AS ENUM (
  'exact','normalized_text','fuzzy_text','numeric_tolerance','date_before',
  'date_after','in_list','lc_term','regex','not_empty','custom'
);

-- ---------------------------------------------------------------------
-- 1. TENANCY, USERS, AUDIT
-- ---------------------------------------------------------------------
CREATE TABLE tenants (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text NOT NULL,
  country_code  char(2) NOT NULL,              -- home country of the trading co.
  base_currency char(3) NOT NULL DEFAULT 'USD',
  iec_code      text,                          -- India Importer-Exporter Code
  ad_code       text,                          -- India Authorised Dealer bank code
  gstin         text,
  settings      jsonb NOT NULL DEFAULT '{}',
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id  uuid NOT NULL REFERENCES tenants(id),
  name       text NOT NULL,
  email      text NOT NULL,
  phone      text,
  team       text CHECK (team IN ('procurement','logistics','documentation','accounts','sales','admin')),
  is_active  boolean NOT NULL DEFAULT true,
  UNIQUE (tenant_id, email)
);

-- ---------------------------------------------------------------------
-- 2. REFERENCE DATA (global, not tenant-scoped)
-- ---------------------------------------------------------------------
CREATE TABLE countries (
  code          char(2) PRIMARY KEY,           -- ISO 3166-1 alpha-2
  name          text NOT NULL,
  region        text,
  is_sanctioned boolean NOT NULL DEFAULT false
);

CREATE TABLE ports (
  unlocode      char(5) PRIMARY KEY,           -- e.g. INMUN (Mundra), INNSA (Nhava Sheva)
  name          text NOT NULL,
  country_code  char(2) NOT NULL REFERENCES countries(code),
  customs_code  text,                          -- e.g. ICEGATE port code INMUN1
  is_seaport    boolean NOT NULL DEFAULT true
);

CREATE TABLE currencies (code char(3) PRIMARY KEY, name text NOT NULL);

-- HS codes: store at the national level you file at (India ITC-HS = 8 digits)
-- with the 6-digit international root for cross-country rules.
CREATE TABLE hs_codes (
  code          text NOT NULL,                 -- '84137010'
  scheme        text NOT NULL DEFAULT 'ITC-HS', -- 'HS6','ITC-HS','HTS-US','CN-EU'...
  hs6           char(6) GENERATED ALWAYS AS (left(code, 6)) STORED,
  chapter       char(2) GENERATED ALWAYS AS (left(code, 2)) STORED,
  description   text NOT NULL,
  uqc           text,                          -- unit quantity code (KGS, NOS, MTR...)
  valid_from    date,
  valid_to      date,
  flags         jsonb NOT NULL DEFAULT '{}',   -- {"restricted":true,"needs_phyto":true,...}
  PRIMARY KEY (scheme, code)
);
CREATE INDEX hs_codes_hs6_idx ON hs_codes (hs6);
CREATE INDEX hs_codes_desc_trgm ON hs_codes USING gin (description gin_trgm_ops);

-- ---------------------------------------------------------------------
-- 3. PARTIES (customers, suppliers, lines, CHAs, banks ...)
-- ---------------------------------------------------------------------
CREATE TABLE parties (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid NOT NULL REFERENCES tenants(id),
  legal_name     text NOT NULL,
  short_name     text,
  roles          party_role[] NOT NULL,        -- one company can be supplier + customer
  country_code   char(2) REFERENCES countries(code),
  tax_id         text,                         -- VAT/GST/EIN etc.
  scac_code      text,                         -- carriers (MAEU, MSCU, HLCU)
  swift_bic      text,                         -- banks
  website        text,
  notes          text,
  is_active      boolean NOT NULL DEFAULT true,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX parties_name_trgm ON parties USING gin (legal_name gin_trgm_ops);

CREATE TABLE party_addresses (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  party_id     uuid NOT NULL REFERENCES parties(id) ON DELETE CASCADE,
  label        text,                           -- 'registered','factory','warehouse','billing'
  line1        text NOT NULL,
  line2        text,
  city         text,
  state        text,
  postal_code  text,
  country_code char(2) NOT NULL REFERENCES countries(code),
  -- exact block as it must appear on docs (LC / BL often demand verbatim)
  doc_block    text
);

CREATE TABLE contacts (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  party_id    uuid NOT NULL REFERENCES parties(id) ON DELETE CASCADE,
  name        text NOT NULL,
  designation text,
  email       text,
  phone       text,
  whatsapp    text,
  preferred_channel channel DEFAULT 'email',
  is_primary  boolean NOT NULL DEFAULT false
);

-- ---------------------------------------------------------------------
-- 4. PRODUCTS
-- ---------------------------------------------------------------------
CREATE TABLE products (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  sku             text,
  name            text NOT NULL,
  description_doc text NOT NULL,               -- standard description used on docs
  hs_scheme       text NOT NULL DEFAULT 'ITC-HS',
  hs_code         text,
  hs_confidence   numeric(3,2),                -- if suggested by agent
  hs_confirmed_by uuid REFERENCES users(id),
  uom             text NOT NULL DEFAULT 'KGS',
  -- regulatory flags that drive document requirements
  is_dangerous_goods boolean NOT NULL DEFAULT false,
  is_plant_origin    boolean NOT NULL DEFAULT false,  -- -> phytosanitary
  is_animal_origin   boolean NOT NULL DEFAULT false,  -- -> health / vet certificate
  is_food            boolean NOT NULL DEFAULT false,  -- -> health certificate
  is_metal_scrap     boolean NOT NULL DEFAULT false,  -- -> non-radiation certificate
  needs_fumigation   boolean NOT NULL DEFAULT false,
  extra_flags        jsonb NOT NULL DEFAULT '{}',
  FOREIGN KEY (hs_scheme, hs_code) REFERENCES hs_codes(scheme, code)
);

-- IMDG data for a DG product (one product can have one DG entry)
CREATE TABLE product_dg_info (
  product_id          uuid PRIMARY KEY REFERENCES products(id) ON DELETE CASCADE,
  un_number           char(4) NOT NULL,        -- '1263' (printed as UN 1263)
  proper_shipping_name text NOT NULL,
  technical_name      text,                    -- when SP 274 applies
  imo_class           text NOT NULL,           -- '3', '6.1', '8' ...
  subsidiary_classes  text[],
  packing_group       text CHECK (packing_group IN ('I','II','III')),
  flash_point_c       numeric(6,2),
  marine_pollutant    boolean NOT NULL DEFAULT false,
  ems_code            text,                    -- 'F-E, S-D'
  limited_quantity    boolean NOT NULL DEFAULT false,
  excepted_quantity   boolean NOT NULL DEFAULT false,
  emergency_contact   text,
  sds_document_id     uuid                     -- link to MSDS/SDS file (documents.id)
);

-- Which suppliers can supply which product, at what terms
CREATE TABLE supplier_products (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  supplier_id    uuid NOT NULL REFERENCES parties(id),
  product_id     uuid NOT NULL REFERENCES products(id),
  supplier_sku   text,
  last_price     numeric(14,4),
  currency       char(3) REFERENCES currencies(code),
  lead_time_days int,
  moq            numeric(14,3),
  origin_country char(2) REFERENCES countries(code),
  load_port      char(5) REFERENCES ports(unlocode),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (supplier_id, product_id)
);

-- ---------------------------------------------------------------------
-- 5. COMMERCIAL: customer requirement -> quotation -> sales order
--               supplier RFQ -> purchase order
-- ---------------------------------------------------------------------
CREATE TABLE customer_requirements (          -- "customer tells us what they want"
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id        uuid NOT NULL REFERENCES tenants(id),
  customer_id      uuid NOT NULL REFERENCES parties(id),
  source_message_id uuid,                      -- messages.id it was parsed from
  required_by      date,
  budget_amount    numeric(16,2),              -- optional
  budget_currency  char(3) REFERENCES currencies(code),
  destination_port char(5) REFERENCES ports(unlocode),
  incoterm         incoterm,
  status           text NOT NULL DEFAULT 'new'
                   CHECK (status IN ('new','sourcing','quoted','won','lost','cancelled')),
  raw_text         text,
  created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE customer_requirement_lines (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  requirement_id  uuid NOT NULL REFERENCES customer_requirements(id) ON DELETE CASCADE,
  product_id      uuid REFERENCES products(id),  -- null until matched
  description     text NOT NULL,
  quantity        numeric(14,3) NOT NULL,
  uom             text NOT NULL,
  specs           jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE supplier_rfqs (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  requirement_id  uuid REFERENCES customer_requirements(id),
  supplier_id     uuid NOT NULL REFERENCES parties(id),
  sent_at         timestamptz,
  response_due    timestamptz,
  status          text NOT NULL DEFAULT 'draft'
                  CHECK (status IN ('draft','sent','quoted','declined','expired','selected')),
  quote           jsonb,                       -- normalized supplier quote (price, lead time, terms)
  quote_document_id uuid
);

CREATE TABLE sales_orders (                   -- customer PO / confirmed PI
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id        uuid NOT NULL REFERENCES tenants(id),
  requirement_id   uuid REFERENCES customer_requirements(id),
  customer_id      uuid NOT NULL REFERENCES parties(id),
  customer_po_no   text,
  customer_po_date date,
  pi_no            text,                       -- our proforma invoice number
  pi_date          date,
  currency         char(3) NOT NULL REFERENCES currencies(code),
  incoterm         incoterm NOT NULL,
  incoterm_place   text,                       -- 'CIF Lagos'
  payment_method   payment_method NOT NULL,
  payment_terms_text text,                     -- '30% advance, 70% against BL copy'
  latest_ship_date date,
  partial_shipment_allowed boolean,
  transhipment_allowed     boolean,
  status           text NOT NULL DEFAULT 'confirmed'
                   CHECK (status IN ('draft','confirmed','partially_shipped','shipped','closed','cancelled')),
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, pi_no)
);

CREATE TABLE sales_order_lines (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  sales_order_id  uuid NOT NULL REFERENCES sales_orders(id) ON DELETE CASCADE,
  line_no         int NOT NULL,
  product_id      uuid NOT NULL REFERENCES products(id),
  description_doc text NOT NULL,               -- exact wording for docs (must match LC 45A)
  quantity        numeric(14,3) NOT NULL,
  uom             text NOT NULL,
  unit_price      numeric(14,4) NOT NULL,
  amount          numeric(16,2) GENERATED ALWAYS AS (round(quantity * unit_price, 2)) STORED,
  qty_tolerance_pct numeric(5,2) DEFAULT 0,
  UNIQUE (sales_order_id, line_no)
);

CREATE TABLE purchase_orders (                -- to supplier
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  supplier_id     uuid NOT NULL REFERENCES parties(id),
  po_no           text NOT NULL,
  po_date         date NOT NULL,
  currency        char(3) NOT NULL REFERENCES currencies(code),
  incoterm        incoterm,
  incoterm_place  text,
  payment_terms_text text,
  cargo_ready_date_promised date,
  cargo_ready_date_current  date,              -- updated by follow-up agent
  status          text NOT NULL DEFAULT 'issued'
                  CHECK (status IN ('draft','issued','acknowledged','in_production','ready','dispatched','closed','cancelled')),
  UNIQUE (tenant_id, po_no)
);

CREATE TABLE purchase_order_lines (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  purchase_order_id    uuid NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
  sales_order_line_id  uuid REFERENCES sales_order_lines(id),  -- back-to-back link
  product_id           uuid NOT NULL REFERENCES products(id),
  quantity             numeric(14,3) NOT NULL,
  uom                  text NOT NULL,
  unit_price           numeric(14,4) NOT NULL
);

-- ---------------------------------------------------------------------
-- 6. SHIPMENT (the deal file)
-- ---------------------------------------------------------------------
CREATE TABLE shipments (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id          uuid NOT NULL REFERENCES tenants(id),
  ref                text NOT NULL,            -- internal job no, e.g. EXP-2026-0142
  sales_order_id     uuid REFERENCES sales_orders(id),
  customer_id        uuid NOT NULL REFERENCES parties(id),
  shipper_id         uuid NOT NULL REFERENCES parties(id),  -- us, or supplier if drop-shipped
  consignee_id       uuid REFERENCES parties(id),           -- may be "TO ORDER" under LC
  consignee_text     text,                     -- exact consignee block (e.g. 'TO THE ORDER OF XYZ BANK')
  notify_party_id    uuid REFERENCES parties(id),
  notify_party_text  text,
  mode               transport_mode NOT NULL DEFAULT 'sea',
  origin_country     char(2) REFERENCES countries(code),
  destination_country char(2) NOT NULL REFERENCES countries(code),
  place_of_receipt   text,
  pol                char(5) REFERENCES ports(unlocode),   -- port of loading
  pod                char(5) REFERENCES ports(unlocode),   -- port of discharge
  place_of_delivery  text,
  incoterm           incoterm NOT NULL,
  payment_method     payment_method NOT NULL,
  lc_id              uuid,                     -- FK added after LC table
  packing_material   text CHECK (packing_material IN ('wood_ispm15','non_wood','mixed','bulk','unknown')),
  is_fcl             boolean NOT NULL DEFAULT true,
  status             shipment_status NOT NULL DEFAULT 'planning',
  owner_user_id      uuid REFERENCES users(id),
  risk_score         numeric(4,2),             -- computed: cut-off proximity, open docs, discrepancies
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, ref)
);
CREATE INDEX shipments_status_idx ON shipments (tenant_id, status);

-- Which order lines (and how much) go in this shipment (supports partials)
CREATE TABLE shipment_lines (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id         uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  sales_order_line_id uuid NOT NULL REFERENCES sales_order_lines(id),
  purchase_order_line_id uuid REFERENCES purchase_order_lines(id),
  quantity            numeric(14,3) NOT NULL,
  packages_count      int,
  package_type        text,                    -- 'BAGS','DRUMS','PALLETS','CARTONS'
  net_weight_kg       numeric(14,3),
  gross_weight_kg     numeric(14,3),
  volume_cbm          numeric(12,3),
  marks_and_numbers   text,
  origin_country      char(2) REFERENCES countries(code)  -- per line, drives CoO
);

-- ---------------------------------------------------------------------
-- 7. CARRIER BOOKING, VESSEL, CUT-OFFS, CONTAINERS  (DCSA-aligned)
-- ---------------------------------------------------------------------
CREATE TABLE bookings (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id            uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  carrier_id             uuid NOT NULL REFERENCES parties(id),  -- Maersk / MSC / Hapag ...
  forwarder_id           uuid REFERENCES parties(id),
  carrier_booking_request_ref text,
  carrier_booking_ref    text,                 -- booking number
  service_contract_ref   text,
  status                 text NOT NULL DEFAULT 'requested'
                         CHECK (status IN ('requested','received','confirmed','pending_amendment','rejected','cancelled','completed')),
  vessel_name            text,
  vessel_imo             text,
  voyage_no              text,
  service_code           text,
  etd                    timestamptz,
  eta                    timestamptz,
  -- cut-offs (DCSA cut-off types: SI / VGM / FCO (FCL gate) / DCO (DG) ...)
  si_cutoff              timestamptz,
  vgm_cutoff             timestamptz,
  cy_cutoff              timestamptz,          -- gate-in / FCL delivery cut-off
  dg_cutoff              timestamptz,
  customs_cutoff         timestamptz,
  empty_pickup_depot     text,
  empty_pickup_date      date,
  free_days_origin       int,
  free_days_destination  int,                  -- detention/demurrage free time
  freight_amount         numeric(14,2),
  freight_currency       char(3) REFERENCES currencies(code),
  confirmation_document_id uuid,
  is_current             boolean NOT NULL DEFAULT true,  -- re-bookings/rollovers keep history
  created_at             timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX bookings_cutoffs_idx ON bookings (si_cutoff, vgm_cutoff, cy_cutoff) WHERE is_current;

-- Freight quotes collected from lines/forwarders before booking
CREATE TABLE freight_quotes (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id    uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  provider_id    uuid NOT NULL REFERENCES parties(id),
  container_type text,                          -- ISO 6346 size-type: 22G1 (20GP), 45G1 (40HC)
  containers_qty int,
  ocean_freight  numeric(14,2),
  surcharges     jsonb NOT NULL DEFAULT '{}',   -- {"BAF":..., "THC_origin":..., "DOC":...}
  total          numeric(14,2),
  currency       char(3) REFERENCES currencies(code),
  transit_days   int,
  free_days_destination int,
  valid_until    date,
  source_message_id uuid,
  is_selected    boolean NOT NULL DEFAULT false
);

CREATE TABLE containers (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id      uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  booking_id       uuid REFERENCES bookings(id),
  container_no     text CHECK (container_no ~ '^[A-Z]{4}[0-9]{7}$'), -- ISO 6346 (check digit validated in app)
  iso_type         text,                        -- 22G1, 45G1, 22R1 (reefer) ...
  carrier_seal_no  text,
  shipper_seal_no  text,
  customs_seal_no  text,
  tare_kg          numeric(10,2),
  cargo_gross_kg   numeric(12,3),
  vgm_kg           numeric(12,3),               -- SOLAS verified gross mass
  vgm_method       text CHECK (vgm_method IN ('method_1','method_2')),
  vgm_submitted_at timestamptz,
  stuffing_date    date,
  stuffing_location text,
  is_reefer        boolean NOT NULL DEFAULT false,
  reefer_temp_c    numeric(5,2)
);

-- What went into each container (needed for PL, BL, VGM, DGD)
CREATE TABLE container_contents (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  container_id      uuid NOT NULL REFERENCES containers(id) ON DELETE CASCADE,
  shipment_line_id  uuid NOT NULL REFERENCES shipment_lines(id),
  packages_count    int NOT NULL,
  net_weight_kg     numeric(14,3),
  gross_weight_kg   numeric(14,3) NOT NULL,
  volume_cbm        numeric(12,3)
);

-- ---------------------------------------------------------------------
-- 8. LETTER OF CREDIT (UCP 600 / ISBP 821, MT700 tags in comments)
-- ---------------------------------------------------------------------
CREATE TABLE letters_of_credit (
  id                       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id                uuid NOT NULL REFERENCES tenants(id),
  sales_order_id           uuid REFERENCES sales_orders(id),
  lc_number                text NOT NULL,     -- 20
  form                     text,              -- 40A IRREVOCABLE / TRANSFERABLE
  issue_date               date,              -- 31C
  expiry_date              date NOT NULL,     -- 31D
  expiry_place             text,              -- 31D
  applicant_text           text,              -- 50 (verbatim)
  beneficiary_text         text,              -- 59 (verbatim)
  currency                 char(3) NOT NULL REFERENCES currencies(code), -- 32B
  amount                   numeric(16,2) NOT NULL,                       -- 32B
  tolerance_plus_pct       numeric(5,2) DEFAULT 0,                       -- 39A
  tolerance_minus_pct      numeric(5,2) DEFAULT 0,                       -- 39A
  available_with_by        text,              -- 41a
  draft_terms              text,              -- 42C (sight / 90 days from BL date)
  drawee                   text,              -- 42a
  partial_shipments        text,              -- 43P ALLOWED / NOT ALLOWED / CONDITIONAL
  transhipment             text,              -- 43T
  place_of_receipt         text,              -- 44A
  port_of_loading          text,              -- 44E
  port_of_discharge        text,              -- 44F
  final_destination        text,              -- 44B
  latest_shipment_date     date,              -- 44C
  shipment_period          text,              -- 44D
  goods_description        text,              -- 45A (verbatim; invoice must correspond)
  documents_required_text  text,              -- 46A (verbatim)
  additional_conditions_text text,            -- 47A (verbatim)
  charges                  text,              -- 71D
  presentation_days        int DEFAULT 21,    -- 48 (UCP default 21 days after shipment)
  confirmation             text,              -- 49
  issuing_bank_id          uuid REFERENCES parties(id),
  advising_bank_id         uuid REFERENCES parties(id),
  confirming_bank_id       uuid REFERENCES parties(id),
  source_document_id       uuid,
  ucp_version              text DEFAULT 'UCP 600',
  status                   text NOT NULL DEFAULT 'received'
                           CHECK (status IN ('draft_received','received','under_review','amendment_requested','accepted','utilized','expired','closed')),
  UNIQUE (tenant_id, lc_number)
);

-- 46A parsed into one row per required document
CREATE TABLE lc_required_documents (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  lc_id            uuid NOT NULL REFERENCES letters_of_credit(id) ON DELETE CASCADE,
  document_type_code text NOT NULL,           -- FK to document_types.code (below)
  originals        int,
  copies           int,
  issuer_requirement text,                    -- 'issued by chamber of commerce'
  required_wording text[],                     -- clauses that must literally appear
  required_fields  jsonb NOT NULL DEFAULT '{}',-- {"consignee":"TO ORDER OF ...","notify":"APPLICANT","freight":"PREPAID"}
  raw_clause       text NOT NULL
);

-- 47A parsed into machine-checkable conditions
CREATE TABLE lc_conditions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  lc_id         uuid NOT NULL REFERENCES letters_of_credit(id) ON DELETE CASCADE,
  applies_to    text[],                        -- document type codes or {'ALL'}
  condition_kind text NOT NULL,                -- 'must_show_field','must_not_show','max_age_days','language','vessel_age' ...
  params        jsonb NOT NULL DEFAULT '{}',
  raw_clause    text NOT NULL,
  is_risky      boolean NOT NULL DEFAULT false -- flagged as hard/impossible to comply -> request amendment
);

CREATE TABLE lc_amendments (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  lc_id         uuid NOT NULL REFERENCES letters_of_credit(id) ON DELETE CASCADE,
  amendment_no  int NOT NULL,
  received_on   date,
  changes       jsonb NOT NULL,                -- field_tag -> {old, new}
  accepted      boolean,
  source_document_id uuid,
  UNIQUE (lc_id, amendment_no)
);

ALTER TABLE shipments ADD CONSTRAINT shipments_lc_fk
  FOREIGN KEY (lc_id) REFERENCES letters_of_credit(id);

-- ---------------------------------------------------------------------
-- 9. DOCUMENTS
-- ---------------------------------------------------------------------
-- Catalogue of document kinds
CREATE TABLE document_types (
  code            text PRIMARY KEY,            -- 'CI','PL','BL','COO','PHYTO','DGD','ECTN' ...
  name            text NOT NULL,
  category        text NOT NULL CHECK (category IN
                    ('commercial','transport','origin','regulatory','customs','financial','insurance','inspection','internal')),
  default_issuer_role party_role,              -- who issues it (null = us)
  we_generate     boolean NOT NULL DEFAULT false,
  template_ref    text,                        -- template id for generated docs
  field_schema    jsonb NOT NULL DEFAULT '{}', -- expected canonical fields for extraction
  description     text
);

-- One row per document instance per shipment (versioned)
CREATE TABLE documents (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  shipment_id     uuid REFERENCES shipments(id) ON DELETE CASCADE,
  lc_id           uuid REFERENCES letters_of_credit(id),
  document_type_code text NOT NULL REFERENCES document_types(code),
  doc_number      text,
  doc_date        date,
  version         int NOT NULL DEFAULT 1,
  is_current      boolean NOT NULL DEFAULT true,
  status          doc_status NOT NULL DEFAULT 'draft',
  source          doc_source NOT NULL,
  issuer_party_id uuid REFERENCES parties(id),
  storage_uri     text,                        -- s3://... (PDF/image)
  sha256          text,
  mime_type       text,
  page_count      int,
  ocr_text        text,
  extraction_model text,                       -- model + prompt version used
  extracted_at    timestamptz,
  source_message_id uuid,
  created_by_type actor_type NOT NULL DEFAULT 'system',
  created_by      text,
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX documents_shipment_idx ON documents (shipment_id, document_type_code) WHERE is_current;

-- ---------------------------------------------------------------------
-- 10. CANONICAL FIELDS + EXTRACTED VALUES  (powers cross-checking)
-- ---------------------------------------------------------------------
-- Registry: the same business fact has ONE key across all doc types.
CREATE TABLE canonical_fields (
  key           text PRIMARY KEY,              -- 'consignee.name','goods.gross_weight_kg','container.numbers'
  label         text NOT NULL,
  data_type     text NOT NULL CHECK (data_type IN ('text','number','date','money','list','address','code','boolean')),
  normalizer    text,                          -- 'upper_strip_punct','unit_to_kg','iso_date','port_to_unlocode'
  master_source text                           -- where truth lives: 'shipments.consignee_text', 'sum(container_contents.gross_weight_kg)'
);

CREATE TABLE document_fields (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id    uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  field_key      text NOT NULL REFERENCES canonical_fields(key),
  value_raw      text,                         -- as printed
  value_norm     text,                         -- normalized for comparison
  value_num      numeric,
  value_date     date,
  value_json     jsonb,                        -- lists (container numbers), addresses
  confidence     numeric(3,2),
  page           int,
  bbox           jsonb,                        -- for UI highlighting
  verified_by    uuid REFERENCES users(id),
  UNIQUE (document_id, field_key)
);
CREATE INDEX document_fields_key_idx ON document_fields (field_key);

-- ---------------------------------------------------------------------
-- 11. REQUIREMENTS ENGINE  (which docs does THIS shipment need?)
-- ---------------------------------------------------------------------
CREATE TABLE doc_requirement_rules (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id          uuid REFERENCES tenants(id),  -- null = global rule
  document_type_code text NOT NULL REFERENCES document_types(code),
  name               text NOT NULL,
  -- conditions (all non-null conditions must match; arrays = any-of)
  destination_countries char(2)[],
  origin_countries      char(2)[],
  hs_prefixes           text[],                -- e.g. {'06','07','08','10','12'}
  product_flags_any     text[],                -- {'is_plant_origin','is_dangerous_goods'}
  packing_materials     text[],                -- {'non_wood'}
  payment_methods       payment_method[],
  incoterms             incoterm[],
  modes                 transport_mode[],
  extra_condition       jsonb,                 -- escape hatch evaluated in app (JSONLogic)
  -- output
  issuer_role        party_role,
  lead_time_days     int,                      -- typical time to obtain
  due_anchor         text NOT NULL CHECK (due_anchor IN
                       ('order_confirmed','cargo_ready','si_cutoff','vgm_cutoff','cy_cutoff',
                        'leo','etd','eta','lc_presentation','before_arrival')),
  due_offset_days    int NOT NULL DEFAULT 0,   -- negative = before anchor
  is_mandatory       boolean NOT NULL DEFAULT true,
  priority           int NOT NULL DEFAULT 100,
  notes              text,
  source_reference   text,                     -- where the rule came from (URL, regulation)
  last_verified_on   date,
  is_active          boolean NOT NULL DEFAULT true
);

-- Doc A cannot be done before doc B (e.g. BL needs SI; ECTN needs BL)
CREATE TABLE document_dependencies (
  document_type_code   text NOT NULL REFERENCES document_types(code),
  depends_on_type_code text NOT NULL REFERENCES document_types(code),
  dependency_kind      text NOT NULL DEFAULT 'needs_data'
                       CHECK (dependency_kind IN ('needs_data','needs_issued','needs_copy_attached')),
  PRIMARY KEY (document_type_code, depends_on_type_code)
);

-- Materialized checklist per shipment (recomputed when shipment facts change)
CREATE TABLE shipment_doc_requirements (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id        uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  document_type_code text NOT NULL REFERENCES document_types(code),
  rule_id            uuid REFERENCES doc_requirement_rules(id),
  required_by_lc     boolean NOT NULL DEFAULT false,
  lc_required_document_id uuid REFERENCES lc_required_documents(id),
  responsible_party_id uuid REFERENCES parties(id),
  owner_user_id      uuid REFERENCES users(id),
  due_at             timestamptz,
  status             doc_status NOT NULL DEFAULT 'not_started',
  current_document_id uuid REFERENCES documents(id),
  waived_reason      text,
  UNIQUE (shipment_id, document_type_code)
);

-- ---------------------------------------------------------------------
-- 12. CROSS-CHECKS / DISCREPANCIES
-- ---------------------------------------------------------------------
CREATE TABLE check_rules (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid REFERENCES tenants(id),  -- null = global
  name           text NOT NULL,
  field_key      text NOT NULL REFERENCES canonical_fields(key),
  doc_types      text[] NOT NULL,              -- docs whose values must agree; '{MASTER}' = master data
  op             compare_op NOT NULL,
  params         jsonb NOT NULL DEFAULT '{}',  -- {"tolerance_pct":0.5} / {"lc_field":"44C"}
  only_when_lc   boolean NOT NULL DEFAULT false,
  severity       check_severity NOT NULL DEFAULT 'blocking',
  reference      text,                         -- 'UCP 600 Art. 14(d)', 'ISBP 821 C3'
  is_active      boolean NOT NULL DEFAULT true
);

CREATE TABLE check_runs (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id  uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  trigger      text NOT NULL,                  -- 'document_received','manual','pre_presentation'
  started_at   timestamptz NOT NULL DEFAULT now(),
  finished_at  timestamptz,
  blocking_count int,
  warning_count  int
);

CREATE TABLE discrepancies (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  check_run_id  uuid NOT NULL REFERENCES check_runs(id) ON DELETE CASCADE,
  shipment_id   uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  check_rule_id uuid REFERENCES check_rules(id),
  lc_condition_id uuid REFERENCES lc_conditions(id),
  field_key     text REFERENCES canonical_fields(key),
  severity      check_severity NOT NULL,
  values_seen   jsonb NOT NULL,                -- [{"doc":"BL","value":"..."},{"doc":"CI","value":"..."}]
  explanation   text NOT NULL,                 -- human-readable, agent-written
  suggested_fix text,
  status        text NOT NULL DEFAULT 'open'
                CHECK (status IN ('open','fix_requested','fixed','accepted_risk','false_positive')),
  resolved_by   uuid REFERENCES users(id),
  resolved_at   timestamptz
);

-- ---------------------------------------------------------------------
-- 13. INDIA CUSTOMS (shipping bill / LEO) — swap per origin country
-- ---------------------------------------------------------------------
CREATE TABLE export_declarations (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id       uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  country_code      char(2) NOT NULL DEFAULT 'IN',
  cha_id            uuid REFERENCES parties(id),
  declaration_no    text,                      -- Shipping Bill No.
  declaration_date  date,
  customs_port_code text,                      -- INMUN1, INNSA1 ...
  scheme_codes      text[],                    -- drawback / RoDTEP / EPCG / advance authorisation
  fob_value_inr     numeric(16,2),
  fob_value_fc      numeric(16,2),
  exchange_rate     numeric(12,6),
  igst_paid         numeric(16,2),             -- drives IGST refund
  status            text NOT NULL DEFAULT 'draft_from_cha'
                    CHECK (status IN ('checklist_from_cha','checklist_approved','filed','under_assessment',
                                      'examination_ordered','leo_granted','lso_granted','egm_filed','amended','cancelled')),
  leo_date          date,
  egm_no            text,
  egm_date          date,
  checklist_document_id uuid REFERENCES documents(id),
  final_document_id     uuid REFERENCES documents(id)
);

-- ---------------------------------------------------------------------
-- 14. MILESTONES, TASKS, TRACKING
-- ---------------------------------------------------------------------
CREATE TABLE milestones (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id   uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  code          text NOT NULL,                 -- 'CARGO_READY','EMPTY_PICKUP','STUFFED','SI_SUBMITTED','VGM_SUBMITTED',
                                               -- 'GATE_IN','LEO','LOADED','SAILED','ARRIVED','DISCHARGED','DELIVERED',
                                               -- 'DOCS_TO_BANK','PAYMENT_RECEIVED'
  planned_at    timestamptz,
  deadline_at   timestamptz,                   -- hard cut-off if any
  actual_at     timestamptz,
  source        text,                          -- 'carrier_api','email','manual','agent'
  UNIQUE (shipment_id, code)
);

CREATE TABLE tasks (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid NOT NULL REFERENCES tenants(id),
  shipment_id    uuid REFERENCES shipments(id) ON DELETE CASCADE,
  related_type   text,                         -- 'document','booking','discrepancy','lc','payment'
  related_id     uuid,
  title          text NOT NULL,
  detail         text,
  assignee_type  actor_type NOT NULL,
  assignee_user_id uuid REFERENCES users(id),
  assignee_agent text,                         -- 'followup_agent','doc_agent'...
  external_party_id uuid REFERENCES parties(id),  -- who we're waiting on
  status         task_status NOT NULL DEFAULT 'open',
  due_at         timestamptz,
  next_followup_at timestamptz,
  followup_count int NOT NULL DEFAULT 0,
  escalate_after int DEFAULT 2,                -- followups before escalating to a human
  created_at     timestamptz NOT NULL DEFAULT now(),
  closed_at      timestamptz
);
CREATE INDEX tasks_due_idx ON tasks (tenant_id, status, due_at);
CREATE INDEX tasks_followup_idx ON tasks (next_followup_at) WHERE status IN ('open','waiting_external');

-- DCSA Track & Trace style events
CREATE TABLE tracking_events (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id      uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
  container_id     uuid REFERENCES containers(id),
  event_type       text NOT NULL CHECK (event_type IN ('equipment','transport','shipment')),
  event_code       text NOT NULL,              -- equipment: GTIN, GTOT, LOAD, DISC, STUF, STRP
                                               -- transport: DEPA, ARRI ; shipment: CONF, ISSU ...
  classifier       text CHECK (classifier IN ('PLN','EST','ACT')), -- planned / estimated / actual
  event_at         timestamptz NOT NULL,
  location_unlocode char(5),
  location_text    text,
  vessel_name      text,
  voyage_no        text,
  source           text NOT NULL,              -- 'maersk_api','msc_portal_scrape','email'
  raw              jsonb,
  received_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tracking_events_shipment_idx ON tracking_events (shipment_id, event_at DESC);

-- ---------------------------------------------------------------------
-- 15. COMMUNICATIONS + APPROVALS
-- ---------------------------------------------------------------------
CREATE TABLE message_threads (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  channel       channel NOT NULL,
  external_thread_id text,                     -- gmail threadId / whatsapp chat id
  shipment_id   uuid REFERENCES shipments(id),
  party_id      uuid REFERENCES parties(id),
  subject       text
);

CREATE TABLE messages (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  thread_id       uuid REFERENCES message_threads(id),
  channel         channel NOT NULL,
  direction       msg_direction NOT NULL,
  external_id     text,
  from_address    text,
  to_addresses    text[],
  cc_addresses    text[],
  party_id        uuid REFERENCES parties(id),
  contact_id      uuid REFERENCES contacts(id),
  shipment_id     uuid REFERENCES shipments(id),   -- linked by intake agent
  link_confidence numeric(3,2),
  subject         text,
  body_text       text,
  sent_at         timestamptz,
  -- intake agent classification
  intent          text,                         -- 'customer_inquiry','po','supplier_ready_update','booking_confirmation',
                                                -- 'bl_draft','certificate','freight_quote','lc_issued','lc_amendment',
                                                -- 'payment_advice','cha_checklist','tracking_update','other'
  extracted       jsonb,                        -- key facts pulled from message
  processed_at    timestamptz,
  UNIQUE (tenant_id, channel, external_id)
);
CREATE INDEX messages_shipment_idx ON messages (shipment_id, sent_at DESC);

CREATE TABLE message_attachments (
  message_id   uuid NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  document_id  uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  filename     text,
  PRIMARY KEY (message_id, document_id)
);

-- Anything outbound or final goes through here
CREATE TABLE approvals (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid NOT NULL REFERENCES tenants(id),
  shipment_id    uuid REFERENCES shipments(id),
  kind           text NOT NULL CHECK (kind IN
                   ('send_message','finalize_document','approve_bl_draft','submit_si','accept_lc',
                    'request_lc_amendment','approve_cha_checklist','select_freight_quote','send_buyer_update')),
  payload        jsonb NOT NULL,               -- drafted message / doc id / diff
  proposed_by_agent text NOT NULL,
  agent_run_id   uuid,
  rationale      text,
  status         approval_status NOT NULL DEFAULT 'pending',
  decided_by     uuid REFERENCES users(id),
  decided_at     timestamptz,
  edited_payload jsonb,                        -- what the human changed (training signal)
  created_at     timestamptz NOT NULL DEFAULT now(),
  expires_at     timestamptz
);
CREATE INDEX approvals_pending_idx ON approvals (tenant_id, status) WHERE status = 'pending';

-- ---------------------------------------------------------------------
-- 16. AGENT RUNS + AUDIT
-- ---------------------------------------------------------------------
CREATE TABLE agent_runs (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  agent         text NOT NULL,                 -- 'intake','requirements','doc_generator','extractor',
                                               -- 'cross_checker','followup','freight','tracking','receivables'
  shipment_id   uuid REFERENCES shipments(id),
  trigger       text NOT NULL,                 -- 'message:<id>','cron','event:<code>','user'
  input         jsonb,
  output        jsonb,
  model         text,
  prompt_version text,
  tokens_in     int,
  tokens_out    int,
  cost_usd      numeric(10,5),
  status        text NOT NULL DEFAULT 'running' CHECK (status IN ('running','succeeded','failed','needs_human')),
  error         text,
  started_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz
);

CREATE TABLE audit_log (
  id           bigserial PRIMARY KEY,
  tenant_id    uuid NOT NULL REFERENCES tenants(id),
  actor_type   actor_type NOT NULL,
  actor_id     text NOT NULL,
  action       text NOT NULL,                  -- 'update','create','send','approve'...
  entity       text NOT NULL,
  entity_id    uuid,
  diff         jsonb,
  at           timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- 17. RECEIVABLES, REALISATION, INCENTIVES (India-specific bits isolated)
-- ---------------------------------------------------------------------
CREATE TABLE receivables (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  shipment_id     uuid NOT NULL REFERENCES shipments(id),
  invoice_document_id uuid REFERENCES documents(id),
  invoice_no      text NOT NULL,
  currency        char(3) NOT NULL REFERENCES currencies(code),
  amount          numeric(16,2) NOT NULL,
  due_date        date,
  realisation_deadline date,                   -- regulatory deadline for receiving export proceeds
  status          text NOT NULL DEFAULT 'open'
                  CHECK (status IN ('open','docs_presented','accepted','partially_paid','paid','overdue','written_off'))
);

CREATE TABLE payments_received (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  receivable_id   uuid NOT NULL REFERENCES receivables(id),
  received_on     date NOT NULL,
  currency        char(3) NOT NULL REFERENCES currencies(code),
  amount          numeric(16,2) NOT NULL,
  bank_charges    numeric(14,2),
  bank_ref        text,
  firc_fira_no    text,                        -- inward remittance certificate/advice
  exchange_rate   numeric(12,6),
  source_document_id uuid REFERENCES documents(id)
);

CREATE TABLE realisation_certificates (       -- e-BRC
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shipment_id     uuid NOT NULL REFERENCES shipments(id),
  export_declaration_id uuid REFERENCES export_declarations(id),
  certificate_no  text,
  issued_on       date,
  realised_amount numeric(16,2),
  currency        char(3) REFERENCES currencies(code),
  status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','generated','mismatch','closed'))
);

CREATE TABLE incentive_claims (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  shipment_id     uuid NOT NULL REFERENCES shipments(id),
  export_declaration_id uuid REFERENCES export_declarations(id),
  scheme          text NOT NULL,               -- 'RODTEP','DRAWBACK','IGST_REFUND','RoSCTL'...
  expected_amount numeric(16,2),
  claimed_amount  numeric(16,2),
  received_amount numeric(16,2),
  scrip_or_ref_no text,
  claim_deadline  date,
  status          text NOT NULL DEFAULT 'eligible'
                  CHECK (status IN ('eligible','blocked','claimed','sanctioned','received','rejected','expired')),
  blocked_reason  text                         -- e.g. 'shipping bill / GSTR-1 invoice mismatch'
);

-- =====================================================================
-- SEED DATA (starter set — verify every rule before production)
-- =====================================================================
INSERT INTO document_types (code, name, category, default_issuer_role, we_generate, description) VALUES
 ('PI',      'Proforma Invoice',                         'commercial', NULL, true,  'Offer / order confirmation to buyer'),
 ('CI',      'Commercial Invoice',                       'commercial', NULL, true,  'Must correspond to LC 45A goods description'),
 ('PL',      'Packing List',                             'commercial', NULL, true,  'Packages, net/gross weight, per container'),
 ('SI',      'Shipping Instructions',                    'transport',  NULL, true,  'Basis for BL; submit before SI cut-off'),
 ('VGM',     'Verified Gross Mass declaration',          'transport',  NULL, true,  'SOLAS; per container, before VGM cut-off'),
 ('BKG',     'Booking Confirmation',                     'transport',  'shipping_line', false, 'Booking no., vessel/voyage, cut-offs'),
 ('BL_DRAFT','Bill of Lading — draft',                   'transport',  'shipping_line', false, 'Check against SI/CI/PL/LC before approval'),
 ('BL',      'Bill of Lading — final',                   'transport',  'shipping_line', false, 'Original / seaway bill / eBL'),
 ('COO',     'Certificate of Origin (non-preferential)', 'origin',     'certifying_body', false, 'Chamber of commerce / EPC'),
 ('COO_PREF','Certificate of Origin (preferential/FTA)', 'origin',     'certifying_body', false, 'Under a trade agreement'),
 ('HEALTH',  'Health Certificate',                       'regulatory', 'certifying_body', false, 'Food / animal-origin goods'),
 ('PHYTO',   'Phytosanitary Certificate',                'regulatory', 'certifying_body', false, 'IPPC ISPM-12 model; plant-origin goods'),
 ('FUMIG',   'Fumigation Certificate',                   'regulatory', 'inspection_agency', false, 'ISPM-15 / commodity fumigation'),
 ('NWPD',    'Non-Wood Packing Declaration',             'regulatory', NULL, true,  'Declares no wood packaging material used'),
 ('NONRAD',  'Non-Radiation Certificate',                'regulatory', 'inspection_agency', false, 'Typically metal scrap / steel'),
 ('DGD',     'Dangerous Goods Declaration (IMDG)',       'regulatory', NULL, true,  'IMDG 5.4; UN no., PSN, class, PG'),
 ('MSDS',    'Safety Data Sheet',                        'regulatory', 'supplier', false, 'Supports DGD / non-DG declaration'),
 ('ECTN',    'Electronic Cargo Tracking Note / BESC / CTN', 'customs', 'ectn_agent', false, 'Required by many African destinations'),
 ('SB',      'Shipping Bill / Export Declaration',       'customs',    'cha', false, 'India: filed on ICEGATE; LEO on clearance'),
 ('SB_CHK',  'Shipping Bill Checklist (pre-filing)',     'customs',    'cha', false, 'Approve before CHA files'),
 ('INS',     'Insurance Certificate / Policy',           'insurance',  'insurer', false, 'CIF/CIP shipments'),
 ('INSP',    'Pre-shipment Inspection Certificate',      'inspection', 'inspection_agency', false, 'SGS / BV / Intertek, if buyer/country requires'),
 ('LC',      'Letter of Credit (MT700)',                 'financial',  'bank', false, 'Parsed into letters_of_credit'),
 ('LC_AMD',  'LC Amendment (MT707)',                     'financial',  'bank', false, NULL),
 ('DRAFT',   'Bill of Exchange / Draft',                 'financial',  NULL, true,  'If LC requires drafts'),
 ('BC',      'Beneficiary Certificate',                  'financial',  NULL, true,  'Statements demanded by LC 46A'),
 ('FREIGHT_INV','Freight Invoice',                       'transport',  'shipping_line', false, 'Often needed for ECTN'),
 ('FIRC',    'Inward Remittance Certificate / Advice',   'financial',  'bank', false, NULL),
 ('EBRC',    'e-Bank Realisation Certificate',           'financial',  'bank', false, 'India');

INSERT INTO document_dependencies VALUES
 ('CI','PI','needs_data'),
 ('PL','CI','needs_data'),
 ('SI','PL','needs_data'),
 ('SI','BKG','needs_data'),
 ('VGM','PL','needs_data'),
 ('BL_DRAFT','SI','needs_issued'),
 ('BL','BL_DRAFT','needs_issued'),
 ('SB_CHK','CI','needs_data'),
 ('SB_CHK','PL','needs_data'),
 ('SB','SB_CHK','needs_issued'),
 ('COO','CI','needs_copy_attached'),
 ('DGD','MSDS','needs_data'),
 ('ECTN','BL','needs_copy_attached'),
 ('ECTN','CI','needs_copy_attached'),
 ('ECTN','FREIGHT_INV','needs_copy_attached'),
 ('INS','CI','needs_data'),
 ('EBRC','SB','needs_issued');

-- Global baseline rules. Anchors/offsets are starting assumptions — tune with real ops data.
INSERT INTO doc_requirement_rules
 (document_type_code, name, product_flags_any, destination_countries, hs_prefixes, packing_materials,
  payment_methods, incoterms, issuer_role, lead_time_days, due_anchor, due_offset_days, notes, source_reference)
VALUES
 ('PI',  'Always: proforma invoice',             NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0, 'order_confirmed', 0, NULL, NULL),
 ('CI',  'Always: commercial invoice',           NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0, 'si_cutoff', -1, NULL, NULL),
 ('PL',  'Always: packing list',                 NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0, 'si_cutoff', -1, NULL, NULL),
 ('SI',  'Sea: shipping instructions',           NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0, 'si_cutoff', 0, NULL, 'DCSA Booking/BL'),
 ('VGM', 'Sea: VGM per container',               NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0, 'vgm_cutoff', 0, NULL, 'SOLAS VI/2'),
 ('SB',  'India origin: shipping bill + LEO',    NULL, NULL, NULL, NULL, NULL, NULL, 'cha', 2, 'cy_cutoff', 0, 'Apply only when origin = IN', 'ICEGATE'),
 ('BL',  'Sea: bill of lading',                  NULL, NULL, NULL, NULL, NULL, NULL, 'shipping_line', 3, 'etd', 3, NULL, NULL),
 ('COO', 'Default: CoO (non-preferential)',      NULL, NULL, NULL, NULL, NULL, NULL, 'certifying_body', 2, 'etd', 2,
         'Usually buyer/LC-driven; keep as optional default', NULL),
 ('DGD', 'Dangerous goods: DGD',                 '{is_dangerous_goods}', NULL, NULL, NULL, NULL, NULL, NULL, 1, 'si_cutoff', -2,
         'Carriers usually have an earlier DG cut-off', 'IMDG Code ch. 5.4'),
 ('MSDS','Dangerous goods: SDS',                 '{is_dangerous_goods}', NULL, NULL, NULL, NULL, NULL, 'supplier', 3, 'si_cutoff', -5, NULL, NULL),
 ('PHYTO','Plant-origin goods: phytosanitary',   '{is_plant_origin}', NULL, NULL, NULL, NULL, NULL, 'certifying_body', 4, 'etd', 0,
         'Inspection before stuffing in many cases', 'IPPC ISPM-12'),
 ('HEALTH','Food / animal-origin: health cert',  '{is_food,is_animal_origin}', NULL, NULL, NULL, NULL, NULL, 'certifying_body', 5, 'etd', 0, NULL, NULL),
 ('NONRAD','Metal scrap: non-radiation cert',    '{is_metal_scrap}', NULL, NULL, NULL, NULL, NULL, 'inspection_agency', 3, 'si_cutoff', 0, NULL, NULL),
 ('NWPD','Non-wood packing declaration',         NULL, NULL, NULL, '{non_wood}', NULL, NULL, NULL, 0, 'si_cutoff', 0, NULL, 'ISPM-15 context'),
 ('FUMIG','Wood packing: ISPM-15 / fumigation',  NULL, NULL, NULL, '{wood_ispm15,mixed}', NULL, NULL, 'inspection_agency', 2, 'cy_cutoff', -1, NULL, 'IPPC ISPM-15'),
 ('INS', 'CIF/CIP: insurance certificate',       NULL, NULL, NULL, NULL, NULL, '{CIF,CIP}', 'insurer', 1, 'etd', 0, NULL, 'Incoterms 2020'),
 ('DRAFT','LC: draft / bill of exchange',        NULL, NULL, NULL, NULL, '{lc_sight,lc_usance}', NULL, NULL, 0, 'lc_presentation', 0,
         'Only if LC 42C/42a call for drafts', 'UCP 600'),
 ('ECTN','Destination requires ECTN/BESC/CTN',   NULL,
         -- starter list: confirmed examples only; load the full, current list from carrier/agent sources
         '{BF,BI,BJ,CG,TD,CF,GN,TG}', NULL, NULL, NULL, NULL, 'ectn_agent', 3, 'before_arrival', -5,
         'Country list changes — keep last_verified_on current', 'Carrier/agent ECTN country lists');

-- Canonical fields that every doc maps into
INSERT INTO canonical_fields (key, label, data_type, normalizer, master_source) VALUES
 ('shipper.name',          'Shipper name',            'text',   'upper_strip_punct', 'shipments.shipper_id'),
 ('shipper.address',       'Shipper address',         'address','address_norm',      'party_addresses.doc_block'),
 ('consignee.text',        'Consignee',               'text',   'upper_strip_punct', 'shipments.consignee_text'),
 ('notify.text',           'Notify party',            'text',   'upper_strip_punct', 'shipments.notify_party_text'),
 ('invoice.number',        'Invoice number',          'code',   'upper_strip_space', 'documents(CI).doc_number'),
 ('invoice.date',          'Invoice date',            'date',   'iso_date',          'documents(CI).doc_date'),
 ('invoice.amount',        'Invoice amount',          'money',  'money',             'sum(sales_order_lines.amount)'),
 ('invoice.currency',      'Currency',                'code',   'upper',             'sales_orders.currency'),
 ('goods.description',     'Goods description',       'text',   'upper_collapse_ws', 'sales_order_lines.description_doc'),
 ('goods.hs_code',         'HS code',                 'code',   'digits_only',       'products.hs_code'),
 ('goods.quantity',        'Quantity',                'number', 'unit_aware',        'sum(shipment_lines.quantity)'),
 ('goods.packages_count',  'No. of packages',         'number', 'int',               'sum(container_contents.packages_count)'),
 ('goods.net_weight_kg',   'Net weight (kg)',         'number', 'unit_to_kg',        'sum(container_contents.net_weight_kg)'),
 ('goods.gross_weight_kg', 'Gross weight (kg)',       'number', 'unit_to_kg',        'sum(container_contents.gross_weight_kg)'),
 ('goods.volume_cbm',      'Volume (cbm)',            'number', 'unit_to_cbm',       'sum(container_contents.volume_cbm)'),
 ('goods.marks',           'Marks & numbers',         'text',   'upper_collapse_ws', 'shipment_lines.marks_and_numbers'),
 ('goods.origin_country',  'Country of origin',       'code',   'country_to_iso2',   'shipment_lines.origin_country'),
 ('container.numbers',     'Container numbers',       'list',   'iso6346_list',      'containers.container_no'),
 ('container.seals',       'Seal numbers',            'list',   'upper_list',        'containers.carrier_seal_no'),
 ('transport.vessel',      'Vessel',                  'text',   'upper_strip_punct', 'bookings.vessel_name'),
 ('transport.voyage',      'Voyage',                  'code',   'upper_strip_space', 'bookings.voyage_no'),
 ('transport.pol',         'Port of loading',         'code',   'port_to_unlocode',  'shipments.pol'),
 ('transport.pod',         'Port of discharge',       'code',   'port_to_unlocode',  'shipments.pod'),
 ('transport.shipped_on_board_date','On-board date',  'date',   'iso_date',          'milestones(LOADED).actual_at'),
 ('transport.bl_number',   'BL number',               'code',   'upper_strip_space', 'documents(BL).doc_number'),
 ('transport.freight_terms','Freight prepaid/collect','text',   'upper',             'derived_from_incoterm'),
 ('transport.clean',       'Clean on board',          'boolean',NULL,                NULL),
 ('lc.number',             'LC number referenced',    'code',   'upper_strip_space', 'letters_of_credit.lc_number'),
 ('dg.un_number',          'UN number',               'code',   'digits_only',       'product_dg_info.un_number'),
 ('dg.class',              'IMO class',               'code',   NULL,                'product_dg_info.imo_class'),
 ('dg.packing_group',      'Packing group',           'code',   'upper',             'product_dg_info.packing_group'),
 ('incoterm',              'Incoterm',                'code',   'upper',             'shipments.incoterm');

-- Starter cross-check rules (MASTER = compare against master data)
INSERT INTO check_rules (name, field_key, doc_types, op, params, only_when_lc, severity, reference) VALUES
 ('Consignee consistent',          'consignee.text',        '{MASTER,BL_DRAFT,BL,CI,COO,INS}', 'normalized_text', '{}', false, 'blocking', NULL),
 ('Notify party consistent',       'notify.text',           '{MASTER,BL_DRAFT,BL}',            'normalized_text', '{}', false, 'blocking', NULL),
 ('Gross weight consistent',       'goods.gross_weight_kg', '{MASTER,PL,BL_DRAFT,BL,SB,COO}',  'numeric_tolerance','{"tolerance_pct":0}', false, 'blocking', NULL),
 ('Net weight consistent',         'goods.net_weight_kg',   '{MASTER,PL,CI,SB}',               'numeric_tolerance','{"tolerance_pct":0}', false, 'warning', NULL),
 ('Package count consistent',      'goods.packages_count',  '{MASTER,PL,BL_DRAFT,BL,SB}',      'exact', '{}', false, 'blocking', NULL),
 ('Container numbers consistent',  'container.numbers',     '{MASTER,BL_DRAFT,BL,PL,VGM}',     'exact', '{"as_set":true}', false, 'blocking', NULL),
 ('Seal numbers consistent',       'container.seals',       '{MASTER,BL_DRAFT,BL}',            'exact', '{"as_set":true}', false, 'blocking', NULL),
 ('HS code consistent',            'goods.hs_code',         '{MASTER,CI,SB,COO}',              'exact', '{}', false, 'blocking', NULL),
 ('Ports consistent',              'transport.pod',         '{MASTER,BL_DRAFT,BL,CI,ECTN}',    'exact', '{}', false, 'blocking', NULL),
 ('Invoice amount = SB FOB basis', 'invoice.amount',        '{CI,SB}',                         'numeric_tolerance','{"tolerance_abs":1}', false, 'warning',
                                   'Mismatch can block IGST refund / incentives'),
 ('DG data consistent',            'dg.un_number',          '{MASTER,DGD,BL_DRAFT,MSDS}',      'exact', '{}', false, 'blocking', 'IMDG 5.4'),
 -- LC-only checks
 ('Invoice within LC amount + tolerance','invoice.amount',  '{CI}', 'lc_term', '{"lc_field":"32B","tolerance_field":"39A"}', true, 'blocking', 'UCP 600 Art. 18, 30'),
 ('Goods description corresponds to 45A','goods.description','{CI}','lc_term', '{"lc_field":"45A","mode":"correspond"}', true, 'blocking', 'UCP 600 Art. 18(c)'),
 ('Shipped on board by latest ship date','transport.shipped_on_board_date','{BL}','lc_term','{"lc_field":"44C","op":"<="}', true, 'blocking', 'UCP 600 Art. 20'),
 ('POL/POD as per LC',             'transport.pol',         '{BL}', 'lc_term', '{"lc_field":"44E"}', true, 'blocking', 'UCP 600 Art. 20'),
 ('Presentation within period & before expiry','transport.shipped_on_board_date','{BL}','lc_term',
                                   '{"lc_field":"48","also":"31D"}', true, 'blocking', 'UCP 600 Art. 14(c)'),
 ('BL is clean',                   'transport.clean',       '{BL}', 'lc_term', '{"must_be":true}', true, 'blocking', 'UCP 600 Art. 27'),
 ('Data in docs does not conflict', 'goods.description',    '{CI,PL,BL,COO}', 'fuzzy_text', '{"min_similarity":0.6}', true, 'warning', 'UCP 600 Art. 14(d)');
