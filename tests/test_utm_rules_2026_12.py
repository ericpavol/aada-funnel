"""UTM rules, ChatGPT Ads and Referral Info fallbacks (Eric, 2026-12-09)."""
import io

import openpyxl
import pytest

from app import db, derived, filestore, ingest, rules, spend, taxonomy
from conftest import FT_FILE

META = "Meta Paid Social (IG/FB)"
AI = rules.AI_REFERRAL


@pytest.mark.parametrize("s,m,c,want", [
    ("wa", "paid", "StartApp_FT_International_Prospecting", (META, "WhatsApp")),
    ("th", "paid", "x", (META, "Threads")),
    ("th", "", "", ("Organic/Other Search", "Other search")),   # unchanged
    ("scoir", "profile", "overview", ("Partner/Referral", "Scoir")),
    ("gemini", "", "", (AI, "Gemini")),
    ("Google Gemini", "chatbot", "", (AI, "Gemini")),
    ("", "paid", "FT_started_app", (META, "Untagged (broken tag)")),
    ("", "cpc", "", (taxonomy.UNRESOLVED, "Broken paid tag (no source)")),
    ("Chrome", "Extension:omnibox", "", (None, None)),
    ("chatgpt.com", "cpc", "", ("ChatGPT Ads", None)),
    ("chatgpt", "paid", "", ("ChatGPT Ads", None)),
    ("chatgpt.com", "", "", (AI, "ChatGPT")),
    ("chatgpt.com", "referral", "", (AI, "ChatGPT")),
    ("google", "cpc", "PMaxInterest", ("Google (Paid)", "PMax")),   # engine
])
def test_local_rules(s, m, c, want):
    assert rules.classify(s, m, c) == want


def test_every_rule_output_has_a_taxonomy_slot():
    known = {(p, None) for p, _ in taxonomy.TAXONOMY} | {
        (p, s) for p, subs in taxonomy.TAXONOMY for s in subs}
    for args in [("wa", "paid", ""), ("th", "paid", ""), ("scoir", "", ""),
                 ("gemini", "", ""), ("", "paid", "ft_started_app"),
                 ("", "cpc", ""), ("chatgpt", "cpc", ""), ("chatgpt", "", "")]:
        assert rules.classify(*args) in known, args


# --------------------------------------------------------------------------
# Referral Info
# --------------------------------------------------------------------------
OPENAI_URL = ("https://www.aada.edu/you-belong?campaign_id=cmpn_abc&ad_group_id=adgrp_1"
              "&ad_id=ad_xyz&oppref=gAAAA")


def _line(ts, ref, url):
    return "%s | %s | %s" % (ts, ref, url)


def test_referral_info_signals():
    assert derived.chatgpt_ad("", OPENAI_URL) == ("cmpn_abc", "ad_xyz")
    assert derived.chatgpt_ad(OPENAI_URL, "https://www.aada.edu/apply/")[0] == "cmpn_abc"
    sig = derived.fallback_signal
    assert sig("https://www.google.com/", "https://www.aada.edu/?gclid=abc")[0] == "Google (Paid)"
    assert sig("", "https://www.aada.edu/?gad_source=1")[0] == "Google (Paid)"
    assert sig("", "https://x/?_gl=1*a*_gcl_aw*MTIz")[0] == "Google (Paid)"
    assert sig("", "https://x/?_gl=1*a*_gcl_au*MTIz") is None        # analytics only
    assert sig("", "https://x/?fbclid=1")[0] == META
    assert sig("", "https://x/?utm_content=120250271133970224")[0] == META
    assert sig("https://linktr.ee/aada", "https://x/?fbclid=1")[:2] == (
        "Organic Social", "Linktree (Instagram bio)")
    assert sig("https://www.doubao.com/chat", "https://x/")[:2] == (AI, "Doubao")
    assert sig("https://scholarshipscorner.website/p", "https://x/")[0] == "Partner/Referral"
    assert sig("", "https://x/?utm_id=97758_v0_s00_e0_tv0")[:2] == (
        taxonomy.UNRESOLVED, "Flagged for review")
    assert sig("https://www.google.com/", "https://www.aada.edu/") is None


