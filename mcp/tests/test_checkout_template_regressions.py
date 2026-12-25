"""Regressions from the checkout-aware template audit."""

from __future__ import annotations

import itertools
import os
import subprocess
from pathlib import Path

import pytest

import scaffold_service as service
from standards_store import ProjectExists, StandardsStore
from templates_store import base_pack, compose, language_packs

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "mcp/templates/languages"
PLUGIN_SCRIPTS = ROOT / "plugins/dev-playbook/scripts"
PLACEHOLDERS = {
    "project": "sample",
    "package": "org.example",
    "python_package": "sample",
    "module": "example.org/sample",
    "crate": "sample",
}


def test_bounded_guidance_across_every_language_combination(monkeypatch):
    monkeypatch.syspath_prepend(str(PLUGIN_SCRIPTS))
    import edit_gate
    import playbook_db
    import session_context

    monkeypatch.setattr(playbook_db, "repo_for_session", lambda _: Path("/sample"))
    monkeypatch.setattr(playbook_db, "repo_for_edit", lambda *_: Path("/sample"))
    monkeypatch.setattr(edit_gate, "_claim_session", lambda *_: True)
    packs = language_packs()
    base = base_pack()
    count = 0
    for n in range(1, len(packs) + 1):
        for languages in itertools.combinations(packs, n):
            docs = {
                d.relative_path: d.content
                for d in compose(base, list(languages), placeholders=PLACEHOLDERS)
            }
            answer = {
                "exists": True,
                "project": "sample",
                "guardrails": docs["guardrails.md"],
                "definition_of_done": docs["gates/definition-of-done.md"],
            }
            monkeypatch.setattr(playbook_db, "server_lookup", lambda _, answer=answer: answer)
            guardrails = session_context.build_context({"cwd": "/sample/nested"})
            gates = edit_gate.decide(
                {
                    "cwd": "/sample/nested",
                    "session_id": "test",
                    "tool_input": {"file_path": "/sample/nested/main.py"},
                }
            )["hookSpecificOutput"]["additionalContext"]
            assert len(guardrails) <= session_context.MAX_CHARS
            assert len(gates) <= edit_gate.MAX_CHARS
            assert "playbook_get_agents" in guardrails and "playbook_get_workflow" in guardrails
            assert 'language="python"' in gates
            assert "base:no-hardcoded-secrets" in guardrails
            assert "base:no-pii-in-logs" in guardrails
            assert "base:dod-gate-passes" in gates
            for excerpt, path in (
                (guardrails, "guardrails.md"),
                (gates, "gates/definition-of-done.md"),
            ):
                for line in excerpt.splitlines():
                    if line.startswith("- **"):
                        assert line in docs[path].splitlines()
            count += 1
    assert count == 127


def test_component_layout_package_and_evidence_are_rendered():
    result = service.prepare(
        ["java", "kotlin"],
        "sample",
        components=[
            {
                "language": "java",
                "root": "services/api",
                "manifest": "services/api/pom.xml",
                "package": "org.api",
                "layout": "existing",
                "fast_test": "mvn test",
                "fast_evidence": "found in CI",
                "fast_reference": ".github/workflows/ci.yml",
            },
            {
                "language": "kotlin",
                "root": "services/worker",
                "package": "org.worker",
                "layout": "ports-and-adapters",
                "ci_checks": "./gradlew check",
                "ci_evidence": "actually run",
                "ci_reference": "exit 0",
            },
        ],
    )
    docs = {d.relative_path: d for d in result.documents}
    architecture = docs["ARCHITECTURE.md"]
    assert "org.api" in architecture.content and "org.worker" in architecture.content
    assert "services/api/pom.xml" in architecture.content
    assert "found in CI" in architecture.content and "actually run" in architecture.content
    assert "Unknown / unverified" in architecture.content
    assert not any(rid.startswith("java:") for rid in architecture.rule_ids)
    assert any(rid.startswith("kotlin:") for rid in architecture.rule_ids)
    with pytest.raises(service.ScaffoldError, match="reference"):
        service.prepare(
            ["python"],
            "sample",
            {"python_package": "sample"},
            components=[
                {"language": "python", "fast_test": "pytest", "fast_evidence": "actually run"}
            ],
        )


@pytest.mark.asyncio
async def test_normalized_collision_is_checked_inside_store_transaction(tmp_path):
    import asyncio

    store = StandardsStore(tmp_path / "data.db")
    await store.init()
    first = service.prepare(["typescript"], "my-trip")
    second = service.prepare(["typescript"], "My_Trip")
    outcomes = await asyncio.gather(
        service.save(store, first), service.save(store, second), return_exceptions=True
    )
    assert sum(isinstance(outcome, ProjectExists) for outcome in outcomes) == 1
    assert len(await store.list_projects()) == 1


def stub(path: Path, text: str = "exit 0") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + text + "\n")
    path.chmod(0o755)


def run_gate(tmp_path: Path, language: str, *args: str) -> subprocess.CompletedProcess:
    script = SCRIPTS / language / "docs/gates/scripts" / f"verify-{language}.sh"
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"}
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("format_result", ["exit 2", "echo bad.go"])
def test_go_gate_rejects_formatter_failure_or_unformatted_output(tmp_path, format_result):
    (tmp_path / "go.mod").touch()
    for tool in ("go", "staticcheck", "govulncheck"):
        stub(tmp_path / "bin" / tool)
    stub(tmp_path / "bin/gofmt", format_result)
    result = run_gate(tmp_path, "go")
    assert result.returncode != 0 and "all listed gates passed" not in result.stdout


