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

- **新建工程（正确流程，2026-12-31 按官方 CLI 指南 8.2 / 9.5.1 核对并修订）**：模板见 `scripts/new_project.js`。
  1. `dmt_Project.createProject(友好名, 工程名, undefined, undefined, 描述, undefined, 'eprj3')` → 返回 `uuid`；半离线模式落盘到 `APP_PROJECT_DIR[0]/<友好名>/<友好名>.eprj3`（本机即 `D://电气应用软件//PCB//线灵USB拓展坞//`）。`createProject` **只建索引、不建任何文档**。
  2. 紧接着 `dmt_Project.openProject(uuid)` → `dmt_Project.waitForReady(uuid)` → 轮询 `getCurrentProjectInfo()` 直到 `data` 里出现带 `schematic.page.length && pcb` 的 Board；**默认的 Board1 / Schematic1 / P1 / PCB1 / Panel1 是首次打开时编辑器自动生成的，不要再手动 `createSchematic/createPcb/createBoard`**，否则会留下重复/悬空引用（`default_sheet` 指向已删页、`eprj3` 里出现不存在的页 uuid）。
  3. **工程目录不要事后手工 mv**：EDA 的本地工程索引在 `%USERPROFILE%\Documents\LCEDA-Pro\database\web.db` 的 `db_paths` 表（`getDbPath---projects` 也按它返回），手工移动目录后索引仍指向旧路径，用户在「最近工程/本地工程」点开就报 **「打开工程失败，database not exists」**（旧路径不存在时 EDA 把它当 `.eprj2` 数据库打开）。必须留在 `APP_PROJECT_DIR` 一级子目录下；要换位置就把新目录加进 `config.json` 的 `APP_PROJECT_DIR`，或在 GUI 的工程管理里移动。
  4. 2026-12-31 修复 `线灵USB拓展坞` 实例：工程曾被从 `D://电气应用软件//PCB//线灵USB拓展坞` 移到 `线灵555练习板\` 子目录 → 最近工程打开报 `database not exists`；处理 = 移回 `D://电气应用软件//PCB//线灵USB拓展坞`（并在 555 目录留目录联接）、`db_paths` 路径改回新位置并清掉 6 条指向已删临时目录的 555 探测记录、`default_sheet` 从悬空的 `d259806b940ad023` 改回 `78f247bc694d68cd`（P1）、`P1.esch2` 里 `annotate` 写的 41 条 TEXT 补 `strikeout:false`、1 条 RECT 的 `text` 子对象补 `value/groupId/locked`。修后 `format validate` esch2 `error 0`，CLI 重开验证 **287 线 / 59 过孔 / 3 铺铜 / 飞线 0 / DRC 0**。
- **打开原理图**：必须 `openDocument(Page 的 uuid)`（不是 Schematic uuid），否则 `sch_PrimitiveComponent.create` 报「放置未完成（可能处于只读模式、缺少编辑权限…）」。
- **放器件**：`lib_Device.search('料号或关键字')` → 取命中项（含 `symbol`/`footprint`/`supplierId`）直接传给 `sch_PrimitiveComponent.create(dev, x, y, undefined, rot)`；**坐标单位 10mil**。
- **改位号 / 挪位置**：`setState_Designator` 不落盘（重读仍是 `U?`）；必须 `sch_PrimitiveComponent.modify(id, { designator, x, y })`。
- **读引脚坐标**：`sch_PrimitiveComponent.getAllPinsByPrimitiveId(id)` → `{pinNumber, pinName, x, y}`（引脚外端连接点）。
- **画导线**：`sch_PrimitiveWire.create(line, net)`，`line` 为 `[[x1,y1,x2,y2], …]`，每段必须水平/垂直且首尾相连；同 net 且端点相接的导线会被合并成一条。
  - **坑**：同一器件同侧多个引脚的竖直段若共线（同一个 x）会重叠合并 → 全部网络短路；按引脚顺序错开 40（10mil 单位）即可。
  - 交叉（X 型、非端点）不连通；T 型（端点落在另一段中间）连通。
- **网表校验**：`sch_Netlist.getNetlist('Protel2')` 返回 Protel2 文本（器件段 `[...]` + 网络段 `( net pin… )`）。
- **原理图标注方框（`xianling annotate` 的 `frames`）**：`sch_PrimitiveRectangle.create(x, yTop, w, h, radius, 0, color, 'none', 1, 0, null)`，**yTop 是上边、矩形向下延伸 h**（与坐标轴方向相反，写坐标时按 `y2` 上边、`y1` 下边传）；`sch_PrimitiveText.create(x, y, content, rot, color, null, fontSize, bold, false, false, 1)` 是**左上锚点**、文字向右向下排。清旧标注时删页上全部 TEXT/RECT 再重建，因此方框和面板框都走同一段脚本，重复执行幂等。
- **重排原理图器件（不破连通）**：先删全部 WIRE → `sch_PrimitiveComponent.modify(id, {x, y})` 挪器件 → 保存 → 按 `getAllPinsByPrimitiveId` 读到的引脚坐标逐引脚重建水平短线（网名由导线上的 NET 属性自动带出）→ 保存。校验 = 重排前后 `getNetlist('Protel2')` 逐字节一致 + `sch_Drc.check(true,true,false)` 0 项。
- **网络名标签（NET）是 WIRE 的 ATTR 子对象**，不在 `sch_PrimitiveAttribute.getAll()` 里；锚点 = 短线中点、**左对齐向右延伸**，所以左侧引脚的网络名会压住脚号/脚名——左侧短线长度要按网络名长度加长（本板 7 字符以上 60、6 字符 50、5 字符 40，USB1 的 `VBUS IN` 用 85）；位号文字底部锚点向上、型号/值顶部锚点向下。
- **原理图 API 的会话要求**：`sch_PrimitiveComponent/Rectangle/Text` 只在「可见且已激活原理图页」的会话可用；`lceda-pro open --no-headless` 新建的 CLI 会话里 `activateDocument` 返回 false、`getAll` 报 `DOCUMENT_NOT_ACTIVE`，直接复用用户已打开该工程的会话（本轮 `72a27366`）即可，用完不要关用户会话、自建会话记得 `session close --destroy true`。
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

