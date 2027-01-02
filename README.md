# 线灵 XianLing

> **嘉立创EDA 的「布线决策层」**：把网表 + 布局 + 电流/工艺约束，变成**可审查的布线规则表**、**可执行的布线计划**与**逐段落笔指令**，并自带回读校验、账本对账与失败回退。

`#嘉立创EDA AI生态热身赛` · 参赛赛道：**工具生态赛道** · 状态：**阶段 5（W5）完成**：① **3 个离线可运行案例**（正例 `case01_basic` / 反例 `case02_violation` / 改线对账 `case03_rework`，一条命令 3/3 案例 · 40/40 断言，预期快照在 `examples/expected/`）；② **独立 MCP 层** `xianling-mcp`（7 tools + 3 resources，写门禁 `confirm=true` 且 `dry_run=false`，协议级实测 17/17 步 · 46/46 断言，见 `docs/MCP.md`）；③ **多模型兼容矩阵** `docs/compat.md`（DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2 实测 PASS，输出摘要可复现）；④ 文档补全（安装 / 命令 / 案例预期 / 复现 / 已知限制）；此前 W4 在 555 板临时副本跑通真实 EDA 闭环（11 步 / 35 线 3 孔 1 铺铜 / 飞线 0 / 原生 DRC 0 / 自有规则 9 项 PASS），W4.5 补齐 `boards` / `snap` / `reuse`，W4.6 布局策略守卫（布局固定=一器件不动只布线）与协商布线器

---

## 为什么做线灵

自动布线在 EDA 里是黑盒：一次调用改动整块板、没有细粒度 undo（4.1.93+ 只有 beta 的命令组级撤销）、单次最长跑到 900 秒、报错时无法逐段归因——布坏了只能推倒重来，也说不清"为什么这根线走这里"。

线灵反过来做：**不替你做决定，而是把决定摊开给你看**。

- 每根线的线宽/间距/过孔/层，都带**规则编号与依据**，不是拍脑袋；
- 布线顺序、层分配、换层点，先产出**可读的计划文件**，再逐段落笔；
- 每一步落笔都有**回读与账本**，对不上账就停下来，不叠画、不硬跑；
- 校验结果分四态（PASS / WARN / FAIL / UNKNOWN），**没查成的事不假装通过**。

## 四条子命令 + 原理图标注

| 子命令 | 职责 | 输入 → 输出 |
|---|---|---|
| `xianling rule` | **规则生成**：①自动识别网络类（电源/大电流/差分/时钟/敏感模拟/普通）②按叠层算载流线宽（IPC-2221）与差分阻抗初值（USB 90Ω / 以太网 100Ω）③逐条附规则编号与出处；`--write-back` 写回工程 | 网表 + 电流表 + 叠层档位 → `rules.json` |
| `xianling plan` | **智能规划（施工规划图）**：布线优先级（大电流功率 → 时钟 → 差分 → 模拟 → 普通 IO → 地）、层分配、通道估算、过孔预算、禁布区（晶振下方禁走、电感下方去铜、去耦紧贴电源脚）与避坑提示 | `rules.json` + 板快照 → `plan.json` + `playbook.json` |
| `xianling route` | **辅助布线**：按计划逐段 `pcb.line.create` 落笔，按网络类取线宽、差分对成对走、绕开禁布区，每步回读并记账，失败回退重规划 | `plan.json` → 真实画布 + `journal.json` + 校验报告 |
| `xianling check` | **规则校验**：对快照检查供电线太细、差分线宽/间距、禁布区违例、去耦距离、转角/3W/边距/悬空等，四态输出（PASS / WARN / FAIL / UNKNOWN） | 板快照 + `rules.json` → 校验报告 |
| `xianling annotate` | **原理图标注（W2 附属）**：每次画完原理图后给每个功能块**画一个方框并在框内左上角写名称**（编号 + 名称 + 位号，框坐标由 spec 的 `frame` 给出并校验标题不压器件），并把 W2 算出的**差分阻抗**、**布线优先级**、**禁布区提醒**、**电路特殊提醒**写进原理图说明面板；整页重排与标注标准见 [`docs/schematic-sop.md`](docs/schematic-sop.md)；`--emit-js` 生成可在 EDA 会话直接 `invoke` 的脚本（可重复执行，先清旧标注） | `rules.json` + 标注规格 → `annotations.json` + EDA 脚本 |
| `xianling boards` | **找板（已有工程）**：读工程树里的板子（板名 → 原理图 / 页 / PCB 文档 / 当前聚焦板），`--session` 只读不切换文档；多块板时按规则选板（`--board` / `--pcb`，都不给取当前聚焦板，多板又无聚焦直接报错列候选，**不默默挑第一块**） | 工程文件/目录 或 会话 id → 板清单（`boards/0.1`） |
| `xianling snap` | **读板（已有工程）**：找板 → 读快照 `board.json`（器件/焊盘坐标/走线/过孔/板框/网络）+ 可选网表 `netlist.json`（`pcb_Net.getNetlist`），只读不改画布；产物可直接喂给 `rule` / `plan` / `check` | 工程/会话 + 板名 → `board.json` + `netlist.json` |
| `xianling reuse` | **复用（已有工程）**：同工程里有「逐脚同网表且已布线」的参照板时，网表逐脚校验（位号+脚号→网络 0 差异）后把参照板的**摆放 + 走线 + 过孔 + 铺铜**移植到目标板：先搬器件并回读按 (x,y,net) 焊盘集比对（镜像封装再转 180° 修正），再批量建线/过孔/铺铜 + `rebuildAllCopperRegions()`，`save()` 后回读并跑飞线 / DRC 门禁与铜几何比对；默认只校验打印计划，`--apply` 才落笔，目标板已有铜必须 `--clean`（先删后建，不擅自清空） | 工程/会话 + 目标板 + `--from 参照板`（或自动找）→ `reuse/0.1` 报告 |

## MCP 服务（对话改板）

独立一层 `xianling-mcp`（stdio；`mcp` 为可选依赖，不装不影响 CLI，`xianling mcp` 会提示安装并退出 2），把「读板 / 分类 / 规则 / 写回 / 规划 / 校验 / 布线」暴露成 **7 个 tools + 3 个 resources**（`xianling://stackups`、`constraints`、`netclass-rules`），可接 Claude Code / Cursor / WorkBuddy，用自然语言指挥：

> “帮我把当前工程按嘉立创四层板标准配好规则，USB 差分对设成 90 欧姆，再检查一下有没有供电线太细的地方。”

调用链：`xianling_read_board → xianling_classify_nets → xianling_rule(stackup=jlc-4l-3313, targets=USB 90Ω, currents=+5V 1A) → xianling_apply_rules → xianling_check`（规划/执行再加 `xianling_plan` / `xianling_route`）。
写门禁：写操作默认 `dry_run=true, confirm=false`，**必须 `confirm=true` 且 `dry_run=false`**（外加 `project` / `session`）才落笔；**不自动布线、不导出 DSN/SES、不改原理图**。

