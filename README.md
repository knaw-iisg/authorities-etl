# authorities-etl

Maps IISG's MARC authority records (persons, organizations, events, places,
topics, periods, forms, uniform titles) to RDF. Investigated via
[rlzijdeman/auth2sdo-py](https://github.com/rlzijdeman/auth2sdo-py) (a prior
faithful port of an existing XSLT, plus a full 615K-record harvest
characterizing the data), but built fresh here with no code or structural
dependency on that XSLT or its port -- see the field-mapping table below for
where this deliberately differs.

**Why this repo matters for the other three:** biblio-etl, archive-marc-etl and
archive-etl all mint locally-scoped authority IRIs
(`https://iisg.amsterdam/authority/person/<id>`, `.../organization/<id>`,
`.../place/<id>`, `.../topic/<id>`, `.../period/<id>`, `.../form/<id>`,
`.../title/<id>`, `.../event/<id>`) with no name or `sameAs` of their own --
this pipeline mints IRIs under those *exact same* namespaces from the
authority records those ids actually refer to. Merge the graphs and those
previously-bare IRIs get real names, alternate names, and VIAF/LoC links.

## Public instance

This pipeline's output is merged with six others into a single public
knowledge graph, browsable at **https://kb.zijdeman.nl** and queryable
directly at **https://sparql.zijdeman.nl** (or via QLever's own query UI
at **https://kg.zijdeman.nl**) -- see
[iisg-kb-viewer](https://github.com/knaw-iisg/iisg-kb-viewer) and
[triplestore](https://github.com/knaw-iisg/triplestore).

## Field mapping

| MARC tag(s) | RDF |
|---|---|
| `001` | forms the record's URI, together with the heading type below |
| `035 $a` | `sdo:sameAs` to VIAF or `id.loc.gov`, when the source is `VIAF`/`DLC` |
| `100` | `sdo:Person`, minted under `person:` |
| `110` | `sdo:Organization`, minted under `organization:` |
| `111 $a $d $c` | `sdo:Event`, minted under `event:` (subfields joined) |
| `130` | `sdo:CreativeWorkSeries`, minted under `title:` |
| `148` | `sdo:DefinedTerm`, minted under `period:` |
| `150` | `sdo:DefinedTerm`, minted under `topic:` |
| `151` | `sdo:Place`, minted under `place:` |
| `155` | `sdo:DefinedTerm`, minted under `form:` |
| `4XX`/`5XX` family (400/410/411/430/448/450/451/455, 500/510/511/530/548/550/551/555) | `sdo:alternateName` |
| `040`, `901`, others | not mapped |

**Deliberate differences from the XSLT this was investigated via** (see
`heading.py`/`sameas.py` docstrings for the full reasoning):
- **Every heading tag mints under its own type-specific namespace.** The
  original only special-cases 100/110/111 for URI-typing; every other
  heading (148/150/151/155, and 130 -- which the original doesn't map at
  all) falls back to a generic `.../NotDeterminedYet/<id>` IRI, confirmed
  against a live 151 (place) record. Using the same `topic:`/`period:`/
  `place:`/`form:`/`title:` namespaces biblio-etl already mints IRIs under
  is the whole point of this repo -- see above.
- **035 DLC `sameAs` doesn't auto-prepend `sh`.** The original always adds
  a literal `sh` to the id after `)`, which double-prefixes a value that
  already has one. This version uses the id verbatim. Spot-checked against
  one real record (see `sameas.py`) where the un-prefixed form resolves and
  the auto-prefixed form doesn't -- not proof this is always right, flagged
  as worth re-checking if a future `sameAs` doesn't resolve.

`sdo:name` is not language-tagged: authority headings carry no reliable
per-record language indicator.

## Archive headings

`authorities_etl/archive_names/` matches the persons, organisations, places, topics and forms
linked to IISG's archives (EAD from ArchivesSpace) to IISG's own authorities, VIAF, Wikidata and
AAT. Whole runs of the CLI add these links as `archive-name:<key>` resources, with PROV-O
provenance per link. The same run writes `suggestions.csv`, a file for ArchivesSpace staff with
the authority ids the catalogue could take over. The match is run by hand; the pipeline reads
only the snapshot in `static/archive-names/`. That folder's README covers the files, the key and
the provenance.

## Install

```bash
python -m venv .venv
.venv/bin/pip install -e ".[test]"
```

## Run

```bash
# All sample records under static/authority/sourceData/:
python -m authorities_etl.cli --source fixtures --out authorities.ttl

# Live OAI-PMH (set=iish.evergreen.authority), one record by control number:
python -m authorities_etl.cli --source oai --record-id 980
```

## Test

```bash
.venv/bin/pytest
```

## Container and LDMax execution

The operator confirmed these delivery settings on 29 November 2026:
upstream `knaw-iisg/authorities-etl`, personal fork
`mightymax/authorities-etl`, ETL ID `authorities-etl`, existing LDMax dataset
slug `authorities` under `iisg`, and public image
`ghcr.io/mightymax/authorities-etl`. Publication is requested from the reviewed
contribution commit. Image publication and deployment are separate operations.

The existing streaming export already writes N-Triples. It includes all mapped
authority types from the selected source, without adding legacy exports. The
default remains Turtle, including when an output filename ends in `.nt` unless
`--stream` is supplied. The complete production command is:

```sh
python -m authorities_etl.cli --source oai --stream --out /work/output/data.nt
```

The CLI uses bounded batches (500 records by default) in streaming mode. Source
requests currently need no application credentials. Never bake credentials into
the image; any future source credentials belong in runtime secret configuration.
The image retains Python for Airflow's injected runner and contains no Airflow.
The Docker build context allows only application code, packaging, fixture JSON,
and tests. Local data, environment files, credentials and Git history are excluded.

The image uses UID `10001`, group `0`. The current Airflow extraction container
also uses `10001:0`; its transfer worker uses `50000:0` and the pod has
`fsGroup: 0`. The shared runner creates `/work/output`. For direct CLI use,
the caller must create the output directory first. Mounts hide image directory
permissions: the mounted work/output directory must be writable by UID 10001
and group 0 (for example owner `10001:0`, mode `0770`, or a group-writable
parent with setgid). Mount `/tmp` writable as well. No raw files or caches are
written under `/app`; OAI records are processed in memory and checkpoints are
written next to the output file.

Build and test both platforms from this checkout:

```sh
for ARCH in amd64 arm64; do
  docker buildx build --platform "linux/$ARCH" --target test \
    --build-arg VCS_REF=local-uncommitted --load -t "authorities-etl:test-$ARCH" .
  docker buildx build --platform "linux/$ARCH" --target runtime \
    --build-arg VCS_REF=local-uncommitted --load -t "authorities-etl:$ARCH" .
  for UID_GID in 10001:0 50000:0; do
    docker run --rm --platform "linux/$ARCH" --network none --read-only \
      --tmpfs /tmp --tmpfs /work/output:uid=10001,gid=0,mode=0770 \
      --user "$UID_GID" --entrypoint python "authorities-etl:$ARCH" \
      /app/container_smoke.py
  done
done
```

The test stage runs pytest with networking disabled. CLI tests compare parsed
streaming N-Triples, default Turtle files and stdout, and check record selection
and output failures. The runtime check executes the actual CLI, parses nonempty
RDF and compares Turtle/N-Triples graphs with a read-only root filesystem.
Duplicate statements across batches are allowed; RDF equivalence is checked.

## Image releases

`.github/workflows/docker.yml` tests PRs, `ldmax/**` pushes and manual runs;
these runs do not publish. Only a pushed `vMAJOR.MINOR.PATCH` Git tag publishes,
and its commit must be an ancestor of `origin/main`. After review and merge,
a maintainer can create a new unused release tag. The workflow uses the
repository owner's GHCR namespace and `GITHUB_TOKEN`, with no stored publishing
PAT. It tests both architectures, rejects existing immutable tags, publishes a
multi-arch version/full-commit index, checks the indexes and runs the published
digest offline on both platforms before moving `latest`. The OCI revision label
records the full source commit. Protect release tags and restrict release access.

The authorized first manual image publication can use the approved contribution
commit before merge. This does not create a Git release tag or merge the PR.
Check authenticated remote image tags before selecting an unused image version;
`0.1.0` in project metadata does not reserve a release. From a clean approved
commit, set `IMAGE`, `VERSION`, and `REVISION` and build:

```sh
IMAGE=ghcr.io/mightymax/authorities-etl
VERSION=v0.1.0 # only after checking that this remote image tag is unused
REVISION=$(git rev-parse HEAD)
docker buildx build --platform linux/amd64,linux/arm64 --target runtime \
  --build-arg VCS_REF="$REVISION" \
  --build-arg SOURCE_URL=https://github.com/mightymax/authorities-etl \
  --push -t "$IMAGE:$VERSION" -t "$IMAGE:sha-$REVISION" .
```

Use an already authenticated Docker credential store. Verify that version and
commit tags resolve to the same index with both platforms and the expected OCI
revision. Pull that digest and run the offline runtime checks on both platforms
before moving `latest` with `docker buildx imagetools create --tag
"$IMAGE:latest" "$IMAGE@sha256:<verified-index-digest>"`. Verify all three tags
again. Never overwrite immutable version/commit tags. Local uncommitted builds
are development artifacts, not releases. The base image tag and Python dependency
ranges currently float, following the reference ETLs; deployment pins the built
index digest, while dependency/base pinning would improve rebuild repeatability.

GHCR package visibility is separate from repository visibility. Confirm public
visibility in the package settings and verify anonymous token access, index,
platform manifests and image configs, as well as authenticated Docker pulls.
A successful authenticated push alone does not make the DAG ready. Package
settings: https://github.com/users/mightymax/packages/container/authorities-etl/settings

## Airflow handover and limitations

Copy-ready entry for the shared registry (not installed by this contribution):

```yaml
etls:
  - etl_id: authorities-etl
    dataset_name: authorities
    image: ghcr.io/mightymax/authorities-etl:latest
    command: >-
      python -m authorities_etl.cli --source oai --stream --out /work/output/data.nt
    schedule: null
```

The shared runtime must still resolve exactly one existing `iisg/authorities`
dataset before harvesting; the confirmed slug is not an existence check.
New DAGs are manual and paused. `test_run: true` stops after RDF validation;
`--limit` restricts harvesting independently of publication. Airflow owns
validation, LDMax publication and the shared QLever refresh. It resolves `latest`
once to a multi-arch digest per run; routine ETL image releases need no Airflow
image rebuild. Adding this registry entry and deploying the Airflow handover
are separate integration/`ldmax-etl` tasks requiring their own authorization.
No source-secret wiring is currently needed.

HTTP errors fail after retries; malformed XML, mapping errors and filesystem
errors propagate as failed processes. The existing harvester can silently stop
on OAI protocol-error or missing ListRecords documents, does not reject repeating
resumption tokens, and skips records without usable headings/control numbers.
Checkpoint files are removed after normal streaming return, including limited
runs; resume appends to an existing output without checking continuity or
compatibility. These are existing source/completion limitations, unchanged here.
This ETL does not emit a completion manifest. A successful unrestricted command
therefore defaults to complete for shared-runtime publication; `--limit`,
`--record-id` or `--resume-token` marks it partial. That default is not independent
proof of source exhaustion. No live harvest or dataset publication is part of
these offline checks.

Preparation validation (29 November 2026): both Linux architectures passed all
22 pytest tests. Both runtime images passed the offline/read-only smoke check as
`10001:0` and `50000:0`: nine fixture records produced 63 N-Triples statements,
equivalent to the 47 unique triples in default Turtle. One existing pytest/RDFLib
namespace-introspection warning was reported. No live source or LDMax writes
were performed. These checks used `local-uncommitted` development labels;
release acceptance must repeat the runtime check against the published digest.