def _add(conn, gid, refinfo="", started="2026-10-01"):
    cur = conn.execute(
        "INSERT INTO applicants (program, global_id, term, started_date, st_started,"
        " referral_info) VALUES ('ft', ?, 'Fall 2027', ?, 1, ?)", (gid, started, refinfo))
    return cur.lastrowid


def _ping(conn, aid, source, medium, ts="2026-10-01 10:00:00"):
    ch, sub = rules.classify(source, medium, "")
    conn.execute("INSERT INTO pings (applicant_id, ts, source, medium, channel,"
                 " sub_source) VALUES (?,?,?,?,?,?)", (aid, ts, source, medium, ch, sub or ""))


def _channels(conn, aid):
    return {(r[0], r[1]) for r in conn.execute(
        "SELECT channel, sub_source FROM pings WHERE applicant_id=?", (aid,))}


def test_derive_pings_chatgpt_always_fallback_only_without_real_utm():
    conn = db.connect(":memory:")
    ad = _line("2026-10-02 09:00:00", "", OPENAI_URL)
    gclid = _line("2026-10-03 09:00:00", "", "https://www.aada.edu/?gclid=abc")
    a_none = _add(conn, "A", ad + "\n" + gclid)          # no UTM at all
    a_google = _add(conn, "B", ad + "\n" + gclid)        # already Google organic
    _ping(conn, a_google, "google", "search")
    a_unres = _add(conn, "C", gclid)                     # only a broken tag
    _ping(conn, a_unres, "", "cpc")
    a_log = _add(conn, "D")                              # only in the referrer log
    conn.execute("INSERT INTO ref_pings (global_id, ts, referrer, url) VALUES"
                 " ('D', '2026-11-01 08:00:00', '', ?)", (OPENAI_URL,))
    derived.derive_pings(conn, "ft")

    assert ("ChatGPT Ads", "") in _channels(conn, a_none)
    assert ("Google (Paid)", "Click ID (no UTM)") in _channels(conn, a_none)
    # ChatGPT Ads applies to everyone; the click-ID fallback does not.
    assert ("ChatGPT Ads", "") in _channels(conn, a_google)
    assert ("Google (Paid)", "Click ID (no UTM)") not in _channels(conn, a_google)
    assert ("Google (Paid)", "Click ID (no UTM)") in _channels(conn, a_unres)
    log = conn.execute("SELECT origin, ts FROM pings WHERE applicant_id=? AND"
                       " channel='ChatGPT Ads'", (a_log,)).fetchone()
    assert tuple(log) == ("reflog", "2026-11-01 08:00:00")

    # Rebuilt, not appended: running twice leaves the same rows.
    n = conn.execute("SELECT COUNT(*) FROM pings").fetchone()[0]
    derived.derive_pings(conn, "ft")
    assert conn.execute("SELECT COUNT(*) FROM pings").fetchone()[0] == n
    conn.close()


def test_upgrade_reclassifies_old_pings_and_clears_the_queue():
    conn = db.connect(":memory:")
    aid = _add(conn, "A")
    conn.execute("INSERT INTO pings (applicant_id, ts, source, medium, campaign,"
                 " channel, sub_source) VALUES (?, '2026-10-01 01:00:00', 'wa', 'paid',"
                 " 'StartApp', 'Unresolved/Other', '')", (aid,))
    conn.execute("INSERT INTO pings (applicant_id, ts, source, medium, channel,"
                 " sub_source) VALUES (?, '2026-10-02 01:00:00', 'Chrome',"
                 " 'Extension:omnibox', 'Unresolved/Other', '')", (aid,))
    conn.execute("INSERT INTO unknown_utms (source, medium, campaign, ping_count)"
                 " VALUES ('wa', 'paid', 'StartApp', 1), ('Chrome', 'Extension:omnibox', '', 1)")
    conn.execute("DELETE FROM app_state")
    out = derived.upgrade(conn, ":memory:")
    assert out["changed"] == 1 and out["dropped"] == 1
    assert _channels(conn, aid) == {(META, "WhatsApp")}
    assert conn.execute("SELECT COUNT(*) FROM unknown_utms").fetchone()[0] == 0
    assert derived.upgrade(conn, ":memory:") is None          # once only
    conn.close()


