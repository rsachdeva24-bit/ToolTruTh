# ToolTruth — Typed Consistency Verification Gateway

ToolTruth is a deterministic verification layer between AI agents and external tools. It checks typed state, freshness, contradictions and domain invariants before an agent action is allowed to proceed.

This repository contains both:

1. the **team/project website**, and
2. the **actual ToolTruth research prototype** used by the website to demonstrate verification.

## Current implementation

### Controlled domains

- **E-commerce inventory** — inventory, reservation/sale state and stock/price rules.
- **Software issue / deployment** — issue/deployment state, staging-before-production and issue invariants.
- **Travel booking** — seat/booking state, hold expiry and booking constraints.

All domains are simulators. They do not perform real purchases, production deployments or travel bookings.

### Tool gateway

`POST /gateway/call` is the main boundary for agent tool calls.

The gateway:

1. validates the request structure
2. calls the controlled simulator
3. extracts structured claims deterministically
4. checks freshness and contradictions
5. checks domain invariants
6. records the event
7. stores evidence nodes
8. returns an allow/block decision with reasons

### Evidence

`GET /gateway/evidence/{entity_id}` exposes the provenance trail for claims associated with an entity.

The **Evidence Explorer** page provides a browser-based demonstration of this flow.

### Benchmarks

The repository contains **75 benchmark tasks**:

- 25 e-commerce
- 25 DevOps
- 25 travel

The Benchmark Lab supports:

- `tooltruth`
- `agent_alone`
- `prompt_reflection`
- `schema_only`

It reports task success, precision, recall, F1, false-block rate, unsafe actions prevented and latency.

### SDK

A reusable Python SDK is included under `sdk/`.

## Technology stack

- Frontend: HTML, CSS, vanilla JavaScript
- Backend: FastAPI + SQLAlchemy
- Local database: SQLite
- Production database: PostgreSQL supported
- Local storage: `backend/uploads/`
- Production storage: AWS S3 supported
- Authentication: JWT + bcrypt
- Verification: deterministic Python rules; no external LLM API key required
- Production target: EC2 + Nginx + Certbot + DuckDNS + GitHub Actions

## Fastest Windows local setup

From the project root:

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create `backend/.env` from `backend/.env.example` and use the local values documented in **SETUP.md**.

Then:

```powershell
python seed_admin.py
uvicorn main:app --reload --port 8000
```

Open a second terminal:

```powershell
cd frontend
py -m http.server 5500
```

Open:

`http://localhost:5500`

For the complete copy-paste setup and Windows troubleshooting, read **SETUP.md**.

## API quick reference

| Endpoint | Purpose |
|---|---|
| `GET /healthz` | health check |
| `POST /auth/login` | admin login |
| `POST /uploads` | upload deliverables |
| `POST /publish` | publish a version |
| `GET /versions` | list versions |
| `POST /gateway/call` | verify a tool call |
| `GET /gateway/events` | protected event log |
| `GET /gateway/evidence/{entity_id}` | evidence graph |
| `POST /benchmark/run` | protected benchmark run |
| `GET /benchmark/results` | benchmark results endpoint |

Interactive API docs:

`http://127.0.0.1:8000/docs`

## Project website pages

- Home
- Planning presentation
- Archive
- Admin login/dashboard
- Evidence Explorer
- Benchmark Lab

## Team

The current configuration contains the four project team members and their roles in:

`frontend/js/config.js`

## Local storage

Local development does **not** require AWS.

When `S3_BUCKET` is empty or `LOCAL_STORAGE=true`, uploaded files are saved under:

`backend/uploads/`

and are served through the local `/files/serve/{key}` endpoint.

For production, configure S3 and use private bucket access/presigned URLs.

## Verification

Run:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pytest tests -v --tb=short
```

The current automated suite covers domain behavior, consistency checks and gateway behavior.

## Production deployment

Production deployment is intentionally separate from local setup.

Target architecture:

```text
GitHub Pages
     │
     ▼
Static ToolTruth website
     │ HTTPS
     ▼
DuckDNS hostname
     │
     ▼
Nginx + Certbot
     │
     ▼
FastAPI on EC2
     ├── PostgreSQL
     └── AWS S3
