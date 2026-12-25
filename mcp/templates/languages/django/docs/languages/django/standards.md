---
title: Django standards - {{project}}
description: Layout, naming, settings and tools for Django in {{project}}.
tags: [django, standards, style]
---

# Django standards - {{project}}

Template defaults apply only where repository settings do not specify otherwise.
The Python standards apply too. This page adds what is specific to Django.

Baseline: **Django 5.2 LTS** on PostgreSQL, with server-rendered pages and htmx.
Django 5.2 receives security fixes until April 2028.

## Tooling

| Job | Tool | Command |
| --- | --- | --- |
| Types | mypy with django-stubs | `uv run mypy --strict <confirmed paths>` |
| Import directions | import-linter | `uv run lint-imports` |
| Missing migrations | Django | `uv run python manage.py makemigrations --check --dry-run` |
| Unsafe migrations | django-migration-linter | `uv run python manage.py lintmigrations` |
| Production settings | Django | `uv run python manage.py check --deploy` |
| Tests | pytest-django | `uv run pytest` |

## Naming

| Thing | Convention | Example |
| --- | --- | --- |
| App | short plural noun or area | `orders`, `billing` |
| Service | `<entity>_<action>`, named arguments | `order_cancel(*, actor, order_id)` |
| Selector | `<entities>_for` or `<entity>_<question>` | `orders_for(user)` |
| Constraint and index | table, then meaning | `order_total_not_negative` |
| Template part for htmx | in `_partials/` | `orders/_partials/row.html` |
| URL name | `<app>:<entity>-<action>` | `orders:order-cancel` |

## Settings

- One base module, and one small module each for development, test and production.
- Every value from the environment is read there. A required value has no default.
- Production turns on HTTPS redirect, secure cookies and a content security policy.

## Forms and pages

- A form checks the shape of the input. The service checks the business rule.
- A view for htmx returns a part of the page, and the full page without htmx.
- Show the user a plain message for an expected refusal, and keep the detail in the log.

## Admin

- The Django admin is a support tool for a few trained people, not a user interface.
- Make records that the business must not change read-only there.
