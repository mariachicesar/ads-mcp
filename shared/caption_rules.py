from __future__ import annotations

import os
import re
import unicodedata
from urllib.parse import urlsplit

from shared.responses import build_rule_check

_HASHTAG_RE = re.compile(r"(?<!\w)#\w+", re.UNICODE)
_TRAILING_WORDS = {"reel", "post", "clip", "ads"}
_COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)\s*$")
_SHORT_NAME_CHARS = 5  # blocked names this short ("NoHo", "K-Town") match as whole words only
_PHONE_SEP = r"[\s./\u2010-\u2015\u2212-]*"  # whitespace, dot, slash, hyphen, Unicode dashes, minus
_PHONE_LIKE_RE = re.compile(rf"(?:\+?1{_PHONE_SEP})?\(?\d{{3}}\)?{_PHONE_SEP}\d{{3}}{_PHONE_SEP}\d{{4}}|\d{{10,}}")


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", _fold(text))


def _letters(text: str) -> str:
    """Letters and digits only: ignores case, accents, spacing and punctuation."""
    return re.sub(r"[\W_]+", "", _fold(text))


def song_name(file_name: str) -> str:
    """Display name of the song in a video file name: the stem minus trailing Reel/Post/clip/ads and "(n)"."""
    words = os.path.splitext(os.path.basename(file_name))[0].split()
    while True:
        text = _COPY_SUFFIX_RE.sub("", " ".join(words)).strip()
        words = text.split()
        if len(words) > 1 and words[-1].casefold() in _TRAILING_WORDS:
            words.pop()
            continue
        return text


def starts_with_song(text: str, file_name: str) -> bool:
    """True if `text` begins with the song name, ignoring case, accents and spacing."""
    song = _normalize(song_name(file_name))
    return bool(song) and _normalize(text).startswith(song)


def has_phone(text: str, phone: str) -> bool:
    """True if `text` contains `phone` (compared on its last 10 digits) in any common format."""
    want = re.sub(r"\D", "", phone or "")[-10:]
    if len(want) < 10:
        return False
    squeezed = re.sub(r"[\s.\-()]", "", text or "")
    return any(want in run for run in re.findall(r"\d+", squeezed))


def _check(rule: str, passed: bool, ok_msg: str, fail_msg: str) -> dict:
    return build_rule_check(
        rule=rule,
        passed=passed,
        message=ok_msg if passed else fail_msg,
        severity="info" if passed else "blocking",
    )


def looks_like_phone(text: str | None) -> bool:
    """True if `text` holds anything shaped like a US phone number (any separators, or a 10+ digit run)."""
    return bool(_PHONE_LIKE_RE.search(text or ""))


def check_hook(profile: dict, text: str | None) -> dict:
    """The "caption-hook" rule: the first non-empty line is short text, not a hashtag or link."""
    max_chars = int(profile.get("hookMaxChars", 150))
    hook = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    if not hook:
        hook_ok, hook_fail = False, "Caption is missing; it needs a hook as its first line."
    elif len(hook) > max_chars:
        hook_ok, hook_fail = False, f"Hook (first line) is {len(hook)} chars; max is {max_chars}."
    elif hook.startswith("#") or hook.lower().startswith("http"):
        hook_ok, hook_fail = False, "Hook (first line) must be text, not a hashtag or link."
    else:
        hook_ok, hook_fail = True, ""
    return _check("caption-hook", hook_ok, "Caption hook is valid.", hook_fail)


def check_site_url(profile: dict, url: str | None) -> dict:
    """The "site-link" rule: an https:// URL on the business website (bare or www. host).

    urlsplit drops newlines and tabs, so whitespace and control characters are checked on the raw
    text: anything after them would be published as unchecked text.
    """
    clean = not any(ch.isspace() or unicodedata.category(ch).startswith("C") for ch in url or "")
    domain = profile.get("websiteDomain", "")
    try:
        parts = urlsplit(url or "")
        host = parts.hostname
    except ValueError:  # malformed URL, e.g. an unclosed "["
        parts, host = None, None
    ok = clean and bool(domain) and host in (domain.lower(), "www." + domain.lower()) and parts.scheme == "https"
    return _check("site-link", ok, "Link is an https link to the business site.",
                  f"Link must be an https:// URL on {domain} with no spaces or line breaks; got {url!r}.")


