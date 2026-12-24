"""Archive headings: keys, extraction, matching, suggestions and RDF (all offline)."""

from __future__ import annotations

import csv
import unicodedata
import xml.etree.ElementTree as ET

import pytest
from rdflib import Graph, Literal, URIRef

from authorities_etl.archive_names import extract, match, rdf
from authorities_etl.archive_names.keys import ARCHIVE_NAME, heading_key

SDO = "https://schema.org/"
WD = "http://www.wikidata.org/entity/"


# --- keys ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("tag,heading,key", [
    ("persname", "Marx, Karl", "persname-5c07f0690b03395b"),
    ("geogname", "Netherlands", "geogname-0d67d00ae80c7f62"),
    ("subject", "Strikes/Labour conflicts", "subject-c320925060dd471e"),
    ("persname", "Hašek, Jaroslav", "persname-90c44e35cea439b0"),
])
def test_key_vectors(tag, heading, key):
    """Pinned: any other implementation (archive-etl) must give these keys."""
    assert heading_key(tag, heading) == key


def test_key_ignores_whitespace_and_unicode_form_only():
    assert heading_key("persname", unicodedata.normalize("NFD", " Hašek,  Jaroslav ")) == \
        heading_key("persname", "Hašek, Jaroslav")
    assert heading_key("persname", "Marx, karl") != heading_key("persname", "Marx, Karl")
    assert heading_key("corpname", "Marx, Karl") != heading_key("persname", "Marx, Karl")


def test_key_rejects_other_elements():
    with pytest.raises(ValueError):
        heading_key("unittitle", "x")


# --- extract ------------------------------------------------------------------------------------

EAD = """<ead xmlns="urn:isbn:1-931666-22-9"><archdesc level="collection">
<did><origination label="Creator"><persname source="VIAF" authfilenumber="49228757">Marx, Karl</persname></origination>
<unittitle>Letters to <persname>Engels, F.</persname></unittitle></did>
<controlaccess><persname role="subject" source="ingest">Fanelli,  Giuseppe</persname>
<geogname role="country of origin" source="iso-3166" authfilenumber="NL">Netherlands</geogname>
<genreform source="ingest">Posters</genreform></controlaccess>
<dsc><c level="file"><controlaccess><genreform source="ingest">Posters</genreform></controlaccess></c></dsc>
</archdesc></ead>"""


def test_extract_takes_only_linked_names():
    names = list(extract.linked_names(ET.fromstring(EAD)))
    assert [(t, h, c) for t, h, c, *_ in names] == [
        ("persname", "Marx, Karl", "origination"),
        ("persname", "Fanelli, Giuseppe", "controlaccess"),
        ("geogname", "Netherlands", "controlaccess"),
        ("genreform", "Posters", "controlaccess"),
        ("genreform", "Posters", "controlaccess"),
    ]


def test_collect_counts_per_key_and_archive():
    root = ET.fromstring(EAD)
    headings, occurrences = extract.collect([("ARCH1", root), ("ARCH2", root)])
    posters = next(h for h in headings if h["heading"] == "Posters")
    assert posters["occurrences"] == 4 and posters["archives"] == 2 and posters["sources"] == "ingest"
    marx = next(h for h in headings if h["heading"] == "Marx, Karl")
    assert marx["authority_ids"] == "VIAF:49228757"
    rows = [o for o in occurrences if o["key"] == posters["key"]]
    assert [(o["archive"], o["count"]) for o in rows] == [("ARCH1", 2), ("ARCH2", 2)]


# --- match --------------------------------------------------------------------------------------

class FakeLookups(match.Lookups):
    def __init__(self):
        super().__init__(cache_path=None)
        self.data = {
            "P214": {"49228757": ["Q9061"], "68928644": ["Q34787"], "80067085": []},
            "P297": {"NL": ["Q29999"], "DE": ["Q183"]},
            "places": {"Netherlands": ["567354", "567897"], "Germany": ["98565"], "Atlantis": ["1"]},
            "search": {"Strikes": [["Q49776", "strike", ""]], "Labour conflicts": []},
        }

    def search(self, text):  # never the network: CI runs these tests offline
        return [tuple(x) for x in self.data["search"].get(text, [])]

    def _by_property(self, prop, values):
        return {v: self.data[prop].get(v, []) for v in values}


