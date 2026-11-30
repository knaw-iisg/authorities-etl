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
print(f"Offline runtime check passed: {len(actual)} RDF triples")
