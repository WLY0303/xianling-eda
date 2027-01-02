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

## 2027-01-01（补）W4 辅助布线 + 规则校验 `xianling route` / `xianling check`：逐段落笔、账本对账、回退续跑、四态校验

**需求**：完成 W4 —— 按 `plan.json` 逐段落笔真实 EDA 画布（一次一类动作 + 动作后回读 + 账本 `journal` 按 primitiveId 集合对账 + 落盘屏障 + 单动作失败回退重试 + 整步回滚 + `--stop-after/--resume` 续跑 + 禁布区绕行 + `--paths` 路径覆盖 + 收尾门禁），以及 `xianling check` 四态（PASS/WARN/FAIL/UNKNOWN）规则校验（缺数据报 UNKNOWN、FAIL/WARN 带 fix 与 objects），并在真实 555 板临时副本跑通闭环与负例。

**做了什么**：
- 新增 `xianling/eda.py`：`lceda-pro` CLI 画布桥（`resolve_cli` / `Cli.raw/invoke` / `EdaSession.open_project`（headless 临时会话，失败或结束 `--destroy`）/ `attach`（复用会话不关闭）/ `state` / `outline_polygon` / `snapshot`（7 器件 20 焊盘带几何）/ `create_line` / `create_via` / `create_pour` / `delete` / `save`（回读期望 id + `pcb/*.epcb2` 磁盘 (mtime,size) 屏障）/ `gates`（`rebuildAllCopperRegions` → `startCalculatingRatline` → `getRatlines({limit})` → `pcb_Drc.check(true,false,true)` → `pcb_Net.getNetLength`））。单动作 JS 均返回 `before/after/created/err`。
- 新增 `xianling/journal.py`（`journal/0.2`）：`segment_covered`（投影区间并集判覆盖）、`net_length`（同网同层横竖区间并集不双计）、`classify_line`（add / removed / resplit 同网切段豁免 / collision 异网改写 / length_check / readback）、`classify_via/pour/delete`、`new_journal`、`add_round`、`compute_final`（baseline ∪ add − removed 逐轮迭代 → `reconcile{by_primitiveId:true, ledgerIds, actualIds, missing, unexpected, resplit_total, ok}`）、`states_equal`、`dumps_journal`（固定 LF）。
- 新增 `xianling/route.py`（`route/0.2` + `route-paths/0.1`）：`load_paths` / `detour_polyline`（禁布矩形按线宽/2 + spacing + 2mil 外扩、最近侧绕行 + 45° 倒角；斜段穿禁布区报错提示用 `--paths`）/ `prepare_steps`（校验 rulesDigest、seq 连续、paths 只能引用匹配类型步骤、线宽取 rules.width_mil、via 缺 from 与 to 不同时生成 30mil 短桩）/ `SimBackend`（内存画布：交点/T 接切段改写 id、可注入失败、save 回读）/ `EdaBackend` / `_do_create`（失败回退 + 重试）/ `_do_delete`（先删后画）/ `run_gates`（ratlines / drc / net_length / readback / offline_check / manual TODO，ok 要求无 FAIL/UNKNOWN）/ `run_route`（resume 校验 planDigest、rulesDigest、`states_equal(final.state, state0)` 不一致拒绝续跑；route 步先删本网基线旧线；via 步 stub+via 失败回滚短桩；pour 步用板框多边形 `first_outline_ok`；finish 步跑门禁；每步写 `final.state` 供续跑核对；整步失败回滚删除本步已落铜）。
- 新增 `xianling/check.py`（`check/0.1`）+ `rules/check_rules.json`（12 条，每条 `rule_id/reason/source` + 阈值）：DATA-GEOM-01 / DRC-NATIVE-01 / WIDTH-CURRENT-01 / WIDTH-RULE-01 / SPACING-01（线-线、线-孔、孔-孔、线-焊盘）/ ANGLE-01（内侧夹角：直行 180°、45° 折 135°、直角 90° WARN、<88° 锐角回折 FAIL）/ DANGLING-01 / OVERLAP-01 / DIFF-IMP-01（成对/同层/线宽/线距/紧耦合/等长 `ΔL≈0.828h`/阻抗依据）/ KEEPOUT-XTAL-01 / KEEPOUT-IND-01（`^L\d` 电感，LED 不命中）/ PLACE-DECAP-01；`extract` 兼容焊盘坐标推导 bbox 与 nominal 占位；`report_text` 按 `--min-severity` 过滤。
- CLI：`route`（`--rules/--project/--session/--pcb/--paths/-o/--resume/--max-retries/--on-error/--stop-after/--dry-run/--check-out/--apply-rules/--cli`；`--project` 与 `--session` 互斥；退出码 0 成功 / 3 中断 / 1 失败 / 2 参数错）与 `check`（`--rules/--drc/--journal/--check-rules/--plan-rules/--min-severity/--json/-o`；退出码 FAIL→1、UNKNOWN→3、其余→0、读错误→2）。
- schema/样本/测试：`schemas/journal.schema.json` 重写为 `journal/0.2`，新增 `schemas/check.schema.json`；`examples/555/board.json` 升级为真实焊盘几何快照（20 焊盘带 x/y/w/h/shape/through，20/20），重生成 `examples/555/{plan,playbook}.json`（7 网络 / 11 步：route 6 / via 3 / pour 1 / finish 1，playbook 15 ops）；新增 `examples/555/paths.json`、`examples/555/journal.json`、`examples/555/check.json`；`scripts/validate_samples.py` 增 4 例 → **13/13**；新增 `tests/test_check.py`（54 项）、`tests/test_route.py`（46 项），`tests/test_plan.py` 555 用例改为真实几何断言；全量 **182 项**通过。

