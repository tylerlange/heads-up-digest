# Heads Up

![The Telegram digest on a phone beside the morning edition front page on an eReader, drawn to scale](docs/assets/banner.png)

## What it is

Heads Up watches the sources you care about (RSS, release notes, subreddits, checks on your own host), has an AI model pick out what's worth your time, and delivers it on two surfaces:

- **Digest.** A short Telegram message on a schedule, each line marked act or FYI.
- **Edition.** A nightly paged website for a reading device: one channel per topic, written by your own scripts or by a model, read like a morning paper.

You describe what matters in plain language, like "Tell me when a tool I use ships a breaking change or a security fix."

**Digest features.**
- Watches RSS/Atom feeds, subreddits, public job boards and host checks.
- One YAML task per watch, each with its own criteria and schedule.
- Optional bundles: several tasks delivered as one message, verdict line first ("3 need you · 2 FYI"), urgent alerts still on their own ([D45](docs/DECISIONS.md)).
- One-screen digest, each line linked and marked act or FYI.
- Never repeats an item.
- Optional buttons on each item (feedback, one-tap approvals) that run your own handler. Taps are the only input it accepts; messages to the bot do nothing.

**Edition features.**
- A front page: one lead story, then a one-line index of every other channel with its headline fact and reading time. Channels with nothing for you today move to an "In brief" page or sit the day out ([D64](docs/DECISIONS.md), [D67](docs/DECISIONS.md), [D63](docs/DECISIONS.md)).
- Pages sized to the screen: a long channel continues on a second page instead of scrolling ([D74](docs/DECISIONS.md)).
- Charts drawn as inline SVG: sparklines, bars, quote panels and figure grids, readable in greyscale ([D53](docs/DECISIONS.md), [D66](docs/DECISIONS.md)).
- One-tap answers: a card may ask a question with up to four fixed answers, and a tap runs your handler ([D48](docs/DECISIONS.md), [D68](docs/DECISIONS.md)).
- Optional reading signals for you alone: which pages were opened and for how long, and which channels you flagged as not worth reading ([D69](docs/DECISIONS.md), [D73](docs/DECISIONS.md), [D56](docs/DECISIONS.md)).
- A stale or broken channel says so with its last good card; it never looks like a quiet day.

## Architecture

```
sources -> dedup -> prefilter -> curate (model) -> render -> deliver      (digest)
writers -> card (JSON) -> validate -> store -> render (theme) -> publish   (edition)
```

- **Prefilter.** Rules first. Only new items reach the model.
- **Curate.** The model has no tools, files or network. Its output is parsed strictly.
- **Deliver.** Items are marked sent only after Telegram confirms.
- **Failures.** Broken sources raise errors. A watchdog alerts if runs stop.
- **Harness.** A work ledger survives restarts and rate limits.
- **Buttons.** A tap from the allowlisted user runs your handler with ids from the store, never with text from the tap ([D43](docs/DECISIONS.md)).
- **Cards.** A channel's writer (a command, a file, or a model over the channel's sources) produces a JSON card. Cards are untrusted and validated against a closed schema; a model may not write charts, questions or links it was not given ([D47](docs/DECISIONS.md), [D49](docs/DECISIONS.md)).
- **Answers.** A small loopback service behind your reverse proxy records taps from the pages and runs your handler, once per token ([D48](docs/DECISIONS.md)).

Details: [REQUIREMENTS](docs/REQUIREMENTS.md), [DECISIONS](docs/DECISIONS.md), [HARNESS](docs/HARNESS.md), [REFERENCE](docs/REFERENCE.md).

## Edition

One HTML file per page with plain links, built for browsers on paper-like displays. Every page works without script; one first-party script adds instant page turns, swipe, one-tap answers and a "Today's edition is ready" line ([D71](docs/DECISIONS.md), [D73](docs/DECISIONS.md)). A theme turns stored cards into pages, so a redesign is a re-render with no writers run. "Add to Home screen" opens it full screen ([D50](docs/DECISIONS.md)).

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

To publish, point a static web server at the site directory and, for answers, proxy the answer path to the service. Setup, the card schema and the answer service: [REFERENCE](docs/REFERENCE.md#edition). Cards and themes: [card contract](curated_digest/edition/card.py), [theme contract](curated_digest/edition/theme/README.md).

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

Agent-assisted setup (digest): [AGENT-SETUP](docs/AGENT-SETUP.md).

## About

Built by Tyler Lange directing Claude Code ([build loop](tools/PLAYBOOK.md)), gated by tests on every commit. MIT license.
