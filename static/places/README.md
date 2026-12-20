# Place names from Wikidata: snapshot

`authorities_etl/place_names.py` reads two CSV files from this folder to give place authorities
an `sdo:sameAs` to Wikidata and language-tagged names. The pipeline never queries Wikidata itself:
it reads only these files. Without them, place output stays as it was (heading as `sdo:name "…"@und`).

| File | Who writes it | Columns |
|---|---|---|
| `wikidata-match.csv` | the match script; people correct it | `place_id,state,qid,heading_lang,source,note` |
| `wikidata-names.csv` | the match script only | `qid,property,lang,value` |

- `state`: `exact` (one candidate with the same name), `dominant` (the clearest of several),
  `unclear` (ambiguous or no match; not linked).
- `heading_lang`: tag for the heading's bare name, e.g. `ru-Latn` for "Pjatigorsk"; empty means `und`.
- `source`: `matcher`, or `iisg` for a hand correction. The match script never overwrites `iisg` rows.
  To correct a place: set `qid` and `state` (or `state=unclear` to unlink it), set `source=iisg`,
  and say why in `note`.
- `property`: `name-native` (a name in the place's own official language), `name-audience` (the
  nl/en name) or `alternateName`.

Not every Wikidata alias is a name. The match script drops upper-case codes ("DE-NI", "NI"),
lower-case codes of 1–3 letters ("ke", "nl"), flag emoji ("🇰🇪"), phone codes ("+256") and
labelled codes ("003 (UN M.49 code)"). It keeps short names in mixed case ("Aix", "Bug", "Asd")
and names with digits ("10e arrondissement de Paris").

To regenerate both files: `python -m authorities_etl.place_match`. Lookups and fetched names are
cached under `derived/` (gitignored), so a rerun after a rule change is quick; delete
`derived/place-names-cache.json` to fetch fresh names from Wikidata.

The naming rules and the meaning of the states are explained at
<https://knaw-iisg.github.io/iisg-docs-metadata/reference/place-names/>.