**真实 EDA 闭环（555 临时副本，lceda-pro 4.1.148，`--project` 自动 headless 开关会话）**：
- 基线整理（落笔前，脚本 + 证据记录）：拆旧铜 38 线 + 4 过孔（`PrimitiveLine/Via.delete` + `save`，磁盘 186285→179723 字节）；修板框方向 `['R',280,20,1120,1080,0,0]` → `['R',280,1100,1120,1080,0,0]`（旧板框覆盖 y∈[-1060,20]，器件在 y 344.5..950 全在板框外 → 铺铜被裁空 fills=0 / 飞线 3 / DRC 5 条 GND 不连通；修正后 fills=5 / 飞线 0 / DRC 0）。
- 第一段：`--stop-after 4 -o out/journal_real_555.json` → **exit 3**，4 步 done（VCC 8 / CONT 2 / DIS 5 / LEDA 5 段，20 轮 ok），对账 20↔20，`INTERRUPTED`。
- 第二段：`--resume`（同 `-o`）→ **exit 0**，11 步全部 done，39 轮全 ok（line 35 / via 3 / pour 1 / delete 0），重试 0 / 回退 0，39 次落盘 `disk.changed=true`；`final 35 线 / 3 过孔 / 1 铺铜`，对账账本 39 id ↔ 画布 39 id（切段豁免 0 / missing 0 / unexpected 0）；门禁 `ratlines PASS(0) | drc PASS(0) | net_length NA（无差分对） | readback PASS | offline_check PASS(9/0/0/0) | manual TODO` → `result: OK`。
- 最终板快照回读（重开会话）：35 线 / 3 孔 / 1 铺铜（GND 底层整板铺铜），`xianling check` → `overall PASS (PASS 9 / WARN 0 / FAIL 0 / UNKNOWN 0)`，exit 0；重算飞线 0 / DRC 0。
- 四态负例（`docs/evidence/check-555-negative-2027-01-01.json`）：VCC 8 段 12→6mil → WIDTH-CURRENT-01 + WIDTH-RULE-01 **FAIL** exit 1（fix 含「加宽到 ≥12mil」）；喂 1 条原生 DRC 违规 → DRC-NATIVE-01 **FAIL** exit 1；LEDA 45° 斜段改 90° 直角 → ANGLE-01 **WARN** exit 0（fix 含 45° 倒角）；旧 555 板快照 → 26 条 ANGLE-01 **WARN**（全为旧布线 90° 直角）；不传 `--drc` → DRC-NATIVE-01 **UNKNOWN** exit 3。

**踩坑**：
1. 555 工程板框 `['R',280,20,1120,1080,0,0]` 方向 bug：`'R'` 的 y 是上边沿向 −y 延伸，实际覆盖 y∈[-1060,20]；铺铜 `create` 返回成功但 `rebuildAllCopperRegions()` 返回空（长度 0）、fills=0，表现为"铺铜找不到/飞线 3 条/DRC 5 条 GND 不连通"，而 `check` 对此前的门禁报 `ratlines=FAIL, drc=FAIL, offline_check=FAIL`（本身抓得没错）。改成 `y=1100` 立即 fills=5 / 飞线 0 / DRC 0。
2. `KEEPOUT-IND-01` 把 `LED1` 当电感（位号以 L 开头）→ 收紧为 `^L\d`（LED/LED1 不再命中，L1/L5A 仍命中），补 `test_led_not_treated_as_inductor`。
3. `first_outline_ok` 原先要求 `len >= 8`，EasyEDA 矩形板框 `['R',x,y,w,h,0,0]` 只有 7 项 → 铺铜会退回 plan 的 from/to 边界（也是坏框）；改为放行 `R` 矩形并直接用板框多边形，补 `test_pour_uses_board_outline_polygon`。
4. 旧布线（38 线）与新路径异网交叉（如新 VCC 竖段 x=480 穿旧 THRES y=250 横线）→ 整板重布前必须先拆旧铜（先删后画在 route 步对同网旧线生效，但异网旧线会挡路并触发 collision 回退）。
5. `xianling route --resume` 读的是 `-o` 指向的同一账本文件；要保留部分账本证据需先另存副本。

