# Historical repository map results

These figures were reported in the original README. The raw run outputs are
unavailable in this checkout. The file and symbol questions measure whether a
name appeared in the map. For edit locations, see [the parent-side line
benchmark](LOCATE.md).

**File/question-level results** — 183 questions across 21 repos, using an oracle
that does not consult the index (directory listing, `git grep`, or the file):

| Arm | Accuracy | Tokens |
|---|---|---|
| map, 1 call | 91% | 304k |
| **map, 2 calls** | **92%** | **304k** |
| grep + read | 68% | 712k |

That dataset reported 92% at **2.34x lower cost**. This is file/question-level
accuracy, not line-level edit localization; results vary by repository and task.

| Files | map | grep |
|---|---|---|
| under 150 | **99%** | 78% |
| 150–600 | **93%** | 63% |
| 600–2,000 | **77%** | 50% |
| 2,000+ | **75%** | 50% |

**Scale** — 210 public repositories, 81M LOC indexed, zero budget violations in
276 renders. Largest single repo: 53,328 files / 5.7M LOC, cold index 6.4s, map
render 281ms, warm cache 3.2s.

**Against a directory listing**, measured on eslint (2,306 files):

| | `dir_list` | sightline |
|---|---|---|
| 60-entry listing | 3,375 tok | **973 tok** |
| Complete inventory (413) | 17,280 tok | **5,918 tok** |
| Whole repo (2,649) | 110,923 tok | **36,351 tok** |
| Symbol counts | none | **10,722** |
| Non-binary files | all | **all** |
| Latency | ~1 ms | 16 ms (85 with symbols) |
