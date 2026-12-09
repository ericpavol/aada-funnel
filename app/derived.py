"""Touches found in landing-page URLs rather than in Slate's UTM columns.

Added 2026-12-09 (Eric). Two jobs:

1. ChatGPT Ads. Our ChatGPT ads carry NO UTMs. A click lands on
   aada.edu/you-belong with OpenAI's own parameters -- `oppref` (OpenAI's click
   ID, like gclid/fbclid), `campaign_id=cmpn_...`, `ad_group_id`, `ad_id`. A
   person is touched by ChatGPT Ads when either of these holds:
     * their Referral Info (Ping Data Full-Time export, one block per
       application) has a line containing `oppref=` or `campaign_id=cmpn_`;
     * the referrer ping log (Referral Data - 2 Year export, stored in
       `ref_pings`) has a page view for their Global ID whose URL or referrer
       contains either marker.
   The two are unioned, so an ad click missing from Referral Info is still
   caught. This applies to EVERYONE, whatever else they touched.

2. Fallback for people with no usable UTM. Only when an application has no UTM
   ping at all, or only Unresolved ones, its Referral Info lines are read for:
     gclid / gbraid / wbraid / gad_source, or _gl with _gcl_aw / _gcl_dc
                                              -> Google (Paid) > Click ID (no UTM)
     fbclid, or utm_id / utm_content starting 1202 (a Meta ID)
                                              -> Meta > Click ID (no UTM)
     referrer linktr.ee                       -> Organic Social > Linktree
     referrer doubao.com                      -> AI Referral > Doubao
     referrer scholarshipscorner.website      -> Partner/Referral
     utm_id 97758_v0_s00_e0_tv0               -> Unresolved, flagged for review
   Referrer-domain rules beat click IDs on the same line: Instagram's in-app
   browser adds fbclid to bio links, and a Linktree visit is not a paid click.

The result is stored as ordinary rows in `pings` with `origin` set ('refinfo'
or 'reflog'), one per application x channel x sub-source at the earliest
matching time. Every chart then counts them with no special cases. They are
rebuilt from scratch after every upload (derive_pings), never edited by hand,
and never reclassified: classify() runs only on origin='' (real UTM) pings.
"""
import re
import threading
from urllib.parse import urlsplit, parse_qs

from .rules import classify, AI_REFERRAL, CHATGPT_ADS, CLASSIFY_VERSION
from . import taxonomy

_TS = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_OPENAI = re.compile(r"oppref=|campaign_id=cmpn_", re.I)
_GOOGLE_IDS = ("gclid", "gbraid", "wbraid", "gad_source")
FLAGGED_UTM_IDS = ("97758_v0_s00_e0_tv0",)

GOOGLE_PAID = "Google (Paid)"
META = "Meta Paid Social (IG/FB)"
CLICK_ID_SUB = "Click ID (no UTM)"


def parse_referral_info(text):
    """'ts | referrer | url' lines -> [(ts, referrer, url)]. Bad lines skipped."""
    out = []
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(" | ", 2)]
        if len(parts) != 3 or not _TS.match(parts[0]):
            continue
        out.append(tuple(parts))
    return out


def _params(url):
    """Query string -> {lowercase key: [values]}. Tolerates truncated URLs."""
    try:
        q = urlsplit(url or "").query
    except ValueError:
        return {}
    out = {}
    for k, vs in parse_qs(q, keep_blank_values=True).items():
        out.setdefault(k.lower(), []).extend(vs)
    return out


def _host(url):
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def chatgpt_ad(referrer, url):
    """-> (campaign_id, ad_id) when either side is a ChatGPT ad click, else None."""
    for side in (url, referrer):
        if side and _OPENAI.search(side):
            q = _params(side)
            return ((q.get("campaign_id") or [""])[0], (q.get("ad_id") or [""])[0])
    return None


def fallback_signal(referrer, url):
    """One Referral Info line -> (channel, sub, source, medium, campaign) or None.

    Referrer-domain rules first (see module docstring), then click IDs.
    """
    host = _host(referrer)
    if host == "linktr.ee" or host.endswith(".linktr.ee"):
        return ("Organic Social", "Linktree (Instagram bio)", "linktr.ee", "referral", "")
    if host == "doubao.com" or host.endswith(".doubao.com"):
        return (AI_REFERRAL, "Doubao", "doubao.com", "referral", "")
    if "scholarshipscorner.website" in host:
        return ("Partner/Referral", "Scholarships Corner",
                "scholarshipscorner.website", "referral", "")
    for side in (url, referrer):
        q = _params(side)
        if not q:
            continue
        for uid in q.get("utm_id", []):
            if uid in FLAGGED_UTM_IDS:
                return (taxonomy.UNRESOLVED, "Flagged for review", "utm_id", "", uid)
        if any(k in q for k in _GOOGLE_IDS) or any(
                "_gcl_aw" in v or "_gcl_dc" in v for v in q.get("_gl", [])):
            return (GOOGLE_PAID, CLICK_ID_SUB, "google", "click id (no utm)", "")
        meta_ids = q.get("utm_id", []) + q.get("utm_content", [])
        if "fbclid" in q or any(v.startswith("1202") for v in meta_ids):
            return (META, CLICK_ID_SUB, "meta", "click id (no utm)", "")
    return None


