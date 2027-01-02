# PCB 布线标准：四层差分 / 等长 / 缝合孔 / 验证门禁（SOP）

> 适用：**每次**改 PCB 布线（新板、改版、修错线）都按本文件执行，不临场发挥。
> 来源：2026-12-31~2027-01-01 `线灵USB拓展坞` 6 张错线截图整改（commit 见 devlog 2027-01-01），方法来自 `easyeda-cli-skill-main`（布线/缝合孔）与 `lceda-pro-skill-main`（四层板差分/等长）。机器可读硬规则同时写在仓库根 `AGENTS.md`。

---

## 0. 前置

| 项 | 要求 |
|---|---|
| 会话 | 只用**用户已打开该工程**的可见会话（`lceda-pro session list` 找到 `origin:"user"` 的那个），不关用户会话、不动别人的会话。 |
| 规则来源 | 线宽/间距/过孔/差分参数只从 `examples/<板>/rules.json`（`xianling rule` 产物）取，不手填数字。 |
| 几何来源 | 焊盘真实几何从 `pcb_PrimitivePad.getAll()` 导出（`pads_now_raw.txt`），含旋转、槽孔（`SLOT`）、多边形焊盘。 |
| 备份 | 改前 dump 一份当前板（线/过孔/铺铜/焊盘/器件）留底，改后可回滚。 |
| 禁止 | **禁 `autoRouting()`**、禁导 DSN/SES 交外部自动布线器；所有线段/过孔由脚本逐条调用画布 API 落板。 |

## 0.1 布局策略（动 PCB 前先判：布局是「未定」还是「固定」）

| 布局状态 | 怎么判 | 允许做什么 | 禁止做什么 |
|---|---|---|---|
| **布局未定** | 新板 / 还没摆件 / 用户明确说可以调布局 | 先做最优布局改正（按 `xianling plan` + 规则约束摆件、留出扇出与平面通道），再布线 | 借"布线需要"把器件摆到违规位置（贴边、叠放、压孔） |
| **布局固定** | 用户已给定坐标 / 已确认「不动布局」/ 参照板复用过来的布局 | **只完成布线**（不挪、不转、不增删任何器件） | 为了清 DRC 或打通死连接去挪件、转件、换层 |

- 固定布局下的固有残差照实记：贴边/出框焊盘产生的 Board Outline 违规、被板边+异网焊盘围死而静态不可达的连接，只能报"固有、不可归因于布线"，不得靠挪件凑 0 DRC。
- 固定布局落盘前后必须核对布局未变：`preflight.verify_layout_unchanged(基准快照, 新快照)`（位号/坐标/旋转/层/焊盘逐项比对，`ok:false` 即停手）；交付证据里写明「布局固定=未改动」。

## 1. 叠层与层分配（4 层板）

- 叠层：`Top(1) - IN1(15) GND 整板平面 - IN2(16) +5V 整板平面 - Bottom(2) GND 铺铜 + 短跳`。
- Top 走全部差分/信号/电源主干与扇出；Bottom 只留给差分换层短跳（≤1 段）与必须绕开槽区的电源短跳；内层做完整参考平面，**不允许被走线分割**。
- 层偏好：Top 水平 / Bottom 垂直（本板实测：Bottom 只有 USB 对换层与 VBUS 短跳）。
- 无盘中孔：过孔必须落在焊盘铜外（扇出用短桩引出再打孔）。

## 2. 布线顺序

`电源 → 时钟 → 差分 → 总线 → 控制 → 过孔/扇出 → 铺铜 → 缝合孔`

- 电源/地：每个焊盘短直出线（12mil for `+5V`，10mil for `GND`）到就近过孔（`+5V` 16/28、`GND` 12/24），不绕长线。
- 差分：一对同层、并行紧耦合、45° 折点对齐；每对等长 ≤10mil。
- 非差分信号：短直、45° 折线，不跨越无关焊盘。

## 3. 差分对（USB 2.0，90Ω）

