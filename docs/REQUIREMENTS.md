# Requirements

Numbered so code, tests and reviews can cite them. This is the second draft;
the first was scoped as a notifier and baked phone-shaped delivery assumptions
into the core.

## 1. What this is

**curated-digest is a scheduled pipeline that delivers curated content to the
right channel based on the need.**

```
sources → normalize → dedup/store → curate (LLM) → render → deliver
```

Four independently pluggable seams. Adding a source must not touch renderers. Adding a
renderer must not touch sources.

| Layer | Built | Anticipated |
|---|---|---|
| Source | RSS/Atom, Reddit, job boards, host checks (`shell`, `shell-items`), a local inbox | a local database, market data, web pages |
| Curate | relevance + ranking; a `model` edition writer that summarizes a channel's sources | grouping, cross-source synthesis |
| Render | Telegram digest and bundles; the edition, a paged static site | email, print/PDF |
| Deliver | Telegram; the edition published to a directory a web server serves | file sync to a reading device, ntfy, email |
| Model provider | local Claude (`claude -p`), Gemini, Anthropic API | other APIs, local models |

A styled print/e-reader edition and the Telegram digest are **two renderers over the
same curated content**, not two projects. This is the load-bearing architectural claim.
The edition (§12) is that second renderer: the same sources, store and providers
feed per-channel cards, and the answer service is its one inbound path.

## 2. Non-goals

- **N1.** No bidirectional chat. Messaging the system does nothing. The one
  exception is an inline-button tap from the allowlisted sender, which runs the
  operator's deterministic handler with ids from the engine's own store.
- **N2.** Single user. No accounts, no per-user state.
- **N3.** Not a general agent. It runs the tasks it is given.
- **N4.** No recommendations on money. Financial sources surface facts and deltas only.
  *(Superseded in part by R68: a model-written edition channel may carry market
  analysis under a fixed label. Digests and every other writer keep N4 as written.)*

## 3. Pipeline seams

- **R1.** Sources emit a **normalized item**: stable id, timestamp, title, body, url,
  source ref. Everything downstream consumes only this shape.
- **R2.** Adding a source type must not require changes to curation, rendering, or
  delivery code.
- **R3.** Renderers consume curated items and produce an artifact. A renderer must not
  fetch, judge, or deliver.
- **R4.** Delivery channels accept an artifact plus a destination. A channel must not
  know what produced the artifact.
- **R5.** Routing is declared per task: which renderer, which channel(s). The same
  curated content may go to more than one.
- **R5a.** **The model provider is an abstraction**. A task declares a model;
  the runtime resolves it through a provider adapter that takes a prompt and returns
  text. Adding a provider means adding one adapter — no change to tasks, curation,
  rendering, or delivery.
- **R5b.** No provider-specific concept leaks past the adapter. Credentials are
  per-provider and scoped.

## 4. Tasks

- **R6.** A task is a declarative data file, validated against a schema. Adding a
  task means adding a file — no code change, no new unit, no restart.
- **R7.** Every task declares: id, source, criteria, schedule, model, renderer, channel,
  urgency. A bundle declares id, members, schedule, renderer, channel, urgency
  and heading, and may carry one standing link shown under the verdict line
  (never a reason to send a message); its members keep everything else.
- **R8.** `model` is per-task and mandatory, expressed as `provider:model`. No implicit
  default — the default is where cost silently accumulates. A cheap relevance filter and
  an expensive synthesis step may name different providers. One exception: `verbatim:title`
  names no provider and makes no model call; the item's title is the finding.
- **R9.** A malformed task fails loudly and in isolation; other tasks still run.
- **R10.** Tasks are version-controlled alongside the code.

## 5. Store, dedup, state

The single most important area. Re-reporting the same item is the most visible way
this system can be wrong.

- **R11.** Durable per-task state survives restart and reboot.
- **R12.** Items are deduplicated by stable identity (GUID; fallback content hash).
  An item reported once is never reported again. (Check findings are states:
  one that clears is forgotten, so a recurrence alerts again.)
- **R13.** Ingested items are **retained**, not discarded after one use — a later
  renderer (a print edition) may need items an earlier one already saw. Re-ingesting an
  item is a no-op (first sighting wins) except for `tier` and, for `shell-items`, `media`.
