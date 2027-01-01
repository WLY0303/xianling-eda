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

## 2026-12-30（官方 555 练习板 + 阶段 1 验收）

**已完成**
- 用 CLI 从零新建 `线灵555练习板`（`createProject` → 原理图放 7 个器件并画 7 个网络 → `importChanges` 导入 PCB → 布局 → 板框 1120×1080mil → 顶层走线 + 底层 GND 汇流 + 4 过孔 → `save`），原生 DRC **0 违规**。
  - 器件：NE555PE4(DIP-8, C2859604) + R1 1k(C21190) + R2 47k(C25819) + R3 470R(C227500) + C1 10uF(C396737) + C2 100nF(C342974) + LED1(C9900008041)。
  - 网表 7 网络：VCC / DIS / THRES / CONT / OUT / LEDA / GND，与设计一致（Protel2 回读核对）。
- 用这块新板验收阶段 1：
  - `smoke_minlink.py` **PASS**：38→39→38 段，save 落盘、删除回读消失；报告 `docs/evidence/smoke-555-2026-12-30.json`。
  - `collect_sample.py` **PASS** → `examples/555/`：7 器件 / 38 线 / 4 过孔 / 1 板框 / 7 网络 / DRC 0 违规；工程本体复制到 `examples/555/project/`。
  - `scripts/validate_samples.py`：4/4 通过。
- **发现并修复数据契约缺陷**：`netlist.schema.json` 的 `altLibs` 写成 `array`，实测 4.1.148 两块板都返回 `{}` → 放宽为 `["array","object"]`。
- 新增 `docs/practice-555.md`（电路/网表/BOM/建板步骤/踩坑/验收结果）与 `scripts/validate_samples.py`。
- `cli-notes.md` 新增 §10「从零建工程」，补全 5 个待验证项（过孔创建、save 后一致性等已打勾）。

**卡在哪 / 风险**
- `setState_Designator` 不落盘、原理图页 uuid 与 Schematic uuid 混用导致放置失败、同侧引脚共线短路 —— 三个坑都已在笔记里写明，写 `route` 时要固化成代码约束。
- 网表 `designRule` 结构仍未细看（W2 规则引擎要用）。

**明天**
- 进入阶段 2：`rules/constraints.json` 规则表（每条 rule_id + 来源）与 `xianling rule` 判定链；先看 555 板与蓝桥杯板的 `designRule`。

## 2026-12-30（返工：555 板按 jlc-pcb-layout 规范入框 + 45° 重布）

**已完成**
- 原理图：7 器件重排进 A4 图框（x∈[0,1170], y∈[0,825]），删旧线重画 11 条正交折线 + 6 个电源/地符号；Protel2 网表核对 7 网络一致。
- PCB：重画板框 `['R',420,880,765,745,0,0]`（x∈[420,1185], y∈[135,880]）；7 器件重排全部入框（外框距板边 ≥45mil，courtyard ≥25mil，重心偏移 <5%）；删旧 38 段直角走线 + 4 过孔，重布 44 段 + 4 过孔（顶层信号 + 底层 VCC/GND 汇流，全部 45° 倒角，信号 10mil / 电源 12mil）。
- 校验：原生 DRC **0 违规**、飞线 **0**；`jlc-pcb-layout/scripts/check.py --gate` **FAIL 0 / WARN 0**（UNKNOWN 2：无基准点/无高度；INFO 1：丝印未判定）。
- 证据：`docs/evidence/pcb-555-rewrite-snapshot-2026-12-30.json`、`docs/evidence/pcb-555-rewrite-check-2026-12-30.json`；`docs/practice-555.md` §5、`docs/cli-notes.md` §12 已补。

**新踩的坑（已写进 cli-notes §12）**
- 板框 R 矩形的 (x,y) 是上边沿、向 −y 延伸 → 原板框覆盖 y∈[-1060,20]，整板出框。
- API 写入后飞线缓存不刷新，DRC 会报假 `Connection Error (GND)`；`startCalculatingRatline()` 后 `getRatlines().total===0` 再 DRC 才准。
- `Device to Device` 按器件外框算（DIP-8 半高约 232mil），比焊盘范围大得多。
- 共线首尾相接的线会被原生合并；check.py 的直角判据会把 135° 急转（V 字）也当 ≤90° 抓，拐弯一律 45° 倒角。

**下一步**
- 回到阶段 2（W2）：`xianling rule` 规则表与判定链。

## 2026-12-30 铺铜与缝合孔（GND 顶层 + 底层）