| 项 | 标准 |
|---|---|
| 线宽 / 间距 | `W 5.8mil`，铜距 `≥6.0mil`（EDA 规则 `diffPairSpacing.min 0.1524mm`，免费工艺 Safe Spacing 6mil 兜底） |
| 紧耦合 | 中心距 **pitch 12mil**（间隙 6.2mil），连接器进 ESD 为竖直紧耦合列，45° 收拢/展开进焊盘；干线沿 U1 上下走道平行进引脚 |
| 折点 | 只用 45°/135°，**禁直角**；两线折点位置对齐（同 x / 同 y） |
| 过孔 | 每对 0~2 个（本板四对脚 0 过孔，USB 对因 U2 双排同名脚交叉各 2 个底跳，换层孔旁加 GND 回流缝合孔） |
| 跨分割 | 不跨 GND 平面分割（参考平面整板不断裂） |
| 间距 | 差分对与其它网络 ≥ `req_gap = max(6.0, 双方 spacing)` |

**等长调节**：

1. 先用 EDA 官方 `pcb_Net.getNetLength(net)` 或回读线段逐段求和得到**真实铜长**（顶层+底层一并算；不得重复计共线重叠段，见 §6）；
2. 短的一侧在开阔直段上加 **45° 梯形凸起（蛇形）**：水平段抬升 `h`，附加长度 `ΔL = 2h(√2−1) ≈ 0.828h`（每个凸起），凸起宽 `2h + 平台`；凸起朝远离配对线一侧，且避开其它网络焊盘/走线（凸起幅度约 2~3 倍 pitch 为宜）；
3. 等长后每对 `|DN−DP| ≤ 10mil`（EDA `differentailPairLenTolerMax=0.254mm`），记录每处凸起的坐标/高度/附加长度。

## 4. GND 缝合孔

- 规格：过孔 12/24mil（孔 0.3mm/盘 0.6mm），网络 `GND`，贯穿四层把 Top/IN1/BOT 地连成一片。
- 布置：
  1. **板边一圈**：距板边 40mil，沿四边 4mm（157.5mil）等距；
  2. **板内网格**：4mm 等距（关于板中心对称），能放就放；
  3. **回流点加孔**：差分换层过孔旁、U1 地脚、ESD 阵列地附近各就近补 1 个。
- 避让（放孔前逐项校验）：板框（铜边距 ≥12mil，本板留 ≥24）、任意焊盘（异网 req_gap；同网不压焊盘；孔-孔 ≥0.3mm≈11.8mil，槽孔用槽矩形包围盒算）、任意网络走线（异网 req_gap；同网不穿过孔）、任意过孔（异网 req_gap；同网孔-孔 ≥11.8+余量）。

## 5. 验证门禁（全部通过才交付）

| 门禁 | 怎么做 | 通过标准 |
|---|---|---|
| G1 离线几何 | `hub.py` `check()`：pad-seg / hole-seg(槽孔) / seg-seg / via-pad / hole-via / via-seg / via-via / via-outline / seg-outline | violations **0** |
| G2 离线连通 | `connectivity()` 并查集：GND/+5V 每块须含过孔或通孔焊盘，其它网络 1 块 | issues **0** |
| G3 共线重叠 | 同网同层共线重叠长度检测 | **0** |
| G4 EDA DRC | `pcb_Drc.check(true,false,true)` 且**先重算飞线** | `passed:true`、`details:[]`、`getRatlines().total==0` |
| G5 官方等长 | `pcb_Net.getNetLength()` 五对逐一 | 每对差 **≤10mil** |
| G6 回读复核 | dump 实际板（lines/vias/pours）再跑 G1/G2/G3；渲染整板+局部放大目检 | 0 违规、目检无直角/无过孔贴焊盘/缝合孔成网 |

## 6. 踩过的坑（必须记住）