## 12. 修改已有工程：原理图入框 + PCB 入框 + 45° 重布（2026-12-30 实测）

对 `线灵555练习板` 做了一轮「按 jlc-pcb-layout 规范返工」，新踩到的 API 行为：

- **原理图图框**：图框是 `sch_PrimitiveComponent.getAll()` 里一个 `ComponentType:"sheet"` 的器件（`Drawing-Symbol_A4`，无位号，位于 `(0,0)`，`OtherProperty.Width/Height = "1170"/"825"`）。图框不是报错对象；**器件要落在 `x∈[0,1170]、y∈[0,825]` 的图纸范围内**才算在画布内（原理图坐标单位 10mil）。
- **原理图连线**：`createNetLabel`（beta）实测返回 `null` 不可用；网络名靠 `sch_PrimitiveWire.create(line, net)` 的 `net` 参数 + `createNetFlag('Power'|'Ground', net, x, y, 0, false)`。改完用 `sch_Netlist.getNetlist('Protel2')` 核对 7 个网络与设计一致。
- **PCB 器件移动**：`pcb_PrimitiveComponent.modify(id, { x, y, rotation })` 可用（beta）；焊盘会跟着走，之后必须重新 `getAllPinsByPrimitiveId(id)` 取焊盘新坐标再布线。`rotation` 传 180 后 LED 焊盘顺序对调（读回为准）。
- **板框 `['R', x, y, w, h, rot, 0]` 的方向**：`(x, y)` 是矩形**上边沿**，高度向 **−y** 延伸（skill 文档已写明，这次实测确认）。
  - 想把板框放在 `x∈[420,1185]、y∈[135,880]`，要写 `['R', 420, 880, 765, 745, 0, 0]`；
  - 之前写成 `['R', 280, 20, 1120, 1080, 0, 0]` 实际覆盖 `y∈[-1060, 20]` → 整块 PCB 在板框外（这正是「PCB 没在板框内」的根因）。
  - 改板框：`pcb_PrimitivePolyline.delete([id])` 后重新 `create`。
- **⚠ API 写入后飞线/连通性缓存是旧的**：用 API 批量建线、过孔、移器件后直接 `pcb_Drc.check(true,false,true)` 会报一堆假的 `Connection Error: (GND) xxx is disconnected`（重开文档、保存都消不掉）。
  - 解法：`await eda.pcb_Document.startCalculatingRatline()` → 等约 1s → `const r = await eda.pcb_Document.getRatlines({limit:200}); r.total === 0` 确认全布通 → 再跑 DRC 即为 0 违规。
  - `getRatlines()` 分页返回 `{items:[{net,startId,endId,start,end,length}], total, hasMore}`；`getAllPrimitivesByNet` / `pcb_Net.getNetlist('JLCEDA_PRO')` 实测会卡到 invoke 超时，别在排查里用。
- **DRC `pos` 单位**：返回的 `pos` 数值约为画布 mil 坐标的 **1/10**（如走线中点 `(944.4, 802.5)` 报 `pos {x:94.44, y:80.25}`），换算时注意。
- **`Device to Device` 间距用的是器件外框（比焊盘大）**：DIP-8 的器件框实测 `y∈[267.8, 732.2]`（中心 500，半高约 232mil）、`x∈[511, 889]`。R3/LED1 放 y=250 时压到 U1 外框报 `Clearance Error (0mil, shouldBe >= 3.9mil)`；外移到 y=215 后消失。排件时按「器件外框 ≥ 40mil」留距。
- **线被自动合并**：两条首尾相接且共线的线会被原生合并成一条（43 条 create → 回读 42 条）。分段数对账时要把合并算进去；对 `check.py` 来说合并后反而是好事（同一直线无折点）。
- **`check.py` 的直角判据**：它配对同 net 同层共享端点的两段，算「回退方向 vs 前进方向」夹角，≤95° 即报 `TY-6.5.6-12`。所以：**拐弯必须 45°（内角 135°）**，90° 拐角和 135° 急转（V 字）都会被抓；T 型搭接只要主干是整段（端点不在交点）就不会误报。
- **视图**：`dmt_EditorControl.zoomToRegion(left, right, top, bottom, tabId)` 可缩放到板框区域（PCB 单位 mil），方便截图/给人看。

## 13. 铺铜与缝合孔（2026-12-30 实测）

- **铺铜创建**：`await eda.pcb_PrimitivePour.create(net, layer, complexPolygon, pourFillMethod, preserveSilos, pourName, pourPriority, lineWidth, primitiveLock)`（beta，9 个参数）。
  - 示例：`eda.pcb_PrimitivePour.create('GND', 1, poly, 'solid', false, 'GND_TOP', 0, 10, false)`；`layer` 1=顶层、2=底层；`pourFillMethod` 取 `'solid' | 'GRID' | 'GRID45'`。
  - `complexPolygon` 用 `eda.pcb_MathPolygon.createPolygon(['R', x, y, w, h, 0, 0])` 构造，`(x,y)` 同样是上边沿、向 −y 延伸。
  - 同一 `region` 数组要分别 `createPolygon` 两次给两层用，别复用同一个对象。
