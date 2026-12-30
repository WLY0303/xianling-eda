# 官方练习 · 555 呼吸灯练习板（阶段 1 验收用真实样本）

> 目的：按赛事官方练习要求，用嘉立创EDA专业版 CLI **从零新建工程** 做一块 555 无稳态 LED 闪烁板，
> 再用它来验收线灵阶段 1（地基）的脚本与数据契约。
> 实测环境：`lceda-pro 4.1.148.7025a4ca`（HALF_OFFLINE，已登录），2026-12-30。

## 1. 电路（NE555 无稳态多谐振荡器）

```
        VCC ──┬───────────┐
              │           │
             R1 1k       U1.8 VCC / U1.4 RESET
              │
   DIS(7) ────┤
              │
             R2 47k
              │
   THRES(6) ──┼──── U1.2 TRIG ── C1 10uF ── GND
              │
   CONT(5) ───┴── C2 100nF ── GND
   OUT(3) ──── R3 470R ──── LED1(A) ── LED1(K) ── GND
```

理论振荡频率约 `1.44 / ((R1 + 2·R2) · C1) ≈ 1.5 Hz`，LED 约 0.7 秒亮灭一次。

### 网表（`sch_Netlist.getNetlist('Protel2')` 实测导出）

| 网络 | 引脚 |
|---|---|
| VCC | U1-4(RESET)、U1-8(VCC)、R1-1 |
| DIS | U1-7(DISCH)、R1-2、R2-1 |
| THRES | U1-2(TRIG)、U1-6(THRES)、R2-2、C1-1 |
| CONT | U1-5(CONT)、C2-1 |
| OUT | U1-3(OUT)、R3-1 |
| LEDA | R3-2、LED1-2(A) |
| GND | U1-1(GND)、C1-2、C2-2、LED1-1(K) |

### BOM（全部取立创商城器件，料号为实测返回值）

| 位号 | 值 / 型号 | 封装 | 立创料号 |
|---|---|---|---|
| U1 | NE555PE4（TI） | PDIP-8 | C2859604 |
| R1 | 1kΩ ±1% 0603 | R0603 | C21190 |
| R2 | 47kΩ ±1% 0603 | R0603 | C25819 |
| R3 | 470Ω ±1% 0603（AC0603DR-07470RL） | R0603 | C227500 |
| C1 | 10uF 0805 | C0805 | C396737 |
| C2 | 100nF 50V 0603 | C0603 | C342974 |
| LED1 | 贴片LED 红色 0603 | LED0603-RD_RED | C9900008041 |

## 2. 怎么建出来的（全部走 CLI，无手工 GUI 操作）

1. **新建工程**：`eda.dmt_Project.createProject('线灵555练习板', 'xianling-555-practice', …, 'eprj3')`。
   - 半离线模式下工程直接落盘到 `APP_PROJECT_DIR/<友好名>/<友好名>.eprj3`（本机为 `D:\电气应用软件\PCB\线灵555练习板`），并自带 `Schematic1/P1` 与 `PCB1`。
   - 返回 `uuid` 后需 `openProject(uuid)` 才成为当前工程。
2. **原理图**：`openDocument(页面 uuid)` + `activateDocument` + `waitForDocumentReady` 后：
   - `lib_Device.search()` 找器件 → `sch_PrimitiveComponent.create(dev, x, y)`；
   - `sch_PrimitiveComponent.modify(id, { designator, x, y })` 改位号/坐标（`setState_*` 不落盘，实测无效）；
   - `sch_PrimitiveWire.create([[x1,y1,x2,y2], …], net)` 按网络画线；`sch_Document.save()` 后
     `sch_Netlist.getNetlist('Protel2')` 回读校验，7 个网络与上表完全一致。
