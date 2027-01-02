# Codex CLI 接入线灵 MCP

> Codex CLI 在 `~/.codex/config.toml`（或项目级 `.codex/config.toml`）用 `[mcp_servers.<名字>]` 表声明 MCP 服务器，stdio 用 `command` + `args`。

## 1. 前置
- 已安装 Codex CLI（`codex --version` 可用）；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 仓库绝对路径（下文 `D:/xianling-eda`）。本机 `~/.codex/config.toml` 里已有 `[mcp_servers]` 段（如 `node_repl`），照下面**追加一节**即可，别覆盖原有内容。

## 2. 配置（两种选一）

**A. 手写配置** —— 编辑 `~/.codex/config.toml`，追加：
```toml
[mcp_servers.xianling]
command = "python"
args = ["D:/xianling-eda/scripts/mcp_launch.py"]
```
> Windows 上 `python` 不在 Codex 进程 PATH 时，`command` 写绝对路径（`where python`，TOML 字符串里用正斜杠或双反斜杠）。
> 需要环境变量用 `[mcp_servers.xianling.env]` 表；机器慢可加 `startup_timeout_sec = 30`。

**B. 命令添加**（等价，会写进同一份 config.toml）：
```bash
codex mcp add xianling -- python D:/xianling-eda/scripts/mcp_launch.py
# 不同版本参数可能略有差异：先 codex mcp add --help
```

## 3. 启用与使用
1. 新开一个 `codex` 会话（配置在会话启动时加载）；
2. 在 TUI 里输入 `/mcp` —— 应列出 `xianling` 及其 7 个工具
   （`xianling_read_board / classify_nets / rule / apply_rules / plan / check / route`）；
3. 发送：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

4. 期望：调用 `xianling_read_board → classify_nets → rule → check`，`check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
5. 写操作默认只预览；真写回需 `confirm=true` 且 `dry_run=false`，只对 `examples/555/project` 临时副本试。

## 4. 排查
| 现象 | 处理 |
|---|---|
| `/mcp` 里没有 xianling | 是否新开会话 / TOML 是否写在顶层（别写进别的表里）；`codex mcp list` 可核对 |
| 启动失败 | 终端先跑 `python D:/xianling-eda/scripts/mcp_launch.py --help`；检查那个 python 能否 `import mcp` |
| 超时 | 首次启动慢 → 加 `startup_timeout_sec = 30` |

## 5. 实测状态（2027-01-02）
- **未实测**：本机 `~/.codex/config.toml` 存在且已有 `[mcp_servers]` 段（如 `node_repl`），但 `codex` 不在当前 PATH，未在 Codex 会话里实测；配置格式依据 Codex 官方 MCP 文档（`[mcp_servers.<name>]` + `command` + `args`）。
- 服务端链路本身已验证：`scripts/mcp_e2e.py`（17 步 / 46 断言）。

## 参考
- OpenAI Codex MCP 文档：<https://developers.openai.com/codex/mcp>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
