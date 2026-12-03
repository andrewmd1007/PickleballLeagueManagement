# Waco Regional Pickleball — Implementation Plan

**Status:** Phases 1 through 6 implemented and verified locally. Facility pilot pending.  
**Specification:** [`PRODUCT_SPEC.md`](PRODUCT_SPEC.md), version 1.1  
**Scope constraint:** Only explicitly approved phases may be implemented. Facility pilot and live release require separate approval. Deployment, production migrations, and paid-resource provisioning remain unauthorized without separate approval.

## 1. Product and delivery approach

Deliver a responsive, persistent league/tournament management system for one facility as a Django/PostgreSQL modular monolith. Use server-rendered Django templates, Tailwind CSS, and HTMX to keep the application maintainable and avoid a separate SPA/API service unless later evidence requires one. Competition rules, scheduling, scoring, standings, and bracket advancement are domain logic with automated tests, not UI-only behavior.

Build in the six phases required by the product specification. Each phase must leave a usable, migrated, tested application and must pass its gate before work expands to the next phase. No mock buttons, hardcoded results, or demo-only substitutes count as completed features. Demo fixtures are synthetic and isolated from production.

## 2. Proposed architecture

### 2.1 Application shape

- **Web/UI layer:** Django views, forms, templates, accessible Tailwind components, and small HTMX interactions. Keep business decisions out of templates.
- **Domain/application layer:** focused services for identity/permissions, event lifecycle, registration, schedule generation/validation, score validation/verification, standings, bracket progression, exports, and audit recording.
- **Persistence layer:** Django ORM and migrations on PostgreSQL. Use database constraints for uniqueness and invariants, transactions for multi-record changes, and row-level locking/optimistic version checks for contested writes.
- **Background work:** Start synchronously for bounded operations. If schedule generation or email delivery proves too slow, introduce a maintained task queue in a later approved change; do not add one preemptively.
- **Presentation access:** distinct authenticated participant pages and token-authorized, read-only spectator pages. Spectator responses expose only published, explicitly public fields for the authorized event.
- **Deployment:** intended Render web service plus managed PostgreSQL, after cost/operations approval. Keep configuration in environment variables and document backups, restore, health checks, and rollback.

### 2.2 Suggested Django app boundaries

Use a compact modular monolith. Final names can follow the scaffold, but responsibilities should remain explicit:

1. **accounts / organizations:** custom user model, organization, memberships, staff invitations, authentication and organization-scoped permissions.
2. **people:** player directory, linked player identity, registration/claim workflows, contact privacy, and historical display snapshots.
3. **venues:** courts, labels, availability, sessions, and session-court windows.
4. **competitions:** leagues, events, rules snapshots, lifecycle, registrations, teams, team membership, templates, and access grants/tokens.
5. **scheduling:** pure/testable pairing generators plus application services to validate/persist schedule versions, court reservations, and rescheduling.
6. **results:** matches, sides, participant snapshots, games, submissions, verifications/disputes, official result versions, standings, and brackets/phases.
7. **audit / reporting:** append-oriented audit events, permission-aware CSV/print views, and operational exports.

These are logical boundaries, not a requirement to create one Django app per bullet if that would add unnecessary complexity.

### 2.3 Data relationships and integrity

All records are organization-scoped directly or through an organization-owned parent. Use opaque UUID identifiers, foreign keys, timestamps, explicit status fields, and restrictive deletion policies for competition history. Mutable profile data must not rewrite a past match's identity or score.

```text
Organization
 ├── Membership ── User (custom auth model)
 ├── Player ────── optional linked User
 ├── Court
 ├── League ── Event (league nullable for a standalone event)
 ├── EventTemplate
 └── Event
      ├── Registration ── Player
      ├── Team ── TeamMember ── Player
      ├── Session ── SessionCourt ── Court
      ├── AccessToken / ClaimInvitation (purpose-scoped, hashed secret)
      ├── ScheduleVersion
      │    └── Phase / Pool ── Match
      │                    ├── MatchSide ── optional Team
      │                    │      └── MatchParticipant (player and historical display snapshot)
      │                    ├── bracket source/destination links
      │                    └── ScoreSubmission (versioned)
      │                          ├── GameScore (per game)
      │                          └── ScoreVerification / Dispute
      └── AuditLog
```

**Important relationship rules**

