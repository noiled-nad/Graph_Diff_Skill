"""Deterministic Excalidraw builder for v4 value-first 3-layer architecture diagrams."""

from __future__ import annotations

import hashlib
from typing import Any

STYLES: dict[str, tuple[str, str, str]] = {
    "neutral": ("#f1f5f9", "#334155", "#0f172a"),
    "blue":    ("#dbeafe", "#1d4ed8", "#1e3a8a"),
    "green":   ("#dcfce7", "#15803d", "#14532d"),
    "amber":   ("#fef3c7", "#b45309", "#78350f"),
    "orange":  ("#ffedd5", "#c2410c", "#7c2d12"),
    "red":     ("#fee2e2", "#b91c1c", "#7f1d1d"),
    "purple":  ("#f3e8ff", "#7e22ce", "#581c87"),
    "sky":     ("#e0f2fe", "#0369a1", "#0c4a6e"),
    "cyan":    ("#ecfeff", "#0e7490", "#164e63"),
    "rose":    ("#ffe4e6", "#be123c", "#881337"),
}

UNIT_LIMITS: dict[str, int] = {
    "rectangle": 38,
    "ellipse": 34,
    "diamond": 30,
}


def cjk_units(text: str) -> int:
    """Count display width units where ASCII=1 and non-ASCII=2."""
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def est_text_box(text: str, fs: int) -> tuple[float, float]:
    """Estimate rendered pixel bounding box (width, height) for Excalidraw fontFamily=5."""
    lines = text.split("\n")
    max_w = 0.0
    for line in lines:
        w = sum((fs * 1.04 if ord(c) > 127 else fs * 0.56) for c in line)
        max_w = max(max_w, w)
    h = len(lines) * fs * 1.32
    return max_w, h


def _stable_int(token: str, mod: int = 2_000_000_000) -> int:
    digest = hashlib.sha1(token.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % mod + 1


def _seg_intersects_aabb(
    p1: tuple[float, float],
    p2: tuple[float, float],
    rx1: float,
    ry1: float,
    rx2: float,
    ry2: float,
) -> bool:
    """Liang-Barsky segment vs axis-aligned bounding box test."""
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - rx1), (dx, rx2 - x1), (-dy, y1 - ry1), (dy, ry2 - y1)):
        if p == 0:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                if t > t1:
                    return False
                if t > t0:
                    t0 = t
            else:
                if t < t0:
                    return False
                if t < t1:
                    t1 = t
    return t0 <= t1


