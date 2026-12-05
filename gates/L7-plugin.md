# L7: plugin, install command, release workflow (v2)

`gates/L7.md` holds the older v1.1 gates; this file covers the v2 leaf.

## Done and checked

- `cordon install --client {claude-code,codex,gemini,cursor,hermes,opencode,vscode,all} [--dry-run]`
  wraps `cmd_install_hooks` for the five hook clients and writes an MCP-server entry for opencode
  and vscode. `all` skips clients not on PATH. CHECK: `pytest tests/test_install.py` (7 passed).
- Claude Code plugin: `.claude-plugin/plugin.json` and `marketplace.json`, `commands/report.md`,
  `.mcp.json`, existing `skills/cordon/SKILL.md`. CHECK: `claude plugin validate .` passed;
  `pytest tests/test_plugin.py`.
- `.github/workflows/release.yml`: builds sdist and a platform wheel per OS, smoke-tests each in a
  clean venv, and on a `v*` tag makes a DRAFT GitHub Release. YAML parses; wheel steps reproduced
  locally on Windows. No PyPI step.
- Full suite on Windows: 751 passed, 2 skipped. ruff check and format clean.

## Not done

- release.yml has not run on GitHub. Run it with `workflow_dispatch` (skips the release job) or an
  `rc` tag before trusting it. Linux and macOS wheel steps are untested here.
- `uvx --from dist/*.whl cordon --version` not run.
- Marketplace add and a live `/cordon:report` in a real Claude Code session not run.
- opencode and vscode config shapes are from memory, not checked against the clients.
- Version still 1.1.0. Bumping to 2.0.0 and tagging is the owner's call.
- No directory submitted, nothing published. See `docs/listings.md`.
