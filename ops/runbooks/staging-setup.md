# Runbook: set up a staging environment from scratch

Audience: the operator (not a developer). Result: Ajo running at `https://ajo.petbell.com.ng`
on the Frankfurt VPS, from prebuilt GHCR images, against a Neon `staging` branch with fake
demo data.

For routine deploys after this is set up, use `deploy.md`. For backups, use `restore.md`.

**Rules for this runbook**

- Nothing is built on a laptop. GitHub Actions builds images; the VPS only pulls them.
- Staging holds fake data only. No real member data until the independent security review
  and the data-protection (NDPA) check are done.
- Secrets go from a password manager into files on the VPS. Never paste them into chats,
  tickets or commits.
- Never run `docker compose config` without `--quiet`. It prints every secret in `.env`.

---

## 0. Prerequisites

| Item | Check |
|---|---|
| Images exist | GitHub profile, Packages: `ajo-backend` and `ajo-frontend` with tag `staging` |
| CI green on `main` | `gh run list --branch main -L 3` |
| VPS has Docker, Nginx, certbot | `docker --version && nginx -v && certbot --version` |
| Password manager open | You will store 3 database passwords, a GHCR token, and the app keys |

---

## 1. DNS

In the DNS provider for `petbell.com.ng`, create an **A record**:

- Name: `ajo`
- Value: the VPS public IP
- If the provider is Cloudflare: **DNS only** (grey cloud). The orange proxy hides the real
  client address from the app and complicates certificates.

Check from any computer (it must print the VPS IP, not a Cloudflare address):

```bash
dig +short ajo.petbell.com.ng
```

---

## 2. Staging database (Neon)

### 2.1 Create the branch and database

In the Neon console: create a branch called `staging`, then a database called `ajo_staging`
on it. **Do not create roles in the console.** Console-created roles can bypass row-level
security. Roles are created with SQL below.

Roles are copied into child branches, so `ajo_app` and `ajo_readonly` may already exist.
The SQL below handles both cases.

### 2.2 Create the roles and passwords

Use the **direct** (no `-pooler`) connection string of the **owner** role, database
`ajo_staging`. Enter it without echoing it, in the terminal you will use for the next steps:

```bash
read -s OWNER_URL
export OWNER_URL
psql "$OWNER_URL" -Atc "select current_database()"     # must print ajo_staging
```

Generate passwords and apply. The quoted heredoc and `psql -v` variables are deliberate:
they stop the shell from mangling `$$` and keep passwords out of the script text.

```bash
APP_PW=$(openssl rand -hex 24); SCH_PW=$(openssl rand -hex 24); RO_PW=$(openssl rand -hex 24)
psql "$OWNER_URL" -v ON_ERROR_STOP=1 \
  -v app_pw="$APP_PW" -v sch_pw="$SCH_PW" -v ro_pw="$RO_PW" <<'SQL' \
  && echo "app:$APP_PW  scheduler:$SCH_PW  readonly:$RO_PW"
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ajo_app') THEN
    CREATE ROLE ajo_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ajo_readonly') THEN
    CREATE ROLE ajo_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ajo_scheduler') THEN
    CREATE ROLE ajo_scheduler LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END
$$;
ALTER ROLE ajo_app       PASSWORD :'app_pw';
ALTER ROLE ajo_scheduler PASSWORD :'sch_pw';
ALTER ROLE ajo_readonly  PASSWORD :'ro_pw';
GRANT CONNECT ON DATABASE ajo_staging TO ajo_app, ajo_readonly, ajo_scheduler;
GRANT USAGE ON SCHEMA public TO ajo_app, ajo_readonly;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO ajo_app, ajo_readonly;
ALTER ROLE ajo_app SET statement_timeout = '30s';
ALTER ROLE ajo_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE ajo_app SET lock_timeout = '10s';
ALTER ROLE ajo_readonly SET statement_timeout = '60s';
SQL
```

Copy the three passwords into the password manager **now**, then run `clear`.

### 2.3 Verify no role can bypass row-level security

```bash
psql "$OWNER_URL" -Atc "select rolname, rolsuper, rolbypassrls from pg_roles where rolname like 'ajo%' order by 1"
```

Expect three rows ending `|f|f`. If any shows `t`, stop and fix before continuing.

---

## 3. The VPS

### 3.1 Folder and compose file

From your laptop (repo root):

```bash
scp ops/docker-compose.prod.yml <user>@<vps-ip>:/tmp/docker-compose.yml
```