- `Membership` uniquely relates one user to one organization and carries role/status. Prevent deactivation/removal of the final active owner transactionally.
- `Player` is an organization directory identity; an optional linked account is not proof of permission to claim an existing roster entry. Claims require approval or a private, single-use invitation.
- `Registration` is unique per event/player. `TeamMember` is unique for active membership in an event team; application and database validation prevent duplicate enrollment, invalid team size, or an active player on multiple teams in one event.
- Rules are stored as a validated event configuration/version snapshot. A schedule and each match retain the configuration relevant when generated, so later setting edits cannot silently rewrite competition history.
- Session courts represent selected actual courts and their time windows. A published reservation must not overlap another published reservation at the organization; player overlap across events must also be prevented at publication/rescheduling.
- A `ScheduleVersion` records deterministic seed/configuration and has at most one active published version per event. Preserve superseded versions for audit as appropriate.
- A match records its phase/session/schedule version, two sides, participants at play time, planned court/time, state, and bracket links. A player can appear at most once in a match.
- Score submissions are immutable versions. A confirmation/dispute refers to the exact submission version. Only a confirmed/adjudicated official result contributes to derived standings or bracket advancement.
- Standings are derived from official results. A cache may be added after measurement, but it must be rebuildable and invalidated on every result/rules correction.
- Tokens are purpose-scoped (player, spectator, claim, invitation), cryptographically random, stored hashed when one-time redemption is sufficient, rate-limited, revocable, and never shared across privilege classes.
- Audit entries capture actor, action, entity, timestamp, reason, and suitable before/after fields for high-impact actions; do not place secrets or unnecessary private data in audit payloads.

### 2.4 Scheduling and publication transaction

Keep pairing generation deterministic and separate from persistence. A preview includes completeness, byes/rests, repeats, court usage, estimated duration, and diagnostics. On publication or rescheduling, revalidate roster, schedule version, session/court availability, cross-event court reservations, player conflicts, minimum rest, and bracket dependencies inside a transaction with database locking/constraint protection. Persist and publish only a fully valid schedule. A timeout is a generation failure/unknown, not proof that no solution exists.

## 3. Development phases and review gates

### Phase 1 — Foundation

**Scope:** Inspect/establish project structure; pin compatible dependencies; local PostgreSQL configuration; custom user model before the first migration; organization and role membership; courts and player directory; secure staff authentication/invitation foundation; responsive base layout; isolated synthetic demo data; environment template; README; permission tests.

**Key outcomes:** reproducible local setup, migrations, organization scoping, role-checked staff UI, no secrets committed, database-backed courts/players.

**Tests/gate:** migrations apply from an empty PostgreSQL database; auth and membership permissions are enforced server-side; cross-organization reads/writes fail; final active owner cannot be removed; demo fixtures are synthetic; base pages meet initial mobile/accessibility checks. Review the Phase 2 scope before starting it.

### Phase 2 — Event administration and access

**Scope:** leagues/seasons, event lifecycle and draft wizard, rule snapshots, registration modes/capacity/waitlist/approval, fixed teams and individual entries, directory reuse, claim approval, templates, participant/spectator codes and QR, role-specific navigation, event access controls.

**Tests/gate:** draft persistence; no unpublished leakage; duplicate enrollment/claim prevention; post-close registration rejected; spectator tokens are read-only and event-scoped; token rotation/revocation applies on the next authorization check; CSV import preview/validation if included in this phase's approved slice. No schedule generation beyond preview scaffolding.

### Phase 3 — Competition scheduling

**Scope:** full/partial fixed-team round robin; Team Scramble; individual scramble; seeded/random bracket pairing where schedule-ready; sessions and actual courts; deterministic preview; conflict/rest/availability validation; publish/edit/reschedule and safe schedule-version handling.

**Tests/gate:** all round-robin and scramble acceptance cases; selected-court-only allocation; no court/player overlap within or across events; publication race/concurrency tests on PostgreSQL; impossible/timeout diagnostics; no partial or invalid published schedule.

### Phase 4 — Scores and standings

**Scope:** score entry; game/rules validation; admin-only and opposing-side player confirmation modes; disputes/resolution; versioned corrections and audit; forfeits/cancellations; derived rankings; visible refresh/polling; permission-aware exports and print views.

**Tests/gate:** scoring/verification/authorization race tests; only confirmed/adjudicated results affect official standings; specified 11/15/21, win-by-two, cap and best-of-three behavior; ranking order/tie rank/individual-vs-team accounting; stale submissions, idempotency, correction history, and dispute resolution.

### Phase 5 — Playoffs

**Scope:** bracket representation and progression, byes, seeded entry, hybrid qualification/locking, tie resolution, third-place option, fixed playoff pairs after individual scramble only with explicit approved pairing policy, safe correction handling after downstream play.

**Tests/gate:** six-team/eight-slot bracket, no scored bye, single champion, pool qualification and cutoff tie behavior, downstream mutation protections, separate qualifying and playoff standings.

### Phase 6 — Efficiency, accessibility, and production hardening

**Scope:** event duplication and selective roster reuse, date shifting and compatibility review, directory duplicate merge safeguards, CSV exports/imports, responsive and accessibility polish, performance/reliability/security acceptance, deployment/backup/restore/rollback documentation, facility pilot review.

**Tests/gate:** duplicate produces new IDs/tokens and no results/history; mobile at 360 px, keyboard/reduced motion and accessible validation; specified 128-participant/16-court/concurrent-viewer target measured; restore procedure exercised in nonproduction; all required acceptance tests run and results recorded; no mock controls; no production launch or paid provisioning without approval.

## 4. Dependencies and implementation choices to validate

### Core/runtime

