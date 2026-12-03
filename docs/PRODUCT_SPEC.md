# Waco Regional Pickleball
## AI-ready product requirements and software build specification
**Client:** Waco Regional Tennis and Fitness Center  
**Working product name:** Waco Regional Pickleball  
**Version:** 1.1 — developer-confirmed decisions; remaining assumptions for client review  
**Source:** Client interview notes, “Pickleball Interview(2).docx”, and developer follow-up decisions, December 2, 2026  
**Product:** Responsive browser-based league and tournament management system

---

## 1. Instructions to the AI development agent

Act as a senior full-stack software engineer, UX designer, database architect and QA engineer. Build a functional, production-oriented web application for Waco Regional Tennis and Fitness Center from this specification. The system must support real database persistence, secure authentication and role-based authorization, event creation, participant registration, scheduling, court assignment, score submission and verification, standings, brackets, and spectator access. Do not deliver a static mockup with nonfunctional buttons or hardcoded scores.

Treat the interview-confirmed features and developer-confirmed follow-up decisions below as mandatory for this build. Other rules and defaults are proposed implementation decisions, not confirmed client commitments. Where a choice is not specified, use the proposed defaults, expose meaningful settings to administrators, and document any further assumptions. Do not silently change a competition rule once participants have begun competing.

Implement the system in the development sequence in Section 17. Complete each phase with working code, database migrations and automated tests. If starting from an existing project, inspect and preserve its working architecture; otherwise use the recommended Django stack in Section 15. Ask for clarification only when a decision fundamentally blocks implementation. Use synthetic sample data only in development/demo mode.

## 2. Product vision, scope and success criteria

Build a single centralized system where facility staff can run pickleball competitions without manually creating matchups, coordinating courts, tracking scores in spreadsheets, or repeatedly communicating results. Participants should be able to join an event by QR code or access code, find their opponents and courts on a phone, submit scores when permitted, and see standings. Spectators should be able to see published schedules, scores and rankings without editing anything.

**Interview-confirmed requirements:**

- Responsive web application, not a native mobile app; simple attractive design, no red color scheme, engaging loading screens and transitions.
- Support both leagues and tournaments, including one-day and multiweek schedules.
- Three skill levels: Beginner, Intermediate and Advanced. Divisions: Men's, Women's, Mixed and Scramble. Scramble must support individual and team options.
- Configurable numbers of players, games and courts; assignment of actual court numbers.
- Round robin, bracket and combined round robin plus bracket formats.
- Admin-only scoring or player-submitted scoring with opposing-side verification.
- Multiple administrators; staff can manually add participants and manage everything from the administrative interface.
- Separate participant and spectator access codes/QR codes.
- Rankings based on wins/losses, total points and point differential.
- Ability to duplicate events, reuse previous rosters and change divisions/dates easily.
- Swish and Pickleball Brackets are client-identified reference products. Use them as conceptual references, not as designs to copy. No competitor-specific functionality is assumed.

**Developer-confirmed follow-up decisions (December 2, 2026):**

- Team Scramble uses fixed partners and rotating opponents; Individual Scramble rotates partners and opponents.
- Both self-service registration and administrator-managed registration are required.
- Official standings sort by wins descending, losses ascending, total points scored descending, then point differential descending.
- Support configurable games to 11, 15 or 21, win-by-two rules and best-of-three matches (including the default single game to 11).
- Registration payments are out of scope for v1 but may be added later. DUPR integration is not required.

**Proposed success targets:** An administrator should be able to create a typical competition in five minutes once familiar with the system. A player should be able to join and locate their next match with minimal steps on a phone. Verified results must update standings automatically. The scheduler must never assign a player or court to conflicting matches. Events and results must survive a browser refresh and server restart.

**Scope:** One facility initially; multiple simultaneous competitions; no in-app payment processing, native mobile apps, national player ratings, or external court booking integrations in the first release. Payments may be a future extension; do not implement payment collection now. DUPR integration is explicitly excluded with no planned integration work.

## 3. Core competition structure

Use separate concepts for duration, skill, division, pairing mode and competition format. Do not hardcode one particular combination.

| Concept | Meaning / supported values |
| --- | --- |
| Organization | Waco Regional Tennis and Fitness Center; owns courts, player directory and administrators. |
| League / season | A named competition program, e.g., Spring 2027 Beginner League, with an optional start/end date. Can contain multiple division events. |
| Skill level | Beginner, Intermediate, Advanced. These are the client's three leagues conceptually; represent them as a required category on a league or standalone event. |
| Division | Men's, Women's, Mixed, Scramble. A league may contain several division events. |
| Event | One independently scored competition in one skill level and division; belongs to a league or is a standalone tournament. |
| Duration | Single-day or multiweek; defined by one or more scheduled sessions. |
| Entrant | A fixed team or an individual depending on pairing mode. |
| Match | A scheduled contest between two sides, each made up of two players by default. |
| Game | One scored game within a match. |
| Round / session | A round is a grouping of matches; a session is a date/time window with available courts. Multiple rounds can occur in one session. |

Supported pairing modes:

