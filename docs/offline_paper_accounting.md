# Offline PAPER accounting

Offline PAPER is opt-in. It uses no MT5 gateway, credentials, scanner, or market
feed. It does not enable LIVE execution.

```yaml
mode: PAPER
paper:
  offline: true
  starting_balance: 10000
  symbol_specs:
    EURUSD:
      trade_tick_value: 1.0
      trade_tick_size: 0.00001
```

Provide verified tick value and tick size in account-currency terms for every
configured scan symbol and every symbol with an open PAPER position. The example
values are illustrative, not broker specifications. Starting balance defaults
to 10,000 account-currency units and is recorded in the journal. A later
starting-balance mismatch or changed specification for an open position blocks
startup; legacy PAPER trade history that cannot be reconstructed also blocks
offline accounting. Use a separate journal when that history exists.

The configured spread cap is used as the simulated spread at signal evaluation
and approval dispatch. This is not a market spread. Existing signals execute at
their approved entry without verifying market-open status or price drift; a
journal warning records that limitation. With no feed, marks and stop/target
checks do not advance automatically. PAPER balances, equity baselines and
snapshots are separated from broker telemetry. Profit is calculated from price
movement, lot volume, and the configured tick value and size.

Journal schema migration 6 is forward-only. Back up the journal before upgrading;
rollback to an older engine requires restoring a pre-migration backup. Offline
simulation is not evidence that a broker order is executable or that demo or
live trading is safe.