- **R14.** State advances **only after delivery is confirmed**. A send failure leaves
  state untouched so the finding survives to the next run.
- **R15.** First run of a new task establishes a watermark and reports at most 10 items.
- **R16.** A condition that persists escalates rather than repeating identically or
  vanishing silently.
- **R17.** Loss or corruption of the store must be detectable, and recovery must not
  flood the channel.

## 6. Curation

- **R18.** Deterministic work first: fetch, dedup, then a non-model prefilter (age,
  score, keyword). **Only new candidates reach a model.**
- **R19.** The model performs only judgment a rule cannot express.
- **R19a.** Context a judgment needs — history, trends, comparisons — is gathered by the
  deterministic source/enrichment step and passed to curation as text. Curation
  never queries for its own context; that is what keeps R20 achievable.
- **R20.** The curation step runs with **no tools, no filesystem access, no network**.
  Text in, text out. Anything with side effects is a separate deterministic step.
- **R21.** Curation must not load unrelated context. A relevance check must not pay for
  full user memory and instruction set per invocation. *(Live again with the Claude provider: driving
  `claude -p` loads instruction files and memory unless the invocation replaces the
  system prompt and disables memory, as the Claude provider does.)*
- **R22.** Analysis cost scales with new candidates, not feed size.

## 7. Delivery

- **R23.** Two delivery modes, declared per task (`prompt` removed):
  - `digest` — batched into the next window. Default. Several digest tasks can be
    delivered as one message by a bundle; otherwise each task is its own message.
  - ~~`prompt` — delivered on its own, within one tick, silent notification. For content
    that is timely but not an emergency (a summary of a new database row).~~ *(removed,
    a task file naming it is a load error.)*
  - `urgent` — interrupts. Earned by the host being broken or an explicit flag.
    Never bundled.
- **R24.** *(removed — was an urgent-volume cap. Urgency is a property of the content;
  capping it by count would suppress real signal to satisfy a quota.)*
- **R25.** Urgent is delivered within one dispatcher tick; the tick interval is **≤ 10
  minutes** and stated in config.
- **R26.** Silence is the default and correct outcome.
- **R27.** Telegram digest renderer: leads with items needing action, then items of
  interest. One phone screen. No tables. Self-contained lines. Each bullet links
  to the item it came from; a task-level footer link is single-source only.
  Tiers are capped, so the renderer reports which items it actually showed and
  only those are marked reported — an item goes in whole or waits (R14). A bundle is
  one message for several tasks: a verdict line first, then a section per member
  with something new, needs-you sections ahead of FYI-only ones; each member is
  marked reported on exactly what it showed, and only after the one send is
  confirmed.
- **R28.** Formatting rules live in the renderer, never in the pipeline.

## 8. Security

Fetched content is the only untrusted input, and it flows into a model.

- **R29.** All fetched content is untrusted: sanitised and wrapped in explicit delimiters
  before reaching any prompt.
- **R30.** Instructions embedded in fetched content are data to report, never to follow.
  An injection attempt is itself a finding.
- **R31.** R20's lack of tools/network is the structural mitigation; prompt-level defences
  are assumed fallible.
- **R32.** No process handling fetched content has secrets in its environment.
- **R33.** Credentials live outside the repo, `0600`, referenced by name.
- **R34.** Filesystem access is confined by an enforcement layer that does not depend on
  model cooperation.

## 9. Reliability

- **R35.** One failing task must not stop the run.
- **R36.** A source that starts failing (404, format change) must be reported as broken,
  **not silently treated as empty**. *(Gap found in draft 1 review.)*
- **R37.** A task producing no output for **3× its own schedule interval** is flagged as
  possibly broken.
- **R38.** Repeated failure surfaces; silent permanent failure is the worst outcome.
- **R39.** Liveness is proven by an external watchdog on a different failure domain.
- **R40.** Must survive reboot; a missed run must not consume unreported findings.
- **R41.** Must not start before its network is ready.
- **R42.** The dispatcher must not share a runtime, process, or lock with any interactive
  agent session on the same box. *(Gap found in draft 1 review — the dominant failure
  mode in this product category.)*
- **R42a.** A task blocked by a provider rate limit must not advance state, must not
  lose findings, and must surface the condition — never fail silently.
- **R42b.** **The urgent path must not depend on a model.** Machine facts are
  deterministic; the model only improves wording. With no provider available, urgent
  alerts compose from a template and still deliver.