- **Fixed doubles:** Two players remain teammates throughout the event. Use by default for Men's, Women's and Mixed; also support it for Team Scramble.
- **Individual Scramble:** Players register individually; partners and opponents rotate between matches. Rank individuals, crediting each player with their side's result. A player may never play on both sides or in two matches at once.
- **Team Scramble:** Developer-confirmed definition: players register as fixed pairs, with opponents rotated rather than partners. Rank fixed teams. Reuse the full or partial fixed-team round robin scheduling engine; minimize repeated opponents where feasible.

Men's/Women's division eligibility and the conventional mixed pairing of one man and one woman are proposed rules, subject to facility policy. Administrators may configure eligibility and manually approve exceptions. Do not infer eligibility from names or photos; collect only minimal self-reported information if required for that event. Default Scramble has no gender pairing constraint. Singles play is not required for launch; the match data structure should not make future singles impossible.

Example: Spring Beginner League contains Beginner Men's Doubles (six weekly sessions), Beginner Mixed Doubles (six weekly sessions) and Beginner Individual Scramble (four weekly sessions). A standalone Advanced Women's Tournament could instead be scheduled for one Saturday.

## 4. Users, identity and permissions

| Role | Allowed actions |
| --- | --- |
| Owner / lead administrator | All administrative functions; invite/revoke staff, configure facility, access audit log, archive events. Prevent removal of the final active owner. |
| Administrator | Create/edit/publish events, manage participants/teams, schedule courts, enter and correct scores, resolve disputes, finalize results, duplicate events, generate codes and export data. |
| Player | Join eligible events, claim their roster entry, view personal matches/standings, submit scores for their own matches when enabled, verify or dispute scores submitted by the opposing side. |
| Spectator | Read-only access to the published event schedule, scores, standings and brackets. Cannot see private player contact details, join codes, audit history or admin controls. |

Provide a secure account for each administrator; no shared admin password. The owner can send invitation links to other staff and deactivate access immediately. Both self-service and staff-managed registration are required. Proposed player identity: passwordless email sign-in via a maintained authentication package or equivalent secure authentication. A player can create an entry during open registration, or request to claim an admin-created entry. Require admin approval or a private, single-use claim invitation to attach an account to an existing roster identity. Do not allow one player to claim another player's name simply by knowing the shared event code. Admins can manage offline players without requiring them to create accounts. Spectators need no account by default.

Enforce permissions on the server/database for every read and write, not just by hiding buttons. A user may participate in several events under the same account. A player role never grants administrative access. A spectator code must never grant player or administrator privileges.

## 5. Application navigation and interface

### 5.1 Design system

Use a clean, sporty, modern identity. Proposed palette: deep navy #142B3B, teal #087F78, light mint #D8F3EA, off-white #F7F9FA, charcoal #25333A and gold #E9B949 for highlights. Avoid red, including routine status accents; use accessible amber warning states with explanatory text/icons. Use a legible sans-serif, cards with modest corner rounding, consistent spacing, simple court and paddle iconography, clear status labels and strong contrast. Use the facility name and a replaceable logo, not an invented official logo. Make loading/empty states friendly (e.g., a subtle bouncing pickleball) with reduced-motion alternatives. Never delay a completed request solely for animation.

Mobile-first layout for players and spectators; desktop-friendly administrator tables with responsive cards or horizontal scroll where needed. Support 360 px mobile width and standard desktop widths. Minimum touch target roughly 44 px; visible keyboard focus, labeled inputs, accessible error text, no color-only indicators. Aim for WCAG 2.2 AA accessibility; test keyboard and screen-reader basics.

### 5.2 Pages and screen requirements

| Screen | Essential UI and behavior |
| --- | --- |
| Public landing | Facility branding, Join as Player, View as Spectator, Staff Login. Enter code manually or follow QR link. |
| Admin dashboard | Active leagues/events, upcoming sessions, pending score confirmations, disputes, today’s courts, quick Create Event and Duplicate buttons. Search/filter by date, skill, division and status. |
| League management | List of leagues/seasons, skill level, associated division events, status, start/end dates and create/edit/archive controls. |
| Event setup wizard | Basic details → competition rules → registration/roster → sessions/courts → schedule preview → review and publish. Save drafts at every step. |
| Event management | Overview, Roster, Schedule, Courts, Scores, Standings, Bracket (if enabled), Access Codes, Settings. Provide direct actions for check-in, reschedule, score override and exports. |
| Player dashboard | My events, next match (time, court, partner, opponents), complete match list, score-entry tasks, confirmation requests, standings and event instructions. |
| Score entry | Clearly identified sides and per-game score inputs; automatic winner preview, validation, submit confirmation and result status. Verification shows exact submitted score with Confirm and Dispute actions. |
| Spectator view | Event title, current/upcoming matches, confirmed scores, standings and bracket. Mobile-friendly, read-only, auto-refresh; indicate pending results only if enabled. |
| Court board | Actual court labels and current/next matches, time, sides and state. Optional fullscreen display for facility monitors. |
| Player directory | Search by name; add/edit/merge duplicate profiles with safeguards, reusable roster import/export and participation history. |
| Facility settings | Courts, administrator management, reusable event defaults, timezone, branding and organization preferences. |

