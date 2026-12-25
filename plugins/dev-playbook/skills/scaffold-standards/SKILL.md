---
name: scaffold-standards
description: Create a dev-playbook standards project for a repo that has none - detect its languages, pick the template packs, fill the placeholders from the actual source, preview, and write. Use when a playbook read tool reports an unknown project, or when the user asks to set up, bootstrap or scaffold coding standards.
---

# Scaffolding standards for this repo

Creates a standards project from the base pack plus one language pack per
language in the repo: guardrails, definition of done, architecture and git
rules, task workflows, and per-language standards, anti-patterns and testing
docs.

This tool **writes**, and it is additive but not idempotent - it creates a
project and refuses to merge into an existing one. So: preview, show the user,
get their agreement, then write. Never write on the first call.

## 1. Name the project

The project name is the **basename of the target repository root** - the same name
every later tool call will pass. Do not ask the user to invent one and do not
shorten it.

## 2. Detect the languages from the tree

Look at the actual repo, do not ask first. Build markers are the reliable
signal:

| Language | Look for |
|---|---|
| `java` | `pom.xml`, `build.gradle`, `src/main/java/` |
| `kotlin` | `build.gradle.kts`, `src/main/kotlin/`, `*.kt` |
| `python` | `pyproject.toml`, `setup.py`, `requirements.txt` |
| `typescript` | `tsconfig.json`, `package.json` with TS deps |
| `go` | `go.mod` |
| `rust` | `Cargo.toml` |
| `django` | `manage.py`, or `django` in the Python dependencies |

A repo can have several; pass them all. Ignore languages that appear only in
build scripts or CI config - a `.py` hook in a Java repo does not make it a
Python project.

`django` is an add-on for `python`: pass both. Describe the Python component with
`layout="existing"`, so its ports-and-adapters rules are left out, and do not add a
separate `django` component.

## 3. Read the catalog

Call `mcp__plugin_dev-playbook_dev-playbook__playbook_list_templates()` to see
which packs exist and what each one requires. Pass a `language` to get the
detail for one pack (use `language="base"` for shared rules or `rule_id="pack:rule"` for help and examples). Only scaffold with languages the catalog actually offers.

## 4. Fill the placeholders from the source, not from the user

Each pack declares required placeholders. **Read the real value out of the
repo** - that is the whole point; a standards doc that says
`com.example.myapp` teaches nothing.

| Placeholder | Pack | Where the value actually is |
|---|---|---|
| `project` | base | the workspace directory basename |
| `java_package` | java | the actual Java root package or build group |
| `kotlin_package` | kotlin | the actual Kotlin root package or build group |
| `python_package` | python | `[project] name` when it matches the importable package, otherwise the actual import directory |
| `module` | go | the `module` line in `go.mod` |
| `crate` | rust | `[package] name` in `Cargo.toml` |

If a value genuinely is not in the repo, ask the user for that one value. Do
not guess and do not leave the placeholder in.

For each component, record the language, repository-relative root and manifest,
package, toolchain, existing layout and directory boundaries, fast test and
required CI commands. Use `layout="existing"` unless ports and adapters are
already used or explicitly chosen. Record `fast_evidence` and `ci_evidence` as
`proposed`, `found in CI` (with the actual reference), or `actually run` (with the
recorded result). Leave unknown values blank; they remain unverified.

## 5. Preview, then ask

```
playbook_scaffold_standards(project="<dir basename>", languages=[...],
                            placeholders={...},
                            options={"components":[...], "preview_documents":true},
                            dry_run=true)
```

Check the proposed commands against local CI and flag mismatches. Show the user the manifest it returns - the documents that would be created and
the values filled in. Ask whether to write it. If they want fewer rules or
workflows, `options.exclude_rule_ids` removes specific defaults, while `rule_ids` is
an explicit allowlist and `workflow_ids` narrows workflow selection. Review the
effective changes and warnings, the rendered guidance, the sample gate scripts
and the separately reviewable repository snippet before approving.

## 6. Write it

After explicit approval keep the same inputs, set `dry_run=false` and pass the
returned `preview_id`. If the ID is stale, preview again and ask again. If the
connection drops, check the project before retrying. The write creates database
records only. Do not assume files exist locally. Then confirm it
took:

```
playbook_get_workflow(project="<dir basename>", intent="<whatever is next>")
```

The SessionStart hook picks the new project up from the next session onwards,
so the guardrails arrive in context without anyone asking for them.

## If it refuses

- **Project already exists** - the store never merges. Either the standards are
  already there (read them with `playbook_find_standards`), or the user wants a
  different project name.
- **Scaffolding is disabled** - `[enable] scaffold = false` on a shared server.
  The read tools still work; an admin has to enable it or author from the
  dashboard.
- **Requires an admin token** - a shared server with auth on. The user needs an
  admin token, or an admin scaffolds from the dashboard.