**沉淀**：`docs/cli-notes.md` §16（新 API 实测：线/孔/铺铜/焊盘/板框 getter、铺铜 fills 判据、删铜、落盘屏障、DRC 返回形态、飞线重算）；`examples/555/{board,plan,playbook,paths,journal,check}.json`；`docs/evidence/route-555-2027-01-01.json`、`route-555-journal-2027-01-01.json`、`route-555-partial-journal-2027-01-01.json`、`route-555-final-board-2027-01-01.json`、`check-555-2027-01-01.json`、`check-555-negative-2027-01-01.json`；README（状态改阶段 4、A4/A5 勾选、route/check 命令与预期、仓库结构、开发记录）、`docs/能力分配.md` §5/§6/§9；单测 182 项全过、`validate_samples.py` 13/13。

## 2027-01-01 · W4.5 已有工程接续：找板 / 读板 / 复用同工程参照板

**需求**：学习 `jlc-pcb-layout-skill` 的「规范驱动 + 不凭感觉摆坐标 + 不把 UNKNOWN 说成通过 + 禁用自动布线」思路，支持「用户已经建好工程」的情况：`xianling` 自己找到工程里的板子 → 读现状 → 在用户板上布线（用户选定：**摆件 + 布线**、**直接在我的工程**；发现同工程有逐脚同网表的已完成参照板后，用户选定**复用参照板布局布线**）。

**做了什么**：
- `xianling/project.py`（新）：`locate_project`（工程文件 / 目录 / 下一层目录）；`normalize_listing`（工程树整理：板 uuid 只从 `getCurrentBoardInfo` 补当前板、没挂 PCB 的板按 `parentBoardName` 回填、游离 PCB 不冒充板）；`select_board`（`--board`/`--pcb` 精确→唯一子串、两者须同板、都不给取当前聚焦、多板无聚焦报错列候选、无 PCB 板/游离 PCB 报错）；`listing_text`。
- `xianling/eda.py`：`JS_INFO` 轮询等工程树加载（每次 try/catch，`getAllPcbsInfo` 40× 重试）；`probe_listing` / `open_project(board=,pcb=)` / `attach(board=,pcb=)` / `switch_to` / `component_ids` / `read_pours` / `create_lines_batch` / `create_vias_batch` / `create_pours_batch` / `move_components`；`netlist()` 兼容切板后 `getNetlist()` 返回数组；`snapshot()` `vias` 键改 `diameter`（对齐 schema）、POLYGON 焊盘解析跳过 `'L'`。
- `xianling/reuse.py`（新）：`compare_netlists`（逐脚）、`placement_check`（中心 x/y/层 + `(x,y,net)` 焊盘集）、`copper_compare`（逐段集合 / 逐网总长 / 过孔集合 / 双向覆盖）、`drc_categories`、`_match_ref`、`run_reuse`（dry-run / `--apply` / `--clean`；镜像封装 +180° 修正；失败即停未保存）、`report_text`。
- CLI：`boards` / `snap` / `reuse` 三个子命令；`route --board` 与 `--project` 可给目录；`board.schema.json` 加 `boardName`、`vias.type` 不再必需；`tests/test_project.py`（29）+ `tests/test_reuse.py`（19）。

**实跑（真实工程 `D:/PCB/蓝桥杯模拟题/四层板.eprj2`，用户会话 530da61f 内落盘；写前备份 `out/backup_四层板_before_reuse_230303.eprj2`）**：
- 工程 2 块板：「梁山」→PCB「PCB」（1187 线 / 295 孔 / 16 铺铜，85 器件 593 焊盘 133 网）；「线灵梁山」→PCB「PCB_1」（当前聚焦；85 器件堆在板框外、0 线 0 孔 0 铺铜）。
- 网表逐脚比对：85 器件 / 569 脚 / 133 网，**0 差异**（`梁山` 与 `线灵梁山` 同一电路）。
- `xianling reuse --session <530da61f> --board 线灵梁山 --apply`：摆放 85/85 一致（R22/R23 为板内自制镜像封装，自动转 180° 修正）；批量建 1187 线（20 批 19.1s）/ 295 孔（1.3s）/ 16 铺铜（1.6s）+ 重建覆铜 OK + `save()` OK；画布 1170 线 / 295 孔 / 16 铺铜；过孔集合完全一致；逐段相同 1152/1187、双向覆盖 19323/19402（6 个网络端点被画布吸附 ≤4.7mil）；重开落盘副本复核一致。
- 门禁：飞线 **204** / DRC **607**（13 类）；参照板「梁山」基线 飞线 204 / DRC 611（14 类）→ **复用后与参照板同状态**。「梁山」本身未过检（Clearance 多类 + Connection Error 多类），说明复用只是把已有进度搬到目标板，**不产生新的通过结论**。

