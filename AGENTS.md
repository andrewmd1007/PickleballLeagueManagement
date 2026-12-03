# Project Instructions

## Authority and scope

- Treat [`docs/PRODUCT_SPEC.md`](docs/PRODUCT_SPEC.md) as the authoritative product specification.
- Follow [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md) for phase order, architecture, acceptance gates, and the decision log.
- Implement one approved phase at a time. Do not start a later phase or broaden scope without review.
- Do not deploy, provision paid services, apply production migrations, or use production data or credentials without explicit approval.
- Do not represent unfinished workflows as functional. Use synthetic data only in development/demo environments.

## Stack and architecture

- Use Python, a supported Django LTS release, PostgreSQL, Django templates, Tailwind CSS, and HTMX.
- Prefer a single Django modular monolith. Keep domain rules in testable application/domain services rather than views or templates.
- Use PostgreSQL in development and integration tests. Use Django migrations for schema changes.
- Keep authentication, authorization, event scoping, and validation on the server. Hiding a control in the UI is not authorization.
- Preserve historical match participants and score versions independently of mutable player profiles.
- Treat confirmed results as the source for derived standings; do not make standings independently editable.
- Keep third-party dependencies minimal, maintained, pinned to compatible versions, and justified in project documentation.

## Engineering standards

- Follow existing repository conventions; use clear names, small cohesive modules, explicit types where useful, and focused changes.
- Validate inputs at system boundaries and enforce critical invariants in both application logic and PostgreSQL constraints where possible.
- Use `transaction.atomic()` and appropriate locking or uniqueness constraints for scoring, publication, and resource-conflict operations.
- Surface actionable errors. Do not silently discard invalid data, swallow broad exceptions, or return success-shaped fallbacks.
- Keep secrets in environment variables; commit only a safe example environment file. Never log passwords, access tokens, or unnecessary personal data.
- Escape rendered output, use CSRF protection, secure cookies, safe redirects, least privilege, rate limits, and scoped object-level permissions.
- Record audit history for sensitive administrative and competition-result changes.
- Use accessible, mobile-first interfaces: keyboard operation, visible focus, labeled inputs, useful error text, reduced-motion support, readable contrast, and no color-only meaning. Avoid red as a routine design/status color.
- Add tests for introduced behavior and relevant edge cases. Keep fixtures synthetic and never use production credentials or personal data.
- Update directly related documentation when behavior, setup, or operational procedures change.

## Validation and delivery

- Before implementation, inspect the repository and current toolchain; do not assume a scaffold or installed dependencies.
- Run the smallest relevant test/lint/type-check/build command after a change, and report the exact commands and actual results.
- For database-sensitive behavior, include PostgreSQL-backed tests; do not rely solely on SQLite behavior for locking or constraints.
- Before a phase is considered complete, meet its plan gate and required acceptance tests; record known limitations and unresolved decisions.
- Keep generated files, local databases, secrets, and environment-specific artifacts out of version control.
- Document local setup, environment variables, migrations, tests, demo-data setup, deployment, backup/restore, and rollback as they become applicable.
