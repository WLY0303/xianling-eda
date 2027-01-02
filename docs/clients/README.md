# 客户端接入教程（线灵 MCP）

> 线灵 MCP 服务（`xianling-mcp`）是一份**标准 stdio MCP 服务**：只要客户端支持「本地命令（stdio）」就能接。
> 本目录按客户端逐篇写**可照做的步骤**；每页末尾都注明**本仓库的实测状态**（没测过就写未实测，不假装）。

## 通用前提（所有客户端都一样）

| 项 | 要求 / 做法 |
|---|---|
| Python | ≥ 3.11；在仓库根执行 `pip install -e ".[mcp]"`（装出 `xianling` / `xianling-mcp`，并装 `mcp` SDK；也可只 `pip install "mcp>=1.0"`） |
| 仓库根 | 下文用 `<仓库绝对路径>` 占位，例：`D:/xianling-eda` |
| 启动方式（推荐） | `command = python`，`args = ["<仓库绝对路径>/scripts/mcp_launch.py"]` —— 跨客户端启动器，**不依赖 cwd / PYTHONPATH**，任何目录下启动都行 |
| 启动方式（等价） | `command = python`，`args = ["-m", "xianling", "mcp", "--transport", "stdio"]`，`cwd = <仓库绝对路径>`（或环境变量 `PYTHONPATH=<仓库绝对路径>`） |
| Windows 提示 | 客户端进程的 `PATH` 里没有 `python` 时（常见于 GUI 客户端），`command` 请写**绝对路径**（`where python` 查） |
| 自检（不用开客户端） | `python scripts/mcp_launch.py --help` 能打印用法即可；更完整的见下方 `check_client_configs.py` |

**一句验证话（所有客户端通用）**：

> 用 xianling 工具：读 `examples/usbhub/board.json` 和 `examples/usbhub/netlist.json`，按 `jlc-4l-3313` 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

**成功判据**：客户端能列出 7 个工具 `xianling_read_board / classify_nets / rule / apply_rules / plan / check / route`；
按上面那句话应走到 `xianling_read_board → xianling_classify_nets → xianling_rule → xianling_check`，
最后 `check` 返回 `overall FAIL`，`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」并给出 fix「加宽到 ≥31mil」。
> 写操作（`xianling_apply_rules` / `xianling_route`）默认 `dry_run=true` 只预览；**真的写回/落笔必须 `confirm=true` 且 `dry_run=false`**。
> 试写回请只对 `examples/555/project` 的**临时副本**做，别对着自己的工程。

## 总览

| 客户端 | 配置位置 | 本仓库自带配置 | 教程 | 2027-01-02 状态（本机 Windows） |
|---|---|---|---|---|
| WorkBuddy | `~/.workbuddy/mcp.json`（`mcpServers`） | —（已写入本机） | [workbuddy.md](workbuddy.md) | **配置已写入 + 按配置原样握手通过**；界面内对话实测待做（需点「信任」+ 新会话） |
| VS Code + GitHub Copilot（Agent 模式） | 项目 `.vscode/mcp.json`（`servers`） | ✅ `.vscode/mcp.json` | [vscode-copilot.md](vscode-copilot.md) | 配置文件真实 stdio 握手通过；界面内未实测 |
| Cursor | 项目 `.cursor/mcp.json` 或 `~/.cursor/mcp.json`（`mcpServers`） | ✅ `.cursor/mcp.json` | [cursor.md](cursor.md) | 配置文件真实 stdio 握手通过；界面内未实测（本机未装） |
| Cline（VS Code 扩展） | Cline 面板 → MCP Servers → Configure（`cline_mcp_settings.json`） | —（用户级） | [cline.md](cline.md) | 未实测 |
| Roo Code（VS Code 扩展） | 项目 `.roo/mcp.json`（`mcpServers`） | ✅ `.roo/mcp.json` | [roo-code.md](roo-code.md) | 配置文件真实 stdio 握手通过；界面内未实测 |
| Continue（VS Code / JetBrains 扩展） | `~/.continue/config.yaml`（`mcpServers`） | —（用户级） | [continue.md](continue.md) | 未实测 |
| Cherry Studio（桌面） | 设置 → MCP → 添加服务器（STDIO） | —（图形界面） | [cherry-studio.md](cherry-studio.md) | 未实测（本机未装） |
| Chatbox（桌面） | 设置 → MCP → 添加服务器 → 本地（stdio） | —（图形界面） | [chatbox.md](chatbox.md) | 未实测（本机未装） |
| LobeChat / LobeHub（桌面端） | 设置 → 技能 → 自定义 MCP → STDIO | —（图形界面） | [lobe-chat.md](lobe-chat.md) | 未实测（本机未装） |
| Codex CLI | `~/.codex/config.toml` 的 `[mcp_servers.xianling]` | —（用户级；本机已有 `[mcp_servers]` 段） | [codex-cli.md](codex-cli.md) | 未实测 |
| Gemini CLI | `~/.gemini/settings.json` 或 `gemini mcp add`（`mcpServers`） | —（用户级） | [gemini-cli.md](gemini-cli.md) | 未实测 |
| Zed | `settings.json` 的 `context_servers` | —（用户级） | [zed.md](zed.md) | 未实测 |
| Goose | — | — | 未写（见下） | 未核实其当前配置格式，不写猜测步骤 |

> 说明：「配置文件真实 stdio 握手通过」= `python scripts/check_client_configs.py` 按仓库自带的 3 份项目级配置原样拉起服务端，
> 走 `initialize → tools/list(7) → tools/call xianling_classify_nets` 全通过（3/3）；证据 [`docs/evidence/client-configs-2027-01-02.json`](../evidence/client-configs-2027-01-02.json)。
> 这证明**配置 + 启动器 + 服务端**这条链路是通的，不等于在对应客户端界面内做过自然语言对话实测 —— 本机没装那些客户端，状态列如实标「未实测」。

## 自检脚本（可选）

```bash
# 验证仓库自带的 3 份项目级配置（.vscode / .cursor / .roo）
python scripts/check_client_configs.py --report out/client_configs.json
# 预期：配置验证 3/3 通过

