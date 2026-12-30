# 线灵 · CLI 实测笔记（版本绑定）

> 本文件只记录**在本机实测过**的行为。结论仅对下列版本成立，换版本必须重测。
>
> - 客户端：JLCEDA Pro（嘉立创EDA专业版）**4.1.148.7025a4ca**
> - 平台：Windows 11 / Git Bash（路径一律用正斜杠）
> - 运行模式：`HALF_OFFLINE`
> - 可执行文件：`D:/PCB/嘉立创v4/lceda-pro/lceda-pro.exe`
> - 实测日期：2026-12-30

## 0. 环境体检

```bash
lceda-pro doctor
# {"ok":true,"value":{"endpoint":"JLCEDAProc...","connected":true,"bridgeVersion":"4.1.148.7025a4ca","versionMatch":true,"resultChannel":true}}

lceda-pro mode query
# {"ok":true,"value":{"mode":"HALF_OFFLINE"}}

lceda-pro session list
# 有 2 个 origin:"user" 的会话（用户自己开的窗口，无工程）
```

要点：

- 客户端与桥版本必须一致（`versionMatch:true`），否则先重启客户端。
- **`origin:"user"` 的会话不要 close / abort**；脚本自己 `open` 出来的会话，用完必须 `session close --session <id> --destroy`。
- 输出统一信封 `{ok, value}` / `{ok:false, error}`；`invoke` 的 `ok:true` 只表示 JS 跑完了，**业务是否成功要看 `value`**。
- 命令行输出里可能混有 Electron 的 `ERROR:electron...` 噪声行，解析时只认以 `{` 开头的行。

## 1. 命令结构（4.1.148）

顶层只有这些命令组：`open / stop / doctor / session / mode / auth / invoke / functions / extension / doc / format`，**没有 `pcb` 子命令组**。

PCB 操作全部通过 **`invoke` 执行 JS**（`eda.*` 命名空间）完成：

```bash
lceda-pro invoke --session <id> --code-file op.js [--args '{"k":"v"}'] [--timeout 100000]
```

- `--code` 是 **async 函数体**，用 `return` 返回（JSON 序列化）。
- 长代码用 `--code-file`（Windows 命令行上限约 32KB，`--code "$(cat ...)"` 会 `ENAMETOOLONG`）。
- `--args` 必须是 JSON 对象，代码里用 `__CLI__.args` 取。

## 2. 打开工程

```bash
lceda-pro open --path "C:/.../17V2_EDA.eprj3" --headless true
# {"ok":true,"value":{"sessionId":"...","renderId":4,"path":"...","headless":true,"mode":"HALF_OFFLINE"},"durationMs":610}
```

- 实测 6MB 的 `.eprj3` 文件夹工程，headless 打开约 **0.6 秒**。
- **`open` 返回时工程还没加载完**：紧接着调 `getCurrentProjectInfo()` 会拿到 `null`、`getAllPcbsInfo()` 返回 `[]`，`waitForReady()` 也可能直接返回 `false`。不能把它当失败判据，要**轮询**到非空为止（脚本里轮询 30 秒）。
- 工程名会带上斜杠：该样本文件夹名（蓝桥杯模拟题）与 `.eprj3` 文件名（17V2_EDA）不一致时，`name` 读出来是 `/17V2_EDA`。判断工程请用 `uuid`，别用 `name`。
- **务必在临时副本上做实验**：`.eprj3` 文件夹工程与编辑器双向同步，写盘会直接改源文件。

## 3. 画布 API 的前置条件（重要）

直接 `eda.pcb_PrimitiveLine.getAll()` 会抛：

```
TypeError: Cannot read properties of null (reading 'map')
```

因为 headless 打开的工程里**没有任何 PCB 文档被打开并激活**。正确顺序：

```javascript
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();          // 本工程有 2 块: "PCB" / "PCB_1"
const tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
await eda.dmt_EditorControl.activateDocument(tabId);
const ok = await eda.dmt_EditorControl.waitForDocumentReady(pcbs[0].uuid, 30000); // true
const lines = await eda.pcb_PrimitiveLine.getAll();       // 713 段
```