def derive_pings(conn, program_key="ft"):
    """Rebuild every derived ping for one program. Returns {origin: count}."""
    conn.execute("DELETE FROM pings WHERE origin <> '' AND applicant_id IN"
                 " (SELECT id FROM applicants WHERE program=?)", (program_key,))

    # Applications whose real UTM pings are all Unresolved (or absent).
    has_real = {r[0] for r in conn.execute(
        "SELECT DISTINCT p.applicant_id FROM pings p JOIN applicants a"
        " ON a.id = p.applicant_id WHERE a.program=? AND p.origin=''"
        " AND p.channel <> ?", (program_key, taxonomy.UNRESOLVED))}

    found = {}   # (applicant_id, channel, sub) -> ping dict, earliest wins

    def keep(aid, ts, origin, channel, sub, source, medium, campaign, content):
        k = (aid, channel, sub)
        old = found.get(k)
        if old is None or ts < old["ts"]:
            found[k] = {"applicant_id": aid, "ts": ts, "origin": origin,
                        "channel": channel, "sub_source": sub, "source": source,
                        "medium": medium, "campaign": campaign, "content": content}

    for a in conn.execute("SELECT id, referral_info FROM applicants WHERE program=?"
                          " AND referral_info <> ''", (program_key,)):
        for ts, ref, url in parse_referral_info(a["referral_info"]):
            ad = chatgpt_ad(ref, url)
            if ad:
                keep(a["id"], ts, "refinfo", CHATGPT_ADS, "", "chatgpt",
                     "ad click (oppref)", ad[0], ad[1])
                continue
            if a["id"] in has_real:
                continue
            sig = fallback_signal(ref, url)
            if sig:
                ch, sub, src, med, camp = sig
                keep(a["id"], ts, "refinfo", ch, sub, src, med, camp, "")

    # The referrer ping log is keyed on the person, not the application: a hit
    # marks every application that person has in this program.
    rows = conn.execute(
        "SELECT r.ts, r.referrer, r.url, a.id AS aid FROM ref_pings r"
        " JOIN applicants a ON a.global_id = r.global_id AND a.program = ?"
        " WHERE r.url LIKE '%oppref=%' OR r.url LIKE '%campaign_id=cmpn_%'"
        "    OR r.referrer LIKE '%oppref=%' OR r.referrer LIKE '%campaign_id=cmpn_%'",
        (program_key,)).fetchall()
    for r in rows:
        ad = chatgpt_ad(r["referrer"], r["url"])
        if ad and r["ts"]:
            keep(r["aid"], r["ts"], "reflog", CHATGPT_ADS, "", "chatgpt",
                 "ad click (oppref)", ad[0], ad[1])

    counts = {}
    for p in found.values():
        conn.execute(
            "INSERT OR IGNORE INTO pings (applicant_id, ts, seq, source, medium,"
            " campaign, content, channel, sub_source, origin)"
            " VALUES (?,?,0,?,?,?,?,?,?,?)",
            (p["applicant_id"], p["ts"], p["source"], p["medium"], p["campaign"],
             p["content"], p["channel"], p["sub_source"], p["origin"]))
        counts[p["origin"]] = counts.get(p["origin"], 0) + 1
    return counts


def reclassify(conn):
    """Re-run classify() over every real UTM ping. Returns how many changed.

    Pings that classify to no channel (e.g. Chrome's address bar) are removed,
    exactly as a fresh upload would never have stored them.
    """
    changed = dropped = 0
    rows = conn.execute("SELECT id, source, medium, campaign, channel, sub_source"
                        " FROM pings WHERE origin = ''").fetchall()
    for r in rows:
        ch, sub = classify(r["source"], r["medium"], r["campaign"])
        if ch is None:
            conn.execute("DELETE FROM pings WHERE id=?", (r["id"],))
            dropped += 1
        elif (ch, sub or "") != (r["channel"], r["sub_source"]):
            conn.execute("UPDATE pings SET channel=?, sub_source=? WHERE id=?",
                         (ch, sub or "", r["id"]))
            changed += 1
    return {"changed": changed, "dropped": dropped}


