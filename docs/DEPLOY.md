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

## Add a real domain later (removes the cert warning)

1. Point an A record (e.g. `exams.yourdomain.com`) at the `public_ip`.
2. Edit [`deploy/Caddyfile`](../deploy/Caddyfile) to the domain block shown in its comments.
3. Update `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL` in `/opt/app/.env`.
4. Push. Caddy fetches a trusted Let's Encrypt cert automatically.

## Notes

- Extraction runs synchronously (~180s); gunicorn's timeout is set to 240s to cover it.
- Exam sessions use DB-backed cookies; a single box needs no shared cache.
- To restrict SSH, set `ssh_ingress_cidr = "YOUR.IP/32"` in `terraform.tfvars`.