Provide helpful empty/error states, confirmation for destructive actions, and a visible success message after mutations. Admin actions should be available from the web interface, not require direct database access.

## 6. Event setup and lifecycle

The Create Event wizard must collect:

| Setting | Proposed default / rule |
| --- | --- |
| Event name, description, skill level, division | Name and skill/division required; description optional. |
| Parent league | Optional for standalone tournaments; inherited skill level if assigned to a league. |
| Pairing mode | Fixed doubles except individual scramble when selected. |
| Format | Round robin; alternatives: single-elimination bracket or round robin followed by single-elimination playoffs. |
| Expected player count / max registration | Admin enters expected count; actual roster drives generation. Optional capacity; fixed doubles shows equivalent team count. |
| Match target | Choose full round robin or target number of matches per entrant; individual scrambles use a per-player match target. Brackets use calculated rounds, not a guaranteed per-player match count. |
| Games per match | One game by default; configurable fixed game count or best-of-3/5. Define even fixed-series behavior before play; see Section 9. Show expected versus guaranteed games clearly. |
| Scoring rules | Target 11 points, win by 2, no cap by default; alternatives 15, 21 or custom; optional hard cap, timed format and tie policy. These are proposed house rules, not a claim of official sanctioning. |
| Score entry permissions | Admin only by default; optionally players plus opposing-side confirmation. |
| Registration | Admin-managed, self-registration, or admin approval; open/close date, capacity and optional waitlist. |
| Session schedule | One day or multiweek; dates, start/end, optional recurrence, match duration estimate, turnover and rest. |
| Courts | Select actual court labels from the facility list, or create them. Court count derived from selected active courts. |
| Tiebreaks and playoff settings | Confirmed standings order; number advancing for hybrid, optional pools, optional third-place match. |
| Spectator access | Separate access code/QR; scores and standings visible after publication; pending scores hidden by default. |

Support draft → registration open → registration closed → scheduled/published → in progress → completed → archived. Also support cancelled events; preserve history. A schedule may be generated while registration is closed or in draft for preview, but publication requires a validated roster and schedule. Opening registration, publishing the schedule, and enabling spectator access are independent controlled actions. A schedule preview never exposes draft data to players/spectators. Once a match has a confirmed result, changing rules or removing participants must be restricted and require explicit administrative resolution. A completed event is read-only unless reopened by an administrator with a recorded reason. Archiving hides it from current views without deleting its history.

## 7. Registration, rosters and QR codes

For each event, generate two independent, unpredictable join tokens: one for players and one for spectators. Provide QR images linking directly to the correct join route and a human-readable access code (e.g., 8 random case-insensitive characters, avoiding ambiguous characters). Use secure random generation, uniqueness checks, rate limiting and server-side token validation. Codes are not identity credentials. Allow copying links, downloading printable QR codes, rotating/revoking codes and closing registration. Player codes expire or stop accepting new registrations when registration closes; already-enrolled players retain authenticated access. Spectator access can remain active until revoked. Revocation must also invalidate cached or issued spectator access sessions on subsequent authorization checks.

Player flow: enter/scan player code → see event details and rules → authenticate → select/create entry or request roster claim → choose partner/invite partner if needed → confirm registration or wait for approval → receive schedule once published. For fixed doubles, permit one partner to initiate a team; other partner confirms or admin approves the roster. Unpaired players are clearly identified; allow admin pairing. Check in/out optional but useful for same-day events. Do not permit the same person to register twice in one division event or appear on multiple teams in that event.

Admin roster tools: create players by name (contact optional); select existing directory entries; add/remove/replace participants; form and dissolve teams before play; adjust team display names; approve/decline join requests; assign seeds; reorder entrants; view registration count versus capacity; import CSV with preview, field mapping, validation and duplicate detection; export CSV; reuse all or selected participants from an earlier event. A waitlist may be promoted by admin if a spot opens. Do not automatically merge people with the same name. After play begins, require reasoned substitution/withdrawal workflow; preserve actual historical participants and do not silently transfer individual results to a substitute.

## 8. Scheduling and court allocation engine

Implement scheduling as tested business logic, separate from the interface. Results must be reproducible using a stored random seed when randomization is used. Generate a preview with total matches, rounds, estimated completion time, expected matches per entrant, bye/rest counts, court utilization and warnings. Admin must approve publication. Do not promise a mathematically impossible configuration.

### 8.1 Fixed-team round robin

Use the circle method or another valid round-robin algorithm. With N fixed teams, a full single round robin contains N × (N − 1) / 2 matches; each team plays N − 1 matches. Even N has N − 1 pairing rounds; odd N has N rounds with one bye per round. Pairings can require multiple time waves if courts are limited. Support partial round robin with a target number of matches per team. Optimize for equal match counts, distinct opponents and reasonable rest. A repeat opponent is allowed only if the admin explicitly enables rematches or selects multiple round robins. Check feasibility: target must not exceed N − 1 without rematches; N × target must be even for exactly equal counts. If not feasible, propose nearby valid targets or an explicitly approved unequal schedule. Never silently drop participants.