- Python 3.13 and Django 5.2 LTS (pinned to 5.2.20 at Phase 1 setup).
- PostgreSQL 17 (local Docker development and integration tests), Django's PostgreSQL driver (`psycopg`), and pinned Python/npm dependency manifests/lock.
- Django forms, templates, sessions, CSRF, ORM and migrations as the baseline; no separate REST framework unless a demonstrated client need exists.
- Tailwind CSS 4.3.5 build tooling and HTMX 2.0.11 assets; compile and serve local static assets rather than relying on a runtime CDN.
- Maintained QR code generation library; tokens remain server-authorized and QR payloads contain no private information.
- Phase 1 uses Django's maintained built-in password authentication for staff accounts. Select a maintained passwordless/verified-email package and provider before implementing player login; do not hand-roll authentication cryptography.
- Optional email backend/provider only if approved for invitations/passwordless links; no SMS, payments, DUPR, or AI runtime dependency in v1.

### Hosting and operations

- Render web service and managed PostgreSQL are proposed, subject to client approval of budget and operational ownership.
- Environment variables for `SECRET_KEY`, database URL, allowed hosts, trusted origins, email provider credentials, and deployment settings. No real values in repository.
- A production-grade static asset strategy, HTTPS, secure cookies, health checks, logging/monitoring, database backup schedule, restoration procedure, and migration rollback/recovery plan.
- GitHub private repository/version control is intended; this workspace currently has no Git repository. Repository initialization/remote setup is deferred until the plan and project setup are approved.

## 5. Technical challenges and risk controls

1. **Cross-event double booking:** ordinary application-level checks race. Serialize publication/rescheduling in PostgreSQL transactions and add appropriate constraints/locking; test concurrent attempts against PostgreSQL.
2. **Individual scramble combinatorics:** even appearances are not sufficient for a feasible schedule. Bound search time, make generation reproducible, report actual diagnostic limits/repeats/byes, and never mislabel timeout as proof of impossibility.
3. **Partial round robin fairness:** equal appearance constraints can fail for odd products. Validate mathematically; require explicit acceptance of unequal schedules/rematches rather than silently omitting players.
4. **Rules breadth:** fixed series, best-of-N, timed play, hard caps, draws, tie-breaks and eligibility policies interact. Persist explicit snapshots; disable an unimplemented option; resolve rules before publication.
5. **Score integrity and brackets:** corrections can invalidate qualification or downstream matches. Keep immutable result versions/audit and block unsafe automatic propagation after downstream play starts.
6. **Identity and privacy:** access codes do not prove player identity. Separate player/spectator tokens, authenticated claims, event scoping, private contact data, public display names, and revocation checks.
7. **Authentication/provider decision:** passwordless email relies on reliable delivery and verified redirect configuration. Select a maintained package/provider and document local development behavior before promising account flows.
8. **Competition history vs profile changes:** snapshot participant display identity and actual participants on a match so a profile rename/substitution cannot rewrite past results.
9. **UX scope:** event wizard, schedule editing, public views, player workflows, court board and CSV workflows are substantial. Deliver them phase-by-phase; do not use inert placeholder controls.
10. **Deployment/recovery:** production migrations and data recovery can be destructive. Test backup/restore and deployment rollback outside production; require approval before provisioning or applying production changes.
11. **Accessibility/performance:** Tailwind does not guarantee accessibility. Test semantic HTML, keyboard/focus, touch sizes, reduced motion, pagination/query behavior and the stated load target.

## 6. Conflicts, assumptions, and decisions requiring validation

### Resolved by the specification

- Team Scramble means fixed partners with rotating opponents; Individual Scramble rotates both partners and opponents.
- Registration supports both self-service and administrator-managed paths.
- Official standings order is wins descending, losses ascending, points scored descending, then point differential descending; exact ties share rank.
- Configurable scoring includes 11, 15, 21, win-by-two, best-of-three, and default one game to 11.
- Payments are out of scope for v1; DUPR integration is excluded.

### Proposed defaults, not client-confirmed policy

- One Django modular monolith; Django LTS, PostgreSQL, templates, Tailwind, HTMX and Render are implementation recommendations.
- Facility timezone `America/Chicago`; 20-minute one-game estimate, 5-minute turnover, no default mandatory rest.
- Default score is one game to 11, win by two, no cap. Timed formats remain disabled until a policy is approved and implemented.
- Fixed doubles is default for Men's/Women's/Mixed; mixed eligibility and gender rules are configurable, manually reviewable, and must not be inferred from names/photos.
- Passwordless verified email is proposed; authentication package/provider and player claim process need selection.
- Pure rotating-partner elimination bracket is unsupported by default; any fixed-pair playoff after Individual Scramble requires explicit admin-approved pairing rules.
- Spectators see approved display names and confirmed results by default; pending results are hidden.
- Single elimination is the initial bracket format; double elimination is deferred unless requested.
- Performance targets (128 players, 16 courts, 100 read-only viewers) are targets for measurement, not guaranteed capacity.

### High-impact policy questions before live operation