- 配置方法（Claude Code / Cursor / WorkBuddy 的 `mcpServers`）、工具表、资源表、写门禁矩阵、实测记录：[`docs/MCP.md`](docs/MCP.md)
- **各客户端逐篇教程**（WorkBuddy / VS Code + GitHub Copilot / Cursor / Cline / Roo Code / Continue / Cherry Studio / Chatbox / LobeChat / Codex CLI / Gemini CLI / Zed，每篇含配置片段、步骤、验证语与预期、排查、实测状态）：[`docs/clients/README.md`](docs/clients/README.md)。仓库自带 3 份项目级配置（`.vscode/mcp.json` / `.cursor/mcp.json` / `.roo/mcp.json`）+ 跨客户端启动器 `scripts/mcp_launch.py`（不依赖 `cwd`/`PYTHONPATH`）；`python scripts/check_client_configs.py` 按配置原样拉起验证 **3/3 通过**（`initialize → tools 7 → tools/call classify_nets`，证据 `docs/evidence/client-configs-2027-01-02.json`）
- 协议级实测（官方 MCP 客户端 SDK 经 stdio 拉起真实服务端 `python -m xianling mcp --transport stdio`）：**17/17 步、46/46 断言通过**——含 555 临时副本真写回回读 13/13、原生 DRC 0 违规；证据 [`docs/evidence/mcp-chain-2027-01-02.json`](docs/evidence/mcp-chain-2027-01-02.json)
- 已知边界：本机未装 Claude Code / Cursor，**没有图形界面自然语言对话录屏**；`xianling_route` 在 MCP 里只测到 dry-run 预览与门禁（真实画布落笔证据走 CLI：`docs/evidence/route-555-2027-01-01.json`，与 MCP 同一个 `run_route`）。

## 目标验收表

> 状态列初始为「☐ 待实现」，每完成一项改为「☑ 已实现」并补上证据链接；未完成或降级的项如实写进「已知限制」。