Example: 8 teams, 3 courts, full round robin = 28 matches, 7 pairing rounds, with 4 matches in each round. Court limits mean each round needs at least two waves if preserving round boundaries. An optimized interleaved schedule may use courts more efficiently if all conflict and rest constraints remain satisfied.

### 8.2 Individual scramble

Each match requires four distinct players grouped into two pairs. For P players and M desired matches per player, P × M must be divisible by 4 to achieve equal counts; this is necessary but not sufficient under all constraints. There must be at least four eligible players. For each available wave, build disjoint groups of four, then choose pairings and opponents. Prioritize in order: hard constraints (eligibility, availability, no double booking, minimum rest), equal match counts, minimizing repeat partners, minimizing repeat opponents, then balanced byes and efficient court usage. Use bounded search/backtracking or optimization with a deterministic seed and report unavoidable repeats and byes. Limit computation time; if no valid plan is found, show diagnostics and let admin adjust courts, sessions or target. Do not claim the algorithm proved infeasibility when it only timed out.

For 10 players and 4 matches each, 40 player appearances require 10 matches. With two courts, at most 8 players can play simultaneously, so at least two sit out in a full wave. A bye is not a loss and has no score. Balance idle time across players. Rank individuals using the actual participant assignments for confirmed matches, not their current team or partner. Team Scramble uses the fixed-team engine by default.

### 8.3 Brackets and combined events

Support single elimination, seeded or random. For N entrants, choose the next power-of-two bracket size; assign necessary byes preferentially to highest seeds, ensure no empty-vs-empty contest, and advance bye recipients without awarding a scored win. Store each match’s incoming sources and outgoing winner destination. Resolve future participants only after preceding results are confirmed. Optional third-place match uses the semifinal losers. A pure bracket for an individual rotating scramble is not supported by default: qualify individuals from a scramble round robin, then form fixed playoff pairs using an explicit admin-approved rule (e.g., highest + lowest qualifier, then second-highest + second-lowest). Until approved, do not generate a bracket for rotating partners. Provide a clear explanation in setup. Fixed-team formats support round robin, bracket, and both.

For hybrid events, rank teams after all required pool results are final, select top K overall or top K per pool, preview seeds and allow audited manual resolution of exact ties, then lock qualification and publish the bracket. Preserve round-robin and playoff results separately; playoff wins do not retroactively alter qualifying standings. Display champion, runner-up and optional third place. If a qualifying result changes after bracket creation, warn admin and prevent silent reseeding if downstream matches have started. For an individual scramble plus fixed-pair playoff, display individual qualifying standings and separate playoff pair standings.

### 8.4 Sessions, courts and time constraints

Facility courts are reusable records with labels such as Court 1, Court 4, Court 7 and optional temporary unavailability. Admin selects courts for each session, not merely a number; do not assume all court numbers are contiguous. Schedule using the facility timezone (America/Chicago, proposed); store timestamps in UTC and display in local time. Support sessions on selected dates, weekly recurrence with exceptions, multiple sessions per day, and per-session court availability. Default estimate: 20 minutes per one-game match, 5 minutes turnover, 0 minutes mandatory additional rest (configurable). For multi-game matches choose a longer configurable match estimate. Turnover is part of the court reservation. Actual scoring duration may differ; admin can mark delays and adjust the schedule.

Hard constraints: no overlapping court reservations across events at the same organization; no overlapping matches for any actual player across events; no matches outside the session or court availability; respect minimum rest between a player's matches; bracket dependencies must finish before the next match starts. For unresolved bracket participants, reserve contingent slots conservatively where feasible and revalidate when entrants become known. Avoid scheduling potential bracket participants in conflicting simultaneous events; otherwise mark the slot tentative and require admin resolution. Schedule all matches or clearly report any unscheduled matches and why. Treat only published/active assignments as committed external bookings; check draft assignments internally. Validate against new conflicting bookings again during publish and reschedule. Use database transactions/locking to prevent concurrent double-booking. Do not publish an invalid schedule.

Admin schedule editing: calendar/list grouped by day, round or court; move an unplayed match to another court/time, reassign courts, mark court unavailable, cancel/reschedule sessions, regenerate only unplayed matches while locking completed matches, and review conflicts before saving. Revalidation is mandatory after roster changes, court changes and rescheduling. Players see updated published assignments immediately. A no-show/withdrawal can be recorded as a forfeit, cancellation or reschedule according to admin policy.

## 9. Scores, verification and competition rules

Each scheduled match stores two sides, game rows and a result status: scheduled, in progress, pending verification, disputed, confirmed, forfeited or cancelled. Track match winner separately from score status. Game points are integers, nonnegative, and cannot be tied unless the event explicitly permits tied timed games. Normal target T, win-by margin D: winner has at least T points and leads by at least D. Validate that a non-timed game stopped at the first legal ending score (e.g., for 11/win-by-2, 11–8 and 12–10 are valid; 12–8 and 11–10 are not). If cap C is configured, require C ≥ T; the first side reaching C wins even by one under the proposed hard-cap rule; no score exceeds C. Validate scores on client and server. Allow admin override for exceptions only with a recorded reason, visibly flagging the result.

