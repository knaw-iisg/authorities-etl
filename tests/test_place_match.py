"""The place matcher's offline parts: states, naming rules, transliteration."""

from __future__ import annotations

from authorities_etl.place_match.qualifiers import parse
from authorities_etl.place_match.run import decide, name_rows
from authorities_etl.place_match.translit import source_language


def _c(iso, sitelinks):
    return {"iso": set(iso), "sitelinks": sitelinks, "langs": {"en"}}


def test_parse_maps_ussr_qualifier_and_trailing_full_stop():
    name, quals, _, countries, cq = parse("Frunze (Kirgizija) (Russia)")
    assert name == "Frunze" and cq == "Russia" and "KG" in countries
    assert parse("Oirschot (Netherlands).")[0] == "Oirschot"


def test_decide_states():
    hits = {
        "Otterlo": {"Q1": _c({"NL"}, 30)},
        "Waterland": {"Q2": _c({"NL"}, 47), "Q3": _c({"NL"}, 7)},
        "Rangpur": {"Q4": _c({"BD"}, 56), "Q5": _c({"BD"}, 53)},
        "Roma": {"Q6": _c({"IT"}, 300)},
    }
    assert decide("Otterlo", {"NL"}, hits)[:2] == ("exact", "Q1")
    assert decide("Waterland", {"NL"}, hits)[:2] == ("dominant", "Q2")
    state, qid, _, note = decide("Rangpur", {"BD"}, hits)
    assert (state, qid) == ("unclear", "") and note.startswith("ambiguous")
    assert decide("Roma", {"VA"}, hits)[0] == "unclear"
    assert decide("Nergens", {"NL"}, hits)[3] == "no match"


def test_decide_falls_back_to_district():
    hits = {"Grunewald": {"Q7": _c({"DE"}, 20)}}
    assert decide("Berlin Grunewald", {"DE"}, hits)[:2] == ("exact", "Q7")


def test_name_rows_follow_the_rules():
    found = [  # (lang, kind, value, rank, ended)
        ("ky", "native", "Бишкек", "NormalRank", False),
        ("ky", "label", "Бишкек", "", False),
        ("ky", "alias", "Фрунзе", "", False),
        ("ru", "official", "Фрунзе", "NormalRank", True),
        ("ru", "official", "Бишкек", "PreferredRank", False),
        ("ru", "label", "Бишкек", "", False),
        ("nl", "label", "Bisjkek", "", False),
        ("en", "label", "Bishkek", "", False),
        ("en", "alias", "Pishpek", "", False),
        ("en", "alias", "KG-GB", "", False),
    ]
    rows = {(p, l, v) for _, p, l, v in name_rows("Q9361", ["ky", "ru"], found)}
    assert ("name-native", "ky", "Бишкек") in rows
    assert ("name-native", "ru", "Бишкек") in rows
    assert ("name-audience", "nl", "Bisjkek") in rows
    assert ("alternateName", "ru", "Фрунзе") in rows        # historical official name
    assert ("alternateName", "en", "Pishpek") in rows
    assert not any(v == "KG-GB" for _, _, v in rows)        # codes aren't names


def test_name_rows_audience_skipped_when_it_is_a_place_language():
    found = [("nl", "label", "Otterlo", "", False), ("en", "label", "Otterlo", "", False)]
    rows = name_rows("Q1", ["nl"], found)
    assert ("Q1", "name-native", "nl", "Otterlo") in rows
    assert not any(p == "name-audience" and l == "nl" for _, p, l, _ in rows)


def test_source_language():
    assert source_language("Pjatigorsk", [("ru", "Пятигорск")]) == "ru"
    assert source_language("Kišinev", [("ru", "Кишинёв")]) == "ru"
    assert source_language("Pordim", [("bg", "Пордим")]) == "bg"
    assert source_language("Fiume", [("hr", "Fiume")]) is None   # Latin script never counts
    assert source_language("Bisk", [("ru", "Бийск")]) is None


def test_label_beats_long_official_name():
    found = [("en", "official", "Republic of Kenya", "NormalRank", False),
             ("en", "label", "Kenya", "", False),
             ("sw", "official", "Jamhuri ya Kenya", "NormalRank", False),
             ("sw", "label", "Kenya", "", False)]
    rows = {(p, l, v) for _, p, l, v in name_rows("Q114", ["sw", "en"], found)}
    assert ("name-native", "en", "Kenya") in rows and ("name-native", "sw", "Kenya") in rows
    assert ("alternateName", "en", "Republic of Kenya") in rows


def test_current_official_name_used_when_no_label():
    found = [("ru", "official", "Фрунзе", "NormalRank", True),
             ("ru", "official", "Бишкек", "PreferredRank", False)]
    rows = {(p, l, v) for _, p, l, v in name_rows("Q9361", ["ru"], found)}
    assert ("name-native", "ru", "Бишкек") in rows and ("alternateName", "ru", "Фрунзе") in rows


def test_label_beats_longer_native_label_that_contains_it():
    found = [("en", "native", "City of Manila", "NormalRank", False),
             ("en", "label", "Manila", "", False),
             ("nl", "native", "Rijnsburgjongen", "NormalRank", False),   # a demonym, entered by mistake
             ("nl", "label", "Rijnsburg", "", False),
             ("ru", "native", "Пятигорск", "NormalRank", False),
             ("ru", "label", "Пятигорск", "", False)]
    rows = {(p, l, v) for _, p, l, v in name_rows("Q1", ["en", "nl", "ru"], found)}
    assert ("name-native", "en", "Manila") in rows and ("alternateName", "en", "City of Manila") in rows
    assert ("name-native", "nl", "Rijnsburg") in rows
    assert ("name-native", "ru", "Пятигорск") in rows


def test_codes_and_symbols_are_not_names():
    found = [("en", "label", "Kenya", "", False)] + [
        ("en", "alias", v, "", False) for v in
        ("ke", "KE", "\U0001F1F0\U0001F1EA", "+254", "404 (UN M.49 code)", "Bug", "10e arrondissement")]
    alts = {v for _, p, _, v in name_rows("Q114", ["en"], found) if p == "alternateName"}
    assert alts == {"Bug", "10e arrondissement"}
