# USB2.0 四层拓展坞 —— W2 规则验收实例

这不是产品功能的一部分，而是用一块真实板（USB2.0 四层拓展坞：1×USB-C 输入 + 4×USB-A 输出）检验 **W2 `xianling rule` 产出的规则能不能落到板子上**：

1. `xianling rule` 生成规则（`rules.json`，20 网络，含 5 对 USB 90Ω 差分）；
2. `--write-back` 把规则写回嘉立创 EDA 工程（6 网络类 / 5 差分对 / Track 4 · Via 2 · Spacing 2，回读校验 32/32）；
3. 用独立的规则驱动布线器（`tools/route_hub.js`，自写网格 A*，**未使用 EDA 自动布线**）按规则线宽/间距/过孔布线并做差分等长；
4. 独立校验器（`tools/check_route.py`）核对间距/连通/差分耦合，再把结果写入 EDA；
5. 原生 DRC + 飞线 + 重开工程复检：**DRC 0 违规、飞线 0**（写回 W2 规则后仍为 0，含差分对 ≤10mil 等长容差）；
6. （v3，2027-01-01）按 6 张错线截图重布：5 对差分同层 5.8/6.2mil 紧耦合（pitch 12、45° 折点对齐）、7 处 45° 蛇形等长、GND 缝合孔 110 个（12/24mil，板边环 39 + 4mm 网格 67 + 就近回流 4）、VBUS_IN 绕开 USB1 定位槽孔（2 过孔 16/28 + Bottom 短跳）；EDA `pcb_Drc.check(true,false,true)` → `passed:true / details:[]`，飞线 0，`pcb_Net.getNetLength()` 五对差 ≤1.922mil。证据 `docs/evidence/pcb-usbhub-route-v3-2027-01-01.json`、`pcb-usbhub-route-v3-2027-01-01.png`、`pcb-usbhub-route-v3-zoom-2027-01-01.png`，规范见 `docs/pcb-routing-sop.md`。
7. `xianling annotate` 给原理图补上**功能分区方框**（每个方框左上角写 ①–⑪ 名称 + 位号）与**设计说明面板**（差分阻抗 89.6Ω / 布线优先级 / 禁布区提醒 / 电路特殊提醒），共 11 个方框 + 1 个面板框 + 41 条文本（12 标签 + 29 行说明），写入原理图并保存（`docs/evidence/pcb-usbhub-sch-2026-12-31.png`）。

完整记录见 `docs/evidence/pcb-usbhub-route-2026-12-31.json`、`docs/evidence/rule-usbhub-2026-12-31.json`、`docs/evidence/writeback-usbhub-2026-12-31.json`，以及 `docs/devlog.md` 2026-12-31 条目。

## 文件

| 文件 | 说明 |
|---|---|
| `netlist.json` | 嘉立创 EDA `getNetlist` 导出的板网表（29 器件 / 20 网络） |
| `rules.json` | `xianling rule` 输出（叠层 `jlc-4l-3313`，`+5V` 1A，USB 90Ω） |
| `pads_now_raw.txt` | 最终布局下 EDA 导出的 124 个焊盘真实几何（含槽孔、旋转） |
| `route_out.json` | W2 首版布线器输出（285 段走线 / 59 过孔 / 43 个 GND·+5V 扇出）— 历史留档，已被 v3 取代 |
| `route_v3.json` | v3 整改布线（2027-01-01）：237 段走线 / 159 过孔（GND 135、+5V 18、VBUS_IN 2、USB_DP 2、USB_DN 2）/ 110 个 GND 缝合孔 |
| `route_v3_log.txt` | v3 复现日志（violations 0 / connectivity 0 / 五对差 0.006~1.922mil / 7 处蛇形附加长度） |
| `tools/route_v3/route_v3.py` | v3 布线生成器（离线，读 `pads_now_raw.txt` + `rules.json` → `route_v3.json`；含 45° 蛇形等长） |
| `tools/route_v3/hub.py` | v3 几何/规则/校验库（含槽孔孔距、共线检查、连通并查集） |
| `tools/route_v3/stitching.py` | GND 缝合孔布置（板边环 + 4mm 对称网格 + 就近回流，自动避让焊盘/槽孔/走线/过孔/板框） |
| `route_log.txt` | 复现时的运行日志（含 5 对差分等长蛇形记录） |
| `tools/route_hub.js` | 规则驱动布线器（Node，无依赖；`A_PAIR=0.26 TURN=2.2` 为最终参数） |
| `tools/check_route.py` | 独立校验器（间距违规 / 连通性 / 差分 P-N 间隙） |
| `annotate-spec.json` | 原理图标注规格：11 个功能分区（名称/位号/标签坐标 + `frame` 方框 `{x1,y1,x2,y2}`）、7 条布线优先级、4 条禁布区、5 条电路特殊提醒 |
| `annotations.json` | `xianling annotate` 输出（`annotations/0.1`）：分区 / 差分阻抗 / 优先级 / 禁布区 / 提醒 + `frames` 方框 + 标签与面板行 |

## 复现 v3 整改布线（不依赖 EDA 会话，2027-01-01）

