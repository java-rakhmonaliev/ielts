# Server migration — AWS account move

Moving the live platform (https://wunderkindlc.uz) from the **old** AWS account
to the **new** one. The domain stays the same; only the infrastructure moves.

| | Account ID | IAM user | Profile |
|---|---|---|---|
| **Old** (`deploy`) | `804223629120` | `deploy` | `old` |
| **New** (`devops`) | `918703587636` | `devops` (AdministratorAccess) | `new` |

Both CLI profiles are already configured locally (`~/.aws/credentials`), region
`eu-central-1`. Same SSH keypair is reused (the ed25519 key already trusted by
the box).

## What moves

- **Postgres** — 12 MB, PostgreSQL 16.14, runs in the `pgdata` Docker volume on
  the box (not RDS). Moved by `pg_dump` → restore. Baseline row counts for all
  35 tables are saved (see verification below) so we can prove nothing is lost.
- **S3 media** — bucket `wk-ielts-media-804223629120`, **249 objects / ~1.08 GB**
  (audio, maps, exam PDFs, generated tests, Task-1 images). Copied to a new
  bucket `wk-ielts-media-918703587636` (name embeds the account id).
- **Secrets / `.env`** — reused verbatim; only two values change: the media
  bucket name and the server IP in `DJANGO_ALLOWED_HOSTS`.

## Infra (Terraform)

The old account's state lives in `deploy/terraform/` and is **left untouched**
(needed to `terraform destroy` the old box after cutover). The new account is
built from an isolated copy with its own fresh state. `terraform plan` against
the new account: **12 to add, 0 to change, 0 to destroy** (EC2 t3.small, Elastic
IP, security group, S3 bucket + policy/CORS/ownership, IAM role/profile/policy,
key pair).

## Two things only the repo owner can do

1. **GHCR pull credential** for the new box (the app image is private). Pick one:
   - a GitHub PAT with `read:packages` (used once to `docker login ghcr.io` on
     the new box), **or**
   - make the `ielts` GHCR package public (re-private after), **or**
   - update the repo secret `DEPLOY_HOST` to the new IP and let CI deploy.
2. **DNS + repo secret at cutover**: repoint the `wunderkindlc.uz` A record to the
   new Elastic IP, and set the GitHub Actions secret `DEPLOY_HOST` = new IP so
   future pushes deploy to the new box. Lower the A-record TTL to 60s a day ahead.

---

## Runbook (brief-downtime cutover)

Non-breaking steps (1–4) build the new environment in parallel with the live
site. The live site keeps serving until the DNS flip in step 7.

### 1. Create new infra
```
cd <tf-new dir>          # isolated copy of deploy/terraform with new tfvars
AWS_PROFILE=new terraform apply
NEW_IP=$(AWS_PROFILE=new terraform output -raw public_ip)     # new Elastic IP
```

### 2. Copy media old → new
```
aws s3 sync s3://wk-ielts-media-804223629120 /tmp/media --profile old
aws s3 sync /tmp/media s3://wk-ielts-media-918703587636 --profile new
# (backups/ prefix can be skipped — fresh DB dump is taken in step 5)
```

### 3. Prepare the new box's config
- cloud-init installs Docker (~2–3 min). Then place on the new box under `/opt/app`:
  - `deploy/docker-compose.yml`, `deploy/Caddyfile`
  - `.env` = the old server's `.env` with `AWS_STORAGE_BUCKET_NAME` → new bucket
    and the new IP added to `DJANGO_ALLOWED_HOSTS`.

### 4. Boot the stack on the new box
```
docker login ghcr.io          # PAT, or CI does it
docker compose --env-file .env --env-file .image.env up -d
```
Smoke-test on `https://<NEW_IP>/` (self-signed cert warning is expected until DNS
points here and Caddy issues a Let's Encrypt cert).

### 5. Final data cutover  ⟵ short maintenance window (~15–30 min)
```
# On OLD box: stop web so no new writes, take the authoritative dump
ssh old 'cd /opt/app && docker compose stop web'
ssh old 'cd /opt/app && docker compose exec -T db pg_dump -U ielts -Fc ielts' > final.dump
# Re-sync any media written since step 2
aws s3 sync s3://wk-ielts-media-804223629120 s3://wk-ielts-media-918703587636 --profile old-to-new
# On NEW box: restore into a clean db
cat final.dump | ssh new 'cd /opt/app && docker compose exec -T db pg_restore -U ielts -d ielts --clean --if-exists'
ssh new 'cd /opt/app && docker compose up -d'
```

### 6. Verify nothing was lost
Compare new-box row counts against the saved baseline — every table must match:
```
ssh new 'cd /opt/app && docker compose exec -T db psql -U ielts -d ielts -tA -F, \
  -c "select relname, n_live_tup from pg_stat_user_tables order by relname;"'
# diff against migration/db_baseline_rowcounts.csv — expect zero differences
```
Also spot-check: log in as a student, open a past result, confirm media loads.

### 7. Flip DNS
Repoint `wunderkindlc.uz` A record → `NEW_IP`. Caddy auto-issues the TLS cert
once traffic arrives. The Telegram webhook (same domain) keeps working.

### 8. Finish
- Set GitHub Actions secret `DEPLOY_HOST` = `NEW_IP`; run a `workflow_dispatch`
  deploy to confirm CI → new box works.
- Re-enable the nightly backup cron (`deploy/backup-db.sh`) on the new box.
- After a day or two of confidence: `cd deploy/terraform && AWS_PROFILE=old
  terraform destroy` to stop old-account billing. Keep the final dump archived.

## Rollback
Until step 7, the old site is untouched and fully live — abort by simply not
flipping DNS. After the flip, roll back by pointing the A record back to the old
Elastic IP (`3.66.109.193`) and starting the old `web` again; the old DB still
holds everything up to the maintenance window.
