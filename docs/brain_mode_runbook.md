# Brain mode configuration

`brain.mode` defaults to `none`. Accepted values are:

- `none`: use the baseline strategy without a brain evaluation.
- `shadow`: intended to return the baseline signal and journal brain verdicts.
- `primary`: intended to generate candidates using the brain instead of the
  baseline. The brain can generate its own candidates; it is not merely a veto.

**Only `none` is available.** Engine startup rejects `shadow` and `primary`
before opening the journal or accessing a terminal until research and order-path
isolation is resolved. The brain implementation can use external enrichment
providers and is not guaranteed network-zero. These settings do not enable
automatic or live execution.

Remove legacy `brain.enabled` and `brain.shadow_enabled` settings before using
this configuration. They are rejected rather than silently interpreted.
This mode change is not evidence that the brain is calibrated or safe to trade.
