# Video and annotation examples

Eight complete two-minute videos, with the full ground-truth JSON for each.
The videos are copied byte-for-byte from the benchmark media in GCS (AV1 in MP4,
about 299 MB total). No cloud credentials are needed to use these local files.

All timestamps refer to the start of the full video. The focus intervals below
locate the moments shown in the supplied previews; the JSON covers the entire
video, including all entity, action, task, outcome and rationale records.

| Example | Video | Annotated JSON | Focus (seconds) |
| --- | --- | --- | --- |
| Hidden property | [MP4](videos/01-hidden-property.mp4) | [JSON](annotations/clip_0134119a0798.json) | 44.50–50.00 |
| Precision target | [MP4](videos/02-precision-target.mp4) | [JSON](annotations/clip_16caf1060596.json) | 32.42–38.30 |
| Obstacle / precondition | [MP4](videos/03-obstacle-precondition.mp4) | [JSON](annotations/clip_d7915d338a18.json) | 41.70–50.60 |
| Safety | [MP4](videos/04-safety.mp4) | [JSON](annotations/clip_d2e74111c776.json) | 50.90–56.80 |
| Containment | [MP4](videos/05-containment.mp4) | [JSON](annotations/clip_706d6f18928b.json) | 7.22–10.70 |
| State / readiness | [MP4](videos/06-state-readiness.mp4) | [JSON](annotations/clip_77c40ad6cfe7.json) | 87.75–100.50 |
| Downstream use | [MP4](videos/07-downstream-use.mp4) | [JSON](annotations/clip_b908b2980dba.json) | 58.90–60.40 and 73.55–77.80 |
| Arbitrary (control) | [MP4](videos/08-arbitrary-control.mp4) | [JSON](annotations/clip_06915d560b13.json) | 75.50–78.72 |

The JSON uses the evaluator's one-clip export format: `clips[0].annotations`
contains the taxonomy records, and `clips[0].metadata` identifies the clip and
its source interval. Filenames use the benchmark asset IDs for pairing.
The [manifest](manifest.json) maps categories to files and includes checksums.

Six references come from the reviewed human-comparison set. The hidden-property
and safety references come from the main reviewed benchmark set.
Annotation records are unchanged from the reviewed sources.

From the repository root, verify hashes, clip durations and taxonomy validity:

```sh
uv run pytest -q tests/test_examples.py
```

Evaluate predictions saved under matching asset-ID filenames:

```sh
uv run egoreality evaluate \
  --references data/examples/annotations \
  --predictions /path/to/predictions \
  --output-dir outputs/examples
```

Evaluation uses paid judge calls unless you supply a complete cache and select
`--replay-only`. To pair generated-run output, also use `--prediction-layout run`.

Videos may be opened in an AV1-capable player. Browser/GitHub playback support
varies; the MP4 files can also be downloaded directly.

## License and attribution

These videos, annotations and accompanying metadata are licensed by Sieve
under [CC BY-NC 4.0](../LICENSE). Reuse is permitted for noncommercial purposes
under the license terms. Credit **Sieve, EgoReality-Bench**, link to
[the repository](https://github.com/sieve-data/EgoReality-Bench-release) and
[the license](https://creativecommons.org/licenses/by-nc/4.0/), and indicate
changes when sharing adaptations.
