# Reference

## Pipeline stages

| Stage | What it does |
|---|---|
| Source | RSS/Atom (stdlib parser) and Reddit (OAuth). Emits one normalized item shape. |
| Normalize, dedup, store | SQLite. Stable id (feed GUID, else content hash). An item reported once is never reported again. Items kept 180 days. |
| Prefilter | Deterministic rules (age, keywords). Only new candidates reach a model. |
| Curate | One model call judges candidates against the task's criteria, assigns `act` or `fyi`, and writes the one-line bullet. |
| Render | Telegram HTML, one phone screen, each bullet linked to its item. |
| Deliver | Telegram send with confirmed success. |

Tasks are YAML files in your config home. Adding one needs no code change and no restart. Each declares sources, criteria, schedule, a required `provider:model`, renderer, channel and urgency (`digest` or `urgent`; `prompt` was removed, D41). Three templates ship in `templates/tasks/`: `changelog-watch`, `multi-subreddit` and `rss-generic`. Their criteria are placeholders to rewrite.

There is no heartbeat message. Liveness comes from an external watchdog that a clean run pings and an unhealthy one does not. An empty run is normal: `after_prefilter: 0` means every unreported item was older than the task's `max_age_days`.

## Safety controls

- The curation model has no tools, filesystem or network (R20). Gemini and Anthropic are plain HTTPS calls. The Claude adapter runs with an empty allow-list, a deny list and no MCP.
- Every item is wrapped in `<untrusted_item>` tags it cannot close. An injection attempt is reported as a finding (R29, R30).
- Model output is parsed strictly, and any item id it was not sent is discarded (R31).
- State advances only after confirmed delivery, and only for items the renderer showed (R14).
- 404s, parse failures, timeouts and a feed stuck on HTTP 304 are reported (R36, D30).
- The runner scrubs its environment. Credentials live in 0600 files outside the repo (R32, R33). A path-confinement hook can be armed with `CLAUDE_CONFINE_ROOTS` (you supply the hook).

## Commands

```bash
bin/curated-digest task list                  # schedules, models, what is due
bin/curated-digest task run <id> --dry-run    # real output, no state written
bin/curated-digest task run <id> --model gemini:gemini-3.7-flash   # try another model once
bin/curated-digest task sent [<id>] -n 5      # digests as they were actually delivered (a bundle under its own id)
bin/curated-digest status                     # harness counts and anything needing attention
bin/curated-digest health                     # self-check, pings the watchdog if clean
bin/curated-digest pause                      # stop new runs without killing work in flight
bin/curated-digest notify alerts disk --title "Disk is full" --ttl 86400   # leave a state for an inbox task (D46); --resolve clears it
bin/curated-digest callbacks                  # answer button taps for 50s, then exit (D43)
bin/curated-digest edition init               # fictional sample edition in <config home>/edition/ (D47)
bin/curated-digest edition check              # validate edition.yaml and channels/*.yaml
bin/curated-digest edition build [--date D] [--no-publish]   # writers -> stored cards -> site; exit 1 if any channel is stale/unavailable, 2 on config errors
bin/curated-digest edition render [--date D] [--theme DIR] [--out DIR]   # re-render stored cards, runs no writers
```

## Configuration

The config home is `$CURATED_DIGEST_HOME`, else `$XDG_CONFIG_HOME/curated-digest`, else `~/.config/curated-digest`. `bin/curated-digest init` creates it (0700) and every file below, and never overwrites.

