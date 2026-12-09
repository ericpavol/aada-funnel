"""SQLite storage. One row per applicant per program, one row per ping.

Dedup contract (this is the whole point of persisting):
  * applicants  UNIQUE(program, global_id, term, started_date, dedup_seq)
    -- re-uploading an overlapping export updates the existing record instead
    of creating a second one.
  * pings       UNIQUE(applicant_id, ts, seq, source, medium, campaign, content)
    -- the same ping arriving in two exports is stored once.
Empty strings are used instead of NULL in those key columns because SQLite
treats NULLs as distinct in a UNIQUE index, which would defeat the dedup.

Why the applicant key is composite rather than just global_id: the real Slate
exports repeat Global IDs (29 of them in the Full-Time sample, 15 in Summer),
usually as one row with a term plus one row with a blank term. The canonical
engine counts ROWS, so collapsing on global_id alone would report 8,403 instead
of the documented 8,436 and quietly discard 33 records. Adding term +
started_date makes the key unique across every row of both sample files while
staying stable between exports, since neither field changes once an application
exists. `dedup_seq` is a safety net: if a future export ever does collide on all
three, the second row gets seq=1 rather than being silently dropped.

Funnel stage flags are stored, not re-derived at query time, and they are
MONOTONIC: an upsert can only ever advance a stage from 0 -> 1. Funnel stages
are cumulative achievements, so this makes ingestion order-independent -- a
stale export uploaded after a fresh one cannot walk someone back out of
"Admitted".
"""
import os
import sqlite3

DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "funnel.db")

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- Original upload files kept for download (app/filestore.py). The bytes live
-- on disk, named by sha256; this table is the index.
CREATE TABLE IF NOT EXISTS stored_files (
    id        INTEGER PRIMARY KEY,
    sha256    TEXT NOT NULL UNIQUE,
    filename  TEXT NOT NULL,
    kind      TEXT NOT NULL DEFAULT '',
    size      INTEGER NOT NULL DEFAULT 0,
    saved_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS uploads (
    id                 INTEGER PRIMARY KEY,
    program            TEXT NOT NULL CHECK (program IN ('ft','summer')),
    filename           TEXT NOT NULL,
    sha256             TEXT NOT NULL,
    uploaded_at        TEXT NOT NULL,
    row_count          INTEGER NOT NULL DEFAULT 0,
    applicants_new     INTEGER NOT NULL DEFAULT 0,
    applicants_updated INTEGER NOT NULL DEFAULT 0,
    pings_new          INTEGER NOT NULL DEFAULT 0,
    pings_duplicate    INTEGER NOT NULL DEFAULT 0,
    notes              TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS applicants (
    id              INTEGER PRIMARY KEY,
    program         TEXT NOT NULL,
    global_id       TEXT NOT NULL,
    term            TEXT NOT NULL DEFAULT '',
    country         TEXT NOT NULL DEFAULT '',
    region          TEXT NOT NULL DEFAULT '',
    city            TEXT NOT NULL DEFAULT '',
    postal          TEXT NOT NULL DEFAULT '',
    age             INTEGER,
    emphasis        TEXT NOT NULL DEFAULT '',
    -- 'AOS' / 'BFA', derived from emphasis at ingest (Full-Time only).
    degree          TEXT NOT NULL DEFAULT '',
    -- '3-year' / '4-year', blank for everyone who is not a BFA applicant.
    bfa_pathway     TEXT NOT NULL DEFAULT '',
    -- First day of the term's start month, derived from `term`. The earliest
    -- anyone on that term can be enrolled -- see programs.term_start.
    term_start      TEXT NOT NULL DEFAULT '',
    -- Slate's "Deferred Applicant" marker (2026-10 export on).
    deferred        INTEGER NOT NULL DEFAULT 0,
    -- 1 = a deferral clone: Slate copies an accepted application when the
    -- student defers, so the same person shows up again as a brand-new,
    -- already-admitted start. Derived, never imported -- see _mark_clones.
    is_clone        INTEGER NOT NULL DEFAULT 0,
    decision        TEXT NOT NULL DEFAULT '',
    app_status      TEXT NOT NULL DEFAULT '',
    started_date    TEXT NOT NULL DEFAULT '',
    submitted_date  TEXT NOT NULL DEFAULT '',
    completed_date  TEXT NOT NULL DEFAULT '',
    -- Per-stage dates (2026-10 export on). Blank on rows only ever seen in an
    -- older export, and blank for some flagged rows even in new ones -- see
    -- Program.stage_date_notes.
    aud_req_date    TEXT NOT NULL DEFAULT '',
    aud_comp_date   TEXT NOT NULL DEFAULT '',
    admitted_date   TEXT NOT NULL DEFAULT '',
    st_started      INTEGER NOT NULL DEFAULT 0,
    st_submitted    INTEGER NOT NULL DEFAULT 0,
    st_aud_req      INTEGER NOT NULL DEFAULT 0,
    st_aud_comp     INTEGER NOT NULL DEFAULT 0,
    st_admitted     INTEGER NOT NULL DEFAULT 0,
    st_accepted     INTEGER NOT NULL DEFAULT 0,
    st_enrolled     INTEGER NOT NULL DEFAULT 0,
    dedup_seq       INTEGER NOT NULL DEFAULT 0,
    first_upload_id INTEGER REFERENCES uploads(id),
    last_upload_id  INTEGER REFERENCES uploads(id),
    UNIQUE (program, global_id, term, started_date, dedup_seq)
);
CREATE INDEX IF NOT EXISTS ix_app_gid ON applicants(program, global_id);
CREATE INDEX IF NOT EXISTS ix_app_program ON applicants(program);
CREATE INDEX IF NOT EXISTS ix_app_term    ON applicants(program, term);
CREATE INDEX IF NOT EXISTS ix_app_started ON applicants(program, started_date);

CREATE TABLE IF NOT EXISTS spend_uploads (
    id           INTEGER PRIMARY KEY,
    program      TEXT NOT NULL,
    platform     TEXT NOT NULL,
    filename     TEXT NOT NULL,
    sha256       TEXT NOT NULL DEFAULT '',
    period_start TEXT NOT NULL DEFAULT '',
    period_end   TEXT NOT NULL DEFAULT '',
    row_count    INTEGER NOT NULL DEFAULT 0,
    total_cost   REAL NOT NULL DEFAULT 0,
    uploaded_at  TEXT NOT NULL
);

-- Media spend, already resolved onto the app's own channel taxonomy at ingest.
--
-- Re-uploading REPLACES the months it covers rather than merging. Spend is a
-- restatement of a period, not an event log: platforms revise figures after the
-- fact (invalid-click credits, late conversions), so a monotonic merge like the
-- one applicants use would freeze the first number ever seen. `campaign` and
-- `ad_id` are kept raw so the Meta ad-id coverage check has something to join
-- on, and so campaign-level detail stays possible without a re-upload.
CREATE TABLE IF NOT EXISTS spend (
    id          INTEGER PRIMARY KEY,
    program     TEXT NOT NULL,
    platform    TEXT NOT NULL,
    month       TEXT NOT NULL DEFAULT '',   -- 'YYYY-MM'
    channel     TEXT NOT NULL DEFAULT '',
    sub_source  TEXT NOT NULL DEFAULT '',
    campaign    TEXT NOT NULL DEFAULT '',
    ad_id       TEXT NOT NULL DEFAULT '',
    cost        REAL NOT NULL DEFAULT 0,
    clicks      INTEGER NOT NULL DEFAULT 0,
    impressions INTEGER NOT NULL DEFAULT 0,
    upload_id   INTEGER REFERENCES spend_uploads(id),
    UNIQUE (program, platform, month, campaign, ad_id, sub_source)
);
CREATE INDEX IF NOT EXISTS ix_spend_scope ON spend(program, month);
CREATE INDEX IF NOT EXISTS ix_spend_chan  ON spend(program, channel, sub_source);

CREATE TABLE IF NOT EXISTS pings (
    id           INTEGER PRIMARY KEY,
    applicant_id INTEGER NOT NULL REFERENCES applicants(id) ON DELETE CASCADE,
    ts           TEXT NOT NULL DEFAULT '',
    seq          INTEGER NOT NULL DEFAULT 0,
    source       TEXT NOT NULL DEFAULT '',
    medium       TEXT NOT NULL DEFAULT '',
    campaign     TEXT NOT NULL DEFAULT '',
    content      TEXT NOT NULL DEFAULT '',
    channel      TEXT NOT NULL DEFAULT '',
    sub_source   TEXT NOT NULL DEFAULT '',
    -- '' = a real UTM touch from Slate's UTM columns. 'refinfo' / 'reflog' =
    -- found in landing-page URLs by derived.derive_pings, rebuilt every upload.
    origin       TEXT NOT NULL DEFAULT '',
    UNIQUE (applicant_id, ts, seq, source, medium, campaign, content)
);
CREATE INDEX IF NOT EXISTS ix_ping_app     ON pings(applicant_id);
CREATE INDEX IF NOT EXISTS ix_ping_channel ON pings(channel, sub_source);

-- ---------------------------------------------------------------------------
-- Slate native "referrer" ping log (DATA_SCHEMA.md's third export). One row per
-- PAGE VIEW, keyed on the person rather than an application, because the export
-- carries no term -- so it joins to `applicants` on global_id and is deliberately
-- program-agnostic. Kept in its own tables rather than folded into `pings`: the
-- grain is different (page views, not UTM touches) and the numbers must never
-- silently mix into the validated funnel figures.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ref_uploads (
    id              INTEGER PRIMARY KEY,
    filename        TEXT NOT NULL,
    sha256          TEXT NOT NULL,
    uploaded_at     TEXT NOT NULL,
    row_count       INTEGER NOT NULL DEFAULT 0,
    pings_new       INTEGER NOT NULL DEFAULT 0,
    pings_duplicate INTEGER NOT NULL DEFAULT 0,
    people          INTEGER NOT NULL DEFAULT 0,
    notes           TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS ref_pings (
    id        INTEGER PRIMARY KEY,
    global_id TEXT NOT NULL,
    ts        TEXT NOT NULL DEFAULT '',
    duration  INTEGER,
    referrer  TEXT NOT NULL DEFAULT '',
    domain    TEXT NOT NULL DEFAULT '',
    internal  INTEGER NOT NULL DEFAULT 0,   -- referrer is our own site
    url       TEXT NOT NULL DEFAULT '',
    source    TEXT NOT NULL DEFAULT '',
    medium    TEXT NOT NULL DEFAULT '',
    campaign  TEXT NOT NULL DEFAULT '',
    content   TEXT NOT NULL DEFAULT '',
    term      TEXT NOT NULL DEFAULT '',
    has_utm   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (global_id, ts, referrer, url)
);
CREATE INDEX IF NOT EXISTS ix_ref_gid    ON ref_pings(global_id);
CREATE INDEX IF NOT EXISTS ix_ref_domain ON ref_pings(domain);
CREATE INDEX IF NOT EXISTS ix_ref_utm    ON ref_pings(has_utm);

-- Source/medium combos that fell through every classification rule, so a new
-- network (Snapchat, etc.) is reported instead of silently pooling into
-- "Unresolved/Other".
-- Small key/value store for one-off upgrades (derived.upgrade).
CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS unknown_utms (
    id              INTEGER PRIMARY KEY,
    source          TEXT NOT NULL DEFAULT '',
    medium          TEXT NOT NULL DEFAULT '',
    campaign        TEXT NOT NULL DEFAULT '',
    ping_count      INTEGER NOT NULL DEFAULT 0,
    applicant_count INTEGER NOT NULL DEFAULT 0,
    first_upload_id INTEGER REFERENCES uploads(id),
    last_seen_at    TEXT NOT NULL DEFAULT '',
    acknowledged    INTEGER NOT NULL DEFAULT 0,
    UNIQUE (source, medium, campaign)
);
"""


def connect(path=None):
    path = path or DEFAULT_DB
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn, path)
    return conn


# Stage columns added after the first release. CREATE TABLE IF NOT EXISTS does
# nothing to a table that already exists, so an existing funnel.db would keep
# the old shape and every insert would fail on the unknown column.
_ADDED_COLUMNS = [
    ("applicants", "st_enrolled", "INTEGER NOT NULL DEFAULT 0"),
    ("applicants", "degree", "TEXT NOT NULL DEFAULT ''"),
    ("applicants", "bfa_pathway", "TEXT NOT NULL DEFAULT ''"),
    ("applicants", "term_start", "TEXT NOT NULL DEFAULT ''"),
    ("applicants", "deferred", "INTEGER NOT NULL DEFAULT 0"),
    ("applicants", "is_clone", "INTEGER NOT NULL DEFAULT 0"),
    ("applicants", "aud_req_date", "TEXT NOT NULL DEFAULT ''"),
    ("applicants", "aud_comp_date", "TEXT NOT NULL DEFAULT ''"),
    ("applicants", "admitted_date", "TEXT NOT NULL DEFAULT ''"),
    # Slate's "Referral Info" (landing-page URL history), read by derived.py.
    ("applicants", "referral_info", "TEXT NOT NULL DEFAULT ''"),
    ("pings", "origin", "TEXT NOT NULL DEFAULT ''"),
]


def _migrate(conn, path=None):
    for table, col, decl in _ADDED_COLUMNS:
        have = {r["name"] for r in conn.execute("PRAGMA table_info(%s)" % table)}
        if col not in have:
            conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, decl))
    _migrate_terms(conn)
    _migrate_emphasis(conn)
    _backfill_degree(conn)
    _backfill_term_start(conn)
    _merge_relabelled_existing(conn)
    _drop_undated_spend_beside_dated(conn)
    mark_clones(conn)
    conn.commit()
    # Last: re-applies the UTM rules to stored pings when they changed.
    from . import derived
    derived.upgrade(conn, path)


def _drop_undated_spend_beside_dated(conn):
    """Remove undated spend for any platform that also has monthly spend.

    Those rows came from Meta's totals row (see spend.parse_meta), which
    repeats the monthly rows and so doubled spend. A platform uploaded ONLY
    without months keeps its undated rows -- that is all it has.
    """
    conn.execute(
        "DELETE FROM spend WHERE month = '' AND EXISTS (SELECT 1 FROM spend d"
        " WHERE d.program = spend.program AND d.platform = spend.platform"
        " AND d.month <> '')")


def _migrate_emphasis(conn):
    """Collapse rows stored under an older spelling of the same programme.

    Unlike term, emphasis is NOT part of the applicant dedup key, so this is a
    plain UPDATE with no risk of a UNIQUE collision. Runs on every connect and
    is a no-op once nothing is left to rename.
    """
    from . import programs
    rows = conn.execute(
        "SELECT DISTINCT emphasis FROM applicants WHERE emphasis <> ''").fetchall()
    for r in rows:
        old, new = r["emphasis"], programs.canonical_emphasis(r["emphasis"])
        if new != old:
            conn.execute("UPDATE applicants SET emphasis=? WHERE emphasis=?",
                         (new, old))


_STAGE_COLS = ("st_started", "st_submitted", "st_aud_req", "st_aud_comp",
               "st_admitted", "st_accepted", "st_enrolled",
               # Dates too: MAX keeps a date over a blank. Two different dates
               # for one application do not happen (same Slate record).
               "aud_req_date", "aud_comp_date", "admitted_date")


def merge_relabelled(conn, program_key, upload_id):
    """Fold an application whose TERM changed between exports back into one row.

    An applicant row is keyed on Global ID + term + start date, so when Slate
    relabels an existing application's term (Fall 2026 -> January 2027 on a
    deferral) the next upload no longer matches it, inserts a "new" row, and the
    old one lingers: one application counted twice (145 copies by 2026-10-12).

    Rule (Eric, 2026-10-12): same person, same start date, only the term
    changed = an UPDATE to that application. Merged here, after the upload:

      stale row S  -- not in this upload (last_upload_id < upload_id)
      fresh row T  -- in this upload, same Global ID and start date, other term
      and no row in this upload still carries S's term for that person/date.

    S's stage flags fold into T (monotonic MAX), its pings move to T (exact
    duplicates dropped), and S is deleted. Rows that BOTH arrive in one file
    are never merged: Slate exports some people twice in a single file (one row
    with a term, one blank), and the reference analysis counts those as two.
    Returns how many rows were merged away.
    """
    merged = 0
    stale = conn.execute("""
        SELECT s.id, s.global_id, s.started_date, s.term FROM applicants s
         WHERE s.program = ? AND s.started_date <> '' AND s.last_upload_id < ?
           AND EXISTS (SELECT 1 FROM applicants t
                        WHERE t.program = s.program AND t.global_id = s.global_id
                          AND t.started_date = s.started_date AND t.term <> s.term
                          AND t.last_upload_id = ?)
           AND NOT EXISTS (SELECT 1 FROM applicants u
                        WHERE u.program = s.program AND u.global_id = s.global_id
                          AND u.started_date = s.started_date AND u.term = s.term
                          AND u.last_upload_id = ?)
         ORDER BY s.id""", (program_key, upload_id, upload_id, upload_id)).fetchall()
    taken = set()
    for s in stale:
        cands = conn.execute("""
            SELECT id, term FROM applicants
             WHERE program = ? AND global_id = ? AND started_date = ?
               AND term <> ? AND last_upload_id = ?
             ORDER BY (term = '') , id""",
            (program_key, s["global_id"], s["started_date"], s["term"], upload_id)).fetchall()
        target = next((c["id"] for c in cands if c["id"] not in taken), None)
        if target is None:
            continue
        taken.add(target)
        sets = ", ".join("%s = MAX(%s, (SELECT %s FROM applicants WHERE id = ?))" % (c, c, c)
                         for c in _STAGE_COLS)
        conn.execute("UPDATE applicants SET %s, first_upload_id = MIN(first_upload_id,"
                     " (SELECT first_upload_id FROM applicants WHERE id = ?)) WHERE id = ?"
                     % sets, [s["id"]] * len(_STAGE_COLS) + [s["id"], target])
        conn.execute("UPDATE OR IGNORE pings SET applicant_id = ? WHERE applicant_id = ?",
                     (target, s["id"]))
        conn.execute("DELETE FROM pings WHERE applicant_id = ?", (s["id"],))
        conn.execute("DELETE FROM applicants WHERE id = ?", (s["id"],))
        merged += 1
    return merged


def _merge_relabelled_existing(conn):
    """Clean up copies left before merge_relabelled existed, against each
    program's latest upload. Idempotent: a no-op once nothing is left."""
    for r in conn.execute("SELECT program, MAX(id) AS u FROM uploads GROUP BY program").fetchall():
        merge_relabelled(conn, r["program"], r["u"])


def mark_clones(conn):
    """Flag deferral clones so every count can leave them out.

    Slate (confirmed by their team, 2026-10-12): when an accepted student
    defers, the application is CLONED -- the original stays on file for its
    cycle and a new, already-admitted application is opened for the new term.
    The clone carries a fresh start date, so left alone it counts as a new
    applicant this year and inflates Started, Submitted and Admitted.

    A row is a clone when the same person has an EARLIER-started row that was
    also admitted, and either Slate marks it "Deferred Applicant" or it is
    admitted with no completed date AND was started and submitted the same day
    (Slate creates the copy in one step). Each test guards a real case: ~7% of
    genuine admits lack a completed date, and a student accepted for one term
    can genuinely apply again later (155027697: accepted Fall 2025, applied for
    January 2026 six weeks later, enrolled) -- that second application took
    weeks to submit, so the same-day test keeps it.
    Slate's own Deferred flag is not enough either -- it missed at least one
    clone (014479613) in the first export that carried it.

    Recomputed from scratch on every connect and after every upload.

    NOT used to exclude anything (Eric, 2026-10-12): every application counts
    as its own application, clones included -- a deferred student holds a real,
    active application for the new term. The marker is kept so a clone can be
    identified or filtered later without re-deriving the rule.
    """
    conn.execute("UPDATE applicants SET is_clone = 0 WHERE is_clone <> 0")
    conn.execute("""
        UPDATE applicants SET is_clone = 1
         WHERE st_admitted = 1
           AND (deferred = 1
                OR (completed_date = ''
                    AND submitted_date <> ''
                    AND submitted_date = substr(started_date, 1, 10)))
           AND EXISTS (SELECT 1 FROM applicants o
                        WHERE o.program = applicants.program
                          AND o.global_id = applicants.global_id
                          AND o.id <> applicants.id
                          AND o.st_admitted = 1
                          AND o.started_date <> ''
                          AND o.started_date < applicants.started_date)""")


def _backfill_term_start(conn):
    """Derive term_start for rows stored before the column existed, and keep it
    in step if a term label is rewritten (the Winter -> Spring migration).
    Pure function of `term`, so it costs one UPDATE per distinct term and is a
    no-op once everything matches."""
    from . import programs
    for r in conn.execute("SELECT DISTINCT term, term_start FROM applicants").fetchall():
        want = programs.term_start(r["term"])
        if want != r["term_start"]:
            conn.execute("UPDATE applicants SET term_start=? WHERE term=? AND term_start=?",
                         (want, r["term"], r["term_start"]))


def _backfill_degree(conn):
    """Derive `degree` for rows ingested before the column existed.

    Degree is a pure function of emphasis, which is already stored, so old rows
    can be filled in without re-uploading anything. Only touches rows that have
    an emphasis but no degree, so it costs nothing once it has run and it never
    overwrites a value ingest wrote.
    """
    from . import programs
    rows = conn.execute(
        "SELECT DISTINCT program, emphasis FROM applicants"
        " WHERE emphasis <> '' AND degree = ''").fetchall()
    for r in rows:
        prog = programs.PROGRAMS.get(r["program"])
        if prog is None or not prog.has_degree:
            continue
        conn.execute(
            "UPDATE applicants SET degree=? WHERE program=? AND emphasis=? AND degree=''",
            (programs.degree_of(r["emphasis"]), r["program"], r["emphasis"]))


def _migrate_terms(conn):
    """Rewrite term labels stored before the Winter -> Spring rename.

    Terms are part of the applicant dedup key, so leaving old rows under
    "Winter 2026 (January 2026)" while new uploads arrive as
    "January 2026 (Spring)" would make the same person import twice. Runs on
    every connect; it is a no-op once there is nothing left to rename.
    """
    from . import programs
    rows = conn.execute(
        "SELECT DISTINCT term FROM applicants WHERE term <> ''").fetchall()
    for r in rows:
        old = r["term"]
        new = programs.canonical_term(old)
        if new == old:
            continue
        # A row may already exist under the canonical label (same person, both
        # spellings). Merging those properly means honouring the monotonic
        # stage rule, so hand them to the existing upsert path rather than
        # blindly renaming into a UNIQUE collision.
        try:
            conn.execute("UPDATE applicants SET term=? WHERE term=?", (new, old))
        except sqlite3.IntegrityError:
            conn.execute(
                "UPDATE OR IGNORE applicants SET term=? WHERE term=?", (new, old))


def reset(conn):
    """Drop all ingested data (keeps the schema). Used by tests."""
    conn.executescript(
        "DELETE FROM pings; DELETE FROM applicants; "
        "DELETE FROM spend; DELETE FROM spend_uploads; "
        "DELETE FROM unknown_utms; DELETE FROM uploads; "
        "DELETE FROM ref_pings; DELETE FROM ref_uploads;"
    )
    conn.commit()
