# Onboarding

Purpose
- Provide onboarding-specific helpers for generating initial tenant and site config payloads.
- Centralize safe defaults that other services (API, workflows, and automation) can apply during provider-led onboarding.

Non-goals
- Not a full onboarding workflow engine or state machine.
- Not a connector implementation (auth, sync, or health checks live elsewhere).
- Not a Telegram bot; inbound/outbound messaging logic stays in dedicated Telegram handlers.

How it interacts with Telegram + connectors
- Telegram: onboarding flows will use Telegram deep links and provider/admin commands to guide setup; this package only supplies config defaults and helper utilities consumed by those flows.
- Connectors: onboarding validates external systems (e.g., Toast, OpenTable, Xero) via connector services and records status; helpers here should only provide config scaffolding and leave connector health/auth to their respective modules.