**踩坑**：
1. 刚 `open` 的会话里 `getCurrentProjectInfo()` 可能是 `undefined` / `data:null`（约 0.5~7.5s 后才就绪），直接 `activate` 会 `Cannot read properties of null (reading 'map')` → 先轮询 `JS_INFO` 再激活。
2. 工程树板条目**没有 uuid**；只有 `getCurrentBoardInfo()` 给当前板 uuid。
3. 会话里**切过文档后** `pcb_Net.getNetlist()` 返回长度 2 的数组（前一个文档 + 当前文档各一份 JSON 串，`join` 不是合法 JSON）→ 取最后一份。
4. 「梁山」的 `R22`/`R23` 用板内自制 footprint（`props.Footprint` 带 `89309c6f9fe72039_` 前缀），与目标板标准 0402 焊盘编号左右相反：同 rotation 下 `(x,y,net)` 对不上 → 再转 180° 对齐（对称两脚封装；非对称封装不可乱转）。
5. 批量重建线后画布会合并/切段并**吸附端点**：1187 → 1170 条、6 个网络 ≤4.7mil 偏差、逐段相同 1152 → 结论不能按段数断言相等，要按逐段 + 逐网总长 + 双向覆盖比对。
6. 用户工程同时被另一个桌面窗口（会话 0991c5ab）打开：本次只经 530da61f 会话写盘；若从旧窗口再保存可能覆盖（交付时已提醒）。

**沉淀**：`docs/cli-notes.md` §17；`docs/evidence/reuse-liangshan-live-2027-01-01.json`（完整复用报告）、`reuse-liangshan-final-gates.json`（落盘副本复检）、`reuse-liangshan-ref-baseline-2027-01-01.json`（参照板基线）；README A15/A16 与 4g 运行示例；单测 **230 项**全过、`validate_samples.py` 13/13。

## 2027-01-02 线灵梁山 新基准（镜像布局）重布事故复盘 + 防复发守卫

**今天做了什么**：核对出用户工程在复用后被整体镜像（85 器件关于 x=788.61 镜像、焊盘未镜像），按用户决定保留镜像布局为新基准重布；修掉布线器 3 个真 bug（`own` 格豁免、假收敛丢 66 网、polish 放大 GND 短桩）与 `Outline.inside_margin` 直角矩形全板禁布；新增 `xianling/preflight.py` 四道守卫（`RouterGrid` 平面层拒绝、`NegRouter.orphan_nets/export`、`preflight_board`、`verify_routing`、`compare_drc_to_floor`），`tests/test_guards.py` 11 项锁回归。
**卡在哪**：只用 1/2 信号层（SOP）做 PathFinder 软协商，12 轮从 12731 冲突格降到 4588 后卡在 ~4700–4900（108 网），failed_conns 已收敛到 3（= 3 条静态死连接：R14.2 GND / R15.1 3V3 / $1N98538 R14.1↔R15.2）；瓶颈是 2 层容量 + 现代价模型（hw=1.2、present 罚金封顶 5×30、hist 25/轮），不是程序错。另 4 个贴边器件（F1/R14/R15/USB1）用户的决定是**布局完全不动** → Board Outline 12 条 + 3 条死连接记固有。
**明天做什么**：用户指示再动；可选方向：改 2 层协商代价权重/连接级协商（不碰内层平面）、或把守卫接入 `route`/落盘流水线 CLI、再落盘到用户工程并读门禁。
**沉淀**：`docs/cli-notes.md` §18；`xianling/preflight.py` + `tests/test_guards.py`（241 tests OK、13/13 samples）；`out/lab_neg_soft.py` 实验脚本；工作区 `.workbuddy/memory/2027-01-02.md`。

## 2027-01-02（续）布局策略守卫：布局固定=只布线不动件