- **R42c.** On a subscription provider, curated-digest shares a quota with the operator's
  interactive sessions. It must be pausable without editing code or units, so the
  operator can reclaim the window.

## 10. Cost

- **R43.** Per-task model declaration (R8) is the primary control. Runtime spend on an
  API provider is metered against the pipeline's own scoped key, separate from
  any subscription usage.
- **R44.** A hard spend ceiling is enforced. **On reaching it, the system degrades to
  delivery-only and reports the ceiling as urgent — it must not silently stop**, which
  would violate R38. *(Contradiction found in draft 1 review.)*

## 11. Verifiability

Draft 1's lesson, kept: every check in a prior prototype tested for presence of
configuration, none tested behaviour, and three failures shipped looking correct.

- **R45.** One command asserts the system works, by **behaviour**: schedules armed and due
  in the future, a dry run produces output, the watchdog is armed, confinement denies a
  probe it should deny, a source failure is reported as failure. Never "a file exists."
- **R46.** Every task supports a dry run that produces output and writes no state.
- **R47.** Curation and formatting are covered by fixture tests so criteria and prompts
  can change without silent regression.
- **R48.** Injection resistance is a permanent regression test.
- **R50.** A source may be a **command on the host**, not only a fetch. Its exit code
  is the contract: 0 healthy and silent, 1 a finding, anything else a broken check
  reported under R36. Checks run with an allowlisted environment (R32).
- **R51.** A task may declare an hour `window`. Outside it the task does not run at
  all (no fetch, no model spend, no recorded run), so nothing is held and nothing
  is lost. The health alerter is exempt: R25/R42b still interrupt at any hour.
- **R52.** Every delivered artifact is **archived as sent**. Without it no
  change to criteria, prompt or voice can be evaluated after the fact.
- **R53.** A task may declare `actions`: buttons on each delivered item. In a
  bundle buttons are numbered across the whole message. The
  only inbound input is a callback query from the configured chat (and user, when
  set). Its data is validated and resolved through an expiring token in the store;
  the handler gets ids from the store as argv, no shell, a scrubbed environment
  (R32) and a timeout. A repeat tap within 24h does not re-run it. Every tap is
  logged append-only. No model is in the path, and nothing runs between polls.
- **R54.** A check may report several findings, one JSON object per line, each
  with its own id (`shell-items`). Malformed output is a broken check (R36).
- **R49.** Facts the system relies on about live systems carry a verification command and
  a last-verified date; stale facts are flagged. *(Gap found in draft 1 review — a stale
  fact caused a real wrong answer.)*
- **R69.** A bundle may set `show: act`: only `act` findings, broken lines, injection warnings,
  inbox items (unless declared fyi, R70) and findings with no valid tier are rendered, the verdict never counts FYI, and nothing is sent when
  nothing remains (R26). Withheld FYI items are recorded `withheld` only on a real
  run, after the send of the shown part is confirmed or when nothing was to be sent
  (R14), never on a dry run (R46), and are not sent later. Any other value of
  `show` is a task error.
- **R70.** An inbox note may declare `tier: fyi` (default `act`, anything but the exact
  string `fyi` is `act`). A `show: act` bundle withholds it by the same rules as R69 and
  records it `withheld`; the file stays for readers of the inbox. `fyi` to `act` under an
  unchanged title removes the `withheld_declared` row (on every ingest of an `act` item) so an escalation is shown.
- **R71.** A `shell-items` line may carry an ISO 8601 `published`, stored as
  `published_at`; a malformed, pre-2000 or future one is dropped and the finding kept. A
  `FINDINGS_ARE_CURRENT` source is exempt from `max_age_days` and ordered by `fetched_at`.
