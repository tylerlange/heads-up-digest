# Heads Up

## What it is

Heads Up watches the feeds you care about (RSS, release notes, subreddits), has an AI model pick out what's worth your time, and sends it to Telegram as a short digest. It runs on a schedule.

You describe what matters in plain language, like "Tell me when a tool I use ships a breaking change or a security fix."

**Features.**
- Watches RSS/Atom feeds and subreddits.
- One YAML task per watch, each with its own criteria and schedule.
- Optional bundles: several tasks delivered as one message, verdict line first ("3 need you · 2 FYI"), urgent alerts still on their own ([D45](docs/DECISIONS.md)).
- One-screen digest, each line linked and marked act or FYI.
- Never repeats an item.
- Optional buttons on each item (feedback, one-tap approvals) that run your own handler. Taps are the only input it accepts; messages to the bot do nothing.

## Architecture

```
sources -> dedup -> prefilter -> curate (model) -> render -> deliver
```

- **Prefilter.** Rules first. Only new items reach the model.
- **Curate.** The model has no tools, files or network. Its output is parsed strictly.
- **Deliver.** Items are marked sent only after Telegram confirms.
- **Failures.** Broken sources raise errors. A watchdog alerts if runs stop.
- **Harness.** A work ledger survives restarts and rate limits.
- **Buttons.** A tap from the allowlisted user runs your handler with ids from the store, never with text from the tap ([D43](docs/DECISIONS.md)).

Details: [REQUIREMENTS](docs/REQUIREMENTS.md), [DECISIONS](docs/DECISIONS.md), [HARNESS](docs/HARNESS.md), [REFERENCE](docs/REFERENCE.md).

## Edition

An optional second surface for a reading device ([D47](docs/DECISIONS.md)): a nightly static site, one tile per channel on a home screen, each tile opening a few paginated screens and ending on an "end of edition" page. One HTML file per screen, plain links, no JavaScript, built for browsers on paper-like displays. Each channel's writer (a command, or a file) produces a JSON card; a theme turns cards into pages, so a redesign is a re-render with no rebuild.

```bash
bin/curated-digest edition init     # fictional sample in <config home>/edition/, never overwrites
bin/curated-digest edition check    # validate edition.yaml and channels/*.yaml
bin/curated-digest edition build    # write, store, render, publish; exit 1 if a channel is stale or unavailable
bin/curated-digest edition render --theme DIR --out DIR   # re-render stored cards, no writers run
bin/curated-digest edition answers serve   # optional: fixed-answer taps from the page, loopback only (D48)
bin/curated-digest edition answers list --json   # recorded answers
bin/curated-digest edition views list --json [--days N]   # page loads the beacon recorded (D69)
bin/curated-digest edition dwell list --json [--days N]   # how long each page was visible (D73)
```

A card may ask a question with up to four fixed answers ([D48](docs/DECISIONS.md)). Each answer is a one-button form: one tap records it and runs your action handler ([D68](docs/DECISIONS.md)); a link to the confirm page still works. No free text, one answer per question, off unless `answers_url` is set.

Cards and themes: [card contract](curated_digest/edition/card.py), [theme contract](curated_digest/edition/theme/README.md).

## Install

Python 3.10+ and PyYAML.

```bash
# "Use this template" on GitHub, then:
git clone https://github.com/<you>/<your-copy>.git && cd <your-copy>
bin/curated-digest demo                     # offline, no keys

bin/curated-digest init --task changelog-watch
$EDITOR ~/.config/curated-digest/telegram.env ~/.config/curated-digest/gemini.env
$EDITOR ~/.config/curated-digest/tasks/changelog-watch.yaml   # replace REWRITE: lines
bin/curated-digest check
bin/curated-digest task run changelog-watch --dry-run         # nothing sent
```

To schedule: copy `systemd/` to `~/.config/systemd/user/` and enable `curated-digest-tick.timer`. Needs a Gemini key, an Anthropic API key (`anthropic:` models, billed per token), or the `claude` CLI (subscription), plus a Telegram bot. The Gemini and Anthropic providers are only mock-tested, so dry-run first.

### Notify from your own scripts

A script on the same host can raise an alert without holding the bot token. A task with `source: {type: inbox, id: alerts}` and `model: verbatim:title` delivers whatever lands in that inbox; the script only writes a file (D46):

```bash
bin/curated-digest notify alerts backup-stale --title "Backups are stale" --body "newest is 5 days old"
bin/curated-digest notify alerts backup-stale --resolve    # condition cleared; a recurrence alerts again
```

Agent-assisted setup: [AGENT-SETUP](docs/AGENT-SETUP.md).

## About

Built by Tyler Lange directing Claude Code ([build loop](tools/PLAYBOOK.md)), gated by tests on every commit. MIT license.
