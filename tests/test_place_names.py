"""Place authorities get Wikidata names from the static/places snapshot."""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import Namespace

from authorities_etl import place_names
from authorities_etl.pipeline import process_record

SDO = Namespace("https://schema.org/")
WD = Namespace("http://www.wikidata.org/entity/")
PLACE = "https://iisg.amsterdam/authority/place/"

MATCH = """place_id,state,qid,heading_lang,source,note
548318,exact,Q41970,ru-Latn,matcher,
82025,dominant,Q8686,zh-Latn-pinyin,matcher,
290037,unclear,,,matcher,city or division
900001,exact,Q999,,matcher,
"""

NAMES = """qid,property,lang,value
Q41970,name-native,ru,Пятигорск
Q41970,name-audience,nl,Pjatigorsk
Q41970,name-audience,en,Pyatigorsk
Q41970,alternateName,ru,Горячие Воды
Q41970,alternateName,en,Piatigorsk
Q41970,alternateName,nl,Pjatigorsk
Q8686,name-native,zh,上海市
Q8686,name-audience,nl,Shanghai
Q8686,name-audience,en,Shanghai
Q999,name-audience,nl,Ergens
Q999,name-audience,en,Somewhere
"""


@pytest.fixture
def snapshot(tmp_path: Path) -> place_names.Snapshot:
    (tmp_path / "wikidata-match.csv").write_text(MATCH, encoding="utf-8")
    (tmp_path / "wikidata-names.csv").write_text(NAMES, encoding="utf-8")
    return place_names.load(tmp_path)


def _place(g: Graph, place_id: str, heading: str, snapshot) -> URIRef:
    subject = URIRef(PLACE + place_id)
    g.add((subject, SDO.name, Literal(heading, lang="und")))
    place_names.apply(subject, heading, g, snapshot)
    return subject


def _values(g, s, p):
    return {(o.language, str(o)) for o in g.objects(s, p)}


def test_exact_match_gets_native_and_audience_names(snapshot):
    g = Graph()
    s = _place(g, "548318", "Pjatigorsk (Russia)", snapshot)
    assert _values(g, s, SDO.name) == {("ru", "Пятигорск"), ("nl", "Pjatigorsk"), ("en", "Pyatigorsk")}
    alt = _values(g, s, SDO.alternateName)
    assert ("und", "Pjatigorsk (Russia)") in alt          # the heading moves here
    assert ("ru-Latn", "Pjatigorsk") in alt               # bare name, tagged by source
    assert ("ru", "Горячие Воды") in alt
    assert ("nl", "Pjatigorsk") not in alt                # already an sdo:name with that tag
    assert set(g.objects(s, SDO.sameAs)) == {WD.Q41970}
    assert any("(exact)" in str(d) for d in g.objects(s, SDO.description))


def test_dominant_match_uses_pinyin_tag(snapshot):
    g = Graph()
    s = _place(g, "82025", "Shanghai (China)", snapshot)
    assert ("zh", "上海市") in _values(g, s, SDO.name)
    assert ("zh-Latn-pinyin", "Shanghai") in _values(g, s, SDO.alternateName)
    assert any("(dominant)" in str(d) for d in g.objects(s, SDO.description))


def test_unclear_place_keeps_heading_and_is_not_linked(snapshot):
    g = Graph()
    s = _place(g, "290037", "Rangpur (Bangladesh)", snapshot)
    assert _values(g, s, SDO.name) == {("und", "Rangpur (Bangladesh)")}
    assert not list(g.objects(s, SDO.sameAs))
    assert {d.language for d in g.objects(s, SDO.description)} == {"nl", "en"}
    assert all("(unclear)" in str(d) or "(onduidelijk)" in str(d) for d in g.objects(s, SDO.description))


def test_place_missing_from_snapshot_counts_as_unclear(snapshot):
    g = Graph()
    s = _place(g, "123", "Nergens (Netherlands)", snapshot)
    assert not list(g.objects(s, SDO.sameAs))
    assert any("(unclear)" in str(d) for d in g.objects(s, SDO.description))


def test_unknown_native_name_keeps_heading_as_name(snapshot):
    g = Graph()
    s = _place(g, "900001", "Ergens (Nowhere)", snapshot)
    assert _values(g, s, SDO.name) == {("und", "Ergens (Nowhere)"), ("nl", "Ergens"), ("en", "Somewhere")}
    assert set(g.objects(s, SDO.sameAs)) == {WD.Q999}


def test_one_name_per_language_native_wins(tmp_path):
    (tmp_path / "wikidata-match.csv").write_text(
        "place_id,state,qid,heading_lang,source,note\n1,exact,Q1,,matcher,\n", encoding="utf-8")
    (tmp_path / "wikidata-names.csv").write_text(
        "qid,property,lang,value\nQ1,name-native,nl,Den Haag\nQ1,name-audience,nl,'s-Gravenhage\n",
        encoding="utf-8")
    g = Graph()
    s = _place(g, "1", "Den Haag (Netherlands)", place_names.load(tmp_path))
    assert _values(g, s, SDO.name) == {("nl", "Den Haag")}
    assert ("nl", "'s-Gravenhage") in _values(g, s, SDO.alternateName)
    assert ("und", "Den Haag") not in _values(g, s, SDO.alternateName)  # bare name adds nothing


def test_no_snapshot_changes_nothing(tmp_path):
    g = Graph()
    s = _place(g, "548318", "Pjatigorsk (Russia)", place_names.load(tmp_path))
    assert set(g) == {(s, SDO.name, Literal("Pjatigorsk (Russia)", lang="und"))}


def test_non_place_subjects_are_untouched(snapshot):
    g = Graph()
    s = URIRef("https://iisg.amsterdam/authority/person/548318")
    place_names.apply(s, "Someone", g, snapshot)
    assert len(g) == 0


@pytest.mark.parametrize("heading,expected", [
    ("Frunze (Kirgizija) (Russia)", "Frunze"),
    ("Oirschot (Netherlands).", "Oirschot"),
    ("Pjatigorsk", "Pjatigorsk"),
    ("Stalingradskaja Oblast' (Russia)", "Stalingradskaja Oblast'"),
])
def test_bare_name(heading, expected):
    assert place_names.bare_name(heading) == expected


def test_pipeline_applies_snapshot(monkeypatch, snapshot):
    monkeypatch.setattr(place_names, "_default", snapshot)
    record = {
        "header": {"identifier": "oai:socialhistoryservices.org:iish.evergreen.authority:548318",
                   "datestamp": "2020-01-01T00:00:00Z"},
        "metadata": {"marc:record": {
            "marc:controlfield": [{"@tag": "001", "$text": "548318"}],
            "marc:datafield": [
                {"@tag": "151", "marc:subfield": {"@code": "a", "$text": "Pjatigorsk (Russia)"}},
                {"@tag": "451", "marc:subfield": {"@code": "a", "$text": "Piatigorsk (Russia)"}},
            ]}},
    }
    g = Graph()
    s = process_record(record, g)
    assert ("ru", "Пятигорск") in _values(g, s, SDO.name)
    assert ("und", "Piatigorsk (Russia)") in _values(g, s, SDO.alternateName)  # IISG's own 451 stays
    assert set(g.objects(s, SDO.sameAs)) == {WD.Q41970}