- 顶层 `GND_TOP` / 底层 `GND_BOTTOM` 两块实心铺铜（`x∈[425,1180], y∈[140,875]`，板框内缩 5mil，不保留孤岛，优先级 0，线宽 10mil），`rebuildAllCopperRegions()` 重建成功（顶层 13 块 / 底层 5 块填充）。
- 新增 16 个 GND 缝合孔（12/26mil，板边 + 右侧空地，均经安全扫描避开异网走线与器件外框），GND 过孔合计 20 个。
- 校验：原生 DRC **0 违规**、飞线 **0**；skill `check.py` **FAIL 0 / WARN 0**（UNKNOWN 2 / INFO 1 同前）。
- 证据：`docs/evidence/pcb-555-pour-snapshot-2026-12-30.json`、`docs/evidence/pcb-555-pour-check-2026-12-30.json`；`docs/practice-555.md` §5.6、`docs/cli-notes.md` §13 已补。

**补充（同日）**：按用户要求 GND 不走线——删除 12 段 GND 走线（顶层短线 4 + 底层汇流 8），仅保留 20 个 GND 过孔 + 两层铺铜连接；重建铺铜后 飞线 0 / DRC 0 / check.py FAIL 0，证据与文档已同步。

## 2026-12-30 W2 `xianling rule` 核心落地

- 新增 `rules/stackups.json`（3 档叠层，均 verified）：`jlc-2l-1.6`、`jlc-4l-7628`、`jlc-4l-3313`，参数来自 JLCPCB 官方阻抗页/层压页与官方回复（出处见 `docs/规则依据.md` §2）。
- 新增 `rules/constraints.json`（rule_id 目录：IPC-2221 外层/内层、工艺下限、过孔、3W、微带/带状线差分公式、接口阻抗表）与 `rules/netclass.json`（命名/引脚/差分后缀识别规则）。
- 新增 `xianling/netclass.py`（网络类识别：power/ground/diff/clock/analog/signal/other，带 `class_reason` 与置信度，支持 `--override`）。
- 新增 `xianling/rulegen.py`：IPC-2221 载流线宽（显式电流时 0.5→6、1→12、3→54mil 严格单调；低于工艺下限/超上限报错）、差分阻抗初值（微带公式二分求 W，gap 优先 6mil，回算误差 ≤5%）、`build_rules()` 输出 schema 合规的 rules.json。
- `xianling rule` 子命令可用（`--stackup/--currents/--targets/--override/--widths`）；`--write-back` 仅留参数，写回待接入。
- 实跑：555 板（`jlc-2l-1.6`，VCC 1A→12mil）与蓝桥杯板（`jlc-4l-7628`：USB_DP/DN 10.3/6.0mil 90Ω、OSC_IN/OUT 6/12mil、+5V0 2A→31mil）；反例 0.1mm exit 1。证据 `docs/evidence/rule-*`。
- 单测 `tests/test_rule.py` 16 项全过；README A1/A2/A9 标 ☑、A10 标 ◐（板厂计算器对照待补）。

## 2026-12-30 W2 收尾：`--write-back` 写回工程 + A10 板厂对照

**规则写回（`xianling/writeback.py` + `xianling/cli.py`）**
- `xianling rule ... --write-back --project <.eprj3> [--dry-run] [--report PATH] [--cli PATH]`：先出写回计划（纯函数、确定性），`--dry-run` 只打印不改工程；真写回走 lceda-pro 临时 headless 会话。
- 写回内容：Track 规则条目 `XL_W_<W>mil`（min=default=W）、Via Size 规则 `XL_VIA_<孔>_<径>`、Safe Spacing 规则 `XL_SP_<S>mil`（仅 Track↔Track 列，3W/差分线距时建）、网络类 `XL_<CLASS>`（类内线宽/过孔/间距不同则按 `XL_<CLASS>_<W>mil` 拆分）、差分对 `createDifferentialPair`（正负端取 `differential.role`）+ 全局差分规则改写；`netRules` 的类条目与全部 `sub` 条目写同一套字段。
- 安全：写前快照（规则配置 + netRules + 网络类 + 差分对）→ 应用 → 保存 → 回读校验（13 项逐项核对）→ 连通/DRC 信息项；失败按快照恢复并保存（**实测命令组回滚不覆盖 `pcb_Drc` 写操作**，所以不用 `rollbackCommandGroup`）。
- 实跑（555 工程副本，VCC 1A）：写回 3 网络类 + 4 规则条目，回读校验 **13/13 通过**，飞线 0 / DRC 0；重开工程再回读仍 **13/13**（落盘持久化）；重复写回幂等（同名类 replaced）；注入非法差分对触发失败 → 回滚后重开确认回到基线（类 0、规则仅原始 3 条、DRC 0）。证据 `docs/evidence/writeback-555-*.json`、`writeback-rollback-2026-12-30.json`。
- `rules.json` 的 `differential` 增加 `role`（p/n）与 `peer`，写回时用于定差分对正负端；schema 同步。