- **重建铜区**：`await eda.pcb_PrimitivePour.rebuildAllCopperRegions()` → 返回 `IPCB_PrimitivePoured[]`（按铺铜边框分组，无结果的不出现）。创建铺铜/改过孔后必须调用它，否则铜皮不生成。
- **读取填充**：`const poured = await pour.getCopperRegion()` → `poured.getState_PourFills()` 返回 `[{path:{complexPolygon:[[x,y,'L',x,y,...],...]}, lineWidth, fill, id}]`。
  - 实心铺铜的主铜区是**一整块大多边形**，其余小块是焊盘/过孔连接条与避让切块；顶层 13 块 / 底层 5 块属正常（被走线切割）。
  - `path.complexPolygon` 的坐标数值与 mil 板框坐标不是同一量纲（数值约 43.4..117.1，对应 425..1180mil 区域），只适合判「有没有整块铜」，别直接当 mil 用。
- **缝合孔**：就是普通 GND 过孔，`eda.pcb_PrimitiveVia.create('GND', x, y, 12, 26)`（孔径 12 / 外径 26mil），铺铜重建后自动并入地铜。
- **顺序**：建铺铜 → 建缝合孔 → `rebuildAllCopperRegions()` → `startCalculatingRatline()` → `save()` → `pcb_Drc.check(true,false,true)`。实测 DRC 0、飞线 0。
- **GND 可以不走线**：铺铜重建后 GND 焊盘与过孔由铜皮直接连通；实测删除全部 GND 走线后 `getRatlines().total` 仍为 0、DRC 0 违规，说明飞线/DRC 把铺铜算作连通。

## 14. 阶段 1 清单补录：CLI 命令实测 + 撤销能力复核（2026-12-30）

以本机 `lceda-pro`（4.1.148.7025a4ca）实际输出为准，逐条记录：

### 14.1 `lceda-pro --help`

顶层命令组（实际输出）：

```
activate / open / stop / doctor
session  (list | close | abort)
mode     (switch | query)
auth     (status)
invoke / functions
extension (install | uninstall | set-status)
doc      (api | external | format)
format   (validate)
```

→ **没有 `pcb`、`line`、`via`、`components` 之类子命令**；PCB 读写只能 `invoke` 跑 JS（`eda.*`）。

### 14.2 `lceda-pro pcb --help`

不报错，直接回落到顶层 help（同上），进一步确认没有 `pcb` 命令组。

### 14.3 `lceda-pro --search line`

匹配 10 条，全部是描述里含 "line / online" 字样的无关命令（`auth.status`、`extension.set-status`、`mode.query`、`mode.switch`、`doc.api`、`doc.format`、`doc.external`、`session.*`、`format.validate`），**没有 line 子命令** → 画线只能走 `invoke`（`eda.pcb_PrimitiveLine.create`）。

### 14.4 "无 undo" 复核：CLI 无 undo 命令，但画布 API 有命令组撤销（beta）

- CLI 层：`--help` 命令列表无 undo/redo；`lceda-pro --search undo` 只匹配到无关命令 → **命令行没有 undo**。
- API 层（`doc api --search undo` / `redo`）：`PCB_Document.undoLastCommandGroup()`、`redoLastCommandGroup()`、`beginCommandGroup(name)`、`commitCommandGroup(groupId)`、`rollbackCommandGroup(groupId)`，均 `beta`，备注 `ADD since EDA v4.1.93`。
- 实测（临时副本 headless，基线 38 段线，证据 `docs/evidence/undo-2026-12-30.json`）：

| 实验 | 操作 | 结果 |
|---|---|---|
| A 直接 create 后撤销 | create 一条线（38→39）→ `undoLastCommandGroup()` | 返回 `true`，**回到 38，新线 id 消失** |
| B 命令组撤销/重做 | `beginCommandGroup` → create（39）→ `commitCommandGroup`(true) → `undoLastCommandGroup`(true) → 38，id 消失 → `redoLastCommandGroup`(true) → 39，id 回来 |
| C 未提交组回滚 | `beginCommandGroup` → create（39）→ `rollbackCommandGroup`(true) → 38，id 消失 |

结论（修正立项时的说法）：**"EDA 没有 undo"只对 CLI / 菜单层成立；4.1.93+ 的画布 API 提供命令组粒度的撤销/重做（beta），单次 create 与已提交命令组都能撤销，未提交组可回滚**。

对线灵的影响：

- `route` 的失败回退可用 `beginCommandGroup → 逐段落笔 → 失败 rollbackCommandGroup / 成功 commitCommandGroup`，比"先删后画"更干净；但仍是**组粒度**，不能回退到组内某一步，且 beta 行为随版本可能变。
- 账本对账仍按 `primitiveId` 集合（切段会改 id，见 §7），不能依赖 undo。

### 14.5 交点切段 / 落盘延迟

- 交点切段：见 §7 实测表（画 C 与 A 相交后总数 713→720，A/B/C 三个 id 全部消失）。
- 落盘：见 §5（create 后等 5 秒磁盘未变，`save()` 后才写入磁盘）。

### 14.6 CLI 骨架与冒烟复核

- `python -m xianling --help` → 列出 `rule / plan / route / check` 四个子命令；未实现子命令返回退出码 **2**（实测 `rule`、`check` 均 exit=2）。
- `python scripts/smoke_minlink.py --src "examples/555/project/线灵555练习板.eprj3"` 一条命令跑通：**PASS**（38→39→38，回读命中、落盘命中、删除后消失），报告见 `docs/evidence/smoke-555-2026-12-30.json`。

## 15. 规则写回 API 实测（`pcb_Drc` 网络类 / 规则配置 / 差分对，2026-12-30）

环境：`lceda-pro` 4.1.148.7025a4ca，临时副本 headless 会话实测；探针脚本产物在 `docs/evidence/writeback-*`。

### 15.1 可用方法（均 `beta`，返回 Promise）

