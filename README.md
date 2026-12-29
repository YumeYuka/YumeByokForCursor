# YumeByokForCursor

`ybc.exe` 为 **Cursor 3.36+** 配置 BYOK，并针对 [Magpie](https://github.com/kingchen95272025/magpie-agent-cursor-bridge-enhanced) 一类网关打补丁：强制 **Responses** 协议、全模型 **思考等级**，以及 `/v1/models` 里的 **上下文窗口 / Fast（`service_tiers`）** 等字段。

默认 Magpie 端点：`http://127.0.0.1:3425/v1`。

仅 Windows x64；在 Cursor 3.36.16 上验证。

## 用法

先完全退出 Cursor。系统级安装（`Program Files`）需**管理员** PowerShell。

```powershell
# 一键接本机 Magpie 并打全部补丁（protocol + effort + catalog）
ybc magpie --api-key <你的-key>

# 或手动指定端点
ybc set --base-url http://127.0.0.1:3425/v1 --api-key sk-xxxx

ybc use magpie
```

`set` / `use` / `magpie` 会按供应商 URL 的 host 打补丁、写入 Cursor 配置，并默认清空模型缓存（可用 `--keep-catalog` 保留）。完成后重新启动 Cursor。

```powershell
ybc list
ybc status          # protocol / effort / catalog 状态
ybc doctor
ybc revert
ybc --help
```

Cursor 升级后请再执行一次 `ybc magpie` 或 `ybc use <名>` 以重新打补丁。

## Cursor Private Inference（本地模式）

如果装的是 `Cursor Private Inference.exe`，它不读取普通 BYOK 的 `state.vscdb`，而是读取 `C:\ProgramData\Cursor\private-inference.toml`，并带有 local-mode、团队权限、服务器 `AdmitRun` 等额外校验。完整可用需要以下两层：

1. **本地模式补丁（管理员）**：完全退出 Cursor，执行 `C:\Users\YumeYuka\Development\cursor-local-mode-patch\apply.bat`（脚本源码：`scripts/cursor_local_mode_patch.py`）。它会：
   - 打开 12 个 bundle 的 `localMode` 构建标志
   - 打开扩展宿主 / workbench / agent-host / daemon 的 private-inference 团队门禁
   - 把服务器 `PrivateInferenceService/AdmitRun` 替换为本地 admission，并用 Cursor 内置的 `Fs.metadata.promptModelMetadata` + `Wt` 生成本地 `resolvedModelMetadata`
   - 把 Magpie 声明的推理档位扩展为 Cursor 标准档位 `none / low / medium / high / xhigh / max`（Magpie 网关会把未声明档位归一到上游支持档位）
   - 把 `/v1/models` 的 `service_tiers` 透传到私有推理模型选择器：支持 Fast 的模型显示 `Fast`，`gpt-6.2-sol` 等同时显示 `Ultrafast`；提交时通过请求字段 `service_tier` 传给 Magpie。若带鉴权的 `/models` 响应省略了 `service_tiers` / `max_context_window`，会额外探测无鉴权目录并合并这两个字段
   - 将 Magpie 的 `context_length` 作为默认上下文、`max_context_window` 作为完整上下文上限，并在 Context 菜单提供 Cursor 标准档位 `200K / 356K / 500K / 800K / 1M` 以及模型默认/完整窗口（例如 272K / 872K）
   - 写入 `C:\ProgramData\Cursor\private-inference.toml`：动态网关 `show_listed_models = true`，指向当前 YBC 供应商（Magpie），Key 由 `private-inference.key` 提供
   - 同步 `product.json` 校验和、语法检查，并备份到 `%USERPROFILE%\.config\ybc\js-backups\localmode-*`
   - `apply.bat` 末尾会再调用 `ybc apply` 打 protocol / effort / catalog
2. **YBC 补丁**：`ybc apply`（或 `ybc set --base-url http://127.0.0.1:3425/v1 --api-key ...`）。模型、上下文、思考档位、Fast 字段都从 Magpie `/v1/models` 动态获取，不需要在 Cursor UI 里手动添加网关或模型。

验证：

```powershell
python scripts/cursor_local_mode_patch.py --status
ybc status
```

`restore.bat` 用于从最近一次 `localmode-*` 备份恢复本地模式文件。Cursor 升级会覆盖 `Program Files` 下的补丁，升级后重跑 `apply.bat`（管理员），然后重启 Cursor。

## 补丁目标

仅扫描 `cursor-agent-host`：

- `extensions/cursor-agent-host/dist/<数字>.js` — protocol v2、Magpie 模型目录解析、effort matcher
- `extensions/cursor-agent-host/dist/agent-host-daemon/dist/bin/daemon.cjs` — effort（daemon）

按文件内容发现锚点，不硬编码 chunk 编号。

### Catalog（对齐 magpie-agent-cursor-bridge）

从 Magpie `/models` 读入并映射到 Cursor catalog：

| Magpie 字段 | 作用 |
| --- | --- |
| `reasoning_levels` | `capabilities.reasoning_effort` + `supports_reasoning` |
| `context_window` / `max_context_window` | 上下文与 long context 阈值 |
| `native_endpoints` | `api_types`（含 `openai_responses`） |
| `service_tiers` | Fast 等档位（API 无 `ultraFast` 字段时由 `service_tiers` 提供） |

### Effort 默认档位

`none, low, medium, high, xhigh, max`（可用 `--effort-values` 覆盖）。

### Protocol

当 `baseUrl` 包含 `127.0.0.1`（或 `--host-pattern`）时强制 `responses`。

## 安装路径

```powershell
$env:YBC_APP_DIR = 'C:\Program Files\cursor'
ybc status
```

配置与备份：`%USERPROFILE%\.config\ybc`（`providers.yaml`、JS/DB 备份）。

## 构建

```powershell
cargo build --release
```

需要 Node.js 时用于 `node --check` 校验补丁后的 JS。