**A10 板厂计算器对照**
- 新增 `rules/impedance_refs.json`（3 组可溯源抽样：7628 90Ω@5mil=8.31mil、3313 90Ω@5mil=5.10mil、3313 100Ω@5mil=3.82mil，均为嘉立创阻抗计算神器(新)公开结果）与 `scripts/compare_impedance.py`。
- 结果：本公式线宽偏差 **+5.8% ~ +14.7%（平均 11.6%）**，方向一致偏宽；原因是公式未计阻焊层（JLC 参数 C1=1.2/C2=0.6/C3=1.2mil、CEr=3.8）与蚀刻梯形（W2=W1-0.5mil）。同一线宽下本公式回算阻抗偏高 2.7~6.0Ω。已写入 `docs/规则依据.md` §5.1，并保留“投板前板厂复核”口径；单测 `TestBoardHouseCompare` 约束偏差 <20% 且方向偏宽。证据 `docs/evidence/a10-impedance-compare-2026-12-30.json`。

**测试与文档**
- 新增 `tests/test_writeback.py`（计划/命名/差分极性/多对告警/回读校验 9 种失败注入/CLI dry-run 与错误码）+ `TestBoardHouseCompare`，合计 **36 项单测全过**。
- 文档：`docs/规则依据.md` §5.1/§7/§8、`docs/cli-notes.md` §15（写回 API、规则名来源、落盘形态、命令组回滚不覆盖、重开校验）、README A10 ☑ 与用法/结构/记录。

**下一步**：W3 `xianling plan`（phases / keepouts / tips，确定性输出与 playbook）。

## 2026-12-31 W2 完成度实操验收：四层 USB2.0 拓展坞（1×USB-C + 4×USB-A）

**目标**：不调 EDA 自动布线，用 W2 `xianling rule` 的输出指导一块新板从原理图到 PCB 的落地，检验规则是否可执行、可写回、可过 DRC。

**工程**：`D:/电气应用软件/PCB/线灵555练习板/线灵USB拓展坞/线灵USB拓展坞.eprj3`（CLI 从零新建：原理图 29 器件 / 118 条网络短线 + Protel2 网表 20 网络；PCB 板框 2450×1170mil 四层，`TOP` 走线、`IN1` GND 平面、`IN2` +5V 平面、`BOT` GND 铺铜）。网表/规则/布线产物归档在 `examples/usbhub/`。

**W2 规则 → 板子**
- `jlc-4l-3313`、`+5V` 1A、USB 90Ω：20 网络 → power 4 / ground 1 / diff 10 / clock 2 / signal 3；+5V 12mil、VBUS/VDD 10mil、GND 10mil、信号 6mil、时钟 6mil；USB 差分 5.8mil / 6.0mil（回算 89.6Ω）；电源过孔 16/28mil、其余 12/24mil。证据 `docs/evidence/rule-usbhub-2026-12-31.json`。
- `--write-back` 实写回工程：6 网络类（`XL_POWER_10mil` / `XL_POWER_12mil` / `XL_GROUND` / `XL_DIFF` / `XL_CLOCK` / `XL_SIGNAL`）、5 差分对、Track 4 / Via 2 / Spacing 2 规则；回读校验 **32/32**、飞线 0。证据 `docs/evidence/writeback-usbhub-2026-12-31.json`。
- 自写参考布线器（`examples/usbhub/tools/route_hub.js`，Node 无依赖，网格 A*，非产品功能）：按规则线宽/过孔/间距布线并给 GND/+5V SMD 扇出 43 个过孔；5 对差分 P 端加蛇形等长；结果 285 段 / 59 过孔 / 0 失败。独立校验器 `check_route.py`：间距违规 0、连通问题 0、P-N 最小铜距 6.7mil、5 对长度差 0~7.5mil。
- EDA 端回读：287 走线（2 段被 EDA 合并/拆分）、59 过孔、3 铺铜；`pcb_Drc.check(true,false,true)` 在 W2 规则写回后仍 **0 违规**（含 differentialPair 等长 ≤10mil 容差）、飞线 **0**；保存后关闭并重开工程复检一致。证据 `docs/evidence/pcb-usbhub-route-2026-12-31.json`、2D 图 `pcb-usbhub-2d-2026-12-31.png`、预览 `pcb-usbhub-preview-2026-12-31.png`。