| 方法 | 签名 / 返回 | 实测结论 |
|---|---|---|
| `pcb_Drc.getCurrentRuleConfiguration()` | `{name, config}` | 当前配置（555 板为 `JLCPCB Capability(Two Layers Board)`）；`config` 分 `Spacing / Physics / Plane / Expansion / Copper Analysis / Drill Hole Analysis / Silkscreen Analysis / Solder Mask Analysis` 段，长度单位 mm |
| `pcb_Drc.overwriteCurrentRuleConfiguration(config)` | `bool` | 传入 `config` 整体覆写，返回 `true`；新增规则条目写进 `config.Physics.Track[规则名]` 等位置即可，重读/重开均存在 |
| `pcb_Drc.getNetRules()` | 数组：`{type:'netClass'|'net'|'equalLengthGroup', name, ...规则字段, sub?}` | 规则字段是**规则名字符串**（`'default'` = 用默认规则，`null` = 未设置）；网络类成员不出现在顶层，只在 `sub` 里 |
| `pcb_Drc.overwriteNetRules(netRules)` | `bool` | 整体覆写；数组须保留等长组条目 |
| `pcb_Drc.createNetClass(name, nets, color)` | `bool`，`color={r,g,b,alpha}` 0-255 整数或 `null` | 实测 `createNetClass('XL_POWER', ['VCC'], {r:255,g:100,b:0,alpha:255})` → `true`；同名重复创建失败/冲突，需先 `deleteNetClass` |
| `pcb_Drc.deleteNetClass(name)` / `getAllNetClasses()` | `bool` / `[{name,nets,color}]` | 可用；删除后 `getNetRules` 中该类条目消失 |
| `pcb_Drc.createDifferentialPair(name, posNet, negNet)` / `deleteDifferentialPair(name)` / `getAllDifferentialPairs()` | `bool` / `[{name,positiveNet,negativeNet}]` | 用**不存在的网络**调用返回 `false`（不抛异常）→ 可作失败注入点验证回滚 |
| `pcb_Drc.getNetByNetRules()` / `overwriteNetByNetRules()` / `getRegionRules()` / `overwriteRegionRules()` | — | 本次未用 |

### 15.2 规则名怎么来（关键）

- `getNetRules()` 字段值 = 规则配置里的**条目键名**：`Track` → `config.Physics.Track[名]`（默认 `copperThickness1oz` / `copperThickness2oz`）；`Via Size` → `config.Physics['Via Size'][名]`（默认 `viaSize`）；`Safe Spacing` → `config.Spacing['Safe Spacing'][名]`（默认 `copperThickness1oz`）；`Differential Pair` 不是 netRules 字段，只有全局 `config.Physics['Differential Pair'].differentialPair` 一套。
- 自定义线宽/过孔/间距的做法：克隆默认条目 → 改 `editName`、`isSetDefault=false`、改 `form` 数值 → 挂到对应分类下 → `overwriteCurrentRuleConfiguration(config)`。
  - Track 条目形如 `{editName, unit:'mm', isSetDefault, form:{status:1, data:{'1':{minValue, defaultValue, maxValue}}}}`；
  - Via Size 形如 `form:{viaOuterdiameterMin/Default/Max, viaInnerdiameterMin/Default/Max}`；
  - Safe Spacing 是 13 行三角矩阵 `tables['1'].content[row][col]`，`content[0][0]` 即 Track↔Track。
- 写 `netRules` 时**类条目和每个 `sub` 条目都要写同一套字段**（只改一处会在增删成员时被同步覆盖）；字段名是 `Track` / `Via Size` / `Safe Spacing`。
- 不存在的规则名写入不报错，只会变成悬空引用 → 写回后必须回读校验。

### 15.3 落盘形态（`.epcb2` 源文件里能看到）

- 新规则：`{"type":"RULE","id":"[\"RULE\",\"TRACK\",\"XL_W_12mil\"]"}||{"ruleState":"NORMAL","ruleContext":{...}}`（文件内 Track 数值按 mil 存：`stroMin/stroDef/stroMax`）。
- 选择器：`{"type":"RULE_SELECTOR","id":"[\"RULE_SELECTOR\",[\"NET_CLASS\",\"XL_POWER\"]]"}||{"ruleKeyValue":{"TRACK":"XL_W_12mil","RADIUS":"XL_VIA_12_26"}}`（`RADIUS` 对应 Via Size；`NET` 级同结构）。
- 网络：`{"type":"NET","id":"[\"NET\",\"VCC\"]"}||{"netType":"XL_POWER","specialColor":"#ff6400",...,"differentialName":null}`；差分对写入 `differentialName` 与 `isPositiveNet`。
- 默认差分规则改写体现为 `RULE/DIFFER_ENTAIL/differentialPair` 的 `stroWidth/spacing` 数值变化（如 10.3/6）。

### 15.4 命令组回滚**不覆盖** `pcb_Drc` 写操作（重要）

- 实测：`beginCommandGroup('xianling_wb_test')` → `createNetClass('XL_ROLLBACK', ...)` → `rollbackCommandGroup(gid)` 返回 `true`，但 `getAllNetClasses()` 里 **`XL_ROLLBACK` 仍在**（命令组只回退画布图元，不回退规则/网络类/差分对）。
- 因此写回的回滚必须是**快照恢复**：写前 `getCurrentRuleConfiguration + getNetRules + getAllNetClasses + getAllDifferentialPairs` 存内存 → 失败时删除本次新建的网络类/差分对（被替换的同名项按快照重建）→ `overwriteNetRules(原快照)` → `overwriteCurrentRuleConfiguration(原配置)` → `save()`。
- 实测回滚结果：新建 3 个网络类 + 2 条 Track + 2 条 Via 规则后注入非法差分对触发失败 → 回滚步骤「删除 XL_POWER / XL_GROUND / XL_SIGNAL → 恢复规则配置 → 恢复网络规则 → 保存」，重开工程：网络类 0、Track 规则仅 `copperThickness1oz/2oz`、Via 仅 `viaSize`、差分对 0、DRC 0。

### 15.5 写回后校验