- 用户规则：布局未定可做最优布局改正；布局固定（已给定/已确认）一器件不动、只完成布线，固有残差如实报告。
- 落地：`AGENTS.md` 第 9 条、`docs/pcb-routing-sop.md` §0.1、`docs/cli-notes.md` §19、`xianling/preflight.py: verify_layout_unchanged()`、`tests/test_guards.py +4`（245 tests OK，13/13 samples）。提交 `3d515eb`。
- 当前板（线灵梁山·镜像布局）按用户决定 = 布局固定：不挪 F1/R14/R15/USB1；只布 1/2 信号层（`RouterGrid` 平面层守卫已强制），GND/3V3 走平面短桩+过孔。2 层 PathFinder 连接粒度软协商从 conflict_cells 12731 一路降到 ~3400（~23 轮），继续长跑看能否清零；硬障碍定点修复几乎无效（176 里只修 3 条：现有布局把每条冲突连接的 13.5mil 硬通道都占满了）。

## 2027-01-02（W5）案例 + 多模型 + 文档 + 独立 MCP 层

**今天做了什么**：
- **3 个离线可运行案例**（`examples/cases/`，只需 Python ≥3.11）：`case01_basic` 正例全流程（rule 7 网 → plan 11 步 → route sim 35 线/3 孔/1 铺铜/39 轮 → check PASS 9/0/0/0）；`case02_violation` 反例必报（真实最终板只把 VCC 8 段改成 0.2mm + VCC=3A 规则 → exit 1 / FAIL 2 条 `WIDTH-CURRENT-01`「7.874mil < 54mil」+ `WIDTH-RULE-01`；合成去耦远板 → exit 0 / 仅 `PLACE-DECAP-01` WARN + 8 PASS）；`case03_rework` 改线先删后画（旧 OUT 3 段 → 删 3 画 4，rounds 5，ledger 4↔canvas 4；反面叠画快照 → exit 1 FAIL 4 条 `OVERLAP-01` 70.0/94.5mil + `ANGLE-01` 2 条，无 SPACING 噪声）。`run_cases.py` 做两层断言（语义门禁 + 与 `examples/expected/` 9 份快照逐值比对），`--record` 可重录；**3/3 案例、40/40 断言**。
- **独立 MCP 层**：`xianling/mcp_server.py` + `xianling-mcp` 入口 + `python -m xianling mcp --transport stdio`（`mcp` 可选依赖，2.x `MCPServer` / 1.x `FastMCP` 双兼容；不装时提示并退出 2）。7 tools：`xianling_read_board / classify_nets / rule / apply_rules / plan / check / route`；3 resources：`xianling://stackups / constraints / netclass-rules`。写门禁：默认 `dry_run=true, confirm=false`，**必须 `confirm=true` 且 `dry_run=false`** 才落笔。`scripts/mcp_e2e.py` 用官方 MCP 客户端 SDK 经 stdio 拉起真实服务端，按「配规则 → USB 90Ω → 查供电细线」调用链实测 **17/17 步、46/46 断言**（含 555 临时副本真写回回读 13/13、原生 DRC 0、route dry-run 与门禁）；`docs/MCP.md` 写配置/工具表/写门禁矩阵/实测/边界。
- **多模型兼容**：`scripts/compat_probe.py --label`（跑 3 案例 + MCP，输出 `outputsSha256`）→ `DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2` 实测 **PASS**（3/3 案例 40/40、MCP 17/17 步 46/46，摘要 `sha256:30cb5f2128a81a2abc5abc4b778f6038bdfb419af26caac6e04c85b665cb8194`，两次运行一致）；`docs/compat.md` 写矩阵 + 复现方法 + 未测厂商如实标「未测」。
- **文档**：README 状态行/进度段/MCP 段/可运行案例/仓库结构/开发记录全部更新，验收表 A6/A7/A8/A12 填状态与证据；`validate_samples.py` 补 3 份案例 check 预期 → **16/16**；单测 **258 项**（新增 `tests/test_mcp.py` 13 项）全过。
**证据**：`docs/evidence/w5-cases-2027-01-02.json`、`docs/evidence/mcp-chain-2027-01-02.json`、`docs/evidence/compat-deepseek-v4.1-flash-2027-01-02.json`；`docs/MCP.md`、`docs/compat.md`、`examples/cases/README.md`。
**诚实边界**：本机未装 Claude Code / Cursor → A12 只做到协议级实测，无图形界面自然语言对话录屏；`xianling_route` 在 MCP 链里只验证 dry-run 预览与门禁（真实画布落笔走 CLI 证据 `route-555-2027-01-01.json`）；`case01` 的 sim `gates.drc` 是占位（真实判据来自 `check`）。
**明天做什么**：W6 视频脚本 + 跑全量回归 + 仓库终检；W4.6 用户工程落盘等用户确认（本轮未碰 `四层板.eprj2`）。

