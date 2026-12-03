# Waco Regional Pickleball operations

## Environments

Use synthetic data in local development and staging. Keep staging and
production databases, auth email settings, and secrets separate. The Compose
database is bound to the loopback interface.

| Variables | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Generate a unique high-entropy key per environment. Store it in the host secret store. |
| `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Use `False`, exact hostnames, and exact HTTPS origins for a hosted environment. |
| `DJANGO_SECURE_SSL_REDIRECT`, `DJANGO_SECURE_HSTS_SECONDS` | Preserve the secure defaults behind the approved HTTPS proxy. Review HSTS subdomain and preload policy with the facility. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | Use the database connection details from the approved environment. |
| `POSTGRES_POOL_MAX_SIZE` | Maximum connections per app process, default 12. Size across all workers and instances, with capacity left for management and migrations. Set zero only for a deliberately unpooled process. |
| `POSTGRES_SSLMODE` | PostgreSQL transport policy. Confirm the appropriate mode for the selected database endpoint before deployment. |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `DEFAULT_FROM_EMAIL` | Use approved SMTP credentials and a verified sender. Local email uses Django's console backend. |

Django uses Psycopg's documented connection pool integration. The pool was
added after a synthetic traffic burst hit the local PostgreSQL client limit.
[Django PostgreSQL settings](https://docs.djangoproject.com/en/5.2/ref/databases/#connection-pool)

## Release after facility approval

1. Confirm the release commit, approved service region, supported Python and
   Node versions, database role privileges for `btree_gist`, SMTP deliverability,
   facility hostname, and operational owner. Verify settings with synthetic
   staging data first.
2. Build with `python -m pip install -r requirements.txt`, `npm ci`,
   `npm run build`, and `python manage.py collectstatic --noinput`.
3. Run `python manage.py check --deploy` and review
   `python manage.py migrate --plan`. Take a recoverable backup before
   an approved schema change. Apply `python manage.py migrate --noinput`
   as a single approved release step. Verify schema compatibility with the
   running release if a rolling deploy is planned.
4. Start WSGI with `gunicorn pickleball_league.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --threads 4`
   as an initial staging profile. Review the worker count and database
   connection budget before production. Set the service health path to
   `/healthz/`. Follow the chosen hosting configuration for trusted
   proxy headers and database networking.
   [Render Django setup](https://render.com/docs/deploy-django)
   [Render health checks](https://render.com/docs/health-checks)
5. Check health, staff and player password sign-in, organization scoping, roster
   entry, published schedule, score confirmation, spectator revocation,
   and exports. Watch database sessions, request latency and error rates,
   health status, SMTP failures, disk space, and backup freshness.

## Backup and restore

Set a facility-approved recovery target and retention period. Arrange encrypted
off-host daily backups or approved managed recovery. Restrict access because
archives contain accounts and player contact details. Check backup completion
and routinely restore an archive into an isolated environment.
[Render PostgreSQL recovery and backups](https://render.com/docs/postgresql-backups)

Use PostgreSQL 17 tools against the matching local test environment. Supply
credentials via the approved environment or password file. The database name
after `pg_dump` must be the synthetic source for a practice run.

```text
pg_dump --format=custom --file=pickleball-test.dump TEST_SOURCE_DATABASE
createdb TEST_EMPTY_RESTORE_DATABASE
pg_restore --exit-on-error --no-owner --single-transaction --dbname=TEST_EMPTY_RESTORE_DATABASE pickleball-test.dump
```

Verify migrations, `btree_gist`, the booking exclusion constraints, scheduled
event and roster counts, court and player bookings, an official game and its
standings, active access authorization, and audit history. Restrict the
restored instance to permitted staff. Delete temporary synthetic archives and
recovery databases according to the test environment's retention policy.
[PostgreSQL pg_restore reference](https://www.postgresql.org/docs/17/app-pgrestore.html)

## Rollback

Pause new releases and preserve incident evidence. If the previous application
release accepts the current schema, redeploy that release and repeat health and
workflow checks. If it needs an incompatible schema, use the approved recovery
plan and restore into a separate database. Verify the restored data and document
the loss window before switching traffic. Reconcile any writes after the
chosen recovery point. Obtain separate approval for production migration
reversals, database cutover, or destructive recovery commands.

## Facility acceptance before launch

Confirm event division policies, display names and minors' privacy, data
retention, actual court labels and hours, the email sender and support owner,
backup retention and recovery ownership, and pilot success criteria. Run the
pilot with synthetic data first and then with the facility's approved usage and
privacy procedures. Record facility acceptance and browser coverage before
public launch.