| 编号 | 验收项 | 验收标准（可验证） | 状态 | 证据 |
|---|---|---|---|---|
| A1 | 规则生成 | `xianling rule` 对示例网表输出每个网络的线宽/间距/过孔/层约束，每条带 `rule_id` 与 `source`，无来源的数字不得进表 | ☑ 已实现 | `docs/规则依据.md`、`docs/evidence/rule-555-2026-12-30.json`、`docs/evidence/rule-lanqiao-2026-12-30.json`；`tests/test_rule.py::test_rule_ids_all_sourced` |
| A2 | 规则可验证 | 电流 0.5A → 1A → 3A 时线宽单调变化；输入低于工艺下限（如 0.1mm）时必须报错而非静默通过 | ☑ 已实现 | `tests/test_rule.py::test_monotonic_0p5_1_3`（6→12→54mil）、`test_below_process_min_raises`；`docs/evidence/rule-negative-2026-12-30.json`（exit 1） |
| A3 | 布线规划 | `xianling plan` 输出布线顺序、层分配、过孔预算与可 `--dry-run` 的 playbook；同一输入两次运行结果完全一致 | ☑ 已实现 | `docs/evidence/plan-usbhub-2027-01-01.json`、`examples/usbhub/plan.json` + `examples/usbhub/playbook.json`（20 网络 / 6 阶段 / 63 步 / 86 条指令；两跑逐字节一致、`--dry-run` 不写文件）；`tests/test_plan.py`（27 项） |
| A4 | 辅助布线 | `xianling route` 逐段落笔真实画布，每步回读；账本按 `primitiveId` 集合对账（不按段数） | ☑ 已实现 | `xianling/route.py` + `xianling/journal.py` + `xianling/eda.py`；555 板真实 EDA 闭环：`examples/555/journal.json`、`docs/evidence/route-555-2027-01-01.json`、`docs/evidence/route-555-journal-2027-01-01.json`（11 步 39 轮全部 ok、重试 0 / 回退 0、`save()` 落盘屏障 39/39 `disk.changed`、对账账本 39 id ↔ 画布 39 id、missing 0 / unexpected 0 / 切段豁免 0；`--stop-after 4` exit 3 中断 → `--resume` 续跑 exit 0，部分账本 `docs/evidence/route-555-partial-journal-2027-01-01.json`）；`tests/test_route.py`（46 项，含先删后画 / 异网 collision / 整步回滚 / 禁布绕行 / --dry-run） |
| A5 | 校验与回退 | 跑 `drc-check` + 自有规则；四态输出且 UNKNOWN 不计为通过；单段失败可回退重试，中断后能续跑 | ☑ 已实现 | `rules/check_rules.json`（12 条 rule_id + source）、`schemas/check.schema.json`、`xianling/check.py`；收尾门禁 ratlines PASS(0) / drc PASS(0 违规) / net_length NA（无差分对，明示跳过）/ readback PASS / offline_check PASS(9/0/0/0) / manual TODO；四态实跑证据 `docs/evidence/check-555-negative-2027-01-01.json`：细线 VCC FAIL exit 1（给 ≥12mil 修正）、DRC 违规 FAIL exit 1、90° 直角 WARN exit 0、旧 555 板 26 条直角 WARN、缺 `--drc` UNKNOWN exit 3、最终板 PASS exit 0；`examples/555/check.json`、`docs/evidence/check-555-2027-01-01.json`；`tests/test_check.py`（54 项）、`tests/test_route.py::TestGates`（5 项） |
| A6 | 可运行案例 | ≥3 个案例：正例（全流程）、反例（故意违规必须报 FAIL）、改线（先删后画 + 账本对账）；README 写明运行命令与预期结果 | ☑ 已实现 | `examples/cases/`（`run_cases.py` + `case01_basic` / `case02_violation` / `case03_rework` 各自输入与 README）、预期快照 `examples/expected/`（9 份 JSON）、`examples/cases/README.md`；`python examples/cases/run_cases.py` → **3/3 案例、18+11+11=40 项断言**；证据 `docs/evidence/w5-cases-2027-01-02.json` |
| A7 | 多模型兼容（加分项） | 同一作品版本 + 同一组样例，≥1 家模型厂商实测通过，记录模型名与版本、运行命令、实测输出 | ☑ 已实现（1 家实测，其余未测如实标注） | `docs/compat.md`（矩阵 + 复现方法）、`scripts/compat_probe.py`；实测 **DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2**：3/3 案例 40/40 断言、MCP 17/17 步 46/46 断言，`outputsSha256=sha256:30cb5f2128a81a2abc5abc4b778f6038bdfb419af26caac6e04c85b665cb8194`（两次运行一致）；证据 `docs/evidence/compat-deepseek-v4.1-flash-2027-01-02.json` |
| A8 | 文档与复现 | 中文 README、规则依据、已知限制、安装与复现步骤齐全；陌生人照 README 可从零跑通 3 个案例 | ☑ 已实现 | README（安装 / 命令 / 可运行案例 / 仓库结构 / 已知限制）、`examples/cases/README.md`、`docs/规则依据.md`、`docs/MCP.md`、`docs/compat.md`、`docs/devlog.md`；案例仅需 Python ≥3.11 离线可跑（`python examples/cases/run_cases.py` → 3/3）；`python scripts/validate_samples.py` → **16/16**（含 3 份案例 check 预期） |
| A9 | 网络类自动识别 | `xianling rule` 自动识别电源/地/时钟/差分/模拟/普通网络，每条带 `class_reason` 与置信度；`--override` 可人工覆盖 | ☑ 已实现 | 555 板：VCC→power/GND→ground/5 信号；蓝桥杯板：USB_DP/DN→diff（成对）、OSC_IN/OUT→clock、+5V0/VDD/VBUS/VBAT/4G_PWR/GPS_PWR→power；`tests/test_rule.py::TestNetClass` |
| A10 | 叠层 / 线宽 / 阻抗计算 | 内置 2 层与 4 层 3313/7628 叠层表（带出处）；0.5/1/3A 线宽单调；USB 90Ω / 以太网 100Ω 输出线宽线距并与板厂计算器对照记录误差 | ☑ 已实现 | `rules/stackups.json`（3 档 verified）、`docs/规则依据.md` §2/§5/§5.1（板厂对照：3 组抽样，线宽偏差 +5.8%~+14.7%，系统性偏宽）、`rules/impedance_refs.json`、`scripts/compare_impedance.py`、`docs/evidence/a10-impedance-compare-2026-12-30.json`、`tests/test_rule.py::TestBoardHouseCompare` |
| A11 | 施工规划图 | `xianling plan` 输出 `phases / keepouts / tips`（优先级、禁布区、避坑提示）；同输入两次运行逐字节一致 | ☑ 已实现 | `docs/evidence/plan-usbhub-2027-01-01.json`（phases P0–P5、keepouts 4 类 18 条、tips 23 条 INFO 13 / WARN 10 / FAIL 0、channels 18 项、via_budget 61）；蓝桥杯 `examples/plan.json`（67 网络，含 KEEPOUT-IND-01 L1/L2 与 KEEPOUT-XTAL-01 X1）；`tests/test_plan.py::TestProtoPlan` / `TestCliAndSchema` |
| A12 | MCP 服务（对话改板） | `xianling-mcp` 暴露 ≥7 个 tools；在 Claude Code / Cursor 中用一句自然语言完成“配规则 → 设 90Ω → 查供电细线”并留实测证据 | ☑ 已实现（协议级；Claude Code / Cursor 界面未实测） | `xianling/mcp_server.py`（7 tools + 3 resources，写门禁）+ `xianling-mcp` 入口、`docs/MCP.md`、`tests/test_mcp.py` 13 项；协议级实测（官方 MCP 客户端 SDK × stdio 真实服务端）**17/17 步 · 46/46 断言**（read_board → classify_nets → rule USB 90Ω / +5V 2A→31mil → apply_rules 门禁三态 + 555 临时副本真写回 13/13 → plan 63 步 → check FAIL fix「≥31mil」→ route dry-run/门禁）；证据 `docs/evidence/mcp-chain-2027-01-02.json`；**未在 Claude Code / Cursor 图形界面录自然语言对话（本机未装）**，配置片段见 `docs/MCP.md` §2 |
| A13 | 原理图标注（W2 附属） | 每次画完原理图后：①每个功能块画一个方框并标名称（框内左上角标题）；②面板含 W2 算的差分阻抗、布线优先级（先→后）、禁布区提醒、电路特殊提醒；同输入两次运行逐字节一致 | ☑ 已实现 | `xianling/annotate.py`、`tests/test_annotate.py`（19 项）；USB 拓展坞原理图按 11 个方框重排 29 个器件、逐引脚重建 118 条导线（Protel2 网表与重排前逐字节一致、原理图 DRC 0），再写 11 个分区方框 + 1 个面板框 + 41 条文本并保存，证据 `docs/evidence/pcb-usbhub-sch-2026-12-31.png`、`examples/usbhub/annotations.json` |
| A14 | PCB 布线整改（四层差分 / 等长 / 缝合孔） | 按 `easyeda-cli-skill` 与 `lceda-pro-skill` 标准改掉 6 张截图错线：差分同层 5.8/6.2mil 紧耦合 pitch 12、45° 折点、每对等长 ≤10mil；GND 缝合孔 12/24mil 板边一圈 + 4mm 网格 + 就近回流；原生 DRC 0、飞线 0、回读复核 0 违规 | ☑ 已实现 | `docs/pcb-routing-sop.md`、`examples/usbhub/tools/route_v3/`（route_v3.py + hub.py + stitching.py）、`examples/usbhub/route_v3.json`（237 段 / 159 过孔 / 110 缝合孔）；五对差 0.006/1.922/0.053/0.053/0.053mil，`pcb_Drc.check` passed:true details:[]，证据 `docs/evidence/pcb-usbhub-route-v3-2027-01-01.json`、`docs/evidence/pcb-usbhub-route-v3-2027-01-01.png`、`docs/evidence/pcb-usbhub-route-v3-zoom-2027-01-01.png` |
| A15 | 已有工程 · 找板 / 读板 | 用户已建好工程（多块板、当前聚焦某块）：`xianling boards` 列出每块板的板名 → 原理图（页）/ PCB 文档并标 `[当前聚焦]`；`xianling snap` 从已有工程/会话只读导出 `board.json` + `netlist.json` 且过 `board.schema.json`；`--board`/`--pcb` 均不给时取当前聚焦板，多板无聚焦必须报错列候选、不默默挑第一块 | ☑ 已实现 | `xianling/project.py`（`locate_project` / `normalize_listing` / `select_board` / `listing_text`）、`xianling/eda.py`（`JS_INFO` 轮询等待工程树加载、`probe_listing` / `open_project` / `attach` / `netlist` / `switch_to`）；`tests/test_project.py` 29 项；实跑（四层板工程 2 块板）：`python -m xianling boards --session <id>` 列出 板「梁山」→PCB「PCB」与 板「线灵梁山」→PCB「PCB_1」`[当前聚焦]`；`snap` 导出 85 器件 / 593 焊盘 / 133 网（过 schema） |
| A16 | 已有工程 · 复用参照板（摆放 + 走线 + 过孔 + 铺铜） | 同工程内「逐脚同网表（位号+脚号→网络 0 差异）且已有铜」的参照板 → 把摆放/走线/过孔/铺铜移植到目标板：搬器件后回读按 (x,y,net) 焊盘集比对（镜像封装自动转 180° 修正）、批量建线/过孔/铺铜 + 重建覆铜、`save()` 落盘、回读后跑飞线/DRC 门禁与铜几何覆盖比对；默认 dry-run，`--apply` 才写；目标板已有铜未 `--clean` 拒绝；`--from` 不给时自动在同工程其它板里找、多块满足必须报错不默默挑 | ☑ 已实现 | `xianling/reuse.py`、`tests/test_reuse.py` 19 项；真实工程（`四层板.eprj2`，会话内写盘）：目标「线灵梁山」PCB_1 ← 参照「梁山」PCB —— 网表 569 脚差异 0（133 网一致）、摆放 85/85 一致（R22/R23 镜像封装转 180°）、落笔 1187 线 295 孔 16 铺铜（画布 1170 线 / 295 孔 / 16 铺铜）、过孔集合一致、逐段相同 1152/1187、双向覆盖 19323/19402（差在 6 个网络的 ≤4.7mil 吸附）、门禁 飞线 204 / DRC 607（参照板基线 204 / 611，同状态）；证据 `docs/evidence/reuse-liangshan-live-2027-01-01.json`、`docs/evidence/reuse-liangshan-final-gates.json`、`docs/evidence/reuse-liangshan-ref-baseline-2027-01-01.json` |

