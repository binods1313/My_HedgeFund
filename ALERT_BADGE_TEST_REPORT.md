# ALERT BADGE SYSTEM — TEST REPORT

**Plugin:** `telegram-console` (Hermes Desktop)
**Deployed file:** `C:\Users\Binod\AppData\Local\hermes\desktop-plugins\telegram-console\plugin.js`
**Scope:** UI / notification / observability ONLY. No strategy, risk, approval, execution, or engine changes.
**Status:** Levels 1–7 verified and approved by operator.

---

## 1. Overview

The alert badge system gives going visual indication whenever a **PENDING** signal exists in the
engine's journal (the state a signal sits in between generation and operator approval). Because a
PENDING can appear and expire within minutes, a passive badge is not enough — the system layers
multiple redundant channels so at least one is always visible regardless of the window layout.

Signals are read from the plugin's own backend namespace (`GET /api/plugins/telegram-console/state`)
via the plugin REST context; the UI never touches the engine directly.

---

## 2. Levels 1–7

### Level 1 — Red badge count
When ≥1 PENDING exists, the sidebar tab and nav row change from `TELEGRAM (0 pending)` to:

| State | Label |
|---|---|
| 1 pending | `🔴 TELEGRAM (+1)` |
| N pending | `🔴 TELEGRAM (+N)` |

- Bright red badge (CSS `.tc-badge.red`, `var(--ui-danger,#e33c3c)`).
- Live-updated (20s poll + immediate render).
- Disappears when 0 PENDING remain.

### Level 2 — Sidebar pulse
While a PENDING exists:
- Pulse (slow attention glow, 2.4s `tcpulse` keyframe) on the tab, nav row, and floating button.
- Stops when: signal no longer PENDING, **or** the operator acknowledges by opening the console
  (Level 3 marking).

### Level 3 — Unread signal counter
- New PENDING signals not yet viewed show `🔴 TELEGRAM (N NEW)`.
- Opening the console (overlay ` workspace tab, or floating button) marks all current PENDING as **viewed**.
- Badge then switches to `🔴 TELEGRAM (+N)`.
- Viewed state persists across restarts (localStorage, schema in §4).

### Level 4 — Critical / urgent mode
If any PENDING has **<5 minutes to expiry**:
- `🚨 TELEGRAM (URGENT)` (or `🔴 TELEGRAM (N URGENT)` when mixed).
- Sidebar/tab/nav/floating highlight turns solid red (`.tc-urgent`), badge blinks.
- Window title prefix becomes `(URGENT)`.

### Level 5 — Workspace banner
While any PENDING exists, a fixed banner spans the top of the window (z-index above app chrome):

```
🚀 ACTION REQUIRED — GBPJPY BUY · expires in 04:32
```

- Live countdown (updates each badge refresh).
- Turns heavy red in urgent mode.
- Clicking it opens the Telegram Console.

### Level 6 — Taskbar / window-title fallback
- If the host supports it, pending count rides the app badge; the portable fallback is the **window title**:
  - `(1) Hermes`, `(2) Hermes` …
  - `(URGENT) Hermes` in critical mode.

### Level 7 — Signal history (seen / acknowledged)
- Every PENDING signal carries `viewed` state (see §4).
- `signals seen` → present in journal; `opened`/`acknowledged` → marking happens on console open
  and is persisted; UI distinguishes `(N NEW)` (unread) from `(+N)` (viewed).

---

## 3. Collapsed tab-strip behavior (hardening)

The pane-shell tab strip in this session can render collapsed (3px height, unreachable). To guarantee
visibility in that state, badge state is rendered on **three always-visible surfaces** in addition to
the strip:

1. **Nav row** below "Group chats" (`#tg-nav-entry`) — text + red pulse classes.
2. **Floating ✈ button** (`#tg-rail-float`) — carries a red count badge span (`#tg-rail-float-badge`),
   pulses, and turns red in urgent mode.
3. **Top banner** (`#tg-ws-banner`) — Level 5.

Verified: badge state appears even when the strip itself is not rendered, because these surfaces are
independent of the pane-shell.

---

## 4. Persisted state schema

### `telegram-console-viewed-v1` (localStorage)
Array of signal decision ids that the operator has acknowledged (opened console while PENDING):

```json
["f0854586-64bc-560e-b49e-228b811020e7", "e1186d85-3a4b-5dbe-afc5-dbba4a6bbf6e"]
```

- Unread = `PENDING ids − viewed ids`.
- Pruned to last 300 ids; stale ids dropped when a signal leaves PENDING.
- Used by Level 3 (NEW vs +N) and Level 7 (seen/opened).

### `telegram-console-seen-pending-v1` (localStorage)
Decision ids already notified via desktop toast (Level 2 of the earlier notification work; prevents
duplicate toasts). Separate from viewed-state.

---

## 5. Acceptance tests

| # | Test | Result |
|---|---|---|
| 1 | Simulated PENDING injected → badge turns red `(+1)` | ✅ PASS |
| 2 | Unread counter increments (`(1 NEW)`) before console opened | ✅ PASS |
| 3 | Pulse starts at 2.4s cadence | ✅ PASS |
| 4 | Opening console clears unread → `(+1)` | ✅ PASS |
| 5 | Urgent mode (<5 min) → `🚨 (URGENT)` + red highlight | ✅ PASS |
| 6 | Multiple PENDING aggregate (`(+2)`, `(2 NEW)`) | ✅ PASS |
| 7 | Removal when no PENDING remains → reset to `TELEGRAM (0 pending)` | ✅ PASS |
| 8 | Collapsed strip → badge still visible on nav row + floating button + banner | ✅ PASS |
| 9 | Taskbar/window-title fallback `(1) Hermes` / `(URGENT) Hermes` | ✅ PASS |

### Simulate PENDING (test harness)
The overlay header exposes **`🧪 Simulate PENDING`**. It builds a fake signal object and renders it
through the badge pipeline. **Isolation verified:** the handler only assigns `lastPending` and calls
`renderBadges()` / `notifyDesktop()` (local Web Notification). It performs **no** `rest('/reply')`,
`fetch`, approval, or order-execution call (grep of the handler confirms 0 backend invocations). It
cannot trigger live Telegram bot messages or trades. A real PENDING from the journal (when one
exists) will supersede the mock on the next 20s poll.

---

## 6. Files

| File | Purpose |
|---|---|
| `plugin.js` (deployed) | All badge logic, CSS, rendering |
| `ALERT_BADGE_TEST_REPORT.md` | This report |

No engine files, config, or strategy/risk/execution modules were modified.