def _book_with_referral_info(info_for_row):
    """First 10 sample rows in the 2026-10 layout with Referral Info filled."""
    src = openpyxl.load_workbook(FT_FILE, read_only=True, data_only=True)
    rows = [list(r) for i, r in enumerate(src["Export"].iter_rows(values_only=True)) if i <= 10]
    src.close()
    out = openpyxl.Workbook()
    ws = out.active
    ws.title = "Export"
    for i, r in enumerate(rows):
        r = list(r)[:20] + [None] * max(0, 20 - len(r))
        ref = "Referral Info" if i == 0 else info_for_row(i)
        r = r[:19] + [ref] + [r[19]] + (["Application BFA Pathway"] if i == 0 else [None])
        r += (["Audition Requested Date", "Audition Complete Date", "Admitted Date",
               "Enrolled Date", "Deferred Applicant"] if i == 0 else [None] * 5)
        ws.append(r)
    buf = io.BytesIO()
    out.save(buf)
    return buf.getvalue(), rows


def test_ingest_stores_referral_info_and_finds_chatgpt_ads(tmp_path):
    payload, rows = _book_with_referral_info(
        lambda i: _line("2026-10-02 09:00:00", "", OPENAI_URL) if i == 1 else None)
    conn = db.connect(str(tmp_path / "t.db"))
    ingest.ingest(conn, io.BytesIO(payload), "ft", "oct.xlsx", "a")
    gid = str(rows[1][0]).strip()
    got = conn.execute(
        "SELECT a.referral_info <> '', p.origin FROM applicants a JOIN pings p"
        " ON p.applicant_id=a.id AND p.channel='ChatGPT Ads' WHERE a.global_id=?",
        (gid,)).fetchone()
    assert tuple(got) == (1, "refinfo")
    conn.close()


def test_backfill_reads_referral_info_from_the_saved_upload(tmp_path):
    """The live site already holds the file; upgrade() must not need a re-upload."""
    payload, rows = _book_with_referral_info(
        lambda i: _line("2026-10-02 09:00:00", "", OPENAI_URL) if i == 1 else None)
    path = str(tmp_path / "t.db")
    conn = db.connect(path)
    ingest.ingest(conn, io.BytesIO(payload), "ft", "oct.xlsx", "a")
    filestore.save(conn, path, "a" * 64, "oct.xlsx", "ft", payload)
    # Simulate a database from before referral_info was stored.
    conn.execute("UPDATE applicants SET referral_info=''")
    conn.execute("DELETE FROM pings WHERE origin <> ''")
    conn.execute("DELETE FROM app_state")
    conn.commit()
    conn.close()
    conn = db.connect(path)                     # migration runs here
    n = conn.execute("SELECT COUNT(*) FROM pings WHERE channel='ChatGPT Ads'").fetchone()[0]
    assert n == 1
    conn.close()


# --------------------------------------------------------------------------
# ChatGPT Ads spend
# --------------------------------------------------------------------------
def test_openai_spend_csv_rolls_up_by_month_and_campaign():
    csv_bytes = (b"Date,Campaign name,Spend,Clicks,Impressions\n"
                 b"2026-10-01,AADA You Belong,100.50,10,1000\n"
                 b"2026-10-15,AADA You Belong,49.50,5,500\n"
                 b"2026-11-02,AADA You Belong,20,2,200\n"
                 b",,170,17,1700\n")
    rows, meta = spend.parse(io.BytesIO(csv_bytes), spend.OPENAI, "chatgpt.csv")
    got = {(r["month"], r["campaign"]): round(r["cost"], 2) for r in rows}
    assert got == {("2026-10", "AADA You Belong"): 150.0,
                   ("2026-11", "AADA You Belong"): 20.0}
    assert all(r["channel"] == "ChatGPT Ads" and r["sub_source"] == "" for r in rows)
    assert (meta["period_start"], meta["period_end"]) == ("2026-10-01", "2026-11-02")
    conn = db.connect(":memory:")
    spend.store(conn, "ft", rows, meta)
    assert round(conn.execute("SELECT SUM(cost) FROM spend WHERE platform='openai'"
                              ).fetchone()[0], 2) == 170.0
    conn.close()


def test_chatgpt_spend_file_is_detected_by_name():
    assert ingest.sniff_kind("ChatGPT Ads spend.csv", b"Date,Spend\n")[0] == "spend_openai"