PLACE_QIDS = {"567354": ("dominant", "Q55"), "567897": ("dominant", "Q55"), "98565": ("exact", "Q183"),
              "1": ("unclear", "")}
DRAFTS = {("genreform", "Posters"): {"target": "http://vocab.getty.edu/aat/300027221", "label": "posters",
                                     "note": ""}}


def heading(tag, text, ids="", sources="ingest", occ=1):
    return {"key": heading_key(tag, text), "tag": tag, "heading": text, "sources": sources,
            "authority_ids": ids, "occurrences": str(occ), "archives": "1"}


def decide(h):
    return match.decide(h, FakeLookups(), FakeLookups().data["places"], PLACE_QIDS, DRAFTS)


def test_viaf_to_wikidata_also_when_filed_under_ingest():
    assert decide(heading("persname", "Marx, Karl", "VIAF:49228757"))["target"] == WD + "Q9061"
    engels = decide(heading("persname", "Engels, Friedrich", "ingest:68928644"))
    assert (engels["state"], engels["target"], engels["method"]) == ("exact", WD + "Q34787", "viaf-p214")
    lenin = decide(heading("persname", "Lenin, N.", "VIAF:80067085"))
    assert lenin["state"] == "unclear" and "not on any Wikidata item" in lenin["note"]


def test_nl_amisg_is_the_iisg_authority():
    row = decide(heading("persname", "Algra, Yke", "NL-AmISG:2029696"))
    assert row["state"] == "exact"
    assert row["iisg_authority"] == "https://iisg.amsterdam/authority/person/2029696"


def test_place_route_beats_iso_and_notes_the_difference():
    row = decide(heading("geogname", "Netherlands", "iso-3166:NL", "iso-3166"))
    assert (row["state"], row["target"], row["method"]) == ("dominant", WD + "Q55", "iisg-place-authority")
    assert "Q29999" in row["note"]
    assert len(row["iisg_authority"].split()) == 2
    germany = decide(heading("geogname", "Germany", "ingest:DE"))
    assert (germany["state"], germany["note"]) == ("exact", "")


def test_unlinked_place_falls_back_to_iso_or_stays_unclear():
    assert decide(heading("geogname", "Atlantis"))["state"] == "unclear"
    nowhere = decide(heading("geogname", "Nowhere", "ingest:DE"))
    assert (nowhere["state"], nowhere["method"]) == ("exact", "iso3166-p297")


def test_drafts_are_proposed_and_topics_get_candidates_only():
    posters = decide(heading("genreform", "Posters"))
    assert (posters["state"], posters["method"]) == ("proposed", "draft")
    topic = decide(heading("subject", "Strikes/Labour conflicts"))
    assert topic["state"] == "unclear" and topic["target"] == ""
    assert topic["candidates"] == "Strikes = Q49776 strike | Labour conflicts = ?"


AUTHORITIES = {
    "Bakunin, Michail Aleksandrovič": {"person": [["4100", ["http://viaf.org/viaf/68928644"]]]},
    "Fanelli, Giuseppe": {"person": [["4200", []]]},
    "Smit, Jan": {"person": [["1", []], ["2", []]]},
    "Education": {"organization": [["77", []]]},
}


def decide_agent(h):
    return match.decide(h, FakeLookups(), {}, {}, {}, AUTHORITIES)


def test_person_through_iisg_authority_and_its_viaf():
    row = decide_agent(heading("persname", "Bakunin, Michail Aleksandrovič"))
    assert row["state"] == "exact" and row["method"] == "iisg-authority-heading viaf-p214"
    assert row["iisg_authority"] == "https://iisg.amsterdam/authority/person/4100"
    assert (row["target"], row["evidence"]) == (WD + "Q34787", "http://viaf.org/viaf/68928644")
    plain = decide_agent(heading("persname", "Fanelli, Giuseppe"))
    assert (plain["state"], plain["method"], plain["target"]) == ("exact", "iisg-authority-heading", "")


def test_agent_authority_must_be_unique_and_of_the_same_kind():
    smit = decide_agent(heading("persname", "Smit, Jan"))
    assert smit["state"] == "unclear" and "2 IISG person authorities" in smit["note"]
    assert decide_agent(heading("persname", "Education")) is None  # only an organisation has it
    assert decide_agent(heading("persname", "Nobody, A.")) is None


