# Deployment

A single small AWS EC2 box runs everything in Docker Compose:

```
Caddy (HTTPS)  →  gunicorn (Django)  →  Postgres (container)
                          └─ media → S3
```

- **Cost:** ~$0 for the first year (free-tier `t3.micro`), then ~$10–15/mo.
- **Scale:** comfortable for one class (≤ ~40 concurrent students).
- **Infra:** Terraform. **Deploys:** GitHub Actions on push to `main`.

The app image is built by CI and pushed to GHCR; the box only stores secrets
(`/opt/app/.env`) and pulls new images.

---

## One-time setup

### 1. Provision the infrastructure (Terraform)

```bash
cd deploy/terraform
cp terraform.tfvars.example terraform.tfvars   # fill in bucket name + your SSH public key
terraform init
terraform apply
```

Note the outputs: `public_ip` and `media_bucket`.

### 2. GitHub Actions secrets

In the repo → Settings → Secrets and variables → Actions, add:

| Secret | Value |
|---|---|
| `DEPLOY_HOST` | the `public_ip` from Terraform |
| `DEPLOY_USER` | `ubuntu` |
| `DEPLOY_SSH_KEY` | the **private** key matching the public key you gave Terraform |

(GHCR uses the built-in `GITHUB_TOKEN` — nothing to add.)

### 3. Create the server env file

SSH in (`ssh ubuntu@<public_ip>`) and create `/opt/app/.env` from
[`deploy/.env.example`](../deploy/.env.example), filling in:

- `DJANGO_SECRET_KEY` — a long random string (`python -c "import secrets;print(secrets.token_urlsafe(50))"`)
- `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL` — use the `public_ip`
- `POSTGRES_PASSWORD` + matching `DATABASE_URL`
- `ANTHROPIC_API_KEY` (and/or `GEMINI_API_KEY`), `AI_PROVIDER`, `CLAUDE_MODEL`
- `AWS_STORAGE_BUCKET_NAME` = the `media_bucket` (leave AWS keys blank — the instance role handles S3)
- `DJANGO_SUPERUSER_PASSWORD` — your instructor login

```bash
chmod 600 /opt/app/.env
```

### 4. First deploy

Push to `main` (or run the **Deploy** workflow manually). CI builds the image,
copies the compose files, and starts everything. Migrations and the instructor
login are created automatically on boot.

Open **https://<public_ip>/** (students) and **https://<public_ip>/admin/**
(instructor). You'll see a one-time browser certificate warning — that's the
self-signed cert; click through. (Add a domain later to remove it — see below.)

---

## Updating

Push to `main`. CI builds and restarts the app (~a few seconds of downtime — do
it outside exam windows).

## Backups

The database lives in a container volume. Add a nightly dump to S3 (cron on the box):

```bash
# crontab -e
0 3 * * * cd /opt/app && docker compose exec -T db pg_dump -U ielts ielts | gzip | \
  aws s3 cp - s3://YOUR_BUCKET/backups/db-$(date +\%F).sql.gz
```

Media already lives in S3 (durable). Consider enabling EBS snapshots too.

## Point a real domain at it (removes the cert warning)

A **subdomain** (`exams.yourdomain.com`) is the safe choice: it leaves the apex
A record and any `MX`/mail records for the main site untouched.

1. **DNS** — add an A record at your registrar:

   | Name    | Type | TTL   | Value                |
   |---------|------|-------|----------------------|
   | `exams` | A    | 14400 | the box's `public_ip` |

   If the zone has a **wildcard** (`*`) record, the subdomain will already
   resolve to the wildcard's IP — an explicit record is still required, and it
   takes precedence. Check with `dig +short exams.yourdomain.com A`.

2. **Server env** — in `/opt/app/.env`:

   ```
   SITE_DOMAIN=exams.yourdomain.com
   DJANGO_ALLOWED_HOSTS=exams.yourdomain.com,YOUR_EC2_PUBLIC_IP
   CSRF_TRUSTED_ORIGINS=https://exams.yourdomain.com
   SITE_URL=https://exams.yourdomain.com
   ```

   Keeping the IP in `ALLOWED_HOSTS` means the box stays reachable while DNS
   propagates.

3. **Reload Caddy** — only once the A record resolves to this server:

   ```
   cd /opt/app && sudo docker compose up -d --force-recreate caddy
   ```

   Caddy then fetches and auto-renews a trusted Let's Encrypt certificate.
   Reloading *before* DNS is correct just burns failed ACME validations against
   Let's Encrypt's rate limit (5 failures per hostname per hour), so wait.

Port 80 must stay open — Caddy answers the ACME challenge there. The `:443`
fallback block keeps bare-IP access working on the self-signed cert.

Verify: `curl -sI https://exams.yourdomain.com` should return `200` with no
`-k`, and `openssl s_client -connect exams.yourdomain.com:443` should show a
Let's Encrypt issuer.

## Notes

- Extraction runs synchronously (~180s); gunicorn's timeout is set to 240s to cover it.
- Exam sessions use DB-backed cookies; a single box needs no shared cache.
- To restrict SSH, set `ssh_ingress_cidr = "YOUR.IP/32"` in `terraform.tfvars`.
