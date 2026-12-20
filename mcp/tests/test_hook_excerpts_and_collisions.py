"""Hook excerpts stay within budget and keep shared safety rules; name collisions are atomic."""

from __future__ import annotations

import asyncio
import itertools
from pathlib import Path

import pytest

import scaffold_service as service
from standards_store import ProjectExists, StandardsStore
from templates_store import base_pack, compose, language_packs

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_SCRIPTS = ROOT / "plugins/dev-playbook/scripts"
PLACEHOLDERS = {
    "project": "sample",
    "package": "org.example",
    "python_package": "sample",
    "module": "example.org/sample",
    "crate": "sample",
}


def test_bounded_guidance_across_every_language_combination(monkeypatch) -> None:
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
            assert "No hardcoded secrets" in guardrails
            assert "No sensitive data in logs" in guardrails
            # Only whole rule bullets are shown: never a line cut mid-sentence.
            for excerpt, path in (
                (guardrails, "guardrails.md"),
                (gates, "gates/definition-of-done.md"),
            ):
                for line in excerpt.splitlines():
                    if line.startswith("- **"):
                        assert line in docs[path].splitlines()
            count += 1
    assert count == 2 ** len(packs) - 1


@pytest.mark.asyncio
async def test_normalized_collision_is_checked_inside_store_transaction(tmp_path) -> None:
    store = StandardsStore(tmp_path / "data.db")
    await store.init()
    first = service.prepare(["typescript"], "my-trip")
    second = service.prepare(["typescript"], "My_Trip")
    outcomes = await asyncio.gather(
        service.save(store, first), service.save(store, second), return_exceptions=True
    )
    assert sum(isinstance(outcome, ProjectExists) for outcome in outcomes) == 1
    assert len(await store.list_projects()) == 1