- Confirm tie policy for fixed even-game series, timed games, hard caps and score exceptions.
- Confirm actual court labels, session hours, availability and minimum rest requirements.
- Confirm roster claim approval, partner selection, late arrival, no-show, substitution, withdrawal, forfeits and eligibility rules.
- Confirm public display-name policy, minors/privacy policy, retention/anonymization requirements and privacy notice.
- Confirm whether Individual Scramble playoffs are needed and which fixed-pairing rule to use.
- Confirm hosting budget, email provider, branding/logo rights and operations/backup ownership.

These questions do not block planning or the Phase 1 foundation, but rules that affect a published event must be resolved/configurable before that event is published.

## 7. Testing, security, and quality standards

- **Unit tests:** deterministic scoring/ranking/bracket/pairing functions, input validation, tie ordering and edge conditions.
- **PostgreSQL integration tests:** uniqueness/constraints, transactional result submission, publication/rescheduling conflicts, locking races and stale-version behavior.
- **Django request/permission tests:** every role and organization boundary, player self/other match access, event-scoped spectator read-only access, claims, revoked staff, and token revocation.
- **Journey/end-to-end tests:** staff event creation through publication, participant registration and score verification, spectator read-only results, dispute/correction, duplicate event and bracket completion.
- **UI/accessibility checks:** 360 px responsive layout, keyboard/focus, labels/error association, reduced motion, contrast and minimum touch target review; test common target browsers before launch.
- **Security controls:** Django CSRF and safe session configuration, HTTPS/secure cookies in production, output escaping, parameterized ORM use, safe redirects, rate limits for authentication/code redemption, hashed random tokens, least privilege, scoped authorization, privacy-aware logs, audit trails, dependency updates and safe secret management.
- **Reliability:** idempotent writes, explicit retry/stale-conflict responses, no false success on failed persistence, backups and tested restore, error/health monitoring, migration and rollback guidance.
- **Data controls:** synthetic fixtures only in tests/demo; no production credentials/data in source, logs, screenshots or test artifacts.
- **Release criterion:** all applicable acceptance tests in Section 16 of the product specification pass, failures/limitations are documented, and no incomplete control is presented as working.

## 8. Phase approval and gates

Phase 1 is approved and complete. Before each subsequent phase, present its implementation slice, including files/modules, migrations, dependencies, tests, and blockers for product-owner review. Do not start a later phase until approved. Follow the gates in Section 3 and the specification's phase order. Production deployment, production migrations, and paid services need separate explicit approval.

### Phase 2 implementation slice — approved

Product owner approved this implementation slice before coding began.

- **New app and migration:** add `competitions` with organization-scoped `League`, `Event`, `Registration`, `Team`/`TeamMember`, `EventTemplate`, and purpose-scoped `AccessToken` / single-use invitation records. Use UUIDs, status/unique constraints and validated settings snapshots. Add only event lifecycle states that can be enforced in this phase; do not mark events scheduled or completed before those workflows exist.
- **Accounts and sign-in:** add pinned `django-allauth==65.23.0` for email-code sign-in and mandatory email verification (supported in current allauth configuration docs). Keep the existing password-based staff login separate. In development, deliver auth/invitation emails through Django's console backend; configure generic SMTP solely by environment variables for a later client-selected provider. No vendor account or credentials are provisioned.
- **QR/access tokens:** add pinned `qrcode==8.2` and render SVG QR codes. Generate independent, unguessable player and spectator codes, store only secret hashes, and provide explicit rotation/revocation. Put the QR secret in a URL fragment, exchange it through a CSRF-protected POST, and retain only the token record ID in the server session; validate active purpose/event scope on each access so revocation takes effect. Never grant identity/admin rights from an event code.
- **Business services:** implement audited/transactional event state changes, registration mode/capacity/approval/waitlist and duplicate prevention, team formation/partner approval, existing-roster claim approval or single-use claim invite, owner-authorized staff invitations/revocation, template creation, and token issuance/revocation. Keep event rules in validated snapshots; do not create schedules or match rows in this phase.
- **Routes/UI:** add staff event/league draft and registration management pages, an authenticated participant join/claim flow, separate read-only spectator access and views, access-code/QR management, allauth templates, and owner-only staff invitation management. Keep draft/private data out of spectator payloads. Scope queries by active organization membership or the specific spectator grant.
- **Expected files:** `competitions/{apps.py,models.py,services.py,forms.py,views.py,urls.py,admin.py}`, its initial migration and focused tests; updates under `accounts/` for allauth settings, staff invitation services/tests/admin; new templates under `competitions/templates/` and `templates/account/`; URL/settings/environment changes in `pickleball_league/`; dependency pins in `requirements.txt`; and setup/auth documentation in `README.md` and this plan.
- **Focused PostgreSQL tests:** draft persistence and lifecycle guards; closed registration, capacity/waitlist and duplicate enrollment; team size/member uniqueness; invite/claim approval, single use and cross-account rejection; owner-only staff invites and revoked access; allauth email-code/verification flow with captured test email; distinct player/spectator token purposes, invalid/rotated/revoked tokens, event-only spectator access and read-only enforcement; privacy fields excluded; organization isolation; QR output contains only the intended access link. Validate migrations, `manage.py check`, all tests, frontend build, static collection, and a 360 px browser journey.
- **Explicitly deferred:** schedule generation/publication, sessions/court reservation, scores/standings/brackets, CSV import/export, external email vendor setup, and production deployment.