On the VPS:

```bash
sudo mkdir -p /opt/ajo && sudo chown $USER /opt/ajo
mv /tmp/docker-compose.yml /opt/ajo/docker-compose.yml
```

### 3.2 Pull access to the private images

On GitHub: Settings, Developer settings, Personal access tokens (classic). Create a token
with **only `read:packages`** and a 90-day expiry. Put it in the password manager. On the VPS:

```bash
docker login ghcr.io -u <github-username>      # paste the token at the prompt
```

### 3.3 Create `/opt/ajo/.env`

```bash
cd /opt/ajo
umask 077
cat > .env <<EOF
AJO_IMAGE_OWNER=perolasanta
AJO_TAG=staging
APP_ENV=staging
APP_NAME=ajo
PUBLIC_BASE_URL=https://ajo.petbell.com.ng
TRUSTED_PROXY_IPS=
SMS_ENABLED=false
SECRET_KEY=$(openssl rand -hex 32)
ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
DATABASE_URL=
DATABASE_URL_DIRECT=
DATABASE_URL_SCHEDULER=
PAYSTACK_SECRET_KEY=
EOF
nano .env
```

Fill the three database lines. Each is a connection string for database `ajo_staging`:

| Variable | User | Host type |
|---|---|---|
| `DATABASE_URL` | `ajo_app` | **pooler** host (`-pooler` in the name) |
| `DATABASE_URL_DIRECT` | the owner role | **direct** host |
| `DATABASE_URL_SCHEDULER` | `ajo_scheduler` | **direct** host |

`PAYSTACK_SECRET_KEY` is the Paystack secret key used to verify webhook
signatures; leave it empty until Paystack is configured (the webhook endpoint
returns 503 while it is unset). Never commit or print its value.

After adding a new secret to `/opt/ajo/.env`, copy `ops/docker-compose.prod.yml` to `/opt/ajo/docker-compose.yml` if it changed, then run `docker compose up -d --force-recreate api` — `docker compose start` does not reload `.env`.

Common mistake: copying the owner line for the scheduler and changing only the password.
The username must also change to `ajo_scheduler`.

Save in `nano` with Ctrl+O, Enter, Ctrl+X. `APP_ENV` accepts `development`, `staging`
or `production`.

---

## 4. Nginx and the certificate

Ajo gets its **own** file, so a mistake cannot break the other apps on the same server.
The server uses the `sites-available` / `sites-enabled` pattern.

### 4.1 HTTP block first (certbot needs it)

```bash
sudo mkdir -p /var/www/html
sudo tee /etc/nginx/sites-available/ajo.conf >/dev/null <<'EOF'
server {
    listen 80;
    server_name ajo.petbell.com.ng;
    location /.well-known/acme-challenge/ { root /var/www/html; }
    location / { return 301 https://$host$request_uri; }
}
EOF
sudo ln -s /etc/nginx/sites-available/ajo.conf /etc/nginx/sites-enabled/ajo.conf
sudo nginx -t && sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/html -d ajo.petbell.com.ng
```

If `nginx -t` fails, do not reload. Nginx keeps serving the old config until a reload
succeeds, so the other apps stay up.

### 4.2 Add the HTTPS block

From your laptop:

```bash
scp ops/nginx/ajo.conf.example <user>@<vps-ip>:/tmp/ajo-https.conf
```

On the VPS:

```bash
sed -i 's|^    # ssl_certificate|    ssl_certificate|' /tmp/ajo-https.conf
grep -n "ssl_certificate" /tmp/ajo-https.conf        # two uncommented lines expected
sudo bash -c 'cat /tmp/ajo-https.conf >> /etc/nginx/sites-available/ajo.conf'
sudo nginx -t && sudo systemctl reload nginx
```

### 4.3 Lock the API docs behind a password (staging)

```bash
sudo apt-get install -y apache2-utils
sudo htpasswd -c /etc/nginx/ajo.htpasswd ajo
sudo nano /etc/nginx/sites-available/ajo.conf
```

In the file, uncomment the three `location = /api/docs`, `/api/redoc` and
`/api/openapi.json` blocks. **Remove the `# ` from every line of each block, including its
closing `}`.** Uncommenting only some lines nests the blocks and Nginx rejects the file with
"cannot be inside the exact location". Then:

```bash
sudo nginx -t && sudo systemctl reload nginx
```

---

## 5. First start

