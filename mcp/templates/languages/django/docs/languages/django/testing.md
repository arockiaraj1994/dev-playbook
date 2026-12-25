---
title: Django testing - {{project}}
description: What to test in a Django project and with which test class.
tags: [django, testing]
---

# Django testing - {{project}}

Runner: **pytest** with pytest-django, on a real PostgreSQL. Tests live in `tests/` in
each app. Flows across apps live in `tests/` at the root.

## What to test

| Layer | Test it? | Why |
| --- | --- | --- |
| `services.py` | Always | Business rules and what is stored |
| `selectors.py` | Always | What each role may see |
| Views | Yes | Access, form errors, and the part htmx asks for |
| Models | When they have rules | Constraints and properties |
| Migrations with data | Yes | Old rows end up right |
| Outside systems | Yes | The same tests for the fake and the real client |

## Which test class

| Need | Use |
| --- | --- |
| Most tests | `TestCase`, or `@pytest.mark.django_db` |
| Commit callbacks | `captureOnCommitCallbacks(execute=True)` |
| Locks, races and real commits | `TransactionTestCase`, or `django_db(transaction=True)` |
| Number of queries | `django_assert_num_queries` |

## Rules

- Call the service. Do not check a rule through the page when the service can be tested.
- Build data with small factories. Each test states only the values it depends on.
- Check what is stored and what the user sees, not which function was called.
- Freeze the clock for dates, and test the hours around midnight in the business zone.