官方 `doc api` 原话："打开文档是调用画布 API 的前置条件；网表、DRC、图元遍历、区域查询等接口仅对已打开并激活的文档有效"。

## 4. 写一段走线 + 回读

`eda.pcb_PrimitiveLine.create(net, layer, startX, startY, endX, endY, lineWidth, primitiveLock)`

| 参数 | 说明 |
|---|---|
| `net` | 网络名（可为 `''`） |
| `layer` | 铜层：`1`=顶层，`2`=底层，内层 15–44；非铜层直接抛 `INVALID_PARAM` |
| `startX/Y` `endX/Y` | 坐标（mil） |
| `lineWidth` | 线宽（mil），省略按 10 |
| `primitiveLock` | 是否锁定 |

实测（在 `PCB` 上，顶层，空白区域画 600mil 长、10mil 宽的线）：

```json
{"before":713,"id":"e91cfc049f329700","after":714,"found":true,"del":true,"afterDel":713}
```

- 返回值有 `getState_PrimitiveId()`，回读用 `getAll()` 后按 id 比对。
- 删除：`eda.pcb_PrimitiveLine.delete([id])` → `true`。

## 5. 写入不会自动落盘（必须显式 save）

实测：`create` 后等 **5 秒**，磁盘 `pcb/pcb.epcb2` 大小未变、无该 id → **没有自动持久化**。

```javascript
await eda.pcb_Document.save();   // 返回 true
```

save 后 `pcb.epcb2` 由 3187268 → 3187533 字节，文件里出现该 `LINE` 记录。**执行器每步写盘后必须 `save`，不能只靠时间等。**

## 6. 删除是写"墓碑"，不是删行

删除并 save 后，文件里那条 `LINE` 记录仍在，但**数据体为空**：

```
{"type":"LINE","ticket":40651,"id":"7e54bc3d1a13ad3f"}||
```

推论：

- **不能用"文件里 grep 到 id"判断线是否还在**，必须用 API 回读 `getAll()`。
- 账本对账要按"当前 `getAll()` 返回的 id 集合"比，而不是比磁盘文本或段数。

## 7. 交点会被原生切段（实测：会改写 primitiveId）

`create` 的 remarks 原文：*"走线与已有图元相交处会被原生分割（如调用 200 次可能得到 202 段），几何校验不能只比段数"*。

**实测（2026-12-30，同一块板顶层空网络，10mil 线宽）：**

| 操作 | 走线总数 | create 返回的 id 还在吗 |
|---|---|---|
| 基线 | 713 | — |
| 画 A（60000,60000→60600,60000） | 714 | 在 |
| 画 B（60000,60000→60400,60400，45°） | 715 | A、B 都在 |
| 画 C（60300,59000→60300,61000，与 A 相交） | **720** | **A、B、C 三个 id 全部消失** |

结论：

- **45° 走线可以创建**（create 未报错），角度约束要靠线灵自己查。
- 相交一次总数 +5：原图元被**重新切段并分配新 id**，不只是多出一段。
- 所以账本对账不能假设"create 返回的 id 会一直在"。收尾核账必须能解释"消失的 id 是否被最终铜覆盖"，否则会误报。
- **这直接决定了线灵账本的规则：按 `primitiveId` 集合对账 + 允许"切段豁免"。**

## 8. 其它有用的 API（已确认存在）

| API | 用途 |
|---|---|
| `eda.dmt_Project.getCurrentProjectInfo()` | 取 `uuid` / `name`（返回 `itemType, uuid, friendlyName, name, teamUuid, ...`） |
| `eda.dmt_Pcb.getAllPcbsInfo()` | 列出工程内所有 PCB（`name`, `uuid`） |
| `eda.pcb_PrimitiveLine.getAll()` | 回读全部走线 |
| `eda.pcb_PrimitiveLine.delete(ids)` | 删除（beta） |
| `eda.pcb_Document.save()` | 落盘 |
| `eda.dmt_EditorControl.openDocument / activateDocument / waitForDocumentReady` | 画布 API 前置 |
| `lceda-pro doc api --search <kw>` / `--class-name` / `--method-name` | 查 API（渐进式，别裸跑 `doc api` 全量） |
| `lceda-pro --mcp stdio` / `--mcp http --port 3030 --token <t>` | 内置 MCP 服务 |
| `lceda-pro format validate --file <path>` | 校验 `.esch2/.epcb2/.epan2` 源文件 |

