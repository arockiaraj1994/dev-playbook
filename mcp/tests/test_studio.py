"""Studio maps, workflow recommendations and project-scoped sources."""

from dashboard.studio import SAMPLE, catalog, example_rows, plan


def test_source_groups_and_missing_documents():
    rows = [row for row in example_rows() if row.relative_path != "guardrails.md"]
    view = catalog(SAMPLE, rows)
    assert view["issues"] == 1
    assert view["groups"]["rules"]["issues"] == 1
    assert view["missing"] == ["guardrails.md"]
    assert sum(len(g["paths"]) for g in view["groups"].values()) == len(rows)
    result = plan(rows, "Fix a crash in Python boundary validation tests")
    assert result["workflow"] == "workflows/bug-fix.md"
    assert set(result["sources"]) == {
        "git.md",
        "languages/python/standards.md",
        "languages/python/testing.md",
        "patterns/python/boundary-validation.md",
        "workflows/bug-fix.md",
        "gates/definition-of-done.md",
    }


def test_planner_keeps_uncertain_actions_manual():
    rows = example_rows()
    assert plan(rows, "assess release readiness") == {"workflow": None}
    assert plan(rows, "fix a crash and refactor") == {"workflow": None}
    assert plan(rows, "unknown words here") == {"workflow": None}
    assert plan(rows, "", "workflows/unknown.md") is None
    result = plan(rows, "", "workflows/refactor.md")
    assert result["workflow"] == "workflows/refactor.md"
    assert not result["trigger"]
    assert not any(path.startswith("languages/") for path in result["sources"])
