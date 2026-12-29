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

