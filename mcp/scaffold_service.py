"""
scaffold_service.py - Create a standards project from the template packs.

The single entry point for scaffolding. The dashboard wizard calls it today; the
planned MCP tool that bootstraps a project from an existing codebase will call
the same function, so both paths apply exactly the same rules.

Nothing here knows about HTTP. Failures raise typed errors and each caller maps
them to its own transport: status codes for the dashboard, tool errors for MCP.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import PurePosixPath

from standards_scanner import _extract_description, _extract_title, _parse_frontmatter
from standards_store import StandardsStore, _frontmatter_text
from templates_store import (
    Pack,
    RenderedDoc,
    base_pack,
    compose,
    language_packs,
    load_packs,
    unresolved_placeholders,
)

logger = logging.getLogger(__name__)

# Same shape the dashboard enforces for project names in URLs.
_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ScaffoldError(Exception):
    """Base class so a caller can catch every scaffold failure at once."""


class TemplateNotFound(ScaffoldError):
    def __init__(self, pack_id: str) -> None:
        self.pack_id = pack_id
        super().__init__(f"no language pack with id '{pack_id}'")


class NoBasePack(ScaffoldError):
    def __init__(self) -> None:
        super().__init__("no base pack found; templates/base/pack.yaml is missing or malformed")


class NoLanguageSelected(ScaffoldError):
    def __init__(self) -> None:
        super().__init__("select at least one language")


class InvalidProjectName(ScaffoldError):
    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(
            f"invalid project name '{name}': use letters, digits, dot, dash or underscore"
        )


class InvalidSelection(ScaffoldError):
    def __init__(self, unknown: set[str]) -> None:
        self.unknown = unknown
        super().__init__(f"unknown rule ids: {', '.join(sorted(unknown))}")


class MissingPlaceholders(ScaffoldError):
    def __init__(self, names: set[str]) -> None:
        self.names = names
        super().__init__(f"missing values for placeholders: {', '.join(sorted(names))}")


class ScaffoldResult:
    def __init__(
        self,
        project: str,
        packs: list[Pack],
        documents: list[RenderedDoc],
        components: list[dict[str, str]] | None = None,
    ) -> None:
        self.project = project
        self.packs = packs
        self.documents = documents
        self.components = components or []

    @property
    def preview_id(self) -> str:
        """Identify the exact rendered output, including provenance and file modes."""
        manifest = [
            self.project,
            [(p.id, p.template_version, p.language_version) for p in self.packs],
            [
                (d.relative_path, d.pack, d.sha256, d.rule_ids, d.is_executable)
                for d in self.documents
            ],
        ]
        return hashlib.sha256(json.dumps(manifest).encode()).hexdigest()

    @property
    def rule_changes(self) -> dict[str, list[str]]:
        defaults = {rid for pack in self.packs for rid in pack.default_rule_ids()}
        locked = {rid for pack in self.packs for rid in pack.locked_rule_ids()}
        effective = {rid for doc in self.documents for rid in doc.rule_ids}
        return {
            "effective": sorted(effective),
            "removed": sorted(defaults - effective),
            "added": sorted(effective - defaults),
            "locked": sorted(locked),
        }

    @property
    def selection_warnings(self) -> list[str]:
        changes = self.rule_changes
        warnings = []
        effective = set(changes["effective"])
        for pack in self.packs:
            for rule in pack.all_rules:
                if rule.id not in effective:
                    continue
                for required in rule.requires:
                    if required not in effective:
                        warnings.append(
                            f"{required} is not selected, but {rule.id} "
                            "depends on it; keep both or neither."
                        )
        for pack in self.languages:
            components = [c for c in self.components if c["language"] == pack.id]
            if not components or any(c["layout"] != "existing" for c in components):
                continue
            architecture = {
                r.id
                for contribution in pack.contributions
                if contribution.contributes_to == "ARCHITECTURE.md"
                for r in contribution.rules
            }
            if effective & architecture:
                warnings.append(
                    f"{pack.title} uses existing layout but has selected architecture "
                    "rules; confirm those rules fit the component's actual boundaries."
                )
        return warnings

    @property
    def document_count(self) -> int:
        return len(self.documents)

    @property
    def languages(self) -> list[Pack]:
        return [p for p in self.packs if p.kind == "language"]


def is_valid_project_name(name: str) -> bool:
    """Shared with the dashboard so the form and the service agree on what is legal."""
    return bool(_PROJECT_NAME_RE.match(name or ""))


def list_languages() -> list[Pack]:
    """Every selectable language pack, ordered for display."""
    return language_packs()


def get_base() -> Pack:
    base = base_pack()
    if base is None:
        raise NoBasePack()
    return base


def resolve_packs(language_ids: list[str]) -> tuple[Pack, list[Pack]]:
    if not language_ids:
        raise NoLanguageSelected()
    if len(set(language_ids)) != len(language_ids):
        raise ScaffoldError("Choose each language once.")
    packs = load_packs()
    selected: list[Pack] = []
    for lang_id in language_ids:
        pack = packs.get(lang_id)
        if pack is None or pack.kind != "language":
            raise TemplateNotFound(lang_id)
        selected.append(pack)
    return get_base(), selected


def required_placeholders(languages: list[Pack]) -> list[str]:
    """Placeholder names the user must supply for this language selection."""
    names: list[str] = []
    for pack in languages:
        for name in pack.placeholders:
            if name != "project" and name not in names:
                names.append(name)
    return names


def resolve_selection(packs: list[Pack], selected_rule_ids: set[str] | None) -> set[str]:
    """Validate a rule selection and force locked rules on.

    None means "the defaults", which is what a non-interactive caller such as an
    MCP tool will normally want.
    """
    locked: set[str] = set()
    known: set[str] = set()
    defaults: set[str] = set()
    for pack in packs:
        known |= {r.id for r in pack.all_rules}
        locked |= pack.locked_rule_ids()
        defaults |= pack.default_rule_ids()

    if selected_rule_ids is None:
        return defaults

    unknown = set(selected_rule_ids) - known
    if unknown:
        raise InvalidSelection(unknown)
    # Locked rules are not negotiable, whatever the caller sent.
    return set(selected_rule_ids) | locked


def resolve_workflows(base: Pack, workflow_ids: set[str] | None) -> set[str]:
    required = {w.id for w in base.workflows if w.required}
    if workflow_ids is None:
        return {w.id for w in base.workflows}
    unknown = workflow_ids - {w.id for w in base.workflows}
    if unknown:
        raise ScaffoldError(f"Unknown workflows: {', '.join(sorted(unknown))}")
    return set(workflow_ids) | required


def _to_row(doc: RenderedDoc) -> dict:
    """Convert a rendered document into the column shape standards_files wants.

    Uses the same helpers as the JSON seeder so scaffolded rows carry titles and
    descriptions identical in shape to every other row in the store.
    """
    if doc.relative_path.endswith(".md"):
        meta, body = _parse_frontmatter(doc.content)
        title = _extract_title(meta, body, doc.relative_path.rsplit("/", 1)[-1])
        description = _extract_description(meta)
        frontmatter = _frontmatter_text(doc.content)
        kind = "markdown"
    else:
        body = doc.content
        title = doc.relative_path.rsplit("/", 1)[-1]
        description = ""
        frontmatter = ""
        kind = "script"

    return {
        "relative_path": doc.relative_path,
        "kind": kind,
        "title": title,
        "description": description,
        "frontmatter": frontmatter,
        "body": body,
        "is_executable": doc.is_executable,
        "source_hash": doc.sha256,
        "source_rule_ids": doc.rule_ids,
        "source_pack": doc.pack,
    }


def _placeholder_values(
    base: Pack, languages: list[Pack], project: str, placeholders: dict[str, str] | None
) -> dict[str, str]:
    values = {k: v for k, v in (placeholders or {}).items() if v}
    values["project"] = project
    missing = {p for p in required_placeholders(languages) if not values.get(p)}
    if missing:
        raise MissingPlaceholders(missing)
    return values


def repository_snippet(project: str) -> str:
    """Standalone instruction block for the owner to review before installing."""
    return (
        f"# Repository guidance for {project}\n\n"
        f"Use project `{project}` from the repository root and its nested directories. "
        "Read the closest local instructions for each changed path.\n"
        f'- Read `playbook_get_agents(project="{project}")` and '
        f'`playbook_get_guardrails(project="{project}")`.\n'
        f'- Match the task with `playbook_get_workflow(project="{project}", intent="...")`.\n'
        f'- Read `playbook_get_standards(project="{project}", language="...")` '
        "for the changed language and relevant patterns.\n"
        f'- Read `playbook_get_gates(project="{project}")`, confirm the component\'s '
        "actual CI commands, and report all unrun checks as unverified.\n"
    )


def preview(
    language_ids: list[str],
    project: str,
    placeholders: dict[str, str] | None = None,
    selected_rule_ids: set[str] | None = None,
    workflow_ids: set[str] | None = None,
    excluded_rule_ids: set[str] | None = None,
    components: list[dict] | None = None,
) -> list[RenderedDoc]:
    """Render without writing. Used by tests, the wizard's review step, and any
    caller wanting a dry run."""
    return prepare(
        language_ids,
        project,
        placeholders,
        selected_rule_ids,
        workflow_ids,
        excluded_rule_ids,
        components,
    ).documents


COMPONENT_FIELDS = (
    "language",
    "root",
    "manifest",
    "package",
    "toolchain",
    "layout",
    "layout_notes",
    "fast_test",
    "fast_evidence",
    "fast_reference",
    "ci_checks",
    "ci_evidence",
    "ci_reference",
)
EVIDENCE_LEVELS = ("proposed", "found in CI", "actually run")


def normalize_components(
    components: list[dict] | None, languages: list[str]
) -> list[dict[str, str]]:
    """Validate component descriptions; commands are stored as guidance, never executed."""
    if components is None:
        return []
    if not isinstance(components, list):
        raise ScaffoldError("Components must be a list.")
    result = []
    seen = set()
    for raw in components:
        if not isinstance(raw, dict) or any(key not in COMPONENT_FIELDS for key in raw):
            raise ScaffoldError("Invalid component fields.")
        if any(not isinstance(value, str) for value in raw.values()):
            raise ScaffoldError("Component fields must be strings.")
        item = {field: raw.get(field, "").strip() for field in COMPONENT_FIELDS}
        if item["language"] not in languages:
            raise ScaffoldError("A component must use a selected language.")
        item["layout"] = item["layout"] or "existing"
        if item["layout"] not in ("existing", "ports-and-adapters"):
            raise ScaffoldError("Choose existing layout or ports and adapters.")
        for field in ("root", "manifest"):
            path = PurePosixPath(item[field])
            if path.is_absolute() or ".." in path.parts or "\\" in item[field]:
                raise ScaffoldError("Component paths must be relative to the repository.")
        if item["root"]:
            item["root"] = str(PurePosixPath(item["root"]))
            key = (item["language"], item["root"])
            if key in seen:
                raise ScaffoldError("Choose each language/component root once.")
            seen.add(key)
        for name, command in (("fast", "fast_test"), ("ci", "ci_checks")):
            evidence = f"{name}_evidence"
            item[evidence] = item[evidence] or "proposed"
            if item[evidence] not in EVIDENCE_LEVELS:
                raise ScaffoldError("Unknown evidence status.")
            if item[evidence] != "proposed" and (
                not item[command] or not item[f"{name}_reference"]
            ):
                raise ScaffoldError("Found/run commands require a CI reference or recorded result.")
        result.append(item)
    return result


def component_placeholders(
    placeholders: dict[str, str], components: list[dict[str, str]], languages: list[Pack]
) -> dict[str, str]:
    inputs = dict(placeholders)
    # When a pack has several components, examples use the explicitly layered
    # component's package if present. The component table retains every package.
    for component in sorted(components, key=lambda c: c["layout"] != "ports-and-adapters"):
        pack = next(p for p in languages if p.id == component["language"])
        for name in pack.placeholders:
            if component["package"] and not inputs.get(name):
                inputs[name] = component["package"]
    for lang in ("java", "kotlin"):
        if inputs.get("package"):
            inputs.setdefault(f"{lang}_package", inputs["package"])
    return inputs


def default_component_rules(pack: Pack, components: list[dict[str, str]]) -> set[str]:
    defaults = pack.default_rule_ids()
    applicable = [c for c in components if c["language"] == pack.id]
    if applicable and all(c["layout"] == "existing" for c in applicable):
        defaults -= {
            r.id
            for contribution in pack.contributions
            if contribution.contributes_to == "ARCHITECTURE.md"
            for r in contribution.rules
        }
    return defaults


def _component_markdown(components: list[dict[str, str]]) -> str:
    def display(value: str) -> str:
        return value.replace("\n", " / ").replace("|", "\\|") if value else "Unknown / unverified"

    lines = [
        "## Confirmed checkout components",
        "",
        "Use the component whose root contains the changed path (prefer the most specific root). "
        "Component details override generic layout examples and their illustrative package names. Commands are evidence only "
        "at the recorded status; unknown or unrun required checks remain unverified.",
        "",
    ]
    for component in components:
        lines.extend(
            [
                f"### {component['language']} — {display(component['root'])}",
                "",
                "| Field | Value |",
                "| --- | --- |",
                *[
                    f"| {label} | {display(component[field])} |"
                    for label, field in (
                        ("Manifest", "manifest"),
                        ("Package / module", "package"),
                        ("Toolchain", "toolchain"),
                        ("Layout", "layout"),
                        ("Actual directory/module boundaries", "layout_notes"),
                        ("Fast test", "fast_test"),
                        ("Fast test evidence", "fast_evidence"),
                        ("Fast test reference/result", "fast_reference"),
                        ("Required CI checks", "ci_checks"),
                        ("CI evidence", "ci_evidence"),
                        ("CI reference/result", "ci_reference"),
                    )
                ],
                "",
            ]
        )
    return "\n".join(lines)


def prepare(
    languages: list[str],
    project: str,
    placeholders: dict[str, str] | None = None,
    selected_rule_ids: set[str] | None = None,
    workflow_ids: set[str] | None = None,
    excluded_rule_ids: set[str] | None = None,
    components: list[dict] | None = None,
) -> ScaffoldResult:
    """Validate and render once so the saved bytes match the reviewed manifest."""
    if not is_valid_project_name(project):
        raise InvalidProjectName(project)

    base, language_list = resolve_packs(languages)
    component_list = normalize_components(components, languages)
    inputs = component_placeholders(placeholders or {}, component_list, language_list)
    values = _placeholder_values(base, language_list, project, inputs)
    packs = [base, *language_list]
    if excluded_rule_ids is not None and selected_rule_ids is not None:
        raise ScaffoldError(
            "Use either rule_ids (allowlist) or exclude_rule_ids (defaults minus exclusions)."
        )
    if selected_rule_ids is None:
        defaults = {rid for pack in packs for rid in default_component_rules(pack, component_list)}
        known = {rule.id for pack in packs for rule in pack.all_rules}
        if unknown := (excluded_rule_ids or set()) - known:
            raise InvalidSelection(unknown)
        selected_rule_ids = defaults - (excluded_rule_ids or set())
    selection = resolve_selection(packs, selected_rule_ids)
    workflows = resolve_workflows(base, workflow_ids)
    documents = compose(base, language_list, selection, workflows, values)
    if component_list:
        documents = [
            RenderedDoc(
                d.relative_path,
                d.content.rstrip() + "\n\n" + _component_markdown(component_list) + "\n",
                d.is_executable,
                d.rule_ids,
                d.pack,
            )
            if d.relative_path == "ARCHITECTURE.md"
            else d
            for d in documents
        ]

    # Catch a pack that references a placeholder it never declared, rather than
    # writing "{{package}}" into someone's standards.
    leftover: set[str] = set()
    for doc in documents:
        leftover |= unresolved_placeholders(doc.content)
    if leftover:
        raise MissingPlaceholders(leftover)

    return ScaffoldResult(project, [base, *language_list], documents, component_list)


async def save(store: StandardsStore, result: ScaffoldResult, actor: str | None = None) -> None:
    primary = result.languages[0]

    await store.create_project_from_template(
        project=result.project,
        template_id=primary.id,
        template_version=primary.template_version,
        language=primary.language,
        language_version=primary.language_version,
        packs=[{"id": p.id, "kind": p.kind, "version": p.template_version} for p in result.packs],
        documents=[_to_row(doc) for doc in result.documents],
        updated_by=actor,
    )


async def scaffold_project(
    store: StandardsStore,
    *,
    languages: list[str],
    project: str,
    placeholders: dict[str, str] | None = None,
    selected_rule_ids: set[str] | None = None,
    workflow_ids: set[str] | None = None,
    actor: str | None = None,
    excluded_rule_ids: set[str] | None = None,
    components: list[dict] | None = None,
) -> ScaffoldResult:
    result = prepare(
        languages,
        project,
        placeholders,
        selected_rule_ids,
        workflow_ids,
        excluded_rule_ids,
        components,
    )
    await save(store, result, actor)
    return result


__all__ = [
    "InvalidProjectName",
    "InvalidSelection",
    "MissingPlaceholders",
    "NoBasePack",
    "NoLanguageSelected",
    "ScaffoldError",
    "ScaffoldResult",
    "TemplateNotFound",
    "get_base",
    "is_valid_project_name",
    "list_languages",
    "prepare",
    "save",
    "preview",
    "required_placeholders",
    "resolve_packs",
    "resolve_selection",
    "resolve_workflows",
    "scaffold_project",
]
