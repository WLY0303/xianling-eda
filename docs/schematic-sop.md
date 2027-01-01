# 原理图标准：分区方框 + 整页重排 + 标注（SOP）

> 适用：**每次**新建或改动原理图（新板、改版、给板子补标注），都必须按本文件执行。
> 来源：2026-12-31 `线灵USB拓展坞` 原理图重排与 `xianling annotate` 方框产品化的实际过程（commit `cdd2e8c`、`8ed74b0`）。
> 机器可读的硬规则同时写在仓库根 `AGENTS.md`，开工前先读本文件。

---

## 0. 输入与前置（缺一不做）

| 项 | 要求 |
|---|---|
| EDA 会话 | 必须复用**用户已打开该工程、标签页里已有原理图页的可见会话**；坐标、位号、引脚、网表全部从该会话读。`lceda-pro open --no-headless` 新开的 CLI 会话里 `activateDocument` 常返回 `false`、`sch_Primitive*` 报 `DOCUMENT_NOT_ACTIVE`，不要硬等。自建会话用完必须 `session close --destroy true`；**用户会话不许关**。 |
| 备份 | 改前把 `sch/Schematic1/` 整目录拷到 `%TEMP%/hub/sch_backup_<日期>/`。 |
| 留底 | ①`sch_Netlist.getNetlist('Protel2')` 存 `nl_before.json`；②dump 全部器件（`id/位号/型号/x/y/rotation`）、每器件 `getAllPinsByPrimitiveId` 引脚（`pinNumber/pinName/x/y`）、全部 WIRE 的 `getState_Line()` 与 NET 标签位置。 |
| 坐标约定 | 单位 **10mil**；A4 图框内框 `x[10,1161] y[10,816]`；说明面板 `(40,58)-(452,350)`；标题栏约 `x[460,1150] y[10,190]`（这些区域不许放器件/方框）。 |

---

## 1. 功能分区方框（每个部分一个框、框上写名字）

1. 先列功能块（编号 ①…⑪ + 名称 + 位号，如 `① USB-C 输入 + CC 配置 (USB1, R1, R2)`）。**一个块 = 一个矩形框**，不允许两块共框、也不允许器件落在框外。
2. `frame` 写进 `examples/<板>/annotate-spec.json` 的每个 block：`{"x1":左,"y1":下,"x2":右,"y2":上}`（10mil）。校验：`x2 > x1`、`y2 > y1`、标题锚点在框内，否则 `xianling annotate` 抛 `AnnotateError`。
3. 框的摆放标准：
   - 两两不重叠，缝 **8–14** 单位（同列上下对齐、同一行左右对齐）；
   - 不压说明面板、不压标题栏、在 A4 内框内（四周留 ≥ 8）；
   - 内部留白：左/右 ≥ 6，上（标题底到第一行器件）≥ 18，下 ≥ 8；**宁可留白，不许压字**；
   - 框线统一颜色 `#5B9BD5`、圆角 4、线宽 1、不填充。
4. 标题：放在**框内左上角** `(x1+6, y2-9)`，字号 9、加粗、主色（`#C00000` 一类深红）；第二行（位号/一句话说明）紧随其下，字号 6–7。标题所在行内不得有任何器件或导线。
5. 大器件（多引脚连接器/IC）占大框，小器件框可窄；整页先排大框（左输入、中主控、右四路输出），再用小框填空，保证「上重下轻、左进右出」。

## 2. 布局（框内整齐）

- 框内器件按 **列/行网格** 摆：同列 `x` 相同、同排列 `y` 相同；相邻行距 ≥ 45、相邻列距 ≥ 90（按位号/型号文字宽度留够）。
- 电阻/电容/磁珠等两脚器件**水平放置**（rotation 0）：位号在上、值/型号在下；IC/连接器保持原方向不翻。
- 同类去耦电容（C5–C12）排成**一列**、各端口行内「ESD → 去耦 → 连接器」顺序一致，4 个端口行距相等（如 140）。
- 器件本体/文字不许出框，位号不许压导线或相邻器件文字；`C1/C2` 一类同名列必须留 ≥ 30 间隙。

## 3. 连线（不破连通的第一原则）

1. **绝不改网名、不改器件型号、不改引脚连接关系**；只用「删全部 WIRE → 挪器件 → 逐引脚重建水平短线」的方式重画。
2. 删全部导线：`sch_PrimitiveWire.delete(全部 id)`；挪器件：`sch_PrimitiveComponent.modify(id, {x, y})`（不传 designator/rotation 就不变）；挪完 `sch_Document.save()`。
3. 逐引脚重建短线：每个引脚从其连接点 `(pin.x, pin.y)` 向外拉一条**水平**短线（左引脚向左、右引脚向右），`sch_PrimitiveWire.create([[x, y, x±L, y]], net, null, null, null)`；同 net 相邻短线保持分离，不共线重叠（否则合并短路）。
4. **短线长度按网络名长度定**（网络名挂在 WIRE 的 `NET` 属性上，锚点 = 短线中点、**左对齐向右延伸**，所以左侧引脚的网名会压住自己的脚号和脚名）：
   - 左侧：`len(net)≥7 → 60`，`=6 → 50`，`=5 → 40`，其余 `25`；遇到 `VBUS IN` 这类含空格的 7 字符名或超宽字符，取 **85**（本次 USB1 实测）。
   - 右侧：`25` 足够（网名向右延伸，不压器件）。
   - 判据：网名左端 = 引脚 `x - L + L/2`，要求它到引脚本体之间能容下脚号（宽约 8）+ 脚名；拿不准就先用模型算文字宽度再定 L。
