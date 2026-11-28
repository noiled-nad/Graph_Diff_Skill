#!/usr/bin/env python3
"""Compare baseline vs updated Excalidraw atlases and emit bubble-up Graph Diffs + Outcome Board."""

from __future__ import annotations

import argparse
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
    alerts: list[str] = []

    for bid, tid in matched:
        bn, tn = bnodes[bid], tnodes[tid]
        if bn["shape"] != tn["shape"] or bn["text"] != tn["text"]:
            node_status_t[tid] = "modified"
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

    removed_nodes: list[dict[str, Any]] = []
    for bid, bn in bnodes.items():
        if bid not in b_to_t:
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
                edge_changes.append({
                    "status": "modified",
                    "src": pair[0],
                    "dst": pair[1],
                    "label_before": be["label"],
                    "label_after": te["label"],
                })
            else:
                edge_status_t[te["id"]] = "unchanged"
        for be in bl[n_common:]:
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
        "node_status_t": node_status_t,
        "edge_status_t": edge_status_t,
        "removed_nodes": removed_nodes,
        "removed_edges": removed_edges,
    }


def apply_hierarchy_bubble_up(
    diffs: list[dict[str, Any]],
    hierarchy: dict[str, dict[str, str]] | None,
) -> None:
    """Propagate child diagram changes upward as bubble-up markers and suppress false alerts on macro nodes."""
    by_file = {d["file"]: d for d in diffs}
    parents_of: dict[str, list[str]] = {}
    if hierarchy:
        for p_file, node_map in hierarchy.items():
            for c_file in node_map.values():
                parents_of.setdefault(c_file, [])
                if p_file not in parents_of[c_file]:
                    parents_of[c_file].append(p_file)

    memo: dict[str, dict[str, int]] = {}

    def _subtree_counts(fn: str, visiting: set[str]) -> dict[str, int]:
        if fn in memo:
            return memo[fn]
        res = {k: 0 for k in COUNT_KEYS}
        if fn in visiting or fn not in by_file:
            return res
        next_visiting = visiting | {fn}
        d = by_file[fn]
        for k in COUNT_KEYS:
            res[k] += d["counts"][k]
        if hierarchy:
            seen_children: set[str] = set()
            for child_file in hierarchy.get(fn, {}).values():
                if child_file not in seen_children and child_file in by_file:
                    seen_children.add(child_file)
                    sub = _subtree_counts(child_file, next_visiting)
                    for k in COUNT_KEYS:
                        res[k] += sub[k]
        memo[fn] = res
        return res

    for d in diffs:
        fn = d["file"]
        d["parent_files"] = parents_of.get(fn, [])
        node_map = (hierarchy or {}).get(fn, {})
        bubbled_nodes: dict[str, dict[str, Any]] = {}
        drill_links: dict[str, str] = {}

        for nid, child_file in node_map.items():
            if child_file not in by_file:
                continue
            drill_links[nid] = child_file
            sub_counts = _subtree_counts(child_file, {fn})
            sub_total = sum(sub_counts.values())
            if sub_total > 0:
                bubbled_nodes[nid] = {
                    "child_file": child_file,
                    "child_counts": sub_counts,
                    "child_total": sub_total,
                }
                if d["node_status_t"].get(nid) == "unchanged":
                    d["node_status_t"][nid] = "bubbled"

        d["drill_links"] = drill_links
        d["bubbled_nodes"] = bubbled_nodes
        d["bubbled"] = sum(1 for nid in bubbled_nodes if d["node_status_t"].get(nid) == "bubbled")

        direct_total = sum(d["counts"].values())
        subtree_total = sum(_subtree_counts(fn, set()).values())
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