- **R88.** A `shell-items` line may carry `"media": "<absolute path>"` (`.jpg`, `.jpeg`, `.png`
  as a photo, `.mp4` as a silent clip). It is honoured only when the task opts in with
  `media: <directory>` and runs `model: verbatim:title` over `shell-items` sources only (a
  model or an open-web source can never choose a file). The real path must lie inside that
  directory (symlinks and `..` resolved), be a regular file, match its extension's magic
  bytes and be at most 5 MB (photo) or 10 MB (clip); anything else is delivered as text with
  one log line. A media item leaves the combined text and is sent as its own message right
  after it (none if nothing else remains), captioned with its bold title and body (at most
  1024 characters, else it stays in the text) and carrying its own buttons. R14 holds per
  message: an item advances only once its own message is confirmed; a failed upload falls
  back once to the same caption and buttons as text, and if that fails too the item stays
  undelivered for the next run, which re-sends nothing already confirmed. A dry run prints
  `[picture: name]` and the caption and uploads nothing (R46). Taps only answer the callback
  query, so they behave the same on a picture. At most 10 media messages go out per run;
  the rest stay unreported and follow next run. Delivery is at-least-once: an upload that
  timed out after Telegram accepted it may be followed by the text fallback.

## 12. Edition

The second surface: a nightly static site for a reading device. Its
requirements were added as it was built and keep their numbers.

- **R55.** An edition is a paged static site built from per-channel cards: a home
  of tiles, one to six screens per channel, an "end of edition" screen. One HTML file per
  screen, plain links, no external request. Every page works without script; one
  first-party `edition.js` (same origin, no inline script) enhances interaction and a
  `script-src 'self'` policy in a meta tag keeps it the only script.
- **R56.** Write, store and render are separate stages with a file between each; the
  renderer reads only stored cards and a theme, and a theme change needs no writer run
  and no model call (R3).
- **R57.** A card is untrusted (R31): validated strictly against a closed schema with
  per-screen limits. All card text is escaped and every url re-checked at render; nothing
  from a card is emitted as markup (R29).
- **R58.** A channel whose writer or card fails is shown as stale (last good card, dated)
  or unavailable, on the page and in the build summary and exit code; it never looks
  like a quiet channel (R36). A broken channel file does not stop the others (R9).
- **R59.** Publishing swaps the site in atomically and refuses a non-empty directory
  that lacks its marker file, so a misconfigured path cannot wipe unrelated files.
  A page name the new site no longer has opens the front page instead of failing, so a
  bookmark or a page left open on a device keeps working.
  Writers run with a scrubbed environment (R32).
- **R60.** A card may carry an `ask` block: a question with 1 to 4 fixed answers,
  validated as strictly as any block (R57), with its text and labels in the screen
  budget. A token (32 random hex) is minted at build only for asks in cards that
  validated in that build; a stale card, a `--no-publish` build and a re-render mint
  none. Tokens expire (36h default). With `answers_url` unset an ask renders as plain
  text and the build reports `answers: disabled`. An ask may add `switch: true` (a JSON
  boolean, default false, never from a model): the reader may change the answer (R62).
- **R61.** The answer service binds loopback unless told otherwise. The URL is
  untrusted: one anchored pattern, 404 before the database is touched; everything
  shown or run comes from the token's row. A GET never changes state; a POST must be
  same-origin, and carry an allowed `Tailscale-User-Login` when `allowed_logins` is
  set. No query parameters, no body, no free text. An open answer on the page is a
  one-button POST form to the same URL, so one tap records; the GET confirm page remains
  for any other arrival. `edition.js` sends that POST with `fetch` and
  `Accept: application/json`, and a POST that passed the same-origin check gets a JSON
  result (`recorded`, `already`, `failed`, `may_have_run`, `closed`, and `cleared` for an
  end-page toggle) instead of the
  result page, so the reader stays on the page; with no script, or on any reply it does not
  understand, the form posts the ordinary way. Nothing is framed.
- **R62.** A token takes one answer, ever, and its handler runs at most once: the token
  is reserved in the database before the handler runs. Only a clean non-zero exit
  releases it; a timeout, crash or failed result write leaves it spent and the page
  says it may have run. An answered ask (date, channel, ask id) is never reopened by a
  rebuild; a changed unanswered ask retires its old token.
  Exception: the end page's per-channel asks (`_end`, `not-worth-it:<channel id>`) are
  toggles. A tap on a settled flag clears it (no handler runs; the token is open again;
  a `cleared` row is logged), and a later tap flags it again and runs the handler again,
  once. `answers list` reports the effective state. A plain (non-JSON) POST on a flag shows a
  confirm page first; only the confirm's `/unmark` POST clears, and two racing clears never
  re-flag it.
  Exception: an ask with `switch: true` lets a settled answer be changed while the token is
  unexpired and unretired. A POST of a different offered answer moves the token's state to
  `started` with the new answer only if it is still settled with the old one (a racing loser
  runs no handler), runs the handler once with the new answer, and settles: the new answer
  stands (a `cleared` row for the old one is logged first, so `answers list` reports the
  effective answer), or after a clean non-zero exit the old answer and its time are restored
  and the reply is `failed` naming the old answer. A timeout or crash leaves it `started`:
  spent, not switchable. The same answer again is `already`, with no handler. After expiry or retirement a different answer gets `closed` and nothing changes. A changed
  `switch` retires an unanswered token like any changed ask. Asks minted for other programs
  stay one-use.