- 写回并 `save()` 后重开工程回读：网络类 / 规则条目 / netRules / 差分对全部保留；555 板写入 12mil/10mil Track 规则与 12/24、16/28 过孔规则后，飞线 0、原生 DRC 0 违规（现有走线 10/12mil 与新规则一致）。
- `save()` 后立即回读可能读到内存态，验证持久化必须**关会话重开**（本次已做，见 `docs/evidence/writeback-555-reopen-2026-12-30.json`）。
- 注意：`open --path` 是直接打开目标工程；若嘉立创EDA 桌面端同时打开了该工程，两边内存态可能互相覆盖，写回前建议先关闭桌面端里的该工程（本次证据均在副本上执行）。

## 16. W4 `route` / `check` 新用到的画布 API 实测（2027-01-01，lceda-pro 4.1.148）

- **走线读几何**：`pcb_PrimitiveLine.getAll()` 逐条 `getState_PrimitiveId / getState_Net / getState_Layer / getState_StartX / getState_StartY / getState_EndX / getState_EndY / getState_LineWidth`（mil，全部可读）。
- **过孔读几何**：`pcb_PrimitiveVia.getAll()` → `getState_PrimitiveId / getState_Net / getState_X / getState_Y / getState_HoleDiameter / getState_Diameter`。
- **铺铜读状态**：`pcb_PrimitivePour.getAll()` → `getState_PrimitiveId / getState_Net / getState_Layer / getState_PourName`；铺铜填充数用 `const cr = await pour.getCopperRegion(); (cr && cr.getState_PourFills() || []).length`（**拿不到 cr 或 fills=0 表示没填上铜**）。
- **焊盘几何**：`pcb_PrimitivePad.getAll()` → `getState_PadNumber / getState_Net / getState_X / getState_Y / getState_Layer / getState_Rotation / getState_Pad / getState_Hole`。`getState_Pad()` 形如 `['RECT',w,h,0]` / `['ELLIPSE',w,h,0]` / `['OVAL',w,h,0]` / `['POLYGON',[x,y,...]]`（POLYGON 取点集包围盒中心）；`getState_Hole()` 非空即通孔焊盘（U1.1 TH Pad 用 `getState_Hole` 判定为 through）。焊盘无位号 getter，按 `primitiveId` 前缀以器件 `pcb_PrimitiveComponent.getState_PrimitiveId()` 归属（器件有 `getState_Designator/X/Y/Layer/Rotation`）。
- **板框读法**：`pcb_PrimitivePolyline.getAll()` 里 `getState_Layer() === 11` 的那条，`getState_Polygon()` 返回 `{polygon:['R',x,y,w,h,0,0]}`（矩形）或折线点列。
- **铺铜创建 / 重建（beta）**：`pcb_PrimitivePour.create('GND', 2, poly, 'solid', false, 'BOT_GND', 0, 10, false)` 9 参数；`poly = eda.pcb_MathPolygon.createPolygon(['R', x, y, w, h, 0, 0])` 或点列 `[x0,y0,'L', x1,y1, x2,y2, ...]` 都能创建成功（返回对象）。创建后必须 `await eda.pcb_PrimitivePour.rebuildAllCopperRegions()`（返回按铺铜分组的数组，**长度 0 = 没生成铜区**）。
  - **⚠ 铺铜是否填上取决于板框 layer 11 是否真的包住铺铜区域**：555 工程原板框 `['R',280,20,1120,1080,0,0]` 按 `'R'` 语义（y 为上边沿、向 −y 延伸）实际覆盖 `y∈[-1060,20]`，而器件/焊盘在 `y∈[344,950]` → 全部落在板框外；此时 `create` 照样返回成功、`rebuildAllCopperRegions()` 返回空、`getCopperRegion()` fills=0，飞线保持 3 条、DRC 报 5 条 `Connection Error (GND)`（焊盘/过孔与铺铜不连通），DRC/check 都只看到"铜不存在"。把板框改成 `['R',280,1100,1120,1080,0,0]`（覆盖 y 20..1100）后重建：`rebuildAllCopperRegions()` 长度 1、fills=5、飞线 0、DRC `[]`。
  - 结论：**给板子铺铜前先用 `getCopperRegion().getState_PourFills()` 验证 fills>0**；铺铜不连通时先查板框方向，别急着怀疑网络/层号。
- **删铜**：`pcb_PrimitiveLine.delete([ids])` / `pcb_PrimitiveVia.delete([ids])` / `pcb_PrimitivePour.delete([ids])` 传 id 数组，返回 `true`；`pcb_PrimitivePolyline.delete([id])` 可删板框重建（555 临时副本实测 38 线 + 4 过孔一次删除 → save → 重开 0 线 0 孔）。
- **落盘屏障**：`await eda.pcb_Document.save()` 返回 `true`；磁盘侧以 `pcb/*.epcb2` 的 `(mtime, size)` 变化为证（本次路线 39 次成功动作 `disk.changed` 均为 `true`，文件大小逐步 179KB→188KB 级变化）。`--project` 打开的 headless 会话用完 `session close --session <S> --destroy`；`--session` 复用会话不关闭。
- **DRC 返回**：无违规 `pcb_Drc.check(true,false,true)` 返回 `[]`；有违规返回数组（每项 `{errorType, ruleName, obj1:{typeName, suffix}, net, explanation:{str}, ...}`），本次铺铜未连通时 5 项全是 `Common | {obj1} is disconnected from other objects of the same network | SMD Pad(GND): C2_2 / TH Pad(GND): U1_1 / Via(GND): e8/e9/e10`。
- **飞线**：`await eda.pcb_Document.startCalculatingRatline()` 后等待再 `getRatlines({limit: 1..1000})` → `{total, items, hasMore}`；改过板框/铺铜后必须重算再读，否则可能是旧缓存。
- **铺铜/删铜后的 id**：本次真实落线 35 段 / 3 过孔 / 1 铺铜全程无交点切段（resplit 0、39↔39）；若同网 T 接会改写 id，以 `getAll()` 回读的 primitiveId 集合为准。