```bash
cd /opt/ajo
docker compose pull
docker compose --profile migration run --rm migration
docker compose --profile migration run --rm migration alembic current    # expect: <revision> (head)
docker compose up -d
docker compose ps
```

All four services (api, worker, scheduler, web) should reach `healthy` or `Up`.

### 5.1 Tell the API which proxy address to trust

Nginx runs on the host, so the API sees it as the Docker network gateway. Get that address:

```bash
docker network inspect perolasanta-ajo-prod_net --format '{{(index .IPAM.Config 0).Gateway}}'
```

Put the printed address (for example `172.x.x.1`) after `TRUSTED_PROXY_IPS=` in `.env`, then:

```bash
docker compose up -d --force-recreate api
grep -c '^TRUSTED_PROXY_IPS=.' .env       # must print 1
```

Until this is set, login throttling cannot tell users apart.

---

## 6. Demo data (fake only)

The `migration` service carries the owner connection, so the CLI runs through it. Use a new
slug each time: a failed seed run burns its slug.

```bash
docker compose --profile migration run --rm migration python -m app.cli create-cooperative \
  --slug demo1 --name "Demo Cooperative" --admin-email <your-email> --full-name "<Your Name>"
docker compose --profile migration run --rm migration python -m app.cli seed-demo \
  --slug demo1 --yes-fake-data
```

Save any one-time credentials the commands print in the password manager.

---

## 7. Verify

From any computer:

```bash
curl -s https://ajo.petbell.com.ng/api/v1/health        # {"status":"ok",...}
curl -s https://ajo.petbell.com.ng/api/v1/health/db     # {"status":"ok"}
curl -sI https://ajo.petbell.com.ng | head -3           # HTTP/2 200
curl -sI https://ajo.petbell.com.ng/api/docs | head -1  # 401 (password required)
```

Then in a browser, log in as each role. Use a **fresh private window per user** and **one
authenticator app** for all demo users. Check:

- Every role lands on the Dashboard.
- The menu shows only pages the role may open (auditor: no Payroll; committee: no Members).
- Menu badges show sensible counts.
- Pages load in a second or two.

---

## 7.1 Paystack collection smoke test (TEST keys only)

Use Paystack **test** keys on staging; never a live key. Names only here —
values live in `/opt/ajo/.env` (`PAYSTACK_SECRET_KEY`) and the password
manager. After adding a new secret to `/opt/ajo/.env`, copy
`ops/docker-compose.prod.yml` to `/opt/ajo/docker-compose.yml` if it changed,
then run `docker compose up -d --force-recreate api` (`docker compose start`
does not reload `.env`).

1. In the Paystack dashboard (test mode), create a sub-account for the demo
   cooperative and enable Pay with Transfer for the integration.
2. As admin, record the sub-account code:
   `PUT /api/v1/payments/paystack/subaccount` with
   `{"subaccount_code": "ACCT_..."}`.
3. As officer or treasurer, create a collection request for a demo member
   who has an email address:
   `POST /api/v1/payments/collection-requests` with an `Idempotency-Key`
   header and `{"member_id": "...", "purpose": "savings", "amount_kobo": 100000}`.
   Expect `status: "open"` with `account_number`, `bank_name`, `reference`,
   a 24h `expires_at`, and `provider_account_expires_at` within 8 hours
   (Paystack caps temporary accounts at 8 hours).
4. Pay the exact amount to that account from the Paystack test tools (or
   send a signed test `charge.success` webhook for the reference).
5. Expect one pending payment in the payments inbox, the collection request
   `paid` (or `part_paid` with a visible mismatch reason for a wrong
   amount), and no ledger entry until a different officer/treasurer
   confirms through the normal confirm path.


## 7.1a Member /pay bot smoke test (TEST keys only)

1. Link a demo member's Telegram from the member detail page (Channels tab)
   and make sure the member has an email address on file.
2. From that chat send `/pay`, reply `1` (Savings), reply `1000`, then
   reply `yes`. Expect one reply with bank, account number, account name,
   ₦1,000.00, an expiry, and the line that payment is credited after an
   officer or treasurer confirms it.
3. In the portal, expect the collection request open with creator
   "Unknown user"; pay it with the Paystack test tools and expect the
   pending payment actionable for every officer and treasurer (nobody
   excluded), with no ledger entry until one of them confirms.
4. Send `/pay` from an unlinked chat: expect only the ask-your-officer
   linking reply and no new collection request.