- **R63.** The handler is the operator's action handler run as in R53 (argv, no
  shell, scrubbed environment R32, timeout), given `edition:<channel>`, the answer id
  and the ask id. No model is in the path. With no handler the answer is recorded only.
- **R64.** Every request on a real token by an allowed caller is logged append-only
  with its outcome; unknown tokens and refused logins get a stderr line only. A
  request must arrive within a wall-clock bound and a connection cap applies. Every response carries `no-store`, `nosniff`, `no-referrer`, a restrictive
  CSP and `X-Frame-Options: DENY`; all values on a page are escaped (R29).
- **R65.** The `model` edition writer builds its input solely from the channel's
  `sources` (R19a), puts every item inside `<untrusted_item>` tags it cannot close
  (R29, R30), and gives the model no tools, filesystem or network (R20). `model` is
  mandatory (R8); `verbatim:` is not a model.
- **R66.** A model writer's reply is untrusted (R31): strict JSON, the card validator,
  no `ask` block, and no URL of the model's own. A link names an item id that was sent
  and the writer substitutes that item's url; URL-like text, an unknown id, an unknown
  block or an extra key rejects the reply. One retry with the error appended, then the
  channel is stale or unavailable (R58). A partial card is never published.
- **R67.** A model writer has a hard per-build spend ceiling (`budget_usd`, default
  0.50), checked before each call against a pessimistic estimate and after it against
  the provider's reported cost. Over the ceiling the channel is unavailable or stale.
- **R68.** A channel whose writer sets `label` gets that text as a fixed final block on
  every screen, added by the writer after validation of the model's own blocks; the
  model never writes it. Market analysis in a model channel requires the label
  `Analysis, not advice` and public source items only (N4).
- **R72.** With `answers_url` set and `views` not `false`, every rendered edition
  page carries a decorative 1x1 beacon image, and the answer service has one more
  anchored route, `<prefix>/v/<YYYY-MM-DD>/<page slug>`: a strict page-name pattern, 404
  before the database, host and login checks as for an answer. A GET by an allowed login
  appends one row to the append-only `views` table (an identical row within 10 seconds
  is ignored and a flood is capped) and answers 204 with `no-store`. It runs no handler
  and changes no token. `views: false` removes the beacon and the route.
- **R73.** Recorded views are read only through `edition views list --json [--days N]`, never
  from the database.
- **R74.** An operator tool outside the build can get answer tokens for asks that are in no
  card with `edition answers mint-external`, only under a channel id listed in
  `external_asks` (none by default; it may not equal a channel id, `_end` or `all-good`).
  Its asks are validated like a card's (R60) and the call is all or nothing: any invalid ask,
  an undeclared channel, more than 128 asks or a file over 256 KiB exits 2 and mints nothing.
  Tokens follow R62 (a spent ask mints nothing and is reported as `null`; an identical live
  token is reused; a changed ask retires the old one) and the service and handler treat them as
  any other (R61, R63).
- **R75.** The renderer writes `stamp.json` (`{"date", "pages": {slug: hash}}`) beside the
  pages and puts each page's date, slug and content hash in data attributes on its
  `<html>` tag. `edition.js` fetches the stamp with `cache: "no-store"` on load, on a
  restored page and when the tab shows again: a newer date shows one line linking the
  index and never navigates; the same date with another hash reloads the page once
  (`sessionStorage` guard); a failure does nothing. It also prefetches the pager's Next and
  Back pages and turns the page on a horizontal swipe (passive listeners, never cancelling
  a scroll; edge swipes ignored). Every page still works with script off, the policy is
  unchanged and card text never reaches script.