3. **导入 PCB**：打开并激活 `PCB1` → `pcb_Document.importChanges()`，7 个器件带焊盘网络落到 PCB。
4. **布局**：`pcb_PrimitiveComponent.modify(id, { x, y, rotation })` 摆放 7 个器件（坐标单位 mil）。
5. **板框**：`pcb_PrimitivePolyline.create('', 11, createPolygon(['R', 280, 20, 1120, 1080, 0, 0]), 10, false)`
   → 1120 × 1080 mil（约 28.4 × 27.4 mm）。
6. **布线**：`pcb_PrimitiveLine.create(net, layer, x1, y1, x2, y2, width, false)`，顶层走全部信号（10 mil；VCC/GND 12 mil），
   GND 用 4 个过孔（`pcb_PrimitiveVia.create('GND', x, y, 12, 24)`）下底层汇流；
   共 36 段指令 → 原生交点切段后 38 段；`pcb_Document.save()`。
7. **DRC**：`pcb_Drc.check(true, false, true)` → **0 违规**。

### 过程中踩到的坑（都已写进 `docs/cli-notes.md`）

| 现象 | 原因 / 处理 |
|---|---|
| `sch_PrimitiveComponent.create` 报「放置未完成（可能处于只读模式…）」 | 传了 Schematic 的 uuid 而不是 **Page 的 uuid**；`openDocument(页面uuid)` 后正常 |
| `setState_Designator` 改了但重读又变回 `U?` | 状态设置不持久，必须用 `modify(id, { designator })` |
| 画完导线只剩 1 条、所有网络并成一个 | 同一侧引脚用了相同的竖直通道 x，共线重叠被合并短路；**每根引脚错开 40（10mil 单位）** 后正常，交叉不连通 |
| 删除后重建导线 | 必须先 `sch_PrimitiveWire.delete(ids)` 清干净再画，否则叠线 |
| `pcb_PrimitiveComponent.getState_Pads()` 没有坐标 | 焊盘几何要 `pcb_PrimitiveComponent.getAllPinsByPrimitiveId(id)` |
| DRC 报 `Clearance Error U1 to C1 (0mil)` | C1 离 DIP-8 本体太近，左移 60 mil 后消失 |
| DRC 报 `Connection Error (GND)` ×2 | 底层 GND 总线只画了 550→1240，480 处过孔的竖线终点悬空；补 `480→550` 一段后消失 |

## 3. 阶段 1 验收结果

| 验收点 | 命令 | 结果 |
|---|---|---|
| 最小链路闭环 | `python scripts/smoke_minlink.py --src "D:/电气应用软件/PCB/线灵555练习板/线灵555练习板.eprj3" --report docs/evidence/smoke-555-2026-12-30.json` | **PASS**：38 → 39 → 38 段，save 落盘、删除后回读消失 |
| 真实样本采集 | `python scripts/collect_sample.py --src "…/线灵555练习板.eprj3" --out examples/555` | **PASS**：7 器件 / 38 走线 / 4 过孔 / 1 板框 / 7 网络 / DRC 0 违规 |
| 数据契约校验 | `python scripts/validate_samples.py` | `board.json` ✅；`netlist.json` 初次 **FAIL** → 修复 schema 后 ✅ |
| CLI 骨架 | `python -m xianling --help` | 正常（四子命令仍为存根，退出码 2） |

### 本次测试发现并修复的问题

- **`schemas/netlist.schema.json` 的 `altLibs` 类型写错**：schema 要求 `array`，但 4.1.148 对两块真实板（蓝桥杯板 + 555 练习板）返回的都是对象 `{}`。
  已把 `altLibs` 放宽为 `["array","object"]` 并注明实测值；修复后两份 `netlist.json` 均通过校验。
- 结论：**schema 必须拿新板子反复撞**，只对一块板子验证会漏掉类型偏差。

## 4. 仓库里的产物