## 17. W4.5 `boards` / `snap` / `reuse`：工程树、找板、批量移植实测（2027-01-01，lceda-pro 4.1.148）

### 17.1 工程树 / 找板

- `eda.dmt_Project.getCurrentProjectInfo()` → `{itemType, uuid, friendlyName, name, teamUuid, folderUuid, description, data[], collaborationMode}`；`data[]` 每项是 `{itemType:'Board', name, schematic{itemType:'CBB Schematic', name, uuid, page[{itemType:'Schematic Page', uuid, name, showTitleBlock, titleBlockData}]}, pcb{itemType:'PCB', name, uuid, parentBoardName, parentProjectUuid}, parentProjectUuid}`。
  - **板条目没有 `uuid` 字段**（只有 板名 / 原理图 / PCB / parentProjectUuid）；板 uuid 只有 `dmt_Board.getCurrentBoardInfo()` 给（当前板 `uuid`）。所以列表里其它板的 `boardUuid` 只能留空（不猜）。
  - **刚 `open --path` 后立刻调 `getCurrentProjectInfo()` 可能是 `undefined` 或 `data:null`**，要轮询（实测约 0.5~7.5s 后 `data.length=2`），且首次调用可能直接抛错 → 轮询体每次 `try/catch`。
  - `data[i].name` 里板名不带斜杠；工程 `name` 会带斜杠（`/四层板`），请用 `friendlyName` 展示、`uuid` 判定。
- `eda.dmt_Pcb.getAllPcbsInfo()` → `[{itemType:'PCB', uuid, name, parentBoardName, parentProjectUuid}]`（用 `parentBoardName` 把 PCB 归到板）；`getCurrentPcbInfo()` → 当前聚焦的 PCB（`{uuid, name, parentBoardName}`）；`getCurrentBoardInfo()` → 当前聚焦的板。
- 实测（`D:/PCB/蓝桥杯模拟题/四层板.eprj2`，2 块板）：板「梁山」→ 原理图 `Schematic`(2 页 core/interface) + PCB `PCB`(uuid `89309c6f9fe72039`)；板「线灵梁山」→ 原理图 `Schematic_1`(2 页) + PCB `PCB_1`(uuid `b0bfb007d6f44a5e`，当前聚焦)。**同一工程两块板：`梁山` 已布 1187 线/295 孔/16 铺铜；`线灵梁山` 0 线 0 孔 0 铺铜、85 器件全在板框外堆放。**
- 选板规则（`xianling/project.py::select_board`）：`--board`/`--pcb` 精确→唯一子串；两者同给必须指向同一块板；都不给取**当前聚焦板**，没有聚焦且只有一块板才用它；多板无聚焦 → 报错列候选（不默默挑第一块）；没挂 PCB 的板 / 游离 PCB 都报错并说明。

### 17.2 器件搬运 / 焊盘几何

- `eda.pcb_PrimitiveComponent.modify(id, {x, y, rotation, layer})`：**可以**带 `layer` 翻面（1=Top / 2=Bottom）。**一次 invoke 里循环 85 个 modify 约 0.9~1.9s**；回读要 `getAll()` 再取 `getState_X/Y/Rotation/Layer`（返回值不保证反映合并结果）。
- 搬完后验证焊盘：`pcb_PrimitivePad.getAll()` 的 `getState_Pad()` 有 `['RECT',w,h,rot]` / `['OVAL',w,h,rot]` / `['ELLIPSE',w,h,rot]` / `['POLYGON',[x0,y0,'L',x1,y1,...]]`（POLYGON 里混着字符串 `'L'`，解析要跳过非数值再两两成点）；`getState_Hole()` 为 `['ROUND', d]` / `['SLOT', a, b]` / null（**SLOT=槽孔通孔焊盘**，H1–H4 与 CARD1 用）。焊盘 `id` 前缀 = 器件 primitiveId（可按前缀归属）。
- **镜像封装坑**：同工程「梁山」的 `R22`/`R23` 用的是板内自制 footprint（`89309c6f9fe72039_…`，`props.Footprint` 带板 uuid 前缀），其两个焊盘与目标板标准 0402 的焊盘编号左右相反：按参照 `rotation=180°` 落位后，中心坐标一致但 `GND` 落在 +17mil 侧（参照在 −17mil 侧）→ 按 `(x,y,net)` 焊盘集比对不一致。对这种「同封装、焊盘网相反」的器件再转 180° 即对齐（2 脚对称封装可直接这么修；非对称封装不能乱转，必须报出来人工看）。实跑 85 器件中恰好 2 个（R22/R23），修正后 85/85 一致。

### 17.3 网表 / 铺铜读取 / 批量落笔