**踩坑（都已固化成布线器约束）**
- 焊盘归属不能用"最近器件中心"，要用 pad id 前缀匹配器件 id（旋转后器件移位会错配）。
- 旋转器件（USB-C rot90、USB-A rot180、R rot90）焊盘 w/h 必须交换；槽孔焊盘的 EDA Slot Region 比焊盘外形约大 14mil、还要求 11.8mil 间距 → 额外扩 20mil 避让，否则 CC1 从 USB-C 右侧下穿会撞槽区。
- EDA 免费工艺 Safe Spacing 是 6mil（不是 0.6mil）→ 布线器净距取 `max(W2 spacing, 6.0)`；若取 6.5 会把差分间距从 6.0 顶到 6.5，P-N 铜距变 9.2mil 反而偏离 90Ω；最终取 6.0 并靠 +0.5mil 安全裕量保 DRC。
- USB-C 焊盘列（A5..B5，间距 7.9mil）放不下 5.8mil 线 + 6mil 间距，只能从焊盘左/右端头或内排逃逸；`VBUS_IN` 先布时若沿 x≈2165 纵穿会把整列逃生口封死 → 加禁区 `x>=2142, y∈[662,820]` 逼它走 x≈2140 外侧，空出 2175 走廊。
- 差分对写回后 EDA 会检查长度容差（默认 ≤10mil，报 `Differential Pair Error`），布线器每布完一对 DN 就对 P 端直段做 3~4 段小蛇形（优先小深度、h 取 2.5mil 网格整数倍）补到差 ≤7.5mil 再布下一对；`toleranceUnit=mm` 的 errData 值实际是 0.1mil 单位。
- 无头会话占用工程时 `--write-back` 会报"PCB 文档未就绪"（临时会话打不开已被打开的工程）→ 先 `lceda-pro session close --session <id> --destroy true` 再写回；无头 3D RayTracer 导出会超时，只出 2D 渲染。

**下一步**：W3 `xianling plan`（把这次的布线顺序/层分配/禁区经验产品化为 `plan.json` + playbook）。

**2026-12-31 三行日报**
- 今天做了什么：新建四层 USB2.0 拓展坞（1×USB-C + 4×USB-A）工程，用 W2 `xianling rule` 产出规则并 `--write-back` 写回（回读 32/32），再用自写参考布线器（非 EDA 自动布线）完成 285 段/59 过孔布线，EDA 原生 DRC 0 违规、飞线 0、差分等长 0~7.5mil，产物与证据已归档 `examples/usbhub/`、`docs/evidence/`。
- 卡在哪：USB-C 焊盘列间距 7.9mil 放不下差分/CC 线宽+间距，靠禁区与槽区 +20mil 避让才逃逸；差分等长要自己补蛇形才过 EDA ≤10mil 容差；无头 3D 渲染超时只出 2D 图；无头会话占工程时写回报"PCB 文档未就绪"。
- 明天做什么：开始 W3 `xianling plan`，把这次的布线顺序、层分配（TOP 信号 / IN1 GND / IN2 +5V / BOT GND）、禁区和扇出经验产品化为 `plan.json` + playbook。

## 2026-12-31（补）原理图标注：分区名称 + 差分阻抗 / 布线优先级 / 禁布区 / 电路提醒

**改了什么**：USB 拓展坞原理图原先只有器件与网络名，没有"这一坨是什么"，也没有把 W2 的结论带到原理图。这次补上并产品化：

- 新模块 `xianling/annotate.py` + 子命令 `xianling annotate rules.json --spec annotate-spec.json [--netlist] -o annotations.json [--emit-js annotate_sch.js]`：
  - 读 `rules.json` 的 `differential`（不重算、不造数）汇总差分阻抗，同参数对自动合并成一行；
  - 布线优先级取 spec 的 `route_priority`（缺省按网络类给 P0–P5 默认顺序），校验引用的网络必须在 `rules.json` 里；
  - 可选 `--netlist` 校验分区 `refs` 位号真实存在；
  - 面板固定五段：功能分区 / 差分阻抗 / 布线优先级 / 禁布区提醒 / 电路特殊提醒；同输入两次运行逐字节一致。
- USB 拓展坞标注落地（`examples/usbhub/annotate-spec.json`）：11 个功能分区（① USB-C 输入+CC 配置 / ② VBUS 保护滤波 / ③ 上行 ESD / ④ 主控 SL2.1A / ⑤ 12MHz 晶振 / ⑥ 电源指示 / ⑦ 内核去耦 / ⑧–⑪ 下行端口 1–4）、7 条优先级（P0 扇出→VBUS_IN→CC1/CC2、P1 时钟→PWR_LED、P2 电源轨→差分 USB4→USB3→USB2→USB1→USB、P5 铺铜）、4 条禁布区（VBUS 槽区、差分逃生走廊、槽孔外扩 20mil、晶振下方禁异网）、5 条电路特殊提醒（CC 独立 5.1kΩ、差分同层等长 ≤10mil、去耦紧贴/就近打孔、USB-C 焊盘列 7.9mil 只能端头逃逸、叠层）。
- EDA 实写：`sch_PrimitiveRectangle.create` ×1 + `sch_PrimitiveText.create` ×41（12 标签 + 29 行面板），`sch_Document.save()` 后回读 41 文本 / 1 矩形，`P1.esch2` 落盘可见；原理图 DRC 0 项。截图 `docs/evidence/pcb-usbhub-sch-2026-12-31.png`，结构化结果 `examples/usbhub/annotations.json`。
- 踩坑：SCH 坐标单位 10mil，文本 (x,y) 是**左上锚点**、向下排字；矩形 `topLeftY` 是**上边**、向下延伸 height。`sch_PrimitiveText/Rectangle` 只有画布 API，必须先 `openDocument` + `activateDocument` 激活原理图页；`lceda-pro open` 新开的 headless 会话里 `openDocument` 返回 tabId 但标签页不出现（Start Page 之外为空），换到已激活原理图页的可见会话即可（本次用 `65e2caf2`）。面板 29 行按 fontSize 8.2 / 行距 9.8 排，刚好落在 (40,350,412×292) 框内。
- 单测 `tests/test_annotate.py` 16 项；全量 52 项通过。README / 能力分配 / examples/usbhub/README 已同步（验收表加 A13）。