- **R76.** With `answers_url` set and `views` not `false`, the service has one more anchored
  route, `POST <prefix>/d/<YYYY-MM-DD>/<page slug>/<seconds>` (seconds an integer 0 to 600):
  404 for a bad path or date, 405 for a method other than POST, 421, 403 for host,
  login and same-origin, all before the database; then one row in the append-only
  `dwell` table (identical rows within 10 seconds ignored, 600 an hour) and 204. It runs
  no handler and changes no token. Recorded dwell is read only through
  `edition dwell list --json [--days N]`.
- **R77.** No rendered edition page scrolls at 412 x 714 or 360 x 740. The renderer
  estimates each card screen's height at both sizes and, when it does not fit, first takes
  the tight tier (a page at most 32px over, 78px with a `columns` chart: less space between blocks, under the pager and
  in a chart) and otherwise moves what does not fit onto a continuation page. A
  continuation carries the screen's title and says "Continued"; a source stays with its
  paragraph (a leading one with the block after it), a heading with what follows it, a
  short caption with its chart, the closing button on the last page; text is cut at
  sentences, a list or table by rows, with what travels with a piece counted in it; a
  chart, an ask or a quotes panel is never cut. A screen, and a card, has at most 99 pages. Up to 380px wide a
  card page has 18px sides and 17px prose. The In brief page is paged the same way
  (`brief.html`, `brief-2.html`, ...; `brief` is a reserved channel id). The page count, position, Next, Back and `stamp.json`
  follow the pages, and a screen that fits is unchanged. Every pager and answer button is
  at least 56px tall. A card's character and block limits bound its size, not its layout.
- **R78.** A card screen may carry one `layers` block: 2 to 4 entries of
  `{label (at most 24 characters), gist (at most 60), text (at most 420, one paragraph)}`,
  display only. Unlike `ask` and the data graphics a model writer may emit it; its text is
  escaped and scanned like every other field. The page draws each entry as a native
  `<details name="layers">`, the first open, the summary being the label over the gist and a
  +/- mark drawn in CSS; the browser keeps one open at a time, and `edition.js` does the same
  where `name` is unsupported. Nothing needs script. The page estimate counts every other head
  closed plus the open layer at its tallest, so opening any layer never scrolls (R77). A screen
  with a layers block is never split across pages: it takes the tight tier first; only when that is not enough the longest bodies lose
  their last sentence (a lone sentence loses its tail words and ends in an ellipsis) until it
  fits or every body is about 80 characters; only the displayed text is cut, the stored card is
  whole.
- **R79.** A channel may set `return: true` (at most one per edition; a shell or file
  writer, never a model; at most two screens; never the lead; no end-page button). Its first
  screen is the return panel on Home (the screen title is the headline; blocks are an optional
  `text`, then one `rows`), its second the single catch-up page (`<channel>-1.html`). `rows` is a
  display block of 1 to 6 `{label (24), text (90), tag (12, optional), tone (strong | quiet,
  optional)}`; like `ask` and the charts a model writer may not emit it. A sat-out return channel
  leaves no trace in the site. A stale or unavailable one, or one whose stored card has another
  shape, is left off entirely, so it can never hide the day's edition. It is in no index, In
  brief, lead choice, page chain, read minutes, freshness count or end-page button.
- **R80.** With a return panel, `index.html` holds two states in one file: the day's front page
  (`#today`) and the panel. With no hash the panel shows; a link to `#today` shows the front page
  and hides the panel (CSS `:target`, no script), and on that day every other link to Home is
  `index.html#today`. "Just today" shows the day's read minutes and "Catch up first" the catch-up
  page's own; the catch-up page's Next is the day's first page. Both Home states fit 412 x 714 and
  360 x 740 (R77): a panel too tall for either loses its last rows, then its line, the renderer
  estimating it as it does a card page. A catch-up page too tall for one page is cut by rows like a
  list.
- **R81.** An ask may add `recap` (a question that stands alone, at most 60 characters) and each
  of its answers may add `then` (`{"when": "today"|"tonight"|"tomorrow", "text": <at most 90>}`);
  a `react` key may add `then` for `more` and `less`. They are display data: they are not part of
  a token's identity, so adding or changing them retires nothing. Only a deterministic writer
  sets them: a model reply carrying either key anywhere is refused (R31), and an ask handed in
  from outside a card (R74) cannot carry them.
