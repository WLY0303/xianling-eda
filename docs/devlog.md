# 线灵 · 开发日志

> 每天至少追加一条：今天做了什么 / 卡在哪 / 明天做什么。

## 2026-12-30（立项日）

**已完成**
- 赛事与赛道确认：嘉立创EDA AI 驱动硬件开发工具生态热身赛 · 工具生态赛道（报名 12/3–2/12，公示 3/1–3/8）。
- 项目立项：**线灵 XianLing** —— 嘉立创EDA 的「布线决策层」，三条子命令 `rule / plan / route` + `check`。
- 新建 GitHub 公开仓库 <https://github.com/WLY0303/xianling-eda>（Apache-2.0），README + 目标验收表 A1–A8 已推送（commit `283fbe2`）。
- 环境核实：客户端 **4.1.148.7025a4ca**，`doctor` 返回 `connected:true / versionMatch:true`，运行模式 `HALF_OFFLINE`。
- 本机跑通**最小链路**并写入 `docs/cli-notes.md`：
  1. `open --path <工程.eprj3> --headless true` → sessionId（约 0.6s）
  2. 画布 API 前置：`openDocument → activateDocument → waitForDocumentReady`
  3. `pcb_PrimitiveLine.create` 画一段线 → `getAll()` 回读找到该 id → `delete([id])` 后回到 713 段
  4. 确认**写入不自动落盘**，必须 `pcb_Document.save()`；确认**删除是写墓碑**，id 仍在文件里
- 产出 `scripts/smoke_minlink.py`（最小链路冒烟脚本，一条命令复现上述 1–4 步），已实跑通过，报告存 `docs/evidence/smoke-2026-12-30.json`：
  - `工程=17V2_EDA  PCB=['PCB','PCB_1']` → 激活后 713 段 → 落笔 `7b01d217fbbb45fd` 后 714 段、回读命中 → save 后磁盘出现该 id → 删除后回到 713 段、回读不在 → 会话已关闭。

**卡在哪 / 风险**
- 画布 API 必须先打开并激活文档，否则 `getAll()` 抛 `Cannot read properties of null` —— 已定位，已写进笔记。
- 交点原生切段 + 墓碑删除 → 账本只能按 `primitiveId` 集合对账（已定纪律）。

**明天**
- 采集真实板样本到 `examples/`（components / lines / vias / outline / netlist 回读 JSON）
- 定 `schemas/` 五份 JSON Schema 与 `pyproject.toml`，CLI 骨架 `xianling --help` 立起来

## 2026-12-30（阶段 1 续）

**已完成**
- 采真实板样本（只读、临时副本）→ `examples/`：`board.json`（94 器件 / 713 走线 / 270 过孔 / 1 板框 / 67 网络）、`netlist.json`（157KB 网表解析）、`drc.json`（2 组 7 条原生 DRC 违规）。工具：`scripts/collect_sample.py`。
- 5 份数据契约落地 `schemas/`：board / netlist / rules / plan / journal。
- `pyproject.toml` + `xianling/` 包：`python -m xianling --help` 可跑，`rule/plan/route/check` 四子命令为骨架（退出码 2 提示计划阶段）。
- 补测并记录：45° 走线可创建；**相交会重切段并改写 primitiveId**（713→714→715→720，A/B/C 三个 id 全消失）→ 账本必须支持"切段豁免"。
- 探明并写入 `cli-notes.md` §9：器件（焊盘带 net）、过孔、板框（Polygon 返回对象）、网表（JSON 字符串、无 nets 字段）、DRC（分组树、7 条违规、~10s）。

**卡在哪 / 风险**
- 网表没有 `nets` 字段，网络→引脚要靠器件焊盘 `getState_Pads()` 汇总；`designRule` 结构还没细看（W2 要用）。

**明天**
- 设计规则表 `rules/constraints.json`（每条带 rule_id + source）与 `xianling rule` 的判定链（W2 开始）。