```
examples/555/
├─ board.json             # 7 器件 / 38 线 / 4 过孔 / 1 板框 / 7 网络
├─ netlist.json           # pcb_Net.getNetlist() 解析（7 器件，无 nets 字段）
├─ drc.json               # 0 组 0 条
└─ project/               # 555 练习板工程本体（.eprj3 + sch + pcb + panel），可直接用专业版打开
docs/evidence/smoke-555-2026-12-30.json   # 最小链路冒烟报告
```

## 5. 返工记录：原理图入框 + PCB 入框 + 45° 重布（2026-12-30）

按 `jlc-pcb-layout` skill 的规范对 555 板做了一轮返工，全部在嘉立创客户端（用户会话）里落盘：

### 5.1 原理图

- 问题：器件原本在 `x=3000~10000、y=5000~6200`，远在 A4 图框（`x∈[0,1170], y∈[0,825]`）之外；连线杂乱。
- 处理：器件重排到图框中部（`U1(400,430)`、`R1(600,600)`、`R2(600,500)`、`R3(470,330)`、`C1(240,310)`、`C2(480,500)`、`LED1(550,330)`，单位 10mil），删除旧线后重画 11 条水平/竖直折线 + 6 个 `VCC/GND` 电源地符号。
- 验证：`sch_Netlist.getNetlist('Protel2')` 回读 7 网络与设计完全一致：
  - GND: U1-1, C1-2, C2-2, LED1-1
  - THRES: U1-2, U1-6, R2-2, C1-1
  - OUT: U1-3, R3-1 ｜ CONT: U1-5, C2-1 ｜ DIS: U1-7, R1-2, R2-1 ｜ VCC: U1-4, U1-8, R1-1 ｜ LEDA: R3-2, LED1-2
- 截图中 7 个器件与导线全部落在 A4 图框内，标题栏在右下角。

### 5.2 PCB 布局（板框 x∈[420,1185]、y∈[135,880]，765×745mil，2 层）

| 位号 | 位置 (mil) | 旋转 | 说明 |
|---|---|---|---|
| U1 | (700, 500) | 0 | DIP-8 居中；底排 1-4 脚 y=344.5，顶排 8-5 脚 y=655.5 |
| R1 | (579.7, 780) | 0 | VCC–DIS，VCC 脚对 U1-8 竖直直连 |
| R2 | (735, 780) | 0 | DIS–THRES，紧邻 U1-7 / U1-6 |
| C1 | (905, 780) | 0 | 0805，THRES–GND（定时电容） |
| C2 | (1075, 780) | 0 | CONT–GND（控制端旁路），紧邻 U1-5 |
| R3 | (750, 215) | 0 | OUT–LEDA，在 U1-3 外侧 |
| LED1 | (930, 215) | 180 | LEDA–GND，旋转 180° 使 LEDA 焊盘朝左对准 R3 |

- 所有器件外框距板框 ≥ 45mil（≥ 1mm 建议值），同层 courtyard 间距 ≥ 25mil，器件重心偏移 < 5%。
- U1 器件外框实测比焊盘大（`y∈[267.8, 732.2]`），R3/LED1 外移到 y=215 才满足 EDA `Device to Device` 间距。

### 5.3 布线（44 段 + 4 过孔；信号 10mil，VCC/GND 12mil）

- **顶层**：VCC（U1-8→R1）、DIS、THRES、CONT、OUT、LEDA 全部单层走通；THRES 从 U1-2 绕左侧（x=470）上行接 U1-6 → R2-2 → C1-1。
- **底层**：VCC（U1-4→U1-8）、GND 汇流（V1→V4→V3→V2）。
- **GND**：U1-1、C1-2、C2-2、LED1-1 各经顶层短线到过孔（孔径 12mil / 外径 26mil，4 个），底层只做过孔到过孔连线。
- **全部拐弯 45° 倒角**（无 90° 直角、无 135° 急转、无锐角）；同网络等宽；无悬空线头；无异网短路。
- 走线坐标见 `docs/evidence/pcb-555-rewrite-snapshot-2026-12-30.json`。

