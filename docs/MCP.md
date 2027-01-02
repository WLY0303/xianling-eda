# MCP 服务（`xianling-mcp`）· 对话改板

> 线灵把 `rule / plan / check / route / 读板 / 写回` 暴露成一个**独立的 MCP 服务层**（stdio）。
> 只做协议适配：每个 tool 内部调用与 CLI **同一套 Python 函数**，不复制业务逻辑、不绕过校验。
> 不自动布线、不导出 DSN/SES、不改原理图；写操作默认只预览。

## 1. 入口与依赖

| 入口 | 命令 |
|---|---|
| 独立脚本（`pip install -e ".[mcp]"` 后） | `xianling-mcp`（即 `xianling-mcp --transport stdio`） |
| 模块 / CLI 子命令 | `python -m xianling mcp --transport stdio` |
| 依赖 | `mcp` Python SDK 是**可选依赖**（`[project.optional-dependencies] mcp = ["mcp>=1.0"]`）；不装不影响 CLI，`xianling mcp` 会提示安装并退出 2 |
| SDK 兼容 | mcp 2.x（`mcp.server.mcpserver.MCPServer`）与 1.x（`mcp.server.fastmcp.FastMCP`）都兼容 |

## 2. 配置方法

先把仓库装进当前 Python 环境（含可选依赖）：

```bash
pip install -e ".[mcp]"          # 之后可直接用 xianling / xianling-mcp
# 或者不安装：在仓库根目录用 python -m xianling mcp
```

**Claude Code**

```bash
# 任选其一
claude mcp add xianling -- python -m xianling mcp --transport stdio
# 或在项目 .mcp.json / ~/.claude.json 里写：
```

```json
{ "mcpServers": { "xianling": { "command": "python", "args": ["-m", "xianling", "mcp", "--transport", "stdio"], "cwd": "<仓库目录>" } } }
```

**Cursor**（`~/.cursor/mcp.json` 或项目 `.cursor/mcp.json`）与 **WorkBuddy**（`~/.workbuddy/mcp.json`）用同一段 `mcpServers` 配置：

```json
{
  "mcpServers": {
    "xianling": {
      "command": "python",
      "args": ["-m", "xianling", "mcp", "--transport", "stdio"],
      "cwd": "<仓库目录绝对路径>"
    }
  }
}
```

> 装了 `mcp` 依赖并 `pip install -e` 后，也可把 `command` 直接写成 `xianling-mcp`（无需 `args`/`cwd`，但 `cwd` 仍决定相对路径样例的解析根目录，建议保留 `cwd`）。
> 配好后在 AI 工具里对「工具列表」确认能看到 7 个 `xianling_*` 工具即可开始对话。

**各客户端逐篇教程（含实测状态）**：[`docs/clients/README.md`](clients/README.md) —— WorkBuddy / VS Code + GitHub Copilot / Cursor / Cline / Roo Code / Continue / Cherry Studio / Chatbox / LobeChat / Codex CLI / Gemini CLI / Zed。

- 跨客户端启动器：`scripts/mcp_launch.py` —— 任何客户端只填 `command=python`、`args=["<仓库绝对路径>/scripts/mcp_launch.py"]`，不依赖 `cwd`/`PYTHONPATH`；
- 仓库自带 3 份项目级配置：`.vscode/mcp.json`（`servers` 键）/ `.cursor/mcp.json` / `.roo/mcp.json`（`mcpServers` 键）；
- 配置自检：`python scripts/check_client_configs.py` —— 按配置原样拉起服务端，`initialize → tools/list(7) → tools/call xianling_classify_nets` 全通过（3/3，证据 `docs/evidence/client-configs-2027-01-02.json`）。

## 3. Tools（7 个）