## 不做什么（边界）

- **不做一键自动布线**：不调用 `autoRouting()`、不用 EDA 菜单的自动布线、不导出 DSN/SES 交给外部路由器——这正是线灵要替代的东西。
- **不替代 EDA 原生 DRC**：线灵做的是规划与执行层的校验，最终以 `drc-check` 与板厂工艺为准。
- **不做器件选型与采购**：不编 LCSC 料号，选型是人的工作。

## 环境要求

| 项 | 要求 |
|---|---|
| 嘉立创EDA专业版 | ≥ 4.1.70（CLI 可用）；推荐 ≥ 4.1.118（Source API / 落盘等待 / 画布一致性等待）；本机实测 **4.1.148.7025a4ca** |
| Python | 3.13 |
| 操作系统 | Windows / macOS / Linux |
| 依赖 | 优先标准库；不引入重依赖（以 `pyproject.toml` 为准） |

## 安装与运行

当前进度：**阶段 5（W5）完成**——`xianling rule` / `annotate` / `plan` / `route` / `check`、已有工程接续 `boards` / `snap` / `reuse`、协商布线器与布局策略守卫（`xianling/preflight.py`：布局未定可调、布局固定一器件不动只布线）、**3 个离线可运行案例**（`examples/cases/`）、**MCP 服务** `xianling-mcp`（`xianling mcp --transport stdio`，7 tools + 3 resources）、**多模型兼容探针**（`scripts/compat_probe.py` + `docs/compat.md`）均已实现。

依赖只有 Python ≥3.11（标准库）；`mcp` 仅 `xianling mcp` / `xianling-mcp` 需要（可选依赖：`pip install -e ".[mcp]"`）。

```bash
# 1) 看 CLI 骨架（Python ≥3.11，无第三方依赖）
python -m xianling --help
python -m xianling rule --help

# 2) 回读真实工程为 JSON 样本（需要本机嘉立创EDA专业版 4.1.70+ 且客户端已启动）
python scripts/collect_sample.py --src "<工程.eprj3 或所在目录>" --out examples

# 3) 最小链路冒烟：open → 读 → 写一段线 → 回读 → save → 删除（可用仓库自带 555 板复现）
python scripts/smoke_minlink.py --src "examples/555/project/线灵555练习板.eprj3"

# 3b) 校验样本符合数据契约（需 pip install jsonschema）
python scripts/validate_samples.py

# 4) rule 已可用（示例）
python -m xianling rule examples/555/netlist.json --stackup jlc-2l-1.6 --currents '{"VCC":1.0}' -o out/rules.json
python -m xianling rule examples/netlist.json --stackup jlc-4l-7628 \
  --currents '{"VDD":1.0,"+5V0":2.0,"4G_PWR":1.5,"GPS_PWR":0.5,"VBAT":1.0,"VBUS":1.5}' -o out/rules-lanqiao.json
python -m unittest discover -s tests -v          # 258 项单测（test_rule / test_writeback / test_annotate / test_plan 27 / test_check 54 / test_route 46 / test_project 29 / test_reuse 19 / test_guards 15 / test_mcp 13）

# 4b) 把规则写回工程（先 --dry-run 预览，再写回；写前快照、失败回滚、写后回读校验）
python -m xianling rule examples/555/netlist.json --stackup jlc-2l-1.6 --currents '{"VCC":1.0}' \
  --write-back --project "<工程.eprj3>" --dry-run --report out/writeback-plan.json -o out/rules.json
python -m xianling rule examples/555/netlist.json --stackup jlc-2l-1.6 --currents '{"VCC":1.0}' \
  --write-back --project "<工程.eprj3>" --report out/writeback-report.json -o out/rules.json

# 4a1) 新建工程（正确流程模板：createProject → openProject → 等默认文档；不要手工移动工程目录）
lceda-pro open
lceda-pro invoke --session <S> --code-file scripts/new_project.js --args '{"friendlyName":"MyBoard","projectName":"my-board","description":"..."}'

# 4a2) 原理图标注：功能分区名 + 差分阻抗 / 布线优先级 / 禁布区 / 电路特殊提醒
python -m xianling annotate examples/usbhub/rules.json --spec examples/usbhub/annotate-spec.json \
  --netlist examples/usbhub/netlist.json -o examples/usbhub/annotations.json --emit-js annotate_sch.js

# 4c) A10 板厂阻抗计算器抽样对照（复现 docs/规则依据.md §5.1）
python scripts/compare_impedance.py --report out/a10-compare.json

# 4d) plan 施工规划图（W3 已可用；示例产物在 examples/usbhub/plan.json 与 examples/plan.json）
python -m xianling plan examples/usbhub/rules.json --board examples/usbhub/board.json \
  -o examples/usbhub/plan.json --emit-playbook examples/usbhub/playbook.json
python -m xianling plan examples/usbhub/rules.json --board examples/usbhub/board.json \
  -o out/plan.json --emit-playbook out/playbook.json --dry-run        # 只校验不写文件
python -m xianling plan examples/usbhub/rules.json --board examples/usbhub/board.json \
  -o out/plan_custom.json --phase-order clock,power,diff,analog,signal,ground
python -m xianling plan docs/evidence/rule-lanqiao-2026-12-30.json --board examples/board.json \
  -o examples/plan.json --emit-playbook examples/playbook.json
# 预期（usbhub）：plan: 20 nets / playbook: 86 ops / phases P0 power 4个 | P1 clock 2个 | P2 diff 10个 | P3 analog 0个 | P4 signal 3个 | P5 ground 1个
#   keepouts: KEEPOUT-XTAL-01=1, PLACE-DECAP-01=12, ROUTE-DIFF-01=5 / tips: 23 (INFO 13 / WARN 10 / FAIL 0)
#   channels: checked 18 (ok 18 / tight 0 / crowded 0) / via budget: 61 vias; layer changes: 41
#   steps: 63 (route 18 / via 41 / pour 3 / finish 1)

# 4e) route 辅助布线（W4 已可用）：先 --dry-run 看动作 → 真实落笔（--stop-after 中断）→ --resume 续跑 + 收尾门禁
#     路径覆盖示例 examples/555/paths.json（555 板手工微调路径：全 45° 折弯、只连焊盘中心、GND 走扇出过孔 + 底层整板铺铜）
python -m xianling route examples/555/plan.json --rules docs/evidence/rule-555-2026-12-30.json \
  --paths examples/555/paths.json --dry-run
python -m xianling route examples/555/plan.json --rules docs/evidence/rule-555-2026-12-30.json \
  --paths examples/555/paths.json --project "<555 临时副本.eprj3>" --stop-after 4 -o out/journal.json
python -m xianling route examples/555/plan.json --rules docs/evidence/rule-555-2026-12-30.json \
  --paths examples/555/paths.json --project "<555 临时副本.eprj3>" --resume \
  -o out/journal.json --check-out out/check.json
# 预期（真实 EDA，555 临时副本）：11 步全部 done（route 6 / via 3 / pour 1 / finish 1）；39 轮 ok / 0 失败 / 0 重试 / 0 回退；
#   final 35 线 / 3 过孔 / 1 铺铜，对账 39 id ↔ 39 id（切段豁免 0 / missing 0 / unexpected 0）；
#   gates: ratlines PASS(0) | drc PASS(0) | net_length NA | readback PASS | offline_check PASS(9/0/0/0) | manual TODO → OK；
#   --stop-after 4 退出码 3（INTERRUPTED），--resume 退出码 0（OK）
#   注：真实闭环前在临时副本做了两步基线整理（拆旧铜 38 线 + 4 过孔；修板框方向 R y=20→1100 使铺铜不被裁空），
#       见 docs/evidence/route-555-2027-01-01.json；不连 EDA（无 --project/--session）时为 sim 内存演练

# 4f) check 规则校验（W4 已可用）：四态输出 PASS / WARN / FAIL / UNKNOWN，缺数据报 UNKNOWN 不算通过
printf '[]\n' > out/drc_empty.json
python -m xianling check examples/555/board.json --rules docs/evidence/rule-555-2026-12-30.json \
  --drc out/drc_empty.json --min-severity WARN
# 预期（旧 555 板 38 线 / 4 孔）：overall WARN（PASS 8 / WARN 26 / FAIL 0 / UNKNOWN 0），26 条 ANGLE-01 全是旧布线 90° 直角（每条带 fix）→ 退出码 0
python -m xianling check docs/evidence/route-555-final-board-2027-01-01.json \
  --rules docs/evidence/rule-555-2026-12-30.json --drc out/drc_empty.json --json -o examples/555/check.json
# 预期（route 落笔后的最终板）：overall PASS（PASS 9 / WARN 0 / FAIL 0 / UNKNOWN 0）→ 退出码 0
# 退出码约定：FAIL → 1，UNKNOWN → 3，其余（PASS / WARN）→ 0；读取错误 → 2；非 WARN 时用 --min-severity FAIL 只看 FAIL
pip install -e ".[mcp]"                      # 可选依赖（mcp SDK 1.x/2.x 均可），不装不影响其它子命令
python -m xianling mcp --transport stdio      # MCP 服务（stdio）；或装入后直接 xianling-mcp
python scripts/mcp_e2e.py --report out/mcp_chain.json   # MCP 协议级实测 17 步（写回步需 EDA 已启动；--no-write 可跳过）

# 4g) 已有工程接续（W4.5）：找板 → 读板 → 复用同工程参照板的布局布线
python -m xianling boards --session <已打开的会话 id>            # 只读：列出板名 → 原理图/页/PCB 文档，标 [当前聚焦]（不切换文档）
python -m xianling boards "<工程.eprj2 或目录>" --json            # headless 临时打开，用完即关
python -m xianling snap --session <id> --board <板名> -o out/board.json --netlist out/netlist.json
python -m xianling snap --project "<工程.eprj2>" --pcb <PCB 名> -o out/board.json   # 不给 --board/--pcb → 当前聚焦板
python -m xianling reuse --project "<工程副本.eprj2>" --board <目标板> --from <参照板>          # dry-run：网表逐脚校验 + 打印移植计划
python -m xianling reuse --session <id> --board <目标板> --apply --report out/reuse.json        # 落笔：搬器件→建线/孔/铺铜→重建覆铜→save→门禁
# 预期（四层板.eprj2 实跑，目标「线灵梁山」PCB_1 ← 参照「梁山」PCB）：
#   网表逐脚 569 脚差异 0（133 网一致）→ 摆放 85/85 一致（R22/R23 镜像封装转 180° 修正）
#   → 落笔 1187 线 / 295 孔 / 16 铺铜（画布 1170 线，原生切段/合并）→ 保存 → 过孔集合一致、逐段相同 1152/1187
#   → 门禁 飞线 204 / DRC 607（参照板基线 204 / 611，同状态）
```

