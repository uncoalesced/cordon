---
description: Show Cordon's memory and CPU report for the latest session (or all sessions)
argument-hint: "[--last | --all | --session ID]"
allowed-tools: Bash(cordon report:*), Bash(cordon doctor:*)
---

Run `cordon report $ARGUMENTS` (default `--last`) and summarize the result:

1. The three heaviest tool calls by peak memory, with tool name, command and megabytes.
2. Any call with high CPU or a long wall time relative to its peers.
3. One sentence on whether the session looks healthy.

If `cordon` is not found, tell the user to run `pip install cordon-cli`. If the report is empty, run `cordon doctor` and relay what it says about hooks, and point them to `cordon install --client claude-code`.

Report only what the output shows. Do not guess at causes the numbers do not support.