## 9. 板级数据回读（阶段 1 追加，已实测）

样本板 `17V2_EDA.eprj3` 第一块 PCB（名 `PCB`），实测计数：**器件 94 / 走线 713 / 过孔 270 / 板框折线 1 / 网络名 67**。

### 9.1 器件 `eda.pcb_PrimitiveComponent.getAll()`

- 取状态的方法：`getState_Designator / getState_Name / getState_Footprint`（返回 `{libraryUuid, uuid, name}`）/ `getState_X / getState_Y / getState_Rotation / getState_Layer / getState_SupplierId / getState_AddIntoBom / getState_Manufacturer / getState_UniqueId / getState_Pads / getState_OtherProperty`。
- **`getState_Pads()` 返回 `[{primitiveId, net, padNumber}]`** —— 焊盘自带网络名，这就是"网络 → 引脚/焊盘"的权威来源。

### 9.2 过孔 `eda.pcb_PrimitiveVia.getAll()`

`getState_Net / getState_X / getState_Y / getState_HoleDiameter / getState_Diameter / getState_ViaType`（样本：hole 12、dia 24、type 0）。

### 9.3 板框 `eda.pcb_PrimitivePolyline.getAll()`

- 样本 1 条，`getState_Layer() === 11`（BOARD_OUTLINE）。
- **`getState_Polygon()` 返回的是对象不是数组**：`{"polygon":["R", 0, 2559.0551, 3149.6063, 2559.0551, 0, 78.7402]}`（矩形编码）。别直接 `.slice()`。
- 建板框不能用 `pcb_PrimitiveLine.create`，必须用 Polyline（API remarks 明示）。

### 9.4 网表 `eda.pcb_Net.getNetlist()`

- **返回的是 JSON 字符串**（样本 157214 字符），要 `JSON.parse`。
- 顶层 keys：`version(2.0.0) / projectId / components / designRule / netClass / equalLengthNetGroup / differentialPair / differentialPairGroups`。
- **没有 `nets` 字段**！连通关系在 `components[*].pinInfoMap` 与器件焊盘的 `net` 上（见 9.1）。
- 另有 `eda.pcb_Net.getAllNetsName()` → 67 个网络名（`GND, VBAT, VDD, +5V0, VBUS, ...`）。
- 器件项结构：`{props:{Footprint, Designator, Name, Description, DeviceName, FootprintName, Device, PCB Layer, ...}, footprintAttrKeys, pinInfoMap, altLibs}`。

### 9.5 原生 DRC `eda.pcb_Drc.check(true, false, true)`

- 返回**分组树**（`[{name, list:[{name, list:[叶子...]}]}]`），不是扁平数组；样本 2 组 / **7 条违规**，耗时约 **10 秒**。
- 叶子字段：`visible / errorType / errorObjType / ruleName / ruleTypeName / obj1{typeName,suffix} / obj2{...} / layer / explanation{str, param, errData} / objs / globalIndex / pos / parentId`。
- 样本里真实存在 `Clearance Error: Board Outline to TH Pad`（`minDistance 0mil, shouldBe >= 11.8mil`）——**这块样本板本身带违规**，后面做案例时可以直接拿它当反例素材，也说明 DRC 不能被当"永远通过"。
- 其它可用：`pcb_Drc.getDrcResult / checkDetailed / getNetRules / getAllNetClasses / getAllDifferentialPairs / getAllEqualLengthNetGroups`。

## 10. 从零建工程：原理图 → PCB → 布线（555 练习板实测）

完整过程见 `docs/practice-555.md`，这里只记 API 行为与坑：

