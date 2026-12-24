# Archive headings: matches and suggestions for ArchivesSpace

IISG's archives (EAD exported from ArchivesSpace, harvested over OAI-PMH) name persons,
organisations, places, topics and forms. Most of these names carry no authority id. The files in
this folder match them to Wikidata, AAT and IISG's own authorities. The results are used in two
ways:

- **RDF links** that this repo publishes (`authorities_etl/archive_names/rdf.py`);
- **suggestions for ArchivesSpace staff** (`suggestions.csv`), who decide what goes into the
  catalogue. Once an id is in ArchivesSpace, it arrives in the EAD and takes over from the match.

Only names directly under `<origination>` or `<controlaccess>` are covered: those are ArchivesSpace
agent and subject records. Names tagged inside titles and notes have no record behind them.

| File | Who writes it | One row per |
|---|---|---|
| `headings.csv` | `extract` step | heading key |
| `occurrences.csv` | `extract` step | key, archive and place in the EAD |
| `drafts.csv` | people | hand-drafted target (now: genre/form → AAT) |
| `matches.csv` | `match` step; people correct it | matched key |
| `suggestions.csv` | `match` step only | suggestion |
| `snapshot.json` | both steps | step: when it ran (and for `extract`: endpoint, set, records) |

To regenerate: `python -m authorities_etl.archive_names extract` (a full OAI harvest, slow), then
`python -m authorities_etl.archive_names match`. Lookups are cached in
`derived/archive-names-cache.json` (gitignored).

## The key

The EAD has no ArchivesSpace record numbers, so a heading is identified by its element and its
exact text: `key = <element>-<first 16 hex of SHA-1("<element>\t<heading>")>`, after NFC and
whitespace normalisation (`authorities_etl/archive_names/keys.py`). The exporter writes the
element from the record type (`persname` = agent_person, `corpname` = agent_corporate_entity,
`famname` = agent_family, `subject`/`geogname`/`genreform`/... = subject) and the text from the
record's heading (`sort_name`, or the subject's terms). A list exported from ArchivesSpace later
(record URI, type, heading) therefore gives the same keys, and joins to these files without fuzzy
matching. Its record URIs go into `aspace_uri` in `suggestions.csv`.

`@source` is not part of the key, because accepting a suggestion changes it. Two ArchivesSpace
records with the same type and heading share a key; that only shows up once the list is there.

## `headings.csv`

`key,tag,heading,sources,authority_ids,occurrences,archives`

- `sources`: every `@source` seen with the key (`ingest` is ArchivesSpace's "Unspecified ingested
  source").
- `authority_ids`: every `source:authfilenumber` pair, e.g. `VIAF:49228757`, `iso-3166:NL`.
- `occurrences` / `archives`: how often, and in how many archives, the heading is used.

## `matches.csv`

`key,tag,heading,state,target,method,evidence,iisg_authority,candidates,source,note`

- `state`: `exact` or `dominant` (linked in the RDF), `proposed` (a draft to review; not linked),
  `unclear` (no target; not linked).
- `target`: a Wikidata item or AAT concept.
- `method`: the steps that led to the match, space-separated: `viaf-p214` (the VIAF id is on
  that Wikidata item), `iisg-authority-id` (`NL-AmISG` id = IISG authority number),
  `iisg-authority-heading` (the only IISG person or organisation authority with exactly this
  heading; its VIAF link from MARC 035 then gives Wikidata), `iisg-place-authority` (an IISG place authority has the
  same heading; its Wikidata match from `static/places/` is used), `iso3166-p297`, `draft`,
  `label-search` (topics: one Wikidata search hit per part of the heading, in `candidates`).
- `evidence`: the IRIs the target was derived from (the VIAF id behind a Wikidata item, the IISG
  place authorities behind a place).
- `iisg_authority`: IISG authorities with the same heading or number.
- `source`: `matcher`, or `iisg` for a hand correction. The match step never overwrites `iisg`
  rows. To correct a row: set `target` and `state` (`unclear` to unlink), set `source=iisg`, say
  why in `note`. To accept a draft, set its `state` to `exact` and `source=iisg`.

Persons and organisations are matched by catalogue id or by exact heading against IISG's authority
file. Several authorities with the same heading leave the name `unclear` (ambiguous). A name with
neither is left out of `matches.csv`.

## `suggestions.csv`

`suggestion_id,action,aspace_type,heading,current_source,current_authority_id,proposed_source,`
`proposed_authority_id,proposed_uri,confidence,method,occurrences,archives,example_archives,note,aspace_uri`

- `action`:
  - `add-id`: give the record this authority id (`confidence` is the match state). For a person
    or organisation matched through IISG's authority file, this is the IISG authority number
    (`NL-AmISG`, as the catalogue already uses for one name); `note` gives the Wikidata item its
    VIAF leads to;
  - `fix-source`: the record has an id but its source says `ingest` (a VIAF number, or an ISO
    3166 code);
  - `check-type`: the same heading is also used as another kind of record (e.g. "Education" as
    a topic and as an organisation), so one of them may have the wrong type.
- `proposed_source` uses ArchivesSpace's source values. `aat` is in ArchivesSpace's default subject
  sources; `wikidata` is not in its default name or subject sources and would have to be added
  to those controlled value lists.
- `suggestion_id` (`<key>:<action>`) stays the same across runs, so a decision on a suggestion
  can be kept with it.
- `aspace_uri`: empty until a list of ArchivesSpace records is available.

## Provenance in the RDF

`authorities_etl/archive_names/rdf.py` writes each heading with a link as `archive-name:<key>`
with `sdo:sameAs` to its links. Every such link is also an `rdf:Statement` that is a
`prov:Entity`:

```turtle
archive-name:persname-…/sameAs/…  a rdf:Statement, prov:Entity ;
    rdf:subject archive-name:persname-… ; rdf:predicate sdo:sameAs ; rdf:object wd:Q34787 ;
    prov:wasGeneratedBy <https://iisg.amsterdam/id/activity/archive-names/viaf-p214> ;
    prov:wasDerivedFrom viaf:68928644 ;
    sdo:description "exact: one candidate"@en .
```

There is one `prov:Activity` per method (`catalogue-id`, `iisg-authority-id`,
`iisg-authority-heading`, `viaf-p214`, `iisg-place-authority`, `iso3166-p297`, `iisg-review`). Each
has its start and end time from `snapshot.json`, the datasets it `prov:used`, and a
`prov:qualifiedAssociation` with the software agent (`https://iisg.amsterdam/id/software/authorities-etl`)
and the method as `prov:Plan` (`https://iisg.amsterdam/id/plan/archive-names/<method>`, with a
description). Match activities were `prov:wasInformedBy` the `catalogue-id` activity, the
extraction. Rows corrected by hand (`source=iisg`) are generated by `iisg-review`.