class Canvas:
    """Deterministic orthogonal/knowledge-graph Excalidraw builder with built-in geometry checks."""

    def __init__(self, key: str):
        self.key = key
        self.nodes: dict[str, dict[str, Any]] = {}
        self.headers: list[dict[str, Any]] = []
        self.edges: list[dict[str, Any]] = []

    def add_node(
        self,
        nid: str,
        shape: str,
        cx: float,
        cy: float,
        text: str,
        tone: str = "neutral",
        fs: int = 13,
        require_symbol_anchor: bool = True,
    ) -> None:
        if shape not in UNIT_LIMITS:
            raise ValueError(f"Unsupported shape: {shape}")
        lines = text.split("\n")
        if not 1 <= len(lines) <= 3:
            raise AssertionError(f"[{self.key}:{nid}] lines must be 1..3, got {len(lines)}: {text!r}")
        limit = UNIT_LIMITS[shape]
        for ln in lines:
            u = cjk_units(ln)
            if u > limit:
                raise AssertionError(f"[{self.key}:{nid}:{shape}] line exceeds {limit} units ({u}): {ln!r}")
        if require_symbol_anchor and ("(" not in text or ")" not in text):
            raise AssertionError(f"[{self.key}:{nid}] missing parenthesized (symbol) anchor: {text!r}")
        if nid in self.nodes:
            raise AssertionError(f"[{self.key}] duplicate node id: {nid}")

        tw, th = est_text_box(text, fs)
        if shape == "rectangle":
            w = max(185.0, tw + 34.0)
            h = max(68.0, th + 24.0)
        elif shape == "ellipse":
            w = max(215.0, (tw + 26.0) * 1.42)
            h = max(92.0, (th + 20.0) * 1.54)
        else:
            w = max(225.0, (tw + 24.0) * 1.92)
            h = max(100.0, (th + 18.0) * 1.92)

        rw, rh = round(w), round(h)
        x, y = round(cx - rw / 2), round(cy - rh / 2)
        bg, sc, tc = STYLES[tone]
        self.nodes[nid] = {
            "id": nid,
            "shape": shape,
            "cx": cx,
            "cy": cy,
            "x": x,
            "y": y,
            "w": rw,
            "h": rh,
            "text": text,
            "fs": fs,
            "bg": bg,
            "sc": sc,
            "tc": tc,
            "bound": [],
        }

    def add_header(self, x: float, y: float, text: str, fs: int = 16, color: str = "#334155") -> None:
        tw, th = est_text_box(text, fs)
        idx = len(self.headers) + 1
        self.headers.append({
            "id": f"{self.key}_hdr_{idx:02d}",
            "x": round(x),
            "y": round(y),
            "w": round(tw + 10),
            "h": round(th + 4),
            "text": text,
            "fs": fs,
            "color": color,
        })

    def add_edge(
        self,
        src: str,
        dst: str,
        label: str = "",
        kind: str = "trib",
        src_side: str | None = None,
        dst_side: str | None = None,
        src_offset: float = 0.0,
        dst_offset: float = 0.0,
        corridor_x: float | None = None,
        corridor_y: float | None = None,
        abs_mids: list[tuple[float, float]] | None = None,
        elbow: str | None = None,
        dashed: bool | None = None,
        color: str | None = None,
        label_seg: int | None = None,
    ) -> None:
        if src not in self.nodes or dst not in self.nodes:
            raise AssertionError(f"[{self.key}] edge references missing node: {src}->{dst}")
        self.edges.append({
            "src": src,
            "dst": dst,
            "label": label,
            "kind": kind,
            "src_side": src_side,
            "dst_side": dst_side,
            "src_offset": src_offset,
            "dst_offset": dst_offset,
            "corridor_x": corridor_x,
            "corridor_y": corridor_y,
            "abs_mids": abs_mids,
            "elbow": elbow,
            "dashed": dashed,
            "color": color,
            "label_seg": label_seg,
        })

    def _port(self, nid: str, side: str, offset: float = 0.0) -> tuple[float, float]:
        n = self.nodes[nid]
        x, y, w, h = n["x"], n["y"], n["w"], n["h"]
        cx, cy = x + w / 2, y + h / 2
        if side == "left":
            return (x, cy + offset * h * 0.35)
        if side == "right":
            return (x + w, cy + offset * h * 0.35)
        if side == "top":
            return (cx + offset * w * 0.35, y)
        if side == "bottom":
            return (cx + offset * w * 0.35, y + h)
        raise ValueError(f"Unsupported side: {side}")

    def _auto_sides(self, s_id: str, d_id: str) -> tuple[str, str]:
        s, d = self.nodes[s_id], self.nodes[d_id]
        dx, dy = d["cx"] - s["cx"], d["cy"] - s["cy"]
        if abs(dx) >= abs(dy):
            return ("right", "left") if dx >= 0 else ("left", "right")
        return ("bottom", "top") if dy >= 0 else ("top", "bottom")

    def build(self) -> dict[str, Any]:
        nlist = list(self.nodes.values())
        if not nlist:
            raise AssertionError(f"[{self.key}] canvas has no nodes")

        present_shapes = {n["shape"] for n in nlist}
        if present_shapes != {"rectangle", "ellipse", "diamond"}:
            raise AssertionError(f"[{self.key}] must include all 3 shape types, got {present_shapes}")

        for i in range(len(nlist)):
            a = nlist[i]
            for j in range(i + 1, len(nlist)):
                b = nlist[j]
                gx = max(b["x"] - (a["x"] + a["w"]), a["x"] - (b["x"] + b["w"]))
                gy = max(b["y"] - (a["y"] + a["h"]), a["y"] - (b["y"] + b["h"]))
                if gx < 20 and gy < 20:
                    raise AssertionError(f"[{self.key}] Node overlap: {a['id']} vs {b['id']} gap=({gx},{gy})")

        for h in self.headers:
            for a in nlist:
                gx = max(h["x"] - (a["x"] + a["w"]), a["x"] - (h["x"] + h["w"]))
                gy = max(h["y"] - (a["y"] + a["h"]), a["y"] - (h["y"] + h["h"]))
                if gx < 10 and gy < 10:
                    raise AssertionError(f"[{self.key}] Header {h['text']!r} overlaps {a['id']} gap=({gx},{gy})")
        for i in range(len(self.headers)):
            a = self.headers[i]
            for j in range(i + 1, len(self.headers)):
                b = self.headers[j]
                gx = max(b["x"] - (a["x"] + a["w"]), a["x"] - (b["x"] + b["w"]))
                gy = max(b["y"] - (a["y"] + a["h"]), a["y"] - (b["y"] + b["h"]))
                if gx < 10 and gy < 10:
                    raise AssertionError(f"[{self.key}] Headers overlap: {a['text']!r} vs {b['text']!r}")

        edge_elements: list[dict[str, Any]] = []
        label_centers: list[tuple[float, float, str]] = []
        pair_counts: dict[tuple[str, str], int] = {}

        for e in self.edges:
            s_id, d_id = e["src"], e["dst"]
            pair_counts[(s_id, d_id)] = pair_counts.get((s_id, d_id), 0) + 1
            occ = pair_counts[(s_id, d_id)]
            arr_id = f"{self.key}_edge_{s_id}__{d_id}_{occ}"
            txt_id = f"{arr_id}_txt" if e["label"] else None

            ss, ds = e["src_side"], e["dst_side"]
            if ss is None or ds is None:
                ass, ads = self._auto_sides(s_id, d_id)
                ss = ss or ass
                ds = ds or ads
            sx, sy = self._port(s_id, ss, e["src_offset"])
            tx, ty = self._port(d_id, ds, e["dst_offset"])
            dx, dy = tx - sx, ty - sy

            if e["abs_mids"] is not None:
                pts = (
                    [[0, 0]]
                    + [[round(mx - sx, 1), round(my - sy, 1)] for (mx, my) in e["abs_mids"]]
                    + [[round(dx, 1), round(dy, 1)]]
                )
            elif e["corridor_y"] is not None:
                cy_off = e["corridor_y"] - sy
                pts = [[0, 0], [0, round(cy_off, 1)], [round(dx, 1), round(cy_off, 1)], [round(dx, 1), round(dy, 1)]]
            elif e["corridor_x"] is not None:
                cx_off = e["corridor_x"] - sx
                pts = [[0, 0], [round(cx_off, 1), 0], [round(cx_off, 1), round(dy, 1)], [round(dx, 1), round(dy, 1)]]
            elif e["elbow"] == "hv":
                pts = [[0, 0], [round(dx, 1), 0], [round(dx, 1), round(dy, 1)]]
            elif e["elbow"] == "vh":
                pts = [[0, 0], [0, round(dy, 1)], [round(dx, 1), round(dy, 1)]]
            elif e["elbow"] == "hv_mid":
                pts = [[0, 0], [round(dx * 0.5, 1), 0], [round(dx * 0.5, 1), round(dy, 1)], [round(dx, 1), round(dy, 1)]]
            elif e["elbow"] == "vh_mid":
                pts = [[0, 0], [0, round(dy * 0.5, 1)], [round(dx, 1), round(dy * 0.5, 1)], [round(dx, 1), round(dy, 1)]]
            else:
                pts = [[0, 0], [round(dx * 0.5, 1), round(dy * 0.5, 1)], [round(dx, 1), round(dy, 1)]]

            abs_pts = [(sx + p[0], sy + p[1]) for p in pts]
            for seg_i in range(len(abs_pts) - 1):
                p1, p2 = abs_pts[seg_i], abs_pts[seg_i + 1]
                for other in nlist:
                    if other["id"] in (s_id, d_id):
                        continue
                    if _seg_intersects_aabb(
                        p1,
                        p2,
                        other["x"] - 6,
                        other["y"] - 6,
                        other["x"] + other["w"] + 6,
                        other["y"] + other["h"] + 6,
                    ):
                        raise AssertionError(
                            f"[{self.key}] Edge {s_id}->{d_id} seg {seg_i} ({p1}->{p2}) crosses node {other['id']}"
                        )
                for h in self.headers:
                    if _seg_intersects_aabb(
                        p1, p2, h["x"] - 2, h["y"] - 2, h["x"] + h["w"] + 2, h["y"] + h["h"] + 2
                    ):
                        raise AssertionError(
                            f"[{self.key}] Edge {s_id}->{d_id} seg {seg_i} ({p1}->{p2}) crosses header {h['text']!r}"
                        )

            if e["label_seg"] is not None:
                si = e["label_seg"]
                lx = (abs_pts[si][0] + abs_pts[si + 1][0]) / 2
                ly = (abs_pts[si][1] + abs_pts[si + 1][1]) / 2
            elif len(abs_pts) == 4:
                lx = (abs_pts[1][0] + abs_pts[2][0]) / 2
                ly = (abs_pts[1][1] + abs_pts[2][1]) / 2
            elif len(abs_pts) > 4:
                si = len(abs_pts) // 2 - 1
                lx = (abs_pts[si][0] + abs_pts[si + 1][0]) / 2
                ly = (abs_pts[si][1] + abs_pts[si + 1][1]) / 2
            else:
                lx, ly = abs_pts[1]

            if e["label"]:
                for other in nlist:
                    if other["x"] - 4 <= lx <= other["x"] + other["w"] + 4 and other["y"] - 4 <= ly <= other["y"] + other["h"] + 4:
                        raise AssertionError(f"[{self.key}] Edge label {e['label']!r} ({s_id}->{d_id}) hits {other['id']}")
                for plx, ply, plbl in label_centers:
                    if abs(lx - plx) < 42 and abs(ly - ply) < 20:
                        raise AssertionError(f"[{self.key}] Edge labels collide: {e['label']!r} vs {plbl!r}")
                label_centers.append((lx, ly, e["label"]))

            self.nodes[s_id]["bound"].append({"id": arr_id, "type": "arrow"})
            self.nodes[d_id]["bound"].append({"id": arr_id, "type": "arrow"})

            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            aw, ah = max(1.0, max(xs) - min(xs)), max(1.0, max(ys) - min(ys))
            kind = e["kind"]
            stroke_w = 3 if kind == "spine" else (2 if kind == "loop" else 1.8)
            stroke_style = "dashed" if (e["dashed"] is True or (e["dashed"] is None and kind == "loop")) else "solid"
            stroke_color = e["color"] or ("#1e3a8a" if kind == "spine" else ("#b45309" if kind == "loop" else "#475569"))

            edge_elements.append({
                "id": arr_id,
                "type": "arrow",
                "x": round(sx, 1),
                "y": round(sy, 1),
                "width": round(aw, 1),
                "height": round(ah, 1),
                "angle": 0,
                "strokeColor": stroke_color,
                "backgroundColor": "transparent",
                "fillStyle": "solid",
                "strokeWidth": stroke_w,
                "strokeStyle": stroke_style,
                "roughness": 0,
                "opacity": 100,
                "groupIds": [],
                "frameId": None,
                "roundness": {"type": 2},
                "seed": _stable_int(arr_id + ":seed"),
                "version": 1,
                "versionNonce": _stable_int(arr_id + ":nonce"),
                "isDeleted": False,
                "boundElements": [{"id": txt_id, "type": "text"}] if txt_id else [],
                "updated": 1,
                "link": None,
                "locked": False,
                "points": pts,
                "lastCommittedPoint": None,
                "startBinding": {"elementId": s_id, "focus": round(e["src_offset"], 2), "gap": 6},
                "endBinding": {"elementId": d_id, "focus": round(e["dst_offset"], 2), "gap": 6},
                "startArrowhead": None,
                "endArrowhead": "arrow",
                "elbowed": (
                    e["elbow"] is not None
                    or e["corridor_x"] is not None
                    or e["corridor_y"] is not None
                    or e["abs_mids"] is not None
                ),
            })

            if txt_id:
                ltw, lth = est_text_box(e["label"], 12)
                edge_elements.append({
                    "id": txt_id,
                    "type": "text",
                    "x": round(lx - ltw / 2, 1),
                    "y": round(ly - lth / 2, 1),
                    "width": round(ltw, 1),
                    "height": round(lth, 1),
                    "angle": 0,
                    "strokeColor": stroke_color,
                    "backgroundColor": "transparent",
                    "fillStyle": "solid",
                    "strokeWidth": 1,
                    "strokeStyle": "solid",
                    "roughness": 0,
                    "opacity": 100,
                    "groupIds": [],
                    "frameId": None,
                    "roundness": None,
                    "seed": _stable_int(txt_id + ":seed"),
                    "version": 1,
                    "versionNonce": _stable_int(txt_id + ":nonce"),
                    "isDeleted": False,
                    "boundElements": None,
                    "updated": 1,
                    "link": None,
                    "locked": False,
                    "text": e["label"],
                    "fontSize": 12,
                    "fontFamily": 5,
                    "textAlign": "center",
                    "verticalAlign": "middle",
                    "containerId": arr_id,
                    "originalText": e["label"],
                    "autoResize": True,
                    "lineHeight": 1.25,
                })

        for n in nlist:
            if not n["bound"]:
                raise AssertionError(f"[{self.key}] Orphan node: {n['id']}")
        adj = {n["id"]: set() for n in nlist}
        for e in self.edges:
            adj[e["src"]].add(e["dst"])
            adj[e["dst"]].add(e["src"])
        seen, stack = set(), [nlist[0]["id"]]
        while stack:
            cur = stack.pop()
            if cur not in seen:
                seen.add(cur)
                stack.extend(adj[cur] - seen)
        if len(seen) != len(nlist):
            raise AssertionError(f"[{self.key}] Disconnected nodes: {sorted(set(adj) - seen)}")

        elements: list[dict[str, Any]] = []
        for h in self.headers:
            elements.append({
                "id": h["id"],
                "type": "text",
                "x": h["x"],
                "y": h["y"],
                "width": h["w"],
                "height": h["h"],
                "angle": 0,
                "strokeColor": h["color"],
                "backgroundColor": "transparent",
                "fillStyle": "solid",
                "strokeWidth": 1,
                "strokeStyle": "solid",
                "roughness": 0,
                "opacity": 100,
                "groupIds": [],
                "frameId": None,
                "roundness": None,
                "seed": _stable_int(h["id"] + ":seed"),
                "version": 1,
                "versionNonce": _stable_int(h["id"] + ":nonce"),
                "isDeleted": False,
                "boundElements": None,
                "updated": 1,
                "link": None,
                "locked": False,
                "text": h["text"],
                "fontSize": h["fs"],
                "fontFamily": 5,
                "textAlign": "left",
                "verticalAlign": "top",
                "containerId": None,
                "originalText": h["text"],
                "autoResize": True,
                "lineHeight": 1.25,
            })

        for n in nlist:
            tid = f"{n['id']}_txt"
            elements.append({
                "id": n["id"],
                "type": n["shape"],
                "x": n["x"],
                "y": n["y"],
                "width": n["w"],
                "height": n["h"],
                "angle": 0,
                "strokeColor": n["sc"],
                "backgroundColor": n["bg"],
                "fillStyle": "solid",
                "strokeWidth": 2,
                "strokeStyle": "solid",
                "roughness": 0,
                "opacity": 100,
                "groupIds": [],
                "frameId": None,
                "roundness": {"type": 3} if n["shape"] == "rectangle" else {"type": 2},
                "seed": _stable_int(n["id"] + ":seed"),
                "version": 1,
                "versionNonce": _stable_int(n["id"] + ":nonce"),
                "isDeleted": False,
                "boundElements": [{"id": tid, "type": "text"}] + n["bound"],
                "updated": 1,
                "link": None,
                "locked": False,
            })
            tw, th = est_text_box(n["text"], n["fs"])
            elements.append({
                "id": tid,
                "type": "text",
                "x": round(n["cx"] - tw / 2, 1),
                "y": round(n["cy"] - th / 2, 1),
                "width": round(tw, 1),
                "height": round(th, 1),
                "angle": 0,
                "strokeColor": n["tc"],
                "backgroundColor": "transparent",
                "fillStyle": "solid",
                "strokeWidth": 1,
                "strokeStyle": "solid",
                "roughness": 0,
                "opacity": 100,
                "groupIds": [],
                "frameId": None,
                "roundness": None,
                "seed": _stable_int(tid + ":seed"),
                "version": 1,
                "versionNonce": _stable_int(tid + ":nonce"),
                "isDeleted": False,
                "boundElements": None,
                "updated": 1,
                "link": None,
                "locked": False,
                "text": n["text"],
                "fontSize": n["fs"],
                "fontFamily": 5,
                "textAlign": "center",
                "verticalAlign": "middle",
                "containerId": n["id"],
                "originalText": n["text"],
                "autoResize": True,
                "lineHeight": 1.25,
            })

        elements.extend(edge_elements)
        return {
            "type": "excalidraw",
            "version": 2,
            "source": "https://excalidraw.com",
            "elements": elements,
            "appState": {"gridSize": 20, "viewBackgroundColor": "#ffffff"},
            "files": {},
        }