| File | Holds | Format |
|---|---|---|
| `tasks/*.yaml` | Your tasks | YAML: `id`, `source` (one `{type, url}` or a list of `{type, url, id}`), `criteria`, `schedule`, `model` (`provider:model`, or `verbatim:title` to deliver item titles with no model call, D39), `renderer`, `channel`, `urgency`, `heading`. Optional `link`, `window` (`HH:MM-HH:MM`, D33), `bullet` (`line` or `title+line`), `prefilter` (`max_age_days`, `include`, `exclude`), `actions` (up to 4 `{id, label}` buttons per delivered item, D43) |
| `tasks/<bundle>.yaml` | One message for several tasks (D45) | YAML: `id`, `kind: bundle`, `members` (task ids, display order), `schedule`, `renderer`, `channel`, `urgency` (`digest` only), `heading`; optional `window`. Each member says `schedule: bundled` and keeps its own sources, criteria, model and actions |
| `telegram.env` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, optional `TELEGRAM_ALLOWED_USER_ID` (the only user whose button taps count, D43) | `KEY=value`, mode 0600 |
| `gemini.env` | `GEMINI_API_KEY` (for `gemini:` models) | `KEY=value`, mode 0600 |
| `anthropic.env` | `ANTHROPIC_API_KEY` (for `anthropic:` models; read from this file only, never from the environment, D42) | `KEY=value`, mode 0600 |
| `reddit.env` | `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USER_AGENT` | `KEY=value`, mode 0600 |
| `curated-digest.env` | `CURATED_DIGEST_HC_PING_URL` (watchdog) | `KEY=value`, mode 0600 |
| `checks/` | Scripts for `shell` sources. Commands run from the config home | Executables: exit 0 healthy, 1 a finding (stdout is the item), anything else broken (D32) |
| `edition/edition.yaml` | The edition (D47) | YAML: `title`, `channels` (ids, tile order); optional `theme` (dir), `site_dir`, `limits` (`max_blocks_per_screen`, `max_chars_per_screen`). Relocate with `$CURATED_DIGEST_EDITION_DIR` |
| `edition/channels/<id>.yaml` | One channel (D47) | YAML: `id` (the file name), `title`, `writer` (`{type: shell, command, timeout?}` runs a command with no shell and a scrubbed environment, stdout is the card; `{type: file, path}`); optional `max_screens` (1..6, default 3), `accent` (theme token, default `accent-N` by position) |
| `voice.md` | The voice the digest is written in | Plain text. Defaults to `prompts/voice.md` |

Editions are stored under `<state dir>/edition/editions/<date>/` (one card per channel plus `edition.json`) and published to `<state dir>/edition/site` unless `site_dir` says otherwise. The site directory is replaced wholesale and carries a `.edition-site` marker; publishing refuses a non-empty directory without it.

State (ledger, item store, pause flag) lives in `$CURATED_DIGEST_STATE_DIR`, else `$XDG_STATE_HOME/curated-digest`, else `~/.local/state/curated-digest`. Back it up with `bin/backup-state.sh`, which uses SQLite's backup API.

Path overrides and defaults are in [.env.example](../.env.example). Rate-limit signatures, retry caps and the $10 per-run spend ceiling are in `config/harness.yaml`. `.identifiers.local` (repo root, git-ignored) lists terms that must never be published. `make check` and the pre-push hook (`make hooks`) fail on any match. `bin/curated-digest check` validates the configuration and says how to fix each problem.

## Extending

- **Source types:** `rss`, `reddit`, `greenhouse` and `ashby` (public job-board APIs, filtered by `office_id=` or `location=` in the url, D35), and `shell`, a check that runs on the host: `{type: shell, id: disk, run: "checks/disk-space.sh 90"}`. Keep volatile numbers out of a check's first line of output: it is the item's identity, so a standing problem is reported once. `shell-items` takes `run` the same way and reports several findings, one JSON object per line (`{"id", "title", "body", "url"}`), each its own item (D44). `inbox` is for other programs on the host: `{type: inbox, id: alerts}` reads `<inbox_dir>/alerts/*.json` (`$CURATED_DIGEST_INBOX_DIR`, else `<state dir>/inbox`). Each file is the current state of one condition: `{"title": ..., "body"?, "link"?, "state"?: "open"|"resolved", "expires"?: epoch}`. Writing opens or updates it, deleting it or `"state": "resolved"` resolves it, and a recurrence alerts again (D37). The id must match `^[a-z0-9][a-z0-9_-]{0,40}$`. Files carry no urgency; the task decides that. Use `model: verbatim:title` so the text is rendered, never read by a model. A missing directory is quiet; an unparseable file shows as `inbox: unreadable entry <key>`; over 50 entries is a broken source (D46).
- **Buttons (D43):** add `actions: [{id: up, label: "👍"}, {id: down, label: "👎"}]` to a task, set `CURATED_DIGEST_ACTION_HANDLER` to your program, and run `bin/curated-digest callbacks` from `systemd/curated-digest-callbacks.timer` (every minute). A tap runs `<handler> <task_id> <action_id> <item_id>` with no shell and a 30s timeout; its first stdout line is the answer shown on the phone. Nothing else may poll the same bot.
- **A source:** a module in `curated_digest/sources/` that returns normalized `Item`s and raises `SourceError` on failure, never an empty list (R36). Register its `type` in `dispatch.SOURCE_TYPES` and in the allowed types in `task.py`. Anything a judgment needs is computed here, not by the model (R19a).
- **A provider:** one adapter in `curated_digest/providers/` with `complete(prompt, model) -> Completion`, registered by name. It must have no tool layer, or a locked-down one (R20, D28).
- **A channel or renderer** (`dispatch.CHANNELS` / `RENDERERS`): channels send and return confirmed success only (R14). Renderers turn judgments into an artifact and report which item ids they showed (R28).

Add a fixture test for every new parser and an injection case for every new path model text can take (R47, R48).
