# Project state — read this first

A standing summary for picking this app back up cold, especially in a fresh
session with no memory of how it got here. `README.md` covers *how the app
works*; this file covers **why it is the way it is**, what is currently true, and
what is still open — the parts that don't survive in the code.

**Keep it current.** When a decision gets made or reversed, edit this file in the
same change. A stale entry here is worse than a missing one, because it will be
trusted.

_Last updated: 2026-09-23_

---

## What this is

An applicant-funnel analytics app for AADA (American Academy of Dramatic Arts),
built from Slate "Ping Data" exports plus Google/Meta media spend. It answers:
where applicants drop out of the funnel, which marketing channels bring them in,
which channels convert, and what each outcome costs.

Two programs are analysed **separately and never merged** — Full-Time and
Summer. That is a golden rule from the handoff's `CLAUDE.md`, not a preference.

Full-Time is no longer only the 2-year AOS: as of the 2026-09 export it also
carries the BFA (3- and 4-year). Both arrive in the *same* Slate export and
share one funnel, so they are one program here, separated by filters rather
than by the golden rule. The nav label dropped "(2 Year)" accordingly.

## Ground rules that must not be broken

1. **`sample_data/` holds REAL applicant records.** Never commit it, never send
   it to a third-party service, never let it into the public repo. This is the
   constraint that shaped the entire hosting design below.
   **One approved exception (Eric, 2026-10-07): the ask-the-data chat may send
   AGGREGATES — counts, percentages, costs — to Anthropic's API.** Never an
   applicant row, Global ID, name, email, city, postcode or Slate free text. The
   chat's tools only return totals the pages already compute, and
   `test_chat_tools_never_return_applicant_level_fields` fails if one ever
   returns a per-person field. Anything that would widen this needs Eric's
   explicit say-so first.
2. **`app/analysis_engine.py` is a byte-identical vendored copy** of the
   handoff's reference engine. Import it; never edit it. A SHA-256 test fails on
   drift — re-copy the file instead of patching it.
3. **Any-touch channel rows overlap and must never be summed.** A person counts
   in every channel they touched. First- and last-touch rows *do* partition
   people and may be summed. Conflating the two is the single most likely way to
   produce a confidently wrong number here — it has already happened once (see
   below).

## Current numbers (sanity check after any change)

Full-Time funnel, all time: **8,436** started → 1,240 submitted → 875 audition
requested → 460 audition complete → **350 admitted** → **16 enrolled**.
Summer: 4,483 → 954 → 387.

FY 2025/26 paid media: **$288,357** (Google $140,222 · Meta $148,135).
Blended first-touch cost per started app ≈ **$51**.

**119 tests** pass against the real sample files. If a change moves any canonical
number above, that is a regression until proven otherwise.

---

## Decisions and why

### Hosting: Render, paid Starter tier
Live at <https://aada-funnel.onrender.com>. Free tiers don't offer persistent
disks, and the SQLite database is a file that must survive redeploys. Fly.io was
costed as slightly cheaper and is still a fine fallback (the app has zero
platform-specific code — moving hosts is a file copy plus env vars), but Eric
already had a Render plan, which settled it.

### Database stays SQLite
A Postgres migration would unlock free hosting, and was explicitly **rejected**:
it touches `db.py`, `metrics.py`, `ingest.py`, `spend.py`, and every test's
`:memory:` fixture. Not worth a few dollars a month. Revisit only if concurrency
or hosting constraints actually force it.

### Auth: HTTP Basic Auth via env vars, not Supabase
Supabase was considered and dropped — a hosted user-management system is real
infrastructure for what is actually "let two known people in." Tradeoffs
accepted knowingly: one shared credential, no self-service reset (change
`AADA_PASS` in Render), no audit trail. Revisit if the audience grows past a
handful of people or per-person accountability starts to matter.

### Code public, data private
The GitHub repo is public; the data never enters it. The hosted instance starts
empty and needs its own one-time upload via `/uploads`.

### `dev` → `main` branch workflow, auto-deploy on `main`
Work happens on `dev`. It reaches `main` only via an explicit, asked-for merge
(`git merge dev --ff-only`), and `render.yaml` sets `autoDeploy: true`, so
pushing `main` deploys.

**This flag was flipped off once and flipped back — don't flip it again without
reading why.** It was turned off after a real slip: staying on `main` after a
merge and committing the next change directly to it, with no gap to catch it.
But "deploy by hand instead" did not survive contact with reality:

- The **Blueprint Sync Hook** (`api.render.com/sync/...`) only re-reads this
  `render.yaml` and applies config changes. It returns `201` and deploys
  nothing. Using it as a deploy trigger meant a deploy silently never happened.