5. 重建完成立刻 `save`，并**回读** `sch_PrimitiveWire.getAll().length == 应画条数`（本次 118/118）。

## 4. 标注（`xianling annotate`，必须产品化，不许手写一次性脚本）

```bash
python -m xianling annotate examples/<板>/rules.json \
  --spec examples/<板>/annotate-spec.json --netlist examples/<板>/netlist.json \
  -o examples/<板>/annotations.json --emit-js annotate_sch.js
```

- 输出 `annotations.json` 必含 `frames`（按 blocks 顺序、每块一个）；`--emit-js` 脚本执行顺序固定：**清旧 TEXT/RECT → 画面板框 → 画分区方框 → 写标题/面板文字**，可重复执行（幂等）。
- 画方框：`sch_PrimitiveRectangle.create(x1, y2, x2-x1, y2-y1, 4, 0, color, 'none', 1, 0, null)`——注意 **`y` 参数是上边 `y2`、向下延伸**。
- 画文字：`sch_PrimitiveText.create(x, y, content, 0, color, null, fontSize, bold, false, false, 1)`——**左上锚点**，文字向右下排。
- 面板五段固定不变：功能分区 / 差分阻抗 / 布线优先级 / 禁布区提醒 / 电路特殊提醒；数值全部来自 `rules.json`，不手填。
- 改 `annotate.py` 必同步：`tests/test_annotate.py`（正常帧、坏帧抛错、脚本画框顺序）+ `examples/<板>/annotate-spec.json` + 重新生成 `annotations.json` + 证据 JSON 计数 + README A13 行。

## 5. 验证门禁（全部通过才算完成，任一项失败就回滚重做）

| # | 门禁 | 通过标准 |
|---|---|---|
| G1 | 网表一致 | 重排/标注后 `getNetlist('Protel2')` 与 `nl_before.json` **逐字节相等**（含 `\r\n`，长度一致） |
| G2 | 原理图 DRC | `sch_Drc.check(true,true,false)` 违规 **0** 项 |
| G3 | 回读计数 | 器件数不变；导线数 = 重建计划数；矩形 = 11 分区框 + 1 面板框 = 12；文字 = 41（12 标签 + 29 行面板） |
| G4 | 几何校验 | 脚本校验：框不越界/不重叠/不压面板与标题栏、每块器件在框内、标题不压器件，`errors == 0` |
| G5 | 目检 | `zoomToAllPrimitives` → `getCurrentRenderedAreaImage` 截图；**至少裁剪放大检查**：多引脚连接器左侧（USB1 区）、每个端口的 ESD/去耦/连接器行、每列方框标题、说明面板不被框压；无文字重叠/出框/压线 |
| G6 | 单测 | `python -m unittest discover -s tests` 全绿（当前 55 项，`test_annotate` 19 项） |
| G7 | 落盘 | `sch_Document.save()` 返回 `true`，`P1.esch2` 有更新；工程重开无报错 |

## 6. 证据与文档同步（每次都要）

- 截图覆盖 `docs/evidence/pcb-<板>-sch-<日期>.png`（或对应证据文件）；
- 结构化证据 JSON 里 `schematic_annotations` 同步 `blocks / frames / block_labels / panel_lines / eda_write{api, texts_after_save, rects_after_save, sch_drc_items, layout}`；
- `README.md` 验收表 A13 + `annotate` 行、`examples/<板>/README.md`、`docs/cli-notes.md` §10（新踩的 API 坑）、`docs/devlog.md`（追加一段：改了什么 / 怎么验证 / 数字）；
- `git add -A && git commit && git push`，汇报 commit id 与验证数字；
- 工作区 `.workbuddy/memory/YYYY-MM-DD.md` 追加三行进度。

## 7. 红线（不许做）

- 不许手改 `.esch2` 里的网络/引脚字段来「凑」连通，只走 API；
- 不许为了塞进框而删器件、删引脚、改网名、缩短到压字；
- 不许只画框不校标题、只截整页不查局部；
- 不许把一次性排版脚本留在 `/tmp` 当交付——排版规则要落到 `annotate-spec.json` 的 `frame` 与 `xianling annotate`；
- 不许关用户会话、不许留自建会话。

## 8. 关键数字备忘（USB 拓展坞实例，可作模板）

- 分区框：B1 `(18,500,214,790)`、B2 `(228,606,424,790)`、B3 `(228,490,424,596)`、B4 `(434,490,682,640)`、B5 `(24,380,200,492)`、B6 `(434,378,682,482)`、B7 `(228,356,424,474)`、B8–B11 `(690, 664/524/384/244, 1144, 790/650/510/370)`。
- 左侧短线长：`{"U1":60,"USB1":85,"U2":50,"U3":60,"U4":60,"U5":60,"U6":60,"Y1":50,"F1":60,"C3":40,"C4":40}`，其余 25。
- 实写结果：29 器件 / 118 线 / 12 矩形 / 41 文本；Protel2 网表 32593 字符逐字节一致；DRC 0；单测 55 项。
