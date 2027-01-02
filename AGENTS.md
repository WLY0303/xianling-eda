# AGENTS.md — 线灵仓库执行规范

本仓库所有「原理图 / PCB / 标注」类改动，开工前先读对应 SOP 并按其执行，不临场发挥：

- 原理图 / 标注：[`docs/schematic-sop.md`](docs/schematic-sop.md)
- PCB 布线（四层差分 / 等长 / 缝合孔 / DRC 门禁）：[`docs/pcb-routing-sop.md`](docs/pcb-routing-sop.md)

## 硬规则（每次必做）

1. **原理图每部分一个方框 + 框内左上角写部分名**（编号 + 名称 + 位号）；方框坐标写在 `examples/<板>/annotate-spec.json` 的 `frame` 里，由 `xianling annotate` 画，不手写一次性脚本。
2. **不破连通**：重排只用「删 WIRE → `sch_PrimitiveComponent.modify` 挪器件 → 逐引脚重建水平短线」，改完 Protel2 网表必须与改前**逐字节一致**，原理图 DRC **0**。
3. **左侧短线按网络名长度加长**（≥7→60、6→50、5→40、其余 25；`VBUS IN` 类超宽取 85），网名不许压脚号/脚名；右侧 25。
4. **坐标约定**：单位 10mil；`sch_PrimitiveRectangle.create` 的 y 是**上边**（向下延伸）；`sch_PrimitiveText.create` 是**左上锚点**；位号底部锚点向上、型号顶部锚点向下；NET 标签是 WIRE 的 ATTR 子对象、锚点=短线中点左对齐。
5. **会话**：只用用户已打开该工程且已激活原理图页的可见会话；自建会话用完 `session close --destroy true`；不关用户会话。
6. **验证门禁**：G1 网表逐字节一致 / G2 DRC 0 / G3 回读计数（器件/线/12 矩形/41 文本）/ G4 几何校验 errors 0 / G5 截图并裁剪放大目检 / G6 `python -m unittest discover -s tests` 全绿 / G7 save 返回 true。
7. **PCB 布线硬规则**（每次动 PCB 必读 `docs/pcb-routing-sop.md`，照 §8 清单逐步走，不跳步）：
   - 禁止：`autoRouting()`、导 DSN/SES 外部自动布线器、盘中孔、直角、过孔贴焊盘；规则数字只取 `examples/<板>/rules.json`（不手填）。
   - 叠层 4 层 `Top–IN1 GND–IN2 +5V–Bottom`；Top 走全部差分/信号/电源主干，Bottom 只做差分/VBUS 短跳，内层整板平面不分割。
   - 差分 5 对：同层 5.8/6.2mil、pitch 12mil 紧耦合、45° 折点对齐、45° 收拢/展开进焊盘、每对 0~2 过孔；等长用 45° 梯形凸起，附加 `ΔL=2h(√2−1)≈0.828h`，按 **EDA 官方 `getNetLength`** 校准到每对 `|DN−DP| ≤10mil`。
   - 电源/地：每焊盘短直出线（`+5V` 12mil → 16/28 过孔，`GND` 10mil → 12/24 过孔）。
   - GND 缝合孔 12/24mil：板边环（距边 40mil）+ 4mm（157.5mil）对称网格 + 差分换层孔/U1/ESD 就近回流；放孔前逐项避让焊盘/槽孔/走线/过孔/板框。
   - **提交前必查（全绿才交付）**：① 同网同层共线重叠 0；② 离线 `hub.py` `check()` 违规 0、`connectivity()` 问题 0；③ 落板后 `startCalculatingRatline()` 等 ~3s 重算，`getRatlines().total==0`；④ `pcb_Drc.check(true,false,true)` → `passed:true / details:[]`；⑤ 官方 `getNetLength` 五对差 ≤10mil；⑥ 回读 dump 再跑离线校验 0 违规；⑦ 渲染整板 + 2×2 局部放大目检（无直角/无过孔贴焊盘/缝合孔成网）。
   - 三个必记坑：共线重叠会被 EDA 合并导致等长虚平衡；USB1 封装内 Slot Region 不在 `pcb_PrimitivePad.getAll()`（VBUS 焊盘只能左出）；`clearRouting()` 后必须重算飞线，否则 DRC 报陈旧 `Connection Error`。
   - 复用资产：`examples/usbhub/tools/route_v3/{route_v3.py,hub.py,stitching.py}`（离线生成 + 校验库 + 缝合孔）。
8. **交付同步**：证据截图与 JSON 计数、`README.md` 验收表、`examples/<板>/README.md`、`docs/cli-notes.md`、`docs/devlog.md` 一起更新；`git add -A && git commit && git push` 并报告 commit id 与验证数字。
9. **布局策略（先判布局是否固定，再决定能不能动件）**：
   - **布局未定**（新板 / 还没摆件 / 用户明确允许调布局）→ 可以先做最优布局改正（按 `xianling plan` 与规则约束摆件），再布线；
   - **布局固定**（用户已给定、已确认、或参照板复用过来的布局）→ **一个器件都不许挪/转/增删**，只完成布线；贴边/出框焊盘、被围死的连接是固定布局下的固有残差，如实报告，不得为了"过检"擅自挪件；
   - 固定布局落盘前后用 `preflight.verify_layout_unchanged(基准快照, 新快照)` 核对（位号/坐标/旋转/层/焊盘全等），返回 `ok:false` 即停手；证据与交付里注明"布局固定=未改动"。

## 常用命令

```bash
python -m unittest discover -s tests
python -m xianling annotate examples/usbhub/rules.json --spec examples/usbhub/annotate-spec.json \
  --netlist examples/usbhub/netlist.json -o examples/usbhub/annotations.json --emit-js annotate_sch.js
lceda-pro invoke --session <用户原理图会话> --code-file <script.js> --timeout 120000
```

更细的坑与 API 实测见 `docs/cli-notes.md` §10。
