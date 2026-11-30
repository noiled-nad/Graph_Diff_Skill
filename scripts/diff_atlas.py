#!/usr/bin/env python3
"""Compare baseline vs updated Excalidraw atlases and emit bubble-up Graph Diffs + Outcome Board."""

from __future__ import annotations

import argparse
import difflib
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

COUNT_KEYS = (
    "added_nodes",
    "modified_nodes",
    "removed_nodes",
    "added_edges",
    "modified_edges",
    "removed_edges",
)


def _norm_symbol(text: str) -> str:
    matches = re.findall(r"\(([^()]+)\)", text)
    if not matches:
        return ""
    return re.sub(r"\s+", "", matches[-1].lower())


def _norm_title(text: str) -> str:
    first = text.split("\n")[0].strip()
    first = re.sub(r"^[①②③④⑤⑥⑦⑧⑨\d\.\-\s]+", "", first)
    return re.sub(r"\s+", "", first.lower())


def _extract_graph(doc: dict[str, Any]) -> dict[str, Any]:
    els = [e for e in doc.get("elements", []) if not e.get("isDeleted")]
    by_id = {e["id"]: e for e in els}
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    for e in els:
        if e.get("type") in ("rectangle", "ellipse", "diamond"):
            btxt = [b["id"] for b in (e.get("boundElements") or []) if b.get("type") == "text"]
            txt_el = by_id[btxt[0]] if btxt and btxt[0] in by_id else None
            txt = txt_el.get("text", "") if txt_el else ""
            nodes[e["id"]] = {
                "id": e["id"],
                "shape": e["type"],
                "text": txt,
                "symbol_key": _norm_symbol(txt),
                "title_key": _norm_title(txt),
                "shape_el": e,
                "text_el": txt_el,
            }

    for e in els:
        if e.get("type") == "arrow":
            sid = (e.get("startBinding") or {}).get("elementId")
            did = (e.get("endBinding") or {}).get("elementId")
            btxt = [b["id"] for b in (e.get("boundElements") or []) if b.get("type") == "text"]
            txt_el = by_id[btxt[0]] if btxt and btxt[0] in by_id else None
            lbl = txt_el.get("text", "") if txt_el else ""
            edges.append({
                "id": e["id"],
                "src": sid,
                "dst": did,
                "label": lbl,
                "strokeStyle": e.get("strokeStyle", "solid"),
                "strokeWidth": e.get("strokeWidth", 1.8),
                "arrow_el": e,
                "text_el": txt_el,
            })

    headers = [e for e in els if e.get("type") == "text" and not e.get("containerId")]
    return {"doc": doc, "nodes": nodes, "edges": edges, "headers": headers}


def _match_nodes(
    base_nodes: dict[str, dict[str, Any]],
    tgt_nodes: dict[str, dict[str, Any]],
) -> list[tuple[str, str]]:
    """Return matched (base_id, target_id) pairs across 3 deterministic passes."""
    pairs: list[tuple[str, str]] = []
    used_b: set[str] = set()
    used_t: set[str] = set()

    for bid in sorted(set(base_nodes) & set(tgt_nodes)):
        pairs.append((bid, bid))
        used_b.add(bid)
        used_t.add(tid := bid)

    b_by_sym: dict[str, list[str]] = {}
    t_by_sym: dict[str, list[str]] = {}
    for bid, bn in base_nodes.items():
        if bid not in used_b and bn["symbol_key"]:
            b_by_sym.setdefault(bn["symbol_key"], []).append(bid)
    for tid, tn in tgt_nodes.items():
        if tid not in used_t and tn["symbol_key"]:
            t_by_sym.setdefault(tn["symbol_key"], []).append(tid)
    for sym in sorted(set(b_by_sym) & set(t_by_sym)):
        if len(b_by_sym[sym]) == 1 and len(t_by_sym[sym]) == 1:
            bid, tid = b_by_sym[sym][0], t_by_sym[sym][0]
            pairs.append((bid, tid))
            used_b.add(bid)
            used_t.add(tid)

    b_by_ttl: dict[str, list[str]] = {}
    t_by_ttl: dict[str, list[str]] = {}
    for bid, bn in base_nodes.items():
        if bid not in used_b and bn["title_key"]:
            b_by_ttl.setdefault(bn["title_key"], []).append(bid)
    for tid, tn in tgt_nodes.items():
        if tid not in used_t and tn["title_key"]:
            t_by_ttl.setdefault(tn["title_key"], []).append(tid)
    for ttl in sorted(set(b_by_ttl) & set(t_by_ttl)):
        if len(b_by_ttl[ttl]) == 1 and len(t_by_ttl[ttl]) == 1:
            bid, tid = b_by_ttl[ttl][0], t_by_ttl[ttl][0]
            pairs.append((bid, tid))
            used_b.add(bid)
            used_t.add(tid)

    return pairs


