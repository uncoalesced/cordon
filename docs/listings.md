# Directory listings

Nothing here has been submitted. Each line needs the owner's explicit OK first.

| Directory | Prepared | Status |
|---|---|---|
| PyPI (`cordon-cli`) | `release.yml` builds and checks wheels and the sdist | Not published. Upload is manual after OK; needs 2.0.0 in `cordon/__init__.py` |
| MCP Registry | `server.json`, `mcp-name` marker in README | Not published. Needs PyPI first (ownership is checked against the PyPI README) |
| Anthropic plugin directory | `.claude-plugin/`, passes `claude plugin validate .` | Not submitted |
| Glama | none | Not started |
| mcp.so | none | Not started |
| Smithery | none | Not started, schema not checked |
| Gemini extensions gallery | none | Not started, schema not checked |

## Known gaps in `server.json`

- The PyPI package installs a `cordon` script, not `cordon-cli`. `uvx cordon-cli mcp` may fail;
  `uvx --from cordon-cli cordon mcp` is the likely form. Test against a real PyPI release (or
  TestPyPI) before publishing, and adjust `runtimeHint` / `packageArguments`.
- The `$schema` date and field names came from the registry docs on 2026-12-05. Recheck them with
  `mcp-publisher validate` at submission time.
