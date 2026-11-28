# Graph_Diff_Skill · `arch-graph-diff`

An agent skill for **reviewing AI-written code through logic diagrams instead of line-by-line diffs**.

1. **`init`** — build a decoupled 3-layer Excalidraw architecture atlas (L1 system loop → L2 subsystems → L3 fields/algorithms). Every node is *value-first*: plain-language purpose first, exact source symbol in `(parentheses)` last.
2. **`sync-and-diff`** — after each git commit, a **blind subagent** sees only the pure code delta + previous diagrams (never the commit message / plan, to avoid "drawing what was intended"), updates the atlas, and a deterministic script renders an HTML review board: **Outcome Board** (metric/artifact changes) + **bubble-up Graph Diff** (L3 changes surface on L1/L2 with drill-down badges) + concrete data snapshots.

Review flow: check outcomes → glance at the graph diff for unexpected structural changes → only dive into code where the graph looks wrong.

## Install

```bash
# global (all projects)
git clone git@github.com:noiled-nad/Graph_Diff_Skill.git ~/.agents/skills/arch-graph-diff
# or per project
git clone git@github.com:noiled-nad/Graph_Diff_Skill.git <repo>/.agents/skills/arch-graph-diff
```

The agent discovers the skill via `SKILL.md` frontmatter. Scripts need only Python 3.9+ stdlib and `git`.

## Layout

| Path | Purpose |
|---|---|
| `SKILL.md` | Entry point: both workflows (`init`, `sync-and-diff`) step by step |
| `references/design-and-layout-spec.md` | Layer boundaries, label rules, shape/line grammar, layout coordinates |
| `references/blind-diff-protocol.md` | Information firewall + blind subagent prompt protocol |
| `scripts/canvas_builder.py` | Library for deterministic Excalidraw layout (spine / tributary / loop corridors, stable node IDs) |
| `scripts/verify_atlas.py` | Geometry, bindings, label-length, layer and AST symbol-coverage checks |
| `scripts/extract_git_code_delta.py` | Pure code + AST delta between two refs (commit messages stripped) |
| `scripts/diff_atlas.py` | Baseline vs updated atlas → bubble-up Graph Diff + Outcome Board HTML/JSON |

## Quick usage

```bash
SK=.agents/skills/arch-graph-diff/scripts
# validate an atlas
python3 $SK/verify_atlas.py --diagrams-dir diagrams --source-paths src/
# extract blind delta for the subagent
python3 $SK/extract_git_code_delta.py --repo . --base HEAD~1 --target HEAD --out /tmp/delta.json --export-base-diagrams /tmp/base_diagrams
# after the subagent updates diagrams/, render the review board
python3 $SK/diff_atlas.py --base-dir /tmp/base_diagrams --target-dir diagrams --hierarchy diagrams/hierarchy.json --delta-bundle /tmp/delta.json --html-out review.html
```

See `SKILL.md` for the full procedure.
