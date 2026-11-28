#!/usr/bin/env python3
"""Extract pure git code + AST delta for a blind diagram synchronizer (strips commit messages)."""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def _git_show_optional(repo: Path, ref: str, relpath: str) -> str | None:
    proc = _git(repo, "show", f"{ref}:{relpath}", check=False)
    return proc.stdout if proc.returncode == 0 else None


def _read_target_source(repo: Path, target: str, relpath: str) -> str | None:
    if target == "WORKTREE":
        p = repo / relpath
        return p.read_text(encoding="utf-8") if p.is_file() else None
    if target == "STAGED":
        proc = _git(repo, "show", f":{relpath}", check=False)
        return proc.stdout if proc.returncode == 0 else None
    return _git_show_optional(repo, target, relpath)


def _strip_docstrings(node: ast.AST) -> ast.AST:
    """Return copy/mutated AST with leading expression docstrings removed for structural comparison."""
    for child in ast.walk(node):
        body = getattr(child, "body", None)
        if isinstance(body, list) and body:
            first = body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                child.body = body[1:]  # type: ignore[attr-defined]
    return node


def _extract_calls(func_node: ast.AST) -> list[str]:
    calls: set[str] = set()
    for sub in ast.walk(func_node):
        if isinstance(sub, ast.Call):
            if isinstance(sub.func, ast.Name):
                calls.add(sub.func.id)
            elif isinstance(sub.func, ast.Attribute):
                calls.add(sub.func.attr)
    return sorted(calls)


def _func_signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    pos = [a.arg for a in fn.args.posonlyargs]
    args = [a.arg for a in fn.args.args]
    kw = [a.arg for a in fn.args.kwonlyargs]
    parts = [*pos, *args]
    if kw:
        parts.extend(f"*{k}" for k in kw)
    if fn.args.vararg:
        parts.append(f"*{fn.args.vararg.arg}")
    if fn.args.kwarg:
        parts.append(f"**{fn.args.kwarg.arg}")
    return f"({', '.join(parts)})"


