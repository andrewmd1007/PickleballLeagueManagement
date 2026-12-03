# Waco Regional Pickleball

A responsive league and tournament management system for Waco Regional Tennis and Fitness Center.
The product requirements are maintained in [`docs/PRODUCT_SPEC.md`](docs/PRODUCT_SPEC.md), and
the approved development sequence is in [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

## Technology

- Python 3.13 and Django 5.2 LTS
- PostgreSQL 17
- Django templates, Tailwind CSS, and HTMX
- Render is the intended hosting platform; production setup is not part of local development

## Local development (Windows)

1. Install Python 3.13, Node.js LTS, npm, Git, and Docker Desktop. Start Docker Desktop.
2. From the project root, copy `.env.example` to `.env`. Replace the local-only Django secret with a
   random development value. Do not use these example values in production.
3. Create and activate a virtual environment:

   ```powershell
   py -3.13 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

4. Install Python and frontend dependencies and build the local assets:

   ```powershell
   python -m pip install -r requirements.txt
   npm install
   npm run build
   ```

5. Start PostgreSQL and apply migrations:

   ```powershell
   docker compose up -d db
   python manage.py migrate
   ```

6. Create the first staff account, bootstrap the facility owner, and run the site:

   ```powershell
   python manage.py createsuperuser
   python manage.py bootstrap_organization --owner-email you@example.com
   python manage.py runserver
   ```

   Visit `http://127.0.0.1:8000/`. The demo-data command is available only when
   `DJANGO_DEBUG=True`:

   ```powershell
   python manage.py load_demo_data
   python manage.py load_demo_data --competitions
   ```

   The optional competition fixtures include a Beginner Mixed round robin,
   Intermediate Individual Scramble, and Advanced Men's hybrid draft. The
   command skips drafts with the same sample names on subsequent runs.

The Django admin is restricted to superusers. Membership records are read-only there so the
last-owner protection cannot be bypassed. Organization owners invite administrators and revoke
staff access from the organization dashboard.

Players can sign in or create an account directly from the public homepage.
**My events** lists only their own registrations. An access code is needed to
join a new event or unlock a spectator view.
Players create an account and sign in with an email address and password. Account creation and
sign-in work without email delivery. A player with an unverified address can request to join
using a player access code when registration is open. In the roster, staff confirm the player's
identity directly and approve the request. Approval applies only to that one event. Existing
roster claims and private invitation flows continue to require email verification.
Earlier code-only accounts need a password set through an authorized recovery process.
Development email is printed to the runserver console; production SMTP settings are environment
variables only, and no mail provider has been selected or provisioned. Staff continue to use the
separate password-based sign-in page.

From the staff organization's **Leagues and events** page, create or edit a league,
then save the basic event details as a draft. Reopen the draft to review its rules,
configure registration, and prepare the roster. Archive or cancel a league's active
events before archiving the league. Its linked events remain available in staff history.

Phase 2 provides registration and roster-claim review, fixed-team management,
settings templates, staff invitations, and separate player/spectator access codes. Staff can download printable SVG QR codes when issuing them. QR links carry
their secret in the URL fragment and exchange it through a CSRF-protected POST. Phase 3 adds round-robin and Scramble scheduling.

### Schedule an event

1. Confirm the roster. For fixed doubles or Team Scramble, pair every confirmed
   player. Close registration before previewing an event that was opened.
2. From the event page, open **Manage schedule**. Add a session for each date
   and time window. Select actual active courts and enter match duration,
   turnover, and minimum player rest in minutes. Times use America/Chicago.
3. Generate a preview. Leave the target blank for a full fixed-team round
   robin. Enter a target for a partial round robin or Individual Scramble.
   Reuse a seed to reproduce the pairings. The first match starts at least
   five minutes after preview generation. A preview reports any unplaced
   matches. Add courts or time, or adjust the target and generate a new preview.
4. Publish a complete preview. Publication rechecks the roster, rules, sessions,
   and committed bookings. Confirmed players see their matches on the event
   page. A separately authorized spectator sees the published schedule.
5. Open **Move match** for an upcoming match to choose a different session,
   court, or time. Add a replacement session if needed. Move its matches before
   editing or cancelling a session with bookings.

Scheduling migrations install PostgreSQL's `btree_gist` extension for the
no-overlap constraints. The local Compose database role can run this migration.
Session windows are entered individually. Schedule generation uses a bounded
search and can leave matches unplaced in crowded windows.

### Record scores and review standings

1. Before publishing, choose **Staff only** or **Players with opposing-side
   verification** in event settings. Set the target, win-by margin, optional
   cap, and series. Regenerate previews created before the scoring migration.
2. Staff open **Match score** from the published schedule. A player can submit
   scores for their own published match after its scheduled start when player
   verification is enabled. A verified player on the opposite side can confirm
   or dispute that exact submission.
3. Staff can review pending or disputed results, record forfeits or cancellations,
   and correct confirmed results. Corrections and overrides require a reason.
   Earlier versions remain visible in staff submission history.
4. Open **Official standings** from the event schedule. Spectators and enrolled
   players can refresh the official results and download standings or per-game
   score CSVs within their event access. Pending and disputed scores are excluded.

Supported series are one game, best of three, and best of five. Timed games and
even fixed-game series require facility rules before they can be enabled.

### Close and archive an event

From the event page, choose **Complete event** after every published match
has an official outcome. Bracket and hybrid events also need a finished
bracket. A completed event is read-only. Staff can reopen it with a recorded
reason, or the owner can archive it. Open **Archived events** on the
**Leagues and events** page to find the preserved schedule, score history,
and standings. Existing spectator access continues until its code is revoked.

### Publish playoffs

1. Choose a standalone bracket or hybrid event with fixed teams. Confirm all
   teams and configure enough sessions for the opening matches.
2. From **Manage schedule**, open **Set up playoffs**. For standalone events,
   assign every seed or supply a random seed for repeatable placement. For
   hybrid events, finalize the round-robin results and enter the number of
   advancing teams. If the cutoff is tied, choose the tied teams that advance
   and record the reason.
3. Review the seeded bracket and publish. Byes advance without a score.
   Official results advance teams into the next round and schedule the match
   when a court is available. A third-place match is optional with four or
   more teams.
4. If a ready match has no court or time, add a session in **Manage schedule**,
   then select **Schedule ready matches** on the bracket. Players and authorized
   spectators can follow the published bracket from the event page.

Hybrid qualification uses the event's overall round-robin standings. Round-robin
corrections update those standings while published playoff seeds stay fixed.
A playoff correction can change a future matchup. If that matchup has started
or has a recorded submission, staff must leave the advancement unchanged.
Individual Scramble playoffs require a facility-approved fixed pairing rule.

`docker compose down` stops the local database without deleting its data. Avoid `docker compose down
-v` unless you deliberately want to permanently delete the local database volume.

### Reuse or import a roster

- **Duplicate event** opens a new draft with editable settings. Select the
  confirmed players to reuse and optionally copy complete teams when the
  division and pairing mode agree. Enter a session date shift to copy future
  windows and active courts. Issue fresh access codes for the new event.
- **Import roster CSV** accepts UTF-8 CSV with a name column and optional email
  and phone columns. Map different headings on upload. Review every row and
  confirm the import within ten minutes. The full import is revalidated before
  saving. Existing profiles are reused only when a unique email and name
  match. Resolve ambiguous rows in the directory first.
- **Merge duplicate profiles** retires an unused duplicate after staff record
  a reason. Profiles with sign-in, claim, or competition history remain
  separate. Roster CSVs include private contacts and are available to staff.
  Published court schedules, official scores, and standings have scoped
  public exports and print-friendly views.
- On a score-entry page, an interruption keeps game inputs in that browser tab.
  Reconnect and submit explicitly. A saved-result message appears after the
  server accepts it.

See [Operations](docs/OPERATIONS.md) for the environment reference, release
checks, recovery, and rollback.

## Tests and checks

Use the PostgreSQL service above, then run:

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
npm run build
```

Tests use synthetic data only. Do not put production credentials or personal data in fixtures,
logs, screenshots, or local demo data.

## Configuration and operations

Environment variables are listed in `.env.example`. `.env` is ignored by Git. Production secrets,
database URLs, allowed hosts, trusted origins, HTTPS, static asset build settings, backups, restore,
and deployment configuration must be configured separately; the example values are never production
defaults. No production service has been provisioned and no production migration should be applied
without approval.

Production settings expect a trusted HTTPS-terminating reverse proxy that overwrites
`X-Forwarded-Proto`; HSTS is enabled for one year by default and can be set with
`DJANGO_SECURE_HSTS_SECONDS` after confirming the host is HTTPS-only.
