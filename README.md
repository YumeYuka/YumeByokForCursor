# YumeByokForCursor

`ybc.exe` configures Cursor BYOK providers, enables the Responses protocol, and unlocks reasoning effort for all models. Windows x64 only; tested with Cursor 3.30.14 and 3.36.16.

## Usage

Quit Cursor first. For a System install, use an administrator PowerShell.

```powershell
# Save and activate a provider, applying all patches
ybc set work --base-url https://api.example.com/v1 --api-key sk-xxxx

# Change only the URL, keeping the current key
ybc set --base-url https://api.other.com/v1

# Change only the saved provider's key
ybc set work --api-key sk-yyyy

# Switch back, applying all patches for this provider
ybc use work
```

Omit the provider name to use its URL host as the name. `set` and `use` patch both bundles using the provider URL, update Cursor configuration, and clear the model cache. Add `--keep-catalog` to keep the cache. Launch Cursor afterwards.

```powershell
ybc list         # Current configuration and saved providers
ybc show work    # Show one provider
ybc remove work  # Remove a saved provider
ybc status       # Check patches and target installation
ybc revert       # Restore JS backups
ybc doctor       # Check the environment
ybc --help       # Manual patch commands and options
```

After a Cursor update, run `ybc use work` again to reapply the patches.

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

`ybc` discovers patch targets by content under the Cursor install:

| Cursor era | Typical targets |
| --- | --- |
| 3.30.x | `cursor-agent-exec` and `cursor-local-agent-runtime` → `dist/main.js` |
| 3.36+ | `cursor-agent-host/dist/<chunk>.js` (e.g. `3905.js`) and `cursor-agent-host/dist/agent-host-daemon/dist/bin/daemon.cjs` |

Webpack chunk numbers can change between releases; discovery does not hard-code the chunk name. Patching checks JavaScript syntax with `node --check` when Node.js is available and restores the affected file if that check fails. A patch failure prevents provider activation.

## Lines the patch changes

### 3.30.x (`main.js` bundles)

Diffs below come from `cursor-agent-exec` (variables `r`/`w`; the other uses `n`/`y`). The files are minified single lines; they are wrapped here for reading only.

### 3.36+ (`agent-host`)

- **Protocol (v2):** when the provider `baseUrl` host matches `--host-pattern`, force `apiBackend` to `"responses"` instead of defaulting to chat completions on that route.
- **Effort:** same intent as 3.30 (unlock reasoning effort, optional gate removal); matchers live in the host chunk and in `daemon.cjs`.

Protocol fallback branch (the host comes from the selected provider URL):

```diff
-return r.includes("codex")?"responses":"chat_completions"
+return r.includes("codex")||(t??"").includes("api.example.com")?"responses":"chat_completions"
```

Reasoning-effort matcher (`--effort-scope all`, the default):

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

`product.json` checksums do not cover `extensions/*`, so editing these two bundles does not trip an integrity check.
