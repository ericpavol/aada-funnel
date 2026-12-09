"""Local UTM rules, applied BEFORE the vendored engine's classify().

analysis_engine.py is a byte-identical copy of the handoff reference and is
never edited (PROJECT.md golden rule 2, enforced by a SHA-256 test). Rules that
data has proven since the handoff live here instead: classify() below tries
them first and otherwise defers to the engine, then renames the engine's AI
Referral parent to the current label.

Bump CLASSIFY_VERSION whenever a rule here changes. db._migrate then re-runs
classify() over every stored UTM ping (derived.upgrade), so earlier uploads pick
up the new rules without being uploaded again.
"""
from . import analysis_engine

CLASSIFY_VERSION = 2

AI_REFERRAL = "AI Referral (ChatGPT, Gemini etc.)"
CHATGPT_ADS = "ChatGPT Ads"
META = "Meta Paid Social (IG/FB)"
UNRESOLVED = "Unresolved/Other"

# The engine's parent label before 2026-12-09.
_ENGINE_AI_REFERRAL = "AI Referral (ChatGPT etc.)"
# Bound once, so a test can route the engine's own build_matrix through
# classify() below without it calling itself.
_ENGINE_CLASSIFY = analysis_engine.classify


def _local(s, m, c):
    """-> (channel, sub), (None, None) to drop the ping, or False for 'no rule'.

    Rules from Eric, 2026-12-09.
    """
    # Chrome's address-bar extension is a typed visit, not a source.
    if s.startswith("chrome") and ("extension" in s or m.startswith("extension")):
        return (None, None)
    # Missing-source tags. FT_started_app is Meta retargeting: its landing URLs
    # carry fbclid, Meta ad IDs (utm_content 1202...) and an Instagram referrer.
    # A bare cpc has no such evidence, so it stays unresolved, never guessed.
    if not s and m == "paid" and c.startswith("ft_started_app"):
        return (META, "Untagged (broken tag)")
    if not s and m == "cpc":
        return (UNRESOLVED, "Broken paid tag (no source)")
    # WhatsApp / Threads placements of Meta ads (fbclid + Meta ad IDs).
    if s == "wa" and m == "paid":
        return (META, "WhatsApp")
    if s == "th" and m == "paid":
        return (META, "Threads")
    # Before the engine's "google" test: "Google Gemini" is an AI assistant.
    if "gemini" in s:
        return (AI_REFERRAL, "Gemini")
    # ChatGPT ads once they carry UTMs. Untagged ad clicks are found from
    # OpenAI's own URL parameters instead (derived.derive_pings).
    if "chatgpt" in s and m in ("cpc", "paid", "ppc"):
        return (CHATGPT_ADS, None)
    if s == "scoir":
        return ("Partner/Referral", "Scoir")
    return False


def classify(s, m, c):
    """One ping -> (channel, sub_source). Same contract as the engine's."""
    ls = (s or "").strip().lower()
    lm = (m or "").strip().lower()
    lc = (c or "").strip().lower()
    if ls or lm:
        hit = _local(ls, lm, lc)
        if hit is not False:
            return hit
    ch, sub = _ENGINE_CLASSIFY(s, m, c)
    if ch == _ENGINE_AI_REFERRAL:
        ch = AI_REFERRAL
    return ch, sub
