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

Tasks are YAML files in your config home. Adding one needs no code change and no restart. Each declares sources, criteria, schedule, a required `provider:model`, renderer, channel and urgency (`digest` or `urgent`; `prompt` was removed). Three templates ship in `templates/tasks/`: `changelog-watch`, `multi-subreddit` and `rss-generic`. Their criteria are placeholders to rewrite.

The edition is a second renderer over the same sources, store and providers; see [Edition](#edition).

There is no heartbeat message. Liveness comes from an external watchdog that a clean run pings and an unhealthy one does not. An empty run is normal: `after_prefilter: 0` means every unreported item was older than the task's `max_age_days`.

## Safety controls

- The curation model has no tools, filesystem or network (R20). Gemini and Anthropic are plain HTTPS calls. The Claude adapter runs with an empty allow-list, a deny list and no MCP.
- Every item is wrapped in `<untrusted_item>` tags it cannot close. An injection attempt is reported as a finding (R29, R30).
- Model output is parsed strictly, and any item id it was not sent is discarded (R31).
- State advances only after confirmed delivery, and only for items the renderer showed (R14).
- 404s, parse failures, timeouts and a feed stuck on HTTP 304 are reported (R36).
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
bin/curated-digest notify alerts disk --title "Disk is full" --ttl 86400   # leave a state for an inbox task; --resolve clears it; --tier fyi lets a show: act bundle withhold it
bin/curated-digest callbacks                  # answer button taps for 50s, then exit
bin/curated-digest edition init               # fictional sample edition in <config home>/edition/
bin/curated-digest edition check              # validate edition.yaml and channels/*.yaml
bin/curated-digest edition build [--date D] [--no-publish]   # writers -> stored cards -> site; exit 1 if any channel is stale/unavailable, 2 on config errors
bin/curated-digest edition render [--date D] [--theme DIR] [--out DIR]   # re-render stored cards, runs no writers (never mints answer tokens)
bin/curated-digest edition views list [--json] [--days N]   # recorded page views, oldest first
bin/curated-digest edition dwell list [--json] [--days N]   # recorded reading time per page view, oldest first
bin/curated-digest edition answers serve [--bind A] [--port 8771] [--prefix /p] [--allow-non-loopback]   # the answer service; loopback only by default
bin/curated-digest edition answers list [--date D] [--json]   # recorded answers, for other programs
bin/curated-digest edition answers mint-external --date D --channel ID --file PATH   # Tokens for asks that are in no card; prints {"<ask id>": "<token>" | null}
```

## Configuration

The config home is `$CURATED_DIGEST_HOME`, else `$XDG_CONFIG_HOME/curated-digest`, else `~/.config/curated-digest`. `bin/curated-digest init` creates it (0700) and every file below, and never overwrites.

| File | Holds | Format |
|---|---|---|
| `tasks/*.yaml` | Your tasks | YAML: `id`, `source` (one `{type, url}` or a list of `{type, url, id}`), `criteria`, `schedule`, `model` (`provider:model`, or `verbatim:title` to deliver item titles with no model call), `renderer`, `channel`, `urgency`, `heading`. Optional `link`, `window` (`HH:MM-HH:MM`), `bullet` (`line` or `title+line`), `prefilter` (`max_age_days`, `include`, `exclude`), `actions` (up to 4 `{id, label}` buttons per delivered item), `media` (a directory, `$VAR` and `~` expanded; see Pictures below) |
| `tasks/<bundle>.yaml` | One message for several tasks | YAML: `id`, `kind: bundle`, `members` (task ids, display order), `schedule`, `renderer`, `channel`, `urgency` (`digest` only), `heading`; optional `window`, `link` (`{text, url}`: one standing `https://` link, shown under the verdict line of any message the bundle sends and never a reason to send one; text one line, at most 60 characters), `show` (`all` default, or `act`: only findings that need action, plus broken lines; FYI is settled as withheld and never sent later; an inbox note is withheld only if it declares `tier: fyi`). Each member says `schedule: bundled` and keeps its own sources, criteria, model and actions |
| `telegram.env` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, optional `TELEGRAM_ALLOWED_USER_ID` (the only user whose button taps count) | `KEY=value`, mode 0600 |
| `gemini.env` | `GEMINI_API_KEY` (for `gemini:` models) | `KEY=value`, mode 0600 |
| `anthropic.env` | `ANTHROPIC_API_KEY` (for `anthropic:` models; read from this file only, never from the environment) | `KEY=value`, mode 0600 |
| `reddit.env` | `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USER_AGENT` | `KEY=value`, mode 0600 |
| `curated-digest.env` | `CURATED_DIGEST_HC_PING_URL` (watchdog) | `KEY=value`, mode 0600 |
| `checks/` | Scripts for `shell` sources. Commands run from the config home | Executables: exit 0 healthy, 1 a finding (stdout is the item), anything else broken |
| `edition/edition.yaml` | The edition | YAML: `title`, `channels` (ids, tile order); optional `theme` (dir), `site_dir`, `limits` (`max_blocks_per_screen`, `max_chars_per_screen`), and the answers keys: `answers_url` (a path such as `/morning/a`, or a full http(s) url; unset disables answers), `back_url` (where Cancel and Back go; default `../../`), `allowed_logins` (list of `Tailscale-User-Login` values), `allowed_hosts` (host[:port] list; the forwarded host must be one of them or the request gets 421), `answer_ttl_hours` (1..720, default 36), `views` (true or false, default true; with `answers_url` set, every page carries a 1x1 beacon image that the answer service records; `false` removes the beacon and the route), and `end: {feedback: true}` (the Not useful page says "Tap each one." with one button per channel, each its own ask and any number of them can be flagged; needs `answers_url`; channel ids must then be valid answer ids, `[a-z][a-z0-9_-]{0,15}` and not `all-good`; `build` and `render` warn on stderr above 12 channels), and `external_asks` (a list of channel-like ids that `edition answers mint-external` may mint under; each must differ from every channel id, `_end` and `all-good`; default none, and the command then refuses). Relocate with `$CURATED_DIGEST_EDITION_DIR` |
| `edition/channels/<id>.yaml` | One channel | YAML: `id` (the file name), `title`, `writer` (`{type: shell, command, timeout?}` runs a command with no shell and a scrubbed environment, stdout is the card; `{type: file, path}`; `{type: model, ...}` below); optional `max_screens` (1..6, default 3), `accent` (a palette name: blue, teal, green, olive, orange, brown, purple, magenta or grey; default by channel position), `lead` (true or false: the channel is the home page's lead block; the first one with a card wins), `inline` (true or false, default false; needs `lead: true`: when the card is one screen of plain `text` blocks and its text fits the front page with the index, the lead block shows the text in place of the detail and the channel has no page of its own; when it does not fit, nothing changes), `end_feedback` (true or false, default true; `false` leaves the channel out of the end-page "not worth reading" ask, for a channel that is itself a question or never skippable; the build records it in the channel's `edition.json` entry only when false), `placeholder` (true or false: the writer stores a stand-in a later step replaces; the home freshness line counts it as not OK until that step deletes `placeholder` from the channel's entry in `edition.json`) |
| `voice.md` | The voice the digest is written in | Plain text. Defaults to `prompts/voice.md` |

State (ledger, item store, pause flag) lives in `$CURATED_DIGEST_STATE_DIR`, else `$XDG_STATE_HOME/curated-digest`, else `~/.local/state/curated-digest`. Back it up with `bin/backup-state.sh`, which uses SQLite's backup API.

Path overrides and defaults are in [.env.example](../.env.example). Rate-limit signatures, retry caps and the $10 per-run spend ceiling are in `config/harness.yaml`. `.identifiers.local` (repo root, git-ignored) lists terms that must never be published. `make check` and the pre-push hook (`make hooks`) fail on any match. `bin/curated-digest check` validates the configuration and says how to fix each problem.

## Edition

The edition is the second surface: a nightly static site of per-channel cards. Setup in order:

1. `edition init` writes a fictional sample under `<config home>/edition/`: `edition.yaml` and one `channels/<id>.yaml` per channel (keys in [Configuration](#configuration)).
2. Give each channel a writer: a `shell` command or a `file` that produces a card (schema in `curated_digest/edition/card.py`, blocks below), or a `model` writer over the channel's sources.
3. `edition check`, then `edition build --no-publish` to see the cards, then `edition build` from a timer to publish.
4. Serve the site directory with any static web server. For questions on the pages, also run the answer service behind the same host (below).

### The `model` writer

```yaml
writer:
  type: model
  model: provider:model          # mandatory, no default (R8)
  sources:                       # same syntax as a task's `source:`
    - {type: rss, url: https://example.com/feed.xml}
  prompt: prompts/my-channel.md  # in the edition dir; your instructions to the model
  max_items: 40                  # 1..200, newest first
  max_screens: 1                 # 1..6, at most the channel's max_screens
  budget_usd: 0.50               # hard ceiling per build, retry included
  label: "Analysis, not advice"  # optional fixed line, added by the writer to every screen
```

The model gets the prompt file, the card schema and the items (inside `<untrusted_item>` tags, opaque ids) and nothing else: no tools, no files, no network. It returns `{"tile", "screens"}` as JSON; the writer adds `channel` and `generated_at`. A link is written `"url": "item:<id>"` and replaced with that item's real url; a raw URL, an unknown id, an `ask`, `quotes`, `bars`, `spark`, `rows`, `counts`, `columns`, `dots`, `sets`, `days`, `panels` or `hills` block, a tile `trend` or `fyi`, or any schema violation rejects the reply, gets one retry with the error, then the channel is stale or unavailable. A broken source, an empty result from every source, or an over-budget build does the same; a partial card is never written. A provider that reports no cost is charged at a pessimistic estimate, so a free local model still needs a `budget_usd` that covers the estimate (worst case about $0.45 for 40 full-length items at the defaults). `edition build --no-publish` still calls the model (it stores cards, mints nothing); `edition render` never does.

Market analysis (N4): allowed in a model channel that sets `label: "Analysis, not advice"`. Its sources must be public. The engine adds nothing but `sources` to the input, but it cannot stop a `shell` source from reading private data, so do not point one at holdings or accounts.

### Site and front page

The site is one HTML file per screen plus `theme.css`, `manifest.webmanifest` and `icon.svg`: every page links the manifest and sets `theme-color`, so "Add to Home screen" on the device opens it full screen (`display: standalone`, relative `start_url`). Editions are stored under `<state dir>/edition/editions/<date>/` (one card per channel plus `edition.json`) and published to `<state dir>/edition/site` unless `site_dir` says otherwise. The site directory is replaced wholesale and carries a `.edition-site` marker; publishing refuses a non-empty directory without it. A page name from the replaced site that the new one lacks becomes a small page that opens the front page (`<html data-moved>`), so an old bookmark never meets a 404. Bookmark the directory address, not a page inside it.

The home page is a front page: the lead channel as one bordered block in its accent colour (tag "Channel" plus " · N min" from 3 minutes, the tile fact as the headline, the tile detail under it), then one index row per other channel (accent bar, name over tile fact, "N m" from 3 minutes). Attention (`good`, `warn`, `bad` on the tile) is a stamp (`+`, `!`, `x`) before the name and nothing else. A lead needs a tile detail (one that only states the read time, `16 min read`, does not count); one that sat out, is unavailable or has no detail has no block, nothing else is promoted, and the index lists everything (a sat-out channel is simply absent). N is computed from the channel's screen text at 230 words a minute, rounded up, at least 1; a tile detail of the form `16 min read` overrides it. The tile detail shows on the lead only. A tile may also carry `trend` (2 to 60 finite numbers, deterministic writers only: a model reply carrying one is rejected): a mini sparkline drawn in the row's accent colour at the right of the row, before the minutes, and on the lead block beside its detail line. It decorates the stated fact and is hidden from screen readers; a channel without `trend`, and an unavailable channel, has none. A row also drops its mini sparkline when its channel name and fact would not fit beside it at 412px (the fact is the content); the lead always keeps its. An `inline` lead (see the channel keys) shows its screen's paragraphs in the block instead of the detail line (the headline is the screen title when it takes two lines at most, else the tile fact), is not a link and has no sparkline; the front page must fit 412 x 714 and 360 x 740 without scrolling with the normal index or the compact one, and the channel then has no page (an older edition's page name becomes the front-page redirect, as any page that is gone).

### In brief

A tile may carry `fyi` (JSON `true` or `false` only; default false): nothing in the card needs the reader today. A `fyi` channel is left off the front page's lead and index and shown on one last page, `brief.html` ("In brief"): a block per channel in edition order, each a link to the channel's first screen, with an accent bar, the channel title, the tile fact on one line and the tile detail (two lines at most) when there is one. The front page gets one more index row, "In brief" (neutral grey bar, no minutes), whose fact is the `fyi` channel titles joined with ", " unless an item is stamped (below); it counts toward the compact threshold. A channel that is stale, unavailable or a placeholder is always listed on the front page, whatever its card says (a fault is never "nothing for you"), and the lead is chosen only among listed channels; if every channel is `fyi` there is no lead and the index is the "In brief" row alone. Page order: the listed channels, then In brief (when any), then the end. A `fyi` channel's screens are reached from In brief: Back on its first screen and Next after its last both go to `brief.html`. Like `trend`, `fyi` is not accepted from a model (the reply is rejected); the instance sets it. A `fyi` card whose one screen only repeats its tile (the title and every line are the fact or the detail) has no page: the item is a plain block, not a link. A `warn` or `bad` tone puts the stamp before the item's name, puts the item first, and stamps the front page's In brief row, which then says that item's fact in place of the titles. Capacity at 412 x 714 without scrolling: ten items with a one-line detail (or none), seven when every detail takes two lines.

### Return panel

For a reader who skipped days. One channel (`return: true` in its channel file; at most one per edition, a `shell` or `file` writer, `max_screens` 1 or 2, not `lead`, no end-page button) is two screens built from the `rows` block: `{"type": "rows", "items": [{"label": "<=24 chars", "text": "<=90", "tag": "<=12, optional", "tone": "strong | quiet, optional"}]}`, 1 to 6 items, deterministic writers only (a model reply carrying one is rejected). The first screen is the panel on Home: its title is the headline, its blocks one optional `text` (the line under it) and then one `rows`, nothing else. The second is the catch-up page, any blocks (typically `rows`, then an `ask`), written as an ordinary page, `<channel id>-1.html`, whose Next goes to the day's first page. The channel title is the panel's small-caps tag.

`rows` draws each item as a small-caps label over a sentence with the tag in a box at the right. `strong` is a bold sentence, `quiet` a regular one. An item may add `goto` (a channel id): the renderer turns it into a link to that channel's first page today (the In brief page for a briefed channel, the catch-up page for the return channel itself) and the whole row is that one link with a full-line tag. A `goto` whose page is not in today's edition leaves a plain row. Every other tag is dashed and inert, so a full-line tag always means tappable. An item may add `accent` (a palette colour name, drawn as the front index's colour bar at the left) and `trend` (2 to 60 numbers, the index's small sparkline in the tag's place); the block may set `"dated": true`, which draws each label ("Sat 19 Dec") as a left column, day over date, with the sentence beside it. The fit estimate counts the link height, the bar, the column and the sparkline.

An `ask` may add `heading` (up to 30 characters) and `lines` (1 to 8 lines of up to 90): the ask is then drawn in one 3px box with the heading, the lines (a bullet each, none for a single line), the question and the buttons. Like every ask it is deterministic-only. The catch-up page's Next button reads "Today's <first channel> ›" when that fits, else the channel title.

`index.html` then holds the day's front page in `<div id="today" class="front">` and, after it, `<section class="return tile-<accent>">`. The default CSS shows the panel when the URL has no hash and the front page when it is `#today` (`.front:target`, no script), and every other page's link to Home is `index.html#today`. The panel's two buttons are "Just today" (`#today`, "about N min" over every other channel's read minutes) and "Catch up first" (the catch-up page, its own minutes). A card with one screen has no catch-up page and no second button. The channel is left out of the index, In brief, lead choice, page chain, read minutes, freshness count and end-page buttons. A sat-out return channel adds nothing to any page. A stale or unavailable one, or a stored card whose first screen is not `[text,] rows`, shows nothing: no panel, no `#today` links, so the day's edition is exactly what it would be without the channel (the build still reports the failure). With no other channel having a card there is no panel.

Fit: the renderer estimates the panel at both phone sizes (a failed card's taller freshness line included) and drops the last rows, then the line, until it fits, so list a writer's rows most important first and keep them to a line or two; the catch-up page is paged like any card page (a `rows` stack is cut by rows).

### Marked text

A `text` block takes four optional keys: `role` (1 to 14 characters), `figure` (1 to 9), `caption` (1 to 28) and `mark` (`key` or `doubt`). They are one line each. A figure, caption or mark needs a role; a caption needs a figure; a figure never goes with a mark; any other combination rejects the card. A model writer may use them.

```json
{"type": "text", "text": "Old failures hide new ones.", "role": "Why", "figure": "7 days", "caption": "the oldest red build"}
{"type": "text", "text": "Open the board before standup.", "role": "Do this", "mark": "key"}
{"type": "text", "text": "Flaky tests sort first.", "role": "The catch", "mark": "doubt"}
```

A role (and a figure with its caption) makes the paragraph a part: the role, figure and caption stand in an 84px margin (82px up to 380px wide) beside the prose, and the role is an `h2`. A role too wide for the margin sits above the prose instead. Roles are bold sentence case. The figure is 28px (22px over five characters), and steps down (20, 16px) until it fits the margin on one line. A `key` is a full-width block filled with the channel accent (`--field`: a brighter tone where black text on the accent would not pass 7:1), black text and 2px rules, the role as its tag. A `doubt` is a part with a 12px black and white striped edge. A text without these keys renders exactly as before, and source marks keep working on all of them.

### Chart blocks

Besides `heading`, `text`, `list`, `figures`, `table`, `quote`, `link` and `ask`, a card may hold data graphics. They are drawn as inline SVG, need no script and keep direction readable in greyscale (arrow glyph plus text, colour is extra).

```json
{"type": "quotes", "items": [{"name": "Northwind Index", "value": "4,120.55",
  "changes": [{"label": "day", "text": "+0.4%", "dir": "up"}], "spark": [4210, 4195, 4120.55]}]}
{"type": "bars", "title": "Change vs last week", "unit": "%", "baseline": 0,
 "items": [{"label": "Squat", "value": 8, "text": "+8%", "tone": "good"}]}
{"type": "spark", "label": "Weekly volume", "text": "-6%", "dir": "down", "tone": "bad", "usual": 17,
 "x_start": "12 wk ago", "x_end": "this wk", "values": [14, 15.2, 18.2]}
{"type": "spark", "label": "Weekly volume", "values": [14, 15.2, 18.2, 17, 19],
 "x_ticks": [{"at": 2, "label": "wk 3"}], "band": {"from": 1, "to": 3, "label": "deload"},
 "mark": {"at": 3.5, "label": "new plan"}}
{"tile": {"fact": "Up 3% this week", "trend": [14, 15.2, 18.2, 17, 19], "fyi": true}}
```

A `quotes` panel of four rows or more (the compact form) takes the spare height of its page: its rows grow to up to about twice their height and the sparklines grow with them; text and links under it keep theirs, and a full page is unchanged.

Limits: `quotes` 1 to 8 items, up to 2 `changes` each, `spark` 2 to 60 numbers; `bars` 1 to 8 items, `text` at most 16 characters, `tone` one of good/warn/bad/info/neutral; `spark` 2 to 60 `values`. `dir` is `up`, `down` or `flat` and is never inferred from text.

**`tone`: colour is stated, not derived from direction.** `dir` only draws the arrow. `tone` is `good` (green), `bad` (red) or `neutral` (black, the default when absent) and is accepted on a `figures` item's `delta`, a `quotes` item's `changes` entries, a `quotes` item (its sparkline) and a `spark` block. A card that sets only `dir` therefore renders black: a falling resting heart rate is `down` and `good`, falling sleep is `down` and `bad`, and the producer says which. Red is for a stated alarm only. On `bars` the existing item `tone` also accepts `neutral` (a black bar); an untoned bar keeps the channel accent. The arrow, a minus sign and the bar stripes carry meaning without colour.

`spark` also takes `usual` (a number): it is drawn as a dashed line labelled "usual <value>" and is included in the scale. `x_start` and `x_end` (optional strings, at most 14 characters, e.g. "12 wk ago" and "this wk") label the first and last points under the chart; nothing is drawn unless given. The chart always labels the low and high of its scale at the ends of its left axis and labels the last point. It also draws a tint under the line and a hairline at the midpoint of the scale with its own label (rounded half up to the precision of the low and high labels, and drawn at the rounded value; none when it rounds onto the low or high, on a flat series, or when `usual` is set). Three more optional keys: `x_ticks` is 1 to 4 `{"at": <index>, "label": <string>}` (an integer index into `values`) drawn as short marks on the bottom axis with the label under it (a label that would crowd the start or end label or another tick label is left out, the mark stays); `band` is `{"from": <index>, "to": <index>, "label": <optional string>}` with `from` less than `to`, a shaded range with dashed edges and its label at the top; `mark` is `{"at": <number from 0 to len(values)-1>, "label": <string>}`, a solid vertical rule with its label beside it at the top (a band label is left out when it would sit on the mark's). Labels are at most 14 characters. A quotes row's sparkline also gets the tint. `bars` draws a zero line, its `unit` in the title, and each value in a column beside the bars. Numbers are finite (no NaN or infinity, no strings). A `figures` item may add `delta: {text, dir, tone?}` (also deterministic-writer only: a model reply carrying one is rejected). Any unknown key rejects the card.

Two more chart blocks are for deterministic writers only (a model reply carrying either is rejected):

```json
{"type": "counts", "items": [{"label": "Books", "count": 7, "target": 10, "stretch": 14}]}
{"type": "columns", "label": "Pages a week", "values": [262, 219, 291], "highlight": 2,
 "highlight_label": "last 2 wks", "usual": 252, "x_start": "3 wk ago",
 "notes": [{"at": 1, "title": "Last test", "text": "210 pages, May 4"}, {"at": 3.4, "title": "Next talk"}]}
{"type": "dots", "title": "Rowing, 12 min piece", "unit": "m/m", "shape": "round",
 "points": [{"date": "2026-10-08", "value": 152}, {"date": "2026-10-22", "value": 148}, {"date": "2026-11-19", "value": 157}],
 "end": "2026-12-01", "now": {"text": "157 m/m"}, "note": "9 pieces since Aug 6"}
{"type": "sets", "items": [{"label": "Goblet squat", "count": 4, "text": "8-10"}]}
{"type": "days", "items": [{"label": "Today", "high": 18, "low": 4, "chance": 5, "sky": "cloudy"},
 {"label": "Thu", "high": 27, "low": null, "chance": 65, "sky": "snow"}, {"label": "Fri", "high": 33, "low": 17, "chance": null, "sky": "sunny"}],
 "mark": {"value": 32, "text": "32F freezing"}}
```

`counts` has 1 to 4 items: `label` 1 to 12 characters, `count` an integer 0 to 999, `target` 1 to 40 and an optional `stretch` above the target, up to 60. Every row's target stands on one shared vertical line, so block width differs per row. A filled block is done, a hollow one with a 2px outline is to go; past the line a dashed block is a stretch not reached and a filled one is done past the target (with no stretch, as many extra filled blocks as fit). It is neutral: no tone, only the accent. Each row has an `aria-label` such as "Books: 7 of 10, stretch 14".

`columns` has `label` (1 to 40 characters) and 2 to 26 `values` (numbers, 0 or more). `highlight` (1 to the number of values) paints the last that many columns in the accent, the rest grey; `highlight_label` (up to 14 characters, needs `highlight`) and `x_start` (up to 14) label the bottom row. The largest and the last value are written above their columns. `usual` is a dashed line with "usual <n>" right of the last column. `notes` is 1 or 2 of `{"at", "title" (1 to 28), "text" (optional, up to 34)}`: a 2px vertical rule with its text beside it. `at` is a position along the values, fractional allowed (0 is the first column's centre, the last index the last column's), never negative; the rule stands on the nearest column and ends at its top; an `at` past the last column is a date ahead and stands in the free strip right of the columns with its label right-aligned above it. Two notes are one on the columns and one ahead. Like `spark` it takes the spare height of its page.

`dots` (a time series, one mark a dated value): `title` 1 to 44 characters, `unit` 1 to 4, optional `sub` (60) and `note` (60, one line), `shape` `round` (default) or `square`, 2 to 72 `points` of `{"date": "YYYY-MM-DD", "value": <number, 0 or more>}` (real dates, never descending; several may share a date), an optional `end` (a date not before the last point: the right end of the time axis, default the last point's date), an optional `now` (`{"text"}` 1 to 10: the last point drawn as the larger accent mark, its text beside it in a column right of the history, and a dashed line across the history at its value) and 0 to 4 `sets` (`label` 0 to 6, `value`, `count` 1 to 8, `text` 1 to 28, `done` default false): in that right column, one line at the height of its value, `count` small outlined blocks side by side (filled with the accent when done) and the text. `now` and `sets` are not accepted together. Time always runs left to right and the value up: every point carries its date, so a writer never chooses the axes. The renderer draws the value labels (at most 4 round ticks, the top with the unit; the range covers points and sets, never below zero), the months (a short tick at every month start; "Oct" labels below, every month or every 2nd, 3rd and so on counted back from the newest, by the smallest step whose labels fit; under two labels the two ends are dated instead). Every mark stands on its date and value, oldest drawn first so neighbours may overlap; only marks on one date at the same height are set side by side, by the least that clears them (the `now` mark staying put). Set blocks stand at their value and move only if they would touch; a set text centres on its blocks and moves, split evenly, only where texts would touch (the text states the exact figure). Without sets the ticks span at least 20% of the largest value. A right column over 64% of the room wraps its texts. The plot is 92px high (58px tight; 116 and 84 with sets, more when the set lines need it) and grows into spare height to 150px (190 with sets). The note stands under the axis. The block has an `aria-label` listing every point ("Oct 8: 152"), the `now` mark, the sets and the note, and its marks differ by size and outline as well as colour.

`sets` has 1 to 5 `items`: `label` 1 to 24, `count` 1 to 8 small outlined blocks, `text` 1 to 12.

`days` has 3 to 7 `items`, one row a day: `label` 1 to 6, `high` an integer -99 to 150, `low` an integer no higher than `high` or null (null draws a tick at the high), `chance` 0 to 100 or null (written only on rows of 20 or more), `sky` one of sunny, mostly-sunny, partly-sunny, cloudy, rain, snow, storms, fog, ice. The bar runs low to high, white under the optional `mark` (`value` an integer, `text` 1 to 14) and in the accent above it; the mark line and its key are drawn only when the mark lies inside the range shown, so in summer every bar is the accent and there is no line. A `fyi` channel whose card is one screen holding one `days` block gets that graphic drawn under its item on the In brief page, in the full form when it fits and in the compact form beside other items when only that fits; when neither fits both phone sizes the item is the plain two lines. When the card holds nothing but that block, the page that draws it is the whole of it: the item is not a link and the channel has no page of its own; a card with anything else keeps its page and the link.

These blocks are never accepted from a model writer (the reply is rejected, like `ask`): compute them in a `shell` or `file` writer, or have an instance wrapper add them to a validated card. A model-written text block can sit beside the chart and explain it.


### Layers block

`{"type": "layers", "items": [{"label": "The claim", "gist": "One line that stands alone", "text": "One paragraph that goes deeper."}, ...]}`: 2 to 4 items, `label` at most 24 characters, `gist` at most 60, `text` at most 420 and a single paragraph (no newline); at most one block per screen; unknown keys reject the card. It is display only and, unlike the blocks above, a model writer may emit it. The page draws each item as a `<details name="layers">`, the first open: the summary is the label (small capitals) over the gist (bold) and a +/- box, the body the text. A tap on a summary opens that layer and closes the open one. The page never scrolls with any layer open: the fit estimate counts every other head closed plus the open layer at its tallest. A closed row is at least 56px tall (6px padding), the open layer's head 44px, the gist regular weight. A screen with a layers block stays one page, and its page takes the tight tier first, however far over the normal tier it is (under layers the tight tier also closes up the reaction row). Only when even that does not fit are the longest bodies trimmed for display (the last sentence goes first; a single sentence loses its tail and ends in an ellipsis), down to about 80 characters each. If every body is at that floor and it still does not fit, the screen is still one page in the tight tier, never handed to the splitter. On a screen with a layers block and exactly one link, a closing link of up to 28 characters is the full-width Read button (12 characters elsewhere); longer text, or several links, keep the Sources chip strip. Measured on a one-line title, that button and the reaction row: four gists of up to 32 characters stay on one line at 360px, and four bodies of up to about 255 characters fit untrimmed (average prose; long words fit fewer).

### Answers

An `ask` block on a card is a question with 1 to 4 fixed answers:

```json
{"type": "ask", "id": "keep-moss-guide", "text": "Keep the field guide on the list?",
 "answers": [{"id": "keep", "label": "Keep", "tone": "good"}, {"id": "drop", "label": "Drop"}]}
```

An ask may add `"switch": true` (a JSON boolean, default false, never from a model) so the reader can change the answer after a tap. While the token is settled, unexpired and unretired, every answer stays a live button on the page: the chosen one is `check, no-break space, label` with `aria-pressed="true"`, the slot reads `Answered. Tap another to change.`, and a tap on another runs the handler once more with the new answer (`<handler> edition:<channel> <new answer id> <ask id>`). A change that fails with a clean non-zero exit leaves the old answer standing (JSON `failed` names the old answer; the slot says `Not changed. Earlier answer stands.`). A tap on the chosen answer sends nothing, and the service answers it `already` with no handler. After expiry the ask renders as an ordinary answered one. `answers list --json` reports the effective answer (a changed answer logs a `cleared` row for the old one first; `--include-cleared` returns the history). `mint-external` asks are always one-use.

An ask may add `"recap"` (at most 60 characters, a question that makes sense alone) and each answer may add `"then": {"when": "today"|"tonight"|"tomorrow", "text": <at most 90 characters>}`; a screen's `"react"` may be `{"id": ..., "then": {"more": {...}, "less": {...}}}` (each key optional). They are written only by a deterministic writer (a model reply with either key anywhere is refused, and an ask minted from outside a card cannot carry them) and are not part of a token's identity. The end page is the close page (`end.html`): rows for the asks of the edition's cards that have a live token, the same token and form as on their own page; the title is "Before you go" until the page's script has the states from the `s` route ("N left to answer" or "Closed. All answered."; with no asks it stays "No questions today."); "What your taps set in motion" lists the `then` of answers that were given, grouped Today, Tonight, Tomorrow; "No open recorded" names the channels with no recorded view (a page that was read but whose view beacon failed is listed too, so the names are shown before anything is tapped), from `GET <answers_url>/o/<edition date>` (`{"date", "opened": [page slug, ...], "first": <epoch seconds or null>, "now": <epoch seconds>}`, the caller's own views only, read-only, same host and login checks as the `s` route, present only with `views`); "Less of all N" there marks each such channel's not-useful toggle with `POST <answers_url>/<token>/<answer>/mark`, which sets a flag or answers 200 `already` and never clears one; the row is offered only once every state is known. The "Not useful today?" block is its own page, `not-useful.html` (page slug `not-useful`), linked from the close page. See theme/README.md.

`id` is 1..64 of `[a-z0-9][a-z0-9._:-]*`, unique in the card; answer ids follow the action id grammar, labels are at most 16 characters. `edition build` mints one token per ask and links each answer to `<answers_url>/<token>/<answer>`. On the page each open answer is a one-button form that POSTs to that URL, so one tap records (the POST must be same-origin, so a full-url `answers_url` must share the pages' scheme, host and port). Every page loads one first-party script (`edition.js`, shipped with the theme and copied beside `theme.css`) and carries a `script-src 'self'; object-src 'none'; base-uri 'none'` policy in a meta tag; pages work without it. The script sends a tap with `fetch` (`Accept: application/json`, same-origin cookies) and the service answers a POST that passed the same-origin check with `{"result": "recorded"|"already"|"failed"|"may_have_run"|"closed", "answer": <answer id>, "label": <label>}` (`Content-Type: application/json`; the same status codes as the HTML replies; refusals before or at the origin check stay HTML). The tapped button becomes the answered button (`check, no-break space, label`, white on black), the others the closed ones (dashed, plain), and the ask's one status slot (a fixed-height line above the buttons, present on every ask so the page never changes height) reads `Recorded`, `Already answered` on the tap, `Answered` after a reload, `Not recorded. Try again.`, `May have run. Check first.` or `No longer open` (bold). A check means "chosen" and nothing else: an answer with `tone: good` is shown as `Recommended: <label>` in that slot (and a heavier border) until the ask is answered. Answers that cannot sit side by side at 360 wrap as whole buttons by measured label width: two to a row when every label with its check fits 147px, else one to a row. With no script, no `fetch`, a network error or a reply that is not that JSON, the form posts the ordinary way. On load the script asks `GET <answers_url>/s/<token>[/<token>...]` (up to 16 tokens, no query; read-only, not logged, same host and login checks; the script sends more than 16 in batches) which of the page's tokens are spent and marks them; the static pages themselves change only at the next `edition build` or `edition render`. `edition answers serve` also answers a GET of the same URL with a confirm page, for links that arrive another way. A POST records and runs `CURATED_DIGEST_ACTION_HANDLER` as `<handler> edition:<channel> <answer id> <ask id>` (same rules as inline buttons: no shell, scrubbed environment, 30s). Answers are stored in `<state dir>/edition/answers.db`; read them with `edition answers list --json`, never from the file. The end-page feedback is multi-select and its buttons are toggles: each channel is its own ask with its own token, keyed `(edition date, "_end", "not-worth-it:<channel id>")`, and a tap on an unflagged channel flags it and runs the handler once as `<handler> edition:_end <channel id> not-worth-it`. A tap on a flagged channel clears the flag (JSON result `cleared`, 200), runs no handler and opens the token again; a later tap flags it again and runs the handler again. A flag whose handler may have run, or whose token expired, cannot be cleared. The no-script result page says `Marked not useful: <label>` or `Unmarked: <label>` and links back to the Not useful page (`not-useful.html` beside `back_url`). These are the only toggles; every other ask is one-use. `answers list --json` rows are `{"date", "channel": "_end", "ask_id": "not-worth-it:<channel id>", "answer": "<channel id>", "outcome": "recorded"|"done", "at"}`, one per channel flagged now (a cleared flag is left out; `--include-cleared` returns the history with `outcome: "cleared"` rows): read the channel from `answer` for rows whose `channel` is `_end` and whose `ask_id` starts with `not-worth-it`, and skip `answer == "all-good"`, which only older rows (`ask_id: "not-worth-it"`, one per edition) carry. A viewed end page (view beacon) with no such rows means nothing was flagged.

#### Asks from outside a card

A tool that publishes its own page beside the edition can get one-tap tokens from the same service. List an id for it in `edition.yaml` (`external_asks: [rate-deck]`), then run `edition answers mint-external --date 2026-01-05 --channel rate-deck --file asks.json`, where the file is at most 256 KiB and holds at most 128 asks:

```json
[{"ask_id": "talk-2", "question": "How was the second talk?",
  "answers": [{"id": "up", "label": "Good"}, {"id": "down", "label": "Poor"}]}]
```

Each ask is validated as a card's ask is (ask id `[a-z0-9][a-z0-9._:-]{0,63}`, a question of at most 300 characters, 1 to 4 answers with distinct ids and labels of at most 16 characters). Any invalid ask, an undeclared `--channel`, an unset `answers_url` or an oversize file exits 2 with the reason on stderr and mints nothing. Otherwise stdout is `{"talk-2": "<token>"}` for every ask in the file: an ask that is already answered for that date and channel gets `null`, an unchanged one gets its live token again, and a changed one retires the old token and gets a new one (`answer_ttl_hours`, one transaction). Link each answer to `<answers_url>/<token>/<answer id>`; the POST, the JSON reply, the `/s/<token>` route and the login, host and same-origin checks are the ones above. The handler runs as `<handler> edition:rate-deck <answer id> <ask id>`, and `answers list --json` rows carry `"channel": "rate-deck"`.

### Page fit

A card screen is one page when it fits 412 x 714 and 360 x 740 without scrolling, and otherwise several: the renderer estimates every block's height from the default theme's geometry and, for a page that is up to 32px over (78px with a `columns` chart, whose plot gives 46px; a page with a `dots` or `days` block takes the tight tier however far over it is, because its rows shrink to the compact height, and is split only when that does not hold it), adds the class `fit-tight` to the body (6px between blocks, a 4px pager margin, 16px under the pager; the default theme's CSS defines it) rather than splitting. A page further over is cut and continues on a page with the same title, a "Continued" line under it (23px), "2 / 3" in the header band, and Next and Back chained through the pages. Up to 380px wide the default theme gives a card page 18px sides and 17px prose. The limits `max_chars_per_screen` and `max_blocks_per_screen` only bound a card's size; `max_screens` bounds what a writer sends, so a reader can see more pages than screens. Pages are named `<channel>-<n>.html` with `n` up to 99 (a card has no more pages across its screens; the rest is merged into the last), and the view and dwell routes accept them. Text is cut at sentence ends, a list or table by rows (a table repeats its header), and each piece is sized with what must travel with it. A source link stays with its paragraph (a leading one with the block after it), a heading with what follows, a paragraph of three lines or fewer with the chart above it, the closing button ("Read") on the last page. A chart, figure grid, quote, quotes panel or ask is never cut, so one taller than a page still scrolls. The In brief page is paged the same way, `brief.html` then `brief-2.html` and on, eight items with a one-line detail to a page (a detail is one line up to 380px wide), the band reading "9 items · 1 / 2"; `brief` is a reserved channel id. The estimate assumes the default theme's geometry and Noto Sans widths; a theme of your own that changes the geometry needs the same numbers, and a device that draws a wider face (DejaVu Sans) may still scroll a page. The pager and every answer button are 56px or more.

### Reading

The same script (`edition.js`) does three more things, each optional; every page works without it. The pager's Next and Back pages are prefetched after load and a horizontal swipe turns the page (one finger, 60px or more across and at least twice as far across as down, not starting within 40px of a side, left is Next, right is Back; vertical scroll is never cancelled). A prefetched page is reused without a request only if your static host sends `Cache-Control: max-age=...` on the pages (for example 300); without it the turn costs one conditional request answered 304. Freshness is separate: `site.render` also writes `stamp.json` beside the pages, `{"date": "<edition date>", "pages": {"<slug>": "<hash>"}}`, and each page's `<html>` tag carries `data-edition-date`, `data-page` and `data-page-hash`. On load, on a restored page and when the tab shows again the script fetches `stamp.json` with `cache: "no-store"`: a newer date shows one line, "Today's edition is ready ›", linking `index.html?d=<stamp date>` (the query keeps a cached index from coming back) over the page's own header, out of the flow so it cannot push a page built to fit the screen off it (nothing navigates by itself); the same date with a different hash for this page reloads the page once (guarded in `sessionStorage` by the new hash); anything else, including a failed fetch, does nothing. Serve `stamp.json` from the same directory and origin as the pages.

Dwell time: with `answers_url` set and `views` not `false`, the script sends one `navigator.sendBeacon` POST with no body to `<answers_url>/d/<edition date>/<page slug>/<seconds>` when a stretch of the page being visible ends (seconds is a whole number 0 to 600, capped). `edition answers serve` answers `204` after the same host (421), `allowed_logins` (403) and same-origin (403) checks as an answer POST, a real date, the view slug pattern and seconds 0 to 600 (404 otherwise; GET and HEAD are 405), and appends a row (time, login, date, slug, seconds) to the append-only `dwell` table. An identical row within 10 seconds writes nothing and at most 600 rows are written an hour. A view under 5 seconds is recorded like any other; read it as "opened and moved on". Read the rows with `edition dwell list --json [--days N]` (oldest first; each has `date`, `page`, `login`, `at`, `seconds`), never from the file. `views: false` turns the beacon, dwell reporting and both routes off. The privacy note below applies to dwell too.

### Views

With `answers_url` set and `views` not `false`, every page ends with `<img class="seen" src="<answers_url>/v/<edition date>/<page slug>" alt="" width="1" height="1" aria-hidden="true">`, where the slug is the page's file name without `.html` (`index`, `<channel id>-<n>`, `brief`, `end`). `edition answers serve` answers a GET of that URL with `204 No Content` and `Cache-Control: no-store`, after the same host (421) and `allowed_logins` (403) checks as an answer, and appends one row (time, login, edition date, slug; without `allowed_logins` the login is whatever header the client sent, with control characters stripped, and proves nothing) to the append-only `views` table of `answers.db`. A repeat of the same login, date and slug within 10 seconds writes nothing, and at most 600 rows are written an hour. Any other path under `/v/` is a 404 before the database. The route runs no handler and changes no token.

Read the rows with `edition views list --json [--days N]` (oldest first; each has `date`, `page`, `login`, `at`), never from the file.

Privacy: it records only the page loads and the reading time (how long each page was visible, sent by the page's script to the second route, `/d/<date>/<slug>/<seconds>`) of the logins you list in `allowed_logins`, on your private network, kept in that one local file (the `views` and `dwell` tables), with no address, user agent or token. Reading time is a finer record of when you were reading than a page load is. With `allowed_logins` unset the login is empty. Set `views: false` in `edition.yaml` to turn off the beacon, the dwell reporting and both routes.

### Running the answer service

`allowed_logins` compares the `Tailscale-User-Login` request header. That header is a claim by whoever sent it: it means something only when the reverse proxy sets it itself and strips any copy from the client. Any local process on the host can reach loopback and set it, so the check protects against other devices on the network, not against local code. With `allowed_logins` unset, the loopback bind and the proxy are the only wall. A POST must carry `Origin` or `Sec-Fetch-Site`.

Handler contract. Ask ids and answer ids come from the card's writer and are untrusted (a model may write cards later). Your handler must allow-list the (channel, ask id shape, answer) it acts on and never use an id as a path or a command. The confirm page shows the card's label, not what your handler does, so a handler must be safe for a confirmed tap on a misleading label: no destructive or money actions. Name ask ids after the decision, not the day: an id that recurs gets a fresh token each edition date.

The handler runs at most once per token. Exit 0 is `done`. A clean non-zero exit means it did not happen: the token is released and the page offers a retry. A timeout, a crash, a signal or a failure to write the result leaves the token spent and the page says "This may have run. Check before trying again."; check, then rebuild with a new ask id if it should be asked again. An ask that was answered stays answered on rebuilds, whatever its text becomes.

Reverse proxy, any proxy (nginx shown). It must keep the path prefix and must overwrite (not pass through) the identity header, and should set `allowed_hosts` to the host it serves. The upstream is the IPv4 loopback address the service binds by default; write that address in place of `LOOPBACK_V4`, not `localhost`, which may resolve to the IPv6 address first.

```nginx
location /morning/a/ {
    proxy_pass http://LOOPBACK_V4:8771;    # prefix is kept: /morning/a/<token>/<answer>
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Host $host;
    proxy_set_header Tailscale-User-Login $your_verified_login;   # overwrite, never pass through
}
```

systemd user unit (`~/.config/systemd/user/curated-digest-answers.service`, example in `systemd/`):

```ini
[Service]
ExecStart=%h/curated-digest/bin/curated-digest edition answers serve --port 8771
Environment=CURATED_DIGEST_ACTION_HANDLER=%h/.config/curated-digest/bin/action-handler
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only                  # the whole home is read-only ...
ReadWritePaths=%h/.local/state/curated-digest   # ... except the state dir (answers.db)
PrivateTmp=yes
UMask=0077
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
CapabilityBoundingSet=
MemoryMax=256M
LockPersonality=yes
RestrictSUIDSGID=yes
```

The handler runs inside this sandbox: it can write only the paths in `ReadWritePaths`. `answers.db` is created mode 0600.

### Sit-out card

An event-only channel may print this instead of a tile and screens when it has nothing worth the reader's time:

```json
{"channel": "<id>", "generated_at": "<ISO 8601>", "sit_out": "<one line reason>"}
```

`sit_out` is plain text, one line, 1 to 160 characters. `tile` or `screens` beside it rejects the card. `generated_at` must be from the build (at most 26 hours before it and 10 minutes after; a naive stamp is UTC), or the card is a failure, not a quiet day (R36). The channel is left off the edition (no tile, pages or end-page chip; it is not counted in the freshness line). The manifest entry is `status: "sat_out"` with the `reason`, and `edition build` lists it in `sat_out` and `sat_out_reasons` without changing the exit code. A failed writer or an invalid card is still stale or unavailable (R36). The `model` writer cannot sit out.

## Extending

- **Source types:** `rss`, `reddit`, `greenhouse` and `ashby` (public job-board APIs, filtered by `office_id=` or `location=` in the url), and `shell`, a check that runs on the host: `{type: shell, id: disk, run: "checks/disk-space.sh 90"}`. Keep volatile numbers out of a check's first line of output: it is the item's identity, so a standing problem is reported once. `shell-items` takes `run` the same way and reports several findings, one JSON object per line (`{"id", "title", "body", "url", "published"}`; the last three optional, `published` an ISO 8601 date or date-time, dropped if malformed; shown to curation and writers but never used to age out or reorder a finding, since a state's date is its onset), each its own item. `inbox` is for other programs on the host: `{type: inbox, id: alerts}` reads `<inbox_dir>/alerts/*.json` (`$CURATED_DIGEST_INBOX_DIR`, else `<state dir>/inbox`). Each file is the current state of one condition: `{"title": ..., "body"?, "link"?, "state"?: "open"|"resolved", "expires"?: epoch, "tier"?: "act"|"fyi"}`. A `tier` of `fyi` is withheld by a `show: act` bundle and settled as `withheld_declared` (an act ingest of the same note clears it); the default and any other value is `act`. Writing opens or updates it, deleting it or `"state": "resolved"` resolves it, and a recurrence alerts again. The id must match `^[a-z0-9][a-z0-9_-]{0,40}$`. Files carry no urgency; the task decides that. Use `model: verbatim:title` so the text is rendered, never read by a model. A missing directory is quiet; an unparseable file shows as `inbox: unreadable entry <key>`; over 50 entries is a broken source.
- **Pictures (`shell-items`):** a line may add `"media": "/abs/path/chart.png"` (`.jpg`, `.jpeg`, `.png` sent as a photo up to 5 MB; `.mp4` as a silent clip up to 10 MB). Nothing is read unless the task sets `media: $HOME/pictures` (the directory the file must really lie in; symlinks and `..` are resolved) and also says `model: verbatim:title` with only `shell-items` sources; the loader refuses `media` otherwise, and a bundle takes none (members own it). The file must be regular and start with the right magic bytes. A file that fails any check is ignored: the item goes out as text and one line is logged (stderr, and `media_ignored` in the run summary). A picture item is its own message right after the text, captioned `<b>title</b>` plus body (HTML-escaped, 1024 characters; longer stays in the text) with the item's buttons, unnumbered. If nothing else is new, only the picture goes out. State advances per message (R14): a failed upload retries as a plain-text message with the same buttons; if that fails too the item is retried next run and nothing already confirmed is re-sent. `--dry-run` prints `[picture: name]`, the caption and the button labels without uploading. Example task keys: `media: $HOME/charts` beside `source: {type: shell-items, run: "bin/weekly-chart"}`.
- **Buttons:** add `actions: [{id: up, label: "👍"}, {id: down, label: "👎"}]` to a task, set `CURATED_DIGEST_ACTION_HANDLER` to your program, and run `bin/curated-digest callbacks` from `systemd/curated-digest-callbacks.timer` (every minute). A tap runs `<handler> <task_id> <action_id> <item_id>` with no shell and a 30s timeout; its first stdout line is the answer shown on the phone. Nothing else may poll the same bot.
- **A source:** a module in `curated_digest/sources/` that returns normalized `Item`s and raises `SourceError` on failure, never an empty list (R36). Register its `type` in `dispatch.SOURCE_TYPES` and in the allowed types in `task.py`. Anything a judgment needs is computed here, not by the model (R19a).
- **A provider:** one adapter in `curated_digest/providers/` with `complete(prompt, model) -> Completion`, registered by name. It must have no tool layer, or a locked-down one (R20).
- **A channel or renderer** (`dispatch.CHANNELS` / `RENDERERS`): channels send and return confirmed success only (R14). Renderers turn judgments into an artifact and report which item ids they showed (R28).

Add a fixture test for every new parser and an injection case for every new path model text can take (R47, R48).