| tool | 作用 | 关键入参 | 返回要点 | 写门禁 |
|---|---|---|---|---|
| `xianling_read_board` | 读板（只读）：板快照 + 网表摘要 | `project` 或 `session`（二选一，多板加 `board`/`pcb`）；离线：`board_file` + `netlist_file`；`out_dir` 可把快照落盘 | `board{components,pads,padsWithGeometry,nets,netNames,lines,vias,outlines}`、`netlist{nets,pins}` | 只读 |
| `xianling_classify_nets` | 网络类识别 | `netlist`（JSON 文件路径或 JSON 字符串），`overrides?` | 每网络 `class / confidence / reason`（差分带 `pair_pair_role/peer`）+ 各类计数 | 只读 |
| `xianling_rule` | 规则表：叠层载流 + 差分阻抗 + 过孔/间距/层偏好 | `netlist`、`stackup`（`jlc-2l-1.6` / `jlc-4l-7628` / `jlc-4l-3313`）、`currents?` `targets?` `overrides?` `widths?`、`out?` | `summary` + 完整 `rules`（每条带 `rule_ids`/依据）+ `rulesDigest` | 只读 |
| `xianling_apply_rules` | 把规则写回工程（网络类 / 设计规则条目 / 差分对） | `rules`（rules.json 或 JSON 字符串）、`project`（`.eprj3`）、`dry_run`（默认 `true`）、`confirm`（默认 `false`）、`report?` | 预览：`plan`（改动清单）；真写：`verification`（逐项回读）、`drc`（飞线/违规数）、`rolledBack` | **需 `confirm=true` 且 `dry_run=false`** |
| `xianling_plan` | 施工规划图 | `rules`、`board`、`phase_order?`、`emit_playbook?`、`out?`、`playbook_out?` | `summary`（nets/steps/phases/keepouts/tips/channels/via_budget）+ `plan`（+ `playbook`）+ `planDigest` | 只读 |
| `xianling_check` | 四态合规校验 | `board`、`rules?`、`drc?` 或 `journal?`、`min_severity?` | `overall`（PASS/WARN/FAIL/UNKNOWN）、`counts`、`exitCode`（0/1/3）、`findings[{rule_id,status,message,fix}]`、`nativeDrc` | 只读 |
| `xianling_route` | 按 plan 逐段落笔（先删后画 + 回读 + 账本 + 收尾门禁） | `plan`、`rules?`、`paths?`、`project` 或 `session`、`dry_run`（默认 `true`）、`confirm`（默认 `false`）、`stop_after?`、`max_retries?`、`out?` | 预览：`steps`（每步线宽/段数/绕行）；真落笔：`final`（线/孔/铜 + 对账）、`gates`（ratlines/drc/net_length/readback/offline_check/manual）、`journal` | **需 `confirm=true` 且 `dry_run=false` + `project`/`session`** |

入参约定：文档类入参（`netlist` / `rules` / `board` / `plan` / `paths` / `drc` / `journal`）既可给**文件路径**，也可直接给 **JSON 字符串**；
错误不抛栈：返回 `{"ok": false, "error": "...", "errorType": "..."}`。

## 4. Resources（3 个）

| URI | 内容 | 来源文件 |
|---|---|---|
| `xianling://stackups` | 叠层库（铜厚/介质/Er，每条带 `source` + `verified`） | `rules/stackups.json` |
| `xianling://constraints` | 规则目录（每条 `rule_id` + `source`；IPC-2221 参数） | `rules/constraints.json` |
| `xianling://netclass-rules` | 网络类识别规则（命名/引脚/差分对/兜底，带出处） | `rules/netclass.json` |

## 5. 安全边界（写门禁矩阵）

写只发生在 `xianling_apply_rules` 与 `xianling_route`，且必须**同时**满足 `confirm=true` 与 `dry_run=false`：

| `confirm` | `dry_run` | 行为 |
|---|---|---|
| `false`（默认） | `true`（默认） | 只预览：`dryRun=true`，`written/executed=false`，附改动清单/步骤预览 |
| `true` | `true` | 只预览：`note` 明确「dry_run=true：即使 confirm=true 也只预览」 |
| `false` | `false` | 只预览：`note` 明确缺少 confirm |
| `true` | `false` | **真写**：`apply_rules` 需 `project`（`.eprj3`，建议先在副本上验证）；`route` 需 `project` 或 `session`（先删后画、逐动作回读、账本、收尾门禁） |

其它边界（与 CLI 完全一致）：
- 不调用 `autoRouting()`、不导出 DSN/SES 给外部自动布线器、不改原理图、不改器件/料号；
- `apply_rules` 写前快照、写后逐项回读校验、失败按命令组回滚；`route` 单动作失败回退不留半截铜、超次数整步回滚；
- `check` 缺 DRC 数据报 `UNKNOWN`（`exitCode=3`），**UNKNOWN 不等于 PASS**；每条结论都带 `rule_id` 或四态状态。

## 6. 实测记录（对话改板）

**环境**：xianling 0.1.0 · Python 3.13.14 · mcp SDK 2.4.1 · Windows · 嘉立创EDA专业版 4.1.148.7025a4ca（仅写回步用到）

**命令**（仓库根目录）：

```bash
python scripts/mcp_e2e.py --report docs/evidence/mcp-chain-2027-01-02.json
```