- **新建工程**：`dmt_Project.createProject(友好名, 工程名, undefined, undefined, 描述)` → 返回 `uuid`；半离线模式立即落盘到 `APP_PROJECT_DIR/<友好名>/<友好名>.eprj3`，默认自带 `Schematic1/P1` 与 `PCB1`。之后要 `dmt_Project.openProject(uuid)` 才成为当前工程。
- **打开原理图**：必须 `openDocument(Page 的 uuid)`（不是 Schematic uuid），否则 `sch_PrimitiveComponent.create` 报「放置未完成（可能处于只读模式、缺少编辑权限…）」。
- **放器件**：`lib_Device.search('料号或关键字')` → 取命中项（含 `symbol`/`footprint`/`supplierId`）直接传给 `sch_PrimitiveComponent.create(dev, x, y, undefined, rot)`；**坐标单位 10mil**。
- **改位号 / 挪位置**：`setState_Designator` 不落盘（重读仍是 `U?`）；必须 `sch_PrimitiveComponent.modify(id, { designator, x, y })`。
- **读引脚坐标**：`sch_PrimitiveComponent.getAllPinsByPrimitiveId(id)` → `{pinNumber, pinName, x, y}`（引脚外端连接点）。
- **画导线**：`sch_PrimitiveWire.create(line, net)`，`line` 为 `[[x1,y1,x2,y2], …]`，每段必须水平/垂直且首尾相连；同 net 且端点相接的导线会被合并成一条。
  - **坑**：同一器件同侧多个引脚的竖直段若共线（同一个 x）会重叠合并 → 全部网络短路；按引脚顺序错开 40（10mil 单位）即可。
  - 交叉（X 型、非端点）不连通；T 型（端点落在另一段中间）连通。
- **网表校验**：`sch_Netlist.getNetlist('Protel2')` 返回 Protel2 文本（器件段 `[...]` + 网络段 `( net pin… )`）。
- **同步到 PCB**：打开并激活 PCB 文档后 `pcb_Document.importChanges()`（无参默认同 Board 的原理图）；返回 `true` 后 `pcb_PrimitiveComponent.getAll()` 可见器件与焊盘 net。
- **PCB 器件/焊盘**：`getState_Pads()` 只有 `{padNumber, net, primitiveId}`；**焊盘坐标**用 `pcb_PrimitiveComponent.getAllPinsByPrimitiveId(id)`（`{padNumber, net, x, y, layer, pad, hole…}`）。
- **板框**：`pcb_PrimitivePolyline.create('', 11, pcb_MathPolygon.createPolygon(['R', x, y, w, h, 0, 0]), 10, false)`，layer 11 = 板框层；单位 mil。
- **过孔**：`pcb_PrimitiveVia.create(net, x, y, holeDiameter, diameter)`，如 `('GND', x, y, 12, 24)`；通孔连接顶层与底层。
- **走线**：`pcb_PrimitiveLine.create(net, layer, x1, y1, x2, y2, width, false)`，layer 1 顶层 / 2 底层；与已有线相交处会被原生切段。
- **DRC 复测**：改完走线后 `pcb_Drc.check(true, false, true)`；本轮两次踩坑：
  - `Clearance Error: Device to Device (0mil)`：C0805 距 DIP-8 本体过近，左移 60mil 后消失；
  - `Connection Error: TH Pad / Via`：底层总线只画了 `550→1240`，`480` 处过孔的竖线终点悬空在 (480,80) 未落在总线上；补 `480→550` 一段后归零。

## 11. 待验证（下一阶段）

- [ ] 区域/间距查询 API（`pcb_*` 里找），用于 plan 的通道估算
- [x] 过孔创建 `pcb_PrimitiveVia.create(net, x, y, hole, diameter)`（555 板 4 个 GND 过孔实测可用，通孔换层连通，DRC 0 违规）
- [ ] 铺铜 / 文字 / 丝印相关 API（收尾用）
- [ ] `pcb_Drc.check` 的 `strict` / `userInterface` 参数差异与返回差异
- [x] 保存后立即读的一致性（`save()` 返回后 `getAll()` 回读与磁盘文件均已更新；冒烟脚本 38→39→38 可复现）
