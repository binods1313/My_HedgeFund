# Research worker protocol configuration

Protocol version 2 extends the existing JSON contract with `brain_settings`
and `config_hash`. Version 1 messages are rejected; there is no version
fallback. `strategy_version` remains a separate required identifier.
The data-only validator lives in `engine.worker.protocol_validation`; the old
`engine.research_protocol` import remains as a compatibility re-export.
Execution-facing imports use the new path, not the research package.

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

## Worker process

The worker is a separately provisioned process. An administrator configures a
scheduled task to run `python -m engine.worker.runner` under `HFResearchWorker`
from the repository root with a restricted environment and no inherited broker
or journal handles. The runner serves one request, then exits. The process
fails if it is not running under the configured worker SID. The pipe accepts
local connections only, grants the configured engine SID data access without
the create-instance right, and grants the worker SID full pipe access. Both
endpoints check their connected peer's SID before exchanging application data.
The client verifies the server's process SID before sending a one-byte
handshake. After reading that byte, the server identifies the client using
the impersonated thread token at Windows SecurityIdentification level, then
reverts impersonation before processing any request. Handshake, token, or
reversion failures reject the connection; no process-SID fallback is used on
the server. Both endpoints must run this matching transport version.
The pipe's five-second deadline starts when the server instance is created or
the client connects. The transport is not approved for use until independent
two-identity tests and all order-path isolation criteria pass.

## Scan integration

The scanner sends at most 700 closed M15 bars, converted from broker time to
UTC, together with the configured brain weights, confidence threshold, and
local strategy version. In `shadow` mode the advisory is journaled separately
and does not replace the baseline signal. In `primary` mode a matching
directional response is converted into a local signal; the local sweep, stop,
target, sizing and risk checks remain authoritative, and a passing signal
is only PENDING for human approval. A failed or invalid advisory is logged and
is not replaced with a cached result or baseline signal. Primary decision
identity includes the strategy version.

The scanner requires PAPER and `approve_first` for worker modes. The engine
startup guard still rejects both `shadow` and `primary`; this integration does
not authorize enabling either mode.

## Real peer-identity test

Use a clean checkout of the same commit, readable by both identities, and a
Python environment with pytest and the project dependencies readable by
both identities. Do not grant the worker access to broker credentials, the
terminal, its data directory, or the trading journal. Use the same fixed pipe
name on both sides; no other research worker may be running during the test.
The tests are opt-in and skip in normal suites.

Run `test_worker_rejects_worker_identity_as_client` under the actual worker
identity with `HF_IPC_TEST_ROLE=worker-negative`; it verifies that the worker
server rejects a client with the worker SID even though that SID has pipe
ACL access. Run `test_engine_rejects_engine_identity_as_server` under the
actual engine identity with `HF_IPC_TEST_ROLE=engine-negative`; it verifies
that the client refuses a server with the engine SID before sending data.

For the positive test, start
`test_engine_authenticates_real_worker_peer` under the engine identity with
`HF_IPC_TEST_ROLE=engine-positive`, then within 90 seconds start
`test_worker_accepts_real_engine_peer` under the worker identity with
`HF_IPC_TEST_ROLE=worker-positive`. Both processes must pass. These tests use
a synthetic snapshot and advisory response only. They do not prove denial of
an unrelated third SID or broker/network capabilities; those require separate
administrator evidence. A skipped test or a single-identity test is not
evidence that the two-identity exchange passed.

Run both pytest commands with `-s` so UTC timestamps, process and session IDs,
the exact pipe name, and raw Windows error codes are visible. The client reports
retryable `CreateFile` errors approximately once per second; access-denied
and other non-retryable errors fail immediately. The worker logs when the pipe
has been created and its five-second accept deadline starts, and logs timeout
or authentication failures. Compare the timestamps: an `ERROR_FILE_NOT_FOUND`
outside the interval when the worker is listening does not establish a
cross-session namespace issue. Session IDs alone do not prove the cause.

The descriptor test checks its exact two ACEs; an additional Windows
`AccessCheck` test uses the real engine token against the same DACL and checks
that the requested client access is granted and create-instance access is
denied. That check does not establish that the pipe was visible or open when
`CreateFile` ran. Do not change the DACL, namespace, worker privileges, or
launch model on the assumption that session isolation caused a failure.

### Interactive credential test launcher

`scripts\worker_ipc_launcher.ps1` is an opt-in test helper, not a production
worker launcher. Run it as the Binod engine identity in an interactive session.
It prompts for the worker password as a SecureString and does not put it in
arguments, environment variables, or logs. Windows must briefly receive a
clear-text password in unmanaged memory; the helper zeroes and frees that buffer
immediately after the call completes and disposes the SecureString on exit.

The helper starts the selected worker identity test suspended with
`CreateProcessWithLogonW`, checks the child's worker SID and session against
the launcher before resuming, passes a minimal explicit environment, waits for
the test, and propagates its exit code. The worker may open a separate console.
The helper prints and removes a uniquely named JUnit report in `C:\Users\Public`;
it contains test output, not credentials. The worker identity must be able to
create that report.
The actual engine identity test must run separately and concurrently. A test
success requires both exit codes to be zero and both identity assertions to
pass; launch or logon failure is not IPC evidence. This helper does not establish
why cross-session connections failed or replace the capability tests.
