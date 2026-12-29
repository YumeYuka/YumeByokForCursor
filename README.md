# YumeByokForCursor

`ybc.exe` configures Cursor BYOK providers, enables the Responses protocol, unlocks reasoning effort for all models, and patches Magpie-style `/v1/models` catalog fields (context window, Fast / `service_tiers`, reasoning levels). Windows x64 only; tested with Cursor 3.36.16.

Default Magpie endpoint: `http://127.0.0.1:3425/v1`.

## Usage

Quit Cursor first. For a System install, use an administrator PowerShell.

```powershell
# Connect to local Magpie and apply every patch (protocol + effort + catalog)
ybc magpie --api-key sk-xxxx

# Or configure an endpoint manually
ybc set --base-url http://127.0.0.1:3425/v1 --api-key sk-xxxx

ybc use magpie
```

`set`, `use` and `magpie` patch the bundles for the provider URL host, update Cursor configuration, and clear the model cache. Add `--keep-catalog` to keep the cache. Launch Cursor afterwards.

```powershell
ybc list         # Current configuration and saved providers
ybc show work    # Show one provider
ybc remove work  # Remove a saved provider
ybc status       # Check protocol / effort / catalog patches and target installation
ybc revert       # Restore JS backups
ybc doctor       # Check the environment
ybc --help       # Manual patch commands and options
```

After a Cursor update, run `ybc magpie` or `ybc use <name>` again to reapply the patches.

## Cursor Private Inference (local mode)

If you run `Cursor Private Inference.exe`, it does not read the regular BYOK `state.vscdb`. It reads `C:\ProgramData\Cursor\private-inference.toml` and adds local-mode, team permission, and server `AdmitRun` checks. A working setup needs both layers:

1. **Local-mode patch (administrator):** quit Cursor completely and run `apply.bat` from the local-mode patch checkout (script source: `scripts/cursor_local_mode_patch.py`). It:
   - enables the `localMode` build flag in 12 bundles;
   - opens the private-inference team gates in the extension host, workbench, agent-host, and daemon;
   - replaces the server `PrivateInferenceService/AdmitRun` call with local admission and builds `resolvedModelMetadata` using Cursor's built-in `Fs.metadata.promptModelMetadata` + `Wt`;
   - expands Magpie reasoning levels to the Cursor standard tiers `none / low / medium / high / xhigh / max` (the Magpie gateway normalizes undeclared tiers to the upstream level);
   - passes `/v1/models` `service_tiers` through to the private-inference model picker: models that support Fast show `Fast`, and `gpt-6.2-sol` and similar also show `Ultrafast`; the selected tier is sent to Magpie as `service_tier`. When an authenticated `/models` response omits `service_tiers` or `max_context_window`, the script probes the unauthenticated catalog and merges those fields;
   - uses Magpie `context_length` as the default context and `max_context_window` as the full context limit, and offers Cursor preset tiers `200K / 356K / 500K / 800K / 1M` plus the model default/full windows (for example 272K / 872K) in the Context menu;
   - writes `C:\ProgramData\Cursor\private-inference.toml` with a dynamic `show_listed_models = true` gateway pointing at the active YBC provider (Magpie); the key comes from `private-inference.key`;
   - updates `product.json` checksums, runs syntax checks, and backs files up to `%USERPROFILE%\.config\ybc\js-backups\localmode-*`;
   - `apply.bat` calls `ybc apply` at the end to apply protocol / effort / catalog patches.
2. **YBC patches:** `ybc apply` (or `ybc set --base-url http://127.0.0.1:3425/v1 --api-key ...`). Models, context, effort tiers, and Fast fields are read dynamically from Magpie `/v1/models`; no manual gateway or model setup in the Cursor UI is needed.

Verify:

```powershell
python scripts/cursor_local_mode_patch.py --status
ybc status
```