## 9. Current checkpoint

**Checkpoint date:** 2026-12-02  
**Phase:** 2 — Event administration and access (in progress; paused)

- Added the initial Django project, custom UUID/email user model, organization and role memberships, player/court directories, login and staff pages, environment/dependency manifests, PostgreSQL Compose service, Tailwind/HTMX build, README, and synthetic demo/bootstrap commands.
- Generated the initial migrations with the custom user model included in the first migration.
- Python environment: Python 3.13 virtual environment at `.venv`; selected dependencies are pinned in `requirements.txt` and `package-lock.json`.
- Local Node.js LTS and Docker Desktop are installed/available. PostgreSQL 17 was started for validation and stopped afterward without deleting its data volume.
- Tailwind/HTMX assets build successfully; production static collection succeeds.
- Django production settings include secure cookies, HTTPS redirect, trusted-proxy HTTPS detection, and one-year HSTS. `check --deploy` retains only the HSTS subdomain/preload warnings; these are intentionally disabled pending confirmation of the facility's domain policy.
- The local HTTP smoke test returned 200 for landing/login and CSS/HTMX assets, and redirected unauthenticated staff access to login. Browser checks at 360 px found no horizontal overflow; keyboard focus was visible, form labels were associated, and input/button controls were at least 44 px high.

**Validation recorded**

| Command/check | Result |
| --- | --- |
| `python manage.py migrate --noinput` | Initial migrations applied to PostgreSQL 17, including the custom user model in `accounts.0001_initial`. |
| `python manage.py makemigrations --check --dry-run` | No changes detected. |
| `python manage.py check` | No issues. |
| `python manage.py test` | 17 tests passed against PostgreSQL. |
| `npm run build` | Tailwind CSS and HTMX asset build passed. |
| `npm audit --audit-level=high` | 0 vulnerabilities. |
| `python manage.py collectstatic --clear --noinput --verbosity 0` | Production static collection succeeded. |
| `python manage.py check --deploy` | No errors; two advisory warnings remain because HSTS subdomains and browser preload are intentionally disabled pending domain-policy confirmation. |
| Local HTTP / browser checks | Landing/login and assets returned 200; staff redirect verified; 360 px, focus, labels, and control sizes passed. |

Phase 1 gate was met for foundation, organization scoping, directory persistence, staff authorization, and the local PostgreSQL workflow. Phase 2 completion is tracked separately below.

**Next step:** Resume Phase 2 from the checkpoint below. Do not begin scheduling in Phase 2.

### Original Phase 2 checkpoint

- Phase 2 scope and the detailed implementation slice were approved before coding.
- Added and installed pinned dependencies `django-allauth==65.23.0` and `qrcode==8.2`; settings now configure email-code login, mandatory verification, console email in development, and SMTP environment settings outside development.
- Started `competitions` models, services, forms, views, and URL routes for leagues/events, registration, teams, claims, access tokens, template snapshots, and rate-limit buckets.
- Started service-backed staff invitations/revocation in `accounts`, plus staff/claim invitation pages.
- **Not complete:** competition page templates and event navigation, the QR/access-code exchange journey, remaining claim/team invitation UX, focused Phase 2 tests, README updates for email auth, and final security/accessibility validation.
- The generated `accounts.0002` and `competitions.0001` migrations are stale: model changes were made after generation. Regenerate and review migrations before applying them.
- `manage.py check` passed before the latest model/view changes. No tests or Pylance syntax checks have been run against the current Phase 2 working tree; do not treat it as verified.
- PostgreSQL was stopped for this checkpoint. Its local Docker volume remains intact. No application server is running.

**Resume sequence**

1. Restart PostgreSQL with `docker compose --env-file .env.example up -d db`.
2. Inspect the partial Phase 2 files, run Pylance syntax checks, regenerate/review migrations, and run Django system checks.
3. Finish the approved UI flows and direct server-side authorization tests; then run the focused PostgreSQL test suite, npm audit/build, static collection, and browser smoke tests.
4. Mark Phase 2 complete only after its gate in Section 3 passes. Do not start Phase 3 without separate review.

### Current Phase 2 verification

The workspace already contained the competition templates and navigation, manual
and QR code redemption, registration and invitations, README guidance, and 24
Phase 2 tests. The existing competition and accounts migrations match the models.

Added the missing `core.0001_initial` migration for `AuditLog`. Creating a fresh
PostgreSQL test database had failed because the audit table referenced the
organization table before its migration ran. Event status, registration review,
access-code issuance and revocation, player claim review, and staff invitation
and revocation services now record audit history within their transactions.