```bash
cd examples/usbhub
python tools/route_v3/route_v3.py
# 预期：violations: 0 / segs 237 vias 159 stitch 110 / connectivity issues: 0
#       USB: DN=1159.14 DP=1159.13 diff=0.01；USB1 diff=1.92；USB2/3/4 diff=0.05
```

落板（复用已打开该工程的用户会话；先 dump 留底）：
`pcb_Document.clearRouting()` → 删 3 个铺铜 → 逐条 `pcb_PrimitiveLine.create(net,layer,x1,y1,x2,y2,w,false)`（EDA 层号 = Top 1 / Bottom 2）→ `pcb_PrimitiveVia.create` → 重建 `IN1_GND(GND,L15)` / `IN2_5V0(+5V,L16)` / `BOT_GND(GND,L2)` → `save` → `rebuildAllCopperRegions` → `save` → **`startCalculatingRatline()` 等 3 秒重算飞线** → `pcb_Drc.check(true,false,true)`（必须 `passed:true, details:[]`）→ 回读 dump 用 `hub.py` 复核 0 违规。

## 复现布线（W2 首版，不依赖 EDA 会话）

```bash
cd examples/usbhub
A_PAIR=0.26 TURN=2.2 HUB_DIR="$PWD/" node tools/route_hub.js default > route_log.txt
HUB_DIR="$PWD/" python tools/check_route.py
# 预期：failures: [] / violations: 0 / connectivity issues: [] / 5 对差分 P-N 长度差 ≤7.5mil
```

规则生成与写回（需要本机嘉立创 EDA 专业版，且工程未被其它会话占用）：

```bash
python -m xianling rule examples/usbhub/netlist.json --stackup jlc-4l-3313 \
  --currents '{"+5V":1.0}' --targets '{"USB":90,"USB1":90,"USB2":90,"USB3":90,"USB4":90}' \
  -o docs/evidence/rule-usbhub-2026-12-31.json \
  --write-back --project "<线灵USB拓展坞.eprj3>" \
  --report docs/evidence/writeback-usbhub-2026-12-31.json
```

原理图标注（每次画完原理图后执行；先生成 `annotations.json` 与 EDA 脚本，再在已打开原理图页的会话里 `invoke`）：

```bash
python -m xianling annotate examples/usbhub/rules.json \
  --spec examples/usbhub/annotate-spec.json --netlist examples/usbhub/netlist.json \
  -o examples/usbhub/annotations.json --emit-js annotate_sch.js
lceda-pro invoke --session <原理图页已激活的会话> --code-file annotate_sch.js
# 预期：{"errs":[],"rects":1,"texts":41}；面板 29 行，5 对差分合并为 "USB / USB1..USB4：W 5.8mil、S 6.0mil → 89.6Ω（目标 90.0Ω，-0.4%）"
```

## 已知限制

- v3 拓扑是「按本板实际布局手写坐标 + 脚本校验」的确定性布线（不是通用求解器）：同一块板同样输入可逐字节复现，换布局/换板需改坐标；它证明这两套 skill 的规范在本板可落地，但不作为 `xianling route` 的最终形态。
- v3 中 USB 对（上行口 ↔ U2）因 U2 双排同名脚交叉，DP/DN 各用 2 个 12/24 过孔在 Bottom 短跳（换层孔旁补 GND 回流缝合孔），其余 4 对差分 0 过孔；等长靠 7 处 45° 梯形蛇形（h=30/30.7mil，单处 +24.85/+25.43mil），蛇形段局部破坏紧耦合。
- v3 的 GND/+5V 扇出与缝合孔都在外层/通孔，未在 Bottom 走长线；内层 IN1/IN2 为整板平面不做分割。
- 以下为 W2 首版（`route_out.json`）的留档说明，v3 已取代其布线：
- 布线器只是 W2 验收用的参考实现：网格 2.5mil、只走外层（内层是 GND / +5V 整板平面）、按固定网络顺序贪心布线，未做 W3 的规划与 W4 的逐段落笔/账本；它不是 `xianling route` 的最终形态。
- 环境规则折中：W2 规则间距（信号 3.5mil / 差分 6.0mil）比 EDA 免费工艺 Safe Spacing 6mil 更宽或持平，布线器实际按 `max(W2 间距, 6.0mil)` 留距；USB-C 槽孔区（Slot Region）比焊盘外形大，另加了 20mil 避让；`VBUS_IN` 被禁止穿过 USB-C 右侧槽区和左侧差分逃生走廊。
- 差分等长靠 19 个蛇形绕线（k=4/4/4/3/4）补足 P 端长度（在 P 端直段上做方波绕线），因此 `check_route.py` 的 `hugged(<=9mil)` 统计被绕线段稀释（33%~65%），最小 P-N 铜距 6.7mil 满足 6.0mil 规则。
- 3D 截图在无头会话里 `pcb_RayTracerEngine.exportImage` 超时未拿到，只留 2D 渲染 `docs/evidence/pcb-usbhub-2d-2026-12-31.png` 与布线预览 `docs/evidence/pcb-usbhub-preview-2026-12-31.png`。