## 2026-12-31（补二）修复：USB 拓展坞工程在 EDA 里打不开（database not exists / 网络错误）

**现象**：用户在 EDA 里打开「线灵USB拓展坞」报「打开工程失败，database not exists」（另一次「网络错误!」）。

**根因**（从 `Documents/LCEDA-Pro/logs/debug/20261231.log` 与 `database/web.db` 定位）：
1. 日志 `openProject` 的参数是 `D:/电气应用软件/PCB/线灵USB拓展坞` —— 该路径已不存在。工程最初由 `createProject` 落在 `APP_PROJECT_DIR[0]`（`D:/电气应用软件/PCB`）下的 `线灵USB拓展坞\`，之后为满足「在 555练习板 目录下」被手工 mv 到 `线灵555练习板\线灵USB拓展坞\`；EDA 本地工程索引（`web.db` 的 `db_paths` / `getDbPath---projects` 里 hash `d43e0fa5…` 的条目）仍指向旧路径。路径不存在时 EDA 按 `.eprj2` 数据库打开 → `database not exists`。
2. 当初新建工程只调了 `createProject`，没有 `openProject` + 等默认文档，而是手动 `createSchematic/createPcb/createBoard` → `eprj3` 的 `default_sheet` 指向悬空的 `d259806b940ad023`（不是实际页 `78f247bc694d68cd`）。
3. `annotate` 写入的 41 条 TEXT 缺 `strikeout`、1 条 RECT 的 `text` 子对象 `groupId/locked` 为 null 且缺 `value` → `lceda-pro format validate` 报 44 个 schema error。

**修复**：
- 工程移回 EDA 原生位置 `D:/电气应用软件/PCB/线灵USB拓展坞/`（与 `线灵555练习板` 同级、在 `APP_PROJECT_DIR` 一级子目录下）；在 `线灵555练习板\` 下留目录联接（Junction）指向它，两处路径都可访问。
- `web.db`（先备份 `web.db.bak-20261231-1530`）`db_paths`：`线灵USB拓展坞` 记录路径改为新位置，删掉 6 条指向已删临时目录（`Temp\xl_probe*` / `Temp\xl_wb_*`）的 555 探测记录。
- `eprj3` `default_sheet` → `78f247bc694d68cd`；`P1.esch2` 补 TEXT `strikeout:false` ×41、RECT `text` 子对象 `value:""/groupId:""/locked:false` → `format validate` esch2 **error 0**（epcb2 的 null 类型 error 与 555 板同类，是编辑器自写文件常态，`--lenient` 也不豁免，不影响打开）。
- 验证：`lceda-pro open --path "D:/电气应用软件/PCB/线灵USB拓展坞/线灵USB拓展坞.eprj3"` 成功；打开 PCB 后 **287 线 / 59 过孔 / 3 铺铜 / 飞线 0 / DRC 0**，2D 渲染正常（`pcb-usbhub-2d-2026-12-31.png` 内容一致）。

**沉淀**：`scripts/new_project.js` 正确新建工程模板（`createProject` → `openProject` → `waitForReady` → 轮询默认 Board/Schematic/Page/PCB → 保存；不重复建文档、不手工移动工程目录）；`docs/cli-notes.md` §10「新建工程」条目按官方 CLI 指南 8.2/9.5.1 重写并记录本次坑；`docs/evidence/pcb-usbhub-route-2026-12-31.json` 的 `project` 路径同步更新。

## 2026-12-31（补三）原理图分区方框 + 整页重排（11 个方格，每格一个部分名）

**需求**：原理图每个部分画一个方框、框上写部分名，整页整齐美观（不改电气连通）。

**做了什么**：
- `xianling annotate` 产品化「方框」：spec 每个 block 可带 `frame: {x1,y1,x2,y2}`（y1 下边 / y2 上边），校验缺字段、`x2<=x1 || y2<=y1`、标题锚点不在框内均报 `AnnotateError`；输出新增 `frames`（按 blocks 顺序、颜色 `#5B9BD5`），`--emit-js` 在面板框之后、标题文字之前画方框（`sch_PrimitiveRectangle.create(f.x1, f.y2, f.x2-f.x1, f.y2-f.y1, 4, 0, f.color, 'none', 1, 0, null)`）。单测 +3（`test_frames_one_per_block` / `test_bad_frame_raises` / `test_js_draws_frames`），`test_annotate.py` 19 项、全量 55 项通过。
- 原理图重排（`examples/usbhub/annotate-spec.json` 11 个 frame）：B1 USB-C 输入 (18,500,214,790)、B2 VBUS 保护 (228,606,424,790)、B3 上行 ESD (228,490,424,596)、B4 主控 (434,490,682,640)、B5 晶振 (24,380,200,492)、B6 电源指示 (434,378,682,482)、B7 内核去耦 (228,356,424,474)、B8–B11 端口 1–4 (690, 664/524/384/244 … 790/650/510/370)。29 个器件按框重排（USB1/R1/R2 左列，F1/C1/C2 中列上，U2 中列中，Y1/C3/C4/R3/U1/LED1 左中，U3–U6 + 去耦 + USB2–USB5 右侧四行），逐引脚重建 118 条短线；左侧引脚短线按网络名长度加长（`VBUS IN` 85，其余 60/50/40/25），修掉网络名压脚号/脚名。
- 实写结果：`regen_sch.js` moved 29 / wires 118（回读 118），`annotate_sch.js` rects 12（11 方框 + 1 面板框）/ texts 41；`verify_sch.js` saved true / 原理图 DRC 0 / Protel2 网表与重排前逐字节一致（32593 字符）。截屏 `docs/evidence/pcb-usbhub-sch-2026-12-31.png` 已更新，目检 USB1、B2、B4、B5–B11 无重叠。