`restore.bat` restores local-mode files from the latest `localmode-*` backup. A Cursor upgrade overwrites the files under `Program Files`; rerun `apply.bat` (administrator) afterwards and restart Cursor.

## Cursor installation

| Windows x64 | Download |
| --- | --- |
| User | [Installer](https://api2.cursor.sh/updates/download/golden/win32-x64-user/cursor-local/latest) |
| System | [Installer](https://api2.cursor.sh/updates/download/golden/win32-x64/cursor-local/latest) |

The tool detects the running installation, then checks User and System locations. If multiple installations are found, specify the target:

```powershell
$env:YBC_APP_DIR = 'C:\Program Files\cursor'
ybc status
```

## Configuration and backups

Stored in `%USERPROFILE%\.config\ybc`:

- `providers.yaml`: saved providers and plaintext API keys. Keys are encrypted when written to Cursor.
- `js-backups\<install-id>\`: JS backups, separated by installation. Older backups directly under `js-backups` are not restored automatically.
- `db-backups\`: database backups taken before switching providers.

Overrides: `YBC_APP_DIR` (installation), `YBC_DATA_DIR` (user data), `YBC_CONFIG_DIR` (tool configuration), and `YBC_STATE_DB` (database).

## Patch targets

Only `cursor-agent-host` is scanned:

- `extensions/cursor-agent-host/dist/<chunk>.js` (for example `3905.js`): protocol v2, Magpie catalog parsing, effort matcher.
- `extensions/cursor-agent-host/dist/agent-host-daemon/dist/bin/daemon.cjs`: effort (daemon).

Targets are discovered by file content; chunk numbers are not hard-coded. Patching checks JavaScript syntax with `node --check` when Node.js is available and restores the affected file if that check fails. A patch failure prevents provider activation.

### Catalog (aligned with magpie-agent-cursor-bridge)

Read from Magpie `/models` and mapped into the Cursor catalog:

| Magpie field | Effect |
| --- | --- |
| `reasoning_levels` | `capabilities.reasoning_effort` + `supports_reasoning` |
| `context_window` / `max_context_window` | context window and long context threshold |
| `native_endpoints` | `api_types` (including `openai_responses`) |
| `service_tiers` | Fast and other tiers (used when the API has no `ultraFast` field) |

### Effort defaults

`none, low, medium, high, xhigh, max` (override with `--effort-values`).

### Protocol

Force `responses` when the provider `baseUrl` contains `127.0.0.1` (or matches `--host-pattern`).

### Protocol fallback branch

The host comes from the selected provider URL:

```diff
-return r.includes("codex")?"responses":"chat_completions"
+return r.includes("codex")||(t??"").includes("api.example.com")?"responses":"chat_completions"
```

### Reasoning-effort matcher

With `--effort-scope all` (the default):

```diff
-if(/^gpt-5(?:\.\d+)?$/u.test(t))return w
+return w
```

With `--effort-scope prefix`:

```diff
+if(/^gpt-5(?:\.\d+)?$/u.test(t)||/^(?:glm|kimi|deepseek|hy|minimax|mimo|step|space-bunny)/u.test(t))return w
```

With `--effort-exclude "gemini|grok"`:

```diff
+if(!/^(?:gemini|grok)/u.test(t))return w
```

Removing the `api_types` precondition:

```diff
-return!0===e.extendedCapabilitiesDetected?t.effort:void 0
+return t.effort
```

Call site:

```diff
-return v(e.id)}(e)
+return w}(e)
```

Tiers change only with `--effort-values`:

```diff
-values:["low","medium","high","xhigh"]
+values:["none","low","medium","high","xhigh","max"]
```

Untouched: `output_config.effort` (Anthropic), `minimal`-based `reasoning_effort` (Grok), `product.json`, the workbench bundle, and the `/models` probing logic.

`product.json` checksums do not cover `extensions/*`, so editing these bundles does not trip an integrity check.

## Build

```powershell
cargo build --release
```

Node.js is needed for `node --check` on patched JS.