## 可运行案例（W5）

三个案例**全部离线可跑**（只需要 Python ≥3.11，不启动嘉立创EDA、不装任何第三方包）：输入在 `examples/cases/<case>/`，预期快照在 `examples/expected/<case>/`，细节见 [`examples/cases/README.md`](examples/cases/README.md)。

```bash
# 仓库根目录，一条命令：跑完 3 个案例 + 语义门禁 + 与预期 JSON 逐值比对
python examples/cases/run_cases.py
# 预期输出：3/3 个案例通过（case01 18/18、case02 11/11、case03 11/11 项断言）
# 可选：--report out/w5_cases.json 存机器可读报告；-k case02 只跑一个；--record 重录预期（维护用）
# 产物在 out/cases/<case>/
```

| 案例 | 验证什么 | 运行命令 | 预期结果 |
|---|---|---|---|
| [`case01_basic`](examples/cases/case01_basic/README.md) | 正例：全流程 `rule → plan → route → check`（官方 555 练习板） | `python examples/cases/run_cases.py -k case01_basic`（单步命令见案例 README） | rule 7 网（VCC→power 12mil/1A）；plan 11 步（6 route / 3 via / 1 pour / 1 finish）；route 离线演练（sim 后端）35 线 / 3 孔 / 1 铺铜 / 39 轮、账本对账 39↔39 OK；**check overall PASS（PASS 9 / WARN 0 / FAIL 0 / UNKNOWN 0）→ exit 0**，原生 DRC 0 违规 |
| [`case02_violation`](examples/cases/case02_violation/README.md) | 反例必报：① 3A 电源线压到 0.2mm ② 去耦电容远离 IC | `python examples/cases/run_cases.py -k case02_violation` | ① **exit 1 / overall FAIL**：`WIDTH-CURRENT-01`「7.874mil < 54mil」fix「加宽到 ≥54mil」+ `WIDTH-RULE-01`（2 条 FAIL）；② exit 0 / overall WARN：仅 `PLACE-DECAP-01`（C1 距 U1.1 电源脚 430.0mil > 150mil）fix「挪到 U1.1 电源脚 100mil 内」（1 条 WARN + 8 PASS） |
| [`case03_rework`](examples/cases/case03_rework/README.md) | 改线：改 OUT 走向，**先删后画 + 账本对账**；反面对照「不删就叠画」会被抓出 | `python examples/cases/run_cases.py -k case03_rework` | 正面：先删旧 3 段再画新 4 段，rounds 5（delete×1 + line×4）全 ok、账本 ledger 4 ↔ 画布 4；反面：`check board_overlap_raw.json` **exit 1 / overall FAIL** —— `OVERLAP-01` 2 条（共线重叠 70.0mil / 94.5mil，fix「先删后画」）+ `ANGLE-01` 2 条锐角，无 SPACING 噪声 |

> 诚实边界：`case01` 的 route 步走内置仿真后端（`backend=sim`，内存画布演练，输出与真实 EDA 闭环逐项同数：35 线 / 3 孔 / 1 铺铜 / 39 轮），其 `gates.drc` 为仿真占位（0 违规）**不代表真实 DRC**；真实判定来自最后一步 `check`——对真实落板后的最终板快照 `board_final.json` + 真实账本原生 DRC 记录 `journal_live_drc.json` 做校验。真实 EDA 落板闭环证据在 `docs/evidence/route-555-2027-01-01.json`。

## 仓库结构