- `pcb_Net.getNetlist()`：刚 open 的会话里返回**字符串**（约 236KB 的 JSON，`components{props{Designator,Footprint,Supplier Footprint,...}, pinInfoMap{脚号:{name,net,...}}}`）；**会话里切过文档（`openDocument` 到另一块板）后，它返回长度为 2 的数组**：`[上一个文档的 JSON 串, 当前文档的 JSON 串]`（实测 236492/236673 字符，直接 `join` 不是合法 JSON）→ 取**最后一份**（`JS_NETLIST` 已处理，并按 `typeof` 兜底转字符串）。
- 铺铜读取（移植用）：`pcb_PrimitivePour.getAll()` 逐块 `getState_PrimitiveId / getState_Net / getState_Layer / getState_PourName / getState_PourFillMethod('solid') / getState_PreserveSilos(false) / getState_PourPriority(0..15) / getState_LineWidth(0.2) / getState_ComplexPolygon()` → `{polygon:[x0,y0,'L',x1,y1,...]}`（**纯折线，没有 'ARC'**）；16 块（GND 8 / 3V3 2 / 5V 3 / 5V_DAP 2 / VBAT 1 / $1N98537 1，Top 15 + Bottom 1）。
- 铺铜创建：`pcb_PrimitivePour.create(net, layer, poly, 'solid', false, name, prio, width, false)` 参数含义与 doc 一致（`pcb_MathPolygon.createPolygon(polygon)` 包装）；**全部建完后调一次 `rebuildAllCopperRegions()`**（16 块一次 1.6s），文档提醒「画布会按同层重排优先级，名称/优先级/线宽以 `getState_*` 回读为准」。
- 批量建线：在**一次 invoke 里 `for` 循环 `await eda.pcb_PrimitiveLine.create(net, layer, x1, y1, x2, y2, width, false)`** 完全可行且快：**1187 条 / 20 批（60 条一批）共 19.1s，0 失败**；295 个过孔一次 invoke 1.3s。每次调用内部不做 before/after 快照（批量模式），落笔后再整体回读。
- **创建时画布会吸附/合并端点**：目标板 1187 条建完画布是 **1170 条**（同网共线被合并、交点被切段），且 6 个网络出现 ≤4.7mil 的端点吸附（如 `LCD_SDA` 竖线 x 545.0→544.9、端点 y 4024.65→4023.3；`LCD_G3` 起点 434.05→438.7 / 3347.7→3348.5；`PB1` 端点 3172.8→3171.4）。结果：逐段完全相同 1152/1187、逐网总长差异 6 处、双向覆盖率 19323/19402（99.6%）。**结论：批量重建几何时不能按「段数相同」断言一致，要比逐段集合 + 逐网总长 + 双向覆盖，并把吸附差异如实写进报告。**
- 保存：`save()` 后关闭/重开核对：目标板 85 器件 / 1170 线 / 295 孔 / 16 铺铜，落盘持久化 OK。`--session` 复用用户已开会话时 `attach` 不关闭会话、`open_project` 才 `session close --destroy`。

### 17.4 参照板基线（重要负面事实）

- 「梁山」PCB 自己**不是一块过检的完成板**：飞线 **204**、`pcb_Drc.check(true,false,true)` **611** 条（14 类：Clearance Error/Track to Track 85、SMD Pad to Track 9、SMD Pad to SMD Pad 1、Track to Via 103、Hole to Track 43、SMD Pad to Via 7、Hole to SMD Pad 1、Via to Via 6、Differential Pair 1；Connection Error/Plane Zone 22、SMD Pad 183、Via 117、TH Pad 27、Track 6）。它只布了 Top/Bottom 两层（`line layer` 1 与 2；4 层叠层里内层没有走线），线宽 5.5/6/10/15/20mil，过孔 7.8/17.8（269 个）与 12/24（26 个）。
- 移植后的「线灵梁山」门禁 = **飞线 204 / DRC 607**（13 类：Via to Via 7、Plane Zone 18、无 Differential Pair 1）——与参照板**同状态**（差 4 条来自 6 个网络吸附与铺铜重建）。**复用不会让板子变得比参照板更好；要过检还得继续布线/修间距（下一步工作）。**

## 18. 新基准（镜像布局）重布踩坑与「防复发守卫」（2027-01-02 实测）

### 18.1 工程被整体镜像（背景）

- 复用落盘（2027-01-01 23:02）之后、00:15 用户工程 `四层板.eprj2` 又被整体镜像：85 器件 x 关于 `x=788.61` 镜像、rotation 取反，走线/过孔同镜像，**焊盘未几何镜像** → 82 器件焊盘网络位置错位；磁盘直读门禁飞线 204 → **640**。用户决定**保留现镜像布局当新基准**（旧帧离线结果全部作废）。
- 新基准快照：85 器件 / 593 焊盘 / 133 网 / 1183 线 / 295 孔 / 16 铺铜（线孔全在 1/2 层），板框 bbox x∈[-155.46,1616.2] y∈[1881.49,4637.09]（四角 ARC 90°）。**注意**：`四层板.eprj2` 快照没有 pours 几何，铺铜只能 `read_pours()` 取。

### 18.2 落盘 API 再踩坑

- `session.delete(lines=[...])` 的 id 列表走命令行 `--args`，**>~32KB 触发 `FileNotFoundError [WinError 206] 文件名或扩展名太长`**；且删后 id 会重写 → 必须「按当前快照分批（≤400）删到空」再删孔/铺铜。
- `pcb_Document.getRatlines({limit})`：**limit 必须 1..1000**（传 2000 报 `SYS_ApiError [INVALID_PARAM]`）。
- 删光所有铜后测得的固有下界（`out/floor_now_drc.json`）：`Clearance Error/Board Outline to SMD Pad 8`、`Board Outline to TH Pad 2`、`Board Outline to Hole 2`、`SMD Pad to Track 30`（obj2 suffix `-`，指向已不存在的 Track，属工程规整遗留）、`Connection Error/SMD Pad 463`、`Connection Error/TH Pad 84`、`Connection Error/Plane Zone 2`。
- 板子自身几何缺陷（`preflight_board` 实测）：10 个联网焊盘铜边越板框——`CN1.7/CN1.8`(-49.3/-51.0)、`USB1.3/USB1.4`(-43.0)、`F1.1/F1.2`(-14.5)、`R14.1/R14.2/R15.1/R15.2`(-6.5)；静态可达性（空铜 A*）406 条连接仅 **3 条不可达**：GND ci56 (R14.2)、3V3 ci26 (R15.1) 被板边+异网焊盘围死，`$1N98538` ci1 (R14.1↔R15.2)。用户已选**布局完全不动**→ 这 3 条 + Board Outline 12 条记固有残差。

### 18.3 布线器三类真 bug（已修，`xianling/router_neg.py` / `router_grid.py`）