def _render_diff_svg(diff_res: dict[str, Any]) -> str:
    """Render overlaid interactive SVG supporting click-to-drilldown & bubble-up halos."""
    tg_els = diff_res["tg"]["doc"].get("elements", []) if diff_res["tg"]["doc"] else []
    els = json.loads(json.dumps(tg_els))
    by_id = {e["id"]: e for e in els}
    node_status = diff_res["node_status_t"]
    edge_status = diff_res["edge_status_t"]
    bubbled_nodes = diff_res["bubbled_nodes"]
    drill_links = diff_res["drill_links"]
    cur_file = diff_res["file"]

    min_x, min_y, max_x, max_y = 1e9, 1e9, -1e9, -1e9
    for e in els:
        if e["type"] in ("rectangle", "ellipse", "diamond", "text"):
            if e["type"] == "text" and e.get("containerId"):
                continue
            min_x = min(min_x, e["x"])
            min_y = min(min_y, e["y"])
            max_x = max(max_x, e["x"] + e["width"])
            max_y = max(max_y, e["y"] + e["height"])
        elif e["type"] == "arrow":
            for px, py in e["points"]:
                min_x = min(min_x, e["x"] + px)
                min_y = min(min_y, e["y"] + py)
                max_x = max(max_x, e["x"] + px)
                max_y = max(max_y, e["y"] + py)

    for rm in diff_res["removed_nodes"]:
        se = rm["node"]["shape_el"]
        min_x = min(min_x, se["x"])
        min_y = min(min_y, se["y"])
        max_x = max(max_x, se["x"] + se["width"])
        max_y = max(max_y, se["y"] + se["height"])

    if min_x > max_x:
        min_x, min_y, max_x, max_y = 0, 0, 800, 400
    pad = 52
    vx, vy = round(min_x - pad), round(min_y - pad)
    vw, vh = round(max_x - min_x + pad * 2), round(max_y - min_y + pad * 2)

    stem = re.sub(r"[^A-Za-z0-9_]", "_", Path(cur_file).stem)
    parts = [
        f'<svg viewBox="{vx} {vy} {vw} {vh}" xmlns="http://www.w3.org/2000/svg" '
        f'style="width:100%;height:auto;display:block;background:#ffffff;border-radius:10px;">',
        "<defs>",
    ]
    all_arrow_colors = (
        {e.get("strokeColor", "#475569") for e in els if e["type"] == "arrow"}
        | {re_edge["arrow_el"].get("strokeColor", "#475569") for re_edge in diff_res["removed_edges"]}
        | {"#16a34a", "#d97706", "#dc2626", "#475569"}
    )
    clr_mid: dict[str, str] = {}
    for idx, clr in enumerate(sorted(all_arrow_colors)):
        mid = f"m_{stem}_{idx}"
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
                f'fill="{e["strokeColor"]}" opacity="0.72" font-family="system-ui, sans-serif">'
                f'{html.escape(e["text"])}</text>'
            )

    def _emit_arrow(ae: dict[str, Any], te: dict[str, Any] | None, status: str) -> None:
        pts = [(ae["x"] + px, ae["y"] + py) for px, py in ae["points"]]
        d = "M " + " L ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
        if status == "added":
            clr, sw, dash, op = "#16a34a", 3.2, "", 1.0
        elif status == "modified":
            clr, sw, dash, op = "#d97706", 3.2, "", 1.0
        elif status == "removed":
            clr, sw, dash, op = "#dc2626", 2.2, ' stroke-dasharray="7 5"', 0.78
        else:
            clr = ae.get("strokeColor", "#475569")
            sw = ae.get("strokeWidth", 1.8)
            dash = ' stroke-dasharray="7 5"' if ae.get("strokeStyle") == "dashed" else ""
            op = 0.28
        mid = clr_mid.get(clr, clr_mid["#475569"])
        parts.append(
            f'<path d="{d}" fill="none" stroke="{clr}" stroke-width="{sw}"{dash} opacity="{op}" '
            f'stroke-linejoin="round" stroke-linecap="round" marker-end="url(#{mid})"/>'
        )
        if te:
            lcx = te["x"] + te["width"] / 2
            lcy = te["y"] + te["height"] / 2
            pw, ph = te["width"] + 10, te["height"] + 6
            lbl = ("[-移除] " if status == "removed" else "") + te["text"]
            parts.append(
                f'<rect x="{lcx - pw/2:.1f}" y="{lcy - ph/2:.1f}" width="{pw:.1f}" height="{ph:.1f}" '
                f'rx="4" fill="#ffffff" fill-opacity="0.92" opacity="{op}"/>'
            )
            parts.append(
                f'<text x="{lcx:.1f}" y="{lcy + 4:.1f}" font-size="12" font-weight="600" text-anchor="middle" '
                f'fill="{clr}" opacity="{op}" font-family="system-ui, sans-serif">{html.escape(lbl)}</text>'
            )

    for e in els:
        if e["type"] != "arrow":
            continue
        btxt = [b["id"] for b in (e.get("boundElements") or []) if b["type"] == "text"]
        te = by_id[btxt[0]] if btxt and btxt[0] in by_id else None
        _emit_arrow(e, te, edge_status.get(e["id"], "unchanged"))
    for re_edge in diff_res["removed_edges"]:
        _emit_arrow(re_edge["arrow_el"], re_edge["text_el"], "removed")

    def _shape_markup(t: str, x: float, y: float, w: float, h: float, bg: str, sc: str, sw: float, op: float, dash: str = "") -> str:
        cx, cy = x + w / 2, y + h / 2
        if t == "rectangle":
            return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" ry="10" fill="{bg}" stroke="{sc}" stroke-width="{sw}"{dash} opacity="{op}"/>'
        if t == "ellipse":
            return f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{w/2:.1f}" ry="{h/2:.1f}" fill="{bg}" stroke="{sc}" stroke-width="{sw}"{dash} opacity="{op}"/>'
        d_pts = f"{cx:.1f},{y} {x+w},{cy:.1f} {cx:.1f},{y+h} {x},{cy:.1f}"
        return f'<polygon points="{d_pts}" fill="{bg}" stroke="{sc}" stroke-width="{sw}"{dash} stroke-linejoin="round" opacity="{op}"/>'

    def _emit_shape_node(e: dict[str, Any], te: dict[str, Any] | None, status: str) -> None:
        nid = e["id"]
        t = e["type"]
        x, y, w, h = e["x"], e["y"], e["width"], e["height"]
        cx, cy = x + w / 2, y + h / 2
        drill_target = drill_links.get(nid)
        bub = bubbled_nodes.get(nid)

        if status == "added":
            bg, sc, tc, sw, op, dash = "#dcfce7", "#16a34a", "#14532d", 3.0, 1.0, ""
            pill = ("+ 新增", "#16a34a")
        elif status == "modified":
            bg, sc, tc, sw, op, dash = "#fef3c7", "#d97706", "#78350f", 3.0, 1.0, ""
            pill = ("~ 变更", "#d97706")
        elif status == "removed":
            bg, sc, tc, sw, op, dash = "#ffe4e6", "#dc2626", "#991b1b", 2.4, 0.84, ' stroke-dasharray="7 5"'
            pill = ("- 移除", "#dc2626")
        elif status == "bubbled":
            bg, sc, tc = e["backgroundColor"], e["strokeColor"], e["strokeColor"]
            sw, op, dash = 2.2, 0.96, ""
            pill = None
        else:
            bg, sc, tc = e["backgroundColor"], e["strokeColor"], (te["strokeColor"] if te else e["strokeColor"])
            sw, op, dash = e.get("strokeWidth", 2), 0.30, ""
            pill = None

        if drill_target and status != "removed":
            parts.append(
                f'<g class="drill-node" data-target="{html.escape(drill_target)}" '
                f'onclick="drillTo(\'{html.escape(drill_target)}\', \'{html.escape(cur_file)}\')">'
            )
        else:
            parts.append("<g>")

        if bub is not None:
            parts.append(_shape_markup(t, x - 5, y - 5, w + 10, h + 10, "none", "#4f46e5", 2.8, 0.92, ' stroke-dasharray="6 4"'))

        parts.append(_shape_markup(t, x, y, w, h, bg, sc, sw, op, dash))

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

        # Corner badge(s): status badge left, drill-down / bubble badge right
        if pill:
            ptxt, pclr = pill
            pw = len(ptxt) * 9 + 14
            parts.append(f'<rect x="{x + 6}" y="{y - 11}" width="{pw}" height="18" rx="9" fill="{pclr}"/>')
            parts.append(f'<text x="{x + 6 + pw/2:.1f}" y="{y + 2}" font-size="11" font-weight="700" text-anchor="middle" fill="#ffffff" font-family="system-ui, sans-serif">{html.escape(ptxt)}</text>')

        if bub is not None:
            cbadge = _compact_counts_badge(bub["child_counts"])
            short_child = Path(bub["child_file"]).stem.split("_")[0] + "_" + Path(bub["child_file"]).stem.split("_")[1]
            dtxt = f"↘ 下钻 {short_child} ({cbadge})"
            dw = len(dtxt) * 7.5 + 22
            parts.append(f'<rect x="{x + w - dw - 4:.1f}" y="{y - 12}" width="{dw:.1f}" height="20" rx="10" fill="#4f46e5"/>')
            parts.append(f'<text x="{x + w - dw/2 - 4:.1f}" y="{y + 2}" font-size="11" font-weight="700" text-anchor="middle" fill="#ffffff" font-family="system-ui, sans-serif">{html.escape(dtxt)}</text>')
        elif drill_target and status in ("added", "modified"):
            short_child = "_".join(Path(drill_target).stem.split("_")[:2])
            dtxt = f"↘ {short_child}"
            dw = len(dtxt) * 7.5 + 16
            parts.append(f'<rect x="{x + w - dw - 4:.1f}" y="{y - 11}" width="{dw:.1f}" height="18" rx="9" fill="#6366f1"/>')
            parts.append(f'<text x="{x + w - dw/2 - 4:.1f}" y="{y + 2}" font-size="10.5" font-weight="700" text-anchor="middle" fill="#ffffff" font-family="system-ui, sans-serif">{html.escape(dtxt)}</text>')

        parts.append("</g>")

    for e in els:
        if e["type"] in ("rectangle", "ellipse", "diamond"):
            btxt = [b["id"] for b in (e.get("boundElements") or []) if b["type"] == "text"]
            te = by_id[btxt[0]] if btxt and btxt[0] in by_id else None
            _emit_shape_node(e, te, node_status.get(e["id"], "unchanged"))

    for rm in diff_res["removed_nodes"]:
        _emit_shape_node(rm["node"]["shape_el"], rm["node"]["text_el"], "removed")

    parts.append("</svg>")
    return "\n".join(parts)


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


