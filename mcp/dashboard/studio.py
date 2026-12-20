"""Read-only views of a playbook. The planner uses the same matcher as MCP."""

from __future__ import annotations

import re

from standards_scanner import scan_rows
from standards_store import FileRow
from tools.workflow import choose_workflow

SAMPLE = "sample-api"
GROUPS = {
    "context": "Project context",
    "rules": "Guardrails",
    "languages": "Languages",
    "workflows": "Workflows",
    "patterns": "Patterns",
    "gates": "Quality gates",
}


def example_rows() -> list[FileRow]:
    """Render the installed starter pack without creating a project or database."""
    from scaffold_service import _to_row, preview

    rows = []
    for doc in preview(["python"], SAMPLE, {"python_package": "sample"}):
        fields = _to_row(doc)
        rows.append(
            FileRow(
                project=SAMPLE,
                version=0,
                updated_at=0,
                updated_by=None,
                **{key: value for key, value in fields.items() if not key.startswith("source_")},
            )
        )
    return rows


def group_for(path: str) -> str:
    if path in {"guardrails.md", "git.md"}:
        return "rules"
    folder, _, _ = path.partition("/")
    return folder if folder in GROUPS else "context"


def catalog(project: str, rows: list[FileRow]) -> dict:
    status = scan_rows(rows, project)
    groups = {key: {"label": label, "paths": [], "issues": 0} for key, label in GROUPS.items()}
    docs = {}
    for row, result in zip(rows, status.files, strict=True):
        path = row.relative_path
        group = groups[group_for(path)]
        group["paths"].append(path)
        group["issues"] += int(bool(result.failed))
        docs[path] = {
            "title": result.title,
            "description": result.summary,
            "body": row.body,
            "kind": row.kind,
            "errors": [rule.message for rule in result.failed],
            "version": row.version,
        }
    for path in status.missing_required:
        groups[group_for(path)]["issues"] += 1
    return {
        "groups": groups,
        "docs": docs,
        "missing": status.missing_required,
        "issues": sum(group["issues"] for group in groups.values()),
    }


def plan(rows: list[FileRow], task: str, selected: str = "") -> dict | None:
    by_path = {row.relative_path: row for row in rows}
    if selected:
        if not selected.startswith("workflows/") or selected not in by_path:
            return None
        workflow, trigger = by_path[selected], ""
    else:
        workflow, trigger = choose_workflow(rows, task)
    if not workflow:
        return {"workflow": None}

    # Only include real project documents. A mention in the workflow is
    # stronger evidence than a guess based on the language of the project.
    sources = {}
    for path, reason in (
        ("guardrails.md", "Project rules"),
        (workflow.relative_path, "Selected workflow"),
        ("gates/definition-of-done.md", "Completion checks"),
    ):
        if path in by_path:
            sources[path] = reason
    for ref in re.findall(r"`(?:\./)?([\w./-]+)`", workflow.body):
        if ref in by_path:
            sources.setdefault(ref, "Referenced by this workflow")
    # Only recommend languages explicitly named in the task. In multilingual
    # projects that avoids pulling in every pack for a generic request.
    phrase = " " + " ".join(re.findall(r"[a-z0-9]+", task.lower())) + " "
    for path in sorted(by_path):
        parts = path.split("/")
        if len(parts) != 3:
            continue
        kind, language, filename = parts
        if kind == "languages" and f" {language.lower()} " in phrase:
            if filename == "standards.md" or (
                filename == "testing.md" and re.search(r" tests?(?:ing)? ", phrase)
            ):
                sources.setdefault(path, f"Task mentions {language}")
        elif kind == "patterns":
            pattern = " ".join(re.findall(r"[a-z0-9]+", filename.removesuffix(".md").lower()))
            if pattern and f" {pattern} " in phrase:
                sources.setdefault(path, f"Task mentions {pattern}")
    return {
        "workflow": workflow.relative_path,
        "version": workflow.version,
        "trigger": trigger,
        "sources": sources,
    }