## 2027-01-02（W5 续）客户端接入：3 份项目级配置 + 12 篇客户端教程 + 跨客户端启动器

- 用户要求把 VS Code + GitHub Copilot / Cursor / Cline 等客户端接入补上并写教程放 GitHub。
- 新增 `scripts/mcp_launch.py`（跨客户端启动器：按 `__file__` 定位仓库根插 `sys.path`，免 `cwd`/`PYTHONPATH`；`--help` 可自检）。
- 仓库内置 3 份项目级 MCP 配置：`.vscode/mcp.json`（VS Code 顶层 `servers` + `type: stdio` + `${workspaceFolder}`）、`.cursor/mcp.json`（`mcpServers` + `${workspaceFolder}`）、`.roo/mcp.json`（`mcpServers`，Roo 默认 cwd=工作区根，相对路径 `scripts/mcp_launch.py`）。
- 新增 `scripts/check_client_configs.py`：按配置文件**原样**拉起（`${workspaceFolder}`→仓库根，`python`→当前解释器），纯标准库 JSON-RPC 做 `initialize → tools/list(7) → tools/call xianling_classify_nets`；实跑 **3/3 通过**（counts `power 4 / diff 10 / clock 2 / signal 3 / ground 1`），证据 `docs/evidence/client-configs-2027-01-02.json`。
- 新增 `docs/clients/`：`README.md` 总览（通用前提 / 验证语 / 成功判据 / 自检 / 跨客户端排错 / 状态表）+ 12 篇逐客户端教程（WorkBuddy / VS Code+Copilot / Cursor / Cline / Roo Code / Continue / Cherry Studio / Chatbox / LobeChat / Codex CLI / Gemini CLI / Zed）；每篇含配置片段、步骤、验证语与预期、排查、**实测状态**（仅 WorkBuddy 配置已写入本机并经握手验证、3 份项目级配置经脚本验证；其余界面内实测如实标「未实测」）；Goose 未核实配置格式，不写猜测步骤。
- 本机 `~/.workbuddy/mcp.json` 的 `xianling` 条目写入并原样拉起验证（`serverInfo.name=xianling`、7 tools、`CFG-OK`），保留原 `chatcut`。
- 同步：`docs/MCP.md` §2 链接教程与自检；README MCP 段与仓库结构。

## 2027-01-02（线灵17省赛）布局 + 部分布线（用户会话 9d3af69d）

**板子**：`D:/电气应用软件/PCB/线灵555练习板/线灵555练习板.eprj3` 里的 `线灵17省赛`（PCB uuid `a1ffcef5f7d7668e`，2 层，板框 4724.4×3149.6mil）。原状态：173 器件 / 656 焊盘 / 153 网 / 0 走线 / 0 过孔，全部器件坐标在板框外 = 没有布局（按 AGENTS.md §9 属「布局未定」，可先布局再布线）。

