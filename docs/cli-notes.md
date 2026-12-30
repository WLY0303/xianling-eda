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

## 7. 交点会被原生切段（API 文档明示）

`create` 的 remarks 原文：*"走线与已有图元相交处会被原生分割（如调用 200 次可能得到 202 段），几何校验不能只比段数"*。

→ 这直接决定了线灵账本的规则：**按 `primitiveId` 集合对账**。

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

## 9. 待验证（下一阶段）

- [ ] DRC 怎么跑：`eda.pcb_Drc.*` 的具体方法与返回结构
- [ ] 网表读取：`eda.pcb_Netlist.*` 或 `dmt_*` 的网表接口
- [ ] 区域/间距查询、过孔创建 `pcb_PrimitiveVia.create`
- [ ] 交点切段在账本里的实际表现（同网络两条线相交会不会改变 id 集合）
- [ ] `pcb.line.create` 是否支持非 0/45/90° 角度（走线角度规则需要）
