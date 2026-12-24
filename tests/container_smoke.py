"""Run the real fixture CLI and parse both exports under runtime restrictions."""
import subprocess
import sys
from pathlib import Path

from rdflib import Graph, URIRef
from rdflib.compare import isomorphic

output = Path("/work/output")
for args in (["--out", str(output / "default.ttl")],
             ["--stream", "--batch-size", "2", "--out", str(output / "data.nt")]):
    subprocess.run([sys.executable, "-m", "authorities_etl.cli", "--source", "fixtures", *args], check=True)
actual = Graph().parse(output / "data.nt", format="nt")
expected = Graph().parse(output / "default.ttl", format="turtle")
assert len(actual) > 0
assert isomorphic(expected, actual)
assert URIRef("https://iisg.amsterdam/authority/topic/980") in set(actual.subjects())
# A whole run adds the archive-heading links from static/archive-names/;
# without those files in the image it quietly adds none.
SAME_AS = URIRef("https://schema.org/sameAs")
archive_names = {s for s in actual.subjects(SAME_AS) if str(s).startswith("https://iisg.amsterdam/id/archive-name/")}
assert len(archive_names) > 1000, f"only {len(archive_names)} archive-name headings with sameAs"
assert (None, URIRef("http://www.w3.org/ns/prov#wasGeneratedBy"), None) in actual
print(f"Offline runtime check passed: {len(actual)} RDF triples, {len(archive_names)} archive headings linked")