- **布局（已落盘到用户会话并 save）**：`out/17sheng/place.py` 生成 `placement.json`；173 件 = 顶层 151 + 底层 22，0 重叠 0 出界，面积占比 47.1%。要点：① 连接器/大件贴边、IC 按功能分区；② 多引脚器件留「逃逸环」（QFP/SOP U3/U6/U7/U8/U9/U10/U11/U15/U18 90mil，U17/R27/LCD1/CARD1 60mil），否则前排小件把 0.5mm 间距引脚封死（首版正是如此：纯静态障碍下 52/153 网布不通）；③ 22 个去耦电容**放底层**直接贴宿主 IC 电源脚下方（0805 宽 53mil，放顶层会挡住 3 个引脚），`check` 的 PLACE-DECAP-01 只剩 CARD1（TF 卡座被 `C*` 前缀误判）1 条 WARN 误报。
- **规则**：`python -m xianling rule out/17sheng/netlist.json --board out/17sheng/board.json` → `out/17sheng/rules.json` 153 条（jlc-2l-1.6；signal/other 10/6，power 12/6 + via 28/16，ground 12/6 + via 24/12，analog/clock 10/20）。
- **布线**：未用 autoRouting/DSN/SES。`out/17sheng/seq_route.py`：RouterGrid+NetRouter **硬障碍顺序布线**（短网优先，线宽取规则 10/12mil，过孔 24/12，2 层；`PLANE_NETS/POWER_NETS` 清空：2 层无内层平面，GND 按普通网走，且禁止回退 8mil）；`out/17sheng/rip_improve.py`：**拆掉阻挡网→重布**局部搜索（软路径找阻挡、≤4 个阻挡网整体拆掉重硬布、按「未连通连接数」净减才接受）。结果 `seq2_rip1.json`：4159 线 / 530 孔；MST 连接 460 条中已连 419 条（91.1%），153 网中 118 网全通、8 网部分、27 网空；EDA 落盘后 `getRatlines().total=41` 与离线一致。落盘 `out/17sheng/apply_route.py`（过孔/走线均按 50 条小批发命令，单次 JSON 超 ~32k 字符会 WinError 206）：530 孔 + 4159 线 0 失败，回读 4162 线（3 条被原生在交点切段）/530 孔，`save` saved=true。
- **原生 DRC**（落盘后 `pcb_Drc.check(true,false,true)`）：88 条 = **78 连接错误**（未布通的焊盘/过孔，对应 41 条飞线）+ **10 板框间距**（CN3..CN6 的 SMD 焊盘距板框 7.4mil < 11.8mil 共 8 条；DC1_4(VIN) 通孔焊盘/孔距板框 0mil < 11.8/6.9mil 共 2 条 → 布局贴边过近，需内移 DC1/CN3..CN6 后重布）。**无任何铜-铜间距/短路类违规**。
- **离线 check**（`check_seq2_rip1_final.json`）：FAIL（PASS 5 / WARN 82 / FAIL 2497）。PASS：DATA-GEOM / KEEPOUT-XTAL / OVERLAP / WIDTH-CURRENT / WIDTH-RULE。FAIL 分类：SPACING-01 2342 条**全部**是 analog/clock 类的 20mil 间距（line-line 1754 / line-via 482 / line-pad 91 / via-via 15）；**6mil 工艺间距 0 违规**。DANGLING-01 52 个端点（`_emit` 贴目标铜吸附留下的悬空/短桩端）。KEEPOUT-IND-01 15 条全是 L1(VDD/VDDA)/L2(VIN/VDC)/L3(+5V/$5N4196) 自身引脚网在焊盘外扩 24mil 接入走廊里的连线（RouterGrid 豁免了该走廊、check 没豁免）。DRC-NATIVE-01 88 条同上。WARN：ANGLE-01 81 处 90° 折角、PLACE-DECAP-01 1 条 CARD1 误报。
- **顺手修的工具 bug（258 tests OK）**：① `RouterGrid`/`NetRouter._emit`：前缀裁剪跨层时丢换层过孔 → 底层去耦焊盘到顶层同网铜的纯换层连接发空（'empty' 失败把 GND/VDD 卡死在几十个孤岛），补回被裁前缀里的换层过孔；② `check.py`：OVAL 焊盘按跑道形（stadium）精确判定（原按椭圆内切，焊盘两端角被误判悬空）；焊盘间距/端点落盘按器件层过滤（底面 SMD 焊盘不与顶层走线比间距，`extract` 增 `clayer`）。
- **诚实边界**：① 布线只完成 91.1% 连接，剩余 41 条飞线集中在 X/Y/Z 电机驱动（STEP/ENABLE/OUT1A/OUT2A）、TTL_CHx、LCD_*、CARD_D*、GND/VDD 少量孤岛（153 网中 35 网未全通）；② 模拟/时钟 20mil 间距未实现（栅格统一 6mil）；③ 板边间距 10 条待内移器件后重布；④ 未铺铜；⑤ 去耦在底层，需双面贴装；⑥ 本轮未再动 `四层板.eprj2`。
- **证据/产物**：`docs/evidence/route-17sheng-2027-01-02.json`；`out/17sheng/{placement.json,board_after_layout.json,rules.json,seq2_rip1.json,board_seq2_rip1.json,drc_seq2_rip1.json,check_seq2_rip1_final.json,layout.png}`。

## 2027-01-02（线灵17省赛 v3）按用户反馈重排布局（单面 173 件）+ GND 改「铺铜+缝合孔」+ 拆阻重布 32 条未通

**用户反馈**：① 3D 里器件摆位错、整体乱、中间紧密两边散；② GND 全用走线连在一起是错的，打孔铺铜即可。→ 推翻 v2 布局重新整板摆件，GND 退出布线网络、改双面铺铜+缝合过孔。