def diff_single_diagram(
    fname: str,
    base_doc: dict[str, Any] | None,
    tgt_doc: dict[str, Any] | None,
    impacted_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    bg = _extract_graph(base_doc) if base_doc else {"doc": {"elements": []}, "nodes": {}, "edges": [], "headers": []}
    tg = _extract_graph(tgt_doc) if tgt_doc else {"doc": {"elements": []}, "nodes": {}, "edges": [], "headers": []}

    bnodes, tnodes = bg["nodes"], tg["nodes"]
    matched = _match_nodes(bnodes, tnodes)
    b_to_t = dict(matched)
    t_to_b = {t: b for b, t in matched}

    node_changes: list[dict[str, Any]] = []
    node_status_t: dict[str, str] = {}
    node_status_b: dict[str, str] = {}
    node_before_map: dict[str, str] = {}
    alerts: list[str] = []

    for bid, tid in matched:
        bn, tn = bnodes[bid], tnodes[tid]
        if bn["shape"] != tn["shape"] or bn["text"] != tn["text"]:
            node_status_t[tid] = "modified"
            node_status_b[bid] = "modified"
            node_before_map[tid] = bn["text"]
            node_changes.append({
                "status": "modified",
                "base_id": bid,
                "target_id": tid,
                "shape_before": bn["shape"],
                "shape_after": tn["shape"],
                "text_before": bn["text"],
                "text_after": tn["text"],
            })
            if bn["shape"] == "diamond" and tn["shape"] != "diamond":
                alerts.append(f"GUARD_REMOVED_OR_WEAKENED: 门禁节点 {tid} 从 diamond 降级为 {tn['shape']}")
        else:
            node_status_t[tid] = "unchanged"
            node_status_b[bid] = "unchanged"

    removed_nodes: list[dict[str, Any]] = []
    for bid, bn in bnodes.items():
        if bid not in b_to_t:
            node_status_b[bid] = "removed"
            removed_nodes.append({"status": "removed", "base_id": bid, "shape": bn["shape"], "text": bn["text"], "node": bn})
            node_changes.append({
                "status": "removed",
                "base_id": bid,
                "target_id": None,
                "shape_before": bn["shape"],
                "shape_after": None,
                "text_before": bn["text"],
                "text_after": None,
            })
            if bn["shape"] == "diamond":
                alerts.append(f"GUARD_REMOVED_OR_WEAKENED: 原门禁 diamond {bid} ({bn['text'].splitlines()[0]}) 被移除")

    for tid, tn in tnodes.items():
        if tid not in t_to_b:
            node_status_t[tid] = "added"
            node_changes.append({
                "status": "added",
                "base_id": None,
                "target_id": tid,
                "shape_before": None,
                "shape_after": tn["shape"],
                "text_before": None,
                "text_after": tn["text"],
            })

    def _canon_edge(edge: dict[str, Any], is_base: bool) -> tuple[str | None, str | None]:
        s, d = edge["src"], edge["dst"]
        if is_base:
            return (b_to_t.get(s, f"__REMOVED__:{s}"), b_to_t.get(d, f"__REMOVED__:{d}"))
        return (s, d)

    b_edges_by_pair: dict[tuple[str | None, str | None], list[dict[str, Any]]] = {}
    t_edges_by_pair: dict[tuple[str | None, str | None], list[dict[str, Any]]] = {}
    for be in bg["edges"]:
        b_edges_by_pair.setdefault(_canon_edge(be, True), []).append(be)
    for te in tg["edges"]:
        t_edges_by_pair.setdefault(_canon_edge(te, False), []).append(te)

    edge_changes: list[dict[str, Any]] = []
    edge_status_t: dict[str, str] = {}
    edge_status_b: dict[str, str] = {}
    removed_edges: list[dict[str, Any]] = []

    all_pairs = sorted(set(b_edges_by_pair) | set(t_edges_by_pair), key=lambda p: (str(p[0]), str(p[1])))
    for pair in all_pairs:
        bl = b_edges_by_pair.get(pair, [])
        tl = t_edges_by_pair.get(pair, [])
        n_common = min(len(bl), len(tl))
        for i in range(n_common):
            be, te = bl[i], tl[i]
            if be["label"] != te["label"] or be["strokeStyle"] != te["strokeStyle"]:
                edge_status_t[te["id"]] = "modified"
                edge_status_b[be["id"]] = "modified"
                edge_changes.append({
                    "status": "modified",
                    "src": pair[0],
                    "dst": pair[1],
                    "label_before": be["label"],
                    "label_after": te["label"],
                })
            else:
                edge_status_t[te["id"]] = "unchanged"
                edge_status_b[be["id"]] = "unchanged"
        for be in bl[n_common:]:
            edge_status_b[be["id"]] = "removed"
            removed_edges.append(be)
            edge_changes.append({
                "status": "removed",
                "src": be["src"],
                "dst": be["dst"],
                "label_before": be["label"],
                "label_after": None,
            })
        for te in tl[n_common:]:
            edge_status_t[te["id"]] = "added"
            edge_changes.append({
                "status": "added",
                "src": te["src"],
                "dst": te["dst"],
                "label_before": None,
                "label_after": te["label"],
            })

    return {
        "file": fname,
        "counts": {
            "added_nodes": sum(1 for c in node_changes if c["status"] == "added"),
            "modified_nodes": sum(1 for c in node_changes if c["status"] == "modified"),
            "removed_nodes": sum(1 for c in node_changes if c["status"] == "removed"),
            "added_edges": sum(1 for c in edge_changes if c["status"] == "added"),
            "modified_edges": sum(1 for c in edge_changes if c["status"] == "modified"),
            "removed_edges": sum(1 for c in edge_changes if c["status"] == "removed"),
        },
        "bubbled": 0,
        "bubbled_nodes": {},
        "drill_links": {},
        "parent_files": [],
        "alerts": alerts,
        "impacted_meta": impacted_meta,
        "node_changes": node_changes,
        "edge_changes": edge_changes,
        "bg": bg,
        "tg": tg,
        "b_to_t": b_to_t,
        "node_before_map": node_before_map,
        "node_status_t": node_status_t,
        "node_status_b": node_status_b,
        "edge_status_t": edge_status_t,
        "edge_status_b": edge_status_b,
        "removed_nodes": removed_nodes,
        "removed_edges": removed_edges,
    }


def _parse_hier_entry(entry: Any) -> tuple[str | None, frozenset[str] | None]:
    """Parse either 'child.excalidraw' or {'file': 'child.excalidraw', 'nodes': [...]}."""
    if isinstance(entry, str):
        return entry, None
    if isinstance(entry, dict):
        cf = entry.get("file")
        nodes = entry.get("nodes")
        scope = frozenset(str(n) for n in nodes) if isinstance(nodes, list) else None
        return (str(cf) if cf else None), scope
    return None, None


def _first_line(text: str) -> str:
    """Return the first non-empty line of a node's text."""
    for ln in text.splitlines():
        s = ln.strip()
        if s:
            return s
    return ""


def _short_diagram_title(diff_res: dict[str, Any]) -> str:
    """Extract a concise human title from the primary header in tg (or bg)."""
    headers = diff_res["tg"]["headers"] or diff_res["bg"]["headers"]
    if headers:
        top = sorted(headers, key=lambda h: (h.get("y", 0), h.get("x", 0)))[0]
        raw = (top.get("text") or "").strip()
        if "·" in raw:
            raw = raw.split("·", 1)[1].strip()
        raw = re.sub(r"\s*[（(][^（）()]*[）)]\s*$", "", raw).strip()
        if raw:
            return raw
    return Path(diff_res["file"]).stem


def apply_hierarchy_bubble_up(
    diffs: list[dict[str, Any]],
    hierarchy: dict[str, dict[str, Any]] | None,
) -> None:
    """Propagate child diagram changes upward with optional node-level scope and populate tree ownership metadata."""
    by_file = {d["file"]: d for d in diffs}
    parents_of: dict[str, list[str]] = {}
    parent_links_of: dict[str, list[dict[str, str]]] = {}
    if hierarchy:
        for p_file, node_map in hierarchy.items():
            p_diff = by_file.get(p_file)
            for p_nid, entry in node_map.items():
                c_file, _ = _parse_hier_entry(entry)
                if c_file:
                    parents_of.setdefault(c_file, [])
                    if p_file not in parents_of[c_file]:
                        parents_of[c_file].append(p_file)
                    if p_diff is not None:
                        p_node = p_diff["tg"]["nodes"].get(p_nid) or p_diff["bg"]["nodes"].get(p_nid)
                        p_label = _first_line(p_node["text"]) if p_node else str(p_nid)
                        parent_links_of.setdefault(c_file, []).append({
                            "file": p_file,
                            "node_id": str(p_nid),
                            "node_label": p_label,
                        })

    memo: dict[tuple[str, frozenset[str] | None], dict[str, int]] = {}

    def _scoped_subtree_counts(
        fn: str,
        allowed_nodes: frozenset[str] | None,
        visiting: frozenset[str],
    ) -> dict[str, int]:
        cache_key = (fn, allowed_nodes)
        if cache_key in memo:
            return memo[cache_key]
        res = {k: 0 for k in COUNT_KEYS}
        if fn in visiting or fn not in by_file:
            return res
        next_visiting = visiting | {fn}
        d = by_file[fn]
        if allowed_nodes is None:
            for k in COUNT_KEYS:
                res[k] += d["counts"][k]
        else:
            for nc in d["node_changes"]:
                if nc.get("target_id") in allowed_nodes or nc.get("base_id") in allowed_nodes:
                    key = {"added": "added_nodes", "modified": "modified_nodes", "removed": "removed_nodes"}[nc["status"]]
                    res[key] += 1
            for ec in d["edge_changes"]:
                if ec.get("src") in allowed_nodes and ec.get("dst") in allowed_nodes:
                    key = {"added": "added_edges", "modified": "modified_edges", "removed": "removed_edges"}[ec["status"]]
                    res[key] += 1
        if hierarchy:
            seen_children: set[tuple[str, frozenset[str] | None]] = set()
            for link_nid, entry in hierarchy.get(fn, {}).items():
                if allowed_nodes is not None and link_nid not in allowed_nodes:
                    continue
                child_file, child_scope = _parse_hier_entry(entry)
                if child_file and child_file in by_file and (child_file, child_scope) not in seen_children:
                    seen_children.add((child_file, child_scope))
                    sub = _scoped_subtree_counts(child_file, child_scope, next_visiting)
                    for k in COUNT_KEYS:
                        res[k] += sub[k]
        memo[cache_key] = res
        return res

    for d in diffs:
        fn = d["file"]
        d["parent_files"] = parents_of.get(fn, [])
        d["parent_links"] = parent_links_of.get(fn, [])
        d["title_short"] = _short_diagram_title(d)
        node_map = (hierarchy or {}).get(fn, {})
        bubbled_nodes: dict[str, dict[str, Any]] = {}
        drill_links: dict[str, str] = {}
        children_raw: list[tuple[tuple[float, float], dict[str, str]]] = []

        for nid, entry in node_map.items():
            child_file, child_scope = _parse_hier_entry(entry)
            if not child_file or child_file not in by_file:
                continue
            drill_links[nid] = child_file
            node_obj = d["tg"]["nodes"].get(nid) or d["bg"]["nodes"].get(nid)
            se = node_obj["shape_el"] if node_obj else None
            pos = (float(se["x"]), float(se["y"])) if se else (1e9, 1e9)
            children_raw.append((pos, {
                "node_id": str(nid),
                "node_label": _first_line(node_obj["text"]) if node_obj else str(nid),
                "child_file": child_file,
            }))
            sub_counts = _scoped_subtree_counts(child_file, child_scope, frozenset({fn}))
            sub_total = sum(sub_counts.values())
            if sub_total > 0:
                bubbled_nodes[nid] = {
                    "child_file": child_file,
                    "child_counts": sub_counts,
                    "child_total": sub_total,
                }
                if d["node_status_t"].get(nid) == "unchanged":
                    d["node_status_t"][nid] = "bubbled"

        children_raw.sort(key=lambda item: (item[0][0], item[0][1], item[1]["child_file"]))
        d["children_links"] = [item[1] for item in children_raw]
        d["drill_links"] = drill_links
        d["bubbled_nodes"] = bubbled_nodes
        d["bubbled"] = sum(1 for nid in bubbled_nodes if d["node_status_t"].get(nid) == "bubbled")

        direct_total = sum(d["counts"].values())
        subtree_total = sum(_scoped_subtree_counts(fn, None, frozenset()).values())
        d["subtree_total"] = subtree_total
        if d["impacted_meta"] and direct_total == 0 and subtree_total == 0:
            tokens = sorted({
                t
                for n in d["impacted_meta"].get("matched_nodes", [])
                for t in n.get("matched_tokens", [])
            })
            d["alerts"].append(f"UNREFLECTED_CODE_CHANGE: 源码改动命中 {tokens}，但该图谱及其下钻子图均未体现结构变化")


def _compact_counts_badge(counts: dict[str, int]) -> str:
    parts = []
    if counts["added_nodes"]:
        parts.append(f"+{counts['added_nodes']}")
    if counts["modified_nodes"]:
        parts.append(f"~{counts['modified_nodes']}")
    if counts["removed_nodes"]:
        parts.append(f"-{counts['removed_nodes']}")
    if not parts:
        edges = counts["added_edges"] + counts["modified_edges"] + counts["removed_edges"]
        if edges:
            parts.append(f"边Δ{edges}")
    return " ".join(parts)


def _build_overlay_excalidraw(diff_res: dict[str, Any]) -> dict[str, Any]:
    """Emit .diff.excalidraw highlighting added/modified/bubbled/removed elements."""
    tg_doc = json.loads(json.dumps(diff_res["tg"]["doc"])) if diff_res["tg"]["doc"] else {
        "type": "excalidraw", "version": 2, "source": "https://excalidraw.com",
        "elements": [], "appState": {"gridSize": 20, "viewBackgroundColor": "#ffffff"}, "files": {},
    }
    node_status = diff_res["node_status_t"]
    edge_status = diff_res["edge_status_t"]

    diff_palette = {
        "added":    ("#dcfce7", "#16a34a", "#14532d", "[+新增] "),
        "modified": ("#fef3c7", "#d97706", "#78350f", "[~变更] "),
        "bubbled":  ("#eef2ff", "#4f46e5", "#312e81", "[↘内部演进] "),
    }

    els = tg_doc.get("elements", [])
    by_id = {e["id"]: e for e in els}
    for el in els:
        etype = el.get("type")
        eid = el.get("id")
        if etype in ("rectangle", "ellipse", "diamond"):
            st = node_status.get(eid, "unchanged")
            if st == "unchanged":
                el["opacity"] = 32
                for b in el.get("boundElements") or []:
                    if b["type"] == "text" and b["id"] in by_id:
                        by_id[b["id"]]["opacity"] = 32
            elif st in diff_palette:
                bg, sc, tc, tag = diff_palette[st]
                el["backgroundColor"] = bg
                el["strokeColor"] = sc
                el["strokeWidth"] = 3 if st != "bubbled" else 2.5
                if st == "bubbled":
                    el["strokeStyle"] = "dashed"
                el["opacity"] = 100
                for b in el.get("boundElements") or []:
                    if b["type"] == "text" and b["id"] in by_id:
                        te = by_id[b["id"]]
                        te["strokeColor"] = tc
                        te["text"] = tag + te.get("text", "")
                        te["originalText"] = te["text"]
                        te["opacity"] = 100
        elif etype == "arrow":
            st = edge_status.get(eid, "unchanged")
            if st == "unchanged":
                el["opacity"] = 30
                for b in el.get("boundElements") or []:
                    if b["type"] == "text" and b["id"] in by_id:
                        by_id[b["id"]]["opacity"] = 30
            elif st in diff_palette:
                _, sc, tc, _ = diff_palette[st]
                el["strokeColor"] = sc
                el["strokeWidth"] = 3.2
                el["opacity"] = 100
                for b in el.get("boundElements") or []:
                    if b["type"] == "text" and b["id"] in by_id:
                        te = by_id[b["id"]]
                        te["strokeColor"] = tc
                        te["opacity"] = 100

    for idx, rm in enumerate(diff_res["removed_nodes"]):
        bn = rm["node"]
        se = json.loads(json.dumps(bn["shape_el"]))
        se["id"] = f"ghost_{se['id']}_{idx}"
        se["backgroundColor"] = "#ffe4e6"
        se["strokeColor"] = "#dc2626"
        se["strokeStyle"] = "dashed"
        se["strokeWidth"] = 2.5
        se["opacity"] = 80
        se["boundElements"] = []
        els.append(se)
        if bn["text_el"]:
            te = json.loads(json.dumps(bn["text_el"]))
            te["id"] = f"ghost_{te['id']}_{idx}"
            te["containerId"] = se["id"]
            te["text"] = "[-移除] " + te.get("text", "")
            te["originalText"] = te["text"]
            te["strokeColor"] = "#991b1b"
            te["opacity"] = 85
            se["boundElements"].append({"id": te["id"], "type": "text"})
            els.append(te)

    for idx, re_edge in enumerate(diff_res["removed_edges"]):
        ae = json.loads(json.dumps(re_edge["arrow_el"]))
        ae["id"] = f"ghost_arr_{ae['id']}_{idx}"
        ae["strokeColor"] = "#dc2626"
        ae["strokeStyle"] = "dashed"
        ae["strokeWidth"] = 2
        ae["opacity"] = 75
        ae["startBinding"] = None
        ae["endBinding"] = None
        ae["boundElements"] = []
        els.append(ae)

    tg_doc["elements"] = els
    return tg_doc


def _clip_units(text: str, max_units: int) -> str:
    used = 0
    out: list[str] = []
    for ch in text:
        w = 1 if ord(ch) < 128 else 2
        if used + w > max_units:
            return "".join(out) + ".."
        out.append(ch)
        used += w
    return "".join(out)


def _expand_bbox_with_elements(
    els: list[dict[str, Any]],
    bounds: list[float],
) -> None:
    for e in els:
        if e["type"] in ("rectangle", "ellipse", "diamond", "text"):
            if e["type"] == "text" and e.get("containerId"):
                continue
            bounds[0] = min(bounds[0], e["x"])
            bounds[1] = min(bounds[1], e["y"])
            bounds[2] = max(bounds[2], e["x"] + e["width"])
            bounds[3] = max(bounds[3], e["y"] + e["height"])
        elif e["type"] == "arrow":
            for px, py in e["points"]:
                bounds[0] = min(bounds[0], e["x"] + px)
                bounds[1] = min(bounds[1], e["y"] + py)
                bounds[2] = max(bounds[2], e["x"] + px)
                bounds[3] = max(bounds[3], e["y"] + py)


def _compute_viewboxes(diff_res: dict[str, Any]) -> tuple[str, str, bool]:
    """Compute (full_viewBox, hunk_viewBox, has_hunk) aligned across parent and staged graphs."""
    bg_doc = diff_res["bg"]["doc"] or {}
    tg_doc = diff_res["tg"]["doc"] or {}
    bg_els = [e for e in bg_doc.get("elements", []) if not e.get("isDeleted")]
    tg_els = [e for e in tg_doc.get("elements", []) if not e.get("isDeleted")]

    fb = [1e9, 1e9, -1e9, -1e9]
    _expand_bbox_with_elements(tg_els, fb)
    _expand_bbox_with_elements(bg_els, fb)
    if fb[0] > fb[2]:
        fb = [0.0, 0.0, 800.0, 400.0]

    vx = round(fb[0] - 56)
    vy = round(fb[1] - 72)
    vw = round((fb[2] - fb[0]) + 112)
    vh = round((fb[3] - fb[1]) + 128)
    full_vb = f"{vx} {vy} {vw} {vh}"

    node_status_t = diff_res["node_status_t"]
    node_status_b = diff_res["node_status_b"]
    edge_status_t = diff_res["edge_status_t"]
    edge_status_b = diff_res["edge_status_b"]
    b_to_t = diff_res["b_to_t"]
    t_to_b = {v: k for k, v in b_to_t.items()}

    core_t = {nid for nid, st in node_status_t.items() if st in ("added", "modified", "bubbled")}
    for e in diff_res["tg"]["edges"]:
        if edge_status_t.get(e["id"]) in ("added", "modified"):
            if e["src"]:
                core_t.add(e["src"])
            if e["dst"]:
                core_t.add(e["dst"])

    core_b = {nid for nid, st in node_status_b.items() if st in ("modified", "removed")}
    for e in diff_res["bg"]["edges"]:
        if edge_status_b.get(e["id"]) in ("modified", "removed"):
            if e["src"]:
                core_b.add(e["src"])
            if e["dst"]:
                core_b.add(e["dst"])

    for bid in list(core_b):
        if bid in b_to_t:
            core_t.add(b_to_t[bid])
    for tid in list(core_t):
        if tid in t_to_b:
            core_b.add(t_to_b[tid])

    if not core_t and not core_b:
        return full_vb, full_vb, False
    if diff_res["file"].startswith("L1_") and len(diff_res["tg"]["nodes"]) <= 8:
        return full_vb, full_vb, True

    hunk_t = set(core_t)
    for e in diff_res["tg"]["edges"]:
        if e["src"] in core_t and e["dst"]:
            hunk_t.add(e["dst"])
        if e["dst"] in core_t and e["src"]:
            hunk_t.add(e["src"])

    hunk_b = set(core_b)
    for e in diff_res["bg"]["edges"]:
        if e["src"] in core_b and e["dst"]:
            hunk_b.add(e["dst"])
        if e["dst"] in core_b and e["src"]:
            hunk_b.add(e["src"])

    for bid in list(hunk_b):
        if bid in b_to_t:
            hunk_t.add(b_to_t[bid])
    for tid in list(hunk_t):
        if tid in t_to_b:
            hunk_b.add(t_to_b[tid])

    hb = [1e9, 1e9, -1e9, -1e9]
    t_nodes = diff_res["tg"]["nodes"]
    b_nodes = diff_res["bg"]["nodes"]
    for tid in hunk_t:
        if tid in t_nodes:
            se = t_nodes[tid]["shape_el"]
            hb[0], hb[1] = min(hb[0], se["x"]), min(hb[1], se["y"])
            hb[2], hb[3] = max(hb[2], se["x"] + se["width"]), max(hb[3], se["y"] + se["height"])
    for bid in hunk_b:
        if bid in b_nodes:
            se = b_nodes[bid]["shape_el"]
            hb[0], hb[1] = min(hb[0], se["x"]), min(hb[1], se["y"])
            hb[2], hb[3] = max(hb[2], se["x"] + se["width"]), max(hb[3], se["y"] + se["height"])

    for e in diff_res["tg"]["edges"]:
        if e["src"] in hunk_t and e["dst"] in hunk_t:
            ae = e["arrow_el"]
            for px, py in ae["points"]:
                hb[0], hb[1] = min(hb[0], ae["x"] + px), min(hb[1], ae["y"] + py)
                hb[2], hb[3] = max(hb[2], ae["x"] + px), max(hb[3], ae["y"] + py)
    for e in diff_res["bg"]["edges"]:
        if e["src"] in hunk_b and e["dst"] in hunk_b:
            ae = e["arrow_el"]
            for px, py in ae["points"]:
                hb[0], hb[1] = min(hb[0], ae["x"] + px), min(hb[1], ae["y"] + py)
                hb[2], hb[3] = max(hb[2], ae["x"] + px), max(hb[3], ae["y"] + py)

    if hb[0] > hb[2]:
        return full_vb, full_vb, False

    for hdr in diff_res["tg"]["headers"] + diff_res["bg"]["headers"]:
        hx1, hy1, hx2, hy2 = hdr["x"], hdr["y"], hdr["x"] + hdr["width"], hdr["y"] + hdr["height"]
        if hx2 >= hb[0] - 40 and hx1 <= hb[2] + 40 and hy2 >= hb[1] - 90 and hy1 <= hb[3] + 30:
            hb[0], hb[1] = min(hb[0], hx1), min(hb[1], hy1)
            hb[2], hb[3] = max(hb[2], hx2), max(hb[3], hy2)

    hx = hb[0] - 84
    hy = hb[1] - 96
    hw = (hb[2] - hb[0]) + 168
    hh = (hb[3] - hb[1]) + 160
    if hw < 720:
        hx -= (720 - hw) / 2
        hw = 720
    if hh < 340:
        hy -= (340 - hh) / 2
        hh = 340
    hvx, hvy, hvw, hvh = round(hx), round(hy), round(hw), round(hh)
    if hvw * hvh >= 0.88 * vw * vh:
        return full_vb, full_vb, False
    return full_vb, f"{hvx} {hvy} {hvw} {hvh}", True


def _render_graph_svg(
    diff_res: dict[str, Any],
    *,
    mode: str,
    vb_full: str,
    vb_hunk: str,
) -> str:
    """Render interactive parent or staged Graph Diff SVG sharing aligned hunk/full viewBoxes."""
    cur_file = diff_res["file"]
    stem = re.sub(r"[^A-Za-z0-9_]", "_", Path(cur_file).stem)
    is_parent = mode == "parent"

    src_doc = diff_res["bg"]["doc"] if is_parent else diff_res["tg"]["doc"]
    raw_els = src_doc.get("elements", []) if src_doc else []
    els = json.loads(json.dumps([e for e in raw_els if not e.get("isDeleted")]))
    by_id = {e["id"]: e for e in els}

    node_status = diff_res["node_status_b"] if is_parent else diff_res["node_status_t"]
    edge_status = diff_res["edge_status_b"] if is_parent else diff_res["edge_status_t"]
    bubbled_nodes = {} if is_parent else diff_res["bubbled_nodes"]
    drill_links = {} if is_parent else diff_res["drill_links"]
    node_before_map = {} if is_parent else diff_res["node_before_map"]
    b_to_t = diff_res["b_to_t"]

    marker_prefix = f"m_{stem}_{mode}"
    parts = [
        f'<svg class="diff-svg" viewBox="{vb_hunk}" data-vb-hunk="{vb_hunk}" data-vb-full="{vb_full}" '
        f'xmlns="http://www.w3.org/2000/svg" '
        f'style="width:100%;height:auto;display:block;background:#ffffff;border-radius:10px;">',
        "<defs>",
    ]
    all_arrow_colors = (
        {e.get("strokeColor", "#475569") for e in els if e["type"] == "arrow"}
        | {"#16a34a", "#d97706", "#dc2626", "#475569"}
    )
    if not is_parent:
        all_arrow_colors |= {re_edge["arrow_el"].get("strokeColor", "#475569") for re_edge in diff_res["removed_edges"]}

    clr_mid: dict[str, str] = {}
    for idx, clr in enumerate(sorted(all_arrow_colors)):
        mid = f"{marker_prefix}_{idx}"
        clr_mid[clr] = mid
        parts.append(
            f'<marker id="{mid}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
            f'<path d="M 0 1 L 10 5 L 0 9 z" fill="{clr}"/></marker>'
        )
    parts.append("</defs>")

    for e in els:
        if e["type"] == "text" and not e.get("containerId"):
            fs = e["fontSize"]
            parts.append(
                f'<text x="{e["x"]}" y="{e["y"] + fs}" font-size="{fs}" font-weight="700" '
                f'fill="{e["strokeColor"]}" opacity="0.76" font-family="system-ui, sans-serif">'
                f'{html.escape(e["text"])}</text>'
            )

    def _emit_arrow(ae: dict[str, Any], te: dict[str, Any] | None, status: str, *, is_ghost: bool = False) -> None:
        pts = [(ae["x"] + px, ae["y"] + py) for px, py in ae["points"]]
        d = "M " + " L ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
        if status == "added":
            clr, sw, dash, op = "#16a34a", 3.2, "", 1.0
        elif status == "modified":
            clr, sw, dash, op = "#d97706", 3.2, "", 1.0
        elif status == "removed":
            clr, sw, dash, op = "#dc2626", 2.4, ' stroke-dasharray="7 5"', 0.85
        else:
            clr = ae.get("strokeColor", "#475569")
            sw = ae.get("strokeWidth", 1.8)
            dash = ' stroke-dasharray="7 5"' if ae.get("strokeStyle") == "dashed" else ""
            op = 0.42
        mid = clr_mid.get(clr, clr_mid["#475569"])
        if is_ghost:
            parts.append('<g class="ghost-el">')
        parts.append(
            f'<path d="{d}" fill="none" stroke="{clr}" stroke-width="{sw}"{dash} opacity="{op}" '
            f'stroke-linejoin="round" stroke-linecap="round" marker-end="url(#{mid})"/>'
        )
        if te:
            lcx = te["x"] + te["width"] / 2
            lcy = te["y"] + te["height"] / 2
            pw, ph = te["width"] + 10, te["height"] + 6
            lbl = ("[-删除] " if status == "removed" else "") + te["text"]
            parts.append(
                f'<rect x="{lcx - pw/2:.1f}" y="{lcy - ph/2:.1f}" width="{pw:.1f}" height="{ph:.1f}" '
                f'rx="4" fill="#ffffff" fill-opacity="0.92" opacity="{op}"/>'
            )
            parts.append(
                f'<text x="{lcx:.1f}" y="{lcy + 4:.1f}" font-size="12" font-weight="600" text-anchor="middle" '
                f'fill="{clr}" opacity="{op}" font-family="system-ui, sans-serif">{html.escape(lbl)}</text>'
            )
        if is_ghost:
            parts.append("</g>")

    for e in els:
        if e["type"] != "arrow":
            continue
        btxt = [b["id"] for b in (e.get("boundElements") or []) if b["type"] == "text"]
        te = by_id[btxt[0]] if btxt and btxt[0] in by_id else None
        _emit_arrow(e, te, edge_status.get(e["id"], "unchanged"))

    if not is_parent:
        for re_edge in diff_res["removed_edges"]:
            _emit_arrow(re_edge["arrow_el"], re_edge["text_el"], "removed", is_ghost=True)

    def _shape_markup(t: str, x: float, y: float, w: float, h: float, bg: str, sc: str, sw: float, op: float, dash: str = "") -> str:
        cx, cy = x + w / 2, y + h / 2
        if t == "rectangle":
            return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" ry="10" fill="{bg}" stroke="{sc}" stroke-width="{sw}"{dash} opacity="{op}"/>'
        if t == "ellipse":
            return f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{w/2:.1f}" ry="{h/2:.1f}" fill="{bg}" stroke="{sc}" stroke-width="{sw}"{dash} opacity="{op}"/>'
        d_pts = f"{cx:.1f},{y} {x+w},{cy:.1f} {cx:.1f},{y+h} {x},{cy:.1f}"
        return f'<polygon points="{d_pts}" fill="{bg}" stroke="{sc}" stroke-width="{sw}"{dash} stroke-linejoin="round" opacity="{op}"/>'

    def _emit_shape_node(e: dict[str, Any], te: dict[str, Any] | None, status: str, *, is_ghost: bool = False) -> None:
        nid = e["id"]
        t = e["type"]
        x, y, w, h = e["x"], e["y"], e["width"], e["height"]
        cx, cy = x + w / 2, y + h / 2
        drill_target = drill_links.get(nid)
        bub = bubbled_nodes.get(nid)
        card_nid = b_to_t.get(nid, nid) if is_parent else nid

        if status == "added":
            bg, sc, tc, sw, op, dash = "#dcfce7", "#16a34a", "#14532d", 3.0, 1.0, ""
            pill = ("+ 新增", "#16a34a")
        elif status == "modified":
            bg, sc, tc, sw, op, dash = "#fef3c7", "#d97706", "#78350f", 3.0, 1.0, ""
            pill = ("原版" if is_parent else "~ 改动", "#d97706")
        elif status == "removed":
            bg, sc, tc, sw, op, dash = "#ffe4e6", "#dc2626", "#991b1b", 2.4, 0.88, ' stroke-dasharray="7 5"'
            pill = ("将删" if is_parent else "- 删除", "#dc2626")
        elif status == "bubbled":
            bg, sc, tc = e["backgroundColor"], e["strokeColor"], e["strokeColor"]
            sw, op, dash = 2.2, 0.96, ""
            pill = None
        else:
            bg, sc, tc = e["backgroundColor"], e["strokeColor"], (te["strokeColor"] if te else e["strokeColor"])
            sw, op, dash = e.get("strokeWidth", 2), (0.55 if is_parent else 0.52), ""
            pill = None

        cls_parts = []
        if is_ghost:
            cls_parts.append("ghost-el")
        if status in ("added", "modified", "removed"):
            cls_parts.append("diff-node")
            onclick_attr = f' onclick="focusCard(\'{html.escape(stem)}\', \'{html.escape(card_nid)}\')"'
        elif bub is not None or drill_target:
            cls_parts.append("drill-node")
            onclick_attr = (
                f' onclick="drillTo(\'{html.escape(drill_target)}\', \'{html.escape(cur_file)}\')"'
                if drill_target else ""
            )
        else:
            onclick_attr = ""

        cls_attr = f' class="{" ".join(cls_parts)}"' if cls_parts else ""
        parts.append(f"<g{cls_attr}{onclick_attr}>")

        if bub is not None:
            parts.append(_shape_markup(t, x - 5, y - 5, w + 10, h + 10, "none", "#4f46e5", 2.8, 0.92, ' stroke-dasharray="6 4"'))

        parts.append(_shape_markup(t, x, y, w, h, bg, sc, sw, op, dash))

        if not is_parent and status == "modified" and nid in node_before_map:
            first_b = next((ln.strip() for ln in node_before_map[nid].splitlines() if ln.strip()), "")
            if first_b:
                strip_w = min(max(w * 0.94, 210), w + 34)
                max_u = max(14, int((strip_w - 20) / 6.2))
                short_b = _clip_units(first_b, max_u)
                parts.append('<g class="inline-before">')
                parts.append(
                    f'<rect x="{cx - strip_w/2:.1f}" y="{y - 31:.1f}" width="{strip_w:.1f}" height="17" '
                    f'rx="5" fill="#ffe4e6" stroke="#fda4af" stroke-width="1.2"/>'
                )
                parts.append(
                    f'<text x="{cx:.1f}" y="{y - 19.5:.1f}" font-size="10" font-weight="600" text-anchor="middle" '
                    f'fill="#991b1b" font-family="system-ui, sans-serif">{html.escape("- 原: " + short_b)}</text>'
                )
                parts.append("</g>")

        if te:
            lines = te["text"].split("\n")
            fs = te.get("fontSize", 13)
            lh = fs * 1.32
            y0 = cy - (len(lines) - 1) * lh / 2 + fs * 0.36
            for li, ln in enumerate(lines):
                fw = "700" if li == 0 else "500"
                parts.append(
                    f'<text x="{cx:.1f}" y="{y0 + li * lh:.1f}" font-size="{fs}" font-weight="{fw}" '
                    f'text-anchor="middle" fill="{tc}" opacity="{op}" font-family="system-ui, sans-serif">{html.escape(ln)}</text>'
                )

        if pill:
            ptxt, pclr = pill
            pw = len(ptxt) * 8.5 + 14
            parts.append(f'<rect x="{x + 6}" y="{y - 11}" width="{pw:.1f}" height="18" rx="9" fill="{pclr}"/>')
            parts.append(
                f'<text x="{x + 6 + pw/2:.1f}" y="{y + 2}" font-size="10.5" font-weight="700" '
                f'text-anchor="middle" fill="#ffffff" font-family="system-ui, sans-serif">{html.escape(ptxt)}</text>'
            )

        if bub is not None:
            cbadge = _compact_counts_badge(bub["child_counts"])
            stem_parts = Path(bub["child_file"]).stem.split("_")
            short_child = "_".join(stem_parts[:2])
            dtxt = f"↘ 下钻 {short_child} ({cbadge})"
            dw = len(dtxt) * 7.2 + 20
            parts.append(
                f'<g class="drill-badge" onclick="event.stopPropagation(); '
                f'drillTo(\'{html.escape(bub["child_file"])}\', \'{html.escape(cur_file)}\')">'
            )
            parts.append(f'<rect x="{x + w - dw - 4:.1f}" y="{y - 12}" width="{dw:.1f}" height="20" rx="10" fill="#4f46e5"/>')
            parts.append(
                f'<text x="{x + w - dw/2 - 4:.1f}" y="{y + 2}" font-size="10.5" font-weight="700" '
                f'text-anchor="middle" fill="#ffffff" font-family="system-ui, sans-serif">{html.escape(dtxt)}</text>'
            )
            parts.append("</g>")
        elif drill_target and status in ("added", "modified"):
            short_child = "_".join(Path(drill_target).stem.split("_")[:2])
            dtxt = f"↘ {short_child}"
            dw = len(dtxt) * 7.2 + 16
            parts.append(
                f'<g class="drill-badge" onclick="event.stopPropagation(); '
                f'drillTo(\'{html.escape(drill_target)}\', \'{html.escape(cur_file)}\')">'
            )
            parts.append(f'<rect x="{x + w - dw - 4:.1f}" y="{y - 11}" width="{dw:.1f}" height="18" rx="9" fill="#6366f1"/>')
            parts.append(
                f'<text x="{x + w - dw/2 - 4:.1f}" y="{y + 2}" font-size="10.5" font-weight="700" '
                f'text-anchor="middle" fill="#ffffff" font-family="system-ui, sans-serif">{html.escape(dtxt)}</text>'
            )
            parts.append("</g>")

        parts.append("</g>")

    for e in els:
        if e["type"] in ("rectangle", "ellipse", "diamond"):
            btxt = [b["id"] for b in (e.get("boundElements") or []) if b["type"] == "text"]
            te = by_id[btxt[0]] if btxt and btxt[0] in by_id else None
            _emit_shape_node(e, te, node_status.get(e["id"], "unchanged"))

    if not is_parent:
        for rm in diff_res["removed_nodes"]:
            _emit_shape_node(rm["node"]["shape_el"], rm["node"]["text_el"], "removed", is_ghost=True)

    parts.append("</svg>")
    return "\n".join(parts)


def _render_diff_svg(diff_res: dict[str, Any]) -> str:
    """Backward-compatible wrapper returning the overlaid staged diff SVG."""
    vb_full, vb_hunk, _ = _compute_viewboxes(diff_res)
    return _render_graph_svg(diff_res, mode="staged", vb_full=vb_full, vb_hunk=vb_hunk)


def _node_flow_key(diff_res: dict[str, Any], nid: str) -> tuple[int, float, str]:
    """Return flow-order sort key (row band, horizontal x, nid) for a diagram node."""
    node = diff_res["tg"]["nodes"].get(nid) or diff_res["bg"]["nodes"].get(nid)
    if not node:
        return (999, 1e9, str(nid))
    se = node["shape_el"]
    return (round(float(se.get("y", 0)) / 140), float(se.get("x", 0)), str(nid))


def _render_executive_summary(manifest: dict[str, Any] | None) -> str:
    """Render Pyramid-style top conclusion + problem/solution grouped cards."""
    es = (manifest or {}).get("executive_summary") if manifest else None
    if not isinstance(es, dict):
        return ""
    headline = html.escape(str(es.get("headline", "")))
    boundary = str(es.get("unchanged_boundary") or "").strip()
    boundary_html = f'<span class="es-bound">{html.escape(boundary)}</span>' if boundary else ""

    groups_html: list[str] = []
    for g in es.get("groups", []):
        g_title = html.escape(str(g.get("title", "")))
        g_prob = html.escape(str(g.get("problem", "")))
        g_sol = html.escape(str(g.get("solution", "")))
        tgt = str(g.get("target_diagram") or "").strip()
        tgt_lbl = html.escape(str(g.get("target_label") or "查看对应分支图 →"))
        btn_html = (
            f'<div class="es-foot"><button class="es-btn" data-file="{html.escape(tgt)}" '
            f'onclick="openDiagram(this.dataset.file)">{tgt_lbl}</button></div>'
            if tgt
            else ""
        )
        groups_html.append(
            f'<div class="es-card">'
            f'<div class="es-title">{g_title}</div>'
            f'<div class="es-row"><span class="es-tag es-prob">老问题</span><span>{g_prob}</span></div>'
            f'<div class="es-row"><span class="es-tag es-sol">新改法</span><span>{g_sol}</span></div>'
            f'{btn_html}'
            f'</div>'
        )
    grid_html = f'<div class="es-grid">{"".join(groups_html)}</div>' if groups_html else ""
    return (
        f'<section class="exec-sum">'
        f'<div class="es-head">'
        f'<div class="es-headline"><strong>总结论：</strong>{headline}</div>'
        f'{boundary_html}'
        f'</div>'
        f'{grid_html}'
        f'</section>'
    )


def _render_outcome_board(manifest: dict[str, Any] | None) -> str:
    if not manifest:
        return ""
    verdict = manifest.get("verdict", "PASS")
    ok = str(verdict).upper() in {"PASS", "OK", "PASSED", "SUCCESS"} or "✅" in str(verdict)
    v_cls = "v-ok" if ok else "v-fail"
    v_label = html.escape(str(manifest.get("verdict_label") or ("✅ 产物验收达标" if ok else "❌ 产物验收未达标")))
    title = html.escape(str(manifest.get("title", "本次演化产物验收结果")))
    summary = html.escape(str(manifest.get("summary", "")))

    kpi_cards = []
    for k in manifest.get("kpis", []):
        badge = f'<span class="kbadge">{html.escape(k["badge"])}</span>' if k.get("badge") else ""
        kpi_cards.append(
            f'<div class="kpi">'
            f'<div class="klbl">{html.escape(str(k.get("label", "")))}{badge}</div>'
            f'<div class="kval"><span class="kold">{html.escape(str(k.get("before", "")))}</span>'
            f' <span class="karr">→</span> <span class="knew">{html.escape(str(k.get("after", "")))}</span></div>'
            f'</div>'
        )
    kpi_html = f'<div class="kgrid">{"".join(kpi_cards)}</div>' if kpi_cards else ""

    art_cards = []
    for art in manifest.get("artifact_comparisons", []):
        bl = html.escape(str(art.get("before_label", "改动前产物")))
        al = html.escape(str(art.get("after_label", "改动后产物")))
        sub = f'<span class="asub">{html.escape(str(art["subtitle"]))}</span>' if art.get("subtitle") else ""
        art_cards.append(
            f'<div class="acard">'
            f'<div class="ahead"><strong>{html.escape(str(art.get("title", "")))}</strong>{sub}</div>'
            f'<div class="diff-cols">'
            f'<div class="before"><span class="lbl">{bl}</span><pre>{html.escape(str(art.get("before_text", "")))}</pre></div>'
            f'<div class="after"><span class="lbl">{al}</span><pre>{html.escape(str(art.get("after_text", "")))}</pre></div>'
            f'</div></div>'
        )
    art_html = f'<div class="agrid">{"".join(art_cards)}</div>' if art_cards else ""

    return (
        f'<section class="board">'
        f'<div class="btop"><div><div class="btitle">{title}</div>'
        f'<div class="bsum">{summary}</div></div>'
        f'<span class="vpill {v_cls}">{v_label}</span></div>'
        f'{kpi_html}{art_html}'
        f'</section>'
    )


def _render_line_diff_html(before_txt: str, after_txt: str) -> str:
    rows: list[str] = []
    for line in difflib.ndiff(before_txt.splitlines(), after_txt.splitlines()):
        if line.startswith("? "):
            continue
        if line.startswith("- "):
            rows.append(f'<div class="dl dl-del">- {html.escape(line[2:])}</div>')
        elif line.startswith("+ "):
            rows.append(f'<div class="dl dl-add">+ {html.escape(line[2:])}</div>')
        elif line.startswith("  "):
            rows.append(f'<div class="dl dl-ctx">  {html.escape(line[2:])}</div>')
    return f'<div class="udiff">{"".join(rows)}</div>'


_REPORT_CSS = """
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 12px 14px;
    font-family: var(--font-sans, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
    background: var(--background, #f8fafc); color: var(--foreground, #0f172a);
  }
  .wrap {
    background: var(--card, #ffffff); color: var(--card-foreground, #0f172a);
    border: 1px solid var(--border, #e2e8f0);
    border-radius: var(--radius, 12px); padding: 12px 14px;
  }
  .top { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
  .title { font-size: 15px; font-weight: 700; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .legend { display: flex; flex-wrap: wrap; gap: 6px; font-size: 11.5px; color: var(--muted-foreground, #475569); }
  .pill { padding: 2px 8px; border-radius: 999px; font-weight: 600; font-size: 11.5px; }
  .p-add { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
  .p-mod { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
  .p-bub { background: #eef2ff; color: #3730a3; border: 1px solid #a5b4fc; }
  .p-rem { background: #ffe4e6; color: #9f1239; border: 1px solid #fda4af; }
  .p-bg  { background: #f1f5f9; color: #64748b; border: 1px solid #cbd5e1; }

  .summary-strip {
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
    padding: 7px 10px; margin-bottom: 8px; border-radius: 8px;
    background: var(--muted, #f1f5f9); color: var(--muted-foreground, #334155);
    border: 1px solid var(--border, #e2e8f0); font-size: 12px;
  }
  .vpill { padding: 3px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700; white-space: nowrap; }
  .v-ok { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
  .v-fail { background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
  .schip {
    padding: 2px 8px; border-radius: 6px; background: var(--card, #ffffff);
    border: 1px solid var(--border, #cbd5e1); font-weight: 600; color: var(--foreground, #0f172a);
  }
  .fw-pill { margin-left: auto; background: #e0f2fe; color: #0369a1; padding: 2px 8px; border-radius: 999px; font-weight: 600; font-size: 11.5px; }

  .exec-sum {
    margin-bottom: 10px; padding: 10px 12px; border-radius: 10px;
    background: #f8fafc; border: 1px solid #cbd5e1;
  }
  .es-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
  .es-headline { font-size: 13px; color: #0f172a; line-height: 1.45; }
  .es-bound {
    font-size: 11.5px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
    background: #e2e8f0; color: #334155;
  }
  .es-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 8px; }
  .es-card {
    background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 10px;
    display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: #1e293b;
  }
  .es-title { font-size: 12.5px; font-weight: 700; color: #0f172a; }
  .es-row { display: flex; align-items: flex-start; gap: 6px; line-height: 1.4; }
  .es-tag {
    flex-shrink: 0; font-size: 10.5px; font-weight: 700; padding: 1px 6px; border-radius: 4px; margin-top: 1px;
  }
  .es-prob { background: #ffe4e6; color: #9f1239; }
  .es-sol { background: #dcfce7; color: #166534; }
  .es-foot { margin-top: auto; padding-top: 2px; }
  .es-btn {
    padding: 2px 8px; border-radius: 6px; border: 1px solid #a5b4fc; background: #eef2ff;
    color: #3730a3; font-size: 11.5px; font-weight: 700; cursor: pointer;
  }
  .es-btn:hover { background: #e0e7ff; }

  .board-details {
    margin-bottom: 10px; border: 1px solid var(--border, #cbd5e1); border-radius: 8px;
    background: var(--muted, #f8fafc); padding: 6px 10px;
  }
  .board-details > summary {
    cursor: pointer; font-size: 12px; font-weight: 700; color: var(--foreground, #0f172a);
    list-style: none; display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
  }
  .board-details > summary::-webkit-details-marker { display: none; }
  .board { margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--border, #e2e8f0); }
  .btop { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 8px; }
  .btitle { font-size: 13.5px; font-weight: 700; }
  .bsum { font-size: 12px; color: var(--muted-foreground, #475569); margin-top: 2px; }
  .kgrid { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 8px; margin-bottom: 8px; }
  .kpi { background: var(--card, #ffffff); border: 1px solid var(--border, #e2e8f0); border-radius: 8px; padding: 7px 9px; }
  .klbl { font-size: 11px; color: var(--muted-foreground, #64748b); display: flex; justify-content: space-between; gap: 6px; }
  .kbadge { background: #dbeafe; color: #1d4ed8; padding: 0 6px; border-radius: 999px; font-weight: 600; }
  .kval { font-size: 12.5px; font-weight: 700; margin-top: 3px; }
  .kold { color: #64748b; text-decoration: line-through; font-weight: 500; }
  .karr { color: #94a3b8; }
  .knew { color: #0f766e; }
  .agrid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 8px; }
  .acard { background: var(--card, #ffffff); border: 1px solid var(--border, #e2e8f0); border-radius: 8px; padding: 8px 10px; }
  .ahead { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 6px; font-size: 12px; }
  .asub { font-size: 11px; color: var(--muted-foreground, #64748b); }

  .toolbar {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start;
    gap: 10px; margin-bottom: 8px;
  }
  .atlas-tree { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; flex: 1 1 420px; }
  .tab {
    display: inline-flex; align-items: center; gap: 5px; max-width: 100%; flex-wrap: wrap;
    margin-left: calc(var(--depth, 0) * 18px);
    padding: 4px 9px; border-radius: 7px; border: 1px solid var(--border, #cbd5e1);
    background: var(--muted, #f8fafc); color: var(--muted-foreground, #475569);
    font-size: 12px; font-weight: 600; cursor: pointer; text-align: left;
  }
  .tab:hover { background: var(--accent, #eef2ff); color: var(--accent-foreground, #1e3a8a); }
  .tab.active { background: var(--primary, #1d4ed8); color: var(--primary-foreground, #ffffff); border-color: var(--primary, #1d4ed8); }
  .tab-hidden { display: none; }
  .atlas-tree.show-all .tab-hidden { display: inline-flex; }
  .tab-more {
    margin-left: 18px;
    padding: 4px 8px; border-radius: 7px; border: 1px dashed var(--border, #94a3b8);
    background: transparent; color: var(--muted-foreground, #64748b); font-size: 11.5px; font-weight: 600; cursor: pointer;
  }
  .tree-pre { font-family: var(--font-mono, ui-monospace, monospace); color: #94a3b8; font-size: 11px; }
  .tab.active .tree-pre { color: rgba(255,255,255,0.75); }
  .ltag { display: inline-block; padding: 1px 5px; border-radius: 4px; font-size: 10px; font-weight: 700; }
  .l-L1 { background: #dbeafe; color: #1e40af; }
  .l-L2 { background: #fef3c7; color: #92400e; }
  .l-L3 { background: #dcfce7; color: #166534; }
  .tab.active .ltag { background: rgba(255,255,255,0.22); color: #ffffff; }
  .towner {
    font-size: 10.5px; font-weight: 500; padding: 1px 6px; border-radius: 999px;
    background: rgba(148,163,184,0.16); color: #64748b;
  }
  .tab.active .towner { background: rgba(255,255,255,0.18); color: #e2e8f0; }
  .tbadge { font-size: 11px; opacity: 0.92; margin-left: 2px; }

  .ctrls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .seg { display: inline-flex; border: 1px solid var(--border, #cbd5e1); border-radius: 8px; overflow: hidden; background: var(--muted, #f8fafc); }
  .cbtn {
    padding: 5px 9px; border: 0; background: transparent; color: var(--muted-foreground, #475569);
    font-size: 11.5px; font-weight: 600; cursor: pointer;
  }
  .cbtn:hover { background: var(--accent, #eef2ff); color: var(--accent-foreground, #1e3a8a); }
  .cbtn.active { background: #312e81; color: #ffffff; }

  .crumb-bar {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px;
    margin-bottom: 8px; padding: 5px 10px; border-radius: 8px;
    background: var(--accent, #eef2ff); color: var(--accent-foreground, #312e81);
    border: 1px solid #c7d2fe; font-size: 12px;
  }
  .crumb-trail { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
  .crumb-btn, .obtn {
    padding: 1px 7px; border-radius: 5px; border: 1px solid #a5b4fc; background: #ffffff;
    color: #3730a3; font-size: 11.5px; font-weight: 700; cursor: pointer;
  }
  .crumb-btn:hover, .obtn:hover { background: #e0e7ff; }
  .crumb-sep { color: #6366f1; font-weight: 700; }
  .crumb-cur { font-weight: 700; color: #1e1b4b; padding: 1px 6px; border-radius: 5px; background: rgba(255,255,255,0.78); }
  .layer-brief {
    display: flex; flex-direction: column; gap: 4px;
    margin-bottom: 8px; padding: 7px 10px; border-radius: 8px;
    background: #f8fafc; border: 1px solid var(--border, #cbd5e1);
    color: #1e293b; font-size: 12px;
  }
  .lb-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .lb-role {
    font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 999px;
    background: #e0e7ff; color: #3730a3;
  }
  .lb-own { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px; color: #475569; font-size: 11.5px; }
  .lb-takeaway { font-size: 12.5px; color: #0f172a; line-height: 1.45; }
  .empty-parent {
    padding: 36px 16px; text-align: center; border-radius: 10px;
    border: 1px dashed var(--border, #cbd5e1); background: var(--muted, #f8fafc);
    color: var(--muted-foreground, #64748b); font-size: 12.5px; font-weight: 600;
  }
  .up-btn {
    padding: 3px 9px; border-radius: 6px; border: 1px solid #818cf8; background: #ffffff;
    color: #3730a3; font-size: 11.5px; font-weight: 700; cursor: pointer;
  }
  .up-btn[disabled] { opacity: 0.45; cursor: default; }

  .pane { display: none; }
  .pane.active { display: block; }
  .alert {
    margin-bottom: 10px; padding: 8px 12px; border-radius: 8px;
    background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; font-size: 13px;
  }
  .alert ul { margin: 4px 0 0 18px; padding: 0; }

  .viz-grid { display: grid; grid-template-columns: 1fr; gap: 10px; }
  body.split-view .viz-grid.has-split { grid-template-columns: 1fr 1fr; }
  @media (max-width: 900px) { body.split-view .viz-grid.has-split { grid-template-columns: 1fr; } }
  .parent-col { display: none; }
  body.split-view .parent-col { display: block; }
  .split-only-hdr { display: none; }
  body.split-view .has-split .split-only-hdr { display: block; }
  .viz-hdr {
    font-size: 11.5px; font-weight: 700; padding: 4px 8px; margin-bottom: 4px; border-radius: 6px;
    background: var(--muted, #f1f5f9); color: var(--foreground, #0f172a); border: 1px solid var(--border, #e2e8f0);
  }
  .svg-wrap { border: 1px solid var(--border, #e2e8f0); border-radius: 10px; overflow: hidden; background: #ffffff; color: #0f172a; }
  body.split-view .svg-wrap .ghost-el,
  body.split-view .svg-wrap .inline-before { display: none; }
  svg .drill-node, svg .diff-node, svg .drill-badge { cursor: pointer; }
  svg .drill-node:hover, svg .diff-node:hover, svg .drill-badge:hover { filter: drop-shadow(0 0 5px rgba(79,70,229,0.45)); }

  .review-table-wrap { margin-top: 10px; border: 1px solid var(--border, #cbd5e1); border-radius: 8px; overflow: hidden; background: #ffffff; }
  .review-table { width: 100%; border-collapse: collapse; font-size: 12px; color: #0f172a; }
  .review-table th {
    text-align: left; padding: 7px 10px; background: #f1f5f9; color: #334155;
    font-size: 11.5px; font-weight: 700; border-bottom: 1px solid #cbd5e1;
  }
  .review-table td { padding: 7px 10px; border-top: 1px solid #e2e8f0; vertical-align: top; line-height: 1.45; }
  .review-table td.rt-step { font-weight: 700; color: #1e293b; width: 22%; }
  .rt-old { color: #991b1b; }
  .rt-arr { color: #64748b; padding: 0 4px; }
  .rt-new { color: #065f46; font-weight: 600; }
  .rt-ex { color: #164e63; width: 34%; }
  .review-list { margin: 8px 0 0; padding: 8px 12px 8px 26px; border: 1px solid #cbd5e1; border-radius: 8px; background: #ffffff; font-size: 12px; line-height: 1.55; color: #1e293b; }

  .raw-diff-details {
    margin-top: 10px; border: 1px dashed var(--border, #cbd5e1); border-radius: 8px;
    background: var(--muted, #f8fafc); padding: 6px 10px;
  }
  .raw-diff-details > summary {
    cursor: pointer; font-size: 12px; font-weight: 600; color: var(--muted-foreground, #475569);
    list-style: none;
  }
  .raw-diff-details > summary::-webkit-details-marker { display: none; }
  .dgrid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 10px; margin-top: 10px; }
  .dcard {
    border-radius: 8px; padding: 9px 11px; border: 1px solid var(--border, #e2e8f0);
    font-size: 12px; color: #0f172a; transition: box-shadow 0.2s ease;
  }
  .dcard.card-pulse { box-shadow: 0 0 0 3px #4f46e5; }
  .c-add { background: #f0fdf4; border-color: #86efac; }
  .c-mod { background: #fffbeb; border-color: #fcd34d; }
  .c-bub { background: #eef2ff; border-color: #a5b4fc; }
  .c-rem { background: #fff1f2; border-color: #fda4af; }
  .dhead { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; font-weight: 700; margin-bottom: 6px; }
  .rtag { font-weight: 700; margin-right: 4px; }
  .rnid { font-weight: 500; opacity: 0.55; font-size: 11px; margin-left: 4px; }
  .dbtn {
    padding: 2px 8px; border-radius: 999px; border: 1px solid #818cf8; background: #ffffff;
    color: #3730a3; font-size: 11px; font-weight: 700; cursor: pointer;
  }
  .diff-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .before, .after, .single { background: rgba(255,255,255,0.88); border-radius: 6px; padding: 6px 8px; }
  .lbl { display: block; font-size: 11px; font-weight: 700; color: #475569; margin-bottom: 3px; }
  pre { margin: 0; white-space: pre-wrap; font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace); font-size: 11.5px; line-height: 1.38; }
  .udiff { border-radius: 6px; overflow: hidden; border: 1px solid #e2e8f0; background: #ffffff; font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace); font-size: 11.5px; line-height: 1.45; }
  .dl { padding: 2px 8px; white-space: pre-wrap; }
  .dl-del { background: #ffe4e6; color: #991b1b; }
  .dl-add { background: #dcfce7; color: #166534; }
  .dl-ctx { background: #ffffff; color: #475569; }
  .snap {
    margin-top: 7px; padding: 6px 8px; border-radius: 6px;
    background: #ecfeff; border: 1px solid #a5f3fc; color: #164e63; font-size: 11.5px; line-height: 1.4;
  }
  .empty { margin-top: 10px; font-size: 13px; color: var(--muted-foreground, #64748b); }
"""

_REPORT_JS = """
function escHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function buildOwnerChain(fname) {
  const chain = [];
  const seen = new Set();
  let cur = fname;
  while (cur && !seen.has(cur) && META[cur]) {
    seen.add(cur);
    chain.unshift(cur);
    cur = META[cur].parent ? META[cur].parent.file : null;
  }
  return chain;
}

function syncChrome() {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.file === curFile));
  document.querySelectorAll('.pane').forEach(p => p.classList.toggle('active', p.dataset.file === curFile));
  const m = META[curFile] || {parents: []};
  const chain = buildOwnerChain(curFile);
  const trailHtml = chain.map((f, idx) => {
    const lbl = escHtml(META[f] ? META[f].short : f);
    if (idx === chain.length - 1) {
      return '<span class="crumb-cur">[' + lbl + ']</span>';
    }
    return '<button class="crumb-btn" data-file="' + escHtml(f) + '" onclick="openDiagram(this.dataset.file)">[' + lbl + ']</button>';
  }).join('<span class="crumb-sep"> ↘ </span>');
  document.getElementById('crumb-label').innerHTML = '<span class="crumb-trail"><span>当前位置：</span>' + trailHtml + '</span>';
  const upBtn = document.getElementById('up-btn');
  const upTarget = navStack.length > 0 ? navStack[navStack.length - 1] : (m.parent ? m.parent.file : (m.parents && m.parents.length > 0 ? m.parents[0] : null));
  upBtn.disabled = !upTarget;
  if (upTarget) {
    upBtn.textContent = '↑ 返回上层 (' + (META[upTarget]?.short || upTarget) + ')';
  } else {
    upBtn.textContent = '已在顶层视图';
  }
}

function openDiagram(fname) {
  if (!META[fname]) return;
  navStack.length = 0;
  if (document.querySelector('.tab[data-file="' + fname + '"]')?.classList.contains('tab-hidden')) {
    document.getElementById('tabs-bar')?.classList.add('show-all');
    const btn = document.getElementById('toggle-unchanged-btn');
    if (btn) btn.textContent = '收起未改动分支';
  }
  curFile = fname;
  syncChrome();
}

function drillTo(targetFile, fromFile) {
  if (!META[targetFile]) return;
  if (fromFile && curFile === fromFile) {
    navStack.push(fromFile);
  }
  if (document.querySelector('.tab[data-file="' + targetFile + '"]')?.classList.contains('tab-hidden')) {
    document.getElementById('tabs-bar')?.classList.add('show-all');
    const btn = document.getElementById('toggle-unchanged-btn');
    if (btn) btn.textContent = '收起未改动分支';
  }
  curFile = targetFile;
  syncChrome();
}

function goUp() {
  if (navStack.length > 0) {
    curFile = navStack.pop();
    syncChrome();
    return;
  }
  const m = META[curFile];
  const upTarget = m && m.parent ? m.parent.file : (m && m.parents && m.parents.length > 0 ? m.parents[0] : null);
  if (upTarget) {
    curFile = upTarget;
    syncChrome();
  }
}

function setDiffMode(mode) {
  document.body.classList.toggle('split-view', mode === 'split');
  document.getElementById('mode-overlay').classList.toggle('active', mode === 'overlay');
  document.getElementById('mode-split').classList.toggle('active', mode === 'split');
}

function setZoomMode(mode) {
  document.querySelectorAll('svg.diff-svg').forEach(svg => {
    const vb = mode === 'hunk' ? svg.dataset.vbHunk : svg.dataset.vbFull;
    if (vb) svg.setAttribute('viewBox', vb);
  });
  document.getElementById('zoom-hunk').classList.toggle('active', mode === 'hunk');
  document.getElementById('zoom-full').classList.toggle('active', mode === 'full');
}

function toggleUnchangedTabs() {
  const bar = document.getElementById('tabs-bar');
  const btn = document.getElementById('toggle-unchanged-btn');
  if (!bar || !btn) return;
  const shown = bar.classList.toggle('show-all');
  btn.textContent = shown ? '收起未改动分支' : btn.dataset.label;
}

function focusCard(stem, nid) {
  const raw = document.getElementById('raw_' + stem);
  if (raw) raw.open = true;
  const el = document.getElementById('card_' + stem + '_' + nid);
  if (!el) return;
  el.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  el.classList.remove('card-pulse');
  void el.offsetWidth;
  el.classList.add('card-pulse');
  setTimeout(() => el.classList.remove('card-pulse'), 1400);
}
syncChrome();
"""


def render_html_report(
    diffs: list[dict[str, Any]],
    delta_bundle: dict[str, Any] | None,
    artifacts_manifest: dict[str, Any] | None = None,
) -> str:
    """Render an interactive Orca-compliant single-file Graph Diff & Outcome Board HTML viewer (<512KB)."""
    has_any_changed = any(sum(d["counts"].values()) > 0 or d["bubbled"] > 0 or d["alerts"] for d in diffs)
    by_file = {d["file"]: d for d in diffs}
    layer_rank = {"L1": 0, "L2": 1, "L3": 2}

    roots = sorted(
        [d for d in diffs if not d.get("parent_links")],
        key=lambda d: (layer_rank.get(d["file"][:2], 3), d["file"]),
    )
    tree_rows: list[tuple[dict[str, Any], int, dict[str, str] | None, bool]] = []
    visited: set[str] = set()

    def _walk_tree(d: dict[str, Any], depth: int, p_link: dict[str, str] | None, is_last: bool) -> None:
        fn = d["file"]
        if fn in visited:
            return
        visited.add(fn)
        tree_rows.append((d, depth, p_link, is_last))
        kids = [c for c in d.get("children_links", []) if c["child_file"] in by_file and c["child_file"] not in visited]
        for idx_c, c in enumerate(kids):
            child_d = by_file[c["child_file"]]
            link = {"file": fn, "node_id": c["node_id"], "node_label": c["node_label"]}
            _walk_tree(child_d, depth + 1, link, idx_c == len(kids) - 1)

    for idx_r, r in enumerate(roots):
        _walk_tree(r, 0, None, idx_r == len(roots) - 1)

    orphans = sorted(
        [d for d in diffs if d["file"] not in visited],
        key=lambda d: (layer_rank.get(d["file"][:2], 3), d["file"]),
    )
    for idx_o, o in enumerate(orphans):
        fallback_parent = (o.get("parent_links") or [None])[0]
        _walk_tree(o, 0, fallback_parent, idx_o == len(orphans) - 1)

    snapshots: dict[str, str] = (artifacts_manifest or {}).get("data_snapshots", {}) or {}
    briefs: dict[str, Any] = (artifacts_manifest or {}).get("diagram_briefs", {}) or {}

    tabs_html: list[str] = []
    panes_html: list[str] = []
    file_meta: dict[str, dict[str, Any]] = {}
    unchanged_count = 0

    for idx, (d, depth, p_link, is_last) in enumerate(tree_rows):
        fname = d["file"]
        stem = re.sub(r"[^A-Za-z0-9_]", "_", Path(fname).stem)
        key = f"pane_{stem}"
        layer_tag = fname[:2] if fname[:2] in ("L1", "L2", "L3") else "图"
        title_raw = d.get("title_short") or Path(fname).stem
        parent_link = p_link or (d.get("parent_links") or [None])[0]
        file_meta[fname] = {
            "paneId": key,
            "parents": d["parent_files"],
            "parent": {
                "file": parent_link["file"],
                "nodeId": parent_link["node_id"],
                "nodeLabel": parent_link["node_label"],
            } if parent_link else None,
            "title": title_raw,
            "short": f"{layer_tag} {title_raw}",
        }
        active = " active" if idx == 0 else ""
        c = d["counts"]
        chg_cnt = sum(c.values())
        sub_total = d.get("subtree_total", chg_cnt)
        is_active_tab = (chg_cnt > 0 or d["bubbled"] > 0 or sub_total > 0 or bool(d["alerts"]))
        if chg_cnt and d["bubbled"]:
            badge = f"+{c['added_nodes']} ~{c['modified_nodes']} -{c['removed_nodes']} ↘{d['bubbled']}"
        elif chg_cnt:
            badge = f"+{c['added_nodes']} ~{c['modified_nodes']} -{c['removed_nodes']}"
        elif d["bubbled"] > 0:
            badge = f"↘{d['bubbled']}"
        else:
            badge = "无改动"

        hidden_cls = ""
        if has_any_changed and not is_active_tab and depth > 0:
            hidden_cls = " tab-hidden"
            unchanged_count += 1

        tree_pre = f'<span class="tree-pre">{"└─" if is_last else "├─"}</span>' if depth > 0 else ""
        owner_chip = (
            f'<span class="towner">属 {html.escape(parent_link["node_label"])}</span>'
            if parent_link
            else ""
        )
        tabs_html.append(
            f'<button class="tab{active}{hidden_cls}" style="--depth:{depth}" data-file="{html.escape(fname)}" onclick="openDiagram(this.dataset.file)">'
            f'{tree_pre}<span class="ltag l-{html.escape(layer_tag)}">{html.escape(layer_tag)}</span>'
            f'<span>{html.escape(title_raw)}</span>'
            f'{owner_chip}'
            f'<span class="tbadge">{badge}</span></button>'
        )

        alerts_html = ""
        if d["alerts"]:
            items = "".join(f"<li>{html.escape(a)}</li>" for a in d["alerts"])
            alerts_html = f'<div class="alert"><strong>⚠ 盲审疑点告警：</strong><ul>{items}</ul></div>'

        cards_html: list[str] = []
        fallback_bullets: list[str] = []
        sorted_bubbled = sorted(d["bubbled_nodes"].items(), key=lambda item: _node_flow_key(d, item[0]))
        for nid, bub in sorted_bubbled:
            if d["node_status_t"].get(nid) != "bubbled":
                continue
            cf = bub["child_file"]
            cbadge = _compact_counts_badge(bub["child_counts"])
            human_title = _first_line((d["tg"]["nodes"].get(nid) or d["bg"]["nodes"].get(nid) or {}).get("text", "")) or nid
            fallback_bullets.append(f'<li><strong>↘ 下层有改动：{html.escape(human_title)}</strong>（{html.escape(cbadge)}）</li>')
            snap_html = ""
            if nid in snapshots:
                snap_html = f'<div class="snap"><strong>具体例子：</strong>{html.escape(snapshots[nid])}</div>'
            cards_html.append(
                f'<div class="dcard c-bub" id="card_{html.escape(stem)}_{html.escape(nid)}">'
                f'<div class="dhead"><span>↘ 下层有改动：{html.escape(human_title)} <code class="rnid">{html.escape(nid)}</code></span>'
                f'<button class="dbtn" onclick="drillTo(\'{html.escape(cf)}\', \'{html.escape(fname)}\')">'
                f'下钻 {html.escape(Path(cf).name)} ({html.escape(cbadge)}) →</button></div>'
                f'<div class="single">本节点结构未变，其下属子图已更新（{html.escape(cbadge)}）。</div>'
                f'{snap_html}'
                f'</div>'
            )

        sorted_nodes = sorted(d["node_changes"], key=lambda nc: _node_flow_key(d, str(nc["target_id"] or nc["base_id"])))
        for nc in sorted_nodes:
            st = nc["status"]
            cls = {"added": "c-add", "modified": "c-mod", "removed": "c-rem"}[st]
            tag_short = {"added": "+ 新增", "modified": "~ 改动", "removed": "- 删除"}[st]
            nid = nc["target_id"] or nc["base_id"]
            human_title = _first_line(str(nc.get("text_after") or nc.get("text_before") or nid))
            fallback_bullets.append(f'<li><strong>{html.escape(tag_short)} {html.escape(human_title)}</strong></li>')
            drill_btn = ""
            if nid and nid in d["drill_links"] and st != "removed":
                cf = d["drill_links"][nid]
                drill_btn = (
                    f'<button class="dbtn" onclick="drillTo(\'{html.escape(cf)}\', \'{html.escape(fname)}\')">'
                    f'↘ 下钻 {html.escape("_".join(Path(cf).stem.split("_")[:2]))}</button>'
                )
            if st == "modified":
                shape_note = (
                    f'<div class="lbl">形态变化: {html.escape(nc["shape_before"])} → {html.escape(nc["shape_after"])}</div>'
                    if nc["shape_before"] != nc["shape_after"]
                    else ""
                )
                body = shape_note + _render_line_diff_html(nc["text_before"], nc["text_after"])
            elif st == "added":
                body = f'<div class="single"><span class="lbl">{html.escape(nc["shape_after"])}</span><pre>{html.escape(nc["text_after"])}</pre></div>'
            else:
                body = f'<div class="single"><span class="lbl">{html.escape(nc["shape_before"])}</span><pre>{html.escape(nc["text_before"])}</pre></div>'

            snap_txt = snapshots.get(str(nid)) or (snapshots.get(str(nc.get("base_id"))) if nc.get("base_id") else None)
            snap_html = f'<div class="snap"><strong>具体例子：</strong>{html.escape(snap_txt)}</div>' if snap_txt else ""
            cards_html.append(
                f'<div class="dcard {cls}" id="card_{html.escape(stem)}_{html.escape(str(nid))}">'
                f'<div class="dhead"><span><span class="rtag">{tag_short}</span>{html.escape(human_title)}<code class="rnid">{html.escape(str(nid))}</code></span>{drill_btn}</div>'
                f'{body}{snap_html}</div>'
            )

        for ec in d["edge_changes"]:
            st = ec["status"]
            cls = {"added": "c-add", "modified": "c-mod", "removed": "c-rem"}[st]
            tag = {"added": "+ 新增连线", "modified": "~ 连线改字", "removed": "- 删除连线"}[st]
            route = f"{ec['src']} → {ec['dst']}"
            if st == "modified":
                body = f'<div class="single"><code>{html.escape(route)}</code>：{html.escape(ec["label_before"] or "(无标注)")} → <strong>{html.escape(ec["label_after"] or "(无标注)")}</strong></div>'
            elif st == "added":
                body = f'<div class="single"><code>{html.escape(route)}</code>（{html.escape(ec["label_after"] or "无标注")}）</div>'
            else:
                body = f'<div class="single"><code>{html.escape(route)}</code>（原：{html.escape(ec["label_before"] or "无标注")}）</div>'
            cards_html.append(f'<div class="dcard {cls}"><div class="dhead"><span>{tag}</span></div>{body}</div>')

        brief = briefs.get(fname, {}) if isinstance(briefs, dict) else {}
        points = brief.get("points") if isinstance(brief, dict) else None
        if isinstance(points, list) and points:
            trows: list[str] = []
            for pt in points:
                st_txt = html.escape(str(pt.get("step", "")))
                bf_txt = html.escape(str(pt.get("before", "")))
                af_txt = html.escape(str(pt.get("after", "")))
                ex_txt = html.escape(str(pt.get("example", "")))
                trows.append(
                    f'<tr><td class="rt-step">{st_txt}</td>'
                    f'<td><span class="rt-old">{bf_txt}</span><span class="rt-arr">→</span><span class="rt-new">{af_txt}</span></td>'
                    f'<td class="rt-ex">{ex_txt}</td></tr>'
                )
            review_html = (
                '<div class="review-table-wrap"><table class="review-table">'
                '<thead><tr><th>环节</th><th>改前 → 改后</th><th>具体例子</th></tr></thead>'
                f'<tbody>{"".join(trows)}</tbody></table></div>'
            )
        elif fallback_bullets:
            review_html = f'<ol class="review-list">{"".join(fallback_bullets)}</ol>'
        else:
            review_html = ""

        raw_details_html = (
            f'<details class="raw-diff-details" id="raw_{html.escape(stem)}">'
            f'<summary>▸ 展开逐节点 / 连边原始 Diff（共 {len(cards_html)} 项，点击图上节点也会自动展开定位）</summary>'
            f'<div class="dgrid">{"".join(cards_html)}</div>'
            f'</details>'
            if cards_html
            else '<div class="empty">本层步骤与逻辑无改动，保持原样。</div>'
        )
        diff_list = f"{review_html}{raw_details_html}"

        vb_full, vb_hunk, _ = _compute_viewboxes(d)
        staged_svg = _render_graph_svg(d, mode="staged", vb_full=vb_full, vb_hunk=vb_hunk)
        default_role = {"L1": "L1 · 全局总览", "L2": "L2 · 模块步骤", "L3": "L3 · 规则与边界"}.get(layer_tag, "架构图")
        layer_role = str(brief.get("layer_role") or default_role) if isinstance(brief, dict) else default_role
        takeaway = str(brief.get("takeaway") or "") if isinstance(brief, dict) else ""
        owner_piece = ""
        if parent_link:
            p_diff = by_file.get(parent_link["file"])
            p_layer = parent_link["file"][:2] if parent_link["file"][:2] in ("L1", "L2", "L3") else "图"
            p_title = (p_diff.get("title_short") if p_diff else None) or Path(parent_link["file"]).stem
            owner_piece = (
                f'<span class="lb-own">↳ 归属上层：'
                f'<button class="obtn" data-file="{html.escape(parent_link["file"])}" onclick="openDiagram(this.dataset.file)">'
                f'{html.escape(p_layer)} {html.escape(p_title)}</button>'
                f' → 「<strong>{html.escape(parent_link["node_label"])}</strong>」</span>'
            )
        takeaway_piece = f'<div class="lb-takeaway"><strong>本层结论：</strong>{html.escape(takeaway)}</div>' if takeaway else ""
        layer_brief_html = (
            f'<div class="layer-brief">'
            f'<div class="lb-meta"><span class="lb-role">{html.escape(layer_role)}</span>{owner_piece}</div>'
            f'{takeaway_piece}'
            f'</div>'
        )
        if chg_cnt > 0:
            if len(d["bg"]["nodes"]) == 0:
                parent_body = '<div class="empty-parent">HEAD 原版无此子图，本次新增</div>'
            else:
                parent_svg = _render_graph_svg(d, mode="parent", vb_full=vb_full, vb_hunk=vb_hunk)
                parent_body = f'<div class="svg-wrap">{parent_svg}</div>'
            viz_html = (
                f'<div class="viz-grid has-split">'
                f'<div class="viz-col parent-col"><div class="viz-hdr">Parent（HEAD 上一版原图）</div>{parent_body}</div>'
                f'<div class="viz-col staged-col"><div class="viz-hdr split-only-hdr">Staged（待提交新版图）</div><div class="svg-wrap">{staged_svg}</div></div>'
                f'</div>'
            )
        else:
            viz_html = f'<div class="viz-grid"><div class="viz-col staged-col"><div class="svg-wrap">{staged_svg}</div></div></div>'

        panes_html.append(
            f'<section id="{html.escape(key)}" class="pane{active}" data-file="{html.escape(fname)}">'
            f'{alerts_html}'
            f'{layer_brief_html}'
            f'{viz_html}'
            f'{diff_list}'
            f'</section>'
        )

    if unchanged_count:
        lbl = f"▸ 未改动分支 ({unchanged_count})"
        tabs_html.append(
            f'<button id="toggle-unchanged-btn" class="tab-more" data-label="{html.escape(lbl)}" '
            f'onclick="toggleUnchangedTabs()">{html.escape(lbl)}</button>'
        )

    tot_add_n = sum(d["counts"]["added_nodes"] for d in diffs)
    tot_mod_n = sum(d["counts"]["modified_nodes"] for d in diffs)
    tot_rem_n = sum(d["counts"]["removed_nodes"] for d in diffs)
    tot_edge = sum(d["counts"]["added_edges"] + d["counts"]["modified_edges"] + d["counts"]["removed_edges"] for d in diffs)
    delta_parts = []
    if tot_add_n:
        delta_parts.append(f"+{tot_add_n} 节点")
    if tot_mod_n:
        delta_parts.append(f"~{tot_mod_n} 改动")
    if tot_rem_n:
        delta_parts.append(f"-{tot_rem_n} 删除")
    if tot_edge:
        delta_parts.append(f"连线 Δ{tot_edge}")
    graph_delta_txt = " ".join(delta_parts) or "无结构变化"

    verdict_badge = ""
    if artifacts_manifest:
        ok = str(artifacts_manifest.get("verdict", "PASS")).upper() in {"PASS", "OK", "PASSED", "SUCCESS"} or "✅" in str(artifacts_manifest.get("verdict", ""))
        v_cls = "v-ok" if ok else "v-fail"
        v_lbl = str(artifacts_manifest.get("verdict_label") or artifacts_manifest.get("title") or "通过")
        verdict_badge = f'<span class="vpill {v_cls}">{html.escape(v_lbl)}</span>'

    cf_txt = ", ".join((delta_bundle or {}).get("changed_files", [])) or "无"
    fw_pill = '<span class="fw-pill">盲审防火墙：已隔离 Commit Message 与需求文档</span>' if delta_bundle else ""
    summary_strip = (
        f'<div class="summary-strip">'
        f'{verdict_badge}'
        f'<span class="schip">图谱变动：{html.escape(graph_delta_txt)}</span>'
        f'<span class="schip">变动源码：{html.escape(cf_txt)}</span>'
        f'{fw_pill}'
        f'</div>'
    )

    exec_sum_html = _render_executive_summary(artifacts_manifest)
    outcome_html = _render_outcome_board(artifacts_manifest)
    board_details = ""
    if outcome_html:
        board_details = (
            f'<details class="board-details">'
            f'<summary>▸ 展开实测 KPI 与产物前后对照（测试、目录与 summary.json 样例）</summary>'
            f'{outcome_html}'
            f'</details>'
        )

    initial_file = tree_rows[0][0]["file"] if tree_rows else ""
    meta_json = json.dumps(file_meta, ensure_ascii=False)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>架构改动审阅 · 从全局到细节看懂本次变化</title>
<style>{_REPORT_CSS}</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div class="title">架构改动审阅 · 从全局到细节看懂本次变化</div>
    <div class="legend">
      <span class="pill p-add">[+新增]</span>
      <span class="pill p-mod">[~改动]</span>
      <span class="pill p-rem">[-删除]</span>
      <span class="pill p-bub">[↘下层有改动]</span>
      <span class="pill p-bg">[=未改动]</span>
    </div>
  </div>
  {summary_strip}
  {exec_sum_html}
  {board_details}
  <div class="toolbar">
    <div class="atlas-tree" id="tabs-bar">{''.join(tabs_html)}</div>
    <div class="ctrls">
      <div class="seg" aria-label="Diff 展示模式">
        <button class="cbtn active" id="mode-overlay" onclick="setDiffMode('overlay')">叠加 Diff</button>
        <button class="cbtn" id="mode-split" onclick="setDiffMode('split')">左右对照 (Parent | Staged)</button>
      </div>
      <div class="seg" aria-label="画布聚焦范围">
        <button class="cbtn active" id="zoom-hunk" onclick="setZoomMode('hunk')">聚焦改动区 (Hunk)</button>
        <button class="cbtn" id="zoom-full" onclick="setZoomMode('full')">完整画布</button>
      </div>
    </div>
  </div>
  <div class="crumb-bar">
    <span id="crumb-label">当前位置：{html.escape(initial_file)}</span>
    <button id="up-btn" class="up-btn" onclick="goUp()" disabled>↑ 返回上一层</button>
  </div>
  {''.join(panes_html)}
</div>
<script>
const META = {meta_json};
let curFile = {json.dumps(initial_file)};
const navStack = [];
{_REPORT_JS}
</script>
</body>
</html>
"""


def _load_dir(d: Path) -> dict[str, dict[str, Any]]:
    return {fn.name: json.loads(fn.read_text(encoding="utf-8")) for fn in sorted(d.glob("*.excalidraw"))}


def _export_git_dir(repo: Path, ref: str, subdir: str, dest: Path) -> None:
    proc = subprocess.run(["git", "-C", str(repo), "ls-tree", "--name-only", ref, f"{subdir}/"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return
    for entry in proc.stdout.splitlines():
        if entry.endswith(".excalidraw"):
            show = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{entry}"], capture_output=True, text=True, check=False)
            if show.returncode == 0:
                (dest / Path(entry).name).write_text(show.stdout, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-dir", type=Path, default=None)
    parser.add_argument("--base-ref", default=None)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--diagrams-subdir", default="diagrams")
    parser.add_argument("--target-dir", required=True, type=Path)
    parser.add_argument("--hierarchy", type=Path, default=None)
    parser.add_argument("--delta-bundle", type=Path, default=None)
    parser.add_argument("--artifacts-manifest", type=Path, default=None)
    parser.add_argument("--excalidraw-diff-dir", type=Path, default=None)
    parser.add_argument("--html-out", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    delta_bundle = (
        json.loads(args.delta_bundle.read_text(encoding="utf-8"))
        if args.delta_bundle and args.delta_bundle.is_file()
        else None
    )
    impacted_map = (delta_bundle or {}).get("impacted_diagrams", {})

    hier_path = args.hierarchy or (args.target_dir / "hierarchy.json")
    hierarchy = json.loads(hier_path.read_text(encoding="utf-8")) if hier_path and hier_path.is_file() else None
    manifest = (
        json.loads(args.artifacts_manifest.read_text(encoding="utf-8"))
        if args.artifacts_manifest and args.artifacts_manifest.is_file()
        else None
    )

    with tempfile.TemporaryDirectory() as tmp:
        if args.base_dir is not None:
            base_docs = _load_dir(args.base_dir)
        elif args.base_ref is not None:
            tmp_p = Path(tmp)
            _export_git_dir(args.repo.resolve(), args.base_ref, args.diagrams_subdir.strip("/"), tmp_p)
            base_docs = _load_dir(tmp_p)
        else:
            raise SystemExit("Must pass --base-dir or --base-ref")

    tgt_docs = _load_dir(args.target_dir)
    all_files = sorted(set(base_docs) | set(tgt_docs))
    diffs = [diff_single_diagram(fn, base_docs.get(fn), tgt_docs.get(fn), impacted_map.get(fn)) for fn in all_files]
    apply_hierarchy_bubble_up(diffs, hierarchy)

    if args.excalidraw_diff_dir is not None:
        args.excalidraw_diff_dir.mkdir(parents=True, exist_ok=True)
        for d in diffs:
            overlay = _build_overlay_excalidraw(d)
            out_name = d["file"].replace(".excalidraw", ".diff.excalidraw")
            (args.excalidraw_diff_dir / out_name).write_text(json.dumps(overlay, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.html_out is not None:
        args.html_out.parent.mkdir(parents=True, exist_ok=True)
        html_doc = render_html_report(diffs, delta_bundle, artifacts_manifest=manifest)
        args.html_out.write_text(html_doc, encoding="utf-8")

    summary_payload = [
        {
            "file": d["file"],
            "counts": d["counts"],
            "bubbled": d["bubbled"],
            "alerts": d["alerts"],
            "node_changes": d["node_changes"],
            "edge_changes": d["edge_changes"],
        }
        for d in diffs
    ]
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("| 图谱文件 | +节点 | ~节点 | -节点 | ↘冒泡 | +边 | ~边 | -边 | 告警 |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for d in diffs:
        c = d["counts"]
        al = "; ".join(d["alerts"]) if d["alerts"] else "-"
        print(
            f"| {d['file']} | {c['added_nodes']} | {c['modified_nodes']} | {c['removed_nodes']} "
            f"| {d['bubbled']} | {c['added_edges']} | {c['modified_edges']} | {c['removed_edges']} | {al} |"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