Phase 2 acceptance passed on December 2, 2026. Staff can save basic event details
as a draft and continue to rules, registration, and roster setup. League editing
covers name and dates. Skill level is set at creation to preserve the relationship
between leagues and their division events. Archiving preserves linked event
history and requires active events to be cancelled or archived first.

- `python manage.py test` passed all 43 tests against fresh PostgreSQL 17. Coverage
  includes draft persistence, organization scoping, roster and claim rules,
  closing registration, and event-scoped access and revocation.
- `python manage.py check` reported no issues, and
  `python manage.py makemigrations --check --dry-run` found no changes.
- `npm run build` and `python manage.py collectstatic --noinput --verbosity 0`
  passed. `npm audit --audit-level=high` reported zero vulnerabilities.
- Playwright with headless Edge at 360 px passed staff sign-in, league editing,
  draft creation, opening registration, SVG QR download, player QR redemption,
  one-time email sign-in with a synthetic verified account, confirmed
  registration, spectator QR redemption, and denial after revocation on refresh.
  The tested screens fit the viewport, and keyboard focus was visible on sign-in.
- Production email delivery, full cross-browser accessibility review, and
  schedule, scoring, and playoff workflows remain in their planned phases.

Phase checklist:

- [x] Product specification reviewed and architecture/implementation plan approved.
- [x] Phase 1 — Foundation.
- [x] Phase 2 — Event administration and access.
- [x] Phase 3 — Competition scheduling.
- [x] Phase 4 — Scores and standings.
- [x] Phase 5 — Playoffs.
- [x] Phase 6 — Local efficiency, accessibility, and production hardening checks.

### Phase 3 approved implementation slice

- Add session windows and selected court availability under `venues`. Add a
  `scheduling` module for round-robin and Scramble pairing, time and court
  allocation, preview diagnostics, and publication and rescheduling services.
- Add PostgreSQL migrations for sessions, schedule versions, matches, sides,
  participant snapshots, and committed court/player bookings. Retain historical
  versions. Serialize conflicting publication and rescheduling operations and
  prevent overlapping committed bookings at the database boundary.
- Add scoped staff pages for session setup, deterministic preview with a saved
  seed, publication, and unplayed-match edits. Add published schedule views for
  enrolled players and authorized spectators.
- Verify the specified 8-team and 5-team full round robins, 6-team partial round
  robin, impossible equal targets, and 10-player Scramble. Test selected courts,
  turnovers, rest, cross-event conflicts, stale previews, permission boundaries,
  and concurrent publication against PostgreSQL. No additional Python or
  frontend dependency is planned. Confirm B-tree/GiST extension availability in
  development before implementing any exclusion constraints.
- Prepare format validation and scheduling foundations for bracket-capable
  events. Bracket advancement and hybrid qualification follow the product
  specification's later phase order. The product owner approved this slice before implementation.

### Phase 3 acceptance

Staff set up session windows and select facility courts, generate deterministic
previews, publish validated schedules, and move upcoming matches with an audit
trail. Confirmed players see their matches. Authorized spectators see the
published schedule. Staff may create replacement sessions after publication.
Sessions with committed matches require those matches to be moved before editing
or cancelling the session.

- `python manage.py test` passed all 55 tests on a fresh PostgreSQL 17 database.
  Scheduling tests cover full and partial round robin, balanced seeded Scramble,
  impossible targets, selected courts, turnover, rest, stale and incomplete
  previews, direct PostgreSQL exclusion constraints, concurrent publication,
  cross-event player bookings, and access to published schedules.
- `python manage.py check` reported no issues, and
  `python manage.py makemigrations --check --dry-run` found no changes.
  `python manage.py migrate --noinput` applied the local scheduling migrations,
  including `btree_gist`, successfully.
- `npm run build` and production-mode
  `python manage.py collectstatic --noinput --verbosity 0` passed.
- Playwright with headless Edge at 360 px verified session setup, private
  previews, publication, spectator refresh, and a court/time change.
- Known limits: staff enter session windows individually and move upcoming
  matches individually. Bounded allocation can leave matches unplaced in
  crowded windows, in which case publication is blocked. Hybrid schedules
  cover their round robin stage. Full bracket scheduling and advancement
  are planned for Phase 5. No deployment or production migration was run.

### Phase 4 approved implementation slice

- Add a results module with migrations for a stable fixture identity across
  schedule revisions, immutable score submissions and game scores, and the
  official result reference. Preserve participant snapshots when publishing
  revisions. Prevent edits to matches with confirmed results.
- Add score validation for the supported targets, win-by margins, and match
  series. Support staff entry, participant submission, opposing-side
  verification or dispute, and audited staff corrections. Lock writes and
  reject stale actions against superseded submissions.
- Build standings from official results and add authorized score and standings
  views using the existing player, staff, and spectator entry points.
- Verify scoring edge cases, opposing-side authorization, concurrent writes,
  corrections, scope, and official ranking order on PostgreSQL. No new
  dependencies were needed. The product owner approved this slice before implementation.

### Phase 4 acceptance