def test_catalogue_viaf_that_differs_from_the_authority_is_noted():
    row = decide_agent(heading("persname", "Bakunin, Michail Aleksandrovič", "VIAF:49228757", "VIAF"))
    assert "differs from the authority's VIAF" in row["note"]
    assert row["target"] == ""  # two VIAF ids, two Wikidata items: not linked


def test_suggestions():
    hs = [heading("persname", "Engels, Friedrich", "ingest:68928644"),
          heading("genreform", "Posters", occ=41),
          heading("subject", "Education", occ=333), heading("corpname", "Education", occ=2),
          heading("geogname", "Netherlands", "iso-3166:NL", "iso-3166")]
    ms = {h["key"]: r for h in hs if (r := decide(h))}
    rows = {r["suggestion_id"]: r for r in match.suggestions(hs, ms, {hs[1]["key"]: ["ARCH1", "ARCH2"]})}
    fix = rows[f"{hs[0]['key']}:fix-source"]
    assert (fix["proposed_source"], fix["proposed_authority_id"]) == ("VIAF", "68928644")
    add = rows[f"{hs[1]['key']}:add-id"]
    assert (add["proposed_source"], add["proposed_authority_id"], add["confidence"]) == ("aat", "300027221", "proposed")
    assert add["example_archives"] == "ARCH1 ARCH2" and add["aspace_type"] == "subject"
    assert "corpname (2x)" in rows[f"{hs[2]['key']}:check-type"]["note"]
    assert "subject (333x)" in rows[f"{hs[3]['key']}:check-type"]["note"]
    assert not any(k.startswith(hs[4]["key"]) for k in rows)  # already has an id


def write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def test_run_keeps_hand_rows(tmp_path):
    hs = [heading("genreform", "Posters"), heading("geogname", "Germany", "ingest:DE")]
    write(tmp_path / "headings.csv", hs)
    write(tmp_path / "occurrences.csv", [{"key": hs[0]["key"], "archive": "ARCH1", "context": "controlaccess",
                                          "role": "", "source": "ingest", "authfilenumber": "", "count": 1}])
    hand = {f: "" for f in match.MATCH_FIELDS}
    hand.update(key=hs[0]["key"], tag="genreform", heading="Posters", state="exact",
                target="http://vocab.getty.edu/aat/300027221", source="iisg", note="checked")
    gone = {**hand, "key": "genreform-0000000000000000", "heading": "Gone"}
    write(tmp_path / "matches.csv", [hand, gone])
    match.PLACES_MATCH, old = tmp_path / "places.csv", match.PLACES_MATCH
    try:
        write(match.PLACES_MATCH, [{"place_id": "98565", "state": "exact", "qid": "Q183", "heading_lang": "",
                                    "source": "matcher", "note": ""}])
        match.run(tmp_path, lookups=FakeLookups())
    finally:
        match.PLACES_MATCH = old
    rows = {r["key"]: r for r in csv.DictReader((tmp_path / "matches.csv").open(encoding="utf-8"))}
    assert rows[hs[0]["key"]]["source"] == "iisg" and rows[hs[0]["key"]]["note"] == "checked"
    assert "no longer in the archives" in rows["genreform-0000000000000000"]["note"]
    assert rows[hs[1]["key"]]["target"] == WD + "Q183"
    sugg = list(csv.DictReader((tmp_path / "suggestions.csv").open(encoding="utf-8")))
    assert {s["action"] for s in sugg} == {"add-id", "fix-source"}


# --- rdf ----------------------------------------------------------------------------------------

