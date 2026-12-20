"""playbook_get_workflow - the task workflow for a piece of work.

With `intent`, matches the stated work against the `triggers:` frontmatter every
workflow carries and returns the best fit. With `name`, returns that workflow.
With neither, lists them. The matcher (match_workflow) lived in the old
start_task tool; it moved here when that entry point was retired.
"""

from __future__ import annotations

import re

from mcp.types import TextContent, Tool

from standards_store import FileRow, StandardsStore
from tools.common import (
    PROJECT_PARAM_DESC,
    READ_ONLY,
    as_str,
    error,
    next_calls,
    render_ref,
    resolve_project,
    text,
    unknown_project,
)

NAME = "playbook_get_workflow"

_PREFIX = "workflows/"
_WORD = re.compile(r"[a-z0-9]+")
_TRIGGERS = re.compile(r"^triggers:\s*\[(.*?)\]\s*$", re.MULTILINE | re.DOTALL)


def _phrase(value: str) -> str:
    # Match whole words and allow "upgrade a dependency" for "upgrade dependency".
    return " ".join(w for w in _WORD.findall(value.lower()) if w not in {"a", "an", "the"})


def _triggers(row: FileRow) -> list[str]:
    """The trigger phrases a workflow declares in its frontmatter."""
    match = _TRIGGERS.search(row.frontmatter or "")
    if not match:
        return []
    return [t.strip().strip("\"'") for t in match.group(1).split(",") if t.strip()]


def _workflow_rows(rows: list[FileRow]) -> list[FileRow]:
    return [r for r in rows if r.relative_path.startswith(_PREFIX)]


def _workflow_name(relative_path: str) -> str:
    return relative_path.rsplit("/", 1)[-1].removesuffix(".md")


def choose_workflow(rows: list[FileRow], intent: str) -> tuple[FileRow | None, str]:
    """Match declared phrases. Never pick an operational workflow from a weak cue."""
    phrase = _phrase(intent)
    words = set(phrase.split())
    matches: dict[str, tuple[FileRow, str]] = {}
    workflows = {_workflow_name(r.relative_path): r for r in _workflow_rows(rows)}
    for name, row in workflows.items():
        for trigger in sorted(_triggers(row), key=len, reverse=True):
            value = _phrase(trigger)
            if value and f" {value} " in f" {phrase} ":
                matches[name] = row, trigger
                break

    if "code-review" in matches and ("review" in words or len(matches) == 1):
        return matches["code-review"]
    if (
        words & {"avoid", "never", "without", "not"} or "don t" in phrase
    ) and "not working" not in phrase:
        return None, ""
    if words & {"release", "publish", "hotfix", "incident", "outage"} and words & {
        "audit",
        "readiness",
        "assess",
        "assessment",
        "plan",
        "evaluate",
        "explain",
        "notes",
    }:
        return None, ""
    if len(matches) == 1:
        return next(iter(matches.values()))
    if matches:
        return None, ""
    # Conservative fallback for older packs without verb triggers.
    if words & {"typo", "typos", "spelling", "documentation", "docs"}:
        return None, ""
    first = phrase.removeprefix("please ").split(" ", 1)[0]
    fallback = {
        "fix": "bug-fix",
        "add": "new-feature",
        "implement": "new-feature",
        "build": "new-feature",
        "create": "new-feature",
    }
    choices = {fallback[w] for w in words if w in fallback}
    if first in fallback and len(choices) == 1 and len(words) > 1:
        return workflows.get(fallback[first]), first
    return None, ""


def match_workflow(rows: list[FileRow], intent: str) -> FileRow | None:
    return choose_workflow(rows, intent)[0]


DEFINITIONS: list[Tool] = [
    Tool(
        name=NAME,
        title="Get the workflow for a task",
        description=(
            "Returns the task workflow whose triggers match `intent` (bug-fix, "
            "new-feature, security-fix, refactor and more), or a specific workflow "
            "by `name`; omit both to list them. Each workflow gives the ordered "
            "steps for that kind of task.\n\n"
            'Example: playbook_get_workflow(project="nexre", intent="fix a crash on '
            'startup") returns the bug-fix workflow.\n\n'
            "Read the always-on rules first with playbook_get_guardrails."
        ),
        annotations=READ_ONLY,
        inputSchema={
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": PROJECT_PARAM_DESC},
                "intent": {
                    "type": "string",
                    "description": (
                        "What you are about to do, in the user's own words - e.g. 'add "
                        "pagination to the orders endpoint' or 'fix a crash on startup'. "
                        "Used to pick the workflow."
                    ),
                },
                "name": {
                    "type": "string",
                    "description": (
                        "A specific workflow to read, e.g. 'bug-fix'. Omit to match on "
                        "`intent`, or omit both to list every workflow."
                    ),
                },
            },
            "required": ["project"],
        },
    )
]


async def dispatch(
    name: str, arguments: dict, ctx, store: StandardsStore
) -> list[TextContent] | None:
    if name != NAME:
        return None

    requested = as_str(arguments.get("project"))
    intent = as_str(arguments.get("intent"))
    wanted = as_str(arguments.get("name")).lower().removesuffix(".md")
    project = await resolve_project(store, requested)
    if project is None:
        ctx.status = "error"
        ctx.error_code = "unknown_project"
        return error(await unknown_project(store, requested))
    ctx.project = project

    workflows = _workflow_rows(await store.list_files(project))
    if not workflows:
        ctx.status = "error"
        return error(f"Project '{project}' has no workflows.")

    if wanted and intent:
        ctx.status = "error"
        ctx.error_code = "conflicting_selection"
        return error("Supply either name or intent. Omit both to list workflows.")
    if wanted:
        matched = next(
            (r for r in workflows if _workflow_name(r.relative_path).lower() == wanted), None
        )
        if matched is None:
            names = ", ".join(sorted(_workflow_name(r.relative_path) for r in workflows))
            ctx.status = "error"
            return error(
                f"Project '{project}' has no workflow named '{wanted}'. Available: {names}."
            )
        ctx.doc_path = matched.relative_path
        return text(render_ref(matched).rstrip() + "\n")

    if intent:
        ctx.query = intent
        matched, trigger = choose_workflow(workflows, intent)
        if matched is None:
            names = ", ".join(sorted(_workflow_name(r.relative_path) for r in workflows))
            ctx.status = "error"
            return error(
                f"Nothing matched intent '{intent}' in '{project}'. Available workflows: "
                f"{names}. Pick the closest with playbook_get_workflow(name=...)."
            )
        ctx.doc_path = matched.relative_path
        parts = [
            f"# Workflow for '{project}'",
            f"Matched: {trigger}. Confirm scope before taking action.",
            render_ref(matched),
        ]
        return text("\n\n".join(parts).rstrip() + "\n")

    lines = [f"# Workflows in '{project}'", "", f"{len(workflows)} workflows.", ""]
    for row in sorted(workflows, key=lambda r: r.relative_path):
        triggers = ", ".join(_triggers(row))
        hint = f" - triggers: {triggers}" if triggers else ""
        lines.append(f"- **{_workflow_name(row.relative_path)}** {row.title}{hint}")
    lines.append(next_calls(project, [(workflows[0].relative_path, "Read one")]))
    return text("\n".join(lines).rstrip() + "\n")


__all__ = ["DEFINITIONS", "NAME", "dispatch", "match_workflow", "choose_workflow"]