def _analyze_python_ast(source: str | None) -> dict[str, Any]:
    if not source:
        return {"functions": {}, "classes": {}}
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return {"syntax_error": str(exc), "functions": {}, "classes": {}}

    functions: dict[str, dict[str, Any]] = {}
    classes: dict[str, dict[str, Any]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            calls = _extract_calls(node)
            sig = _func_signature(node)
            clean_dump = ast.dump(_strip_docstrings(ast.parse(ast.unparse(node))), include_attributes=False)
            functions[node.name] = {"signature": sig, "dump": clean_dump, "calls": calls}
        elif isinstance(node, ast.ClassDef):
            methods = []
            dc_fields = []
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.append(sub.name)
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                    dc_fields.append(sub.target.id)
            clean_dump = ast.dump(_strip_docstrings(ast.parse(ast.unparse(node))), include_attributes=False)
            classes[node.name] = {"methods": methods, "fields": dc_fields, "dump": clean_dump}
    return {"functions": functions, "classes": classes}


def _compute_ast_delta(before_src: str | None, after_src: str | None) -> dict[str, Any]:
    b = _analyze_python_ast(before_src)
    a = _analyze_python_ast(after_src)

    bf, af = b["functions"], a["functions"]
    bc, ac = b["classes"], a["classes"]

    added_funcs = sorted(set(af) - set(bf))
    removed_funcs = sorted(set(bf) - set(af))
    modified_funcs: list[dict[str, Any]] = []
    for name in sorted(set(af) & set(bf)):
        if af[name]["dump"] != bf[name]["dump"]:
            added_calls = sorted(set(af[name]["calls"]) - set(bf[name]["calls"]))
            removed_calls = sorted(set(bf[name]["calls"]) - set(af[name]["calls"]))
            modified_funcs.append({
                "name": name,
                "signature_before": bf[name]["signature"],
                "signature_after": af[name]["signature"],
                "added_calls": added_calls,
                "removed_calls": removed_calls,
            })

    added_classes = sorted(set(ac) - set(bc))
    removed_classes = sorted(set(bc) - set(ac))
    modified_classes: list[dict[str, Any]] = []
    for name in sorted(set(ac) & set(bc)):
        if ac[name]["dump"] != bc[name]["dump"]:
            modified_classes.append({
                "name": name,
                "added_fields": sorted(set(ac[name]["fields"]) - set(bc[name]["fields"])),
                "removed_fields": sorted(set(bc[name]["fields"]) - set(ac[name]["fields"])),
                "added_methods": sorted(set(ac[name]["methods"]) - set(bc[name]["methods"])),
                "removed_methods": sorted(set(bc[name]["methods"]) - set(ac[name]["methods"])),
            })

    return {
        "added_functions": added_funcs,
        "removed_functions": removed_funcs,
        "modified_functions": modified_funcs,
        "added_classes": added_classes,
        "removed_classes": removed_classes,
        "modified_classes": modified_classes,
    }


def _scan_diagram_impacts(
    base_diagram_docs: dict[str, dict[str, Any]],
    changed_files: list[str],
    all_changed_symbols: set[str],
) -> dict[str, Any]:
    file_basenames = {Path(f).name for f in changed_files}
    impacted: dict[str, dict[str, Any]] = {}
    for fname, doc in sorted(base_diagram_docs.items()):
        els = {e["id"]: e for e in doc.get("elements", []) if not e.get("isDeleted")}
        matched_nodes: list[dict[str, Any]] = []
        for el in els.values():
            if el.get("type") not in ("rectangle", "ellipse", "diamond"):
                continue
            btxt = [b["id"] for b in (el.get("boundElements") or []) if b.get("type") == "text"]
            txt = els[btxt[0]]["text"] if btxt and btxt[0] in els else ""
            hits: list[str] = []
            for tok in sorted(file_basenames | all_changed_symbols):
                if tok and re.search(rf"\b{re.escape(tok)}\b", txt):
                    hits.append(tok)
            if hits:
                matched_nodes.append({"id": el["id"], "shape": el["type"], "text": txt, "matched_tokens": hits})
        if matched_nodes:
            impacted[fname] = {"matched_nodes": matched_nodes}
    return impacted


def extract_delta(
    repo: Path,
    base_ref: str,
    target_ref: str,
    diagrams_subdir: str,
    export_base_dir: Path | None,
) -> dict[str, Any]:
    if target_ref == "WORKTREE":
        diff_args = ["diff", "--name-status", base_ref, "--", "*.py"]
        patch_args = ["diff", "--unified=3", base_ref, "--", "*.py"]
    elif target_ref == "STAGED":
        diff_args = ["diff", "--cached", "--name-status", base_ref, "--", "*.py"]
        patch_args = ["diff", "--cached", "--unified=3", base_ref, "--", "*.py"]
    else:
        diff_args = ["diff", "--name-status", base_ref, target_ref, "--", "*.py"]
        patch_args = ["diff", "--unified=3", base_ref, target_ref, "--", "*.py"]

    name_proc = _git(repo, *diff_args, check=True)
    patch_proc = _git(repo, *patch_args, check=True)

    changed_records: list[dict[str, Any]] = []
    changed_files: list[str] = []
    all_symbols: set[str] = set()

    for line in name_proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        relpath = parts[-1]
        if any(seg.startswith(".agents") or seg.startswith("diagrams") for seg in Path(relpath).parts):
            continue
        before_rel = parts[1] if status.startswith("R") and len(parts) >= 3 else relpath
        before_src = _git_show_optional(repo, base_ref, before_rel)
        after_src = _read_target_source(repo, target_ref, relpath)
        ast_delta = _compute_ast_delta(before_src, after_src)

        changed_files.append(relpath)
        for fn in ast_delta["added_functions"] + ast_delta["removed_functions"]:
            all_symbols.add(fn)
        for mf in ast_delta["modified_functions"]:
            all_symbols.add(mf["name"])
            all_symbols.update(mf["added_calls"])
            all_symbols.update(mf["removed_calls"])
        for cn in ast_delta["added_classes"] + ast_delta["removed_classes"]:
            all_symbols.add(cn)
        for mc in ast_delta["modified_classes"]:
            all_symbols.add(mc["name"])
            all_symbols.update(mc["added_fields"])
            all_symbols.update(mc["removed_fields"])

        changed_records.append({
            "path": relpath,
            "git_status": status,
            "ast_delta": ast_delta,
        })

    # Export / load baseline diagrams cleanly
    base_diagram_docs: dict[str, dict[str, Any]] = {}
    ls_proc = _git(repo, "ls-tree", "--name-only", base_ref, f"{diagrams_subdir}/", check=False)
    exported_from_git = False
    if ls_proc.returncode == 0:
        for entry in sorted(ls_proc.stdout.splitlines()):
            if entry.endswith(".excalidraw"):
                raw = _git_show_optional(repo, base_ref, entry)
                if raw:
                    exported_from_git = True
                    fname = Path(entry).name
                    base_diagram_docs[fname] = json.loads(raw)
                    if export_base_dir is not None:
                        export_base_dir.mkdir(parents=True, exist_ok=True)
                        (export_base_dir / fname).write_text(raw, encoding="utf-8")

    # Fallback: if base commit did not track diagrams/, read existing diagrams_subdir from repo
    if not exported_from_git:
        diag_path = repo / diagrams_subdir
        if diag_path.is_dir():
            for fn in sorted(diag_path.glob("*.excalidraw")):
                raw = fn.read_text(encoding="utf-8")
                base_diagram_docs[fn.name] = json.loads(raw)
                if export_base_dir is not None:
                    export_base_dir.mkdir(parents=True, exist_ok=True)
                    (export_base_dir / fn.name).write_text(raw, encoding="utf-8")

    impacted = _scan_diagram_impacts(base_diagram_docs, changed_files, all_symbols)
    return {
        "firewall_note": "Pure code & AST delta only. Commit messages, prompts, and PR notes are intentionally excluded.",
        "base_ref": base_ref,
        "target_ref": target_ref,
        "base_diagrams_source": f"git:{base_ref}:{diagrams_subdir}" if exported_from_git else f"workspace:{diagrams_subdir}",
        "changed_files": changed_files,
        "changed_symbols": sorted(all_symbols),
        "file_deltas": changed_records,
        "impacted_diagrams": impacted,
        "unified_code_diff": patch_proc.stdout,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", type=Path)
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--target", default="WORKTREE")
    parser.add_argument("--diagrams-dir", default="diagrams")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--export-base-diagrams", type=Path, default=None)
    args = parser.parse_args()

    bundle = extract_delta(
        repo=args.repo.resolve(),
        base_ref=args.base,
        target_ref=args.target,
        diagrams_subdir=args.diagrams_dir.strip("/"),
        export_base_dir=args.export_base_diagrams,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Wrote delta bundle to {args.out}: "
        f"{len(bundle['changed_files'])} changed py file(s), "
        f"{len(bundle['changed_symbols'])} symbol(s), "
        f"{len(bundle['impacted_diagrams'])} impacted diagram(s)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