```
xianling-eda/
├─ README.md                 # 本文件
├─ pyproject.toml            # 包定义（核心零第三方依赖；mcp 为可选依赖），入口 xianling / xianling-mcp
├─ .vscode/mcp.json          # 项目级 MCP 配置（VS Code + GitHub Copilot，servers 键）
├─ .cursor/mcp.json          # 项目级 MCP 配置（Cursor，mcpServers 键）
├─ .roo/mcp.json             # 项目级 MCP 配置（Roo Code，mcpServers 键）
├─ docs/
│  ├─ 立项书.md               # 定位 / 痛点 / 方案 / 边界 / 风险
│  ├─ 能力分配.md             # v2：网络类/叠层阻抗/施工规划图/MCP 到四个子命令的分配
│  ├─ 规则依据.md             # W2：rule_id 目录、叠层参数出处、载流/阻抗计算与限制
│  ├─ cli-notes.md           # 本机 CLI 实测笔记（版本绑定，含踩坑记录）
│  ├─ practice-555.md        # 官方 555 练习板：电路 / 网表 / BOM / 建板步骤 / 阶段 1 验收
│  ├─ schematic-sop.md      # 原理图标准 SOP：分区方框 + 整页重排 + 标注 + 验证门禁
│  ├─ pcb-routing-sop.md    # PCB 布线 SOP：四层差分 / 等长 / GND 缝合孔 / 验证门禁 / 踩坑
│  ├─ MCP.md                # W5：MCP 服务入口 / 7 tools / 3 resources / 写门禁 / 实测记录
│  ├─ compat.md             # W5：多模型兼容矩阵（同一版本 + 同一组样例，实测记录）
│  ├─ clients/              # W5：各客户端 MCP 接入教程（README 索引 + 12 篇，含实测状态）
│  ├─ devlog.md              # 开发日志（每日追加）
│  └─ evidence/              # 实跑证据（smoke 报告等）
├─ rules/                    # 规则数据：stackups.json（叠层库）/ constraints.json（规则目录）/ netclass.json（分类规则）/ impedance_refs.json（板厂对照抽样）/ plan_rules.json（W3 规划规则与常量）/ check_rules.json（W4 合规检查项 + 阈值，每条带 rule_id + source）
├─ schemas/                  # 数据契约：board / netlist / rules / plan（plan/0.2）/ playbook（playbook/0.1）/ journal（journal/0.2）/ check（check/0.1）
├─ tests/                    # 单测 258 项（test_rule / test_writeback / test_annotate / test_plan 27 / test_check 54 / test_route 46 / test_project 29 / test_reuse 19 / test_guards 15 / test_mcp 13）
├─ examples/                 # 真实板样本
│  ├─ *.json                 # 蓝桥杯板：board / netlist / drc + W3 plan.json / playbook.json
│  ├─ 555/                   # 官方 555 练习板（自建）：board / netlist / plan / playbook / paths（路径覆盖）/ journal（真实 EDA 落笔账本）/ check（最终板校验报告）+ project/ 工程本体
│  ├─ cases/                 # W5：3 个离线可运行案例（case01_basic / case02_violation / case03_rework）+ run_cases.py
│  ├─ expected/              # W5：案例预期快照 9 份（case01×5 / case02×2 / case03×2），run_cases.py 逐值比对
│  └─ usbhub/                # W2/W3 验收：四层 USB2.0 拓展坞（网表/规则/板快照/plan/playbook/布线产物/参考布线器/原理图标注）
├─ xianling/                 # 源码包：cli / rulegen / netclass / writeback / annotate / plan / eda（画布桥）/ journal（账本）/ route（执行器）/ check（校验）/ project / reuse / preflight（布局策略守卫）/ router_grid + router_neg（协商布线器）/ mcp_server（W5：MCP 层）
└─ scripts/
   ├─ smoke_minlink.py       # 最小链路冒烟（open→读→写→回读→save→删）
   ├─ collect_sample.py      # 只读回读真实工程为 JSON 样本
   ├─ validate_samples.py    # 用 schemas/ 校验 examples/ 样本（16/16）
   ├─ compare_impedance.py   # A10 板厂阻抗计算器抽样对照
   ├─ mcp_e2e.py             # W5：MCP 协议级实测 17 步（官方客户端 SDK × stdio 真实服务端）
   ├─ mcp_launch.py          # W5：跨客户端 MCP 启动器（不依赖 cwd/PYTHONPATH）
   ├─ check_client_configs.py # W5：按客户端配置原样握手验证（.vscode/.cursor/.roo 3/3）
   └─ compat_probe.py        # W5：多模型兼容探针（案例 + MCP → outputsSha256 摘要）
```

## 开发记录