Staff can record scores, resolve disputes, enter forfeits or cancellations, and
correct official results with recorded reasons. In the player verification
mode, an opposing participant can confirm or dispute the exact submission.
Standings and CSV exports use only official results. Staff can inspect earlier
submission versions and see pending and disputed scores on the schedule.

- `python manage.py test` passed all 65 tests on fresh PostgreSQL 17. Coverage
  includes legal win margins and caps, best-of series, staff adjudication,
  authorization, simultaneous opposing submissions, stale reviews, immutable
  revisions, ranking and ties, forfeits, cancellations, and public privacy.
- `python manage.py check` reported no issues.
  `python manage.py makemigrations --check --dry-run` found no changes, and
  `python manage.py migrate --noinput` applied the local migrations.
  A disposable PostgreSQL backfill check confirmed that old published revisions
  share one fixture identity and that an unpublished preview stays separate.
- `npm run build`, `node --check static/js/score-preview.js`, and production-mode
  `python manage.py collectstatic --noinput --verbosity 0` passed.
- Playwright with headless Edge at 360 px verified player input and winner
  preview, opposing-side confirmation, spectator visibility, standings, and a
  staff correction with preserved history.
- Existing events default to staff-only scoring. Regenerate pre-upgrade
  unpublished previews to include the score settings. Supported series are one
  game, best of three, and best of five. Timed games and even fixed series await
  a facility policy. Scores and standings refresh on request.

### Phase 5 approved implementation slice

- Add bracket stages, seed assignments, bracket slots, dependency links, and
  qualification snapshots. Use stable fixture identities for played matches.
  Support fixed-team single elimination with seeded or random placement,
  automatic unscored byes, and an optional third-place match.
- Add hybrid qualification from final official round-robin standings. Show a
  seed preview, require an audited resolution of exact cutoff ties, and freeze
  the qualification snapshot on publication. Keep playoff results distinct
  from qualifying standings.
- Use existing court and player booking safeguards for playoff schedules.
  Advance only on official results and block automatic participant changes
  when a downstream match has started or has a recorded result.
- Add staff, player, and spectator bracket views using the existing access
  checks. Verify six-team advancement, byes, qualification, correction guards,
  and concurrent advancement in PostgreSQL. Individual Scramble playoffs
  require a facility-approved fixed playoff pairing rule. No additional
  dependency was needed. The product owner approved this slice before implementation.

### Phase 5 acceptance

Staff can preview and publish seeded or repeatably randomized fixed-team
brackets, with unscored byes and an optional third-place match. Hybrid events
freeze the selected qualifiers after the round-robin results are official.
Exact cutoff ties require a recorded decision. Official scores advance teams,
and ready matches reserve courts when space is available. Staff may add a
session and schedule ready matches when capacity is short.

- `python manage.py test` passed all 75 tests on fresh PostgreSQL 17. Coverage
  includes a six-team bracket with five scored matches and two unscored byes,
  qualification ties, pending results, third place, dependent-match timing,
  court availability, stale score forms, correction guards, and simultaneous
  semifinal results.
- `python manage.py migrate --noinput` applied the local playoff migration.
  `python manage.py check` reported no issues and
  `python manage.py makemigrations --check --dry-run` found no changes.
- `npm run build` and production-mode
  `python manage.py collectstatic --noinput --verbosity 0` passed.
- Playwright with headless Edge at 360 px verified seed preview, bracket
  publication, result-driven advancement, and the authorized spectator
  champion and runner-up view.
- Hybrid qualification uses one overall round-robin table. Later-round court
  times are assigned when both teams are known. Round-robin corrections
  update standings while the published qualifiers stay fixed. Individual
  Scramble playoffs require an approved fixed pairing policy.

### Phase 6 approved implementation slice

- Add organization-scoped event duplication with optional roster reuse and
  fresh access codes. Add CSV roster import with preview, validation, duplicate
  handling, and audited confirmation. Finish the remaining approved exports.
- Run the product's responsive, accessibility, permission, and load checks
  with synthetic data, including the 128-player, 16-court, and concurrent
  spectator target. Address measured bottlenecks and usability failures.
- Document environment setup, operational checks, backup, restore, and rollback.
  Exercise restoration on disposable PostgreSQL. Record unresolved live-event
  policies and the measured readiness limits.
- Keep Render provisioning, production migrations, production data, and public
  launch subject to separate approval. The product owner approved this development slice.

### Phase 6 local acceptance

Staff can duplicate events with selected confirmed players, compatible
complete teams, and shifted sessions. New drafts receive newly issued
access codes. CSV roster imports support column mapping, staged validation,
and atomic confirmation. Directory cleanup retires unused duplicates after
an audited decision. Staff roster exports preserve access restrictions.
Published court schedules, scores, standings, and QR pages support printing
or scoped downloads as applicable.