def render_html_report(
    diffs: list[dict[str, Any]],
    delta_bundle: dict[str, Any] | None,
    artifacts_manifest: dict[str, Any] | None = None,
) -> str:
    """Render an interactive Orca-compliant single-file Graph Diff & Outcome Board HTML viewer (<512KB)."""
    def _sort_key(d: dict[str, Any]) -> tuple[int, int, str]:
        layer_rank = {"L1": 0, "L2": 1, "L3": 2}.get(d["file"][:2], 3)
        activity = sum(d["counts"].values()) + d["bubbled"] * 2 + len(d["alerts"]) * 10
        return (layer_rank, -activity, d["file"])

    ordered = sorted(diffs, key=_sort_key)
    snapshots: dict[str, str] = (artifacts_manifest or {}).get("data_snapshots", {}) or {}

    tabs_html: list[str] = []
    panes_html: list[str] = []
    file_meta: dict[str, dict[str, Any]] = {}

    for idx, d in enumerate(ordered):
        fname = d["file"]
        key = f"pane_{re.sub(r'[^A-Za-z0-9_]', '_', Path(fname).stem)}"
        file_meta[fname] = {
            "paneId": key,
            "parents": d["parent_files"],
            "short": "_".join(Path(fname).stem.split("_")[:2]),
        }
        active = " active" if idx == 0 else ""
        c = d["counts"]
        chg_cnt = sum(c.values())
        if chg_cnt:
            badge = f"+{c['added_nodes']} ~{c['modified_nodes']} -{c['removed_nodes']}"
        elif d["bubbled"] > 0:
            badge = f"↘{d['bubbled']}"
        else:
            badge = "无改动"

        layer_tag = fname[:2] if fname[:2] in ("L1", "L2", "L3") else "图"
        tabs_html.append(
            f'<button class="tab{active}" data-file="{html.escape(fname)}" onclick="openDiagram(\'{html.escape(fname)}\')">'
            f'<span class="ltag l-{html.escape(layer_tag)}">{html.escape(layer_tag)}</span>'
            f'{html.escape("_".join(Path(fname).stem.split("_")[1:3]) or Path(fname).stem)} '
            f'<span class="tbadge">{badge}</span></button>'
        )

        alerts_html = ""
        if d["alerts"]:
            items = "".join(f"<li>{html.escape(a)}</li>" for a in d["alerts"])
            alerts_html = f'<div class="alert"><strong>⚠ 盲审疑点告警：</strong><ul>{items}</ul></div>'

        cards_html: list[str] = []
        for nid, bub in d["bubbled_nodes"].items():
            if d["node_status_t"].get(nid) != "bubbled":
                continue
            cf = bub["child_file"]
            cbadge = _compact_counts_badge(bub["child_counts"])
            snap_html = ""
            if nid in snapshots:
                snap_html = f'<div class="snap"><strong>📊 真实数据样例：</strong>{html.escape(snapshots[nid])}</div>'
            cards_html.append(
                f'<div class="dcard c-bub">'
                f'<div class="dhead"><span>↘ 下层逻辑演进冒泡</span>'
                f'<button class="dbtn" onclick="drillTo(\'{html.escape(cf)}\', \'{html.escape(fname)}\')">'
                f'点此下钻 {html.escape(Path(cf).name)} ({html.escape(cbadge)}) →</button></div>'
                f'<div class="single">主视图节点 <code>{html.escape(nid)}</code> 骨架稳固，下层实现已更新（{html.escape(cbadge)}）。</div>'
                f'{snap_html}'
                f'</div>'
            )

        for nc in d["node_changes"]:
            st = nc["status"]
            cls = {"added": "c-add", "modified": "c-mod", "removed": "c-rem"}[st]
            tag = {"added": "+ 新增节点", "modified": "~ 节点变更", "removed": "- 移除节点"}[st]
            nid = nc["target_id"] or nc["base_id"]
            drill_btn = ""
            if nid and nid in d["drill_links"] and st != "removed":
                cf = d["drill_links"][nid]
                drill_btn = (
                    f'<button class="dbtn" onclick="drillTo(\'{html.escape(cf)}\', \'{html.escape(fname)}\')">'
                    f'↘ 下钻 {html.escape("_".join(Path(cf).stem.split("_")[:2]))}</button>'
                )
            if st == "modified":
                body = (
                    f'<div class="diff-cols">'
                    f'<div class="before"><span class="lbl">变更前 ({html.escape(nc["shape_before"])})</span><pre>{html.escape(nc["text_before"])}</pre></div>'
                    f'<div class="after"><span class="lbl">变更后 ({html.escape(nc["shape_after"])})</span><pre>{html.escape(nc["text_after"])}</pre></div>'
                    f'</div>'
                )
            elif st == "added":
                body = f'<div class="single"><span class="lbl">{html.escape(nc["shape_after"])}</span><pre>{html.escape(nc["text_after"])}</pre></div>'
            else:
                body = f'<div class="single"><span class="lbl">{html.escape(nc["shape_before"])}</span><pre>{html.escape(nc["text_before"])}</pre></div>'

            snap_txt = snapshots.get(str(nid)) or (snapshots.get(str(nc.get("base_id"))) if nc.get("base_id") else None)
            snap_html = f'<div class="snap"><strong>📊 真实数据样例：</strong>{html.escape(snap_txt)}</div>' if snap_txt else ""
            cards_html.append(
                f'<div class="dcard {cls}"><div class="dhead"><span>{tag} <code>{html.escape(str(nid))}</code></span>{drill_btn}</div>{body}{snap_html}</div>'
            )

        for ec in d["edge_changes"]:
            st = ec["status"]
            cls = {"added": "c-add", "modified": "c-mod", "removed": "c-rem"}[st]
            tag = {"added": "+ 新增连边", "modified": "~ 连边改标", "removed": "- 移除连边"}[st]
            route = f"{ec['src']} → {ec['dst']}"
            if st == "modified":
                body = f'<div class="single"><code>{html.escape(route)}</code>：{html.escape(ec["label_before"] or "(无标注)")} → <strong>{html.escape(ec["label_after"] or "(无标注)")}</strong></div>'
            elif st == "added":
                body = f'<div class="single"><code>{html.escape(route)}</code>（{html.escape(ec["label_after"] or "无标注")}）</div>'
            else:
                body = f'<div class="single"><code>{html.escape(route)}</code>（原：{html.escape(ec["label_before"] or "无标注")}）</div>'
            cards_html.append(f'<div class="dcard {cls}"><div class="dhead"><span>{tag}</span></div>{body}</div>')

        diff_list = (
            f'<div class="dgrid">{"".join(cards_html)}</div>'
            if cards_html
            else '<div class="empty">本层图谱无结构改动，可切换或下钻其他层级查看细节。</div>'
        )
        svg = _render_diff_svg(d)
        panes_html.append(
            f'<section id="{html.escape(key)}" class="pane{active}" data-file="{html.escape(fname)}">'
            f'{alerts_html}'
            f'<div class="svg-wrap">{svg}</div>'
            f'{diff_list}'
            f'</section>'
        )

    code_summary = ""
    if delta_bundle:
        cf = ", ".join(delta_bundle.get("changed_files", [])) or "无"
        cs = ", ".join(delta_bundle.get("changed_symbols", [])[:12]) or "无"
        code_summary = (
            f'<div class="meta-bar">'
            f'<span><strong>涉及模块：</strong>{html.escape(cf)}</span>'
            f'<span><strong>盲审捕捉到的核心函数变化：</strong>{html.escape(cs)}</span>'
            f'<span class="fw-pill">盲审信息防火墙已隔离 Commit Message / 需求描述</span>'
            f'</div>'
        )

    outcome_html = _render_outcome_board(artifacts_manifest)
    initial_file = ordered[0]["file"] if ordered else ""
    meta_json = json.dumps(file_meta, ensure_ascii=False)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>架构演进审阅面板 v2 · 产物对比 + 冒泡逻辑图 Diff</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 14px 16px;
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg, #f8fafc); color: var(--text, #0f172a);
  }}
  .wrap {{
    background: var(--surface, #ffffff);
    border: 1px solid var(--border, #e2e8f0);
    border-radius: 12px; padding: 14px 16px;
  }}
  .top {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 10px; }}
  .title {{ font-size: 16px; font-weight: 700; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 8px; font-size: 12px; color: var(--muted, #475569); }}
  .pill {{ padding: 2px 8px; border-radius: 999px; font-weight: 600; font-size: 12px; }}
  .p-add {{ background: #dcfce7; color: #166534; border: 1px solid #86efac; }}
  .p-mod {{ background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }}
  .p-bub {{ background: #eef2ff; color: #3730a3; border: 1px solid #a5b4fc; }}
  .p-rem {{ background: #ffe4e6; color: #9f1239; border: 1px solid #fda4af; }}
  .p-bg  {{ background: #f1f5f9; color: #64748b; border: 1px solid #cbd5e1; }}

  .board {{
    margin-bottom: 14px; padding: 12px 14px; border-radius: 10px;
    background: var(--cap-bg, #f8fafc); border: 1px solid var(--border, #cbd5e1);
  }}
  .btop {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 10px; }}
  .btitle {{ font-size: 14px; font-weight: 700; color: var(--text, #0f172a); }}
  .bsum {{ font-size: 12px; color: var(--muted, #475569); margin-top: 3px; }}
  .vpill {{ padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; white-space: nowrap; }}
  .v-ok {{ background: #dcfce7; color: #166534; border: 1px solid #86efac; }}
  .v-fail {{ background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }}
  .kgrid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; margin-bottom: 10px; }}
  .kpi {{ background: var(--surface, #ffffff); border: 1px solid var(--border, #e2e8f0); border-radius: 8px; padding: 8px 10px; }}
  .klbl {{ font-size: 11px; color: var(--muted, #64748b); display: flex; justify-content: space-between; gap: 6px; }}
  .kbadge {{ background: #dbeafe; color: #1d4ed8; padding: 0 6px; border-radius: 999px; font-weight: 600; }}
  .kval {{ font-size: 13px; font-weight: 700; margin-top: 4px; }}
  .kold {{ color: #64748b; text-decoration: line-through; font-weight: 500; }}
  .karr {{ color: #94a3b8; }}
  .knew {{ color: #0f766e; }}
  .agrid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 10px; }}
  .acard {{ background: var(--surface, #ffffff); border: 1px solid var(--border, #e2e8f0); border-radius: 8px; padding: 9px 11px; }}
  .ahead {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 6px; font-size: 12px; }}
  .asub {{ font-size: 11px; color: var(--muted, #64748b); }}

  .meta-bar {{
    display: flex; flex-wrap: wrap; gap: 12px; align-items: center; font-size: 12px;
    padding: 7px 10px; margin-bottom: 10px; border-radius: 8px;
    background: var(--cap-bg, #f1f5f9); color: var(--muted, #334155);
  }}
  .fw-pill {{ margin-left: auto; background: #e0f2fe; color: #0369a1; padding: 2px 8px; border-radius: 999px; font-weight: 600; }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 8px; }}
  .tab {{
    padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border, #cbd5e1);
    background: var(--tab-bg, #f8fafc); color: var(--muted, #475569); font-size: 12px; font-weight: 600; cursor: pointer;
  }}
  .tab.active {{ background: #1d4ed8; color: #ffffff; border-color: #1d4ed8; }}
  .ltag {{ display: inline-block; padding: 1px 5px; border-radius: 4px; font-size: 10px; margin-right: 5px; font-weight: 700; }}
  .l-L1 {{ background: #dbeafe; color: #1e40af; }}
  .l-L2 {{ background: #fef3c7; color: #92400e; }}
  .l-L3 {{ background: #dcfce7; color: #166534; }}
  .tab.active .ltag {{ background: rgba(255,255,255,0.22); color: #ffffff; }}
  .tbadge {{ font-size: 11px; opacity: 0.9; margin-left: 4px; }}

  .crumb-bar {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px;
    margin-bottom: 8px; padding: 6px 10px; border-radius: 8px;
    background: #eef2ff; border: 1px solid #c7d2fe; font-size: 12px; color: #312e81;
  }}
  .up-btn {{
    padding: 3px 9px; border-radius: 6px; border: 1px solid #818cf8; background: #ffffff;
    color: #3730a3; font-size: 12px; font-weight: 700; cursor: pointer;
  }}
  .up-btn[disabled] {{ opacity: 0.45; cursor: default; }}

  .pane {{ display: none; }}
  .pane.active {{ display: block; }}
  .alert {{
    margin-bottom: 10px; padding: 8px 12px; border-radius: 8px;
    background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; font-size: 13px;
  }}
  .alert ul {{ margin: 4px 0 0 18px; padding: 0; }}
  .svg-wrap {{ border: 1px solid var(--border, #e2e8f0); border-radius: 10px; overflow: hidden; background: #ffffff; }}
  svg .drill-node {{ cursor: pointer; }}
  svg .drill-node:hover {{ filter: drop-shadow(0 0 5px rgba(79,70,229,0.45)); }}

  .dgrid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 10px; margin-top: 12px; }}
  .dcard {{ border-radius: 8px; padding: 10px 12px; border: 1px solid var(--border, #e2e8f0); font-size: 12px; }}
  .c-add {{ background: #f0fdf4; border-color: #86efac; }}
  .c-mod {{ background: #fffbeb; border-color: #fcd34d; }}
  .c-bub {{ background: #eef2ff; border-color: #a5b4fc; }}
  .c-rem {{ background: #fff1f2; border-color: #fda4af; }}
  .dhead {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; font-weight: 700; margin-bottom: 6px; }}
  .dbtn {{
    padding: 2px 8px; border-radius: 999px; border: 1px solid #818cf8; background: #ffffff;
    color: #3730a3; font-size: 11px; font-weight: 700; cursor: pointer;
  }}
  .diff-cols {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }}
  .before, .after, .single {{ background: rgba(255,255,255,0.85); border-radius: 6px; padding: 6px 8px; }}
  .lbl {{ display: block; font-size: 11px; font-weight: 700; color: #475569; margin-bottom: 3px; }}
  pre {{ margin: 0; white-space: pre-wrap; font-family: ui-monospace, SFMono-Regular, monospace; font-size: 11.5px; line-height: 1.38; }}
  .snap {{
    margin-top: 7px; padding: 6px 8px; border-radius: 6px;
    background: #ecfeff; border: 1px solid #a5f3fc; color: #164e63; font-size: 11.5px; line-height: 1.4;
  }}
  .empty {{ margin-top: 10px; font-size: 13px; color: #64748b; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div class="title">架构演进审阅面板 v2 · 直观产物验收 + 三层冒泡逻辑图 Diff</div>
    <div class="legend">
      <span class="pill p-add">[+新增]</span>
      <span class="pill p-mod">[~变更]</span>
      <span class="pill p-bub">[↘冒泡待下钻]</span>
      <span class="pill p-rem">[-移除幽灵]</span>
      <span class="pill p-bg">[=淡化背景]</span>
    </div>
  </div>
  {outcome_html}
  {code_summary}
  <div class="tabs">{''.join(tabs_html)}</div>
  <div class="crumb-bar">
    <span id="crumb-label">当前视图：{html.escape(initial_file)}（点击图上带紫色虚线「↘ 下钻」节点可逐层深入理解细节）</span>
    <button id="up-btn" class="up-btn" onclick="goUp()" disabled>↑ 返回上一层</button>
  </div>
  {''.join(panes_html)}
</div>
<script>
const META = {meta_json};
let curFile = {json.dumps(initial_file)};
const navStack = [];

function syncChrome() {{
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.file === curFile));
  document.querySelectorAll('.pane').forEach(p => p.classList.toggle('active', p.dataset.file === curFile));
  const m = META[curFile] || {{parents: []}};
  const trail = [...navStack, curFile].map(f => (META[f] ? META[f].short : f)).join(' ↘ ');
  document.getElementById('crumb-label').textContent =
    '当前导航：' + trail + '  （点击图上带「↘ 下钻」胶囊节点可逐层深入，无需翻代码）';
  const upBtn = document.getElementById('up-btn');
  const canUp = navStack.length > 0 || (m.parents && m.parents.length > 0);
  upBtn.disabled = !canUp;
  if (navStack.length > 0) {{
    upBtn.textContent = '↑ 返回上层 (' + (META[navStack[navStack.length - 1]]?.short || navStack[navStack.length - 1]) + ')';
  }} else if (m.parents && m.parents.length > 0) {{
    upBtn.textContent = '↑ 回到上层 (' + (META[m.parents[0]]?.short || m.parents[0]) + ')';
  }} else {{
    upBtn.textContent = '已在顶层视图';
  }}
}}

function openDiagram(fname) {{
  if (!META[fname]) return;
  navStack.length = 0;
  curFile = fname;
  syncChrome();
}}

function drillTo(targetFile, fromFile) {{
  if (!META[targetFile]) return;
  if (fromFile && curFile === fromFile) {{
    navStack.push(fromFile);
  }}
  curFile = targetFile;
  syncChrome();
}}

function goUp() {{
  if (navStack.length > 0) {{
    curFile = navStack.pop();
    syncChrome();
    return;
  }}
  const m = META[curFile];
  if (m && m.parents && m.parents.length > 0) {{
    curFile = m.parents[0];
    syncChrome();
  }}
}}
syncChrome();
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