- **`own` 格不豁免**：走线中心落自家焊盘格但靠近异网过孔时，铜从焊盘边探出 → 实测 min_clear 5.88 < 6；`_build` 的 `blk/vblk/pen/penv` 不再把 `own`（及 `own_pad`）清零。
- **假收敛**：`recompute_conflicts()` 对 `route=[]`（被 `_rip` 拆空）的网把 `failed` 清 0，加上 `attempts>=max_attempts` 的 `continue` 与 `needs=failed|conflicts` → 被拆的网永久丢线（实测 **66/133 网无走线**，却报 conflict 0 / failed 2）。修：空 route 记 `failed=len(conns)`；跳过条件加 `has_ok`；mopup 补空网改为按画布几何判；新增 `geometry_nets()/orphan_nets()/export()`，`state()` 增 `total_conns/ok_conns/orphan_nets` 且 orphan 永远算坏网。
- **polish 只能软重布小信号网**：GND 46 根短桩被软重布会放大成全局冲突（71 格 → 2285 格）；`_soft_ok` 限定「非 PLANE_NETS 且连接数 ≤8」。
- 另修 `Outline.inside_margin`：旧实现在内矩形内恒返回 `r`，**直角矩形 r=0 时全板 margin=0 → 全板禁布**（合成板实测 A* 20 次扩展即 res=-1）；现为「内矩形外 r-d / 内矩形内 r+d_in」。

### 18.4 固化守卫（`xianling/preflight.py` + 构造断言 + `tests/test_guards.py`）

| 守卫 | 位置 | 拦住的事故 |
|---|---|---|
| `RouterGrid(layers=...)` 默认拒绝含 `PLANE_LAYERS=(15,16)` 的 layers（`allow_plane_routing=True` 才越规） | `router_grid.py` | 4 层当 4 信号层用，356 条 6mil 信号线落内层平面 |
| `NegRouter.orphan_nets()/state()/export()` | `router_neg.py` | 丢网/被拆空仍报干净（假收敛） |
| `preflight_board(board)`：ARC 采样板框、按形状(RECT/OVAL/ELLIPSE)量焊盘铜边净距、报平面层走线 | `preflight.py` | 镜像错基准、贴边器件把固有 DRC 混进本次布线 |
| `verify_routing(board, sim, allowed_empty=...)`：need/covered/empty/plane_lines/unknown | `preflight.py` | 落盘前产出缺网、平面层走线、幽灵网 |
| `compare_drc_to_floor(actual, floor)`：逐类超出量 `extra_total` | `preflight.py` | 把「固有残差」当「布线已过检」 |

- 用上一轮坏产出复验：`verify_routing` → `need 133 / covered 67 / empty 66`（`3V3, 5V, A3V3, BOOT0, EXMC_A11…`）；`compare_drc_to_floor` → `extra_total 92`（Track to Track 63、Track to Via 11、Hole to Track 9、Hole to Hole 8、Board Outline to Track 1）。
- `out/lab_ripup2.py` 改为默认 `LAYERS=1,2`、导出走 `neg.export()`、`verify_routing` 不过则 `exit(2)` 拒存；`out/lab_apply_now.py` 在打开会话前做 preflight+verify 守门，落盘后打印 `vs floor` 并 `GATE FAIL` 提示。

### 18.5 只用 1/2 层的 PathFinder 软协商实测（瓶颈结论）

- `out/lab_neg_soft.py`（layers=(1,2)，`pf=30 vpf=150 h_inc=25 hw=1.2 via_cost=40`，60 轮上限）：iter1 `conflict 12731 / 116 网 / failed_conns 7` → iter3 `7149 / 3` → iter9 `4588 / 3` → **iter10–12 卡 4856/4915/4775，108 网，failed_conns=3（恰为 3 条静态死连接）**。
- 结论：软协商能把「失败」收敛到物理下界；2 层上互挤格停在 ~4600 是容量 + 现代价模型（hw=1.2 加权、present 罚金封顶 5×30=150、hist 25/轮）不足，**不得退回把 15/16 当信号层**来换容量。

### 18.6 回归测试

- `tests/test_guards.py` 11 项：平面层拒布/显式越规/单 16 也拒；preflight 干净板 ok、贴边/出框焊盘与平面层走线报出；verify_routing 全覆盖 ok、空网与白名单、平面层线失败；compare_drc_to_floor 下界/超出；NegRouter 合成板布通 state/export 干净、`_rip` 后必须报 orphan+failed。合成板用直角矩形板框（顺带锁住 `inside_margin` 修复）。
- 全量 `python -m unittest discover -s tests` → **241 项 OK**；`scripts/validate_samples.py` 13/13。

## 19. 布局策略：布局未定 vs 布局固定（2027-01-02 用户定）

- 动 PCB 之前先判布局状态：**布局未定**（新板 / 还没摆件 / 用户明确允许调布局）→ 可以先做最优布局改正再布线；**布局固定**（用户已给定坐标、已确认不动、或参照板复用过来的布局）→ **一个器件都不许挪/转/增删，只完成布线**。
- 固定布局下的贴边/出框焊盘（如本板 F1/R14/R15/USB1 造成的 12 条 Board Outline 违规）与被围死的连接（GND R14.2、3V3 R15.1、`$1N98538` R14.1↔R15.2）是**固有残差**，如实报告，不得为了"清 DRC"擅自挪件。
- 守卫：`preflight.verify_layout_unchanged(base, new)` 按位号逐项比对坐标/旋转/层/焊盘指纹（坐标容差 0.01mil），返回 `ok/moved/added/removed/pads_changed`；固定布局落盘前后各跑一次，`ok:false` 即停手。`tests/test_guards.py::TestLayoutGuard` 4 项锁回归（挪位/旋转/增删/焊盘位移/容差内不报）。
- 规则落点：`AGENTS.md` 第 9 条、`docs/pcb-routing-sop.md` §0.1、工作区 `.workbuddy/memory/MEMORY.md`。