def test_rdf_links_only_linked_states(tmp_path):
    hs = [heading("persname", "Marx, Karl", "VIAF:49228757", "VIAF"),
          heading("genreform", "Posters"),
          heading("geogname", "Netherlands", "iso-3166:NL", "iso-3166"),
          heading("persname", "Fanelli, Giuseppe")]
    write(tmp_path / "headings.csv", hs)
    ms = [r for h in hs if (r := decide(h))]
    write(tmp_path / "matches.csv", ms)
    g = Graph()
    assert rdf.apply(g, tmp_path) == 2
    marx = ARCHIVE_NAME[hs[0]["key"]]
    assert set(g.objects(marx, URIRef(SDO + "sameAs"))) == {
        URIRef("http://viaf.org/viaf/49228757"), URIRef(WD + "Q9061")}
    assert (marx, URIRef(SDO + "name"), Literal("Marx, Karl", lang="und")) in g
    nl = set(g.objects(ARCHIVE_NAME[hs[2]["key"]], URIRef(SDO + "sameAs")))
    assert URIRef(WD + "Q55") in nl and URIRef("https://iisg.amsterdam/authority/place/567354") in nl
    assert (ARCHIVE_NAME[hs[1]["key"]], None, None) not in g  # proposed: not linked
    assert rdf.apply(Graph(), tmp_path / "missing") == 0


PROV = "http://www.w3.org/ns/prov#"
RDFNS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
ACT = "https://iisg.amsterdam/id/activity/archive-names/"


def test_rdf_provenance(tmp_path):
    hs = [heading("persname", "Marx, Karl", "VIAF:49228757", "VIAF"),
          heading("persname", "Bakunin, Michail Aleksandrovič")]
    write(tmp_path / "headings.csv", hs)
    write(tmp_path / "matches.csv", [decide_agent(h) for h in hs])
    (tmp_path / "snapshot.json").write_text('{"extract": {"ended": "2026-12-24T07:39:48+00:00"}, '
                                            '"match": {"started": "2026-12-24T09:00:00+00:00", '
                                            '"ended": "2026-12-24T09:10:00+00:00"}}')
    g = Graph()
    rdf.apply(g, tmp_path)

    def statement(subject, obj):
        found = [st for st in g.subjects(URIRef(RDFNS + "object"), URIRef(obj))
                 if (st, URIRef(RDFNS + "subject"), subject) in g]
        assert len(found) == 1
        return found[0]

    marx, bakunin = ARCHIVE_NAME[hs[0]["key"]], ARCHIVE_NAME[hs[1]["key"]]
    st = statement(marx, "http://viaf.org/viaf/49228757")
    assert (st, URIRef(PROV + "wasGeneratedBy"), URIRef(ACT + "catalogue-id")) in g
    assert (st, URIRef(RDFNS + "predicate"), URIRef(SDO + "sameAs")) in g
    wd = statement(bakunin, WD + "Q34787")
    assert (wd, URIRef(PROV + "wasGeneratedBy"), URIRef(ACT + "viaf-p214")) in g
    assert (wd, URIRef(PROV + "wasDerivedFrom"), URIRef("http://viaf.org/viaf/68928644")) in g
    auth = statement(bakunin, "https://iisg.amsterdam/authority/person/4100")
    assert (auth, URIRef(PROV + "wasGeneratedBy"), URIRef(ACT + "iisg-authority-heading")) in g

    act = URIRef(ACT + "viaf-p214")
    assert set(g.objects(act, URIRef(PROV + "endedAtTime"))) == {
        Literal("2026-12-24T09:10:00+00:00", datatype=URIRef("http://www.w3.org/2001/XMLSchema#dateTime"))}
    assert (act, URIRef(PROV + "wasInformedBy"), URIRef(ACT + "catalogue-id")) in g
    assoc = next(g.objects(act, URIRef(PROV + "qualifiedAssociation")))
    assert (assoc, URIRef(PROV + "hadPlan"), URIRef("https://iisg.amsterdam/id/plan/archive-names/viaf-p214")) in g
    assert (assoc, URIRef(PROV + "agent"), URIRef("https://iisg.amsterdam/id/software/authorities-etl")) in g


def test_hand_rows_are_generated_by_review(tmp_path):
    h = heading("genreform", "Posters")
    write(tmp_path / "headings.csv", [h])
    row = {f: "" for f in match.MATCH_FIELDS}
    row.update(key=h["key"], tag="genreform", heading="Posters", state="exact", method="draft",
               target="http://vocab.getty.edu/aat/300027221", source="iisg")
    write(tmp_path / "matches.csv", [row])
    g = Graph()
    assert rdf.apply(g, tmp_path) == 1
    st = next(g.subjects(URIRef(RDFNS + "object"), URIRef("http://vocab.getty.edu/aat/300027221")))
    assert (st, URIRef(PROV + "wasGeneratedBy"), URIRef(ACT + "iisg-review")) in g