A match may consist of one game, best-of-3/5 (stop after majority wins), or a fixed number of games. Default standings count match wins/losses and total game points. Best-of-3 ends after two wins; do not require a third game if already decided. For fixed even-game series, require admin to select an explicit policy before publication: allow match draws in round robin, or play one deciding game. A bracket must always have a winner; ties require a deciding game. Timed games are optional proposed functionality: validate according to configured time/tie policy rather than target-score termination; admin confirms time completion, and bracket ties still require a decider. The match estimate is not an automatic game timer. If timed scoring is deferred, disable the option rather than pretending it works.

**Admin-only mode:** Staff submits all game scores; valid result is immediately confirmed. Players cannot submit or verify scores. **Player verification mode:** A participant on either side submits the complete match score → status pending verification → only an authenticated opposing-side participant can confirm or dispute that exact submission → confirmed scores update standings/brackets. A teammate of the submitter cannot verify. Admin can enter directly, approve pending results, or resolve disputes regardless of mode. A dispute requires a short reason and may include proposed corrected scores. Show pending/disputed results separately to admins; never add them to official standings. Do not auto-confirm after a timeout by default. If the opposing team submits first concurrently, one submission wins the atomic write and the other user sees the existing version and can verify or dispute it.

Any correction creates a new version with original result retained in audit history, reason, user and timestamp. Changes to pending scores invalidate previous verification requests. Use server transactions and idempotent writes; double-tapping cannot create two results. Player resubmissions are allowed only before confirmation and subject to verification again. Players cannot edit confirmed scores. Admin corrections recompute standings and, if applicable, require safe handling of bracket consequences before committing. If a downstream bracket match is already started or scored, block automatic advancement changes and require an explicit administrative reset/cancellation plan. No destructive changes to completed downstream results without separate confirmation and audit.

For forfeits, admin chooses winning side and records reason. Default: award a match win/loss, no artificial game points or differential; track forfeits separately. A double no-show defaults to cancellation/no result rather than inventing a winner. If bracket advancement cannot be determined, require admin resolution. Cancelled matches and byes do not affect standings.

## 10. Standings and reporting

For each event and phase/pool, derive standings from confirmed results only (including adjudicated forfeits under the configured rule). Do not maintain independently editable standings. Display rank, player/team, matches played, wins, losses, draws when applicable, win percentage, points for, points against, point differential and optional forfeits. For each confirmed match, credit the side's game points to both individual participants in individual scramble; for fixed doubles credit the team once. Never sum individual totals to calculate team points. Point differential = points for − points against. Win percentage = (wins + 0.5 × draws) / matches played × 100, or blank if no matches played. Use full precision for comparisons, round only for display.

Official ranking order (developer-confirmed): wins descending, losses ascending, total points scored descending, point differential descending. Use this order for both individual and fixed-team events, including unequal match counts; show matches played and win percentage for context and warn admins when opportunities are unequal. Do not switch to win percentage or reorder criteria automatically. Exact ties share a rank (e.g., 1, 2, 2, 4); alphabetical order may stabilize display, but is not a competitive tiebreaker. If a tie affects playoff qualification, require a recorded tie resolution or tiebreak match rather than arbitrary alphabetical seeding. Alternative ranking policies are out of scope unless explicitly approved later.

Example: Team A defeats Team B 11–7 and 11–9 in best-of-3. Team A: 1 match played, 1 win, 0 losses, 22 points for, 16 against, +6 differential. Team B: 0 wins, 1 loss, 16 for, 22 against, −6 differential. For an individual scramble, each player on Team A receives the same personal match statistics.

Allow filtering by division, skill, pool, phase and session (session-only stats are informational and do not change official rankings). Show final standings, playoff bracket, champion and historical event results. Provide CSV exports for roster, schedule, per-game scores and standings; print-friendly views for court schedules, QR posters and final results. Exports honor permissions; public exports must exclude private data.

## 11. Duplicate, templates and administrative efficiency

From any event, select Duplicate Event and preview what will be copied. Default copy: skill, division, pairing/competition rules, score settings, schedule pattern, selected courts and event description. Admin chooses whether to copy roster names, fixed team pairings, seeds or only settings; set new name and dates, change division and courts. Shift session dates relative to the chosen new start date or rebuild recurrence as selected; validate availability and conflicts. Create a new draft with new IDs, fresh access tokens, no match results, no verification history, no published schedule and no old bracket progression. Never send old invitations automatically. If changing division or pairing mode, flag incompatible entrants/team pairings and require correction. The source event is never modified. Support reusable saved templates and importing rosters from unrelated past events without duplication. Allow bulk admin actions with preview and clear validation errors.

## 12. Data model (minimum persistent entities)

Use UUIDs or equivalent opaque IDs, foreign keys, timestamps, referential integrity and organization scoping. Entity names below are conceptual; implementation may normalize them further. Keep mutable profiles separate from historical match participant snapshots.