**踩坑**：SCH 画布 API 只在用户已激活原理图页的可见会话可用（自建 `--no-headless` CLI 会话 `activateDocument` 返回 false / `DOCUMENT_NOT_ACTIVE`）；网络名 NET 是 WIRE 的 ATTR 子对象、锚点=短线中点左对齐向右延伸；RECT 的 y 是上边向下延伸；器件/属性偏移与引脚偏移分别用源文件坐标与 API 回读坐标算，避免 1–2 单位误差。详见 `docs/cli-notes.md` §10。

## 2027-01-01 USB 拓展坞 PCB 重布线 v3：差分紧耦合 + 等长 + 缝合孔（6 张错线截图整改）

**需求**：按 `easyeda-cli-skill-main`（布线/缝合孔）与 `lceda-pro-skill-main`（四层板差分/等长）把 USB 拓展坞 PCB 的错线改正：原先差分无紧耦合、绕远直角、过孔贴焊盘、VBUS_IN 压槽区、没有缝合孔、差分对不等长。

**做了什么**：
- 新写离线布线生成器 `examples/usbhub/tools/route_v3/route_v3.py`（+ `hub.py` 几何/规则/DRC 校验库、`stitching.py` 缝合孔）：237 段 / 159 过孔 / 3 铺铜；Top 走全部差分/信号/电源主干，Bottom 仅差分短跳与 VBUS 短跳，内层保持 GND / +5V 整板平面。
- 差分：5 对全部同层 5.8/6.2mil 紧耦合 pitch 12，连接器→ESD 用 45° 收拢/展开成竖直紧耦合列，干线沿 U1 上下走道平行进脚；7 处 45° 梯形蛇形等长（h=30/30.7mil，单处 +24.85/+25.43mil）。
- 缝合孔：GND 12/24mil 共 110 个（板边环 39 @距边 40mil + 板内 4mm 对称网格 67 + 信号换层孔/U1/ESD 就近回流 4），自动避让焊盘/槽孔（孔距 ≥0.3mm）/走线/过孔/板框。
- 落板：`clearRouting` + 删 3 铺铜 → 逐条画 237 线/159 过孔 → 重建 `IN1_GND`/`IN2_5V0`/`BOT_GND` → `save` → `rebuildAllCopperRegions` → `save` → `startCalculatingRatline()` 重算飞线。
- **验证**：EDA `pcb_Drc.check(true,false,true)` → `passed:true, details:[]`；飞线 0；`pcb_Net.getNetLength()` 五对差 USB 0.006 / USB1 1.922 / USB2 0.053 / USB3 0.053 / USB4 0.053 mil（规则 ≤10mil）；回读 245 线/159 过孔/3 铺铜，用 `hub.py` 复核 0 违规 0 连通问题；渲染整板 + 2×2 局部放大目检无直角、无过孔贴焊盘、缝合孔成网。证据 `docs/evidence/pcb-usbhub-route-v3-2027-01-01.json`、`pcb-usbhub-route-v3-2027-01-01.png`、`pcb-usbhub-route-v3-zoom-2027-01-01.png`，产物 `examples/usbhub/route_v3.json`、`route_v3_log.txt`。