## 7.1b Member payment feedback smoke test (TEST keys only)

1. With a linked demo member, pay a collection request exactly (step 7.1
   or `/pay`), then confirm it as a different officer/treasurer. Expect
   one Telegram message to the member: "Your payment of ₦X for savings
   has been confirmed and credited." Staff chats get no such message.
2. Repeat and reject instead, with any internal reason. Expect one
   message: "Your payment was not accepted. Please contact your
   cooperative officer." The internal reason must not appear.
3. Pay a request with a wrong amount (under or over). Expect one
   message naming only the received amount: "We received your payment
   of ₦X. It is being reviewed by your cooperative. You do not need to
   pay again." The expected amount must not appear, and the payment
   stays pending with its mismatch reason visible to staff.
4. Unlink the member and confirm another payment: the decision still
   succeeds and no member message is queued.

## 7.2 Staff accounts smoke test

1. Log in as an admin and open **Staff**. Under **Add staff**, enter a full
   name and email, choose a **Role** (or "No role yet") and submit. Copy the
   temporary password shown once, and check the result line: "Role proposal
   sent for approval", or the plain reason it was not possible (for example
   only one active admin).
2. In a fresh private window, log in as the new person with the temporary
   password. Expect the forced **Change your password** screen and no access
   to other pages until a new password (12–128 characters, different from the
   temporary one) is set; then set up the authenticator when asked.
3. The new account has no role yet, so it cannot open business pages. The
   role chosen at creation appears under role-change proposals without a page
   reload; the creating admin cannot approve it. Log in as a different admin
   and approve the proposal. The person can then sign in with their new
   password and authenticator.
4. Reset check: as admin, use **Reset password** on a non-admin staff row and
   confirm. Copy the new temporary password. The person's old password and
   existing sessions must stop working, and the temporary password must force
   a change at next login (authenticator still required if already set up).
5. There is no reset button for yourself, for admins, or for the disabled
   System account, and no forgot-password email flow.
6. Deactivate check: as admin, use **Deactivate** on a non-admin staff row
   and confirm. The person must be signed out, unable to log in, and gone
   from confirmation alerts/badges; past payments and audit rows still show
   their name. There is no deactivate button for yourself or the System
   account, and admin rows say the admin role must be removed first.
7. Reactivate check: use **Reactivate** on the disabled row. The person can
   log in again but must change their password before reaching other pages;
   their roles are unchanged.

## 8. Updating staging later

Every merge to `main` rebuilds the `staging` images on GitHub. To deploy the latest:

```bash
cd /opt/ajo
docker compose pull
docker compose --profile migration run --rm migration
docker compose up -d
```

Always **pull, migrate, then up**. Then repeat the two `curl` health checks.

## 9. Rollback

Set `AJO_TAG` in `.env` to a previous image commit ID, then:

```bash
docker compose pull && docker compose up -d
```

Do not downgrade a migration unless it is explicitly reversible.

## 10. Removal

```bash
cd /opt/ajo && docker compose down
sudo rm /etc/nginx/sites-enabled/ajo.conf
sudo nginx -t && sudo systemctl reload nginx
```

---

## Troubleshooting (problems seen during the first setup)

| Symptom | Cause | Fix |
|---|---|---|
| API will not start: `Invalid args for response field` | Code bug in an old image | Update to the latest `main` image |
| `docker compose ps` shows scheduler restarting; log says `password authentication failed for user 'neondb_owner'` | Scheduler URL still uses the owner username | Set the username to `ajo_scheduler` and its password; `docker compose up -d --force-recreate scheduler` |
| `DATABASE_URL is not set` when running a CLI command | `migration` service was not given the app URL | Use the latest compose file (it passes `DATABASE_URL`), or add an override file |
| `role "ajo_app" already exists` | Child branch inherited roles | Use the idempotent SQL in section 2.2 |
| `nginx: location "/api/redoc" cannot be inside the exact location` | Docs blocks uncommented unevenly | Uncomment every line of each block including `}` |
| `dig` shows Cloudflare addresses | Record is proxied | Set the record to DNS only |
| Logins fail at random, or 25 s page loads | Testing from a laptop far from the database | Test on the VPS, next to the database |
| `/health` says `"version":"unknown"` | `GIT_SHA` not set | Cosmetic |
| Image build fails: `Cache export is not supported for the docker driver` | Workflow lacked the buildx setup step | Fixed in `images.yml` |
