# Known issues

Defects and costs that are real, understood, and deliberately not fixed yet. Each entry says what
was measured, why it was left, and what fixing it would cost — so the next person decides with the
evidence rather than rediscovering it.

An entry leaves this file when it is fixed, or when a decision is taken that it never will be.

---

*No open known issues.*

*(Retired: #1 — 16× degraded scan bloat under `--scan-profile office`. Fixed in 0.22.0 by
flattening each degraded page to a 2× JPEG inside `synthvdr/render/pdf.mjs` before PDF embedding,
cutting a 4-page degraded agreement from 9.05MB to ~438KB — ~109–145KB/page — and bringing a
37-scan 800-document tree from ~460MB down to ~30MB.)*