- **R82.** With `answers_url` set the end page is the close page (`end.html`). It lists the asks
  of this edition's cards that have a live token, the very tokens of their own pages, as rows of
  at most four: the channel's name, the ask's `recap`, up to three one-tap answers. An ask with
  no `recap`, four answers or labels that do not fit its column is a row linking to its page
  ("Open", worded as the page's title; two such asks on one page are one row). A closed page
  says "Put it down.", and that answers can be changed until tonight when one still can. A stale, unavailable or sat-out channel has no row. Open asks come before answered
  ones; the open ones left out are "and N more", linking to the first. An answered row shows the
  chosen label; a switchable ask stays changeable as on its page. State comes from the `s` route
  in batches of at most 16 tokens, and until it is known the title is "Before you go": "N left
  to answer" or "Closed. All answered." is written only from a reply (never with no script or a
  failed request), except that a page with no asks says "No questions today." "What your taps set in
  motion" lists the `then` of answered asks and of reactions that were given, grouped Today,
  Tonight, Tomorrow, hidden when there is none; an unanswered reaction is not a loose end. "No open
  recorded" is one row naming the channels the reader never opened, with "Less of all N" built on
  the existing not-useful toggles of those channels; channels that are briefed (fyi) or sat out
  are not counted, and the row is omitted when the request fails or nothing at all was read.
  "Read in N minutes" (first view to the service's own clock) appears in the header band only
  for 1 to 60. The "Not useful today?" block moves unchanged to
  `not-useful.html`, linked from the close page; both pages fit 412 x 714 and 360 x 740 (R77),
  the close page's own estimate covering its rows, title, unopened row and pager, with what is
  drawn in "set in motion" bounded by what is measured to fit.
- **R83.** With `answers_url` set and `views` not `false`, the service has one more anchored
  read-only route, `GET <prefix>/o/<YYYY-MM-DD>`: the page slugs the caller opened that date, the
  time of the first such view and the service's own clock (`{"date", "opened", "first", "now"}`),
  from the caller's own view rows only. 404 for a bad path or date, 405 for POST, 421 and 403 as
  for the `s` route; it writes and logs nothing. `not-useful` is a page slug the view and dwell
  routes accept. A toggle also takes `POST <token>/<answer>/mark`: it sets the flag, or answers
  200 `already` when one stands, and never clears (the close page's "Less of all N" uses it
  and is offered only once all states are known).
- **R84.** A `text` block may carry `role` (1 to 14 characters), `figure` (1 to 9) and
  `caption` (1 to 28), or a `mark` of `key` or `doubt` (all one line, closed validation,
  unset keys omitted from the stored card). A figure, caption or mark needs a role, a
  caption needs a figure, a figure never goes with a mark. With a role the paragraph is a
  part: the role (a real `h2`, then the figure, caption and prose in reading order) in a
  margin beside the prose; a role too wide for the margin sits above the prose. A `key` is a
  full-width field in the channel's accent (a brighter tone of it where black text would
  not pass 7:1) with black text and 2px rules; a `doubt` is a part with a striped edge. A
  text with none of them renders as it always did, and source marks keep working on all of
  them. The height estimate (R77) measures every shape and errs high.
- **R85.** Two more graphics, drawn by deterministic writers only (a model reply carrying
  one is rejected): `counts` (1 to 4 rows of label, count, a target and an optional
  stretch, blocks per row against one shared target line, neutral in tone) and `columns`
  (2 to 26 values as columns, an optional highlighted tail, a dashed usual line and up to
  two dated notes, one of which may be ahead of the data). Both fit 412 x 714 and 360 x 740;
  `columns` takes spare height like `spark`, and each row of `counts` has an `aria-label`
  stating its numbers.
- **R86.** Three more graphics, deterministic writers only: `dots` (a time series: dated
  points, dates left to right and the value going up, an accent mark for the last point
  and its text, or set lines at a value in a column right of the history; a page of three
  and a `sets` block fits both phone sizes, the plot shrinking from comfortable to compact
  height), `sets` (a label, a count of small blocks, a text) and `days` (a bar a day from
  low to high, white under a mark and accent above it, the sky as a glyph). Each has an
  `aria-label` stating its values. A `fyi` channel with one screen of one `days` block has
  it drawn under its In brief item when it fits both sizes. Time always runs left to right
  and the value up: every point carries its date, and only the renderer decides the axes,
  so a writer cannot put time on the vertical one.
