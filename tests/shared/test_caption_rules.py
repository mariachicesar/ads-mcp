import pytest

from shared import caption_rules
from shared.caption_rules import check_caption
from tests.social_fixtures import GOOD


def failed(checks): return {c["rule"] for c in checks if not c["passed"]}

def test_good_caption_passes(profile): assert failed(check_caption(profile, GOOD)) == set()
def test_missing_caption_fails_all(profile): assert failed(check_caption(profile, None)) == {"caption-hook", "caption-https-link", "caption-hashtags", "caption-city", "phone"}
def test_http_link_rejected(profile): assert "caption-https-link" in failed(check_caption(profile, GOOD.replace("https://", "http://")))
def test_other_domain_rejected(profile): assert "caption-https-link" in failed(check_caption(profile, GOOD.replace("mariachielcuis.com", "example.com")))
def test_www_subdomain_ok(profile): assert failed(check_caption(profile, GOOD.replace("https://", "https://www."))) == set()
def test_no_hashtags_fails(profile): assert failed(check_caption(profile, GOOD.split("\n\n#")[0])) == {"caption-hashtags"}
def test_hook_too_long(profile): assert "caption-hook" in failed(check_caption(profile, "x" * 151 + "\n" + GOOD))
def test_hook_cannot_be_hashtag_or_link(profile):
    assert "caption-hook" in failed(check_caption(profile, "#mariachi\n" + GOOD))
    assert "caption-hook" in failed(check_caption(profile, "https://mariachielcuis.com\n" + GOOD))
def test_city_case_accent_and_hashtag(profile):
    base = GOOD.replace("Downey", "X").replace("Whittier", "X").replace("#downey", "")
    assert "caption-city" in failed(check_caption(profile, base + " Riverside"))
    assert failed(check_caption(profile, base + " #downey")) == set()
    assert failed(check_caption(profile, base + " DOWNEY")) == set()
    assert failed(check_caption(profile, base + " #santamonica")) == set()


@pytest.mark.parametrize("tail", [".", ",", ")", ").", "\n"])
def test_link_followed_by_punctuation_ok(profile, tail):
    caption = GOOD.replace("https://mariachielcuis.com/quinceaneras", "(https://mariachielcuis.com" + tail)
    assert failed(check_caption(profile, caption)) == set()


def test_link_to_lookalike_domain_rejected(profile):
    caption = GOOD.replace("mariachielcuis.com/quinceaneras", "mariachielcuis.com.evil.com")
    assert "caption-https-link" in failed(check_caption(profile, caption))


# --- phone rule ---
BASE_PROFILE = {"websiteDomain": "mariachielcuis.com", "serviceCities": ["Downey"], "hookMaxChars": 150}
PROFILE = {**BASE_PROFILE, "phone": "626-922-0091"}
GOOD_CAPTION = GOOD.replace("📞 626-922-0091\n", "")


def _rule(checks, name):
    return next(c for c in checks if c["rule"] == name)


@pytest.mark.parametrize("text", ["Llama 626-922-0091", "(626) 922-0091", "626.922.0091", "+1 626 922 0091"])
def test_phone_rule_accepts_formats(text):
    assert _rule(check_caption(PROFILE, GOOD_CAPTION + "\n" + text), "phone")["passed"]


def test_phone_rule_blocks_missing_phone():
    check = _rule(check_caption(PROFILE, GOOD_CAPTION), "phone")
    assert not check["passed"] and check["severity"] == "blocking" and "626-922-0091" in check["message"]


def test_no_phone_rule_without_profile_phone():
    assert all(c["rule"] != "phone" for c in check_caption(BASE_PROFILE, GOOD_CAPTION))


def test_song_name_strips_variant_suffixes():
    from shared.caption_rules import song_name, starts_with_song

    assert song_name("Reloj Reel.mp4") == "Reloj"
    assert song_name(r"C:\Ready\Canción Mixteca Post (2).mov") == "Canción Mixteca"
    assert song_name("El Rey clip ads (3).mp4") == "El Rey"
    assert song_name("Reel.mp4") == "Reel"
    assert starts_with_song("CANCION mixteca | En vivo", "Canción Mixteca Post (2).mov")
    assert not starts_with_song("Mariachi | Reloj", "Reloj Reel.mp4")


def test_check_hook_matches_check_caption_hook(profile):
    from shared.caption_rules import check_hook

    for text in (GOOD, None, "", "#tag\nhola", "x" * 151, "https://x.com\nhola"):
        assert check_hook(profile, text) == _rule(check_caption(profile, text), "caption-hook")


@pytest.mark.parametrize("text", ["626-922-0091", "(626) 922-0091", "626/922/0091", "626–922–0091",
                                  "+1 626 922 0091", "6269220091", "llama 818.555.1234"])
def test_looks_like_phone(text):
    from shared.caption_rules import looks_like_phone

    assert looks_like_phone("Serenata " + text + " hoy")


@pytest.mark.parametrize("text", ["Desde 2026 en Downey", "Mariachi El Cuis 🎺", "12 músicos, 3 horas", ""])
def test_looks_like_phone_ignores_plain_numbers(text):
    from shared.caption_rules import looks_like_phone

    assert not looks_like_phone(text)


# --- job rules ---
RNR = {"websiteDomain": "rnrelectrician.com", "serviceCities": ["Los Angeles", "San Fernando Valley"],
       "blockedCities": ["Pasadena", "Downtown LA"]}