**踩坑**：
1. 共线重叠：同网同层两段叠画会被 EDA 合并，离线逐段求和把重叠算两遍 → 离线差 1.6mil 而 EDA 实测差 27.4mil 报 `Differential Pair Error`。改为分叉点/过孔处严格分段，并加同网同层重叠检测（0）。
2. USB1（TYPE-C-31-M-12）封装内有 2 个不在 `pcb_PrimitivePad.getAll()` 的定位槽孔（Slot Region），`VBUS_IN` 从焊盘中心向右直出距槽仅 2.9mil（`Slot Region to Track`）：改 A4B9 左出短桩→过孔→Bottom 内层 45° 下跳→过孔→B4A9→芯片下方走道进 F1.1；CC1 竖段左移让位。
3. `clearRouting()` 后飞线缓存不刷新：`getRatlines()` 仍返 6 条旧飞线、DRC 报 10 条 `Connection Error`；调 `startCalculatingRatline()` 等 3 秒重算 → 飞线 0、DRC `[]`。

**沉淀**：`docs/pcb-routing-sop.md`（四层差分/等长/缝合孔/验证门禁/踩坑）；`AGENTS.md` 加「PCB 布线硬规则」第 7 条与 SOP 索引；README 验收表加 A14；`examples/usbhub/README.md` 补 v3 文件与复现命令（旧 `route_out.json` 留档注明已被 v3 取代）。

## 2027-01-01（补）W3 施工规划 `xianling plan`：phases / layer_plan / keepouts / tips / channels / via_budget / playbook

**需求**：完成 W3 —— 施工规划图（优先级 + 层分配 + 通道估算 + 过孔预算 + 禁布区 + 避坑提示 + 可 dry-run 的 playbook），同输入两跑逐字节一致，用示例板跑一遍人工审阅改到合理并反哺规则。

**做了什么**：
- 新增 `rules/plan_rules.json`（`plan-rules/0.1`，与 `constraints.json` 同纪律：每个数字带 `rule_id` + `source`）：`PHASE-ORDER-01`（默认 power→clock→diff→analog→signal→ground，类别映射 + 标签 + 理由）、`LAYER-PLAN-01`（4 层 Top/IN1 GND/IN2 主电源/Bottom 铺铜；2 层 Top + Bottom GND 铺铜；主电源按优先级选 +5V/+5V0/VCC/VDD…）、`KEEPOUT-XTAL-01`、`KEEPOUT-IND-01`、`PLACE-DECAP-01`（150mil / 推荐 100mil + note）、`ROUTE-DIFF-01`（同层等长 ≤10mil、每对 ≤2 孔、间距 ≥6mil）、`FANOUT-01`（30mil 短桩）、`CHANNEL-EST-01`（25mil 网格、6mil 安全间距、0.75/1.0 阈值）、`VIA-BUDGET-01`、`DATA-APPROX-01`、`CHECK-GATE-01`。
- 新增 `xianling/plan.py`（`plan/0.2` + `playbook/0.1`）：
  - `build_plan`：phases 按类别+线宽/差分 P→N 排序；层分配（平面网络 route=None，靠扇出过孔 + 内层整板平面）；keepouts（晶振/电感 bbox 禁布区、去耦到最近 IC 电源脚距离 ok/超限/未评估、差分对约束）；steps（route 最近邻路径点 + via 逐 SMD 焊盘扇出 + pour 铺铜 + finish 门禁，串行依赖 + 差分 N 侧依赖 P 侧，带 `class`/`keepout_refs`/`rule_ids`/`reason`/`phase`）；channels（引脚 bbox 中线竖/横截面取较小空档，需求=穿截面各网络 lane 之和，crowded 给换层/绕行/加宽间距三条降级建议）；via_budget；layer_changes；tips（差分/时钟/电源/GND/禁布/去耦/通道/近似度/门禁）。
  - `build_playbook`：把 steps 展开为 `pcb_PrimitiveLine.create` / `pcb_PrimitiveVia.create` / `pcb_PrimitivePour.create` / `pcb_Document.save` 白名单指令，带 `expect` 与 `dryRun.executed=false`。
  - `validate_plan` / `validate_playbook` 自检（覆盖、seq 连续、依赖更早、层/线宽/过孔/铺铜/坐标范围、rule_id 均已定义、拥挤建议完整、ops 与 step 展开数量一致），CLI 出错 exit 1；`--dry-run` 只校验不写文件；`--phase-order` 非全排列报错；写出固定 LF。
