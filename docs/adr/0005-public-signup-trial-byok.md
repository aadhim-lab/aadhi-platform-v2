# ADR 0005: Public sign-up with trial organisations and bring-your-own model key

**Status:** Accepted

**Context.** The platform owner wants anyone to be able to try ASF. Open sign-up exposes the platform to cost abuse (model usage), resource abuse (projects, storage) and server-side request forgery (user-supplied URLs fetched from inside the network).

**Decision.**
- Each sign-up creates a **trial** organisation with project and member caps.
- Trial organisations must use their own model key. The platform default key is never used for them.
- User-supplied URLs from trial organisations must resolve to public internet addresses.
- Sign-ups are limited per IP per day, and a honeypot field catches simple bots.
- Email verification is on whenever SMTP is configured.
- Organisations created by the platform owner keep full capabilities.

**Consequences.**
- Opening sign-up costs the platform nothing in model usage.
- Trial users must obtain an API key before agents can build. The dashboard guides them, and analysis still works without one through the rules engine.
- Until SMTP is configured, email addresses are not verified.