# 验证任意一份同类 JSON 配置（按顶层键自动识别 servers / mcpServers / context_servers）
python scripts/check_client_configs.py --config "C:/Users/<你>/.cursor/mcp.json"
```

脚本规则：`${workspaceFolder}` → 仓库根；`command` 为 `python`/`python3` 时换成当前解释器；其余字段照配置原样使用。

## 常见问题（跨客户端）

| 现象 | 原因 / 处理 |
|---|---|
| 客户端里看不到 `xianling` 工具 | ① 没装 `mcp`：在仓库根 `python -m pip install -e ".[mcp]"`；② `command` 的 `python` 不是装着 `mcp` 的那个 → 改写绝对 python 路径；③ 忘了重启/重载客户端 |
| 服务器启动即退出 | 在仓库根先手动跑 `python scripts/mcp_launch.py --help` 看报错；`python -m xianling mcp --help` 同理 |
| 参数里带 `${workspaceFolder}` 不生效 | 不是所有客户端都支持这个变量 → 换成仓库绝对路径 |
| 路径有中文/空格 | 用正斜杠（`D:/王利烨/...`）或双反斜杠；JSON 里不要写单反斜杠 |
| 工具调用很慢/超时 | 首次加载 Python 稍慢；个别客户端默认超时短，可调大（Zed 启动超时 60s；Codex `startup_timeout_sec` 可调） |
| 想手工点着调工具 | 用 MCP Inspector：`npx @modelcontextprotocol/inspector python <仓库绝对路径>/scripts/mcp_launch.py`（需 Node） |

## 相关文档

- MCP 服务总览：工具/资源/写门禁/协议级实测 → [`docs/MCP.md`](../MCP.md)
- 为什么需要 MCP、怎么测：见 `docs/MCP.md` §6、§7
- 本仓库客户端配置证据 → `docs/evidence/client-configs-2027-01-02.json`