`scripts/mcp_e2e.py` 用**官方 MCP 客户端 SDK** 经 stdio 拉起真实服务端 `python -m xianling mcp --transport stdio`，按下面这句需求的调用链逐步调工具并断言：

> “帮我把当前工程按嘉立创四层板标准配好规则，USB 差分对设成 90 欧姆，再检查一下有没有供电线太细的地方。”

**结果：17/17 步、46/46 项断言通过**（证据 [`docs/evidence/mcp-chain-2027-01-02.json`](evidence/mcp-chain-2027-01-02.json)）：

| 步 | 调用 | 实测结果 |
|---|---|---|
| 1–3 | `initialize` / `tools/list` / `resources/list` | 服务端 `xianling`；7 tools 与 3 resources 与设计一致 |
| 4–6 | `resources/read` ×3 | 三个资源原文可解析（叠层/约束/网络类规则） |
| 7 | `read_board`（usbhub 样例） | 29 器件 / 20 网络 / 20 网表网 / 118 脚 |
| 8 | `classify_nets` | `power 4 / diff 10 / clock 2 / signal 3 / ground 1`；`USB_DP`→diff(pair p) |
| 9 | `rule(stackup=jlc-4l-3313, targets=USB 90Ω, currents=+5V 1A)` | 20 网；USB_DP 差分 **W 5.8 / S 6.0mil → 89.6Ω**（目标 90Ω）；+5V 12mil |
| 10 | `rule(供电 2A 复核)` | `+5V` 2A → **31mil**；`VBUS_IN` 1A → 12mil |
| 11 | `apply_rules` 默认 | `dryRun=true, written=false`，给 23 行写回预览 |
| 12 | `apply_rules(confirm=true)`（dry_run 仍默认 true） | `written=false`（门禁生效） |
| 13 | `apply_rules(confirm=true, dry_run=false, project=555 临时副本)` | **真实写回成功**：回读校验 **13/13**、原生 DRC 0 违规 / 飞线 0、未触发回滚 |
| 14 | `plan(usbhub, emit_playbook=true)` | 20 网 / 63 步（route 18 / via 41 / pour 3 / finish 1）/ playbook 86 ops / tips 23 |
| 15 | `check(2A 规则)` | `overall FAIL`：`WIDTH-CURRENT-01`「+5V（2A）有 21/21 段走线宽 12mil < 规则要求 31mil」fix「加宽到 **≥31mil**」；`VBUS_IN` 1A 亦报「10mil < 12mil」 |
| 16 | `route` 默认（555 plan + paths） | `dryRun=true, executed=false`，预览 11 步（首步 VCC 8 段） |
| 17 | `route(confirm=true)`（dry_run 仍默认 true） | `executed=false`（门禁生效） |

**诚实边界（未测到的部分）**：
- 本机**没有安装 Claude Code / Cursor**，因此没有在图形化 AI 编辑器里录制自然语言对话；上表是用官方 MCP 客户端 SDK 走同一 stdio 协议、同一调用链对真实服务端做的协议级实测（执行会话模型：DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2，见 `docs/compat.md`）。配置片段已给出，装好任一 AI 工具后可直接按 §2 接入，复跑 `scripts/mcp_e2e.py` 验证。
- `xianling_route` 的**真落笔**没有在 MCP 实测里执行画布（避免污染用户工程）：实测覆盖 dry-run 预览与 confirm 门禁（步 16–17）与单测 `tests/test_mcp.py`；真实 EDA 落笔闭环证据见 `docs/evidence/route-555-2027-01-01.json`（与 MCP 调用的是同一个 `run_route`）。
- `xianling_apply_rules` 只接受 `.eprj3` 工程文件（headless 打开写回），已在 `examples/555/project` 的**临时副本**上真写回验证，原副本未改动。

## 7. 单元测试

`tests/test_mcp.py`（13 项）：
- 工具函数直调：读板摘要/缺参/缺文件、分类计数与覆盖、规则（USB 90Ω / 未知叠层报错 / 写 out 文件）、
  写回门禁（默认 / confirm 但 dry_run / confirm 无 project / 非法 rules）、规划摘要、校验三态（PASS / FAIL+fix / 缺 DRC=UNKNOWN exitCode 3）、
  route 门禁（默认 / confirm 但 dry_run / 缺 project / rules digest 不一致拒绝）；
- 协议级：**纯标准库**子进程说 JSON-RPC（`initialize → tools/list(7) → resources/list(3) → resources/read → tools/call`），
  mcp 未安装时自动 skip（CLI 不受影响）。

```bash
python -m unittest tests.test_mcp -v     # 13 tests OK（需 mcp 才能跑协议用例）
```