def check_job_city(profile: dict, job_city: str | None) -> dict:
    """The "job-city" rule: a job's city, when given, is one of the service cities."""
    cities = profile.get("serviceCities", [])
    ok = not job_city or _normalize(job_city) in {_normalize(c) for c in cities}
    return _check("job-city", ok, "Job city is in the service area.",
                  f"Job city {job_city!r} is not a service city: " + ", ".join(cities) + ".")


def _names_city(text: str, city: str) -> bool:
    """True if `text` names `city`, ignoring case, accents, spacing and punctuation."""
    letters = _letters(city)
    if len(letters) > _SHORT_NAME_CHARS:
        return letters in _letters(text)
    # Short name: a whole word, allowing "K Town" for "K-Town" and "D.T.L.A." for "DTLA".
    words = re.findall(r"[^\W_]+", _fold(city))
    pattern = r"[\W_]*".join(r"(?:[^\w\s]|_)*".join(word) for word in words)
    return bool(re.search(rf"(?<![^\W_]){pattern}(?![^\W_])", _fold(text)))


def check_blocked_cities(profile: dict, text: str | None) -> dict:
    """The "blocked-city" rule: the text names none of the profile's blockedCities."""
    found = [c for c in profile.get("blockedCities", []) if _names_city(text or "", c)]
    return _check("blocked-city", not found, "Text names no blocked city.",
                  "Text names a blocked city: " + ", ".join(found) + ".")


def check_own_phone(profile: dict, text: str | None) -> dict:
    """The "phone-own" rule: any phone number in the text is the profile's own (last 10 digits)."""
    want = re.sub(r"\D", "", profile.get("phone") or "")[-10:]
    other = [run for run in _PHONE_LIKE_RE.findall(text or "") if re.sub(r"\D", "", run)[-10:] != want]
    return _check("phone-own", not other, "Text has no phone number but the business one.",
                  "Text has a phone number that is not the business phone number: " + ", ".join(other) + ".")


def check_no_links(text: str | None) -> dict:
    """The "caption-no-link" rule: the text holds no web link."""
    found = re.search(r"https?://|www\.", text or "", re.IGNORECASE)
    return _check("caption-no-link", not found, "Caption has no link.", "Caption must not contain a link.")


def check_always_hashtags(profile: dict, text: str | None) -> dict:
    """The "profile-hashtags" rule: every alwaysHashtags tag is there and the last line is only hashtags."""
    tags = profile.get("alwaysHashtags", [])
    present = {t.casefold() for t in _HASHTAG_RE.findall(text or "")}
    missing = [t for t in tags if t.casefold() not in present]
    last = next((ln for ln in reversed((text or "").splitlines()) if ln.strip()), "")
    tags_last = bool(last) and all(_HASHTAG_RE.fullmatch(word) for word in last.split())
    fail = ("Caption is missing hashtags: " + ", ".join(missing) + "." if missing else
            "The last line of the caption must hold only hashtags.")
    return _check("profile-hashtags", not missing and tags_last,
                  "Caption ends with hashtags, including the required ones.", fail)


def check_caption(profile: dict, caption: str | None) -> list[dict]:
    text = caption or ""

    # Link.
    domain = re.escape(profile.get("websiteDomain", ""))
    # The domain must end the host: a path/query/fragment, whitespace, or end of text may follow,
    # optionally after sentence punctuation ("...elcuis.com." / "(...elcuis.com)").
    https_ok = bool(re.search(rf"https://(www\.)?{domain}(?=[/?#]|[.,)]*(?:\s|$))", text, re.IGNORECASE))
    has_http = bool(re.search(r"http://\S+", text, re.IGNORECASE))
    link_passed = https_ok and not has_http
    if has_http:
        link_fail = "Caption contains an http:// link; use https:// only."
    else:
        link_fail = f"Caption is missing an https:// link to {profile.get('websiteDomain')}."

    # Hashtags.
    has_tags = bool(_HASHTAG_RE.search(text))

    # City.
    norm = _normalize(text)
    cities = profile.get("serviceCities", [])
    city_ok = any(_normalize(c) in norm for c in cities)

    checks = [
        check_hook(profile, text),
        _check("caption-https-link", link_passed, "Caption has an https link to the business site.", link_fail),
        _check("caption-hashtags", has_tags, "Caption has hashtags.", "Caption is missing hashtags."),
        _check("caption-city", city_ok, "Caption mentions a service city.",
               "Caption does not mention any service city: " + ", ".join(cities) + "."),
    ]
    phone = profile.get("phone")
    if phone:
        checks.append(_check("phone", has_phone(text, phone), "Caption includes the business phone number.",
                             f"Caption is missing the business phone number {phone}."))
    return checks