def test_python_gate_uses_lock_and_strict_type_check(tmp_path):
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "uv.lock").touch()
    (tmp_path / "api").mkdir()
    stub(tmp_path / "bin/uv", 'printf "%s\\n" "$*" >> commands; [[ "$*" != *mypy* ]]')
    result = run_gate(tmp_path, "python", "api")
    assert result.returncode != 0
    assert "run --locked mypy --strict api" in (tmp_path / "commands").read_text()
    assert "pytest" not in (tmp_path / "commands").read_text()


def test_django_with_an_existing_python_component_drops_the_layered_rules():
    result = service.prepare(
        ["python", "django"],
        "sample",
        {"python_package": "sample"},
        components=[{"language": "python", "root": ".", "layout": "existing"}],
    )
    architecture = next(d for d in result.documents if d.relative_path == "ARCHITECTURE.md")
    assert not any(rid.startswith("python:") for rid in architecture.rule_ids)
    assert "django:writes-in-services" in architecture.rule_ids
    assert not any("Python uses existing layout" in w for w in result.selection_warnings)


def django_project(tmp_path: Path, uv: str) -> None:
    (tmp_path / "manage.py").touch()
    (tmp_path / "uv.lock").touch()
    stub(
        tmp_path / "bin/uv",
        f'printf "%s|%s\\n" "${{DJANGO_SETTINGS_MODULE:-}}" "$*" >> commands; {uv}',
    )


def test_django_gate_checks_production_settings_before_tests(tmp_path, monkeypatch):
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)
    monkeypatch.setenv("DJANGO_PRODUCTION_SETTINGS", "config.prod")
    django_project(tmp_path, '[[ "$*" != *deploy* ]]')
    assert run_gate(tmp_path, "django").returncode != 0
    commands = (tmp_path / "commands").read_text()
    assert "config.prod|run --locked python manage.py check --deploy" in commands
    assert "|run --locked python manage.py makemigrations --check" in commands
    assert "pytest" not in commands


def test_django_gate_needs_the_production_settings_name(tmp_path, monkeypatch):
    monkeypatch.delenv("DJANGO_PRODUCTION_SETTINGS", raising=False)
    django_project(tmp_path, "true")
    result = run_gate(tmp_path, "django")
    assert result.returncode != 0 and "Pending" in result.stderr
    assert not (tmp_path / "commands").exists()


def test_typescript_gate_checks_types_before_bundling(tmp_path):
    (tmp_path / "package.json").touch()
    (tmp_path / "tsconfig.json").touch()
    stub(tmp_path / "node_modules/.bin/tsc", "exit 2")
    stub(tmp_path / "bin/npm", "touch bundled")
    assert run_gate(tmp_path, "typescript").returncode != 0
    assert not (tmp_path / "bundled").exists()


@pytest.mark.parametrize("output", ["> Task :app:detekt SKIPPED", "> Task :app:test"])
def test_kotlin_gate_requires_executed_detekt(tmp_path, output):
    stub(tmp_path / "gradlew", f"echo '{output}'")
    result = run_gate(tmp_path, "kotlin", ":app:build", ":app:detekt")
    assert result.returncode == 2 and "Pending" in result.stderr


def test_java_mixed_checkout_requires_explicit_build_tool(tmp_path):
    stub(tmp_path / "gradlew", "touch invoked")
    stub(tmp_path / "bin/mvn", "touch invoked")
    (tmp_path / "pom.xml").touch()
    assert run_gate(tmp_path, "java").returncode == 2
    assert not (tmp_path / "invoked").exists()
    assert run_gate(tmp_path, "java", "gradle", ":api:build", ":api:test").returncode == 0


def test_rust_passes_feature_configuration_without_forcing_all_features(tmp_path):
    (tmp_path / "Cargo.toml").touch()
    stub(tmp_path / "bin/cargo", 'echo "$*" >> commands')
    result = run_gate(tmp_path, "rust", "--no-default-features", "--features", "client")
    assert result.returncode == 0
    calls = (tmp_path / "commands").read_text()
    assert "--all-features" not in calls
    assert "test --no-default-features --features client" in calls
    assert "-D clippy::unwrap_used" in calls


def test_go_race_failure_is_reported_as_pending(tmp_path):
    (tmp_path / "go.mod").touch()
    for name in ("gofmt", "staticcheck", "govulncheck"):
        stub(tmp_path / "bin" / name)
    stub(tmp_path / "bin/go", '[[ "$1" != test ]]')
    result = run_gate(tmp_path, "go")
    assert result.returncode != 0
    assert "race verification remains pending" in result.stderr


def test_java_gradle_without_spotless_resolves_checkstyle(tmp_path):
    stub(
        tmp_path / "gradlew",
        'if [[ "$1" == tasks ]]; then echo "checkstyleMain - checks Java"; else echo "$*" > tasks-run; fi',
    )
    result = run_gate(tmp_path, "java")
    assert result.returncode == 0
    tasks = (tmp_path / "tasks-run").read_text()
    assert "checkstyleMain" in tasks and "spotlessCheck" not in tasks