- The **Service Deploy Hook** (per-service, that service's **Settings** tab) is
  the one that actually deploys — but obtaining it means going into the Render
  dashboard, and Eric's requirement is explicitly that deploys cost him zero
  dashboard time. So the manual-trigger route had no path that met the brief.

**The gate was never the flag.** It is that nothing reaches `main` unless Eric
asks for it.

**Approval is per-batch. It is never standing.** Broken once, on 2026-09-23:
Eric said "push everything else live" about one set of changes, and that was
read as blanket permission — three more deploys went out over the next hour
without asking. Say what is sitting on `dev` and ask, every time, for that
specific set. Committing and pushing `dev` needs no permission; merging to
`main` always does, because that is the deploy. The actual failure mode — committing to `main` because that's
where HEAD happened to be sitting — is guarded by **switching back to `dev`
immediately after every merge**, and by checking `git branch --show-current`
before any commit. Both are cheap; neither depends on this flag.

**Flipping the flag needs a sync AND a push.** Render's *live* config is what
governs, not what `render.yaml` says on `main`. Turning auto-deploy back on
took three steps: push the change, call the Blueprint Sync Hook to apply it
(the one thing that hook genuinely does), then push a further commit — the
push that carried the change could not deploy itself, because at that instant
Render still had the old setting. Confirmed empirically both ways: after the
sync returned `201`, `/static/app.css` served the old build for 7 more minutes;
the next commit deployed in ~90s.

Render has since renamed this field to `autoDeployTrigger`. `autoDeploy` is
still honoured, but check the current
[blueprint spec](https://render.com/docs/blueprint-spec) before editing it.

**Verifying a deploy without the dashboard:** everything under `/static` is
outside the login gate, so `curl`-ing an asset and grepping for a string only
the new build contains proves *which build is serving* — the app's own routes
all answer `401` and can't distinguish builds. A route's existence is
checkable the same way: a real path answers `401`, a nonexistent one `404`.

If a hook URL is ever used again: it is a capability, like an API key. Never
commit it, never paste it anywhere public. Rollback lives in Render's
dashboard, not git.

---

### AOS vs BFA: a filter dimension, not a third program
AADA added a BFA alongside the AOS. Slate reports it in the **same Full-Time
export**, through the same funnel columns, so it is not a separate `Program` —
splitting it out would have meant duplicating every stage, layout and test for
a population that shares one pipeline.

Slate sends **no degree column**. It prefixes the emphasis string instead:
`"BFA - Acting for Film, Television & Theatre"` is the BFA, and the unprefixed
`"Acting for Film, Television & Theatre"` is AOS only. Confirmed with Eric
(2026-09-23) that these are **different degrees, not one emphasis under two
labels** — so `emphasis` is stored exactly as Slate sends it and `degree` is
derived *alongside* it (`programs.degree_of`) rather than parsed out of it.
Selecting Degree = BFA together with the unprefixed emphasis therefore returns
nothing, and that is correct: no such applicant exists.

Three filter dimensions result, and they are independent:
`emphasis` (what they study, raw), `degree` (AOS / BFA), `bfa_pathway`
(3-year / 4-year). Degree and pathway are **Full-Time only** — Summer's
emphasis column carries an unrelated vocabulary ("Focused Intensives-Musical
Theatre"), which is what `Program.has_degree` gates. Both dimensions are hidden
when the data has none, the same way Country already was, and neither offers a
"(none)" bucket: blank is ~97% of rows for pathway and a filter option holding
almost everything is noise.

`degree` backfills from the stored `emphasis` on connect (`db._backfill_degree`),
so existing rows got it without a re-upload.

**The 2026-09 layout APPENDED its column** (`Application BFA Pathway` at 21),
which means the older 2026-08 layout's anchors still match a new file. Layout
order is the only thing stopping the pathway being silently dropped —
`FT_2026_09` must stay first in `Program.layouts`. There is a test pinning this.

### Facet counts respect the other active filters
Every picker's counts are computed against whatever else is currently
filtered — pick FY 2026/27 and the Degree picker says how many AOS and BFA
people are *in that year*. They used to be whole-program totals, which made a
filtered page quietly contradict itself.

Each dimension is counted with its **own** selection removed
(`Filters.without`). That is not an optimisation, it is the thing that keeps a
multi-select usable: count a dimension against itself and every value the user
has not ticked reads 0, so a selection can never be widened again.

### One programme, one spelling
`programs.canonical_emphasis` collapses `Acting for Theatre, Film, and
Television` onto `Acting for Film, Television & Theatre` — same programme, word
order changed, previously two options in every filter and two rows in every
chart. `db._migrate_emphasis` rewrites stored rows on connect. Unlike term,
emphasis is not part of the dedup key, so this is a plain UPDATE.

Deliberately an **explicit alias map**, not a fuzzy word-set match: a
fingerprint that ignores word order would merge two programmes that genuinely
differ only by order. Add a line when Slate invents another spelling; never
widen it into a heuristic. The degree prefix is split off and re-attached, so
one entry covers the AOS and BFA spellings both.

### Overall funnel splits by degree
Under the headline funnel each stage also shows AOS and BFA counts
(`metrics.funnel_by`). Rows with a blank degree are **skipped, not pooled**, so
the two groups do not necessarily sum to the headline — deliberate, because a
third bar made of "we don't know" reads as a third programme. Each stage's rail is stacked into three
segments — AOS, BFA, and a grey "no degree recorded" — all measured against the
same base (everyone who started), so the segments together are exactly as long
as the unstacked bar and still match the total printed beside them.

The grey segment is not optional: ~21% of Full-Time rows have a blank emphasis,
so AOS + BFA alone would leave every bar visibly short of its own total.

It is labelled **"No degree yet"**, not "no degree recorded" — those applicants
*are* recorded, they simply have not chosen a degree. It was first drawn as a
near-invisible tint just above the track, which made it read as empty space,
i.e. as nobody. It now carries a solid mid grey (`#9a9a95`) and its own chip.

That grey is FIXED, not derived from `--ink`. A theme-derived grey has to be
light in dark mode and dark in light mode, and both ends collide with the BFA
segment for one accent or another; this value was picked by measuring the
worst-case lightness gap against BFA and against the track across all seven
accents in both themes (0.14 / 0.35, the best of everything tried). Achromatic
on purpose too: grey is the one tone that cannot clash with any accent.

The segments are FLAT fills. The unstacked rail fades dark->light across its
width, and inheriting that put a gradient *inside* the first segment, so a
two-colour bar read as three or four faded sections and the real AOS/BFA
boundary was the one you could not find. Two traps here, both hit once:

* `.rail i` is specificity (0,1,1) and a bare `.seg-N` class is (0,1,0), so the
  base gradient silently **out-ranked** the flat colours. The segment rules are
  written `.rail.split i.seg-N` for that reason — don't shorten them.
* BFA is `color-mix(var(--accent) 42%, var(--accent-fg))`. Mixing toward
  `--ink` was tried first and only worked for lime: six of the seven accents are
  already dark in light mode, so darkening them again produced the same colour
  twice (measured lightness gap 0.00–0.12). `--accent-fg` is the token already
  chosen to contrast with each accent — dark behind a light accent, light behind
  a dark one — so mixing toward it always moves *away* from the accent's own
  lightness, and it is theme-aware for free. Measured across all seven accents
  in both themes: worst AOS-vs-BFA gap 0.20, typical 0.3–0.5.

Known soft spot: with the **indigo** accent in dark mode the BFA segment sits
close in lightness to the grey remainder (gap 0.05). They differ in chroma so
they are still tellable apart, and lime (the default) is clear in both themes.
Worth revisiting only if someone actually works in indigo dark.

The colour dot on each chip below the rail doubles as the key, so there is no
separate legend.

### Tip popovers are positioned in JS, not guessed in CSS
A `.tip-pop` is 430px wide and absolutely positioned, and an absolutely
positioned box counts toward scrollable overflow **even while hidden** — which
put a horizontal scrollbar and a band of dead space on the right of every page.

Clipping does not fix it: an `overflow` value on `html` *or* `body` propagates
to the viewport and leaves the element itself `visible`, so neither clips its
own children. Both were tried. The popovers have to actually fit, so `app.js`
(`wireTipFlip`) measures each one on load, on resize and on hover, and flips it
leftward when it would run off. The old CSS-only guess
(`.grid2 section:last-child`) caught one of the four places a tip sits near the
right edge.

### "Started" is offered on both channel cards
`Which channels convert to X` and `Which channels make up X` withheld Started;
both now offer it, at Eric's request (2026-09-23), knowing the trade:

* On **make up** it is the genuinely useful case — of everyone who started,
  the share each channel touched (Google Paid 42%, Meta 31% on current data).
* On **convert** it is degenerate. `ft_stages` hard-codes `"started": True`, so
  every applicant row has reached it and every channel converts at exactly
  100.0%. The flat chart is expected output, not a bug. Don't "fix" it, and
  don't re-remove the option without asking.

The `/cost` page's own stage picker still excludes Started and was left alone —
out of scope for that request, but it is inconsistent with the overview cost
card, which offers every stage.

### Ad performance: embedded Looker Studio report, not API-connected
`/ads` shows Meta/Google ad performance via an `<iframe>` embed of a Looker
Studio report Eric already built — **not** a Google/Meta Ads API integration.
This app never touches ad-platform credentials or makes the request itself;
the browser loads the report directly from `lookerstudio.google.com`, so it is
the one page whose data does not come from this app's own database and the one
place client-side network calls to an external host happen at all.

Deliberately **not** wired to the app's date/program filter bar: Looker's own
native controls (campaign multi-select, date range) already work inside the
iframe with zero custom code, and testing showed the embed does **not**
support auto-resize (`postMessage` fires once on load with an empty height
field), so each report page pins a fixed iframe height (`AD_REPORT_PAGES` in
`main.py`) rather than trying to size to content.

Nav label landed on "Ad Performance" over "Meta & Google" or "Reports" — names
the funnel stage it's showing, matching how every other nav entry names a
view rather than a data source. Multiple report pages (more are coming) share
one nav entry with an internal tab bar (`?page=<key>`, same URL-driven pattern
as the Cost page's attribution/stage tabs) rather than one top-level nav entry
per page, so the segmented nav doesn't grow unbounded as pages are added —
adding a page is one entry in `AD_REPORT_PAGES`, not a nav/route change.

### Uploads accept drag-and-drop
The file field on `/uploads` is a `<label class="dropzone">` wrapping the real
`<input type="file">`, not a div with a hidden input. That matters: clicking
anywhere in the zone opens the picker natively, the input stays in the DOM,
focusable and submittable, and with JS off the page is still a working file
picker. The input is clipped (`clip-path`), never `display:none`, which would
drop it out of the focus order.

Drag-and-drop is layered on in `uploads.html`. Two things worth knowing:

* `input.files` is read-only; the only way to write a dropped file into it is a
  `DataTransfer`. Doing it that way keeps the plain multipart POST — the
  alternative is submitting via `fetch()`, which throws away the no-JS
  fallback for no gain.
* A drop **replaces** the selection rather than appending, matching the native
  picker. Appending would silently keep a file the user thought they'd swapped.

Non-`.xlsx`/`.csv` files are dropped on the floor with a count ("2 file(s)
ignored"), and a file dropped anywhere else on the page is swallowed so the
browser doesn't navigate away to it and lose the form.

### The overall funnel carries last year, same point
"Where everyone actually is" shows, per stage: **This year | Last year | Change
| Conv.** (Eric, 2026-10-05). Last year is the same calendar day a year earlier,
from `yoy_funnel`; the YoY section further down no longer repeats a stage table
— it is just the pace chart and channels.

* **Change** is the change in the NUMBER of people (−8%, +2%). **Conv.** is the
  change in the share of Started who reached the stage, in **percentage
  points** — 11.0% → 12.2% is +1.2 pts. As a percent it would read "+11%",
  i.e. "eleven percent more people", which is not what happened (it was one).
* **Both years' bars share one scale** — the larger of the two Started counts —
  so 563 last year draws longer than 516 this year. Measured against their own
  Started, both Started bars were full width and hid the difference. Last
  year's bar is the same thickness, split by programme in lighter shades of the
  same segment colours.
* **A stage that cannot be cut off at the same day shows n/a in Last year**,
  and an empty dashed track where the bar would be, so the row keeps its shape
  without implying a number. Not 0: Eric asked (2026-10-06) whether n/a should
  read 0 like Enrolled. It should not — Enrolled is provably 0 before the term
  starts, but audition and admit can happen within days (this year's group had
  9 audition requests and 1 audition complete inside the same 23 days), so a 0
  for last year would invent a 9-vs-0 "win". Never last year's figure *today* under a "Last year" header: it
  read as "at this time last year" — e.g. "12 enrolled" who in fact all
  enrolled months later (11 on Fall 2026, 1 on January 2026).
* The "↓453" drop-from-previous chips were removed from the funnel (Eric: they
  pulled attention from the comparison).
* With last year showing, the headline column narrows so the bars keep ~246 px
  at a ~1000 px window; a zero change reads "—", not a green "+0".

**Enrolled is now comparable, via `term_start`.** Slate sends no enrolment
date, but nobody is enrolled before their term begins. `programs.term_start`
derives the first day of the term's start month — Fall starts in **August**
(AADA's own label: "Fall 2025 (August 2025)"), January/Spring/Winter in
January, a bracketed month always wins. It is stored, backfilled on connect,
and listed in `stage_dates`. First of the month is the earliest possible day,
so the count is an upper bound: if it says 0, it is 0. Because `term_start`
is set for everyone on a term, every same-point count also requires the stage
flag (`st_<stage> = 1`), not just the date.

**Still n/a: Audition Requested, Audition Complete, Admitted.** Yes/no flags,
no dates. "Application Completed" was checked as a proxy — it exists for 79%
of audition-completes and 93% of admits, so it would undercount and is not
used. The fix is on Slate's side: ask for Audition Requested Date, Audition
Completed Date and Decision Date; each stage lights up with one line in
`stage_dates` once it is in the export.

### Large fiscal years on the hosted server
Reported 2026-10-05: on live, clicking FY 2025/26 (the largest year, ~5x the
current one) reloaded but never finished. Not reproducible locally (~1 s), so
the fix targets load on Render's small instance: the timeline's heaviest query
no longer runs twice per page (the in-place controls reuse the chart's result
when every year is ticked), and the five background `/timeline.json` fetches
start when the pointer reaches the timeline controls, not after every page
load — where they queued in front of the next page asked for.

### Year over year compares the same POINT in the year, never year-to-date
Always shown on the overview (Eric, 2026-09-24 — it used to sit behind a
`?yoy=1` toggle). "All time" has no counterpart period, so it gets a prompt to
pick a fiscal year instead. The current window is capped at **today** and the
prior window is the same calendar days a year earlier. A fiscal-year filter runs
to next August; three weeks in, only three weeks have happened, and comparing
that against twelve months of last year would report a collapse every year
forever.

**Each stage is time-boxed by its OWN date column**, declared in
`Program.stage_dates`. Measured on real data: the Sept-2025 cohort shows **111**
submitted *today* but only **62** had submitted *by day 23*. Against this year's
63 that is the difference between "−43%, panic" and "+2%, flat". Eric's call
(2026-09-23): show the 62, with a standing note that applicants often submit
weeks or months after starting, so both years' figures keep rising.

`stage_dates` is deliberately a map **with holes in it**. Slate sends a date for
Started and Submitted only; audition onward are yes/no flags, so there is no way
to ask where last year's cohort stood on the same day — its flag reflects twelve
extra months. Those stages report `comparable: False`, show last year's
present-day figure greyed for context, and render `n/a` instead of a delta.

**This is the bit to not break:** the view reads the map. When Slate ships a date
for an audition stage, the work is (1) add the column to a new `Layout`, (2) add
one line to `stage_dates`. The comparison view needs no changes — there is a test
(`test_a_stage_becomes_comparable_the_moment_it_gets_a_date`) that fails if
someone hardcodes the two stages instead.

**It stops where the data stops, not at today.** Exports lag, and capping at
today hands this year empty days that last year does not get. Found the hard
way: on 2026-09-24, against a 23 Sept export, Started slid from −8% to −15%
overnight with nothing having happened. The cap is `MAX(started_date)` for the
program, shown on the page as "data through …".

**Stage picker (`?ys=`)** drives the pace chart and the channel panel together.
It lists the whole funnel; only stages in `stage_dates` are clickable, the rest
are greyed with a tooltip saying why. An undated stage passed in the URL falls
back to Started rather than drawing a pace line the data cannot support. Pace
for a stage counts cohort members whose stage date is on or before each day, so
its final value equals that stage's funnel row — a test pins the agreement.

**Paid** in the channel panel means "has spend uploaded" — the same definition
the Cost card uses (`SELECT DISTINCT channel FROM spend`). No list to maintain:
TikTok, Microsoft and ChatGPT ads will be marked paid the moment their spend
files land.

The channel panel always ends with a **No UTM** row and a bold **total**. The
total is the stage's own headcount, never a sum of the rows (any-touch rows
overlap). No UTM is essential context, not a footnote: on real data untracked
Started fell **371 → 93** (66% of last year's group, 18% of this year's) while
every tracked channel rose. So "every channel is up but the total is down" is
mostly *better tracking*, not more people from those channels. Its delta uses the
same red/green rule as every other row (Eric, 2026-09-24): a drop reads red.
That was a deliberate call over drawing it neutral — the note under the panel
carries the "fewer untracked = better tracking" reading instead.

Each pace line ends in its **final value drawn on the chart**, pushed apart when
the two finish close together (the common case in a close year). This year's
line uses `--accent-strong`, not `--accent`: lime is 1.3:1 against the light
surface, so a lime number printed on the chart would be unreadable.

Also in the section: a cumulative **pace** chart indexed by day offset so the two
years overlay, and per-channel deltas. A near-empty prior window is flagged
rather than reported as growth — the first year with data otherwise shows
"+3473%", which is a statement about upload history, not marketing.

### House rule: a section's own filter never reloads the page
Eric, 2026-09-24, as a standing rule: **any control that changes only one
section — a stage chip, a tab, a toggle — switches in place, from data already
on the page.** A reload is slow and throws away the scroll position.

How that is done here, every time:

* Precompute every option server-side and ship it with the page — a JSON
  payload for charts, pre-rendered `hidden` blocks for HTML.
* Keep the real `href` on each option. It is the no-JS fallback and the
  shareable URL; the click handler `preventDefault`s it and calls
  `syncStageUrl` so the address bar stays in step with what is on screen.
* Copy an existing pattern rather than inventing one: `wireStagePicks`
  (channel-card stages), the cost chips (`costChart`), `registerPicker`
  (series pickers), `wireYoyPick` (YoY stage).

The page-wide filter bar (fiscal year pills, Add filter) is the one intended
exception — it changes every section at once, so a reload is the honest model.

**Audited 2026-09-24** by clicking every section control and checking whether
the page survived: **all 11 on the overview switch in place**, and `/cost`'s
chips too. Tests fail if the YoY section stops shipping every stage
(`test_yoy_page_ships_every_stage_so_the_picker_never_reloads`) or if the
timeline stops shipping its client state.

**The tag timeline is the one that needed real design**, because its controls
are not just a lookup:

* It is 3 buckets x 2 counts. Shipping all six inline was measured at ~216 KB
  and +1.2 s on "All time", so the page carries only the combination on screen
  and fetches the other five from `/timeline.json` in the background right after
  load. They are in hand before anyone clicks; a click that beats the fetch
  waits for it; a failed fetch falls back to the link's href (a reload, never a
  dead button). `/timeline.json` reads the same filters as the page and sits
  behind the same login (checked: 401 without credentials).
* The combination on screen ships with **every** fiscal year, so the year chips
  need no request at all. But ticking years is not a filter on finished data —
  it changes which eight lines survive (ranked by volume in the ticked years,
  ties in name order), which year is drawn solid, and the headline. The
  browser recomputes all of that exactly as `tag_timeline` does.
* **Distinct people does not add up across years** — one person active in two
  years is one person. So it ships as a count per *set of years a person
  appears in* (a bitmask over `year_index`); the headcount for any ticked subset
  is the sum over masks that share a bit with it. Exact, and a handful of
  numbers however many people there are.
* `test_timeline_client_rebuild_matches_the_server_for_every_year_subset`
  mirrors the browser's derivation in Python and holds it to the server's own
  numbers for every bucket x count x year subset. It was also checked live:
  13 clicks in a row, each compared against a fresh server render of the same
  URL — lines, totals, headline and chip states all identical.

Found on the way and fixed: the series pickers wrote only *drawable* names into
the URL, so a channel you had ticked, which happened to have no data in the
ticked years, silently dropped out of the address bar and a reload unticked
it. The URL now carries the full selection in picker order, as the server does.

### Ask-the-data chat
"Ask the data" button on every page opens a chat panel. Questions go to
`POST /chat` (behind the same login), which runs a tool loop against
**Claude Opus 5.5** (`app/chat.py`). Claude never sees the database: it calls
five tools — `list_options`, `funnel`, `channels`, `year_over_year`, `cost` —
each a thin wrapper over the functions the pages already use, taking the same
filters (program, fiscal year, term, degree, pathway, emphasis, region, country,
age band, channel touched). Totals only — see ground rule 1.

* **Needs `ANTHROPIC_API_KEY`** on the server (Render → Environment; listed in
  `render.yaml` as `sync: false`). Without it the panel says so; nothing else
  changes. Cost is per question, roughly a few cents to ~$0.30 depending on how
  many lookups it needs; effort is `medium`, at most 8 tool rounds a question.
* **Library is `anthropic` 0.x** (`>=0.125,<1`): the 1.x line needs Python ≥
  3.10 and local dev is 3.9. Moving to 1.x means moving Python first.
* **Conversation shape, and why:** within one question the message list is
  append-only (the model's response content, thinking included, goes back
  verbatim before each tool result). Earlier questions are replayed as plain
  question/answer text with no thinking blocks. Opus 5.5 binds each thinking
  block to the conversation that produced it, so editing history would make the
  API reject or drop them; this shape never replays a block against a history
  it wasn't made from. The system prompt and tool list are fixed (no dates in
  them — today's date and the page being viewed go in the user's message), which
  also keeps the prompt cache warm.
* The conversation lives in the browser tab (sessionStorage) — "New" clears it.
  The panel renders a small markdown subset with everything escaped first, so a
  model reply can't inject markup.
* Server-side fallback (`fallbacks: "default"`) is on, so a policy decline is
  retried on a suitable model inside the same call rather than failing.
* **Off on the live site** (Eric, 2026-10-07: "leave the chat bot on dev, not
  live"). `chat.enabled()` is false wherever Render's `RENDER` env var is set,
  true elsewhere, and `AADA_CHAT=1` / `AADA_CHAT=0` overrides it. That way the
  code can ride along on ordinary dev -> main merges without appearing live.
  To switch it on live later: add `ANTHROPIC_API_KEY` **and** `AADA_CHAT=1` in
  Render's Environment — and only once Eric says so.
* Eric's working answer for now is to ask Claude Code directly, which reads the
  local copy of the same exports — no key, no per-question bill.

### Deferral clones are counted, as their own applications
Slate's team (2026-10-12): when an accepted student defers, the application is
**cloned** — the original stays on file and a new, already-admitted application
opens for the new term, with a fresh start date. On the 12 Oct export that was
23 of FY 2026/27's 24 admits (originals: 20 in FY 2025/26, 3 earlier).

**Decision (Eric, 2026-10-12): count both.** Every application is its own
application — someone can genuinely apply for one year and again for another,
and a deferred student holds a real, active application for the new term. So
FY 2026/27 shows those 23 as admits, and their originals still count in the year
they started. (Excluding them was built first, then reverted the same day.)

`db.mark_clones` still sets `is_clone` — same person, earlier admitted
application, and either Slate's "Deferred Applicant" flag or admitted with no
completed date and started and submitted the same day — so a clone can be
identified or filtered later. It excludes nothing. Slate's flag alone missed
two clones (014479613, 228498856); the same-day test keeps a genuine
re-application (155027697) out of the clone set.

**Not the same thing as term-change duplicates.** When Slate relabels an
existing application's term (Fall 2026 → January 2027 on deferral), the dedup
key (Global ID + term + start date) sees a new record and keeps the stale one
too: the SAME application counted twice. 145 such copies as of 2026-10-12,
inflating FY 2025/26 (8,635 started vs 8,501; 365 admitted vs 352). **Fixed
2026-10-12** (Eric: "if only the term changes, we just UPDATE the entry"):
`db.merge_relabelled` runs after every upload. A row from an older upload whose
Global ID + start date now appear in the latest upload under a different term
is folded into the new row (stages MAX'd, pings moved, stale row deleted).
Existing copies are cleaned once on connect (`_merge_relabelled_existing`).
Duplicates inside one file are never merged, so the canonical 8,436 holds.

The 2026-10 layout (`FT_2026_10`) maps `deferred` and the three stage dates
(`aud_req_date`, `aud_comp_date`, `admitted_date`). All six FT stages are now
in `Program.stage_dates`, so every stage is compared year over year. Audition
Requested Date has gaps (about 30% missing in FY 2026/27, 14% in FY 2025/26).
Eric chose to show it with a warning (2026-10-12): `Program.stage_date_notes`
puts a ⚠ on the stage, and its YoY columns compare dated-vs-dated (only people
with the date, on both sides), while the main count stays the flag headcount.
Rows only seen in exports before 2026-10 have no stage dates, so upload a
current full export before reading these comparisons.

**Walk-in fallback (2026-10-16).** Eric: applicants with no Audition Requested
Date are mostly walk-in auditions, so their submitted date stands in, for both
years (`programs.AUD_REQ_DATE_SQL`; `stage_dates` values are SQL expressions).
That closes most of the gap (FY 2026/27: 92 of 94 dated). The ⚠ popover states
the assumption; the "N dated" line only appears while some rows still have
neither date.

**Cost YoY (2026-10-20).** Overview cost card has a "vs last year · same
point" block (`metrics.cost_yoy`): paid spend and cost per stage, blended and
per paid channel, first touch, people dated as in `yoy_funnel`. Eric picked
option 2: this year's partial month counts as uploaded; last year's matching
month is scaled by days (e.g. 16/31 of Oct 2025, from the spend export's own
end date) and marked as an estimate. A platform without spend in both years is
listed as left out, never shown as $0. Stage chips toggle rows in place.

**Meta totals row (2026-10-22).** Meta's raw report can open with a totals
row (no month, whole period) equal to all monthly rows; it was stored as
undated spend and doubled Meta, and the cost card's headline (which includes
undated spend) disagreed with the YoY box (which does not). `parse_meta` now
skips a monthless row when the file is split by month, takes the LATEST
"Reporting ends", a dated upload clears that platform's undated rows, and a
migration drops undated spend beside dated spend. WhatsApp maps to Other Meta (until 2026-12-09; now its own sub-source).

**Saved upload files (2026-10-16).** Every file that loads is kept next to the
DB (`/var/data/uploads/<sha256>` on Render) and indexed in `stored_files`
(`app/filestore.py`). Data page → "Saved files": Download, or Delete (removes
only the copy; the data stays). Delete refuses cross-site POSTs. Uploads from
before this date were not kept.

**Deferral filter** (`deferral=exclude|only`, "Deferral copies" in Add filter)
hides or isolates `is_clone` rows. Shown only when the program has copies.
It matters: in FY 2026/27 (to 12 Oct) 23 of the 24 admitted are deferral
copies; with them hidden, Admitted is 1 vs 11 last year.
"Enrolled Date" is picked up automatically by `enrolled_index`, which moves
Enrolled from 105 to 107 (two people with an enrolled date later deferred or
withdrew).

**UTM rules, ChatGPT Ads, Referral Info fallback (2026-12-09, Eric).**
- New UTM rules live in `app/rules.py`, which runs BEFORE the vendored engine
  (golden rule 2: `analysis_engine.py` is never edited). wa+paid → Meta >
  WhatsApp; th+paid → Meta > Threads; scoir → Partner > Scoir; gemini /
  "Google Gemini" → AI Referral > Gemini; blank+paid+FT_started_app → Meta >
  Untagged; blank+cpc → Unresolved > "Broken paid tag (no source)" (never
  guessed); Chrome Extension:omnibox → dropped (= No UTM); chatgpt + cpc/paid/ppc
  → ChatGPT Ads. AI Referral is now "AI Referral (ChatGPT, Gemini etc.)".
- `CLASSIFY_VERSION` in rules.py: bump it with any rule change. `db._migrate`
  → `derived.upgrade` then re-runs classify over stored pings, rebuilds derived
  pings and the review queue, once (state in `app_state`).
- `app/derived.py` reads Referral Info (now stored in `applicants.referral_info`)
  and the referrer log. ChatGPT Ads = `oppref=` or `campaign_id=cmpn_` in either,
  for everyone (unioned). Fallbacks (gclid/gbraid/wbraid/gad_source/_gl _gcl_aw|dc
  → Google > Click ID; fbclid or utm_id/utm_content 1202… → Meta > Click ID;
  linktr.ee → Organic Social > Linktree; doubao.com → AI > Doubao;
  scholarshipscorner.website → Partner; utm_id 97758_v0_s00_e0_tv0 → Unresolved
  > Flagged for review) apply ONLY to applications with no UTM ping or only
  Unresolved ones. Referrer-domain rules beat click IDs on a line (Instagram
  adds fbclid to bio links). Results are rows in `pings` with `origin`
  'refinfo'/'reflog', rebuilt after every upload.
- First start after deploy backfills Referral Info from the newest saved
  Full-Time file (~4 s), so no re-upload was needed.
- ChatGPT Ads spend: upload type "Media spend — ChatGPT Ads" (platform
  `openai`, `spend.parse_openai`). Written before any real export existed:
  columns found by name (Spend / Amount spent / Cost required; Date/Day/Month,
  Campaign, Clicks, Impressions optional). Check it on the first real file.
- Meta spend placements whatsapp / threads now land on the WhatsApp / Threads
  sub-sources (were Other Meta).
- Effect, FY 2026/27 Full-Time on the 9 Dec export: No UTM 280 → 248,
  Unresolved 34 → 2 (first touch), Meta 504 → 543 first touch, ChatGPT Ads 17
  application rows (16 people, started 26 Sep – 9 Dec).

## Analytical decisions worth not re-litigating

- **Fiscal year is 1 Sept → 31 Aug**, and a date filter on app start date is
  applied **by default** to the newest year with data. Without it the app
  silently mixed intake years. "All time" is one click away, so it's a starting
  point rather than a hidden filter.
- **Three attribution lenses, as a user-facing toggle**: first touch (what
  found them), last touch (what touched them last — *not* reliably "what closed
  them", see the caveat below), any touch (everything they
  touched). First and last each put a person in exactly one channel and
  therefore **sum**; any touch overlaps and its blended figure comes from a
  **set union**, never a column sum. The disagreement between lenses is the
  point — on current data Meta costs $11.4k per admit on first touch but
  $24.7k on last, i.e. it starts conversations far better than it finishes
  them, while Google is steady across both.
- **One channel, one colour, everywhere.** `taxonomy.channel_slot` is the
  single source of truth, shared by every chart via `AADA_CHANNEL_COLOURS`.
  Charts used to assign hues by position within whatever was on screen, so
  ticking one extra series repainted the rest — Meta was green in one section
  and orange in the donut. There are 13 channels and 8 validated hues: the 8
  slots are reserved for the 8 that carry volume, and the tail draws in neutral
  grey rather than wrapping (which would make Spotify wear Meta's green).
  A sub-source deliberately shares its parent's slot, drawn desaturated and
  dotted — that is the one intended kind of colour sharing.
- **Spend maps to channels with no mapping table.** Google's `Campaign type` and
  Meta's `Platform` land directly on the app's existing sub-sources. Google's
  `utm_campaign` values are hand-made codes that do *not* match its campaign
  names — a campaign-level join would need a hand-maintained mapping, which is
  exactly what rolling up by campaign type avoids.
- **Spend uploads replace, they don't accumulate.** Each upload wipes and
  rewrites the months it covers, because platforms revise figures after the
  fact. Months not in the file are untouched.
- **Winter and Spring are the same intake.** AADA is renaming the January
  intake, and Slate's Aug 2026 export carries both spellings at once
  ("Winter 2026 (January 2026)" and "January 2027 (Spring)").
  `programs.canonical_term` collapses them to the new naming at ingest, and
  `db._migrate_terms` rewrites rows stored under the old label — term is part
  of the applicant dedup key, so two spellings would mean two filter options
  and duplicate people.
- **Enrolled is derived here, not by the vendored engine** — read from Most
  Recent Decision until Slate ships a dedicated column, which the code will pick
  up automatically when it appears.

## Known caveats, surfaced in the UI

- **Enrolled is thin**: 16 people, all one term. Slate only flips the flag at
  matriculation, so cost-per-enrolled is a maturing cohort, not a rate.
- **Cost blends three different dates** and doesn't reconcile them: platform
  spend month, app start date (the filter), and ping timestamps (channel
  credit, unbounded). On current data they line up closely — median gap between
  first ping and app start is 0 days — but that's a property of this data, not a
  guarantee.
- **Last touch is NOT "what closed them."** Retargeting keeps serving ads after
  someone converts unless the ad account excludes converters, and most don't.
  On this data **32% of submitted applicants get tagged again afterwards**
  (median 44 days later), and of admits whose last touch was paid, **91% of
  those touches landed after they had already submitted**. It is overwhelmingly
  Google PMax (6,260 of 6,559 post-submission paid pings); Meta barely does it
  (10.9% vs PMax's 52.8%), which is itself a finding — PMax is spending half its
  impressions on people who already applied. Surfaced as "Touches after they'd
  already applied" on UTM detail, and called out in the Last-touch toggle note.
  **Read paid and organic differently there:** on an organic channel a
  post-submission touch is the applicant choosing to come back (Google Organic
  is 58%, higher than Paid) — normal, not waste.
- **Paid channels only.** Organic, email, and direct mail carry real cost no ad
  platform exports. They show a dash, never `$0`.
- **Date filter honours whole months** for spend. A range inside one month counts
  that month entire; splitting it would be inventing daily figures.
- **August spend is missing** from the current files (Sept–Jul only) while the
  fiscal year runs through August.

## Mistakes already made once — don't repeat

- **`[hidden]` can be silently defeated by a class's own `display` rule.**
  `.uploading` and `.filelist` (both from the multi-upload commit) declared
  `display` unconditionally; a browser's `[hidden]{display:none}` default has
  the same specificity as a single class, and author CSS loads after the
  browser's own stylesheet — so the class won every time, and the "Importing…"
  spinner showed from first paint regardless of the attribute. Fixed with one
  global `[hidden]{display:none!important}` rule near the top of `app.css`
  rather than patching the two classes, since the same mistake is easy to make
  again in a future class.
- **Summing any-touch rows for a blended cost.** Produced a cost-per-admit 44%
  too cheap ($1,122 vs the correct $1,988) and looked entirely plausible. Fixed
  with a set union; there is a test asserting the union is genuinely smaller than
  the sum on real data, so it can't quietly become a no-op.
- **Inferring a default from `|tojson` key order.** Jinja sorts dict keys, so
  "the last key" was alphabetical, not the funnel's last stage — it inverted
  every URL. Defaults are now passed explicitly.
- **A `<p>` nested inside a `<p>`** silently hoisted a hover popover into the
  page as visible body text. `tip()` emits `<p>`; don't wrap it in one.
- **Two servers bound to port 8123**, with a stale one answering and producing
  phantom 500s. Kill by port, not by process name.

## Growth-only invariant

Every export should be a **superset** of the last one — more people, never
fewer. `ingest._check_term_shrinkage` enforces this at term granularity: before
a file is stored, it compares the file's per-term row counts against what the
database already holds, and warns (does not block — uploads never delete)
whenever a term comes back smaller. This exists because the 2026-08-03 Slate
pull silently dropped 1,326 of 1,334 Winter 2026 rows. Checked and ruled out
the Winter->Spring rename as the cause: those 1,335 Global IDs are absent from
the new file under *any* term name, and the rename visibly applied to 2027
(which grew 14 -> 44), not 2026. So it is a narrower report
filter on Slate's side, not data loss, but nothing would have surfaced it
without this check.

## Still open

- **Spend from TikTok, ChatGPT (Paid) and Microsoft Ads** is coming (Eric,
  2026-09-23; files not supplied yet). Channel-side: `TikTok` and
  `AI Referral (ChatGPT etc.)` already exist in `taxonomy.py`, but both sit
  past `PALETTE_SLOTS` (8) and draw grey, and neither is currently treated as
  paid. There is **no Microsoft/Bing paid channel at all** — `Bing` exists only
  as a sub-source of `Organic/Other Search`. Each platform also needs its own
  parser in `spend.py`. Adding paid channels means revisiting the 8-slot
  palette, so decide colours and paid/organic classification together.
- Summer media spend (Eric will supply separately; the uploader already accepts a
  program per file).
- Cohorting spend to each person's first-touch month, which would fix the
  date-blending caveat for deeper stages. Real work; only worth it if
  cost-per-admit/enrolled becomes a decision-grade number.
- No xlsx/pdf export of the current view.
- Direct-mail cost has no source file — would need manual entry.
