# trading-bot

## Active: deterministic weekly rule, dry and paper-only (`trading_bot.weekly`)

A rules-only weekly trend filter for SPY, EFA, IEF and GLD. It produces DRY
targets and a research backtest. It has **no order-submission code** (not
a flag: the code does not exist), no scheduling, and no model in the loop.
The only network code is an optional, read-only GET of the paper account.

### The rule

- **Total-return close:** forward-built from split-adjusted closes plus
  split-adjusted cash distributions on their ex-dates.
- **Weekly decision:** after the close of the calendar's last *scheduled*
  session of each week (holiday-shortened weeks count), a symbol is IN when
  its total-return close is strictly above the mean of its last 40
  completed week closes, counting the week that just closed. IN = 10%
  target, otherwise 0%. Four sleeves, at most 40% gross. Fewer than 40
  weeks of history = 0%.
- **Eligibility:** the next regular session, never the deciding close.
- **Daily exit diagnostic (log only):** each close vs the mean of the 39
  completed week closes before the current week. Logged, never acted on.
- **Closing-drawdown rule (separate):** drawdown of closing equity from its
  closing peak. At 8% or more, no sleeve may increase until equity is back
  at the prior peak (trims still allowed). At 12% or more, a persistent
  halt: zero targets eligible next session and every session after. Both
  are dry intents.
- **Research fill proxy:** the backtest applies each target at the
  eligibility session's official open. A 9:45-10:00 ET paper window would
  be a separate measurement and is not implemented or deployed.

Replay assumptions: cash earns nothing, no fees or slippage, fractional
units, distribution cash credited on the ex-date to units held at the prior
close, and every eligible weekly target resets all sleeves to their target
weight (subject to the freeze).

### Data (local files only)

```
DATA/calendar.csv            session,close_et      scheduled sessions; must list the next session
DATA/bars/SPY.csv            date,open,close       split-adjusted, one row per session
DATA/distributions/SPY.csv   ex_date,amount        split-adjusted cash per share (header only if none)
```

The run stops on a repeated or out-of-order date, a missing session, a bar
on a non-session day, a bar for a session that had not closed by the run
time, data that ends before the last closed session, or a calendar that
doesn't list the next session. Nothing is ever sorted, filled or
de-duplicated silently.

### Commands

```sh
# research backtest
python -m trading_bot.weekly.backtest --data DATA --out backtest.json

# dry run as of a given time (always pass the time; the clock is never read)
python -m trading_bot.weekly.dryrun --data DATA \
  --as-of 2026-12-18T18:00:00-05:00 --state state.json --out report.json
```

The state file records the last session processed and any halt. The
program never clears a halt; clearing it is a deliberate edit of that file.
A run whose time is before the last recorded session is refused.

### Optional paper account probe

One GET to `https://paper-api.alpaca.markets/v2/account`. The URL is fixed,
redirects are refused, proxy variables are ignored, and only `status`,
`currency`, `trading_blocked` and `account_blocked` are read. Errors show
an HTTP status at most. Keys are never stored in files: keep them in
Keychain and pass them for one command only.

```sh
security add-generic-password -a "$USER" -s alpaca-paper-key-id -w   # prompts
security add-generic-password -a "$USER" -s alpaca-paper-secret -w   # prompts

ALPACA_PAPER_KEY_ID="$(security find-generic-password -s alpaca-paper-key-id -w)" \
ALPACA_PAPER_SECRET_KEY="$(security find-generic-password -s alpaca-paper-secret -w)" \
python -m trading_bot.weekly.paper_probe
```

The dry run can include the same probe with `--probe-paper-account`. Without
that flag it does not read the environment at all.

---

## Disabled: model-driven order scaffold

Everything below describes the earlier design (`guardrails.py`, `parse.py`,
`models.py`, `config.py`). It is **disabled**: there is no runner for it and
the weekly package never imports it. Its per-order stop prices belong to
that design only and have nothing to do with the weekly rule.

A once-a-day swing-trading bot for an Alpaca cash account, where an AI
model proposes trades and hard-coded guardrails decide which may be placed.

| Piece | State |
|---|---|
| Guardrails (`guardrails.py`) | done, tested, disabled |
| Strict reply parser (`parse.py`) | done, tested, disabled |
| Limits config (`config.py`) | done, tested, disabled |
| Broker client, model adapter, runner, schedule | not built |

## How a run would work

1. Exit if the market is closed.
2. Pull settled cash, positions, open orders, prices and news from Alpaca.
3. Send all of it to the model, which must reply in a fixed JSON format.
4. `parse.py` rejects the whole reply if anything about it is off.
5. `guardrails.py` approves or rejects each order against your limits.
6. In `live` mode, place the approved orders and their stops. In
   `log_only` mode, just log them.
7. Send the daily report. No report means something broke.

## Guardrails

Full list in the docstring at the top of `guardrails.py`. In short:

- **Stops everything:** kill switch file, market closed, or the model
  proposing more orders than allowed.
- **Stops buys, allows sells:** equity under your floor, or the daily loss
  limit hit.
- **Per order:** allowlist only, a stop on every buy, position-size caps,
  max open positions, settled cash only, no shorting, one order per ticker
  per run, daily order cap.

An empty allowlist or zeroed limits mean the bot can't buy anything. It
fails closed.

### Whole vs fractional shares

Alpaca only accepts fractional-share orders, stops included, as day
orders. A stop on a fractional position expires at the close.

- `share_mode = "whole"`: whole shares only. Stops stay at Alpaca between
  runs, so a missed run leaves positions protected.
- `share_mode = "fractional"`: any dollar amount, but the bot has to place
  the stops again every morning, so positions are only protected while the
  laptop is running.

## Kill switch

```sh
touch STOP   # stop all trading
rm STOP      # resume
```

You can also close everything from the Alpaca app.

## Billing for the AI step

The model runs through a CLI signed in to your subscription, not an API key:

- **Claude:** `claude -p`, signed in to your Claude plan. Don't set
  `ANTHROPIC_API_KEY` on the laptop, or Claude Code bills the API instead.
  Run `/status` in Claude Code to check which account it's using.
- **Gemini:** the Antigravity CLI (`agy -p`), signed in to your Google AI
  plan.

## Setup (dev)

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
cp .env.example .env && chmod 600 .env
cp config/limits.example.toml config/limits.toml   # then set your numbers
```

`.env` and `config/limits.toml` are gitignored.
