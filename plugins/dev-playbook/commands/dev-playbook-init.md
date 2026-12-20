---
name: dev-playbook-init
description: Verify the configured server, preview this repository's standards and enable optional global guidance.
---

# Set up Dev Playbook

1. Use the plugin's configured `server_url` and sensitive `token` option. The
   bundled connection and hooks must use the same server. Keep tokens out of
   chat and command arguments. If the URL needs changing, use plugin settings
   and reconnect first. Do not register another user-scope server.
2. Run the read-only check with
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dp_init.py"`. Stop on an error.
   Confirm that the connected tools include `playbook_get_guardrails` and
   `playbook_get_workflow`. If they are missing, check the address, rebuild
   the server from the intended checkout and reconnect.
3. Resolve the target repository root from the file being worked on. Use its
   basename for every project argument. In a workspace with several projects,
   identify the intended repository first. Call `playbook_find_standards`
   without a query. If unavailable or ambiguous, stop and report the problem.
4. Only for a confirmed missing project, follow the scaffold-standards skill.
   Show the rendered preview. Wait for explicit approval and supply its
   `preview_id` with `dry_run=false`. If creation is disabled, ask the server
   owner to create it. Confirm the guardrails can be read before continuing.
5. Mark this repository configured using
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dp_init.py" --configured "<basename>"`.
6. Global configuration is optional. Show the proposed block and paths from
   step 2. Explain that this edits global CLAUDE.md and arms enforcement across
   repositories. Only after explicit approval run
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dp_init.py" --apply`.
7. Report the server version, project, creation result, any global changes
   and the actual checks required for the repository.