@pytest.mark.parametrize("url,ok", [
    ("https://www.rnrelectrician.com/services/ev-charger-installation?utm_source=gbp", True),
    ("https://rnrelectrician.com/", True),
    ("http://www.rnrelectrician.com/", False),
    ("https://rnrelectrician.com.evil.io/", False),
    ("https://mariachielcuis.com/", False),
    ("https://[rnrelectrician.com/", False),
    ("https://www.rnrelectrician.com/services/ev-charger-installation"
     "?utm_source=gbp&utm_medium=social&utm_campaign=job-posts", True),
    ("https://www.rnrelectrician.com/x\nCall 626-922-0091", False),
    ("https://www.rnrelectrician.com/x y", False),
    ("https://www.rnrelectrician.com/x\ty", False),
    ("https://www.rnrelectrician.com/x\x00y", False),
    ("https://www.rnrelectrician.com/x\u00a0y", False),
    (None, False)])
def test_check_site_url(url, ok):
    assert caption_rules.check_site_url(RNR, url)["passed"] is ok


@pytest.mark.parametrize("city,ok", [(None, True), ("", True), ("los angeles", True),
                                     ("San  Fernando Valley", True), ("Pasadena", False)])
def test_check_job_city(city, ok):
    assert caption_rules.check_job_city(RNR, city)["passed"] is ok


def test_check_blocked_cities():
    bad = caption_rules.check_blocked_cities(RNR, "Panel upgrade in pasadena today")
    assert not bad["passed"] and bad["severity"] == "blocking" and "Pasadena" in bad["message"]
    assert caption_rules.check_blocked_cities(RNR, "Panel upgrade in Los Angeles")["passed"]
    assert caption_rules.check_blocked_cities({"serviceCities": []}, "Pasadena")["passed"]   # no list = no rule


BLOCKED = {"blockedCities": ["Pasadena", "West Hollywood", "North Hollywood", "Downtown LA",
                             "NoHo", "DTLA", "WeHo", "K-Town", "Ktown"]}


@pytest.mark.parametrize("text,city", [
    ("EV charger in West-Hollywood", "West Hollywood"), ("Panel work, North.Hollywood", "North Hollywood"),
    ("Downtown L.A. rewire", "Downtown LA"), ("https://x.com/north-hollywood_electrician", "North Hollywood"),
    ("#PasadenaElectrician", "Pasadena"), ("Lights in NoHo.", "NoHo"), ("(noho) lights", "NoHo"),
    ("No-Ho lights", "NoHo"), ("DTLA's lofts", "DTLA"), ("D.T.L.A. lofts", "DTLA"), ("WEHO condo", "WeHo"),
    ("https://x.com/weho-electrician", "WeHo"), ("K-Town cafe", "K-Town"), ("k town cafe", "K-Town"),
    ("Ktown cafe", "Ktown")])
def test_blocked_city_variants_are_caught(text, city):
    check = caption_rules.check_blocked_cities(BLOCKED, text)
    assert not check["passed"] and city in check["message"]


@pytest.mark.parametrize("text", ["We knew nohow", "Projects wehope you like", "A backtown shop", "In a bank town",
                                  "Panel upgrade in Hollywood, Los Angeles", "Here we. Ho ho", ""])
def test_short_aliases_match_whole_words_only(text):
    assert caption_rules.check_blocked_cities(BLOCKED, text)["passed"]


def test_rnr_profile_blocks_the_short_city_names():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    live = json.loads((root / "social/profiles/rnr-electrician.json").read_text(encoding="utf-8"))
    frozen = json.loads((root / "tests/fixtures/social_profiles/rnr-electrician.json").read_text(encoding="utf-8"))
    # The fixture stays a Google-only photo client; everything but where it posts must match the live profile.
    where = {"platforms", "platformStarts", "media", "videoPlatforms"}
    assert {k: v for k, v in live.items() if k not in where} == {k: v for k, v in frozen.items() if k not in where}
    assert {"NoHo", "DTLA", "WeHo", "K-Town", "Ktown"} <= set(live["blockedCities"])


DEMO = {"phone": "555-010-0199", "alwaysHashtags": ["#plumber", "#demoplumbing"]}


@pytest.mark.parametrize("text,ok", [
    ("Call 555-010-0199 today", True), ("No number here", True), ("Call (555) 010.0199", True),
    ("Call 555-010-0199 or 626-922-0091", False), ("Call 626-922-0091", False)])
def test_check_own_phone(text, ok):
    assert caption_rules.check_own_phone(DEMO, text)["passed"] is ok


def test_check_own_phone_without_a_profile_phone_blocks_any_number():
    assert not caption_rules.check_own_phone({}, "Call 555-010-0199")["passed"]


@pytest.mark.parametrize("text,ok", [("Clean work.", True), ("See https://x.example/a", False),
                                     ("see WWW.x.example", False), ("HTTP://x.example", False)])
def test_check_no_links(text, ok):
    assert caption_rules.check_no_links(text)["passed"] is ok


@pytest.mark.parametrize("text,ok", [
    ("Hook\n\n#Plumber #demoplumbing #pipes", True), ("Hook #plumber", False),
    ("Hook\n#plumber #demoplumbing\nCall us", False), (None, False)])
def test_check_always_hashtags(text, ok):
    assert caption_rules.check_always_hashtags(DEMO, text)["passed"] is ok