### 5.4 校验结果

| 检查 | 工具 | 结果 |
|---|---|---|
| 原生 DRC | `eda.pcb_Drc.check(true,false,true)` | **0 组 0 违规** |
| 飞线 | `eda.pcb_Document.getRatlines()` | **total = 0**（全布通） |
| skill 规范检查 | `jlc-pcb-layout/scripts/check.py --gate` | **FAIL 0 / WARN 0**；UNKNOWN 2（无基准点、无高度数据）；INFO 1（丝印/死铜未判定） |

> 证据：`docs/evidence/pcb-555-rewrite-snapshot-2026-12-30.json`（快照，坐标已按板框原点归一化，courtyard 尺寸为估算值）、`docs/evidence/pcb-555-rewrite-check-2026-12-30.json`（check.py 输出）。

### 5.5 本轮踩的坑

- 板框 `['R',x,y,w,h,0,0]` 的 `(x,y)` 是上边沿、向 −y 延伸：原来写 `['R',280,20,1120,1080]` 实际覆盖 `y∈[-1060,20]`，整板出框。
- API 写入后飞线缓存是旧的，直接 DRC 会报假的 `Connection Error (GND)`；先 `startCalculatingRatline()` 再 DRC。
- 器件外框（Device）比焊盘大，`Device to Device` 间距按外框算。

### 5.6 铺铜与缝合孔（GND 顶层 + 底层）

按用户要求补上电源/地完整性收尾：两层 GND 实心铺铜 + 板边/空地缝合孔。

| 项 | 参数 |
|---|---|
| 顶层铺铜 | 网络 GND，层 1，`solid` 实心，不保留孤岛，优先级 0，边框线宽 10mil，名称 `GND_TOP` |
| 底层铺铜 | 同上，层 2，名称 `GND_BOTTOM` |
| 铺铜区域 | `['R',425,875,755,735,0,0]` → `x∈[425,1180], y∈[140,875]`（板框内缩 5mil） |
| 缝合孔 | 16 个 GND 过孔（孔径 12mil / 外径 26mil），加原有 4 个 GND 过孔共 **20 个** |

缝合孔布置（均经安全扫描：距板边 ≥35mil、距异网走线 ≥30mil、距焊盘 ≥55mil、避开器件外框）：

- 底边：`(470,170) (600,170) (1045,170) (1130,170)`
- 右侧列：`(1140,300) (1140,430) (1140,560) (1140,690)`
- 右侧内列：`(1000,360) (1000,500) (1000,640)`
- 左侧列：`(460,640) (460,760)`
- 顶边：`(560,845) (680,845) (790,845)`

校验结果（铺铜后重跑）：

| 检查 | 结果 |
|---|---|
| 原生 DRC | **0 组 0 违规** |
| 飞线 | **total = 0** |
| 铺铜重建 | 顶层 13 块填充 / 底层 5 块填充（主铜区各为 1 整块 + 焊盘连接小块） |
| skill check.py | **FAIL 0 / WARN 0**；UNKNOWN 2；INFO 1（同前） |

> 证据：`docs/evidence/pcb-555-pour-snapshot-2026-12-30.json`、`docs/evidence/pcb-555-pour-check-2026-12-30.json`。

### 5.7 GND 不走线，仅过孔 + 铺铜

按用户要求，GND 网络删除全部走线（12 段：顶层 4 段短线 + 底层 8 段汇流线），仅保留 20 个 GND 过孔（孔径 12 / 外径 26mil）；GND 焊盘（U1-1、C1-2、C2-2、LED1-1）由顶层/底层 GND 铺铜直接连接，缝合孔连通两层。

删除后走线 44 → 32 段（GND 0 段），重建铺铜、重算飞线、DRC 后：**飞线 0、DRC 0 违规、check.py FAIL 0 / WARN 0**。证据同上（`pcb-555-pour-*` 已按最终状态更新）。
