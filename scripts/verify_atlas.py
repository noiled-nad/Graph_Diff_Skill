#!/usr/bin/env python3
"""Verify v4 Excalidraw architecture atlas geometry, bindings, layers, and AST coverage."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

from canvas_builder import UNIT_LIMITS, _seg_intersects_aabb, cjk_units


def _collect_py_files(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for raw in paths:
        for token in raw.split(","):
            token = token.strip()
            if not token:
                continue
            p = Path(token)
            if p.is_file() and p.suffix == ".py":
                out.append(p)
            elif p.is_dir():
                out.extend(sorted(p.rglob("*.py")))
    # Deduplicate preserving order
    seen: set[Path] = set()
    uniq: list[Path] = []
    for p in out:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            uniq.append(p)
    return uniq


def _extract_source_symbols(py_path: Path) -> dict[str, list[str]]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    funcs: list[str] = []
    classes: list[str] = []
    dc_fields: list[str] = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                funcs.append(node.name)
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                classes.append(node.name)
            is_dc = any(
                (isinstance(d, ast.Name) and d.id == "dataclass")
                or (isinstance(d, ast.Attribute) and d.attr == "dataclass")
                or (
                    isinstance(d, ast.Call)
                    and (
                        (isinstance(d.func, ast.Name) and d.func.id == "dataclass")
                        or (isinstance(d.func, ast.Attribute) and d.func.attr == "dataclass")
                    )
                )
                for d in node.decorator_list
            )
            if is_dc:
                for sub in node.body:
                    if isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                        dc_fields.append(sub.target.id)
    return {"functions": funcs, "classes": classes, "dataclass_fields": dc_fields}


def _extract_parenthesized_corpus(texts: list[str]) -> str:
    tokens: list[str] = []
    for txt in texts:
        tokens.append(txt)
        for m in re.findall(r"\(([^()]+)\)", txt):
            tokens.append(m)
    return "\n".join(tokens)


def verify_diagram(path: Path) -> dict[str, Any]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    els = [e for e in doc.get("elements", []) if not e.get("isDeleted")]
    by_id = {e["id"]: e for e in els}
    shapes = [e for e in els if e.get("type") in ("rectangle", "ellipse", "diamond")]
    arrows = [e for e in els if e.get("type") == "arrow"]
    texts = [e for e in els if e.get("type") == "text"]
    headers = [t for t in texts if not t.get("containerId")]

    errors: list[str] = []
    present_types = {s["type"] for s in shapes}
    if present_types != {"rectangle", "ellipse", "diamond"}:
        errors.append(f"must contain rectangle/ellipse/diamond, got {sorted(present_types)}")

    bad_rough = [e["id"] for e in els if e.get("roughness", 0) != 0]
    if bad_rough:
        errors.append(f"roughness != 0 on {bad_rough[:5]}")

    bad_font = [t["id"] for t in texts if t.get("fontFamily") != 5]
    if bad_font:
        errors.append(f"fontFamily != 5 on {bad_font[:5]}")

    node_texts: list[str] = []
    for s in shapes:
        btxt = [b["id"] for b in (s.get("boundElements") or []) if b.get("type") == "text"]
        if len(btxt) != 1 or btxt[0] not in by_id:
            errors.append(f"node {s['id']} bound text mismatch")
            continue
        te = by_id[btxt[0]]
        if te.get("containerId") != s["id"]:
            errors.append(f"text {te['id']} containerId != {s['id']}")
        txt = te.get("text", "")
        node_texts.append(txt)
        lines = txt.split("\n")
        if not 1 <= len(lines) <= 3:
            errors.append(f"node {s['id']} has {len(lines)} lines (expected 1..3)")
        lim = UNIT_LIMITS[s["type"]]
        for ln in lines:
            u = cjk_units(ln)
            if u > lim:
                errors.append(f"node {s['id']} line exceeds {lim} units ({u}): {ln!r}")
        if "(" not in txt or ")" not in txt:
            errors.append(f"node {s['id']} missing parenthesized (symbol) anchor: {txt!r}")

    for i in range(len(shapes)):
        a = shapes[i]
        for j in range(i + 1, len(shapes)):
            b = shapes[j]
            gx = max(b["x"] - (a["x"] + a["width"]), a["x"] - (b["x"] + b["width"]))
            gy = max(b["y"] - (a["y"] + a["height"]), a["y"] - (b["y"] + b["height"]))
            if gx < 20 and gy < 20:
                errors.append(f"node overlap: {a['id']} vs {b['id']} gap=({gx},{gy})")

    for h in headers:
        for s in shapes:
            gx = max(h["x"] - (s["x"] + s["width"]), s["x"] - (h["x"] + h["width"]))
            gy = max(h["y"] - (s["y"] + s["height"]), s["y"] - (h["y"] + h["height"]))
            if gx < 10 and gy < 10:
                errors.append(f"header {h.get('text')!r} overlaps node {s['id']}")
    for i in range(len(headers)):
        a = headers[i]
        for j in range(i + 1, len(headers)):
            b = headers[j]
            gx = max(b["x"] - (a["x"] + a["width"]), a["x"] - (b["x"] + b["width"]))
            gy = max(b["y"] - (a["y"] + a["height"]), a["y"] - (b["y"] + b["height"]))
            if gx < 10 and gy < 10:
                errors.append(f"header overlap: {a.get('text')!r} vs {b.get('text')!r}")

    adj: dict[str, set[str]] = {s["id"]: set() for s in shapes}
    for a in arrows:
        pts_rel = a.get("points") or []
        if len(pts_rel) < 3:
            errors.append(f"arrow {a['id']} has <3 points")
        sb = a.get("startBinding") or {}
        eb = a.get("endBinding") or {}
        sid, did = sb.get("elementId"), eb.get("elementId")
        if sid not in adj or did not in adj:
            errors.append(f"arrow {a['id']} invalid endpoint ({sid} -> {did})")
            continue
        adj[sid].add(did)
        adj[did].add(sid)

        abs_pts = [(a["x"] + px, a["y"] + py) for px, py in pts_rel]
        for k in range(len(abs_pts) - 1):
            p1, p2 = abs_pts[k], abs_pts[k + 1]
            for other in shapes:
                if other["id"] in (sid, did):
                    continue
                if _seg_intersects_aabb(
                    p1,
                    p2,
                    other["x"] - 6,
                    other["y"] - 6,
                    other["x"] + other["width"] + 6,
                    other["y"] + other["height"] + 6,
                ):
                    errors.append(f"arrow {a['id']} seg {k} crosses node {other['id']}")
            for h in headers:
                if _seg_intersects_aabb(
                    p1,
                    p2,
                    h["x"] - 2,
                    h["y"] - 2,
                    h["x"] + h["width"] + 2,
                    h["y"] + h["height"] + 2,
                ):
                    errors.append(f"arrow {a['id']} seg {k} crosses header {h.get('text')!r}")

    if shapes:
        seen: set[str] = set()
        stack = [shapes[0]["id"]]
        while stack:
            cur = stack.pop()
            if cur not in seen:
                seen.add(cur)
                stack.extend(adj[cur] - seen)
        if len(seen) != len(shapes):
            errors.append(f"disconnected nodes: {sorted(set(adj) - seen)}")

    return {
        "file": path.name,
        "shapes": len(shapes),
        "edges": len(arrows),
        "headers": len(headers),
        "node_texts": node_texts,
        "errors": errors,
    }


def verify_atlas(diagrams_dir: Path, source_paths: list[str] | None = None, min_coverage: float = 0.0) -> dict[str, Any]:
    ex_files = sorted(diagrams_dir.glob("*.excalidraw"))
    if not ex_files:
        raise SystemExit(f"No .excalidraw files found in {diagrams_dir}")

    layers = {fn.name[:2] for fn in ex_files}
    atlas_errors: list[str] = []
    for req_layer in ("L1", "L2", "L3"):
        if req_layer not in layers:
            atlas_errors.append(f"Missing {req_layer}_*.excalidraw layer diagram")

    readme_path = diagrams_dir / "README.md"
    readme_text = ""
    if not readme_path.is_file():
        atlas_errors.append("Missing diagrams/README.md")
    else:
        readme_text = readme_path.read_text(encoding="utf-8")
        for fn in ex_files:
            if fn.name not in readme_text:
                atlas_errors.append(f"README.md missing reference to {fn.name}")

    reports: list[dict[str, Any]] = []
    corpus_chunks = [readme_text]
    for fn in ex_files:
        rep = verify_diagram(fn)
        reports.append({k: v for k, v in rep.items() if k != "node_texts"})
        corpus_chunks.extend(rep["node_texts"])
        for err in rep["errors"]:
            atlas_errors.append(f"{fn.name}: {err}")

    corpus = _extract_parenthesized_corpus(corpus_chunks)
    symbol_coverage: list[dict[str, Any]] = []
    if source_paths:
        py_files = _collect_py_files(source_paths)
        for pyf in py_files:
            if pyf.name not in corpus and str(pyf.name) not in readme_text:
                atlas_errors.append(f"Source file {pyf.name} is not mapped in diagrams/ or README.md")
            syms = _extract_source_symbols(pyf)
            all_syms = syms["classes"] + syms["functions"] + syms["dataclass_fields"]
            covered = [s for s in all_syms if re.search(rf"\b{re.escape(s)}\b", corpus)]
            uncovered = [s for s in all_syms if s not in covered]
            pct = 100.0 if not all_syms else round(len(covered) * 100.0 / len(all_syms), 1)
            symbol_coverage.append({
                "file": str(pyf),
                "total_public_symbols": len(all_syms),
                "covered": covered,
                "uncovered": uncovered,
                "coverage_pct": pct,
            })
            if min_coverage > 0 and pct < min_coverage:
                atlas_errors.append(f"{pyf.name}: symbol coverage {pct}% < {min_coverage}%")

    return {
        "ok": len(atlas_errors) == 0,
        "diagrams": reports,
        "symbol_coverage": symbol_coverage,
        "errors": atlas_errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagrams-dir", required=True, type=Path)
    parser.add_argument("--source-paths", nargs="*", default=[])
    parser.add_argument("--min-symbol-coverage", type=float, default=0.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    result = verify_atlas(args.diagrams_dir, args.source_paths or None, min_coverage=args.min_symbol_coverage)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for d in result["diagrams"]:
            status = "OK" if not d["errors"] else f"FAIL ({len(d['errors'])})"
            print(f"[{status}] {d['file']}: shapes={d['shapes']} edges={d['edges']} headers={d['headers']}")
            for e in d["errors"]:
                print(f"  - {e}")
        if result["symbol_coverage"]:
            print("\nAST Symbol Coverage (diagnose against parentheses & README):")
            for sc in result["symbol_coverage"]:
                unc = ", ".join(sc["uncovered"]) if sc["uncovered"] else "none"
                print(f"  - {Path(sc['file']).name}: {sc['coverage_pct']}% ({len(sc['covered'])}/{sc['total_public_symbols']}) | uncovered: {unc}")
        if result["errors"]:
            print(f"\nFAILED with {len(result['errors'])} error(s).")
        else:
            print(f"\nALL {len(result['diagrams'])} DIAGRAMS VERIFIED OK.")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