| Entity | Essential fields / relationships |
| --- | --- |
| Organization | id, name, timezone, branding settings |
| User / Membership | auth user id, organization id, role, status; unique organization/user membership |
| Player | id, organization id, linked user id nullable, display name, optional private contact, optional self-reported eligibility, status |
| League | id, organization id, name, skill, dates, status |
| Event | id, organization id, league id nullable, name, skill, division, pairing mode, format, state, expected/max players, registration policy/dates, rule configuration/version, published time |
| Registration | id, event id, player id, status, check-in time, approval; unique event/player |
| Team / TeamMember | id, event id, display name, seed, membership with player ids and effective dates; fixed team size validated |
| Court | id, organization id, label, enabled; unique organization/label |
| Session / SessionCourt | event id, start/end timestamps, court availability windows; recurrence expanded into dated sessions |
| ScheduleVersion | event id, seed, configuration snapshot, version/status, created/published metadata |
| Pool / Phase | event id, type, sequence, qualification/seed policy; entrant assignments |
| Match | event/phase/session/schedule version ids, round, planned times, court id, status, format snapshot, winner side nullable, version, bracket source/destination links |
| MatchSide / MatchParticipant | match id, side number, optional fixed team id, actual player ids and display snapshot; unique match/player |
| ScoreSubmission / GameScore | match id, submission version, submitting user/side, status, per-game side scores, winning side, timestamps, reason, official-result reference |
| ScoreVerification / Dispute | submission id/version, confirming/disputing user/side, decision, timestamp, reason, resolution |
| AccessToken / ClaimInvitation | event/roster id, purpose, hashed token, expiration, revocation, use limits as appropriate |
| EventTemplate | organization id, name, saved rule/settings snapshot |
| AuditLog | organization/event/entity ids, actor, action, before/after or changed fields, reason, timestamp |

Use unique constraints for enrollments and team membership as appropriate; ensure one active official result per match, one active published schedule version per event and valid sides/participants. Avoid storing plaintext access secrets where possible; generate QR/link at issuance and allow secure rotation if lost. If codes must be redisplayed, use encrypted-at-rest recoverable values with restricted admin access, alongside a hash for validation. Computed standings can be cached for performance, but the official source remains confirmed results. Invalidate/recompute on correction, forfeit or event rules resolution. Include audit records for score changes, role changes, event publication, withdrawals, token rotation and bracket overrides. Store enough historical data to reproduce results after profile/roster changes.

## 13. Backend operations and API behavior

Use authenticated server actions or REST endpoints; the following are logical operations, not a mandated URL design. Validate schemas, role/organization scope, event lifecycle, input bounds and resource ownership on every operation. Return actionable errors (400 invalid input, 401 unauthenticated, 403 forbidden, 404 missing/out-of-scope where appropriate, 409 conflicts/stale version). Use paginated list endpoints, search/filter and optimistic concurrency for admin changes. Rate-limit sign-in, access-code redemption and sensitive mutations.

- Auth/staff: sign in/out, invite admin, accept invitation, revoke staff access.
- Leagues/events: list/create/update/archive, open/close registration, publish, complete/reopen, duplicate, template management.
- Roster: join, claim, approve, withdraw, pair, substitute, import/export, directory search.
- Courts/sessions: manage court list and availability, create/edit sessions, generate and validate schedule preview, publish schedule, reschedule a match.
- Match results: submit score, confirm, dispute, resolve, forfeit, cancel, correct; maintain version checks and audit records.
- Standings/brackets: get derived results, seed playoffs, propagate winner after confirmed outcome, resolve tie, export reports.
- Access: redeem participant/spectator token, rotate/revoke code, authorized read-only public event payload.

Public data access must be restricted to the event granted by its spectator token; do not expose the whole player directory or full internal event records. Separate private and spectator response fields. Refresh schedules/results after successful writes; use realtime updates or short polling (e.g., 15–30 seconds while visible) with an obvious manual refresh and last-updated timestamp. Avoid showing unverified results as official. No email/SMS notification provider is required for v1; use in-app pending-task indicators. Email authentication/invitations may require an email provider or equivalent hosted auth service. Browser notifications, SMS and automated reminders are optional future enhancements.

## 14. Security, reliability and accessibility

Use managed authentication or a reputable framework; never implement custom password hashing/token cryptography from scratch. All production traffic HTTPS. Secrets in server-side environment variables; no service-role keys in client bundles. Use CSRF protection where applicable, parameterized database queries, input sanitization/output escaping, secure cookies, safe redirects, upload validation and least-privilege database roles. Restrict all organizational data by membership and event authorization. Do not log tokens, passwords or private contact details unnecessarily. Protect codes from brute force. Apply server-side rate limits and concurrency controls. Do not put player emails/phone numbers in QR codes or public views.

Use reliable persistent database backups and document restoration steps; recommend daily automated backups for production and test recovery. Provide auditability and administrative archive/export. Decide actual data retention and privacy notice with facility before launch; collect only necessary information. Support profile correction and appropriate deletion/anonymization without corrupting competition history. No payment or sensitive identity documentation in v1. Do not publish minors' data without facility-approved policy; use limited display names if required. Do not represent software as legally compliant without review.