- 2026-12-30：立项。仓库创建、许可证 Apache-2.0、README 与目标验收表。
- 2026-12-30：阶段 1 地基。立项书 / CLI 实测笔记 / 开发日志；最小链路冒烟脚本实跑 PASS；采到真实板样本（94 器件 / 713 走线 / 270 过孔 / 67 网络，含 7 条原生 DRC 违规）；5 份 JSON Schema 与 `xianling` CLI 骨架。
- 2026-12-30：**官方 555 练习板**（CLI 从零新建：7 器件 / 7 网络 / 38 走线 / 4 过孔，DRC 0 违规），并用它验收阶段 1：冒烟 PASS、样本采集 PASS、schema 校验 4/4（修复 `altLibs` 类型缺陷）。详见 `docs/practice-555.md`。
- 2026-12-30：**W2 `xianling rule` 核心**：叠层库（2 层、4 层 7628、4 层 3313，均带出处）、网络类自动识别、IPC-2221 载流线宽、差分阻抗初值（USB 90Ω / 100Ω）、`rules.json` 输出；反例（0.1mm）必报。详见 `docs/规则依据.md`。
- 2026-12-30：**W2 收尾**：①`--write-back` 写回工程（网络类 / Track·Via·Spacing 规则条目 / 差分对与全局差分规则；`--dry-run` 预览、写前快照、失败快照回滚、写后回读校验；555 副本实跑 13/13 通过、重开持久化、幂等重跑、失败回滚四份证据）；②A10 板厂计算器抽样对照 3 组（线宽偏差 +5.8%~+14.7%，系统性偏宽，原因与使用口径写入 `docs/规则依据.md` §5.1）；单测 36 项全过。详见 `docs/cli-notes.md` §15。
- 2026-12-31：**W2 实操验收**：新建四层 USB2.0 拓展坞工程（原理图 29 器件/20 网络），用 `xianling rule` 规则（`jlc-4l-3313`，USB 90Ω、`+5V` 1A）驱动自写参考布线器（非 EDA 自动布线）完成布线，再用 `--write-back` 把 6 网络类/5 差分对/8 条规则写回工程（回读 32/32）；原生 DRC **0 违规**、飞线 **0**、差分对长度差 ≤7.5mil（重开工程复检一致）。产物与复现见 `examples/usbhub/README.md`、证据见 `docs/evidence/pcb-usbhub-route-2026-12-31.json`。
- 2027-01-01：**USB 拓展坞 PCB 重布线 v3**：按两份 skill 规范改掉 6 张截图错线 —— 5 对差分同层 5.8/6.2mil 紧耦合（pitch 12、45° 收拢/展开）、7 处 45° 蛇形等长（五对差 0.006~1.922mil）、GND 缝合孔 110 个（板边环 + 4mm 网格 + 回流孔）、VBUS_IN 绕开 USB1 定位槽孔（2 过孔 + Bottom 短跳）；`pcb_Drc.check` passed:true details:[]、飞线 0、回读 245 线/159 过孔/3 铺铜复核 0 违规。沉淀 `docs/pcb-routing-sop.md` 并写入 `AGENTS.md`；证据 `docs/evidence/pcb-usbhub-route-v3-2027-01-01.json` + 两张 PNG。
- 2027-01-01：**W3 `xianling plan` 施工规划图**：新增 `xianling/plan.py` + `rules/plan_rules.json`（PHASE-ORDER / LAYER-PLAN / KEEPOUT-XTAL / KEEPOUT-IND / PLACE-DECAP / ROUTE-DIFF / FANOUT / CHANNEL-EST / VIA-BUDGET / DATA-APPROX / CHECK-GATE，每条带 rule_id + source）、`schemas/plan.schema.json` 升到 `plan/0.2`、新增 `schemas/playbook.schema.json`；`build_plan` 输出 phases / layer_plan / keepouts / tips / channels / via_budget / layer_changes / steps，`build_playbook` 展开为 4 条命令白名单的可 dry-run 指令。USB 拓展坞实跑：20 网络、63 步（route 18 / via 41 / pour 3 / finish 1）、86 条 playbook 指令、keepouts 18 条（XTAL 1 / DECAP 12 / DIFF 5）、tips 23 条（INFO 13 / WARN 10 / FAIL 0）、channels 18 项全 ok、via_budget 61；两跑逐字节一致（LF）、`--dry-run` 不写文件、`--phase-order` 自定义生效、非法顺序 exit 1。人工审阅迭代 6 轮并回写规则（换层建议不再挑电源网络；平面主电源不拉跨板顶层长线，改由 IN2 平面 + 逐焊盘扇出；GND 扇出补齐；去耦 WARN 附注；DATA-APPROX-01 标出旧快照名义坐标；文案数值全部取自规则表）。示例板同步：`examples/usbhub/plan.json`、`examples/plan.json`（蓝桥杯 67 网络，L1/L2 去铜 + X1 禁走异网）与 playbook；`validate_samples.py` 9/9；单测 82 项（新增 `tests/test_plan.py` 27 项）全过。证据 `docs/evidence/plan-usbhub-2027-01-01.json`。
- 2027-01-01：**W4 `xianling route` + `xianling check`**：新增 `xianling/eda.py`（lceda-pro CLI 画布桥：单动作 create_line / create_via / create_pour / delete / save + 动作前后快照 + 磁盘落盘屏障）、`xianling/journal.py`（`journal/0.2`：按 primitiveId 集合对账、同网切段 resplit 豁免、异网改写 collision 必回退、铜长/覆盖回读）、`xianling/route.py`（按 plan 逐段落笔、**一次一类动作**、先删后画、单动作失败回退重试、超次数整步回滚不留半截铜、`--stop-after N` 中断 + `--resume` 核对画布/账本一致后续跑、禁布区矩形外扩 + 45° 倒角绕行、`--paths` 落板级路径覆盖、收尾门禁 飞线=0 / 原生 DRC=0 / 官方等长 / 账本回读 / 离线合规 / 人工目检 TODO，状态 PASS/FAIL/UNKNOWN/NA 不静默跳过；sim 内存画布演练 + `--project`/`--session` 真实 EDA 双后端）、`xianling/check.py` + `rules/check_rules.json`（`check/0.1`：DATA-GEOM-01 / DRC-NATIVE-01 / WIDTH-CURRENT-01 / WIDTH-RULE-01 / SPACING-01 / ANGLE-01 直角 WARN 锐角 FAIL / DANGLING-01 / OVERLAP-01 / DIFF-IMP-01 / KEEPOUT-XTAL-01 / KEEPOUT-IND-01 / PLACE-DECAP-01，FAIL/WARN 必带 fix + objects；四态 PASS/WARN/FAIL/UNKNOWN，退出码 FAIL 1 / UNKNOWN 3 / 其余 0）；`schemas/journal.schema.json` 升 `journal/0.2`、新增 `schemas/check.schema.json`。**555 板真实 EDA 闭环**（lceda-pro 4.1.148，临时副本）：基线整理（拆旧铜 38 线+4 孔；修板框方向 `['R',280,20,...]`→`['R',280,1100,...]`，否则铺铜被板框裁空为 0 填充）→ `--stop-after 4` exit 3 中断（20 轮 / 20 线，对账 20↔20）→ `--resume` 续跑 exit 0（11 步全部 done、39 轮全 ok、0 重试 0 回退、35 线 3 过孔 1 铺铜、对账 39↔39、gates ratlines PASS(0) / drc PASS(0) / net_length NA / readback PASS / offline_check PASS(9/0/0/0) / manual TODO）；`check` 四态与负例：最终板 PASS、VCC 12→6mil FAIL（fix ≥12mil）、DRC 违规 FAIL、LEDA 45°→90° 直角 WARN、旧 555 板 26 条直角 WARN、缺 `--drc` UNKNOWN exit 3。真实运行中修掉两处：`LED1` 被 `KEEPOUT-IND-01` 误当电感（位号收紧为 `^L\d`）；`first_outline_ok` 接受 EasyEDA 矩形板框 `['R',x,y,w,h,0,0]`（铺铜直接用板框多边形）。示例同步：`examples/555/{plan,playbook,paths,journal,check}.json`；`scripts/validate_samples.py` 13/13；单测 **182 项**（新增 `tests/test_check.py` 54 项、`tests/test_route.py` 46 项）全过。证据 `docs/evidence/route-555-2027-01-01.json`、`check-555-negative-2027-01-01.json`、`route-555-journal-2027-01-01.json`、`route-555-partial-journal-2027-01-01.json`、`route-555-final-board-2027-01-01.json`。
- 2027-01-02：**线灵17省赛 布局+部分布线**（用户打开的 GUI 会话落盘）：173 件（顶层 151/底层 22 去耦）0 重叠布局 + 规则 153 条 + 硬障碍顺序布线 + 拆除重布局部搜索 → 4159 线/530 孔、MST 连接 419/460（91.1%）、118/153 网全通，EDA 飞线 41 与离线一致；原生 DRC 88 = 78 未连通 + 10 板框间距（CN3..CN6/DC1 贴边过近），无铜-铜间距违规；check FAIL 明细为 analog/clock 20mil 间距 2342、悬空桩端 52、电感引脚接入走廊 15（check 未豁免）等；同步修 `NetRouter._emit` 跨层前缀丢孔、`check` OVAL 跑道形与焊盘按层过滤（258 tests OK）；证据 `docs/evidence/route-17sheng-2027-01-02.json`。详见 `docs/devlog.md`。
- 2027-01-02：**线灵17省赛 v3（按用户 3D 反馈重排布局 + GND 改铺铜/缝合孔）**：重排 173 件全顶层（单面，旋转 162/9/1/1，3D 本体重叠 0、出板 0）、GND 退出布线改 **双面 GND 铺铜 + 136 个缝合过孔 + 7 个孤立焊盘短引线**；布线 `v3_rip2` 子集拆阻重布接受 26 次 → 非 GND 连接 **315/347=90.8%**（32 条未通）；板终态 **4501 线/569 孔/2 铺铜**，原生 DRC 113 = GND 未连通 51 + 非 GND 未连通 62、间距违规 0、板框间距已消除；check FAIL 明细 SPACING-01 1371 全为 20mil 模拟/时钟规则；期间用户 GUI 会话渲染进程 OOM 退出，改无头会话收尾；证据 `docs/evidence/route-17sheng-v3-2027-01-02.json`。
- 后续进度见 `docs/devlog.md`（每日追加）。
- 2027-01-02：**W5 案例 + 多模型 + 文档 + MCP 层**：① **3 个离线案例**（`examples/cases/`）：`case01_basic` 正例全流程（rule 7 网 → plan 11 步 → route sim 35 线/3 孔/1 铺铜/39 轮对账 39↔39 → check PASS 9/0/0/0）、`case02_violation` 反例必报（`board_thin_vcc.json` VCC 0.2mm + 3A 规则 → exit 1 / FAIL 2 条 `WIDTH-CURRENT-01`「7.874mil < 54mil」+`WIDTH-RULE-01`；合成 `board_decap_far.json` → WARN 1 条 `PLACE-DECAP-01` fix「挪到 U1.1 电源脚 100mil 内」）、`case03_rework` 改线先删后画（基线旧 OUT 3 段 → 删 3 画 4、rounds 5、ledger 4↔canvas 4；反面 `board_overlap_raw.json` 叠画 → exit 1 FAIL 4 条 `OVERLAP-01` 70.0/94.5mil + `ANGLE-01`）；`run_cases.py` 两层断言（语义门禁 + 与 `examples/expected/` 9 份快照逐值比对）→ **3/3 案例、40/40 断言**，证据 `docs/evidence/w5-cases-2027-01-02.json`；② **独立 MCP 层** `xianling/mcp_server.py` + `xianling-mcp` 入口（7 tools：`xianling_read_board / classify_nets / rule / apply_rules / plan / check / route`；3 resources：`xianling://stackups / constraints / netclass-rules`；写门禁 `confirm=true` 且 `dry_run=false`；mcp SDK 2.x `MCPServer` 与 1.x `FastMCP` 双兼容）；`scripts/mcp_e2e.py` 协议级实测 **17/17 步、46/46 断言**（含 555 临时副本 `apply_rules` 真写回回读 13/13、原生 DRC 0），证据 `docs/evidence/mcp-chain-2027-01-02.json`，文档 `docs/MCP.md`；③ **多模型兼容** `scripts/compat_probe.py` + `docs/compat.md`：`DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2` 实测 PASS（3/3 案例 40/40、MCP 17/17 步 46/46，`outputsSha256=sha256:30cb5f2128a81a2abc5abc4b778f6038bdfb419af26caac6e04c85b665cb8194`，两次运行一致），证据 `docs/evidence/compat-deepseek-v4.1-flash-2027-01-02.json`；其余模型未测如实标注；④ 单测 **258 项**（新增 `tests/test_mcp.py` 13 项）全过、`validate_samples.py` **16/16**（补 3 份案例 check 预期）；README 补安装/命令/案例/限制，验收表 A6/A7/A8/A12 填状态与证据（A12 如实标「协议级；Claude Code / Cursor 界面未实测」）。
- 2027-01-01：**W4.5 已有工程接续（找板 / 读板 / 复用）**：产品要「用户已经建好工程」的场景（不必从零 `pcb.outline.set` + `import_changes`）。新增 `xianling/project.py`（`locate_project`：工程文件/目录/下一层目录归一；`normalize_listing`：工程树整理，板 uuid 仅当前板可补、游离 PCB 不冒充板；`select_board`：`--board`/`--pcb` 精确→唯一子串，两者须同板，都不给取当前聚焦板，多板无聚焦报错列候选；`listing_text`）；`xianling/eda.py` 新增 `JS_INFO`（轮询等工程树 `data` 加载、`getAllPcbsInfo`/`getCurrentPcbInfo`/`getCurrentBoardInfo`）、`probe_listing` / `open_project(board=,pcb=)` / `attach(board=,pcb=)` / `switch_to` / `component_ids` / `read_pours` / `create_lines_batch` / `create_vias_batch` / `create_pours_batch` / `move_components`；`JS_NETLIST` 兼容切板后 `getNetlist()` 返回数组（取当前板那份）；`xianling snap` 输出加 `boardName`/`project.uuid`/`pcbs`（`vias` 键 `diameter` 与 schema 对齐，**去掉**了旧 `pours`/`regionCount`，schema 放宽 `boardName` 与 `vias.type` 非必需）；新增 `xianling/reuse.py` + `xianling reuse`（网表逐脚比对 → 摆件回读按 (x,y,net) 焊盘集比对 + 镜像封装自动转 180° → 批量建线/孔/铺铜 + 重建覆铜 → `save` → 铜几何比对（逐段/逐网总长/过孔集合/双向覆盖）+ 飞线/DRC 门禁；默认 dry-run，`--apply` 才写，目标板已有铜未 `--clean` 拒绝）；单测 **230 项**（新增 `tests/test_project.py` 29 + `tests/test_reuse.py` 19）全过、`validate_samples.py` 13/13。**真实工程实跑**（`四层板.eprj2`，在用户会话内落盘）：`boards` 识别 2 块板并标「线灵梁山」为当前聚焦；发现同工程「梁山」与「线灵梁山」网表逐脚一致（85 器件 / 569 脚 / 133 网，0 差异）且「梁山」已有 1187 线 / 295 孔 / 16 铺铜 → `reuse --apply` 移植到 PCB_1：摆放 85/85 一致、落笔 1187 线/295 孔/16 铺铜（画布 1170 线 / 295 孔 / 16 铺铜）、过孔集合一致、逐段相同 1152/1187、6 个网络因原生吸附有 ≤4.7mil 偏差、飞线 204 / DRC 607 = 参照板基线（204 / 611，**「梁山」本身也未过检，复用后同状态**）；证据 `docs/evidence/reuse-liangshan-live-2027-01-01.json`、`reuse-liangshan-final-gates.json`、`reuse-liangshan-ref-baseline-2027-01-01.json`；踩坑记入 `docs/cli-notes.md` §17。

- 2027-01-02（W5 续）：**客户端接入**：新增跨客户端启动器 `scripts/mcp_launch.py`（不依赖 `cwd`/`PYTHONPATH`）、3 份项目级 MCP 配置（`.vscode/mcp.json` / `.cursor/mcp.json` / `.roo/mcp.json`）、`scripts/check_client_configs.py`（按配置原样拉起 → `initialize` / `tools 7` / `tools/call classify_nets`，**3/3 通过**，证据 `docs/evidence/client-configs-2027-01-02.json`）与 `docs/clients/`（总览 + 12 篇逐客户端教程：WorkBuddy / VS Code + GitHub Copilot / Cursor / Cline / Roo Code / Continue / Cherry Studio / Chatbox / LobeChat / Codex CLI / Gemini CLI / Zed；界面内未实测的一律标「未实测」）；本机 `~/.workbuddy/mcp.json` 写入 `xianling` 并按配置原样握手通过（保留原有 `chatcut`）。

## 许可证

[Apache-2.0](LICENSE)
