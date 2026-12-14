# Decisions

Product decision records, newest at the bottom. Each says what was decided,
why, and what would make it worth revisiting. Ids are stable because code
comments cite them; an entry that was withdrawn or moved keeps a one-line
stub. Overrule any of these in your fork; that is what the file is for.

---

### D1. Product framing
**curated-digest is a scheduled pipeline that delivers curated content to the
right channel based on the need.** Not a notifier, not a chatbot:
`sources → normalize → dedup/store → curate (LLM) → render → deliver`.
*2026-08-24*

### D2. No bidirectional chat
Messaging the system does nothing. Interactive control belongs to a separate
remote-control tool.
**Why:** removes the untrusted-inbound threat model, permission relay, approval
fatigue and an always-on daemon, which were most of the complexity and nearly
all the bugs in a prior chat-driven prototype.
**Revisit if:** no adequate remote-control tool is available and interactive
control from a phone becomes painful.
*2026-08-24*

### D3. (Withdrawn from the public log: operator-specific notes on retiring a prior prototype.)

### D4. Telegram digest is the first renderer
Build the Telegram digest before a styled print/e-reader edition.
**Why:** same pipeline, far less design surface. Proves ingestion and curation
are right before investing in typography.
**Not a scope reduction:** infrastructure is scoped for the long run.
*2026-08-24*

### D5. RSS/Atom is the first source
Reddit, market data, arbitrary web pages and long-form news are deferred, not
dropped. The source layer must anticipate them.
**Why RSS first:** stable GUIDs make dedup nearly free, no auth, no rate limits.
It proves the pipeline without fighting the fetcher.
*2026-08-24*

### D6. Batched delivery, urgent breaks out
Default is a batched digest. Urgent bypasses batching and is earned by (a) the
host itself being broken, or (b) an explicit per-task flag.
**Why:** most findings are not time-sensitive, and one message reads better than
a trickle. Urgency is a property of the content, so it is declared, not inferred.
*2026-08-24*

### D7. Silence is the default outcome
Nothing qualifying means no message. No heartbeat, no filler: a message with
nothing in it is noise to open. Liveness is proven by an external watchdog on a
different failure domain, not by chatter.
*2026-08-24*

### D8. Build, don't adopt a workflow platform
The dominant self-hosted stack for this is a workflow engine plus a local LLM
plus a push service, and `changedetection.io` (Apache-2.0) covers ~70% of a
*notifier* off the shelf.
**Rejected n8n** on dependency grounds, not licensing purity: it has relicensed
twice (Apache → Commons Clause → Sustainable Use License), the `.ee` carve-out
is a widening open-core wedge, and under SUL the community cannot fork if the
company turns. Permissive licensing is the actual protection.
**The buy case weakened once scope was correct:** dedup and batching are solved
for arbitrary web watching, much less so for RSS with stable GUIDs. Curation
and rendering, the actual product, are custom either way.
**Revisit if:** arbitrary web-page watching is added; adopt `changedetection.io`
alongside rather than growing a diff engine.
*2026-08-24*

### D9. Strict task schema, not free-form English
Tasks are declarative data files against a validated schema.
**Why:** silent drift, a task that quietly stops matching, is the failure an
operator will not notice. A schema makes it detectable.
*2026-08-24*

### D10. (Moved to tools/PLAYBOOK.md, lesson L6: a build-process decision.)

### D11. (Moved to tools/PLAYBOOK.md, lesson L5: a build-process decision.)

### D12. Event-like content is a frequently polled source
New rows in a local database (a training log, an expense ledger) are not a
special case. The database is a source, a new row is an item, dedup is the row
id. The "event" is a source polled often. No event-bus concept.
**Why:** validates the source abstraction instead of straining it, and forces a
non-RSS source early.
*2026-08-24*

### D13. Three delivery modes, not two
`digest` (batched, default) · `prompt` (sent on its own, promptly, silent
notification) · `urgent` (interrupt).
**Why:** a notice that should arrive shortly after an event, on its own, without
interrupting (a summary of a new database row, say) is neither batched nor an
emergency. D6's two modes had nowhere to put it.
*2026-08-24*

