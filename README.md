# trading-bot

A once-a-day swing-trading bot for an Alpaca cash account. It runs on an
always-on Mac. Each weekday it pulls prices and news, asks an AI model for
trade ideas, runs every idea through hard-coded guardrails, and places only
the orders that pass.

**The model proposes. The guardrails decide.** The guardrails are plain
Python with no AI in them, so a bad article, a confused model or a prompt
injection can't talk its way past them.

## Status

| Piece | State |
|---|---|
| Guardrails (`guardrails.py`) | done, tested |
| Strict reply parser (`parse.py`) | done, tested |
| Limits config (`config.py`) | done, tested |
| Alpaca client: account, positions, orders, stops | next |
| Data pull: price bars, Alpaca news | next |
| Model adapter: `claude -p` / `agy -p` | next |
| Daily report and heartbeat | next |
| Runner, launchd schedule, log-only mode | next |

## How a run will work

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
