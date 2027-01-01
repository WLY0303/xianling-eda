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
7. **PCB 布线硬规则**（详见 `docs/pcb-routing-sop.md`）：禁 `autoRouting()`；规则只取 `rules.json`；4 层 `Top–GND–+5V–Bottom`，内层整板平面不分割；差分同层 5.8/6.2mil、pitch 12mil 紧耦合、45° 折点对齐、禁直角、每对差 ≤10mil（按真实铜长）；电源/地短直出线打孔、无盘中孔；GND 缝合孔 12/24mil 板边一圈 + 4mm 网格 + 信号换层孔就近回流；**提交前必查**：同网同层共线重叠 0、离线几何/连通 0、`clearRouting` 后 `startCalculatingRatline()` 重算飞线且 `getRatlines().total==0`、`pcb_Drc.check(true,false,true)` 为 `passed:true / details:[]`、`pcb_Net.getNetLength()` 五对差 ≤10mil、回读 dump 复核 0 违规。
7. **交付同步**：证据截图与 JSON 计数、`README.md` 验收表、`examples/<板>/README.md`、`docs/cli-notes.md`、`docs/devlog.md` 一起更新；`git add -A && git commit && git push` 并报告 commit id 与验证数字。

## 常用命令

```bash
python -m unittest discover -s tests
python -m xianling annotate examples/usbhub/rules.json --spec examples/usbhub/annotate-spec.json \
  --netlist examples/usbhub/netlist.json -o examples/usbhub/annotations.json --emit-js annotate_sch.js
lceda-pro invoke --session <用户原理图会话> --code-file <script.js> --timeout 120000
```

更细的坑与 API 实测见 `docs/cli-notes.md` §10。