Design for intermittent mobile connectivity: show offline/error state, preserve unsent score inputs temporarily in the current session, permit explicit retry, and use idempotency to avoid duplicate results. Do not claim a score is saved until server confirms it. Target quick loading over ordinary mobile connections and test common browsers (Chrome, Safari, Edge). Initial design/test load: 128 participants in one event, 16 courts, several simultaneous events and 100 concurrent read-only viewers; proposed target rather than contractual capacity. Paginate history, use suitable database indexes and avoid recalculating all historical events on every request. Monitor errors and database health; log schedule-generation failures with non-sensitive details.

## 15. Suggested technical architecture and deployment

Recommended greenfield stack (implementation recommendation, not a client requirement): Python with a supported Django LTS release, PostgreSQL, Django templates with responsive CSS (Tailwind or Bootstrap), HTMX or small JavaScript modules for progressive enhancement, a maintained authentication package supporting verified email and passwordless login, and a QR generation library. Use server-rendered pages and lightweight polling for live published scores initially; choose more complex realtime infrastructure only if the pilot demonstrates a need. Use Django sessions, CSRF protection, explicit object-level permission checks, migrations, atomic transactions and PostgreSQL constraints. Prefer one modular Django application rather than separate frontend/backend services. Use Codex in VS Code, a private Git repository, and a Render web service plus managed PostgreSQL as the recommended deployment target, subject to cost and client approval. Use PostgreSQL in development and integration tests too, particularly for locking and concurrent scheduling. Pin compatible dependencies and use a virtual environment; do not use localStorage as the primary database. The app itself does not need an OpenAI API key or AI at runtime.

Structure the code into UI components/pages, application services, permission checks, database access/migrations, domain modules (scheduling, scoring, rankings, bracket), automated tests and deployment configuration. Treat scheduling and ranking as pure/testable functions where possible; persist validated output atomically. Use backend authorization or properly configured row-level security; privileged service operations remain server-only. Keep production and demo environments separate. Provide a README with setup, environment variables (example values only), migrations, development seed commands, admin bootstrap/invitation procedure, testing, deployment and rollback instructions. Host on a managed HTTPS platform with a persistent PostgreSQL database and configured auth/redirect URLs. No paid vendor commitments before client approves hosting and operating costs.

## 16. Required acceptance tests

The AI developer must add automated unit/integration tests for business logic and end-to-end tests for core journeys. At minimum verify the following:

| Test | Expected result |
| --- | --- |
| Create event | Staff creates draft, saves, reopens, configures rules, registers roster and publishes valid schedule; incomplete draft never leaks to spectators. |
| Multiple administrators | Invited staff can administer events; revoked staff lose write access; final owner cannot remove themself. |
| Player/spectator access | Both code types and QR links open correct paths; invalid/revoked codes rejected; spectator cannot mutate data or access private contacts. |
| Roster security | Duplicate enrollment rejected; player cannot claim another identity without approval; admin-created offline entrants work. |
| Full round robin | 8 teams produce 28 unique matches, 7 each; with 5 teams produce 10 matches, 4 each and fair byes. |
| Partial round robin | 6 teams target 3 matches yields 9 matches; 5 teams target 3 triggers impossibility warning for equal counts. |
| Scramble | 10 players × 4 matches = 10 matches and 4 appearances per player when constraints permit; no duplicate person in match; report repeated partners and byes. |
| Invalid scramble | 7 players × 3 matches cannot achieve equal appearances; offer adjustment; no silent omissions. |
| Court capacity | Only selected Court 2 and Court 7 assigned; no simultaneous double-booking across events; impossible session duration blocks publication. |
| Player conflict | Same player enrolled in overlapping events is never assigned overlapping matches; minimum rest honored. |
| Concurrency | Two admins attempt to publish conflicting schedules; only a valid assignment commits. |
| Player scoring | Player submits 11–7; teammate cannot confirm; opposing participant can; standings update only upon confirmation. |
| Dispute | Opposing player disputes; official standings unchanged; admin resolves with audit trail. |
| Score validation | 11–10 rejected in normal win-by-2; 12–10 accepted; 12–8 rejected; optional cap and override tested. |
| Multi-game match | Best-of-3 with 11–7 and 11–9 counts as one win and +6 differential; third game not required. |
| Standings | Verify wins descending, losses ascending, points scored descending, then point differential descending; include a case with equal wins/losses where the higher-points entrant has a lower differential and must rank first. Test equal ranks, draws, forfeits, cancellations, uneven match counts and individual versus team accounting. |
| Correction | Correct confirmed score, retain prior version, recompute rankings once, invalidate stale confirmations; block unsafe bracket mutation. |
| Bracket | 6 teams in 8-slot bracket yields 2 byes and 5 scored matches to select a champion; correct advancement, no scored bye. |
| Hybrid | Finalize round robin before seeding; top K qualifies; unresolved cutoff tie requires resolution; playoffs separate from qualifying stats. |
| Duplicate event | Copy selected settings/roster into new draft, fresh codes, no historical scores; changed dates/division validated. |
| Persistence | After refresh/restart, registration, scores, schedule and bracket persist. |
| Mobile/accessibility | 360 px layout, touch targets, keyboard navigation, labeled inputs, reduced-motion setting, no essential information conveyed only by color. |