- **布局 v3**（`out/17sheng/place_v3.py` → `placement_v3.json`，`apply_layout_v3.py` 清旧铜 → 173 件移动+旋转回读 0 mismatch → save）：**173 件全放顶层（单面贴装）**，旋转 0°162 / 90°9 / 180°1 / 270°1；连接器贴四边（CN1/CN2/CN3..CN6/CN7/LCD1/CARD1/P2..P4/DC1/CN1）+ 中心分区（U18 主控、U5/U7/U11 驱动一行、左侧电源/运放、右侧通讯）。以 `3D Model Transform` 包围盒做 3D 本体校核（rx=90/270 交换宽高，U12 EC11 除外）→ **3D 本体重叠 0、出板 0**；焊盘回读最大偏差 0.02mil（U12 盾脚 EH 例外，EDA 自身不随旋转，以 EDA 为准）。`check` PLACE-DECAP 由 1 条变 **13 条 WARN**（单面后部分去耦距 IC 电源脚 155–459mil）。
- **布线**（`seq3_route.py` 不布 GND：152 网 → 106 通/46 阻，59 条连接未通；`v3_rip2.py` 改成**按 单/双/三/全 子集拆阻挡网**再重布，接受 26 次 → 未通 59→**32**，用 1502s）。落盘 `apply_route.py v3_rip2a`：433 孔 + 4478 线 0 失败（回读 4479 线：1 条交点切段）。**非 GND MST 347 条连 315 条 = 90.8%**，152 网中 125 全通/9 部分/18 空；未通仍集中在 X/Y/Z 驱动（STEP/ENABLE/OUT2A/X_RESET）、ADC_CH1/CH4、CARD_D2/D3、ECA/ECB、LCD、VDDA、VM。
- **GND 不再走线**：`v3_pour.py` 建 **GND_TOP + GND_BOT 整板铺铜**（solid，矩形内缩 13mil，(13,13)-(4711.409,3136.606)；fills 初值 233/74）。`v3_stitch2.py`：离线 RouterGrid 找「双面都无他网铜且孔距合法」格，按**原生 DRC 反馈迭代**给仍未连通的 GND 焊盘在近旁补缝合孔（12/24mil，含焊盘内过孔档），未连焊盘数必须严格下降才保留否则整轮回滚 → 接受 171 孔（82+34+28+27，r5 加 22 孔无改善回滚）。`v3_stub_plan.py` + `v3_final_apply.py`：删 39 个孤立 GND 缝合孔，给 7 个被围死焊盘（C19_2/C9_2/CARD1_10/U18_63/U7_18/U9_11/U9_9）补 12–499mil 短引线（22 线 + 4 孔）。最终 **GND 114 焊盘 89 个由铺铜/短引线连通、25 个仍孤立（23 SMD+2 TH），136 个 GND 过孔 26 个孤立**。
- **最终板**：**4501 线**（顶 2306/底 2195；10mil 3697/12mil 804；其中 GND 短引线 22）+ **569 孔**（全部 12/24；信号 433 + GND 136）+ **2 铺铜**；EDA 飞线 **63**（32 条非 GND 未通 + GND 剩余）；`save` saved=true、磁盘 `PCB.epcb2` 6.55MB。
- **原生 DRC**：113 叶 = GND 未连通 51（SMD 焊盘 23 + 通孔焊盘 2 + 过孔 26）+ 非 GND 未连通 62（=32 条未通连接端点）；**间距类 0 违规**（v2 的 10 条板框间距在 v3 布局后消失）。
- **离线 check**（`check_final_v3_rip2a.json`）：overall FAIL，PASS 5 / WARN 59 / FAIL 1523。FAIL = SPACING-01 **1371**（required 全为 20mil：line-line 955 / line-via 338 / line-pad 63 / via-via 15 → 工艺 6mil 间距 0 违规）、DANGLING-01 30、KEEPOUT-IND-01 9（L1/L2/L3 自身网在 24mil 接入走廊内，check 未豁免）、DRC-NATIVE-01 113。WARN = ANGLE-01 46、PLACE-DECAP-01 13。
- **事故与恢复**：缝合孔多轮 `rebuildAllCopperRegions`（每轮重建 300+ 铜区）把**用户 GUI 会话 9d3af69d 的渲染进程 OOM 打挂**（render-process-gone: oom，该窗口关闭）；崩溃前一次 save 已成功（4479 线/604 孔/2 铺铜）。收尾改用**无头会话 28ade856** 打开同一工程完成并关闭；另一用户窗口 21666bde（四层板）与本轮全程未动 `四层板.eprj2`。
- **诚实边界**：非 GND 32 条连接未通；GND 25 焊盘 + 26 孔仍孤立（铺铜被 4501 线切碎，近旁无合法孔位）；analog/clock 20mil 间距未实现；PLACE-DECAP 13 WARN；未铺其它网；`xianling/` 本轮无改动（脚本都在 `out/17sheng/`）。
- **证据**：`docs/evidence/route-17sheng-v3-2027-01-02.json`；渲染图 `out/17sheng/{layout_v3.png,board_final_v3_rip2a.png}`。