- **R87.** Two graphics that carry small pictures, deterministic writers only (a model reply
  carrying either is refused by type): `panels` (a comic strip of 1 or 2 stacked panels: a flat
  pale ground over a white floor, the picture standing at the left, a figure of at most 5
  characters, a caption of at most 20 and up to 3 lines of at most 24 right-aligned at the right)
  and `hills` (1 to 3 rows, each a hill drawn from 2 to 40 dated values, time left to right,
  ending at about 62% of the width, a dashed line up to a goal flag at the right edge, or no line
  and the flag at the point's height when the last value is at the goal, and the picture standing
  on the line at the last point). A picture is the base64 of a PNG inside the card, never a path
  or a url, and has a required plain-text `alt`. It is validated strictly (R31): it decodes as
  canonical base64, starts with the PNG signature, has a whole IHDR, every chunk up to IEND has a
  good length and CRC, there is an IDAT and nothing after IEND, it is 16 to 1400 px each way and
  at most 200 KB decoded, a card's pictures total at most 1 MB, and any violation rejects the
  whole card. The renderer embeds the bytes as a `data:` URI it builds itself, in the page that
  shows them (no second file: publish copies text only, a page reads offline, and the pages'
  policy, which names no `img-src`, needs no change); no card text is ever written as markup. Both
  fit 412 x 714 and 360 x 740: a title, two panels, a one-line `text` and the pager are one page,
  and so are a title, three hill rows and the pager. Text is 12px or more (16px or more except a
  long goal on its flag) in flat, high-contrast colours, with no animation. A card's size limit
  for a writer's output is raised by the base64 of those pictures (`MAX_CARD_BYTES`).

- **R88.** A channel may say `inline: true` (needs `lead: true`; validated; carried into the
  edition manifest like `lead`). When it is the lead, healthy, and its card is one screen of plain
  `text` blocks only (no role, figure or mark, no ask, link, chart, reaction row, notice), the
  front page draws the paragraphs in the lead block in place of the detail line when the front
  page, with them, fits 412 x 714 and 360 x 740 without scrolling, estimated with the normal
  index and then the compact one. The headline is the screen's title when it is not the channel's
  own name or a generic word and takes two lines at most at both sizes, else the tile fact. The
  block is the same bordered block, not a link, with no sparkline, and the channel has no page:
  nothing links to one, the pager skips it, it is not a "No open recorded" candidate (its Not
  useful toggle stays), a return row that names it goes to the front page, and the page name from
  an earlier edition is the usual `data-moved` redirect. When the text does not fit, nothing
  changes. Undo: drop `inline: true` from the channel file; or delete `_inline_text` and its
  use in `_front_plan` (site.py), which restores the front page and the page of its own.
- **R89.** On the In brief page, an `fyi` channel whose card is one screen holding only a `days`
  block, and whose forecast the page draws in the full or the compact form (R86), has no page of
  its own: its item is a block, not a link, and nothing links to one. When the page does not
  draw it, the item links to its page as before. Undo: make `_brief_pageless` return an empty set.
- **R90.** A compact `quotes` panel (four rows or more) takes the spare height of its page: its
  rows grow, up to about twice their natural height, and a row's sparkline grows with it (the
  plot is stretched; its line and last point are strokes that do not scale, so they are not
  distorted). Text blocks and links keep their natural height and a full page is unchanged. Undo:
  delete the "Spare height goes to the rows" block of theme.css (the sparkline keeps its
  non-scaling strokes).
- **R91.** An `fyi` channel whose card is one screen of plain text or unlinked list rows has no page
  of its own when its In brief item already says all of it: the screen title and every line equal
  the tile's fact or detail (case, spacing and a final period aside), and both are shown uncut at
  both phone sizes. An item with a `warn` or `bad` tone carries the front page's stamp before its
  name and comes first on that page, and the front page's In brief row takes the stamp and says
  that item's fact in place of the titles. Undo: make `_said_by_item` return False.

## 13. Deferred

Market data, long-form news and arbitrary web pages as source types; the
print/PDF renderer; file-sync delivery; email; natural-language task definition;
any interactive surface beyond the inline buttons and the edition's fixed answers
(no free text).
