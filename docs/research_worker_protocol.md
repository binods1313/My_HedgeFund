# Research worker protocol configuration

Protocol version 2 extends the existing JSON contract with `brain_settings`
and `config_hash`. Version 1 messages are rejected; there is no version
fallback. `strategy_version` remains a separate required identifier.

`brain_settings` contains exactly `weights` and `min_confidence`. Weights are
an object keyed by agent IDs `01` through `08`, with finite numeric values
from 0 through 100. Unspecified agent weights have the Brain's existing value
of 1.0. Minimum confidence is a finite number from 0 through 1. Extra fields,
booleans, unknown agents and invalid bounds are rejected, not substituted.

`config_hash` is the lower-case SHA-256 of UTF-8 encoded JSON produced with
sorted keys, `ensure_ascii=True`, `allow_nan=False` and separators `(",", ":")`.
The receiver recomputes it and the response echoes it. The client must compare
the echoed hash with the current request. The hash detects configuration
mismatches; it does not authenticate either peer.

The evaluator uses the supplied settings directly and offline replay context
without fixtures, so it does not fetch external enrichment. Until an
authenticated pipe, scan integration and the other isolation criteria are
complete, this contract does not enable any brain mode. To roll back, keep
`brain.mode: none` and deploy matching protocol versions together.
