"""Offline checks of the real command, including the existing default export."""
import os
from pathlib import Path
import subprocess
import sys

from rdflib import Graph, URIRef
from rdflib.compare import isomorphic

ROOT = Path(__file__).resolve().parents[1]
# Deny socket access in every child, even outside Docker's network isolation.
BLOCK_NETWORK = """
import socket
class OfflineSocket:
    def __init__(self, *args, **kwargs):
        raise RuntimeError('Network access forbidden in offline CLI tests')
socket.socket = OfflineSocket
from authorities_etl.cli import main
raise SystemExit(main())
"""


def run_cli(tmp_path, *args):
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, "-c", BLOCK_NETWORK, *map(str, args)],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )


def test_default_and_stream_preserve_fixture_rdf(tmp_path):
    turtle = tmp_path / "default.ttl"
    nt = tmp_path / "data.nt"
    default = run_cli(tmp_path, "--out", turtle)
    assert default.returncode == 0, default.stderr
    stream = run_cli(tmp_path, "--stream", "--batch-size", "2", "--out", nt)
    assert stream.returncode == 0, stream.stderr
    expected = Graph().parse(turtle, format="turtle")
    actual = Graph().parse(nt, format="nt")
    assert len(actual) > 0
    assert isomorphic(expected, actual)
    assert URIRef("https://iisg.amsterdam/authority/topic/980") in set(actual.subjects())
    stdout = run_cli(tmp_path)
    assert stdout.returncode == 0, stdout.stderr
    assert isomorphic(expected, Graph().parse(data=stdout.stdout, format="turtle"))


def test_record_selection_and_limit(tmp_path):
    nt = tmp_path / "data.nt"
    result = run_cli(tmp_path, "--record-id", "980", "--limit", "1", "--stream", "--out", nt)
    assert result.returncode == 0, result.stderr
    graph = Graph().parse(nt, format="nt")
    items = {s for s in graph.subjects() if str(s).startswith("https://iisg.amsterdam/authority/")}
    assert items == {URIRef("https://iisg.amsterdam/authority/topic/980")}


def test_stream_requires_output(tmp_path):
    result = run_cli(tmp_path, "--stream")
    assert result.returncode == 2
    assert "--stream requires --out" in result.stderr


def test_missing_output_directory_fails(tmp_path):
    result = run_cli(tmp_path, "--stream", "--out", tmp_path / "missing" / "data.nt")
    assert result.returncode != 0
