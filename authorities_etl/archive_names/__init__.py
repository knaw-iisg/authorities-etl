"""Archive headings -> identifiers, and suggestions for ArchivesSpace.

IISG's archives (EAD from ArchivesSpace) name persons, organisations,
places, topics and forms, mostly without an authority id. This package
matches those headings to Wikidata, AAT and IISG's own authorities, and
writes the results in two forms:

- links for the RDF, which this repo controls (``rdf.py``);
- a suggestion file for ArchivesSpace staff, who decide what goes into the
  catalogue.

Run by hand, like ``place_match``; the nightly pipeline only reads the
snapshot under ``static/archive-names/``::

    python -m authorities_etl.archive_names extract   # harvest EAD -> headings.csv, occurrences.csv
    python -m authorities_etl.archive_names match     # -> matches.csv, suggestions.csv

See ``static/archive-names/README.md`` for the files and their columns.
"""