| Verification | Actual result |
| --- | --- |
| `python manage.py test` | All 84 tests passed on fresh PostgreSQL 17, including import, duplication, directory history, scoped exports, readiness, and repeatable demo competitions. |
| `python manage.py check`, `python manage.py makemigrations --check --dry-run`, `python manage.py migrate --noinput` | No system or migration changes. The local database is current. |
| `python -m pip check`, `npm run build`, `node --check static/js/score-preview.js`, `node --check static/js/print-page.js`, `npm audit --audit-level=high`, `python manage.py collectstatic --noinput --verbosity 0` | Passed. The npm audit reported zero vulnerabilities. Static collection used production settings. |
| `python manage.py check --deploy` | Two warnings remain for HSTS subdomains and preload. Both settings await the facility's domain policy. |
| Playwright in Edge and WebKit at 360 and 1,280 px | CSV validation and import, selective duplication, labeled controls, keyboard focus, reduced motion, print layout, and schedule CSV download passed. |
| Playwright in Chrome at 360 px | Offline score inputs survived reload, explicit retry worked, and pending privacy, confirmation, and correction passed. |
| PostgreSQL 17 `pg_dump -Fc` and `pg_restore --exit-on-error --no-owner --single-transaction` | Disposable restore matched the synthetic scheduled event, registrations, court and player bookings, official game, active access record, audit history, and both exclusion constraints. |
| `docker compose --env-file .env.example up -d --wait db` | PostgreSQL was healthy with the existing data volume and a loopback-only host port. |

#### Synthetic load measurement

A local threaded Django HTTP server used PostgreSQL 17 and synthetic data.
The primary event had 128 Scramble entrants, 16 selected courts, and 128
published matches. Two smaller events had overlapping session windows.
One synchronized burst issued 80 requests for the primary event and 10
for each smaller event. Each of the final 100 viewers used its own
authorized spectator session.

The baseline returned 99 successful responses and one HTTP 500 after
PostgreSQL ran out of connections. Largest HTML was 60,643 bytes. After
pinning `psycopg-pool`, bounding connections to 12 per process, and
paginating the public schedule at 24 matches, the isolated repeat returned
100 HTTP 200 responses. Median was 6.47 s, p95 was 8.95 s, slowest was
9.14 s, and largest HTML was 13,954 bytes. A concurrent local test run
also returned 100 successes but p95 reached 16.91 s. The primary event
preview took 2.15 s and publication took 0.33 s in the isolated run.
These measurements establish local behavior under a burst. Measure
sustained latency in the approved hosting environment during the pilot.

#### Release limits and handoff

Native Safari and facility assistive-technology checks remain in the
pilot. Facility policy is still needed for display names and minors,
court hours, retention, email operations, timed or even-game series,
and Individual Scramble playoff pairing. Bulk recurring session setup,
and multi-pool qualification require additional work. Staff close events manually after all results are official. Owners can archive completed events while preserving published history. Scores and standings use explicit refresh
controls. See [Operations](OPERATIONS.md) for release, recovery, and
rollback. Approve the facility pilot and hosting before live registration.

## 10. Decision log

| Date | Decision | Status |
| --- | --- | --- |
| 2026-12-02 | Product specification v1.1 is authoritative. | Confirmed by specification |
| 2026-12-02 | Use six incremental development phases in specification Section 17. | Proposed plan |
| 2026-12-02 | Use a Django/PostgreSQL modular monolith with Tailwind and HTMX; defer service splitting. | Proposed architecture |
| 2026-12-02 | Application implementation began only after review and approval of this plan. | Confirmed |
| 2026-12-02 | Plan approved; Phase 1 started. | Confirmed by product owner |
| 2026-12-02 | Pin Python 3.13, Django 5.2.20, PostgreSQL 17, Tailwind 4.3.5, and HTMX 2.0.11 for the foundation. | Implemented in Phase 1 manifests |
| 2026-12-02 | Complete Phase 1 foundation using Django's password/session authentication for staff; reserve passwordless player auth for later package/provider selection. | Implemented and tested |
| 2026-12-02 | Keep membership rows read-only in Django admin until a service-backed invitation/membership UI exists; protect owner revocation through a transaction service. | Implemented and tested |
| 2026-12-02 | Keep HSTS subdomain and preload directives disabled until facility domain ownership and subdomain HTTPS policy are confirmed. | Intentional production security advisory |
| 2026-12-02 | Approve Phase 2 with django-allauth email-code authentication, hashed purpose-scoped access codes, registration/claim/team workflows, and SVG QR codes. | Confirmed by product owner |
| 2026-12-02 | Approve and complete Phase 3 scheduling with versioned publications and PostgreSQL exclusion constraints. | Implemented and verified locally |
| 2026-12-02 | Approve and complete Phase 4 scoring, verification, corrections, and standings. | Implemented and verified locally |
| 2026-12-02 | Approve and complete Phase 5 bracket publication, match advancement, and hybrid qualification. | Implemented and verified locally |
| 2026-12-02 | Finish the approved Phase 6 development slice and local acceptance, including pooled spectator traffic and synthetic backup restore. | Verified locally; facility pilot and hosted release pending |
| TBD | Select production email provider and deployment setup. | SMTP is configurable; provider and hosting approval remain open |
| TBD | Competition-policy questions listed in Section 6. | Client confirmation before affected event publication |