- CLI：`xianling plan` 接入 `--phase-order` / `--emit-playbook` / `--dry-run`，打印 phases/keepouts/tips/channels/via_budget/steps/digests。
- schema：`schemas/plan.schema.json` 重写为 `plan/0.2`（新增 layer_plan / channels / via_budget / layer_changes / waypoints / via / phase / gates 等），新增 `schemas/playbook.schema.json`；`board.schema.json` 可选 `bbox` 与焊盘 `x/y/w/h/shape/through`；`validate_samples.py` 增加 5 个样本，9/9 通过。
- 板快照：新增 `examples/usbhub/board.json`（29 器件 / 118 焊盘带坐标几何 / 245 线 / 159 过孔 / 1 板框 / 20 网络）。

**实跑与数字**：
- USB 拓展坞：20 网络 / 6 阶段（4,2,10,0,3,1）/ keepouts 18（XTAL 1 + DECAP 12 + DIFF 5）/ tips 23（INFO 13 / WARN 10 / FAIL 0）/ channels 18 全 ok / via_budget 61 / steps 63（route 18 / via 41 / pour 3 / finish 1）/ playbook 86 条；digests rules `sha256:4b4cd1048bef958a`、board `sha256:824ccb193fca8c0e`；两跑逐字节一致。
- 蓝桥杯板（`examples/board.json` + `docs/evidence/rule-lanqiao-2026-12-30.json`）：67 网络 / route 65 / via 66 / pour 3 / finish 1 / playbook 192；keepouts：KEEPOUT-IND-01=2（L1/L2 去铜）、KEEPOUT-XTAL-01=1（X1）、PLACE-DECAP-01=18、ROUTE-DIFF-01=1（USB_DP/DN）；channels 65 项 4 crowded（均为名义坐标下的窄通道估算，DATA-APPROX-01 WARN 已标注 253/253 焊盘缺坐标）。
- 555 板：2 层 Top + BOT_GND 铺铜、VCC 仍走 Top 12mil、GND 4 个扇出过孔（名义值，DATA-APPROX-01 WARN 18/18）。

**人工审阅 6 轮（记录改动 → 反哺规则）**：
1. 拥挤通道「换层」在无单端信号可让时回退去挑 power 网络（CC2 建议把 +5V 改走 Bottom；蓝桥杯把 +5V0/VDD 当"非关键"）→ 只允许 signal/other 借层，其余明确写"没有可让的单端信号"。
2. 已分配内层平面的主电源还按最近邻串 22 个焊盘点（+5V 6169mil 蛇形，与"主干短直"矛盾；实板 v3 顶层 +5V 仅 956.7mil/21 段）→ 平面网络 route=None，只出扇出过孔 + 平面铺铜；通道需求不再计平面电源（CC2 拥挤解除）。
3. GND 预算 23 个但 0 个 via 步骤（fanout 条件要求 route 非空）→ 所有平面网络都生成 SMD 扇出过孔（usbhub 41 = GND 23 + +5V 18）。
4. 去耦 9 条 WARN 里 C1 是 F1 后级大电容、C5–C12 是端口入口电容 → 不放松阈值，加 `note` 并在 INFO 汇总附注"结合电容用途看 WARN"。
5. 旧快照（蓝桥杯/555）全按器件中心 ±50mil 名义占位却无提示 → 新增 `DATA-APPROX-01`（缺焊盘坐标 WARN，含 253/253、18/18 计数）。
6. 时钟 tips 的 3W 写死、平面电源 tips 仍说"就近打孔接平面"、CLI 默认换行在 Windows 出 CRLF → 3W 由 spacing≈2×width 条件输出、平面电源文案引用 FANOUT-01 stub、写出固定 LF。

**踩坑**：plan_rules 的 `rules` 是 dict 不是 list（规则键=rule_id）；旧板快照焊盘无 x/y、器件无 bbox，`_comp_bbox` 名义占位会同时影响禁布区/通道/扇出，必须用 DATA-APPROX-01 明说；通道截面取"引脚 bbox 中线"，合成夹具里引脚 y 不跨过扫描线中心就会漏计（扫描线取网格行中心）。

**沉淀**：README（状态、A3/A11 勾选、plan 命令、仓库结构、开发记录）、`examples/usbhub/README.md`（board/plan/playbook 文件 + 复现 + 已知限制）、`docs/能力分配.md` §4/§9 实现状态、`docs/evidence/plan-usbhub-2027-01-01.json`（含 `review_iterations` 与 `cross_check_route_v3`）、`tests/test_plan.py` 27 项；全量 82 项单测通过、`validate_samples.py` 9/9。