### D14. Enrichment happens in the source layer
Curation stays tool-free (R20). Anything needing data access ("3rd entry this
week, up from 1 last week") is gathered by the deterministic source/enrichment
step and passed to curation as text.
**Why:** keeps the structural injection mitigation without crippling analysis.
*2026-08-24*

### D15. Calibre rejected
Its recipe engine is a set of per-site scrapers from a pre-LLM era; an LLM with
feed/API access replaces it. Its EPUB compilation is solid but irrelevant once
the target is PDF. No compelling hybrid: it would add a dependency and a reflow
format that hurts the design goal.
*2026-08-24*

### D16. Fixed-layout PDF for the print/e-reader edition, not EPUB or HTML
Planned renderer: LLM curates → structured JSON → hand-crafted HTML/CSS
template → **Vivliostyle CLI** (CSS Paged Media) → fixed-layout PDF → file sync
to the reading device.
**Why not EPUB:** reflow destroys art direction; multi-column, pull quotes and
image placement do not survive it.
**Why not plain HTML:** on-device reader apps still reflow it; only fixed layout
renders as designed.
**Runner-up:** Typst. Much faster, excellent typography, but an LLM writes its DSL
less fluently than HTML/CSS, and magazine-style layout is more native to CSS
Paged Media.
*2026-08-24*

### D17. Template library with LLM slot-filling, not generative layout
Build 3–5 strong templates once (hero-with-image, two-column, sidebar-brief,
pull-quote feature). The LLM picks a variant per story and fills it.
**Why:** no verified production system did genuine per-issue AI layout as of
Aug 2026. Every self-hosted "AI newsletter" project found is fixed template plus
filled slots, and one kit's own docs say code-based templates produce
significantly better output.
*2026-08-24*

### D18. Design for paper-like colour displays as newsprint
Colour e-paper renders colour at a fraction of its monochrome resolution, with a
muted palette and unreliable reds. Treat the target as **newsprint**: spot-colour
accents, not full-bleed photography; high-contrast text; line art over photos;
no subtle gradients. Vector text in a PDF stays crisp in colour mode.
*2026-08-24*

### D19. Curation runs on Gemini, not Claude ~~(superseded by D21)~~
Reuse an existing Gemini API setup.
**Why this mattered:** it decoupled runtime cost from the subscription plan's
rolling usage window, so rate limits would only affect *building* the project,
not running it. R21 (no unrelated context per invocation) becomes trivial: a
plain API call carries no instruction files or memory.
**Consequence:** no coding-agent CLI at runtime; an ordinary program calling an
API on a schedule. Model routing (R8) still stands over Gemini model ids: a
cheap model for relevance, a stronger one for synthesis.
*2026-08-24*

### D20. The pipeline gets its own scoped Gemini key
Not the key any other tool (an existing chat UI, say) uses.
**Why:** the pipeline feeds untrusted scraped content to a model. A compromise or
a runaway loop must not be able to exhaust or implicate another tool's key, and
per-key billing makes this pipeline's spend legible against a monthly cap.
*2026-08-24*

### D21. The model provider is an abstraction; start on local Claude
Supersedes D19. Tasks declare a model; the runtime resolves it through a
provider adapter. Gemini is one provider, not the provider.
**Start on local Claude** via `claude setup-token` (a long-lived token that
drives `claude -p` in automation on a subscription plan), accepting that the
pipeline competes with interactive work for the same usage window.
**Why:** the abstraction is what lasts; the starting provider is not. Using what
exists avoids a second credential and billing path before the pipeline proves itself.
**Accepted cost:** quota contention is real and was flagged as the most likely
six-month failure. Accepted knowingly.
*2026-08-24*

### D22. Rate limits are a runtime concern again
With D21, rate limits return to the product:
- A task blocked by a rate limit must not advance state or lose findings (R14).
- Being limited must be *visible*, never silent.
- **Urgent alerts must not depend on a model.** "Disk 95%, backup failed" is
  deterministic; the model only adds polish. With no provider available, the
  urgent path composes from a template and still delivers.
*2026-08-24*

### D23. Build the rate-limit harness before the pipeline
The harness (durable work ledger plus resumable runner) comes first.
**Why:** long work spans several usage windows, and D21 put a runtime form of
the same problem in scope. Building it first makes every later unit resumable
and exercises the design before the product depends on it.
**Gap flagged at the time:** the requirements had no harness section, so it got
its own spec (docs/HARNESS.md) before it was built.
*2026-08-24*

### D24. Conversational follow-up is out of scope
curated-digest owns **proactive** delivery only. Asking questions of the
underlying data belongs to whatever interactive interface the operator already
uses.
**Why:** keeps the system one-directional (D2) and avoids re-opening the
interactive surface D2 removed.
*2026-08-24*

### D25. The harness runs unattended; resume is never a human action
Agree a plan, walk away, and it resumes itself when the window reopens. A human
is involved only when work is genuinely `stuck`, never when it is waiting.
**Defaults:** 3 retries, 24h stuck timeout.
**Constraint:** keep it tiny. The critique that harness-first delays proof of
value is accepted as a size limit, not a veto: a state machine over one SQLite
table plus a CLI. If it outgrows a few hundred lines, the critique was right.
*2026-08-24*

### D26. Spend ceiling $10 per harness run
A subscription may have usage credits enabled; if so, an unattended loop could
consume them silently. $10 guards against that and is not an expected cost:
without credits the usage window is the real bound and the ceiling never engages.
*2026-08-24*

### D27. Parse RSS with the standard library, not feedparser
**Design goal:** stdlib-only, so it runs on a locked-down host with no package
manager, no virtualenv and no root, and an unattended build never blocks on a
manual install. RSS/Atom parsing uses `xml.etree` plus `email.utils`.
This is not only making the best of it. The RSS parser is the one component that
ingests hostile internet content in-process, and ~200 lines we control are a
smaller attack surface than 10k lines of third-party XML handling. R36 already
requires an unparseable feed to be reported as **broken**, not silently empty,
so the long tail of malformed feeds that feedparser rescues becomes a visible,
actionable report instead of a silent difference.
**Revisit if:** real feeds fail to parse because of our bug rather than theirs.
*2026-08-24*

### D28. Curation runs on Gemini; Claude keeps the trusted-input work
Split by *trust of input*, not by cost or quality.
The Claude adapter is locked down (no tools, no MCP, manual permissions), so an
injected instruction reaches a model that cannot invoke anything. But that
boundary is made of **flags**. A CLI upgrade that changes a default, a task that
adds `--add-dir`, or one wrong edit moves it, and the process underneath still
runs as the operator's user with their files and credentials.
A Gemini call is an HTTPS POST. There is no tool layer to misconfigure, so the
boundary is structural. Full control of the model's output yields text, and
text naming an item id we never sent is discarded.
So: anything touching raw fetched content goes to Gemini. Anything reading the
operator's own data may use either. Secondary benefit: the scoped key does not
share the subscription's usage window.
*Caveat at the time of writing:* the Gemini adapter was written and tested with
mocks only; the Claude path was verified live.
**Revisit if:** Gemini quality proves inadequate for relevance judgment; the
honest fix is then a scoped second Claude identity, not relaxing R20.
*2026-08-24*

### D29. Items are kept six months, and only once nothing needs them
R13 retains items on purpose, but nothing deleted them, and a busy
multi-subreddit task can ingest ~150 a day. The tick now sweeps items older than
**180 days**, and only those every task reading that source has settled.
**Age alone would have been wrong.** A task rate-limited or broken for a week
still owns an undelivered backlog; deleting it would break R14 from the cleanup
side, the one place the rule is easy to forget.
**`reported` rows are not swept.** They become tombstones: a feed that still
lists a six-month-old entry would otherwise be re-ingested as new and sent
again (R12). Three columns per item is the price; item bodies are what grow.
**Revisit if:** a renderer needs to look back further (the print edition is the
plausible one), or tombstones rather than bodies become the cost.
*2026-08-24*

### D30. A source stuck on 304 is judged against its own cadence, not the poll rate
R36 says broken must not look like empty. The loud half (404, parse error,
timeout) was covered. The quiet half was not: a retired feed whose server keeps
answering **304** reads as "nothing new" at every layer, and the pipeline stays
correctly silent (D7) forever. `last_change_at` now moves only on a real body.
**The threshold is not 3x the task's schedule.** A changelog that is polled every
6h and publishes weekly is quiet for three poll intervals on an ordinary day.
Alerting on that would fire five days in seven, suppress the watchdog ping for
those days (turning R39's liveness signal into a permanent false alarm), and
train the reader to mute the channel that also carries findings (R16). So the
baseline is the feed's **observed** change cadence, floored at the poll interval
and estimated from distinct `fetched_at` values, and 3x applies to that.
**Deliberately blind:** a feed with no ETag or Last-Modified never returns 304,
so it is out of scope; a source already counted broken is not reported twice.
**Revisit if:** healthy feeds get reported (distrust the estimator first), or a
cadence change makes old history dominate the estimate.
*2026-08-24*

### D31. (Moved to tools/PLAYBOOK.md, lesson L1: a build-process measurement.)

---

### D32. A check's exit code is the finding, and an unexpected one is a broken check
The shell source could have parsed stdout for a keyword, or asked each check to
emit JSON. Both make a check that crashes indistinguishable from a check that
found nothing, which is R36's failure aimed at the alarm itself.

`0` healthy, `1` a finding, **anything else means the check is broken** and
raises SourceError so it lands in `source_state` and gets reported. A deleted
script, a missing interpreter, a `docker` that is not on PATH and a check killed
by the OOM killer all land in that third bucket rather than reading as silence.

**This was not theoretical.** An early disk check used a `df` flag combination
df refuses, and the failure was piped into an empty loop that exited 0: a
confident all-clear from a check that never ran, on a box with a filesystem at
96%. Every check should prove in tests that losing its tool is loud.

**Item identity is the first line of stdout**, so a standing problem is one item
reported once rather than a notification every run. The cost is that checks must
keep volatile numbers out of their headline, which is a documented rule rather
than an enforced one.

Checks run from the config home, not the engine: they belong to the operator's
instance, and a task can say `checks/disk.sh` without naming an absolute path.

**Revisit if:** a check needs to report several independent findings at once.
One check per source is the current answer and it costs nothing.

### D33. The hour window gates running, not sending
A digest that arrives at 3am is a notification nobody wanted. The obvious fix is
to hold the rendered artifact until morning, and it is the wrong one: it spends
the model call at 03:00 to build something nobody can be shown, and it puts a
queue of undelivered artifacts between R14 and the send it protects.

Gating `is_due` instead means a held task never fetches, never pays and never
records a run. It is simply due again when the window opens, and R14 is
untouched because nothing ran.

**The health alerter is deliberately exempt.** R25 and R42b promise that a
broken host interrupts within one tick, with no model in the path. Windowing
that would trade the one alarm worth waking up for against digests that are
worth nothing at 3am. Only content keeps hours.

**Revisit if:** a task wants a window per weekday, or the `prompt` urgency tier
gets implemented: a silent-notification tier is a different answer to the same
problem and may make windows redundant for some tasks.

### D34. What was delivered is archived; what was judged already was
`reported` recorded which items went out. The sentences the curator wrote about
them, the only thing the reader actually reads, were discarded on send. Every
criteria and prompt change was therefore unmeasurable: no A/B, no way to see a
regression in the voice, no way to answer "why did it say that" a week later.

`deliveries` stores each message as sent, written in the same confirmed-send
branch as `mark_reported`, and `task sent` reads it back. It is denormalized on
purpose: it must survive the six-month item sweep (D29), because an archive that
empties itself is not one.

**Revisit if:** a feedback signal arrives (a reaction, a reply, a tap). This
table is the join target for it.

### D35. Job boards: structured feeds, filtered in `fetch`, titles never paraphrased
Greenhouse and Ashby both publish public board APIs, so the `greenhouse` and
`ashby` sources read JSON rather than scraping rendered careers pages, several
of which sit behind bot challenges anyway.

The filter is in the task url (`office_id=`, `location=`) and applied in
`fetch`, because `parse` only ever sees bytes and a source id (R2). Ashby's
public API exposes location names, not the uuid a careers page filters on, so
the filter is the name. A filter that matches nothing on a full board raises
`SourceError`, so a renamed location reads as broken rather than quiet (R36).

A posting's title, team and location are the facts the reader acts on, so the
source builds them into `Item.title` and the link from the posting id, and the
task sets `bullet: title+line`: the renderer links the source's title and puts
the curator's line under it as the reason. The model cannot misstate a title it
never writes.

**Revisit if:** an employer moves off its board provider (the source goes
broken, not quiet), or an office id or location name changes.

### D36. The curator is told which source each item came from
A digest spanning several feeds sent the model items with no source attached.
A post about a feature whose name two products share went out credited to the
wrong product, because the criteria happened to name that one first. Each item
block now carries `source:`, the tail of the source id. That id comes from the
task file, so it is trusted text and adds no injection surface.

**Revisit if:** a source id stops naming its product (an opaque id like
`feed1`). The fix then is an optional, operator-written `about:` per source.

### D37. A check finding lasts as long as the condition, not forever
R12 ("an item reported once is never reported again") is right for feed items,
which are events. A shell check's finding is a state, identified by its
headline (D32). Under R12 a fault that cleared and later recurred matched the
old `reported` row and was suppressed: a poller stopped for twelve days and the
digest stayed silent because the same headline had been delivered weeks
earlier, for a different outage. Now, after a successful fetch and parse, a
source that declares `FINDINGS_ARE_CURRENT` (shell) forgets every finding it no
longer reports: the item and all tasks' `reported` rows. A recurrence is a new
item and alerts again. A broken check (R36) clears nothing, and a dry run's
forgetting is rolled back with the rest of its writes (R46).

Cost: a check that flaps re-alerts on every return. That is accepted; a
flapping fault is worth hearing about, and R16 escalation is the place to
damp it if it gets noisy.

**Revisit if:** a source needs both behaviours, or flapping checks become noise.

### D38. A provider's capacity or billing wall reaches the harness as a rate limit, and a stuck task waits for its next cycle
The Gemini adapter already raised `RateLimited` for 429 and 5xx, and `task run`
re-raised it expecting the harness to classify it from the exit. Nothing wrote
the result sidecar and `ratelimit.classify` only knows Claude CLI signatures,
so the traceback was an ordinary exit 1: three attempts, then `stuck`. A 402
(billing) was a plain `ProviderError` and did the same. Dispatch only treats
pending/running/rate_limited as busy and `last_run` is only recorded on
success, so the next tick submitted a fresh unit: a fail, stuck, resubmit loop
(69 stuck units in 14 days, with deliveries landing hours after their
schedule). Health never looked at stuck units, so a stuck task was silent
until `stale_tasks` fired at 3x its interval.

Now `task run` catches `RateLimited`, writes the H8 sidecar
(`outcome: rate_limited`, `limit_kind`, `resume_after`) and exits 75
(EX_TEMPFAIL), so the unit yields without burning a retry (H9). A 402 is a
`RateLimited` of kind `billing`: it is the account's fault, not the task's,
and H14 still turns it stuck after 24h. Dispatch no longer submits for a task
whose newest unit is `stuck` and was created in the current schedule cycle
(`task.cycle_start`: the latest occurrence for "daily at", one interval back
for "every"); it waits for the next occurrence, and `requeue` remains the
human override. Health reports `stuck:<task>` and `billing:generic`
conditions and counts both as unhealthy.

Cost: a task that goes stuck skips the rest of its cycle instead of retrying
on the next tick. That is the point; the retries it replaces were the loop.

**Revisit if:** a provider needs a wall kind that is neither a wait nor a
failure, or per-provider billing attribution is wanted (the key is generic
because units do not record a provider).

### D39. `verbatim:title` curation: no model for tasks whose items are already the finding
Four production tasks had criteria that said "keep every item": shell checks
and pre-filtered feeds whose item text *is* the finding. Their only model
dependency was wording the line, and that dependency stalled a health-check
task on a provider quota. R42b says the urgent path must not depend on a model;
a task whose model has nothing to judge is the same case wearing a task file.

A task's `model` may now be `verbatim:title` (R8's `provider:model` shape, with
no provider). `curate()` returns before `resolve()`: every item kept, tier
`act`, `line` the title with whitespace collapsed, C0/C1 controls, bidi
controls and zero-width characters stripped, and capped to the renderer's
visible budget (`LINE_CHARS` less the bullet), with `…` on truncation. An
empty title falls back to the first non-empty body line. Cost is 0.0 and `why`
is empty. `looks_like_injection` still runs and sets the flag as the model path
does (R30). Any other `verbatim:<x>` is a `TaskError` naming the allowed value;
`task run --model` shares the rule through `valid_model`.

Cost: no rewording, no relevance judgment. A feed that needs either must name a
real model. The sanitising is now the only defence on that text (R29), so it
is a fixed list rather than a configurable one.

**Revisit if:** a task wants the body, or a templated line, rather than the
title (add a second allowed value, not a free-form one).
*2026-12-02*

### D40. A tick drains the queue, urgent first
`run` executed one unit per 10-minute tick, so six tasks due together
delivered about ten minutes apart over an hour. `run --drain [--budget N]`
(`runner.drain`) now repeats the tick step. Units carry a `priority` column
(migrated into existing ledgers by `connect`): dispatch submits `urgent` at 10
and `digest` at 0, and `claim` orders `priority DESC, next_at, attempts,
rowid`. A drain stops when idle, when paused (checked before every claim,
H16), when the elapsed time passes the budget (default 420s, checked before
each claim, so a started unit finishes), or on the first `rate_limited`
outcome: providers are shared across tasks, so the rest of the queue would run
into the same wall, and urgent units already went first. Reconcile and sweep
run once per drain. A unit run in a drain is not claimed again in that drain,
so a failed attempt waits for the next tick (H7) instead of spending its whole
retry budget back to back. `tick()` and plain `run` are unchanged.

Cost: a tick can now run for the whole budget, so the budget must sit well
inside the timer interval and leave room for `health --notify` after it. One
slow unit can still delay the units behind it by its own duration.

**Revisit if:** units need concurrency, or a rate limit on one provider should
not stop tasks that use another.
*2026-12-02*

### D41. The `prompt` urgency is removed
D13 added `prompt` as a third delivery mode: its own message, silent
notification. No task used it, the delivery layer never implemented the
silence, and the operator found a silent tier indistinguishable from the
others: with notification sound off for the whole channel, silent and loud
look the same. A tier with no observable effect is a setting that misleads.

`URGENCIES` is now `("digest", "urgent")`. A task file naming `prompt` is a
`TaskError` saying it was removed (D41) and to use `digest` or `urgent`, rather
than the generic "must be one of". R23 shows the tier struck through, as R24
shows its removal; D13 and D33's mention of it stand as history.

Cost: none for existing tasks. A future need for timely-but-quiet delivery has
to be designed against a reader who has already muted the channel.

**Revisit if:** a channel gains a delivery mode the reader can actually
perceive as different (per-message sound, a separate chat).
*2026-12-02*

## Open

- ~~**O1** Repo name.~~ **Resolved: `curated-digest`.**
- ~~**O2** Calibre.~~ **Resolved: rejected (D15).**
- ~~**O3** Print/e-reader edition format.~~ **Resolved: fixed-layout PDF via Vivliostyle (D16).**
- ~~**O4** Digest cadence and time.~~ **Resolved: there is no global cadence.**
  R7 makes `schedule` a per-task field; a changelog watch and a database
  summary have no business sharing one clock.
- ~~**O5** Rate-limit harness sequencing.~~ **Resolved: harness first (D23).**
- ~~**O6** Conversational surface.~~ **Resolved: out of scope (D24).**

### D42. Anthropic Messages API provider; key from a file only
`anthropic:<model>` (for example `anthropic:claude-haiku-5-5`) calls
`POST /v1/messages` over plain HTTPS, stdlib only (D27). Like Gemini it has no
tools by construction (R20). Thinking control is per model, because a wrong value is a 400: Haiku sends `thinking: {"type": "disabled"}`, Sonnet `{"type": "between_tools"}`, Opus and unknown models omit `thinking` and send `output_config: {"effort": "low"}`. The body has
no `temperature` or `top_p`: Haiku 5.5 returns 400 on non-default sampling, so
the adapter does not set what it cannot set. Cost comes from the usage block
against a price table (Haiku 5.5 steps up for prompts over 100K tokens; an
unknown model prices at the most expensive entry, so the R44 ceiling cannot go
permissive).

The key is read from `anthropic.env` (`ANTHROPIC_API_KEY`, 0600, relocatable
with `CURATED_DIGEST_ANTHROPIC_KEY_FILE`) and never from the process
environment. The `claude` adapter runs `claude -p`, which bills the API instead
of the subscription whenever `ANTHROPIC_API_KEY` is in its environment. A
provider that honoured that variable would make exporting it for any unrelated
reason silently move the claude adapter onto the API meter. `check` therefore
validates the file even when the variable is set.

Errors follow D38. 429, 529, `overloaded_error` and 5xx that persist through
the inline retries yield as `RateLimited` `provider_quota` (honouring
`retry-after` when present). A 400 whose body says the credit balance is too
low yields as `billing`. Other 4xx and network failures are `ProviderError`.
A `refusal` or `max_tokens` stop reason is a `ProviderError`: a refused or
truncated answer must not be judged as if it were complete.

Cost: a second credential file and a second price table to keep current.

**Revisit if:** the `claude` adapter stops depending on the environment key, or
a model accepts sampling parameters that curation would want.
*2026-12-02*

### D43. Inline buttons: callback-only inbound, narrow exception to D2
D2 removed the inbound path because a chat surface brought an untrusted-input
threat model, permission relay, approval fatigue and an always-on daemon. The
operator asked (2026-12-02) for one thing back: a tap from the phone, to give
feedback on an item and to approve a prepared action in one step, without
opening a terminal. Inline buttons do that without bringing back any of what
D2 removed, so they are an exception to D2 rather than a reversal.

A task may declare `actions: [{id, label}, ...]` (at most 4). Each item the
renderer presents then gets one row of buttons; in a digest of several items
the bullets are numbered and each row is labelled with its number, because a
Telegram keyboard belongs to a message, not a line. The keyboard rides on the
last chunk. A button's callback data is `<task code>|<action id>|<token>`: 6
hex of sha256(task id), the action id, and 8 random hex minted per delivered
item into `action_tokens` (task, source, item, title, created_at). At most 32
bytes, inside Telegram's 64. Nothing about the item is in the button.

`curated-digest callbacks` answers taps. The constraints that keep D2's threat
model:

- **No free text.** getUpdates asks for `callback_query` only; anything else
  is skipped. Messaging the bot still does nothing (N1).
- **Allowlisted sender.** Only the configured chat and, when
  `TELEGRAM_ALLOWED_USER_ID` is set, that user. Others are logged `ignored`
  and get no answer.
- **Callback data is untrusted.** One anchored pattern, then a token lookup;
  an unknown, expired (14 days) or mismatched token answers "expired". The
  action must still be declared by the task file. The handler receives the
  task, action and item ids from the engine's own row, never a field from the
  tap.
- **A deterministic handler.** The operator's program
  (`CURATED_DIGEST_ACTION_HANDLER`) runs as an argv list with no shell, the
  R32 allowlisted environment and a 30s timeout. Its first stdout line (60
  chars) is the answer shown on the phone.
- **No model in the loop.** Nothing a model wrote reaches the handler; the
  curator's line is display text only (R31).
- **No daemon.** A run is a bounded long poll (50s budget) started by a
  one-minute timer, under a lock. No process waits for messages between runs.

Every tap and its outcome go to `actions`, append-only by trigger. The update
offset is persisted before a tap is handled, so a crash loses a tap (visible:
no answer on the phone) rather than running a handler twice. A repeat tap on
a button that already succeeded answers "already done" for 24 hours without
running the handler; a failed one can be retried.

Cost: a second process talks to Telegram, and it consumes the bot's update
queue. Nothing else may call getUpdates (or set a webhook) on the same bot:
updates it confirms are gone for the other consumer, and `allowed_updates`
persists per bot. A task with actions also depends on the operator's handler
being correct; the engine guarantees what reaches it, not what it does.

**Revisit if:** a tap needs a parameter (that is free text by another name),
an action needs a second confirmation, or a second consumer of the bot's
updates appears.
*2026-12-02*

### D44. `shell-items`: a check may report several findings
D32's revisit condition: "a check needs to report several independent findings
at once". Buttons (D43) made it real. Five new postings or three finished
builds folded into one headline are one item, one row of buttons and one
identity that changes whenever any member changes, so a tap could not say
which one it meant.

`shell-items` runs a command exactly as `shell` does (config home, allowlisted
environment, timeout, output cap, the same exit-code contract). Exit 1's
stdout is one JSON object per line, `{"id", "title", "body"?, "url"?}`. The id
is the item's identity and what an action handler receives; it must be
printable, at most 200 chars, with no surrounding space and no leading `-`
(it becomes an argv element). Findings are states (D37): one the check stops
emitting is forgotten. A malformed line, a duplicate id or more than 50 lines
is a broken check (R36), never fewer findings.

`shell` is unchanged; a source type that is addressed by a command declares
`COMMAND_SOURCE` and takes `run` in a task file.

**Revisit if:** a check wants per-item urgency or tier, rather than the task's.
*2026-12-02*

### D45. Bundles: several tasks, one message
D6 promised one message instead of a trickle, but the unit of batching was
the task: every digest task due at the same hour sent its own message, so a
morning with four tasks due at 07:00 arrived as four notifications in three
minutes (D40 made them arrive together; it did not make them one). The
operator asked for one morning message.

A task file may declare `kind: bundle` with `members: [task ids]`, a
`schedule`, an optional `window`, `renderer`, `channel`, `urgency` and
`heading`, and nothing a member owns (source, criteria, model, prefilter,
bullet, link, actions are load errors). A member declares
`schedule: bundled`: it is never due on its own (`is_due` is false), and its
sources, prefilter, model, curation, dedup and actions are unchanged. When the
bundle runs, each member runs through the same `_prepare` a task uses, up to
rendering, and the renderer's `render_bundle` builds one message:

- **First line is the verdict**, for the notification preview: "3 need you ·
  2 FYI · 1 not working", parts with zero left out, then the heading. A
  member's `act` findings count as "need you".
- **Sections** are the member's heading without its date, as a bold line
  (linked when the member has a `link`), then its bullets as the task's own
  digest would show them (tier caps per member, R27). Members with `act`
  findings or a broken line come first, then FYI-only members, each group in
  `members` order.
- **A member with nothing new adds nothing** (R26). If every member is empty
  there is no message. There is no "All quiet": a message that says nothing
  happened is the heartbeat D7 rules out.
- **Buttons (D43)** are numbered across the whole message, so a keyboard row
  can only mean one bullet. Only items with buttons are numbered, and in a
  bundle they are numbered even when there is one. Tokens are minted per
  member exactly as before, so a token still maps to (member task, item) and
  the callbacks poller and handler are unchanged. Each row records the body
  line of its bullet (`Artifact.button_lines`), and the channel puts it on the
  chunk holding that line; without anchors (a single task) rows stay on the
  last chunk, as D43 had it.

R14 applies to the message: nothing advances until the one send is
confirmed, then the archive row (`kind: bundle`, under the bundle's id) and
every member's `reported` rows are written in one savepoint, each member on
exactly the item ids it showed (`Artifact.sections`). A failed or refused
send advances no member. Rejections are still settled at curation, as for a
single task (R22).

Failure stays visible and isolated (R35, R36):

- A member source that failed **this run** is a line under that member
  ("disk not working (1 failed fetch)"). A standalone digest waits for three
  consecutive failures; a bundle that runs once a day would then hide a dead
  check for three days. Failing sources of tasks outside the bundle are listed
  in a closing "Not working" block, as every digest does today.
- A member whose curation raises a `ProviderError`, or anything unexpected, is
  a line ("not run: model error"); the error text never reaches the message,
  because it can carry fetched or model text (R31). Its findings wait.
- A member listed but not runnable (file did not load, urgent, its own
  schedule, already in another bundle, another channel) is excluded and named
  under "Not working", and `load_all` reports it as a task error, so `check`
  and `health` see it. A `schedule: bundled` task no bundle lists is a task
  error too: it would otherwise never run, silently.
- A member that hits a provider wall (`RateLimited`) is held, not shown. The
  rest is delivered, then the bundle raises `RateLimited` so the harness
  yields and retries it (D38). The retry re-runs every member; those already
  delivered have nothing new, so the retry says only what was held.

**Urgent is never bundled.** A task with `urgency: urgent` may not say
`schedule: bundled`, a bundle's own urgency must be `digest`, and an urgent
task listed as a member is excluded. Urgent delivery stays on its own message
within one tick (R25, R42b).

Health treats a member's interval as its bundle's (R37), and a real bundle run
records a run for every member it ran, so a member that stops running is
still flagged stale.

Cost: a member's own hour and its standalone "Not working" report go away; a
held member waits for the bundle's retry rather than its own; a long bundle
splits into several Telegram messages at 4096 characters. The tier caps stay
per member, so a bundle of many busy members can be long.

**Revisit if:** a member needs its own hours inside a bundle, a bundle needs a
cap across members, or two bundles want the same member.
*2026-12-03*

### D46. `inbox`: other programs on the host notify through the engine
Scripts that wanted to tell the owner something held the bot credential and
called the chat API themselves. Each carried a secret it did not otherwise
need and its own throttle, and those hand-rolled throttles were where the
bugs were (a loop re-sending every run, a recovery that never re-armed). The
engine already owns curation, dedup, schedule, delivery and R14; a producer
should only have to say what is true.

`inbox` is a source type: `{type: inbox, id: alerts}` reads
`<inbox_dir>/alerts/*.json`. `inbox_dir` is `$CURATED_DIGEST_INBOX_DIR`, else
`<state dir>/inbox`. A file is the current state of one condition, keyed by
its file name. Writing it opens or updates the item; deleting it, or
`"state": "resolved"`, resolves it. That is exactly D37's model
(`FINDINGS_ARE_CURRENT`), so a condition that clears and returns alerts again,
and the engine never consumes or deletes a producer's file.

A queue is the wrong shape. Consume-on-read loses the message if the process
dies between the read and a confirmed send (R14), and "the disk is full" sent
forty times is forty events where the reader needs one state.

Schema: `title` (required), `body`, `link` (http/https, else dropped), `state`
(`open` | `resolved`), `expires` (epoch seconds; past counts as absent).
Unknown fields are ignored. There is no urgency field: urgency, schedule,
heading and bundling belong to the task, so a producer cannot escalate itself
(R25). Identity is source, key and title (as D32 keys a shell finding on its
headline): an unchanged title is reported once, a changed one alerts again,
a body-only change does not.

Untrusted by construction: any local process can write here. Text is stripped
of control, bidi and zero-width characters and capped (titles 200, bodies
2000; the same strip as D39, now in `textclean`), symlinks are not followed,
names are validated at task load and again before the path is built. Inbox
text is rendered, never obeyed; use `model: verbatim:title` so no model reads
it at all.

Visibility (R36): a missing directory is a producer that has not written yet,
so zero items and not broken. A file over 8 KB or that will not parse becomes
an item `inbox: unreadable entry <key>` and does not hide the other files (one
younger than 10 s is skipped, as a writer that does not rename may be
mid-write). More than 50 entries raises `SourceError("inbox flooding: N
entries")`, so the broken-source report fires. `health` reports a directory
holding entries that no task reads (`inbox-orphan:<name>`).

`curated-digest notify SOURCE KEY --title T [--body B] [--link URL]
[--expires EPOCH | --ttl SECONDS] [--resolve]` is the producer side: it
validates, writes atomically (dot-prefixed temp file, then rename; dirs 0700,
files 0600) and prints one JSON line; exit 2 on a validation error. It needs
no credentials and loads no provider or channel.

Cost: delivery is as late as the reading task's schedule, not immediate; use
a short `every` schedule with `urgency: urgent` for what must be fast. A
producer on another user account cannot write the 0700 directories. A
condition that flaps faster than the schedule is seen only in its state at
each run. A first-run task treats entries already present as the watermark
(R15) like any source.

**Revisit if:** a producer needs delivery faster than a tick, needs to write as
a different user, or needs per-message urgency (the task would have to grow
a mapping; the file still should not).
*2026-12-05*

### D47. Editions: a paged static site from per-channel cards
A reading surface the reader works through to an end, rather than a stream
that has no last page. An edition is a home screen of tiles, one per
channel; a tile opens one to six screens; the last screen is "End of
edition". The target is a paper-like display's browser, so the output is one HTML file per
screen, plain links, no script, no scrolling needed, no animation.

Three stages with a file between each, so any one reruns alone: a channel's
writer produces a card (JSON), the card is stored under
`<state dir>/edition/editions/<date>/`, and `site.render` turns stored cards
plus a theme into files that `publish` swaps into place. Cards separate
content from design: a theme change is `edition render --theme`, a
re-render with no writer run and no model call.

**Why one file per screen:** browsers on paper-like displays repaint whole pages cleanly and
scroll badly; a page that fits the screen is the unit of reading.

**Rules carried over.** A card is untrusted however it was made (R31):
validation is strict and closed, every field is escaped and every url
re-checked at render (R29). A renderer fetches, judges and delivers nothing
(R3); `publish` knows nothing about what produced the files (R4). A channel
whose writer or card fails is `stale` (last good card, dated) or
`unavailable`, on the page and in the build summary, and never looks quiet
(R36). Writers run with a scrubbed environment (R32).

**D16 is not withdrawn.** The fixed-layout PDF for print remains the plan for
a paper-like device that wants it. The HTML edition is the first styled
renderer built, and it shares D16's shape (curated structure, then a
template), only the output differs.

Writers in this change are `shell` (a command, no shell, stdout is the card)
and `file`. `channels.WRITERS` is the registry where a model writer lands
next; it keeps the no-tools rule (R20) and parses strictly (R31) like any
other. (The `model` writer landed in D49.)

Cost: a nightly build is as stale as its schedule; there is no interactivity
beyond links. Pagination is the writer's job, capped by `max_screens` and
per-screen limits, so an overlong card is rejected rather than trimmed.
**Revisit if:** a device needs scripts or images, a channel needs updates
between builds, or the model writer wants a layout choice the card cannot
express.
**Tones, not colours.** A tile, a figure and a list item may carry a `tone`
(good, warn, bad, info). A card says what a line means and the theme picks
the colour, so colour stays a design decision and a card stays valid on a
greyscale display. The set is closed; a tone never reaches markup as free text.
*2026-12-12*

**Amended 2026-12-13 (D71).** "No script" now means the pages work with none: every
page still renders, navigates and records an answer with scripting off. One
first-party file, `edition.js`, may enhance interaction, under a Content-Security-Policy
that allows scripts from the page's own origin only. Content, cards and writers still
never produce script; see D71. D73 adds page turns, a freshness check and dwell time to
the same script.

### D48. Edition answers: a fixed-answer tap, a second narrow exception to D2
A card may ask a question with one to four fixed answers (an `ask` block), and
a tap on the page is recorded and handed to the operator's existing action
handler. The operator wanted to act on an edition item from the reading
device (accept a recommendation, defer it) without a terminal or a phone.
This is the edition's first inbound path, and the second exception to D2
after D43.

**What D2 removed.** An untrusted-inbound threat model, permission relay,
approval fatigue and an always-on daemon. Nothing here brings back the first
three; the fourth is the cost below.

**Why this stays narrow.**
- **Fixed answers, no free text.** The page offers one to four answers the card
  declared. The request carries a token and an answer id and nothing else: no
  query parameters, the body is never read, there is no field a person types
  into. The question, channel and allowed answers come from the token's row.
- **One-use, at most once.** A token takes one answer, ever, and the handler
  runs at most once: the token is reserved in the database before the handler
  runs, and a second request finds it spent and shows the first answer. Only a
  clean non-zero exit (the handler said it did not happen) releases the token
  for a retry. A timeout, a crash, a killed service or a failed result write
  leaves it spent, and the page says "This may have run. Check before trying
  again." An ask is identified by (edition date, channel, ask id): once any
  token for it is spent, a rebuild mints nothing and the page shows it as
  answered, whatever the text now says; a changed ask before any answer
  retires the old token.
- **A confirm step.** A GET must never change state (browsers, proxies and
  link previews prefetch), and taps misfire on a touch display. The link opens
  a confirm page; only its POST records, and a POST must be same-origin
  (`Sec-Fetch-Site`, `Origin`). No cookies, no sessions.
- **Loopback plus the operator's private network.** The service binds
  loopback and refuses anything else without a flag. It is reached through
  the operator's reverse proxy on a private network, under a path prefix.
  Optional `allowed_hosts` pins the host the proxy forwards. A POST must carry
  `Origin` or `Sec-Fetch-Site` and every one present must be same-origin.
  Reading a request has a 15s wall-clock bound and at most 16 connections.
- **Optional identity.** Any process on the host can reach loopback and set
  this header, so the check protects against other devices on the network,
  not against local code. With `allowed_logins` set, the request must carry a
  matching `Tailscale-User-Login`. The header is trustworthy only behind a
  proxy that sets it and strips any client-supplied copy; behind anything else
  it is a string the client chose. Unset, loopback and the proxy are the only
  wall, and the docs say so.
- **A deterministic handler, no model.** Ask ids and answer ids are chosen by
  the card's writer and are untrusted (a model may write cards later). The
  handler must allow-list (channel, ask id shape, answer) and never use an id
  as a path or a command. The confirm page shows the card's label, not what
  the handler will do, so a handler must be safe for a confirmed tap on a
  misleading label: no destructive or money actions. Ask ids should name the
  decision, not the day; an id that recurs gets a fresh token each edition
  date. `CURATED_DIGEST_ACTION_HANDLER` is run
  by the same code D43 uses (argv list, no shell, R32 scrubbed environment,
  30s timeout) with `edition:<channel>`, the answer id and the ask id. Nothing
  a model wrote reaches it: the ask text is display only and a card is
  untrusted (R31). With no handler the answer is recorded and nothing else
  happens.
- **Append-only log.** Every request on a real token by an allowed caller is
  a row in `answer_log` (outcome `started`, `done`, `failed`, `uncertain`,
  `recorded`, `duplicate`, `expired`, `refused` or `invalid`), immutable by
  trigger. A URL that fails the one anchored pattern, an unknown token and a
  refused login get a 404 or 403 and one stderr line, not a row, so a
  stranger cannot grow the table; a successful GET (a confirm page) is not
  logged either, since prefetch would drown the log. The one mutable table is
  `token_state`, which is what makes a token spent.

**Tokens** are 32 random hex, minted at build for every ask in a card that
validated in that build, and stored in `<state dir>/edition/answers.db` rather
than the engine ledger: D47 keeps the edition off the digest's store, and a
long-lived listener should reach one small file, not the ledger. A stale card
carried forward, a `--no-publish` build and `edition render` mint nothing; a
render reuses live tokens so a theme change does not break open links. Tokens
expire after 36 hours (`answer_ttl_hours`); the expiry is stored on the token
at mint, so changing the setting later reopens nothing. `curated-digest edition answers
list --json` is how other programs read decisions.

**Cost:** a listening process, which D43 avoided: something must keep
`edition answers serve` running and the proxy configured. The answer a person
gives is only as safe as the handler that acts on it; the engine guarantees what
reaches it, not what it does. The reservation lives in the database, so two
service processes cannot run one token's handler twice. Anyone who can reach the port and passes the
identity check can answer an open question, which is the point and the limit.

**Revisit if:** an answer needs a parameter (free text by another name), the
service must be reachable from outside the operator's private network, a
second identity source than the proxy header is needed, or answers should
trigger anything other than the operator's own handler.
*2026-12-12*

### D49. The `model` edition writer, and market analysis under a label
A channel can turn collected source items into a card with a model, no tools
(R20). The writer is a third kind beside `shell` and `file` in
`channels.WRITERS`, as D47 anticipated. YAML keys under `writer:` are `type:
model`, `model` (mandatory `provider:model`, R8), `sources` (the task source
syntax, so existing collectors and R36 failure handling apply unchanged),
`prompt` (a file in the edition dir, the operator's trusted instructions),
`max_items` (default 40), `max_screens` (default 1, at most the channel's),
`budget_usd` (default 0.50) and optional `label`.

**Containment.** Items reach the model only inside `<untrusted_item>` tags with
the delimiter stripped from their text, under opaque ids (`i1`, `i2`). The
model never emits a URL: a link is `item:<id>`, the writer swaps in the real
url from the source item, and any URL-like text, unknown id, unknown block
type, extra key or `ask` block rejects the reply. One retry with the validation
error appended; then WriterError, and D47's stale or unavailable handling
applies. An `ask` is refused because it is the one block that can lead to
something inbound (D48) and a model-written one would be attacker-influenceable.
No source items at all is also a WriterError: a channel that cannot say it saw
anything must not look quiet.

**Budget.** A ceiling, not a target. Before each call the writer estimates cost
pessimistically (3 characters a token, a price above any current model's); after
it, the provider's reported cost replaces the estimate, or the estimate stands
when none is reported. Either crossing the ceiling makes the channel unavailable;
a card is never published from a call that went over.

**N4, relaxed in part.** N4 forbade money recommendations in any output. The
operator wants market analysis from public sources in an edition channel. A
model-written channel may carry it if it sets `label: "Analysis, not advice"`,
which the writer appends as a fixed text block on every screen (the model does
not write it), and its input is only public source items. What is enforced: the
input is built solely from `sources`; no instance holdings, account data or task
state is ever added to it (R19a), and the label is rendered by code. What is not
and cannot be: whether the analysis reads as advice, or whether an operator
points a `shell` source at private data. That second case is the operator's own
config and is stated in REFERENCE. Digests and every other writer keep N4 as
written.

**Cost:** a model call per such channel per build, bounded by `budget_usd`; a
build of the sample makes none. **Revisit if:** the card needs a field a model
should fill beyond text (that is a schema change, not a writer one), providers
report cost reliably enough to drop the estimate, or a channel needs holdings as
input (that is a different decision, with its own exfiltration review).

### D50. Edition site: a web app manifest and a device-tuned default theme
The reading device is a 6.13 inch colour paper-like display, portrait, about 412 x 824
CSS px, with a browser and no app. Photos of the first placeholder theme on the
real screen showed wasted header space, a mostly blank home page, text too thin,
a pager clipped by the bezel, an overlay button covering the top-right corner,
stacked overflowing answer buttons and tints that vanish. The default theme now
follows those findings (listed in `theme/README.md`), and every page of the
sample edition fits 412 x 740.

**The manifest.** The site builder writes `manifest.webmanifest`
(`display: standalone`, `name` from the edition title, relative `start_url` and
`scope`, so the site works under any reverse-proxy path) and a generated
`icon.svg`, and `render` offers the links to the theme as a new `$head`
placeholder. "Add to Home screen" then opens the edition full screen, without
the browser's address bar. The manifest is JSON written with `json.dumps` from
the manifest title, never string-built, so a title is never markup (R29). It
adds no script and no external request, and it names no host.

**Choices.** The manifest is renderer output, not a theme file, so a swapped
theme keeps it; only the `<head>` links are the theme's, through `$head`. A
theme that omits `$head` loses the links, not the render. The icon is SVG
(stdlib only, D27) with `purpose: any`; some Chrome versions mint a full
installed app only from PNG icons, in which case the shortcut still works but
without an app-style splash. The answers markup gains a class
`ask-n-<count>` so a theme can lay one to four answers in one row.
**Revisit if:** the device needs a PNG icon for installation, or an edition
needs more than one theme colour.
*2026-12-12*

### D51. Bundles: `show: act` and withheld findings
An operator who reads FYI material elsewhere (an edition page) wants the message
to carry only what needs action. A bundle may set `show: act` (default `all`,
D45 unchanged; any other value is a task error). Only findings with tier `act`
are rendered. Must-show lines are unaffected: a member's broken line and the
injection warning. Fail open for notifications: an item from an `inbox`
source (D46) is always shown whatever its tier, and a finding whose tier the
model omitted or gave invalidly (parsed as `fyi`, flagged `tier_defaulted`) is
treated as `act`. Verbatim items are `act` already (D39). The verdict counts only what is shown and has no FYI part. A member
with only FYI findings adds nothing; with nothing left there is no message (R26).

**State.** An item whose kept findings are all FYI is *withheld*: recorded in
`reported` with reason `withheld`, the same table and effect as a curator
rejection (`judged`, R22): it is no longer a candidate, so it does not pile up
or resurface. The reason is distinct from `delivered` because nothing was
delivered. R14 shapes when: it is recorded in the bundle's delivery savepoint,
after the send of the shown part is confirmed, or at once when there is nothing
to send; never after a failed send (the item stays a candidate and is withheld
on the retry), and never on a dry run (R46). An item with an `act` finding that
the tier cap held back is not withheld; it competes again. An item with both
tiers is shown and settled whole, its FYI findings dropped with it.

**Switching back to `show: all` does not send withheld items, and an item
withheld as FYI never resurfaces if it would later be judged `act`** (the same
as `judged`; the dedup key is the item, not its tier). Existing
semantics for rejected items already make a settled item permanent, and
reviving it would send stale FYI as new. Clearing the `withheld` rows by hand
re-offers them.

**Revisit if:** a withheld item turning `act` later should resurface, an
operator wants withheld items available to the edition or
a digest later, or wants FYI to be held for a time rather than dropped.
*2026-12-12*

### D52. Edition theme v3: colour means attention, rows as blocks, one title
Photos of the D50 theme on the real device showed list rows whose bullet landed
beside the wrapped second line with a gap between lines, everything underlined,
mostly empty screens with small text, a header band that repeated the channel
and screen titles, and blue "info" fills on every home tile so nothing stood
out. The default theme is redone: a list is a stack of full-width rows (a linked
row is one `<a class="row">`, 56px or more, no bullet, no underline); body type
is 20px; one slim band (channel, page count) then one title, and the renderer
drops a first heading that repeats the screen title; only `warn`, `bad` and
`good` tiles are filled, info and untoned tiles are white with a left bar, and
warn and bad keep a bold marker so tone survives greyscale; the home header
shows "Saturday 12 December" (renderer-derived, ISO kept in `<time datetime>`);
a link block is a bordered button row like the pager. `render` gains the
`$date_long` and `$heading` placeholders. Breaking for custom themes: the screen
body class is now `accent-<name>` (was `accent-1` to `accent-8`) and tiles carry
`tile-<name>`, so theme CSS keyed to the numbered classes needs updating.

**Colour.** Two jobs, kept apart. Identity: `accent` in a channel YAML is now a
name from a fixed palette (blue, teal, green, olive, orange, brown, purple,
magenta, grey; legacy `accent-1` to `accent-8` map to the Nth colour; any other name is a config error; default by channel position,
first eight in order). It shows as a tile name strip and left bar, the screen
header band and the Next and Read buttons, never as a whole-tile fill.
Attention: warn, bad and good keep whole-tile fills with a thick border and a
marker. Inside cards a tone is a thick left bar (list rows), a coloured number
(figures) or a heavier border and check mark (answers), with no fills; tone is
only ever read from the card's `tone` field, never guessed from text. Tables get
right-aligned, non-wrapping numeric columns (layout only). The pager is
Back | Home | Next with the next channel's name as the label.
**Revisit if:** a second display needs a different density, or tone needs more
than three fills.
*2026-12-12*

### D53. Edition data graphics: quotes, bars, spark, figure deltas
A markets card made of text rows ("S&P 500 705.29 | +0.3% day | -7.2% month")
read as messy on the device. Numbers are now drawn. Three block types join the
card schema, and `figures` gain an optional `delta`.

- `quotes`: `{items: [{name, value, changes?: [{label, text, dir}] (0 to 2),
  spark?: [numbers] (2 to 60)}]}`, 1 to 8 items.
- `bars`: `{title?, unit?, baseline?: number, items: [{label, value: number,
  text?, tone?}]}`, 1 to 8 items; diverges around a drawn zero line when any
  value is negative, negative bars are striped so direction survives greyscale.
- `spark`: `{label, values: [numbers] (2 to 60), text?, dir?}`, one larger line
  with its low and high.
- `figures` item: optional `delta: {text, dir}`.

`dir` is `up`, `down` or `flat` and is stated by the card's producer; the
renderer never parses text to guess it. A direction is always an arrow glyph
(up, down, a dash) plus text, colour is extra. Numbers must be finite JSON
numbers (no NaN, infinity, strings or booleans, magnitude at most 1e12).

**Rendering.** Inline SVG built in Python, fixed viewBox, numbers rounded to 2
decimals by the renderer, card text only through the HTML escaper, never in a
style or a class. `role="img"` and an `aria-label` from the label and the first
and last values. No script, `foreignObject`, external resource or style from
card data. Strokes are 2px or more; colours come from CSS classes and the
existing accent and tone variables.

**Not model-emit-able.** Like `ask`, these blocks are rejected in a model
writer's reply (`NOT_MODEL_BLOCKS`): a model could invent a chart that looks
authoritative. Charts come from deterministic writers (a `shell` or `file`
writer, or an instance wrapper that adds them to an already validated card).
A figures item's `delta` is refused in model output for the same reason.
Prose written by a model should explain what the chart shows.
**Home page density.** The renderer adds `tiles-n-<count>` to the tile list.
Nine and ten tiles use a tighter strip, padding and gaps at every viewport
height, one-line facts clamp, and the ten-tile mode hides attention detail
lines, so ten tiles (two of them attention) fit 412 x 714 without scrolling.
A channel may set `lead: true` (validated boolean): its tile gets `tile-lead`,
a bold fact that may take two lines, for the day's headline.
**Revisit if:** a block needs more than 60 points or 8 rows, or a model should be
allowed to choose a chart type over data the engine computed.
*2026-12-13*

### D54. Edition: source links collect into one Sources strip
A prose card that cited a source under each paragraph spent about 65px per
source row, so a 714px screen with two sources held roughly 50 words. The
renderer now collects every `link` block on a screen that is a source (any link
except the closing short-label button, 12 characters or fewer and last) into one
strip after the content: a bold "Sources" label and bordered chips that wrap,
44px tall, in first-seen order, with a leading literal "Source: " (any case)
removed from the label for display and links to the same url merged. With two or
more sources the chips are numbered ("1 NPR") and the text block a link
immediately follows gets a small bold "[1]" marker, so a reader can match a
paragraph to its source; one source gets no numbers. The strip sits above a
closing button. Hrefs are validated and labels escaped exactly as before; the
card schema is unchanged. Capacity at 412 x 714 with the real pager, 20px prose:
two-line h1 holds about 460 characters (about 75 words) with two chips, 470 with
one, 540 with none; a one-line h1 about 540 with one or two chips.
**Revisit if:** a card needs a source per list row, or chips need to name more
than the label.
*2026-12-13*

### D55. Edition theme: denser reading text
On the real 6.13 inch colour reader the 20px prose at line height 1.45 with 16px
block gaps, a 30px title, a 44px band and a 56px pager left screens a third
empty and read as sparse ("feels like text could be more dense"). The default
theme now sets prose 18px at 1.35, block and paragraph gap 11px, title 25px at
1.15, sub-headings 19px, list rows 18px, a 36px band, a 48px pager button (52px
with its border) and Sources chips 44px tall at 16px (D54's height; the chip is a
secondary target, the one exception to the 48px rule). All of it hangs on custom
properties (`--size-prose`, `--leading-prose`, `--size-title`, `--size-heading`,
`--gap-block`, `--band-height`, `--pager-height`, `--chip-height`, documented in
the theme README) so an instance can retune it. Kept: pure black on white, 22px
side padding (18px is the floor), the empty right-edge zone, a 24px clear bottom
edge, 56px row targets, the home tiles (a screenshot diff shows no change), and the
16px font floor. Also tightened: `--gap` 14 to 12px (status, notice, date and ask
margins), `.b-table` 18 to 17px, list row padding 14 to 12px, chip row gap 8px.
This supersedes D52's body 20px (prose now reads `--size-prose`; `--size-base`
keeps home tiles, `.tile-fact` and `.spark-label`) and D54's chip size.
The old `.blocks:has(.q-compact) .b-link .src` rule is gone: since D54 a link
block that is not the last, short closing button becomes a chip, so a screen can
never carry `class="src"` and the rule was dead. The 5-row quotes panel keeps its
compact tightening (prose at 1.3). Capacity at 412 x 714 with the real
three-button pager, characters of prose on one screen, old to new: one-line h1
627 to 891 with no sources, 553 to 776 with one chip, 553 to 770 with two; two-line
h1 553 to 815, 485 to 733 and 479 to 728; with the 5-row quotes panel and one
chip 252 to 354 (290 to 400 with none); two paragraphs and two chips under a
two-line h1 432 to 708 in all. About 40 to 50 percent more prose per screen,
same number of screens. Figures are line-quantised, so allow about one line
(40 characters) either way.
A Sources chip may now wrap inside itself (up to its row width) instead of staying on
one line, and the first chip stays on the label's line (label `flex: none`, chip
max-width 100% less 84px): a 54-character "Read: Author, Outlet, about 16 min" label made a page 49px wider
than the screen under the nowrap chips of D54.
**Revisit if:** the device photos show 18px prose is hard to read at arm's length
(raise `--size-prose` to 19px, which costs about 10 percent of the gain), or a
second reader with a different viewport is added.
*2026-12-13*

### D56. Edition trust: a freshness line, and a one-tap "not worth it" on the end page
Two gaps on the real device. The page gave no way to tell a quiet night from a
half-failed build (the old "N channels not up to date" box was hidden behind a
tile list, and the "Built HH:MM" line was `display: none`), and the reader had no
cheap way to say which channel wasted his time.

**Freshness line (home).** The edition title is gone from the home page (it stays
the `<title>`); the masthead is the long date, then one freshness line at 18px,
weight 400, black. All OK reads `Built Sat 05:16 · 9 of 9 cards OK` (fixed
English day name from `built_at`, never the host locale). One row with the date
was not possible: both together need about 480px of a 368px column. A card is not OK
when its manifest status is `stale` or `unavailable` (D47: the writer or the card
failed) or its entry carries `placeholder: true`. The build already recorded
status and `built_at`, so the only addition is that flag, set from a new channel
key `placeholder`: a writer may store a stand-in (an instance writes the front
page last, so its channel holds a stand-in until a second pass replaces it), and
that step deletes the flag. Without it a stand-in counted as OK.
With a failure the line always keeps the build time and drops the count:
`! Fitness failed · built Sat 05:16`, or `! 2 cards failed · built Sat 05:16`
for two or more (a single name that would not fit one line is counted too). Its
style is the failed tile's, not the amber attention fill: white, a 2px dashed
black border and a `!`. Amber means "this needs you" (D52) and a failed build is not
that. It survives greyscale because it is a dashed box with a marker.
Capacity: the default theme holds 11 tiles at 412 x 714 with a two-line lead and
three attention tiles (a test renders that fixture in Chrome, skipped when none is
installed). `tiles-n-9` to `tiles-n-12` share one compact layout (4px gaps, 18px
facts, 19px titles, attention tiles lose their detail line from 10 on). That
compact gap rule now wins at every height; before, `.page-home .tiles` outranked
it and it only took effect on viewports under 761px.

**End-page feedback.** With `end: {feedback: true}` the end page carries one ask,
"Anything not worth reading today?", one answer per channel in edition order plus
"All good", as a 2-column grid of 56px targets (the reader rubric; the last answer, "All good", spans the row with 16px above it and no check mark, which would read as already chosen). It
reuses D48 whole: a token minted at build, a one-use link, the confirm page, the
append-only log, the operator's handler.
- **Keying.** The ask is not on any card (a card allows at most four answers and
  a channel must not write the ask about itself), so it is synthesised from the
  manifest and keyed `(edition date, "_end", "not-worth-it")`. `_end` cannot be a
  channel id (ids start with a letter or digit), so it never collides. The answer
  id is the channel id, or `all-good`. A recorded answer therefore carries the
  date and channel id, and `answers list --json` already returns them (`date`,
  `channel`, `ask_id`, `answer`). The handler is called as
  `edition:_end <answer> not-worth-it`, which an operator allow-lists like any
  ask. No new table, no schema change, no new request shape: the URL still names
  only a token and an answer id.
- **One answer per edition.** D48's one-use rule applies to the ask, so after one
  tap the rest are spent and the page says `Answered: <label>`. That is a limit:
  two bad channels in one day yield one signal. The alternative, one ask per
  channel, needs ten tokens and ten confirmations a night for a question usually
  answered "all good"; revisit if the weekly review wants more than one.
- **Same function mints and renders.** `answers.feedback_ask(manifest channels)`
  builds the ask for both, so the page finds the token the build minted, including
  on a re-render after a second pass. A channel with no card gets no button.
- **Config.** `end.feedback` needs `answers_url`, and every channel id must be a
  valid answer id (D43 grammar, 16 characters, not `all-good`); a bad id is a config
  error against that channel file, not a missing button. Labels are channel titles
  cut to 16 characters.
- **Closed state.** "Answered: <label>" and "No longer open" are said in the
  question line at 18px (all asks, Desk included), not on a line of their own. The
  answer that was given is the one filled black button (white text); every other
  closed answer is a dashed outline, so a closed ask cannot be mistaken for an open
  one. Desk's answers were already 56px, so they did not change.

New theme placeholders (`$freshness`, `$feedback`, `$end_class`) are additive: a
custom theme that ignores them still renders. `$built` now carries the day name.
**Revisit if:** the device photos show the 16px warn line is hard to read, the review
loop needs per-channel answers on one day, or a channel title cannot fit 16 characters.
*2026-12-13*
**Amended 2026-12-13 (D71):** the end-page ask is no longer one answer per edition with an "All good" button. Each channel is its own button and its own ask, any number can be flagged, a second tap clears a flag, and there is no "All good".

### D57. Inbox notes declare a tier; `show: act` withholds the fyi ones
D51 shows every inbox item (D46) and every verbatim item (D39) whatever its
tier, so a routine weekly note from a host program reached the morning message
even when the operator reads it on an edition page. The producer knows which
of its notes are routine and which are faults, so the note says so: an optional
`tier` field, `"act"` (default) or `"fyi"`, written by
`notify --tier fyi`. Only the exact string `fyi` lowers a note; a missing,
misspelt or non-string value is `act`, so a typo shows a note and never hides
one. An unreadable entry is always `act`. It rides on `Item.tier` (default
`act`, so every other source is untouched), is stored in `items.tier`
(migrated, old rows `act`), and a `verbatim:title` task turns it into the
judgment's tier instead of a hard-coded `act`.

Effect: in a `show: act` bundle an inbox item is withheld exactly when its
producer declared it `fyi`, whatever a model said; otherwise D51 is unchanged
(always shown). In `show: all` and standalone tasks nothing is withheld, and an
fyi note sorts into the FYI part of the message rather than the needs-you part.
A producer cannot raise its own urgency (R25); lowering a note is the only
thing it can say about itself.

**Delivery state.** A withheld note takes D51's path: a `reported` row, with
reason `withheld_declared` (D51's model-judged rows stay `withheld`), written only after the send of the shown part is
confirmed (or at once when nothing is sent), never on a failed send or a dry
run (R14, R46), and only for the ids the renderer withheld. So it is not lost
silently and not re-offered: the dedup key (source, key, title) is settled for
that task. The note is not consumed: the engine never deletes a producer's file
(D46) and the `reported` table is per task, so an edition card that reads the
inbox directory still sees it for as long as the file lives. Resolving the
file forgets the note and its row (D37), so a recurrence is a new note, shown or
withheld by its tier at that time.

The tier is the current state of the condition like the rest of the file, so
a re-ingest updates `items.tier` (the one field that may change after first
sight, against R13). Every ingest of an `act` item first deletes that item's
`withheld_declared` rows, whether or not an items row exists: the R13 sweep
removes items but keeps `reported` tombstones, so keying the delete on a tier
change would hide an escalated fault whose row had been swept. Without it D51's
"never resurfaces" would bury a fault that got worse under the same headline.
The delete runs before the insert and the tier update, so a crash between them
leaves at worst a stale `items.tier` that the next ingest corrects, never a
tombstone over an `act` note. `act` to `fyi` after a delivery changes nothing
(it was already shown). Rows with any other reason are never touched, so a
model's fyi judgment stays settled.

Not covered: a `shell-items` finding cannot declare a tier (a check that wants
to be withheld routes through a model task or an inbox note). A producer that
is compromised can mark a fault `fyi`; it could equally not write the file, and
the edition still shows it.

**Revisit if:** a command source needs the same field, or an operator wants
fyi notes held and sent as a weekly roll-up rather than only settled.
*2026-12-13*

### D58. Command-source findings can carry a publish date
A `shell-items` finding (D44) had `published_at` NULL, so a model writer could
not say "Tuesday" or judge how fresh something was, which an rss item with a
date could. A line may now carry an optional `published`: an ISO 8601 date
(`2026-12-10`) or date-time to the minute or second (`T` or space; optional
fraction; `Z` or a `+hh:mm` offset; none means UTC), parsed strictly with a
regex before `fromisoformat` so compact, week and ordinal forms are refused.
It is stored as epoch seconds in the existing `published_at`, so it reaches
everything that already reads that field with no new plumbing: the curation
prompt's `published:` line, the edition model writer's item rendering
(`YYYY-MM-DD`), `max_age_days` prefiltering and candidate ordering.

A malformed value is dropped, not an error: the field is optional, and a wrong
date must not turn a real finding into a broken check (R36 is for the check
failing, not for a bad hint). Also dropped: a non-string, a year before 2000,
and a time more than a day after the fetch (a clock or format mistake, and a
future date would otherwise outrank everything in candidate ordering). The
date is when the thing happened, so it is first-sight like every other field
(R13): the item identity is still the `id`.

**A state's date is an onset, not a recency.** Findings are states (D37), so a
standing fault's `published` is when it began, and the two rules that read
`published_at` as "how new" would punish exactly the long-running ones: a
`prefilter.max_age_days` would drop a fault that is still true, and
candidate ordering (and so the first-run cap, FIRST_RUN_CAP, which writes off
the tail as watermark) would rank it last. Sources with
`FINDINGS_ARE_CURRENT` are therefore exempt from the age filter and are ordered
by `fetched_at`; the date still reaches the curation prompt and the edition
writer, which is what it is for. Feeds are unchanged.

Not covered: the `shell` source (one item from plain text, no fields) has no
place for it.

**Revisit if:** writers need the weekday or an age spelled out (today they get
the date and the model reads it), or `shell` grows a structured form.
*2026-12-13*

### D62. Edition on a phone: attention is a border, red is a stated alarm, charts get an axis
The owner read the live page on an Android phone in Chrome (CSS viewport about
412 wide, sometimes 360) and found six defects. Each fix is the smallest change
that removes it; none touches the card contract except `tone` and `usual`, both
optional.

- **Attention is a border (supersedes D52's fill).** A tile in `good`, `warn` or
  `bad` was filled amber, green or red, so on a normal day half the home page was
  one yellow wall and the channel accents vanished. Now it is a white body, the
  channel accent strip and a 3px black border, plus the existing marker (`!`,
  `x`). The `--tone-*` fill variables are gone. The dashed unavailable and failed
  styles (D56) stay distinct from it. At 9 to 12 tiles an attention tile trims 1px
  of padding top and bottom so 11 tiles with three attention tiles still fit
  412 x 714 (D56's test). The marker is a stamp (a white chip with black ink,
  `!` or `x`) so it survives a reader that flattens the accent strip behind it.
  Ten tiles keep their attention detail line (there is room; a test checks the fit
  at 412 x 714 and 360 x 740); it is dropped from 11.
- **Masthead is two rows.** The date is row one, the freshness line row two,
  16px (was 18px, D56), left-aligned, in a grid so they cannot share a line. The
  no-overlap property is structural, checked at 360px.
- **End-page ask.** Labels in the grid are one line (`nowrap`, ellipsis, 16px
  bold, no `overflow-wrap: anywhere`), in 56px targets; the grid itself is D56's
  2 columns. A card's own closed ask shows "No longer open" on its own line under
  the question. A closed end-page ask is replaced by one line, "Answers closed for
  this edition.", then Home: dead dashed buttons read as broken, and dimming by
  `opacity` would turn black text grey. After an answer the grid stays, the chosen
  button filled and the rest dashed.
- **Red is only for a true alarm.** `dir` (up, down, flat) now draws the arrow and
  nothing else. A new `tone` (`good`, `bad`, `neutral`; absent means `neutral`,
  drawn black) colours deltas, change chips, quotes sparklines and the spark
  block. `good` is green, `bad` is red. A falling resting heart rate is `down` and
  `good`; the producer says so, the renderer still never infers meaning (D53). A
  card that sets only `dir` renders black. A bar's existing `tone` (good, warn, bad,
  info) also accepts `neutral` (a black bar); an untoned bar keeps the channel
  accent, as before. Like the rest of D53, models cannot emit charts.
- **Charts.** `spark`: left axis with the low and high of the scale labelled at
  its two ends (the "Low / High" row is gone), a 2px baseline, the last point
  labelled to the right of its dot, an optional `usual` number drawn as a dashed
  line labelled "usual <value>" and included in the scale, optional `x_start` and
  `x_end` labels under the ends, and a height that does not follow the width (a viewBox that scaled
  with it made a fitness screen overflow 412 x 714): at least 96px, growing to fill
  spare screen height up to 240px. The "usual" label is pinned at the right end of
  its line, on the side the series is farther from there. The chart is SVGs
  in a grid: text strips left and right, a plot between them that stretches
  with non-scaling strokes, and an overlay and an x-label row with no viewBox, so
  text is never stretched and stays 16px; its vertical positions are percentages. Bars are 30px a row at every
  width for the same reason. On phones under 380px a quotes row puts name and
  value beside a smaller sparkline and the change chips under both, so names are
  shown whole. `bars`: the zero line
  is always drawn and named by a closing row, the unit sits in the title ("Change
  (%)"), every bar is the same height, and the value is a text cell in a third
  column instead of SVG text at the bar end, so a value cannot collide with a bar.
  Strokes are 2px or more and black, tone colour or the accent; labels carry a
  white halo (bar strokes do not scale below 2px: `vector-effect: non-scaling-stroke`).
  Direction rests on position, arrows, stripes and text. Tone colour on chips and
  sparklines is reinforcement only: dark green and dark red can both read as black
  on a low-contrast reader, so a card states good or bad in its words ("lower is
  better", "vs usual"), never in the colour alone.
- **Tab titles.** `$doc_title` is "Screen - Channel - Edition" with a segment
  dropped when it repeats the one before it (case-insensitive), so a screen named
  like its channel no longer reads "Desk - Desk - Morning edition". `$screen`,
  `$channel` and `$title` remain for custom themes.

New theme placeholder: `$doc_title` (additive; a custom theme that ignores it
renders as before). Quotes sparklines no longer inherit colour from their own
trend; an instance that relied on that sets `tone` on the row.
**Revisit if:** a day genuinely needs more than three attention tiles on one page,
the 16px freshness line is hard to read on the device, or bars with long labels
want the label column wider than 92px.
*2026-12-12*

### D63. A card may sit out a day
Some channels are event-only: they matter on the day something happens and say the
same thing on most others. A daily tile reading "Nothing today" spends a slot and a
glance on every quiet day, so such a channel has to earn its place by appearing only
when it has something.

A card may therefore be `{"channel": "<id>", "generated_at": "<ISO 8601>",
"sit_out": "<reason>"}`. The reason is plain text on one line, 1 to 160 characters
(`TILE_LINE_MAX`), and validated like any untrusted string (R31). `tile` and
`screens` are not allowed beside it: the card stays strict and closed, and mixing
the two rejects it. The same channel id and `generated_at` checks apply. The
validator returns a `SitOut` instead of a `Card`.

**Sitting out is not failing (R36).** R36 says a broken channel must never look
quiet, so a failed writer or an invalid card stays `stale` or `unavailable` and is
shown as such. A sit-out is the opposite signal, explicit and validated: the writer
ran, produced a well-formed card and said there is nothing. Silence, an empty
output or a malformed card cannot become a sit-out.

**A sit-out must be fresh.** A writer stuck replaying an old sit-out card would
otherwise hide a channel indefinitely, a quiet day it never earned. `build.build`
accepts a sit-out only when its `generated_at` is from this build: at most 26 hours
before the build's `now` and at most 10 minutes after it (a naive stamp is UTC).
Otherwise it raises "sit_out generated_at is not from this build" and the channel
takes the stale or unavailable path like any other failure. The page re-checks the
other half: a manifest entry that says `sat_out` needs a stored card that is a
sit-out with the same reason, or the channel shows as unavailable.

What the build does. The manifest entry gets status `sat_out` and a `reason`; the
build summary gains a `sat_out` list and `sat_out_reasons` (id to reason), so the
operator log shows who sat out and why. The card is stored as `<id>.json` like any
other, so a re-render reads the same decision. A sit-out is a decision for its day,
not content: the last-good lookup skips it, so a later failure falls back to the
last real card, never to a sit-out, and a channel with no real card before it is
`unavailable`. A channel that sat out is not a failure for `edition build`, whose
exit code counts only `stale` and `unavailable` (a D56 `placeholder` on a channel
that sat out is dropped; the sit-out wins).

What the page does. The channel is left off the edition entirely: no home tile, no
pages, no prev/next link into it, no end-page chip (the D56 ask has no slot for it
and mints no token for it). It is not counted in the freshness line: D56's "N of M
cards OK" uses only channels that are on the edition, and a sit-out is never "not
OK". If the lead channel (D53) sits out the home page simply has no lead tile; if
every channel sits out it renders with no tiles and no count. A manifest that says
`ok` over a stored card that says `sit_out` is a mismatch and shows the channel as
unavailable (R36).

Not covered: the `model` writer cannot sit out (it returns only `tile` and
`screens`; a model must not decide to remove a channel, R31). A deterministic
`shell` or `file` writer prints the card.

**Revisit if:** a model-written channel needs to decline a day, or the reader wants
a quiet channel's absence mentioned somewhere (D7 and R26 say no heartbeat, so this
decision adds none).
*2026-12-12*

### D64. Edition home is a front page: a lead block and an index
The tile grid (D52, D53, D56, D62) gave every channel a block of the same weight.
At nine to eleven channels that meant compaction rules that shrank type and dropped
detail lines, and the day's one headline sat among its equals. The owner picked a
newspaper front page from five mock-ups: one story up top, everything else as a
list.

- **Lead block.** The channel with `lead: true` (D53) whose card exists renders as
  one bordered block in its accent colour: a small uppercase tag "Channel" (plus
  " · N min" from 3 minutes; with the attention stamp when its tile has attention), the tile fact as a 26px
  bold headline (up to three lines), the tile detail as one 17px line. The whole block is one
  link to the channel's first page. A lead needs a tile detail (the block is a
  headline plus a dek): a `lead: true` channel whose tile has none is an ordinary row
  in its edition position, and no other channel is promoted in its place. If several
  channels are flagged, the first one with a card and a detail takes the block and
  the rest are ordinary rows. A dek that only states the read time ("16 min read")
  is dropped from the block, since the tag carries the minutes.
- **Index.** Every other channel on the edition, in edition order, is one row: an
  8px accent bar, the channel name (16px uppercase, attention stamp when it has
  attention) over the tile fact (17px semibold, up to two lines; a fact that
  begins with the channel's own name, case-insensitive and followed by a space or a
  colon, loses it and is capitalised: "Desk not prepared" under DESK reads "Not
  prepared"; never stripped to nothing), and "N m" right-aligned only from 3 minutes; under that the cell is absent and the fact takes the full width (a column of "1 m" carries nothing). A row is 56px or more, one anchor, with a 1px
  black rule between rows, closed by one under the last. The tile detail is not shown
  on a row.
- **No lead.** A lead that sat out (D63) is absent like any sat-out channel, and one
  that is unavailable or has no detail is an ordinary row; either way there is no block
  and no other channel is promoted. The index lists everything, an unavailable lead as
  its dashed "Unavailable" row. With no
  `lead: true` channel the page is the index alone. A stale lead keeps its block and
  carries the "Not updated since" line; a stale row carries the same note (D56).
- **Attention is a stamp and nothing else.** The 3px black border of D62 is gone
  from home: `warn` shows "!", `bad` "×" and
  `good` "+", a white chip with black ink before the name, so it survives a
  greyscale display. `info` and no tone show nothing. No colour fills, as before.
- **Read minutes** are computed by the renderer, not written by a model: the words
  of every text field on the channel's screens (types, urls, tones and numbers
  excluded) over 230, rounded up, at least 1. A channel that declares a time in its
  tile detail ("16 min read", the long-reads convention) uses that number instead.
  Same card, same minutes on every render.
- **Fit.** One layout at all widths. Nothing is under 16px, no label wraps letter by
  letter (names, minutes and the tag are single lines; a long name is cut with an
  ellipsis), nothing is wider than the screen. A fact may take two lines (17px), so
  a lead and eight rows of one-line facts fit 412 x 714 without scrolling; rows are
  never shrunk below 56px, so longer facts or ten or eleven channels scroll. The tests measure 360, 412 and 480 px in headless Chrome.

Supersedes the tile grid wherever D52, D53, D56 and D62 describe it: `tile`,
`tile-title`, `tile-fact`, `tile-detail`, `tile-note`, `tile-lead`,
`tile-unavailable` and the count-aware `tiles-n-9` to `-12` compaction are gone
from the default theme; the 3px attention border is gone. Kept: the
`<main class="tiles tiles-n-<count>">` wrapper, the `tile-<accent>` class (now on
the lead and each row), `tone-good|warn|bad`, `$tiles` and every placeholder. A custom
theme that styled the old tile classes must restyle `lead`, `row` and their parts
(theme README); its `home.html` needs no change.

**Why not a bigger grid or a reading list:** the grid spreads attention evenly over
things that are not equal; a numbered list adds a ranking the engine cannot justify.
A lead plus an index is the one layout where the card author's own `lead` flag does
real work.

**Revisit if:** the right-edge minutes on long rows sit under the device's overlay
button (the README warns against anything at the far right of the upper third; check
on the device), the 3-minute threshold hides too much, a day needs more
than one lead, or read minutes from word counts disagree with how long a channel
actually takes (a table-heavy channel reads faster than its words).
*2026-12-13*

### D65. Front page index goes single-line past eight rows
D64 kept rows at 56px with up to two lines of fact, which fits a lead and eight rows
at 412 x 714. Measured: nine rows overflow by 19px, and an instance with eleven
rows by about 130px, so it scrolled on the paper display it was built for.

- **Threshold.** `site.COMPACT_INDEX_ABOVE = 8`, the most rows the roomy layout holds.
  The renderer adds `index--compact` to `<div class="index">` when the index has
  more rows than that. Count-based and deterministic, no script; a few channels
  keep the D64 layout unchanged.
- **Compact row.** One line: the name label, then the fact on the same line, cut
  with an ellipsis (no wrap, no two-line clamp), 38px rows with the same accent bar,
  attention stamp, minutes cell and single anchor. A stale row keeps its
  "Not updated since" note and an unavailable row its note, each on a second line
  (rare, so the budget absorbs them). Lead block, masthead and markup are unchanged;
  only the class is new.
- **Fit.** A lead and twelve rows measure 687px of content at 412 wide (budget 714),
  with the lead at two lines of headline. Nine rows measure 573px.

Supersedes the D64 Fit sentence that rows are never shrunk below 56px and that ten
or eleven channels scroll: that holds up to eight rows only. The 56px target is
deliberately given up in compact mode; the whole row stays one tap target, but a
mis-tap is likelier on a paper display than at 56px.

**Why not shrink everything by count (as `tiles-n-9` to `-12` did):** that cut type
below 16px. One line per row keeps the type size and drops only the second line.

**Revisit if:** a lead can run to three headline lines plus a stale note and the
twelve-row case then overflows (the budget has about 25px spare), a day needs more
than twelve rows, or the 38px rows prove too small to hit on the device.
*2026-12-13*
- **A good tone gets no stamp.** The boxed `+` on a good-tone row or lead read as an
  expand button in the design gate; the stamp exists for attention (`!`, `x`), and the
  row's own fact already says the state. Good-tone rows and leads render plain.

### D66. Richer charts: tints, a midpoint, annotations and mini trends
The owner judged the edition too spare: every chart was a bare stroke and the front
page was text only. "Slightly richer", on a 412 x 714 reflective colour panel
where colour comes out washed and a light tint nearly vanishes.

- **Area fill, always.** The `spark` block and a quotes sparkline draw a `spark-area`
  polygon from the line down to the baseline, `fill-opacity: .22` in the channel accent
  whatever the line's tone (a neutral chart would otherwise tint grey and lose the
  channel's identity; the line keeps its tone colour). That is stronger than a screen
  would want, because a reflective panel washes it; in greyscale it still reads as a pale band under
  a black line, very pale for a light accent such as orange or teal.
- **Midpoint gridline.** A `spark` with a range draws one 1px `#9a9a9a` hairline at the
  midpoint of the scale (crisp, non-scaling, under everything) and a third left-strip
  label with a tick. The midpoint is rounded to the precision of the end labels (17.5
  between 14 and 21 shows as 18, 17.05 between 14 and 20.1 as 17.1, half up) and the
  line is drawn at the rounded value, so the label sits on its line. No line, tick or
  label when it rounds onto the low or high, on a flat series, or when the chart has a
  `usual` line (two reference levels read as two references; design gate).
- **Optional annotations on `spark`** (D62's rule holds: text is never in the stretched
  plot, strokes are non-scaling, positions are percentages, labels go through `_e`).
  `x_ticks`: 1 to 4 `{"at": index, "label"}`, short marks on the axis and labels in the
  x row; a label too near the start or end label, or the tick before it, is left out
  (18% of the width, and never over the estimated text extent), the mark stays.
  A tick label at either end of the series is kept inside the plot.
  `band`: `{"from", "to", "label"?}`, a `.14` accent tint over the full plot height with
  dashed ink edges, plus a 6px 45-degree grey hatch in its own non-stretched svg under
  the plot (the tint alone vanishes in greyscale for a light accent; a pattern inside
  the stretched plot would skew), and the label. `mark`: `{"at" (fractional ok),
  "label"}`, a solid 2px ink rule with its label beside it, on the side with room.
  Band and mark labels go at the top of the plot, or just above the axis when the line
  reaches the top 45% of the plot anywhere under the label (a label on the line is
  unreadable). A band label yields to a mark label on the same side that is within 25%
  of the width or whose extent it would overlap.
  Labels are at most 14 characters. Not accepted from a model (D53), like the rest of
  `spark`.
- **Quotes sparklines get the tint only.** A dotted start-value line was tried and
  dropped at the design gate: five stacked rows of hairlines read as noise. The end
  dot stays.
- **Mini trends on the front page.** A tile may carry `trend` (2 to 60 numbers). The
  index row gets a 72 x 26 sparkline in the row accent (dot in ink) before the minutes
  cell; compact rows 62 x 22 (50 x 18 under 380px), a fixed cell that never makes the
  row taller; the lead gets a 96 x 34 one at the right of its dek line. The svg is
  `aria-hidden`: it decorates a fact the row already states. An unavailable row has
  none. A model reply that carries `trend` is rejected (D53). The fact is the content
  and the spark is extra, so a row draws its spark only when its text is estimated to
  fit beside it at 412px: name (letter-spaced uppercase, plus the attention stamp) and
  fact on one line in compact rows; in roomy rows the name on its line and a fact that
  takes no more lines than it does without the spark (two at most). A row that fails
  the test is laid out exactly as before D66. In compact rows beside a spark the fact
  gives way before the name. The estimate is `site._spark_fits`: per-character widths
  in em, in classes (narrow, wide, digits, uppercase, lowercase), the widest member of
  each class measured in headless Chrome with Noto Sans (wider than Roboto), checked
  against 120 name and fact strings at 412px (never under the rendered width, 6 to 35%
  over) and pinned by a test when Chrome is installed. It errs toward dropping the
  spark; at 360px a row that passed the 412px test can still lose the tail of its fact
  to the ellipsis, as it could before.
- **Stat figures** get a 4px accent top border (ink on the other sides), so they read
  as part of the channel. Chart titles are unchanged.

**What stays:** meaning is never colour-only (the line, labels, axes and arrows carry
it; every tint is extra); text never sits in the stretched plot; strokes are 1.5px or
more except the gridline hairline.

**Cost.** The lead grows by up to about one line (the dek row is as tall as the
spark, and a narrow phone wraps the dek); twelve index rows plus a lead still fit
412 x 714 (measured 675px of 690 with every row carrying a spark and a two-line headline). D65's spare
budget is spent. The estimated label extent assumes a 360px phone, so on wider screens
a tick label is dropped slightly earlier than strictly needed.

**Revisit if:** the .22 tint is still invisible on the device (raise it, not the
contrast of the line), or a lead with a three-line headline and a stale note overflows
twelve rows.
*2026-12-13*

### D67. "In brief": what needs nothing from the reader goes on one last page
After D64 to D66 the owner said of the front page: "The homepage mixes in things that
don't need me with things I might want to look at. Anything that doesn't need me
should be consolidated into a last page that gives me a brief summary per item."

- **A tile flag.** `tile.fyi`, a JSON `true` or `false` and nothing else (`0`, `1`,
  `"true"` and `null` reject the card), `Tile.fyi: bool = False`, stored only when
  true so earlier cards round-trip unchanged. It says: nothing in this card needs
  the reader today.
- **Front page.** The lead and the index list only entries that are not `fyi`. A
  stale, unavailable or placeholder entry is always listed, whatever its card
  says, and the lead is chosen only among listed entries (so a `fyi` card with
  `lead: true` is never the lead; the next flagged listed channel is). With at least
  one `fyi` channel the index ends with one row, "In brief" (`brief.html`), whose fact
  is the `fyi` titles joined with ", ", cut by the same CSS as any fact. It is a row
  for `COMPACT_INDEX_ABOVE` (D65). Neutral grey accent, no stamp, no minutes. With
  every entry `fyi` there is no lead and the index is that row alone.
- **`brief.html`.** Built from the theme's `screen.html` (no new theme file): a header
  band "In brief", grey accent, "N items" in place of the page count; one block per
  `fyi` channel in edition order, each a link to the channel's first screen: an accent
  bar, the channel title, the tile fact on one line (bold, ellipsis), the tile detail
  under it (regular, two lines at most) when there is one. A fact that starts with the
  channel name loses it, as on a row (D64). Nav: Back to the last listed channel's last
  screen (the index when none is listed), Home, Next to `end.html`.
- **Chain.** Listed channels, then In brief (when any), then the end. A `fyi` channel's
  screens are reached from In brief: Back on its first screen and "In brief" as Next
  after its last go to `brief.html`; between its own screens Back and Next are as before.
  Home is always the index.
- **Fit.** Measured in headless Chrome at 412 x 714: nine items with a one-line detail
  and ten with none fit without scrolling. Items have 3px above and 6px below the text,
  so a rule never touches a descender (design gate: 1px read as cramped), with line
  heights 1.1 to 1.15. The h1 is kept for readers and
  hidden: the band names the page and a visible title costs 47px, about one item.

**Why faults are always listed:** a failed or out-of-date writer is not "nothing for you";
it is the one thing the reader must know (R36). Moving it to a last page of
summaries would make a broken channel look like a quiet one.

**Why a model cannot set `fyi`:** it decides what the reader may skip. A model reading
untrusted items (R29, R30) could be talked into filing a real warning under "nothing
here", which is a way to hide a finding. A reply that carries it is rejected, like
`trend` (D66) and the chart blocks (D53); the instance sets it from its own,
deterministic rule after the model has written.

**Revisit if:** the rows read as too tight on the device, a day regularly has more
than nine `fyi` channels, or the instance needs a per-day rule for setting `fyi` (that
rule belongs to the instance, not the engine).

**Also, a D66 refinement shipped with this:** when a spark's last point is the low or high
of the scale, the left axis keeps that end's tick but not its number; the end point's own
label says it at the same height. Why: the design gate read "75" twice on one baseline.
*2026-12-13*

### D68. One tap records: an open answer is a one-button form
D48 made an answer a link to a confirm page, and only the POST from that page recorded
(a GET must never change state: browsers and proxies prefetch). On a slow-refresh reader
that is two page loads per answer, and the instance that used it had recorded no answer
at all. The cost of the second page was the reason.

- **Markup.** A live answer renders as
  `<form method="post" action="<answers_url>/<token>/<answer id>" class="ask-form"><button class="ask-answer..." type="submit">Label</button></form>`
  inside the same `<li>`. The classes on the button are the ones the link had, so a
  theme's `.ask-answer` rules still apply; a native button is focusable and announced as
  a button with no extra attributes. The form has no fields and no script. A closed or
  answered answer is still a `<span>` (D48, D56, D62).
- **The GET confirm page stays.** A link that reaches the service any other way (a pasted
  URL, an older cached edition page) still shows the confirm page, and only its POST
  records. Nothing about tokens, the one-answer-per-token rule, the at-most-once handler
  or the response pages changes.
- **Same-origin, unchanged and now exercised.** A browser's form POST from the edition's
  own page carries `Sec-Fetch-Site: same-origin`, and an `Origin` that is the host, the
  forwarded host behind a proxy, or `null` (the browser's value when the page says
  `no-referrer`, as the service's own pages do). `_same_origin` already accepted exactly
  those and still refuses `cross-site`, `same-site`, a foreign `Origin`, `null` without
  `Sec-Fetch-Site: same-origin`, and a POST with neither header. `Origin` carries no
  path, so the edition pages and the answer route may sit under different prefixes of
  one host. Tests send each header set a browser sends. A cross-origin page can still
  auto-submit a form at a token it knows, as it could before, but the browser then sends
  `cross-site` and the POST is refused.
- **Theme.** `.ask-form` and `button.ask-answer` reset the native button (full width,
  no appearance, inherited font, square corners). Rendered side by side in headless
  Chrome at 412 x 714, a page with button forms and the same page with the old anchors
  give identical screenshots, on a card ask and on the end-page grid.
- **No redirect after the POST.** The result page still says what was recorded and
  links back. A `Refresh: 2; url=<back_url>` was not added: no page or response in the
  repo uses a refresh or a redirect, and on a slow-refresh screen
  the extra page load it causes is the cost D68 removes. A failure or a "may have run"
  page must stay put in any case. Revisit if the reader keeps landing on the result page
  and not returning.

**Revisit if:** a browser or proxy strips `Sec-Fetch-Site` and `Origin` from form POSTs
(the service then refuses every tap with 403 and the log row says which headers it saw),
or the reader needs a confirmation step back for some asks.
*2026-12-13*

Same-origin is required: the form POST passes `_same_origin` only when the edition pages and `answers_url` share scheme, host and port (different path prefixes are fine). An absolute `answers_url` on another origin worked with the old link plus confirm page and is refused for one-tap.

### D69. Reading signal: an optional view beacon
An operator could not tell whether, or when, an edition was read, so a build that
quietly stopped being opened looked the same as one that was.

- **Beacon.** With `answers_url` set and `views` not `false`, the renderer adds
  `<img class="seen" src="<answers_url>/v/<edition date>/<page slug>" alt="" width="1" height="1" aria-hidden="true">`
  last in the body of every page it writes (`index`, `<channel id>-<n>`, `brief`, `end`).
  The renderer adds it to the finished page, so a theme needs no placeholder and an
  existing theme gets it. The default theme gives `.seen` no space and no tap target.
- **Route.** `edition answers serve` gains one anchored route,
  `<prefix>/v/<YYYY-MM-DD>/<slug>`. The date must be a real date and the slug one of
  `index`, `brief`, `end` or `<channel id>-<1 to 6>`; anything else is a 404 before the
  database is touched. Host and `allowed_logins` are checked as for an answer (421,
  403). A GET by an allowed login appends one row and answers `204 No Content` with
  `Cache-Control: no-store` and the service's usual security headers. A HEAD records
  nothing, a POST is 405. It runs no handler and reads or changes no token.
- **Store.** A `views` table (`at`, `login`, `date`, `slug`) in `answers.db`, created by
  the schema's `CREATE ... IF NOT EXISTS` like every other table, append-only by trigger
  as `answer_log` is. It holds no address, user agent, token or query.
- **Bounded growth.** An identical (login, date, slug) inside 10 seconds is not a new
  row, so a reload storm is one row. A hard cap of 600 rows an hour (one reader makes
  dozens a day) stops any other flood; both still answer 204. The slug is not checked
  against the edition's own channel list, so a name that fits the pattern but is not a
  page is recorded; the cap bounds that.
- **Read surface.** `edition views list --json [--days N]`, rows
  `{date, page, login, at}` oldest first. Operators never read the database directly
  (D48).
- **Privacy.** It records the page loads of the configured owner logins, on a private
  network, kept locally in that one file, and it is never sent anywhere. With
  `allowed_logins` unset the login is empty and the proxy is the only wall. A page
  embedded by a hostile site can make the owner's browser fetch the image and so add a
  row; a row is all it can do. `views: false` in `edition.yaml` removes the beacon from
  the pages and the route from the service, which then answers 404.

**Why an image and not script or a redirect:** the pages carry no script (D47), and the
beacon must not change what the reader sees or how long it takes. An image fetched
after the visible page is the smallest thing that can report a load.

**Revisit if:** the signal is wanted per card rather than per page, or rows should be
pruned (the trigger forbids deletes today, and the volume does not need it).
*2026-12-13*

### D70. A channel can opt out of the end-page feedback ask; the answered end page fits
Two problems on the end page (D56). An operator channel that is itself a question (a
vote) makes no sense as an answer to "Anything not worth reading today?", and every
extra channel adds a button: measured in headless Chrome at 412 x 714, thirteen channel
buttons plus "All good" overflow by 42px open and 66px answered. Separately, the
answered state, which adds a status line under the question, was 2px over at twelve
channel buttons.

- **Opt-out.** A channel file may set `end_feedback: false` (a YAML boolean, default
  true; anything else is a config error). `edition build` copies it into that channel's
  `edition.json` entry only when false, so earlier editions and channels that did not
  set it are unchanged. `answers.feedback_ask` skips an entry with `end_feedback: false`.
  The same function mints the end-page token and renders the ask, so the token's answer
  list and the page's buttons stay in step. A stored edition without the field keeps
  every channel. If every channel opts out there is no ask, as when none has a card.
- **Ids.** The channel-id grammar of D56 (`[a-z][a-z0-9_-]{0,15}`, not `all-good`)
  exists because a channel id is an answer id. An opted-out channel is never an answer,
  so config load no longer applies it to that channel.
- **Fit.** The default theme's end page tightens three spacings: top padding 24 to 18px,
  the gap under the date 14 to 10px, the gap above "All good" 16 to 12px. Targets stay
  56px and the grid gap stays 8px. Twelve channel buttons plus "All good" now measure
  678px open and 702px answered (714 available, content bottom at most 690 by the
  fit tests, which fail on the old spacing). Thirteen still overflow (742 and 766px);
  that is what the opt-out is for.

**Why not a smaller target or a one-column list:** the 56px target is the reader
rubric (D56), and one column would double the height.

**Revisit if:** more than twelve channels should be answerable, which would need a
paged or collapsed ask rather than more spacing tweaks.
*2026-12-13*

**Amended 2026-12-13 (D71):** the twelve-button budget above is measured again in D71, now that the "All good" row is gone.

### D71. Pages work without script; one first-party script enhances interaction
D68 made one tap record, but the POST still navigated to the service's result page,
so the reader left the edition and had to find the way back. A frame the form targets
(tried first) needs the service's replies to be frameable and breaks on browsers that
do not mark the request; the straightforward fix is a script. D47's no-script rule was
there for a paper-like display's browser, and that device runs script. The rule is
amended (D47 carries a dated note): the pages must work with none, and one script may
enhance them.

- **The file.** The theme ships `edition.js`, plain ES2017, no dependencies, no
  animation, no network use except the answer service. The renderer copies it into the
  site next to `theme.css`; a theme that has none gets the default theme's. Every page
  references it as `<script src="edition.js?v=<hash>" defer></script>`, the same
  relative path and content-hash scheme as the stylesheet. The renderer adds the tag to
  the finished page (as the D69 beacon is added), so a theme needs no placeholder.
- **The policy.** Every page also carries
  `<meta http-equiv="Content-Security-Policy" content="script-src 'self'; object-src 'none'; base-uri 'none'">`
  ahead of the script tag. It names those three directives only, with no `default-src`,
  so the stylesheet, the inline SVG sparklines, links, the D69 beacon image and the
  form POSTs (no `form-action`) are not restricted. Checked in headless Chromium on a
  fixture edition with the beacon on: stylesheet, script and beacon (a 204) load, no
  console error, the form posts. No page has inline script or an `on*` attribute, and
  card or model text is never put in script (all of it is escaped markup, as before);
  with the policy an injected inline script would not run either. A test checks every
  page for the tag, the policy, and the absence of inline script and handlers.
- **What it does, for a card's ask.** On `submit` of a `.ask-form` it calls
  `preventDefault` and `fetch`es the form's action with `POST`,
  `credentials: "same-origin"` and `Accept: application/json`. The reply is applied to
  that ask: the tapped button becomes the answered markup (`ask-answer-chosen`, text
  "check, no-break space, label", white on black), every other button the closed markup
  (`ask-answer-off`, dashed, plain, no check; they are spans, so they are disabled), the
  slot's recommendation is replaced by the status (the status slot, below). It is built with
  `textContent` and one `<b>`, never `innerHTML`. A second tap on the same token while a
  request is in flight is ignored.
- **One status slot above the buttons (round 3, 2026-12-13).** Every ask in the built page
  has `<p class="ask-slot" aria-live="polite">` between the question and the buttons: one
  line, a fixed 18px high (ellipsis if it ever overflowed), present in every state, so the
  page is exactly as tall before a tap, after it and after a reload (measured: 412 x 714 and
  360 x 740, the scroll height and the pager's position do not change across tap, second tap
  and reload, with two asks answered on the one screen). Before a tap it says
  `Recommended: <b>Label</b>` (the tone-good labels) or is empty. After a tap it holds only
  the status, in bold: `check, no-break space, Recorded`, `Already answered`, `Answered` (the
  restore after a reload and the build of an answered ask), `Not recorded. Try again.`
  (the buttons stay live), `May have run. Check first.` (one line; the result page keeps
  "This may have run. Check before trying again.") and `No longer open` (the last two close
  the ask with none chosen). The label is not repeated: the chosen button already has it
  with its check. This replaces the per-ask `Recommended:` span in the question and the
  `ask-note` line under the buttons of round 2, which added height on a tap. A card without
  answers enabled has no slot.
- **A check means "chosen", nothing else (revised 2026-12-13).** The default theme used to
  draw a check on the recommended answer (`tone: good`) before any tap, which read as
  already answered. Now an open ask has no check anywhere. The recommendation is a line
  in the status slot above the buttons, `Recommended: <b>Label</b>`, and the
  recommended button keeps a heavier solid border while the ask is open (warn and bad keep
  theirs; those rules apply to open buttons only). After an answer, by tap, by the restore
  or on a page rebuilt after the answer, the chosen answer reads "check, no-break space,
  label" and every other answer is closed and plain; the slot now holds the status.
  The no-break space is in the text, so a label is not split from its glyph.
- **Layout: whole buttons wrap, never a label (revised, measured, round 3).** A label such
  as "Ask again" must not split across lines, and a label that fits must not be stacked
  needlessly. Round 2 stacked every ask with a label over 12 characters, which put the
  consumer's Why chips (four labels, one over 12 characters) one to a row; that screen
  overflowed by 92px at 360. The rule is now by width, from advance widths measured in
  headless Chrome (Liberation Sans Bold, which has Arial's metrics and is no narrower than
  the device face): a table of widths per character (`site._BOLD_WIDTHS`, ASCII 32 to 126, 650
  per 1000 em for any other character), plus 1.116 em for the check and the no-break space
  (the chosen answer is the widest state), times a 6% margin. Usable width at 360 is 316px
  (22px side padding). The answers sit in one row, no wrap, when every label fits its
  equal column (316 less 6px gaps, divided by the count, less 12px of button border and
  padding; 18px type, 16px in four). Otherwise they go two to a row (`ask-rows`: columns of
  155px, less 8px of chrome, so **147px of label**, 16px type; an odd last one spans both)
  when every label fits that. Only a label that does not fit 147px stacks (`ask-stack`).
  147px is about 7.55 em of bold text after the check, roughly 13 to 15 average letters.
  Examples: "Ask for a third" and "Ask me again" are two to a row; "Approve quote A" (146.8px
  before the margin, so on the edge), "Hold both quotes", "Maybe next week" and "Northwind
  Supply" stack; "Quote A, Quote B, Neither, Ask again" and "Yes, Later, Not sure, Ask me
  again" are two by two. A test renders a corpus of 21 labels and groups, open and answered, in
  real Chrome at 316px of content and asserts that no label wraps or overflows its button,
  and that the rule places each example as above. The estimate decides a layout only and never
  sizes anything.
- **Fallback.** With no `fetch`, a network error, or a reply that is not the service's
  JSON (a refusal page, a proxy error), a card's ask calls `form.submit()`: today's D68
  navigation, so nothing is lost silently. With scripting off the form works exactly
  as in D68 and lands on the result page. A no-script run is in the e2e.
- **Service.** A POST that passes `_same_origin` and has `Accept: application/json`
  gets `{"result", "answer", "label"}` (`Content-Type: application/json; charset=utf-8`,
  the usual security headers including `X-Frame-Options: DENY` and
  `frame-ancestors 'none'`). `result` is `recorded` (200), `already` (410; `answer` and
  `label` are the first answer), `failed` (500, the handler exited non-zero, the token
  is released), `may_have_run` (500, or 410 for a token left `started`), `closed`
  (410, expired or retired) and, for an end-page ask only, `cleared` (200). Status codes,
  the handler rules, token rules, `_same_origin`, the log rows and the HTML pages are
  unchanged; a refusal before or at the origin check, an answer that is not offered and a
  bad Content-Length stay HTML (the script then falls back). A `fetch` POST from the page
  sends `Sec-Fetch-Site: same-origin`, `Sec-Fetch-Mode: cors`, `Sec-Fetch-Dest: empty` and an
  `Origin` (the host, the forwarded host, or `null`); `_same_origin` looks at
  `Sec-Fetch-Site` and `Origin` only, and a test sends that set. The per-request
  state that picks the JSON reply and the end-page back link is reset at the start of
  each request. Nothing is framed: the iframe approach is gone. The no-script result
  page body now has 22px side padding, like the edition pages (it had 14px). Round 3: the
  result text is 18px, and a card's no-script result reads `Recorded: <label>` under the
  question (it said "You chose:"; the GET confirm page keeps "You chose").
- **Coming back to a page.** Nothing re-renders the site on a tap; the static pages
  change only at the next `edition build` or `edition render`. So the script asks, on
  load, which of the page's tokens are already answered, with GETs of
  `<prefix>/s/<token>[/<token>...]`: up to 16 tokens each, no query, and the script sends
  the tokens in batches of 16 so every ask on a page restores (a page with 20 asks or 20
  channels is tested, in headless Chrome against the real service). The route is read-only,
  writes and logs nothing, applies the same host and login checks as an answer (421, 403)
  and answers only about the tokens named: for each spent one the answer id, its label and
  whether it is `started` (may have run) or done; unknown and open tokens are left out. A
  holder of a token could learn the same by tapping it. The script marks those asks as the
  server would render them and, for a card ask on its own, writes `Answered: <b>label</b>`.
  A token the reader has already tapped on this page is not overwritten by a late reply. A
  failed request leaves the page as built.
- **End page: one toggle button per channel, no "All good".** The end-page feedback (D56,
  D70) is multi-select. "Not useful today? Tap each one." is the one heading, with
  "Tap again to undo." (18px) under it; each channel is a 2-column button and its own ask with its
  own token. Tapping flags that channel as not worth it, and a button that is flagged reads
  "cross, no-break space, label" white on black. With the script the button changes in place
  and the rest stay live; the page shows no status line, so nothing below the grid moves
  when you tap (checked: the Home link's top is the same before and after taps and undo).
  Without the script each tap is the D68 POST to the result page. A viewed end page (D69
  beacon) with no flags means nothing was flagged; there is no "All good" answer. A flagged
  button is still a form with `aria-pressed="true"` (an unflagged one `"false"`); the
  label is cut to 16 characters and, in the 2-column grid, by the existing ellipsis rule if
  the glyph pushes it past the button.
  - **Store key.** `(edition date, "_end", ask id "not-worth-it:<channel id>")`, one
    token each: the answer id is the channel id and the label the channel title cut to 16
    characters. The ask id grammar `[a-z0-9][a-z0-9._:-]{0,63}` admits the colon; the longest
    is 29 characters. The question stored with each token is "Not useful today?".
  - **Toggle semantics.** These asks are the one exception to "a token takes one answer,
    ever" (R62). A POST on a flagged channel (a settled `done` or `recorded` token) clears
    it: the token's `token_state` row is deleted in one transaction with a `cleared` row
    appended to the append-only log, the service answers `cleared` (200), the token is open
    again, and **no handler runs** (the handler contract has no "unflag"; a handler that acts
    on a flag must read the effective state, below). A later tap flags it again and runs the
    handler again, once. A flag whose handler may have run (`started`) cannot be cleared,
    and neither can one whose token has expired or retired (410, closed). Every other ask
    stays one-use. The no-script result page says `Marked not useful: <label>` or
    `Unmarked: <label>` with a button "Back to end of edition" to `end.html` beside wherever
    `back_url` points. Round 3: a plain (non-JSON) POST on an already-flagged toggle (a
    resubmit, a back-button repeat) no longer clears at once; it shows the confirm page
    ("Unmark: <label>", a Confirm button posting to `<token>/<answer>/unmark`, and a Cancel
    link to `end.html` for end-page asks), and only the `/unmark` POST clears (idempotent: with
    nothing to clear it says `Unmarked` and marks nothing; on a card's ask or an answer that is
    not offered it is a 404). The script's JSON POST keeps the one-tap toggle. A GET of a
    flagged token shows the same confirm page and changes nothing. Two clears racing on one
    flag: the loser finds nothing left to clear and answers `cleared` from the state; it never
    falls through to reserve the token, so it cannot flag again or run the handler (a test
    holds both clears at a barrier and asserts the handler ran 0 times more). A page built after a flag shows the flagged button as a form (a
    toggle), or without a form once its token has expired.
  - **Handler call, unchanged when marked.** `<handler> edition:_end <channel id> not-worth-it`:
    the answer id is still the second argument, and for `_end` the third is the ask id up to
    the colon (`answers.handler_item`).
  - **`answers list --json`: the effective state.** Rows are
    `{"date", "channel": "_end", "ask_id": "not-worth-it:<channel id>", "answer": "<channel id>",
    "outcome": "recorded"|"done", "at"}`, one per channel flagged now. A flag that was
    cleared is left out; a later re-tap lists as a new row after it. `--include-cleared`
    (`answers.listing(include_cleared=True)`) returns the log as written, the flags and
    the `cleared` rows between them. Consumers: for `channel == "_end"`
    and `ask_id` starting with `not-worth-it`, the channel is `answer`; skip `answer ==
    "all-good"`. Rows from before D71 (`ask_id: "not-worth-it"`, `answer` a channel id or
    `all-good`, one per edition) are unchanged and still listed, and the two shapes read the
    same way. A consumer that read the list earlier and acted on a flag has not been told
    of the clear; it must read the list again, or the history with `--include-cleared`.
    `all-good` stays barred as a channel id.
  - **Fit.** Headless Chromium, 412 x 714 and 360 x 740, twelve realistic channel names
    (Weather, Markets, Long reads, Desk, Vendors, Local news, Sport, Science, Recipes,
    Night, Pick, Calendar), the heading and the hint: the Home link's bottom is at 598px at
    both sizes (the limit is 690), before taps, after three taps and after an undo, and the
    document is no taller than the viewport. The heading is one line (25px). Measured limits
    in the earlier, line-less layout: 14 buttons fit and 15 or more overflow; the build's
    warning stays at the D70 count of 12 (`build` and `render` print a `WARN` line on stderr
    naming the count and `end_feedback: false`, and carry on).
- **Not built.** An undo for a card's ask, any visual change to a button other than the
  answered, closed and marked markup, a way to re-render the site on answer, and a handler
  call on a clear.

**Revisit if:** a handler needs to be told about a clear (add an argv shape), the warning
count should follow the measured 14, a browser blocks the meta policy (the page then simply
works without the script), the layout estimate is wrong on the real device font (measure
and tune `FIT_MARGIN` or the width table in `site.py`), or the owner wants the page to
re-render on answer, or toggles need a rate limit.

**Follow-ups (not built).** No rate limit on toggles: a token holder can flag and clear
in a loop, each flag running the handler once (reviewer finding, accepted as it is: the
service is on the private network behind the identity check, and the log is append-only).
*2026-12-13*

**Amended 2026-12-13 (D73).** "No network use except the answer service" no longer holds: `edition.js` now also fetches the site's own same-origin `stamp.json` (with `cache: "no-store"`) and prefetches the next and previous pages from the pager's links. It sends one more kind of request to the answer service (the reading-time beacon). The policy, the no-inline-script rule and "card text never reaches script" are unchanged; see D73.

### D72. `edition answers mint-external`: one-tap tokens for asks that are in no card
An operator tool outside the edition build (for example a "rate" deck page the
operator publishes beside the edition) needs the same one-tap answers: same service,
login check, host check, same-origin rule, one answer per token, handler. Its asks are
not in any card, so `build` never mints them. The alternatives were a second answer
service (a second store, a second thing to proxy and secure) or a fake channel and card
per page (a build step for something that is not an edition page). Both cost more than
one command on the existing store.

- **Config.** `edition.yaml` takes an optional `external_asks:` list of channel-like ids
  (the channel id grammar, 64 characters at most, no repeats). Each must differ from every
  id in `channels`, from `_end` and from `all-good`; a collision is a config error when
  the file loads. Default none, and then the command refuses. Only a listed id can be
  minted: a tool that can run the command cannot make an ask under an edition's own
  channel or under the end page's.
- **Command.** `edition answers mint-external --date YYYY-MM-DD --channel ID --file PATH`
  reads a JSON list `[{"ask_id", "question", "answers": [{"id", "label"}]}]`. Each entry
  goes through the card ask validator (`card.external_ask` renames the keys and calls the
  same `_ask`): ask id `[a-z0-9][a-z0-9._:-]{0,63}`, question at most 300 characters with
  no control characters, 1 to 4 answers with distinct ids in the action id grammar, labels
  at most 16 characters (an optional `tone` is accepted, as on a card). At most 128 asks and 256 KiB
  of file. An ask id may appear once in the file. Any problem exits 2 with a message on
  stderr, and nothing is minted: validation runs before the database is opened, and the
  mint is one transaction. It also refuses (exit 2) when `answers_url` is unset, as
  `build` mints nothing then.
- **Per ask.** The rules are `mint_for_build`'s, now one shared function: an ask that has
  a spent token mints nothing; an identical live token (same question, answers) is reused; a
  changed ask retires the old token and mints a new one. Same TTL as build tokens
  (`answer_ttl_hours`). Keyed `(date, channel, ask id)` like any ask.
- **Output.** stdout is one JSON object `{"<ask id>": "<token>" | null}` with every ask in
  the file, in file order; `null` means that ask was already answered, so the caller can
  show it as answered. Exit 0.
- **Unchanged.** The service reads everything from the token's row, so the POST, the JSON
  reply, the status route `/s/<token>` and the log work as they do for a card's ask. The
  handler is run as `<handler> edition:<channel> <answer id> <ask id>` (`handler_item`
  is the ask id for any channel but `_end`), and `answers list --json` rows carry
  `channel` = the external id. `_end` behaviour is unchanged. A build never touches
  external tokens (it prunes only rows older than 30 days that were never answered, as
  before).
- **Not built.** No page rendering (the caller builds its own page and links the token
  URLs, `<answers_url>/<token>/<answer id>`), no way to list or revoke external tokens
  other than re-minting a changed ask, no per-channel handler.

**Revisit if:** a tool needs to retire an ask without replacing it, needs a token with a
different TTL, or the 128 ask or 256 KiB caps are too low; or the number of tools using it
makes one shared list of ids unwieldy (a per-tool allowlist).
*2026-12-13*

### D73. Reading: instant page turns, a freshness check, and dwell time
D71 left `edition.js` doing one job. Three things the reader and the operator lacked
were all small enough to share it: a page turn waited on the network every time, an
open page never learned that a newer edition had been built (or that its own card had
been refreshed after the build), and the operator knew a page was opened (D69) but not
whether it was read or only passed through. All three are optional enhancements: every
page works with script off, the policy stays `script-src 'self'` with no inline script
and no `on*` attribute, and card or model text never reaches script (the script reads
data attributes the renderer wrote and its own page's links). No animation, taps only
record, and the script never navigates to a URL the reader did not choose.

- **Turning.** After load the script reads the pager's `nav-next` and `nav-back` links,
  keeps those on its own origin, and adds `<link rel="prefetch">` for each (a plain
  `fetch` where the browser does not support prefetch). A horizontal swipe turns the
  page: one finger, at least 60px across, at least twice as far across as down, started
  at least 40px from either side (an edge swipe is the reader's own Back and Home) and not
  inside something that scrolls sideways or while pinch-zoomed. Left goes to Next, right to
  Back; a missing link does nothing. The touch listeners are passive and never call
  `preventDefault`, so vertical scroll is untouched. A swipe is `location.assign` of the
  pager's own link, so Next and Back stay the no-script path and the history is the
  same as a tap's. The front page and end page have no pager and do nothing.
  **Measured limit (headless Chromium 154):** a prefetched page is reused with no request
  only when the host sends explicit freshness (`Cache-Control: max-age=...`); with none,
  every variant tried (`rel=prefetch`, with or without `as=document`, `fetch`,
  `force-cache`) is revalidated on the turn, one conditional request answered 304 with no
  body. So the operator's static host should send `Cache-Control: max-age=300` on the
  pages. That is safe because freshness is the stamp's job (below), and a reload
  revalidates the page anyway. The default stays correct without it, one round trip
  slower. The renderer cannot set headers and does not try.
- **Freshness.** `site.render` writes `stamp.json` beside the pages:
  `{"date": "<edition date>", "pages": {"<slug>": "<hash>"}}` (sorted keys, one line). The
  hash is the first 16 hex characters of the SHA-256 of the finished page as written,
  before the next step; each page then carries `data-edition-date`, `data-page` (its slug)
  and `data-page-hash` on its `<html>` tag. The same page rendered again has the same hash
  (tokens are stable, D48), so the hash moves when the page's content does, including
  the script's own `?v=` hash and an ask answered before the next render. On load, on
  `pageshow` with `persisted`, and when the document becomes visible, the script fetches
  `stamp.json` (relative to the page, same origin, `cache: "no-store"`) and compares:
  a newer stamp date puts one line at the top of the body, "Today's edition is ready",
  linking `index.html?d=<stamp date>` (the query keeps a cached index from coming back; no auto-navigation). The line is out of the flow: absolute at the top of the page, inside the 22px side margins, a black fill the height of the band, a 56px target (the part below the fill is clear), at most `100% - 80px` wide so the top-right corner stays white, copy "Today's edition is ready ›". It hides the header it sits over (the band, the front page's date block, the end page's title) with `visibility`, so nothing moves: an in-flow line overflowed pages built to fit (measured at 412 x 714 and 360 x 740) and a test now sweeps text lengths and asserts that every page that fits still fits, pager in view, with the line; the same date with a different
  hash for this page reloads it once, guarded by `sessionStorage` key
  `edition-reload:<new hash>` (storage blocked means no guard and so no reload); an older
  date, a missing slug, a failed fetch, a non-JSON or oddly shaped body do nothing.
- **Dwell.** Where D69 counts page loads, the script measures how long each page is
  visible (`visibilitychange`, `pagehide`, `pageshow`), capped at 600 s with
  `performance.now()`, and when a visible stretch ends sends one
  `navigator.sendBeacon(<answers_url>/d/<date>/<slug>/<seconds>)`: a POST with no body.
  A tab hidden and shown again is two stretches, so two rows; `hidden` followed by
  `pagehide` is one. It reads `answers_url` from the page's own D69 `img.seen` and only
  sends when that is on the page's origin and names the page's own date and slug, so
  `views: false` (no image) turns it off and no data attribute carries the address.
  `serve.py` adds `<prefix>/d/<YYYY-MM-DD>/<slug>/<seconds>`: slug as D69, seconds
  `0|[1-9][0-9]{0,2}` and at most 600 (else 404), a real date (404), POST only (405
  otherwise), host (421), `allowed_logins` (403) and the same-origin test an answer POST
  gets (403), all before the database, then one row in the append-only `dwell` table
  (`at`, `login`, `date`, `slug`, `seconds` with a CHECK 0 to 600) and `204`
  with the usual headers. An identical (login, date, slug, seconds) within 10 s is not a
  new row and 600 rows an hour is the cap; both still answer 204. A view under 5 s is
  recorded as any other: consumers count it as "opened and moved on". It runs no handler and
  touches no token or view. `views: false` removes the route.
- **Read surface.** `edition dwell list --json [--days N]`, rows
  `{date, page, login, at, seconds}` oldest first. `edition views list --json` rows are
  unchanged.
- **Privacy.** As D69: the logins in `allowed_logins`, a private network, one local
  file, no address, agent or token. Dwell adds how long, so it is a finer record of when
  the reader was reading; `views: false` removes both.

**Why not a service worker or a speculation-rules script:** a worker is another origin-wide
script with a lifecycle to get wrong on a reader that cannot be debugged, and
speculation rules need an inline `<script type="speculationrules">`, which the policy forbids.
**Why a hash and not just the date:** a card can be refreshed and the site re-rendered
the same day, and an open page would otherwise keep showing the old one.

**Revisit if:** the host cannot send `max-age` and the one round trip matters (the
fallback would be the reader's own session cache, which needs script that holds page
text), a reader's browser blocks `sendBeacon` or `Origin` on it (every dwell then 403s and
the service log says which headers it saw), dwell rows are wanted per card rather than
per page, or swipe misfires on the real device (the 40px, 60px and 2:1 numbers are guesses
until measured there).
*2026-12-13*


### D74. Edition pages are measured and split so none scrolls; the pager is a 56px target
Two real screens scrolled although every card passed validation: a fitness screen
(heading, text, figures, a spark chart and bars) was 732px tall at 412 x 714 on one day
and 865px on another, and an AI-practice screen (a two-line title and three paragraphs of
about 250, 240 and 160 characters under a source) was 796px at 360 x 740. D47 promises a
page that fits the screen. Nothing enforced it.

**What was wrong.** The only fit budget was the validator's `max_chars_per_screen`
(1400) and `max_blocks_per_screen` (12). Characters do not measure height:
- Charts have no characters. Two figures with a delta and a context line are 130px a row,
  a bars block is 30px a row plus a 22px axis, and a spark chart is about 150px (the strips'
  SVGs have a 150px intrinsic height, so the "at least 96px" of D62 was never the
  floor), 172px with its x labels. One chart screen is 600px under 300 characters.
- Text is the other way round: a 255 character paragraph is six lines at 412 and eight at
  360 (32 characters a line against 38), and a 28 character title is one line at 412 and
  two at 360. One character budget cannot serve both widths; a 700 character screen
  overflowed at 360 and a 1400 character one is two screens of height at either.
- The fixed parts were uncounted: the band (36), the title (47 or 76), the pager (70
  with its margin) and the 24px clear below, the stale notice, a sources strip (44 a
  chip row, more when a long name wraps) and the ask status slot.
- Prose had no `overflow-wrap`, so a long unbroken token (a URL) scrolled sideways
  rather than wrapping. Prose line height (1.35) was right.
- The pager buttons were 48px; D48 and the reader rubric ask 56px for every tap target.
  Raising them takes 8px from every page, so every page that sat within 8px of the edge
  (the real AI screen was one) would have been pushed over by the very fix asked for.

**The fix.** The renderer measures instead of counting. `site.paginate` estimates each
block's height at 412 x 714 and 360 x 740 from the default theme's geometry (per-character
advance widths of Noto Sans, the widest common UI face, summed with the same wrapping
rules as the browser: spaces, dashes, and between characters for a word wider than the
line) and, when a screen does not fit both, moves what does not onto a continuation page:
- Units move together: a source link with its paragraph, a heading with what follows it,
  the closing button with the block before it. Only the last page of a screen may end in
  the closing button (`closing`).
- A text block too tall for a page is cut at sentence ends (at a space when one sentence
  is too long); a list is cut by rows and a table by rows with its header repeated. A
  chart, a figure grid, a quote, a quotes panel or an ask is never cut, and one taller
  than a page overflows (the sweep has none). Every piece is sized with what must travel
  with it: the headings on the first, the sources and the closing button on the last
  (the first round sized the pieces without the tail and a button pushed the last one
  over).
- Leading source links join the block after them (a source alone on a page is not a
  page) and, like leading headings, travel with its first piece when that block is cut
  (the second round kept `[source, text]` whole and 3000 characters scrolled), and a chart, figure grid or quotes panel stays with a paragraph of three lines
  or fewer under it (a caption alone on a page reads as a mistake); a longer paragraph
  parts from the chart. A screen has at most 99 pages (the page file name takes two
  digits), and so has a card, across all its screens; a remainder past that is merged
  into the last page.
- The tight tier. A page that is 32px over or less at the normal sizes takes the class
  `fit-tight` on its body instead of splitting: 6px between blocks (11), a 4px pager
  margin (10), 16px under the pager (24). A chart is not capped (a 120px cap left the
  chart's box tall and an 80 to 110px hole under it, since the box keeps its flex growth);
  it is 150px in the estimate and grows into spare height as on any page. The estimate knows
  both tiers; a page that needs more than 32px is split, not mashed. The first round split a real fitness screen 4px over and a radar screen
  15px over onto a second page nobody needed.
- The narrow rule. Up to 380px wide a card page has 18px sides (22) and 17px prose (18),
  the estimate's numbers for the 360 phone. Prose is the one block that gains a line from
  width; the real AI screen was 66px over at 360 and is 8px under with it.
- In brief is paged like a card: items are placed on `brief.html`, `brief-2.html`, ... by
  the same estimate (name and fact one line, detail at most two, one up to 380px so a row is
  as tall at 360 as at 412). The pager is back to its 10px margin, so a page holds eight items
  with a one-line detail (ten with none, six with two-line details) with at least 10px above
  the pager; D67's nine was the 2px margin's. The band reads "9 items · 1 / 2".
  A fyi channel's first page links back to, and its last page forward to, the In brief page
  that lists it. `brief` is a reserved channel id (a config error), since `brief-1.html` would
  be its page; a stored edition that has one still stops the render rather than overwrite.
- A continuation carries the screen's own title (the same `h1` on every page, the
  promoted heading included) and the channel's accent, and says so on a line of its own
  under the title ("Continued": 4px above, 16px, 11px below, 23px budgeted); the position
  ("2 / 3"), Next, Back and `stamp.json` follow the pages, not the card's screens.
  `max_screens` is a limit on what the writer sends; the reader may see more pages.
  A screen that fits is rendered as before. The view and dwell slug pattern admits page
  numbers 1 to 99 (it ended at 6).
- The theme: `--pager-height` is `var(--target)` (56px), and prose, quotes, headings and
  ask text get `overflow-wrap: anywhere`.
- The validator's character and block limits stay as a sanity bound on a card's size;
  they no longer claim to be the fit budget.
The estimate was calibrated against Chrome on three stored editions (about 40 pages at
each size) and errs high: never below the measured height, 0 to 24px above on all but
the figures and quotes pages (up to 61px there, where it rounds up) and 0 to 47px (two lines
at a break) across the fictional sweep. `tests/test_edition_fit.py` pins that.

**Result on the three real editions** (pages, base / first round / now): 12-12 13 / 16 / 13,
12-13 10 / 13 / 11, 12-14 11 / 12 / 12. What is split now is what is far over: the fitness
screens of the 13th (+70px at 360) and the 14th (+160px). Nothing scrolls at either size.

**Tests** (`tests/test_edition_fit.py`; the browser ones skip without Chrome):
- A sweep of fictional editions with the shapes of both defects and of every block
  type (long tokens, tables, a compact quotes panel with wrapping chips, asks that stack,
  sources strips, a stale notice, 11 toned rows, 8 bars) is rendered and every page is
  loaded at 412 x 714 and 360 x 740: scroll height no taller than the screen, no
  sideways scroll, every nav and answer control at least 56px. Before the fix 39 of the
  92 page loads failed (the fitness shapes at 732 and 865, the AI shape at 796 at 360,
  prose, tables, lists and sources up to 2689, every pager button at 48); after it none do.
- The estimate is at least Chrome's measured height and at most 60px above it, per page.
- Unit tests: nothing lost or reordered, a fitting screen untouched, only the last
  page closing, a source never first on a page and a heading never last, the page chain.
  Added with the fix round: every page of a paragraph of 300 to 3000 characters (step 37)
  followed by a source, the closing button, three sources, or a source and the button
  fits, a list is cut with its tail, the same title on every page, a leading source, a
  chart with its caption, the 99 page cap, the tight tier's edge, In brief on three pages
  (each item on one, the chain, the estimate against Chrome), the name collision, and the
  theme's tier numbers equal the estimate's.

**Side effects.** The In brief page holds eight items with a one-line detail, not D67's nine
(the 56px pager and the 10px above it take the room; the first round's 2px margin kept nine
and left the last row against the pager); what does not fit moves to a second page. Twenty asks
no longer share a page, so the sixteen-token restore of card asks (D71) can only occur on
the end page, which its own test still covers; the card-ask test now restores across the
pages of a long screen. The D73 sweep that checks the "newer edition" line no longer finds
a page that does not fit, because none is left.

**Not changed.** The compact index rows (38px, D65) and the In brief rows (48px, D67)
are still under 56px; both were designed to fit more on a page and are the exceptions
D65 and D67 record. Source chips stay 44px (D54).

**Revisit if:** a reader's face is wider than Noto Sans and a split page still scrolls
(scale `FIT_WIDTH_MARGIN`; DejaVu Sans, which Chrome falls back to where no Noto is
installed, is wider than Noto, so a host that renders the pages without Noto, or a phone
with only that fallback, can scroll a page this estimate calls full, and the fix is the
margin or an installed Noto, not a new estimate); the tight tier looks cramped to readers
(lower `TIGHT_MAX_OVER_PX` and let such pages split); an instance's own theme changes the geometry (`paginate`
assumes the default theme's, so such a theme needs its own numbers or the estimate
should move into the theme); a chart screen is taller than a page and so must be cut
(cut a chart, or let the writer split it); the 150px spark floor is wanted at 96 again
(the strips' SVGs need an explicit height); a writer should be told a height, not
characters (the model prompt still says characters); or readers dislike a paragraph
alone on a second page (prefer a smaller body size over a split).
*2026-12-14*

### D75. A failure beside an ask keeps its colour

D52 draws a list next to an ask without tones: the rows that argue for a choice
are not alerts. A card that closes a screen with a short list of overnight
results under its ask lost the one red row on the page, so the failure read as
the quietest line. Now only `bad` survives the rule: a failure is attention
wherever it sits. `warn`, `good` and `info` beside an ask stay neutral, so the
"Against" row of a recommendation still reads as part of the argument. The rule
that a tone every row shares is drawn on none now skips `bad`: two failures are
both drawn red, anywhere on the page.

*2026-12-14*

### D76. Chart text stays legible: toned values are black; the usual label never sits on the line

Two defects from reading the edition on a colour paper display and in greyscale.

**Toned text.** A figure with a tone drew its value in the tone colour (D52, D53).
Amber (`--num-warn`) on a reflective colour panel, or run through greyscale, reads as
muddy brown. Now a figure's value and label are always black (#000) and the tone shows
only on the mark: the left bar. A chip's text (D53, D62) is black as well, and the tone
colours only its arrow. Rules changed in the default theme: `.fig.tone-good|warn|bad
.fig-value` (was `--num-*`, now #000), `.fig-label` (#000), `.chip` (was `--ct`, now
#000), `.chip-arrow` (now `--ct`). No other rule colours text by tone; a test asserts
that no `color:` takes `--num-*` or `--bar-*`.

The bar has a pattern per tone, so greyscale keeps them apart (a flat bar made warn,
the lightest amber, read weaker than info): good a solid 10px bar; warn 10px amber and
white stripes, as the bars' warn (D62); bad 10px red and black stripes; info a thin 4px
bar (it needs no action; before, it had none). The stripes are hard-edged
`repeating-linear-gradient`s, the one gradient the theme allows (the no-gradient test
now permits exactly those two). The "!" and "\u00d7" stamps before a warn or bad
label are black, weight 800 and 1.2em, so they are not lighter than the value.

**The usual label.** The "usual <value>" label of a big spark (D62) was pinned at the
right end on the side the last third of the series was farther from, so a line that
crossed the usual level near the right edge ran through it. `_spark_usual_place` now
tries above and below the dashed line at the right end, then at the left end. A
candidate is valid only if it stays inside the plot (above the x labels), is at least
`SPARK_USUAL_CLEAR` (6) plot units from the data line over its x span (the line's whole
y-range there, so a crossing counts as touching) and clears the other things in the
plot: the mark and band labels (D66), the mark's vertical rule and the band's rect and
hatch. The side with the larger gap wins, above on a tie. When no candidate is valid
the label goes outside the plot, in two lines ("usual", the value) in the right strip
beside the end value, moved above or below the line's end if it would sit on the last
value's own text; the strip widens to fit. A label is never returned out of bounds.
Boxes are estimated in plot units as about 1px per unit (the plot is at least 96px
tall, so a taller chart only adds room) and the text width as `SPARK_CHAR_PCT` (D66,
a percentage of the plot width) per character.

**Revisit if:** a theme wants a toned number back (it can restyle `.fig-value`, but
should check it in greyscale first); the text-width estimate is wrong on a face wider
than Noto Sans (the same remedy as D74's margin); the right strip's extra width costs
a chart too much plot (then shorten the label to the value).
### D77. Per-story reactions: "More like this" and "Not for me" on a story screen
The reader had no way to say, on the page, that a story was the kind of thing they want
more of or less of. The only inbound taps were an ask a writer wrote (D48) and the end
page's per-channel "not worth it" (D56, D71), which is a verdict on a channel, not a
story. Editorial rule upstream is one story per screen, so the unit is a screen.

- **Card.** A screen may carry `react: {"id": "<item key>"}`. The id matches
  `[a-z0-9][a-z0-9._-]{0,47}`; the object is closed (an unknown key rejects the card);
  ids are unique within a card; a screen with an `ask` block may not also carry `react`
  (one question per screen); and a card ask may not use the id `react:<id>` of a reaction
  it also declares. It is stored only when set, as `{"id": ...}`. Like tile `fyi` (D67) it
  is never accepted from a model: `model_writer.check_reply` rejects it and the instance
  attaches it after the model has written.
- **Build.** For each screen with `react`, `mint_for_build` mints an ask by the same path
  as a card ask (`_mint_one`, so tokens are stable per D48 and an answered one mints
  nothing), keyed (date, channel, ask id `react:<id>`), from `answers.react_ask`: answers
  `more` "More like this" and `less` "Not for me", no tone (nothing is recommended), and
  a stored question that is never drawn. With `answers_url` unset nothing is minted and
  nothing is drawn. The handler runs unchanged as
  `<handler> edition:<channel> more|less react:<id>` and `answers list --json` rows carry
  that ask id. A channel that opted out of the end-page ask (D70) is unaffected.
- **Render.** One row at the end of the screen's content, above the pager, on the last
  page of the screen when D74 split it; never on the front, In brief or end page. It is
  just the two D68 one-tap forms: plain outlined pill buttons (2px border, 28px radius,
  regular 17px black labels, a leading "+" on More like this and a minus on Not for me), each
  56px tall, inset 12px each side so their edges miss the pager's; a first look read as a
  second pager row. No question text, no "Recommended", no rule, no top
  margin and no status slot: state lives in the buttons. Chosen is "check, label", bold
  with a 4px border; the other is dashed. A failed record (or a network error) shows
  "Not recorded" in the tapped button and leaves it open, so the next tap on either button of the ask restores the label and retries; the box never changes size. The row is anchored above the pager (`.blocks` is a
  flex column, the row has `margin-top: auto`), 8px clear of it, and is told apart from
  the filled pager by being outlined on white. `edition.js` handles it as a card ask
  (in place, `textContent` only, a second tap ignored while in flight, restored after a
  reload) minus the slot. With script off the form posts to the service (D68). The row is
  drawn only for an open or answered token; a stale channel's (D48) or an expired one gets
  none, so there is no dead button.
- **Fit (D74) and the writers' budget.** `site.REACT_ROW_PX = 64` (56px of buttons plus the
  8px gap) is what a writer budgets for a story that carries a reaction: the instance
  trims that story's fit budget by 64px. `paginate` appends the row to the screen's last
  unit, so every cut is measured with it, a page that fit and gains the row is split
  rather than scrolled, and it travels with the closing button. It is not reserved when
  answers are off or the channel is stale. The D74 sweep runs again with a reaction on
  every story screen at 412 x 714 and 360 x 740.
- **Why this small.** Measured on two real editions (12-13 and 12-14), a 128px row (rule,
  status slot, margins, 24px gap) pushed 6 of 7 one-page story screens onto a second page,
  and a 74px row still pushed 3 of 7. Fewer screens is a core rule of the edition, so the
  row is only what a tap needs, and the cost is paid in the writers' budget instead.
- **Why a row and not an ask block.** An ask is a question the writer wrote and the
  reader is asked to answer; this is an optional signal the reader volunteers about the
  story in front of them. A writer-declared ask would have cost a block of height on every
  story and invited a different question each day; the key is a fixed pair so the signal
  is comparable across days, and it is the instance that attaches it.

**Revisit if:** a story needs more than two reactions, a screen carries more than one
story (the unit would then be a block), a reader taps these by mistake next to the pager
(the row is 8px above the pager), or the signal should be undoable (a
toggle, as the end page's flags are).
*2026-12-14*

### D78. The reaction row follows the story, and keeps 24px from the pager
D77 anchored the row 8px above Home / Next (margin-top auto in a flex column), so it sat
in the same place on every story. Judged on the instance's real pages, that placement
reads as a second nav bar, and on a slow-refresh screen it invites a mis-tap of "Not for
me" for "Next". Amends D77's placement; its markup, pills, states and script are unchanged.

- **In flow.** The row follows the story, 12px under the last block (a Sources strip, a
  Read button or text; the block's own bottom margin collapses into the 12px). The slack
  of a short page falls below the row. `.blocks` is no longer a flex column for it.
- **24px from the pager, always.** The row pads 14px under itself (20px in the tight tier),
  which with the pager's own margin (10px, 4px tight) is 24px on every page, a full one
  included. It is padding, not a margin: a bottom margin would collapse with the pager's
  and give 14px. The guard is measured on every row of the fit sweep at both sizes.
- **Cost.** `site.REACT_ROW_PX` = 12 + 56 + 14 = 82px is the worst-case height a writer
  budgets for a story that carries a reaction (the pager's own margin is already in the page
  budget); `REACT_ABOVE_PX`, `REACT_BUTTON_PX` and `REACT_BELOW_PX` are its parts and the one
  place the instance and the fit math read. It replaces D77's 64px: the extra 18px is the
  price of the guard, and the story's own bottom gap (11px) is absorbed in the 12px, so a
  page's measured growth is a little under the constant. The pills stay: outlined on white
  against the filled pager, they are the secondary signal.

**Revisit if:** 82px spills stories the instance cannot trim, or readers still mis-tap
(then the row moves off the pager's page region entirely, e.g. above the story).
*2026-12-14*
