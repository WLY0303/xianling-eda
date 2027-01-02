# case01_basic · 正例：全流程 `rule → plan → route → check`

> 官方 555 练习板（7 器件 / 7 网络）的**离线全流程**：规则生成 → 施工规划 → 逐段落笔（内存演练）→ 合规校验。
> 预期：**DRC 无 FAIL、四态 PASS（9/0/0/0）**。

## 输入（本目录）

| 文件 | 是什么 | 来源 |
|---|---|---|
| `netlist.json` | 555 板网表（7 网络：VCC/GND/CONT/DIS/LEDA/OUT/THRES） | `examples/555/netlist.json`（真实工程回读） |
| `board.json` | 布线**前**的板快照（旧布线 38 线 / 4 孔，7 器件 / 20 焊盘） | `examples/555/board.json` |
| `paths.json` | 6 条信号/电源线的落板级路径微调（全 45° 折弯、接焊盘中心、GND 走扇出过孔+底层铺铜） | `examples/555/paths.json` |
| `board_final.json` | 真实 EDA 落笔后的**最终板快照**（35 线 / 3 过孔 / 1 铺铜） | `docs/evidence/route-555-final-board-2027-01-01.json` |
| `journal_live_drc.json` | 真实 EDA 落笔账本（收尾门禁 `drc`：PASS / 0 违规） | `examples/555/journal.json` |

## 运行（仓库根目录，逐条可复制）

```bash
# 1) rule：网络类识别 + 叠层载流 + 过孔 → rules.json（VCC 1A → 12mil）
python -m xianling rule examples/cases/case01_basic/netlist.json --stackup jlc-2l-1.6 \
  --currents '{"VCC":1.0}' -o out/cases/case01/rules.json

# 2) plan：施工规划图 + 可 dry-run 的 playbook（11 步）
python -m xianling plan out/cases/case01/rules.json --board examples/cases/case01_basic/board.json \
  -o out/cases/case01/plan.json --emit-playbook out/cases/case01/playbook.json

# 3) route：逐段落笔（离线 sim 内存画布演练；不连 EDA）
python -m xianling route out/cases/case01/plan.json --rules out/cases/case01/rules.json \
  --paths examples/cases/case01_basic/paths.json -o out/cases/case01/journal.json

# 4) check：对真实落板后的最终快照做合规校验（原生 DRC 取真实账本收尾门禁）
python -m xianling check examples/cases/case01_basic/board_final.json --rules out/cases/case01/rules.json \
  --journal examples/cases/case01_basic/journal_live_drc.json --json -o out/cases/case01/check.json
```

或者一条命令跑完本案例并断言：`python examples/cases/run_cases.py -k case01`

## 预期输出

| 步 | 关键输出 | 预期 |
|---|---|---|
| rule | `classes` | `ground=1, power=1, signal=5`；VCC(power) 12mil / spacing 6mil / current 1.0A；信号 10mil；GND 12mil |
| plan | `plan: 7 nets`，`playbook: 15 ops` | 阶段 P0 power 1 / P1 clock 0 / P2 diff 0 / P3 analog 0 / P4 signal 5 / P5 ground 1；steps **11**（route 6 / via 3 / pour 1 / finish 1）；keepouts 0；tips 3 (INFO)；channels 6 ok；via budget 9；digests `rules sha256:b5467c21e3f0710b / board sha256:d1cd80407621b6a8` |
| route | `rounds: 39（ok 39 / failed 0）` | 11 步全 done；`final: lines 35 / vias 3 / pours 1`；对账 **OK**（账本 39 id ↔ 画布 39 id，missing 0 / unexpected 0）；`result: OK` |
| check | `overall PASS` | counts `PASS 9 / WARN 0 / FAIL 0 / UNKNOWN 0`；`nativeDrc: {provided: true, violations: 0}`；exit 0 |

预期 JSON 快照：`examples/expected/case01_basic/{rules,plan,playbook,journal,check}.json`（与产出逐值相等）。

## 断言（`run_cases.py` 里写死，18 项）

- rule：7 网络；VCC = power / 12mil / 1A；类别分布 power 1 / signal 5 / ground 1；
- plan：11 步且步骤类型分布 `{route 6, via 3, pour 1, finish 1}`；`rulesDigest` / `boardDigest` 与预期一致（同输入可复现）；
- route：`mode == sim`；11 步全 done；`final` 35/3/1；对账 39↔39、missing/unexpected 空；重试 0 / 回退 0；
- check：`overall PASS`、counts 9/0/0/0、原生 DRC 0 违规、无 FAIL/UNKNOWN 条目；退出码 0。

## 说明（诚实边界）

- 第 3 步是**离线仿真后端**（`backend=sim`）：用于证明 plan→逐段落笔→账本→对账在全流程里可复现；
  它产出的 35 线 / 3 孔 / 1 铺铜 / 39 轮与真实 EDA 闭环逐项同数（`docs/evidence/route-555-2027-01-01.json`）。
- sim 账本里 `gates.drc/ratlines` 是仿真后端的固定占位，**不是真实 DRC**；真实判定由第 4 步 `check` 给出：
  快照是真实落板最终板，DRC 取自真实账本收尾门禁（`pcb_Drc.check` 0 违规）。
- 想对真实 EDA 再跑一遍第 3 步：复制 `examples/555/project/` 到临时目录，加 `--project <临时副本.eprj3>` 即可（见仓库 README §4e）。