def refresh_unknown_utms(conn, upload_id=None, now=None):
    """Rebuild the review queue from the pings table.

    Counts come from the deduplicated pings, so a re-upload never inflates them.
    `acknowledged` is only cleared when a combo's count grew. Combos no longer
    unresolved (a new rule now claims them) leave the queue.
    """
    import datetime as _dt
    now = now or _dt.datetime.now().replace(microsecond=0).isoformat(" ")
    conn.execute(
        "INSERT INTO unknown_utms (source, medium, campaign, ping_count,"
        " applicant_count, first_upload_id, last_seen_at)"
        " SELECT source, medium, campaign, COUNT(*), COUNT(DISTINCT applicant_id),"
        "        ?, ?"
        "   FROM pings WHERE channel = ?"
        "  GROUP BY source, medium, campaign"
        " ON CONFLICT(source, medium, campaign) DO UPDATE SET"
        "   acknowledged=CASE WHEN excluded.ping_count > unknown_utms.ping_count"
        "                     THEN 0 ELSE unknown_utms.acknowledged END,"
        "   ping_count=excluded.ping_count,"
        "   applicant_count=excluded.applicant_count,"
        "   last_seen_at=excluded.last_seen_at",
        (upload_id, now, taxonomy.UNRESOLVED))
    conn.execute(
        "DELETE FROM unknown_utms WHERE NOT EXISTS (SELECT 1 FROM pings p"
        " WHERE p.channel = ? AND p.source = unknown_utms.source"
        " AND p.medium = unknown_utms.medium AND p.campaign = unknown_utms.campaign)",
        (taxonomy.UNRESOLVED,))


# --------------------------------------------------------------------------
# one-off upgrade of an existing database (run from db._migrate)
# --------------------------------------------------------------------------
_LOCK = threading.Lock()


def _state(conn, key):
    r = conn.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
    return r["value"] if r else None


def _set_state(conn, key, value):
    conn.execute("INSERT INTO app_state (key, value) VALUES (?,?)"
                 " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def backfill_referral_info(conn, db_path):
    """Fill applicants.referral_info from the newest saved Full-Time upload.

    Referral Info was read by the layouts but never stored before 2026-12-09.
    The saved copy of the latest upload (filestore) still has it, so the live
    site does not need a re-upload. Rows are matched exactly as ingest matches
    them: Global ID + canonical term + start date + occurrence number.
    Returns rows filled, or None when there is no saved file to read.
    """
    import os
    from . import filestore, ingest, programs
    if not db_path or db_path == ":memory:":
        return None
    row = conn.execute("SELECT sha256 FROM stored_files WHERE kind='ft'"
                       " ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None
    path = os.path.join(filestore.folder(db_path), row["sha256"])
    if not os.path.exists(path):
        return None
    program = programs.get("ft")
    # Saved files are named by hash, with no .xlsx extension, and openpyxl
    # refuses a path without one -- so hand it the bytes.
    import io
    with open(path, "rb") as fh:
        headers, data = ingest.read_rows(io.BytesIO(fh.read()))
    layout, _w = ingest.validate(program, headers, data)
    cols = layout.cols
    if "referral_info" not in cols:
        return 0
    seen = {}
    filled = 0
    for raw in data:
        r = ingest._pad(raw, layout.min_cols)
        gid = ingest._s(r[cols["global_id"]])
        info = ingest._s(r[cols["referral_info"]])
        if not gid:
            continue
        ident = (gid, programs.canonical_term(r[cols["term"]]),
                 ingest._iso(r[cols["started_date"]]))
        seq = seen.get(ident, 0)
        seen[ident] = seq + 1
        if not info:
            continue
        cur = conn.execute(
            "UPDATE applicants SET referral_info=? WHERE program='ft' AND global_id=?"
            " AND term=? AND started_date=? AND dedup_seq=? AND referral_info=''",
            (info,) + ident + (seq,))
        filled += cur.rowcount
    return filled


def upgrade(conn, db_path):
    """Bring stored data up to the current rules. Cheap when already current."""
    want = str(CLASSIFY_VERSION)
    if _state(conn, "classify_version") == want:
        return None
    with _LOCK:
        if _state(conn, "classify_version") == want:
            return None
        # A bad saved file must not take the site down: the backfill only adds
        # detail, and the next upload stores Referral Info anyway.
        try:
            filled = backfill_referral_info(conn, db_path)
        except Exception as exc:          # noqa: BLE001 -- logged, never fatal
            import logging
            logging.getLogger(__name__).warning("Referral Info backfill skipped: %s", exc)
            filled = None
        result = {"refinfo_backfilled": filled}
        result.update(reclassify(conn))
        # Full-Time only: Referral Info and the 2-Year referrer log are
        # Full-Time exports.
        result["derived"] = derive_pings(conn, "ft")
        refresh_unknown_utms(conn)
        _set_state(conn, "classify_version", want)
        conn.commit()
        return result
