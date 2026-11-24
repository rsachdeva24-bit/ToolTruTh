# Render free demo deployment

Prepared layout: one Docker web service serves the frontend and API on the same
origin, backed by Render Postgres. `render.yaml` provisions only free plans.
The domain can be attached later without rebuilding frontend API URLs.

## Account connection and source

Connect the Render integration before provisioning. Publish the reviewed current
project snapshot on a dedicated deployment branch of the GitHub repository; select
that branch when creating a Blueprint. Do not deploy the repository's old main
branch, which does not contain the local Shopify/Beds24 changes. The existing EC2
workflow only targets main; the deployment branch does not trigger it.

No `.env`, SQLite database, virtual environment or uploaded files belongs in the
Git branch or Docker image. `.dockerignore` excludes them from container builds.
Supply Shopify and Beds24 credentials privately using Render environment variables.
The Blueprint prompts for these values and generates a fresh JWT secret and cloud
admin password. Retrieve the generated admin password privately from Render.

## Services

- `tooltruth-demo`: Docker, free plan, Singapore, health check `/healthz`.
- `tooltruth-demo-db`: free PostgreSQL in the same region, private connections only.
- Docker installs LibreOffice for presentation previews, prepares same-origin
  frontend config, seeds the admin once and binds Uvicorn to `$PORT`.
- Generic Render Postgres connection strings are normalized to the installed
  `postgresql+psycopg` driver.

## Preserve existing local history before using cloud write tools

The new cloud database is initially empty. Before creating any cloud orders or
bookings, migrate the local history and idempotency ledger to prevent an old
request ID being treated as new.

1. Pause order/booking activity while copying the database.
2. In Render, temporarily allowlist only the migration machine's public IP on the
   database. Keep broad public access disabled.
3. Store the database's **external** connection URL privately as
   `RENDER_DATABASE_URL` in `backend/.env`.
4. From the local backend directory run:
   `.venv/bin/python scripts/migrate_database.py`
5. The script copies rows transactionally, keeps an existing cloud admin, refuses
   to overwrite any non-admin data, and resets Postgres sequences.
6. Remove the temporary database IP rule and private migration URL after verifying
   the cloud ledger. Do not copy runtime DB credentials into public files.

The migration script does not migrate uploaded file bytes. Old upload metadata
can require separate object storage to make historical downloads available.

## Verification

Verify `/healthz`, `/`, `/prototype/`, admin login, live inventory reads, and status
lookup for an existing reconciled creation request. Run race demos if desired.
Do not create real provider records merely to smoke-test deployment. Update the
local MCP server's `TOOLTRUTH_API_URL` to the deployed HTTPS origin and set its cloud
admin credentials; then restart the connection.

## Free-tier limits

The free service can sleep after 15 idle minutes; waking takes approximately one
minute. Free Postgres expires after 30 days. Uploads created in the container are
ephemeral and can disappear on restart/deploy; add private S3 storage or a paid
persistent disk before relying on uploads. The free deployment is a demo, not a
long-term record-retention setup. Configure S3 environment variables and set
`LOCAL_STORAGE=false` if persistent object storage is connected later.

References: https://render.com/docs/blueprint-spec and https://render.com/docs/free.