```

See **DEPLOY.md** for deployment planning and **SETUP.md** for local development.

## Security notes

- Never commit `backend/.env`.
- Replace the development JWT secret before production.
- Replace the default admin password before production.
- Keep the S3 bucket private.
- Prefer an EC2 IAM role over long-lived AWS access keys.
- Restrict CORS to the production frontend domain.

## Scope boundary

ToolTruth is a research/engineering prototype. Its three benchmark domains are controlled simulators and intentionally avoid real external side effects.


## Prototype Lab

The implementation includes two new public frontend pages:

- `/prototype/` — deterministic domain state-machine viewer, fault injector, simulation runner, decision certificates, and five-way comparison metrics.
- `/milestone/` — seven-phase roadmap and interactive Frappe Gantt schedule anchored to 2026-08-10.

Prototype API endpoints:

- `GET /prototype/state-machine/{domain}`
- `POST /prototype/simulate`
- `POST /prototype/certificate`
- `GET /prototype/comparison-metrics?domain={domain}`

The protected `/benchmark/run` endpoint remains admin-only. The prototype uses its own public simulation route and isolates benchmark metric generation from the live prototype evidence database.

Decision semantics are deterministic: hard domain/workflow/evidence failures block; stale evidence or user-constraint failures request more evidence; only a fully passing check set allows the action. The claim extractor cannot override the verifier decision.

## Beds24 live room inventory

Beds24 replaces the former flight-provider connection. Set these backend-only
values in `backend/.env` (Git-ignored):

```dotenv
BEDS24_REFRESH_TOKEN=your_refresh_token
BEDS24_PROPERTY_ID=your_property_id
BEDS24_ROOM_ID=your_room_id
```

Create an API V2 invite code in Beds24 Marketplace → API with inventory read/write
and properties read permissions, restricted to your property. Save a new invite
code as `BEDS24_INVITE_CODE` and run `backend/.venv/bin/python backend/scripts/beds24_setup.py`
to exchange it and privately save the refresh token. Refresh/access tokens never
appear in frontend code or API responses. Authentication tokens are renewed automatically.

Select Beds24 in Prototype Lab / Evidence Explorer.
Read a room for check-in/check-out dates and adults **per room**, then enter rooms
requested, an optional **total stay budget**, and its currency. Checks refresh the
calendar and Beds24's calculated quote before comparing rooms, price, and the
agent session's earlier observation. Missing or invalid evidence never permits a
booking check. Check-out is excluded; stays are limited to 31 nights.

All provider calls and evidence require admin login. Agent tools are
`get_room_inventory` and `check_room_booking`, alongside the Shopify tools.
For HTTP use `POST /gateway/call` with `domain: travel`, `provider: beds24`,
`action: get_inventory` or `check_booking`, and a payload such as:

```json
{"room_id":762761,"arrival":"2026-12-01","departure":"2026-12-03","adults":2,"quantity":1,"budget_limit":"12000","currency":"INR"}
```

To demonstrate competing agents, expand **Show a two-agent race condition**.
Choose dates with 10 available rooms and request 7 for Agent A and 7 for Agent B.
Both sessions read live inventory before submitting their checks together. One
check passes and creates a pending ToolTruth claim; the other blocks because only
3 rooms remain. Either agent can win. Use **Release demo claims** afterwards.

For the same demonstration inside an MCP chat, use `demo_room_race` with
`room_id`, `arrival`, `departure`, and optional `quantity_a` / `quantity_b` (both
7 by default), plus `adults` per room. The tool creates two unique sessions per
run, completes both live reads, and submits the booking checks concurrently.
It returns the actual decisions and evidence, reports whether a race was detected,
and automatically releases its own two sessions' pending claims even after a
partial failure. Cleanup failures are reported; any remaining claims expire after
120 seconds. Existing caller claims are not released. Restart the MCP connection
and open a new chat to discover this new tool; no launch-command change is needed.

Successful booking checks require a stable `session_id` and create a 120-second
pending claim. Checks serialize through database locks across workers and count
claims per overlapping night, including other guest occupancies of the same room.
Rechecking in the same session replaces its plan for that room. Failed checks do
not create claims. The `release_room_claim` agent tool (HTTP action `release_claim`,
payload `{"room_id":762761}`) releases only that session's claim. Expired claims
stop counting automatically.

Claims coordinate ToolTruth callers only: they do not reserve rooms, change Beds24
inventory or prevent bookings outside ToolTruth. Fresh provider evidence is still
required before any real booking. The concurrency tests run against SQLite;
PostgreSQL uses transaction-scoped advisory locks.

`GET /beds24/status` reports configuration without contacting the provider.
`PUT /beds24/calendar` performs a confirmed admin edit with an `expected_version`.
Historical evidence from retired providers remains private and is not deleted.

## Editable own travel inventory

Open `/admin/travel.html` (also linked from Admin Dashboard and both provider
selectors). Sign in as admin, create a demo flight, and edit its per-ticket price,
currency, departure, route, and available-seat count directly on the site.
Changes persist in the `travel_inventory` database table. No airline inventory
is modified and no ticket is booked.

To demonstrate stale information: choose a flight, click **Read as agent**, edit
its price/seats and save, then click **Check booking plan**. The page sends a
stable per-tab session so the gateway can compare its earlier observation with
the latest version. Insufficient seats block; a changed version or exceeded
budget requires review. Budget is the total for all requested seats. A check
never decrements inventory. Each saved edit increments the version; outdated
edits receive HTTP 409 and must be reloaded before saving again.

Admin endpoints: `GET/POST /travel-inventory`, `PUT /travel-inventory/{id}`.
The existing authenticated `/gateway/call` supports `domain: travel`,
`provider: own_travel`, and `get_inventory` or `check_booking` actions. Payloads
use an integer `flight_id`; booking checks also take `quantity` and optional
`budget_limit` with `currency`. Own-inventory evidence and history are private.


## Ordering from the site

In Prototype Lab select Live Shopify, enter the SKU and units requested, choose
Check requested units, and click Run. When every returned rule passes, the
Create Shopify order button appears. Clicking it submits an explicit real order
through the same authenticated, verified creation endpoint as the chat tool.
Changing the plan invalidates the approval; stock and constraints are checked
again on the server. The receipt displays the actual provider order ID/name.
A pending request ID is saved in the tab before submission; after a lost response
or reload, Check order status reconciles that ID without creating another order.
Payment remains pending and fulfillment is not performed by this action.

## Creating real Shopify orders and Beds24 bookings from chat

Read/check tools remain advisory. Three separate MCP tools now perform or inspect
explicitly requested real actions:

- `create_shopify_order(sku, quantity, request_id, email?, budget?, currency?, max_unit_price?)`:
  creates an unpaid, unfulfilled order in Shopify **Orders**, committing inventory
  with `DECREMENT_OBEYING_POLICY`. It does not charge a card or ship products.
  Requires Order-object read access (including protected customer data access),
  an exact quantity, overselling disabled (`DENY`), and exactly one stocked
  location for the variant. Prices are taken from verified live product data.
- `create_room_booking(room_id, arrival, departure, quantity, first_name, last_name,
  email, request_id, adults=2, budget_limit?, currency?)`: creates a confirmed Beds24
  booking, with `roomQty` matching requested rooms and `checkAvailability: true`.
  Adults are per room in the tool; total adults are sent to Beds24. Payment is not
  collected. The booking can affect connected channels. Guest details are required.
- `get_creation_status(provider, request_id)`: reads the stored result and reconciles
  uncertain Shopify writes by matching the exact request tag and source identifier,
  without making another order/booking. Providers are `shopify` and `beds24`.

Enable permissions before use:

1. Shopify: add `write_orders` to the app's existing Admin API scopes and approve/
   reinstall its updated access in the store. Keep the read scopes. Existing
   `write_draft_orders` alone does not authorize `orderCreate`.
   Also enable Customer data for Order access under Dev Dashboard → Settings →
   Access requests → Protected customer data. This order-status lookup does not
   request customer names, addresses, phone numbers or email fields. On development
   stores, save the selected data access; review submission is not required. The
   tool checks Order read access before submitting new orders.
2. Beds24: create a new API V2 invite code restricted to the property, keeping
   inventory/properties reads and enabling **bookings**, **bookings-personal**, and
   **bookings-financial** write permissions. Exchange it through the existing
   `beds24_setup.py` script to privately update `BEDS24_REFRESH_TOKEN`.
3. Restart the API and MCP connection, then start a new chat to discover the new tools.

Example prompts:

> Using ToolTruth, reserve exactly 2 TT-001 laptops by creating a Shopify order.
> Leave payment pending and show me the order ID.

> Using ToolTruth, book 1 room of room type 762761 from December 1 to December 2,
> 2026, for 2 adults, guest [first name] [last name], email [guest email]. Show the
> Beds24 booking ID. Do not collect payment.

The agent must generate one stable `request_id` (8–100 alphanumeric/hyphen/underscore
characters) for each intended action and reuse it after a transport failure.
HTTP equivalents use authenticated `POST /gateway/call`, provider/domain as above,
action `create_order`, `create_booking`, or `get_write_status`, and the tool fields
inside `payload` (`budget` maps to `budget_limit`). A stable `session_id` is required.

All creations rerun gateway verification; a non-ALLOW prevents the provider write.
The `provider_writes` ledger persists before submission and a unique resource lease
coordinates concurrent API workers. Repeating an ID returns its saved result; a
changed payload is rejected. Mutating POSTs are sent once, never automatically
retried. An interrupted/unknown response is not success: reconcile against Shopify
order tags/sourceIdentifier or the Beds24 booking notes using the request ID.
Unknown/interrupted operations keep their resource lease so subsequent writes
cannot silently duplicate them. `get_creation_status` can reconcile an uncertain Shopify order once Order access
is available. A verified unique match updates the ledger and releases that
request's lease/claim; missing, inaccessible or ambiguous matches remain unknown.
Beds24 unknown outcomes still require manual provider reconciliation and
administrative ledger/lease repair. Do not clear a lease before checking the provider.
On confirmed creation/rejection the lease and the corresponding temporary claim
are released. No provider records are created by the automated test suite.

This first version creates reservation records with live item/room quotes; it does
not implement shipping-address collection, checkout tax/shipping calculations,
payment capture or fulfillment. Shopify budget verification covers the quoted
product subtotal; review the returned order total before arranging payment.

Provider references: [Shopify orderCreate](https://shopify.dev/docs/api/admin-graphql/latest/mutations/orderCreate),
[Beds24 OpenAPI](https://beds24.com/api/v2/apiV2.yaml).