1. **共线重叠段**：同网同层两段重叠（哪怕共享端点）会被 EDA 自动合并，离线逐段求和会把重叠部分算两遍 → 等长假平衡（本次 USB 对离线差 1.6mil、EDA 实际差 27.4mil 报 `Differential Pair Error`）。规则：分叉点/过孔处**严格分段**，任何两段不叠画；提交前跑共线重叠检测。
2. **Slot Region 不在 `pcb_PrimitivePad.getAll()` 里**：`USB1 (TYPE-C-31-M-12)` 封装内有 2 个定位槽孔（Slot Region），`VBUS_IN` 从焊盘中心向右直出距槽仅 2.9mil（规则 ≥11.8mil，`Slot Region to Track`）。USB-C 的 VBUS/VBUS 焊盘只能**左出**绕行；同一封装内还可能有槽孔焊盘（`SLOT`），孔距按矩形包围盒算。
3. **`clearRouting()` 之后飞线缓存不刷新**：`getRatlines()` 仍返回旧飞线、DRC 报一堆 `Connection Error`（常见 `length 0` 的线在过孔坐标上）。落板保存后调用 `pcb_Document.startCalculatingRatline()` 等约 3 秒，再查 `getRatlines().total==0` 与 DRC。
4. **端点必须精确**：线-线相接端点对端点、线-过孔端点在过孔中心（或 T 形交点处分段）；过孔不可落在 SMD 焊盘内。EDA 会把 T 形交点/焊盘边界处自动拆成多段（回读 237→245 条属正常，总铜长不变）。
5. **焊盘内网同过孔**：同网过孔也不得压进焊盘铜（盘中孔），也不得快贴自身通孔（孔-孔 ≥0.3mm）。

## 7. 交付同步

- 证据（整板/局部 PNG + 结构化 JSON）、`examples/<板>/route_v3*.json`、`examples/<板>/README.md`、`README.md` 验收表、`docs/devlog.md`、`git add -A && git commit && git push` 并报告 commit id 与验证数字。
- 固化「改正 → 规范」：每次整改后把新踩的坑追加到 §6，把新门禁追加到 §5；规范文件与 `AGENTS.md` 同步提交（不把经验只留在对话里）。

## 8. 每次执行清单（照抄，不许跳步）

**开工前**
1. `lceda-pro session list` 找到 `origin:"user"` 且已打开目标工程的会话；别人的会话不动、不关用户会话。
2. dump 当前板留底（lines/vias/pours/pads/comps）→ `before_*.json`，可回滚。
3. 读 `examples/<板>/rules.json` 与 `pads_now_raw.txt`，确认线宽/间距/过孔/差分参数与槽孔/多边形焊盘几何。

**离线生成（先在脚本里跑绿，不碰 EDA）**
4. 按 §1–§4 画法写布线（复用 `examples/usbhub/tools/route_v3/route_v3.py` + `hub.py` + `stitching.py` 的结构）：电源/地扇出 → 差分 → 非差分 → 缝合孔；所有差分逐对算等长，短侧加 45° 蛇形。
5. 跑离线门禁 G1/G2/G3：`violations: 0`、`connectivity issues: 0`、共线重叠 0；同时打印每对 `DN/DP` 长度与差值（目标离线差 ≤10mil 留余量）。

**落板（脚本逐条 API，禁 autoRouting）**
6. `pcb_Document.clearRouting()` → 删 3 个铺铜 → 逐条 `pcb_PrimitiveLine.create(net, layer, x1, y1, x2, y2, w, false)`（EDA 层号 = 内部层号+1：Top 1 / Bottom 2）→ `pcb_PrimitiveVia.create(net, x, y, hole, dia)` → 重建铺铜 `GND L15 IN1_GND` / `+5V L16 IN2_5V0` / `GND L2 BOT_GND` → `save` → `rebuildAllCopperRegions()` → `save`。
7. `pcb_Document.startCalculatingRatline()` → 等约 3 秒。

**验收（逐条全绿才许交付）**
8. G4：`pcb_Drc.check(true, false, true)` → `passed:true` 且 `details:[]`；`getRatlines().total == 0`。
9. G5：`pcb_Net.getNetLength()` 逐对算差，每对 ≤10mil。
10. G6：dump 实际板 → 离线 G1/G2/G3 复核 0 违规 → 渲染整板 + 2×2 局部放大目检（差分并行紧耦合/无直角/缝合孔成网/过孔不贴焊盘/槽孔不压线）→ 更新 `route_v3.json`/证据 JSON/PNG/README 验收表/examples README/devlog → `git commit && git push` 并报告 commit id 与全部数字。

**只要任一条不绿：先修脚本再重新落板，不许口头解释放过。**