Also test unauthorized requests directly against backend operations, stale concurrent score submission, cross-event access, invalid numeric inputs, cancelled sessions, court unavailability, registration after closure, withdrawal after play, and CSV import errors. Include realistic demo fixtures (e.g., Beginner Mixed six-team round robin, Intermediate Individual Scramble ten players, Advanced Men's hybrid event); fictional names only.

## 17. Build sequence and definition of done

1. **Foundation:** database migrations, authentication, roles, layout, courts, player directory, demo environment. Verify staff access and organization scoping.
2. **Event administration:** league/event wizard, registration, teams, reusable templates, player/spectator code/QR and role-specific navigation.
3. **Competition scheduling:** full/partial round robin, fixed teams, individual scramble, time/court constraints, schedule preview, publication and editing. Include conflict tests before scoring.
4. **Scores and standings:** game validation, admin and player entry, opposing-side confirmation/disputes, audit, live published results, rankings and exports.
5. **Playoffs:** bracket and hybrid scheduling, byes, qualification, advancement, correction handling, final results.
6. **Efficiency and hardening:** duplication/roster reuse, import/export, responsive polish, accessibility, reliability/security tests, deployment docs, backups and client acceptance review.

All six phases are within the proposed initial product scope; deploy a limited pilot earlier only if explicitly labeled and features unavailable are not represented as working. Do not mark the product finished until required workflows work end-to-end using actual persisted data, all acceptance tests have been run and results documented, no mock controls remain, and the application has been tested on both desktop and mobile. Provide source code, migrations, tests, README, deployment instructions, example environment file, demo credentials/setup instructions (never real production secrets), and a concise list of remaining limitations.

## 18. Client confirmation questions and decisions to validate

The following defaults enable development without waiting for another interview. They are not confirmed policy. Resolve high-impact competition rules before the first live competition.

| Priority | Question | Current proposed default |
| --- | --- | --- |
| High | Does “number of games” mean games per match, total games per player, or both? | Provide separate controls for matches per entrant and games per match, with clear calculated totals. |
| High | Beyond confirmed configurable 11/15/21 and best-of-three formats, what are the facility policies for timed games, hard caps, draws and score exceptions? | One game to 11, win by 2, no cap as default; additional formats configurable with explicit rules. |
| High | How should playoffs work for rotating individual scrambles? | No pure rotating-partner elimination bracket; optional admin-approved fixed playoff pairs after individual qualifying. |
| Medium | Which login method and roster-claim approval process are preferred? | Both registration paths confirmed; passwordless sign-in plus admin-created offline roster and verified claims proposed. |
| Medium | Should participants select their own partners or be paired by staff? | Both supported for fixed doubles, with staff approval when configured. |
| Medium | What are the actual pickleball court labels and typical weekly times? | Configurable court directory and sessions; no hardcoded counts. |
| Medium | Are there requirements for score forfeits, substitutes, late arrivals, mixed eligibility, or minimum rest? | Audited admin exception workflow, no fabricated points, configurable rest and eligibility. |
| Medium | Should spectators see full names, shortened names, or live unverified scores? | Approved display name only; verified results by default. |
| Medium | Does the facility need email/SMS reminders or double elimination? | Deferred unless confirmed; not necessary for v1. Payments may be added later; DUPR excluded. |
| Medium | Preferred hosting, branding/logo and ongoing operating budget? | Replaceable facility branding and managed hosting, client approves cost before launch. |

**Implementation decision record:** The developer has confirmed team scramble semantics, both registration paths, ranking order, configurable scoring formats, deferred payments and exclusion of DUPR. Remaining extrapolations include the hierarchy, doubles eligibility, scoring defaults and exceptions, court slot times, authentication method, single-elimination limitation, individual scramble algorithms, database/API design, visual palette, performance targets and recommended Django/Codex stack. Actual court labels, privacy policy, detailed competition exceptions, hosting budget and playoff pairing policy still require client review. No live application has been implemented or tested.


## 19. Codex execution instructions

Place this document at `docs/PRODUCT_SPEC.md` in the private project repository. Add a root `AGENTS.md` with concise development conventions, test commands, architectural decisions, security rules and a reference to this specification. Maintain a phase checklist in `docs/IMPLEMENTATION_PLAN.md` and a decision log. Work in one phase at a time. Before coding, inspect the repository and propose a plan for that phase, including files, migrations, dependencies and tests. Preserve completed workflows. Run tests and linting before reporting completion; report actual commands and results, and state any failures or unimplemented items. Never use production data or credentials in tests. Do not deploy, provision paid resources or apply production migrations without approval.

Start with Phase 1 only: initialize the Django repository, virtual environment and dependencies, PostgreSQL configuration, custom user model before the first migration, organization and role membership, court and player directory models, secure authentication, responsive base layout, sample data, permission tests, README, and environment-variable template. Keep secrets out of Git. Verify the local development workflow before implementing event scheduling.
