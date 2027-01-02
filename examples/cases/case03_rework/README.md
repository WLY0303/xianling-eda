# case03_rework · 改线：先删后画 + 账本对账，反面对照「不删就叠画」

> 改一个网络（OUT）的走向：**先把该网络旧铜删掉，再画新走向**，账本按 primitiveId 逐动作记账并对账；
> 反面：若绕过先删后画、把新走向直接叠在旧铜上，`check` 的 `OVERLAP-01` 必报 `FAIL` 并指出重叠长度。

## 输入（本目录，由 `build_fixtures.py` 可复现生成）

| 文件 | 是什么 | 怎么来的 |
|---|---|---|
| `rules.json` | 555 板规则（OUT 10mil / VCC 12mil / GND 12mil） | 与 case01 的 `xianling rule` 产物一致（digest `sha256:b5467c21e3f0710b`） |
| `plan_rework.json` | 只保留 OUT 改线 1 步 + 收尾门禁 1 步（seq 重排 1..2） | `build_fixtures.py` 从 `examples/555/plan.json` 派生 |
| `paths_rework.json` | OUT 新走向 `(750,344.5)→(750,250)→(820,250)→(914.5,344.5)→(970.3,344.5)` | 与旧线共用主干 94.5mil + 水平段 70mil 后分叉（旧线不删必重叠） |
| `baseline_state.json` | 基线画布（内存）状态：555 旧板 OUT 3 段旧铜 | `build_fixtures.py` 从 `examples/555/board.json` 取 OUT 3 段 |
| `board_overlap_raw.json` | **反面对照快照**：555 器件 + 旧 OUT 3 段 + 新 OUT 4 段（没删旧线 = 叠画） | `build_fixtures.py` |
| `drc_zero.json` | 原生 DRC 0 违规占位（555 旧板 `examples/555/drc.json` 本身 0 违规） | `build_fixtures.py` |

## 运行（仓库根目录）

```bash
# 正面（先删后画 + 对账）与反面（叠画被 check 抓出）一起跑：
python examples/cases/case03_rework/run_rework.py \
  --out out/cases/case03/journal_rework.json \
  --check-out out/cases/case03/check_overlap.json
```

`run_rework.py` 做三件事：
1. 以 `baseline_state.json`（OUT 3 段旧铜）为基线画布，用 `plan_rework.json` + `paths_rework.json` 跑 `run_route(SimBackend)` → 写账本；
2. 对 `board_overlap_raw.json`（旧铜 + 新线同时存在）跑 `python -m xianling check` → 写校验报告（`exit 1` 是**预期**，脚本照常返回 0）；
3. 打印摘要（删旧 / 画新 / 轮次 / 对账 / 重叠条数）。

或一条命令跑完全部并断言：`python examples/cases/run_cases.py -k case03`

## 预期输出

```
rework: 账本 -> out/cases/case03/journal_rework.json（mode=sim）
  step 1 route OUT: 完成 线 4 / 删旧 3 / 重试 0 / 回退 0
  rounds: 5（delete 1 / line 4），全部 ok = True
  baseline OUT 旧铜: 3 段 -> 最终画布: 4 段（旧铜残留 0 段）
  对账: OK（ledger 4 ↔ canvas 4，missing 0 / unexpected 0）
反面（不删就叠画）: check exit=1（预期 1）/ overall FAIL / OVERLAP-01 FAIL 2 条
  - OUT 同网同层共线重叠 70.0mil（line:7b8408fa7e148311×line:rework-new-2，层 1）…  fix: 删掉重叠段，在分叉点/过孔处严格分段重画（先删后画；SOP §6.1）
  - OUT 同网同层共线重叠 94.5mil（line:4624ca99f53fd6d9×line:rework-new-1，层 1）…  fix: 删掉重叠段，在分叉点/过孔处严格分段重画（先删后画；SOP §6.1）
```

预期 JSON 快照：`examples/expected/case03_rework/journal_rework.json`、`check_overlap.json`。

## 断言（`run_cases.py`，11 项）

- 基线 `baseline.nets.OUT` = 3 段旧铜 id（来自真实 555 旧板）；
- 改线步：`status done`、`actions.deleted == 3`、`actions.lines == 4`；
- 账本轮次：5 轮 = 1 次 delete + 4 次 line，全部 `ok`（`delete` 轮先于 `line` 轮）；
- 最终画布 4 段、旧铜 3 个 id 残留 0；
- 对账：`reconcile.ok == true`、`ledgerIds == actualIds == 4`、`missing/unexpected` 空；
- 反面：`check` 退出码 1、`overall FAIL`、`OVERLAP-01` FAIL 恰好 2 条（`70.0mil` 与 `94.5mil`）、每条 fix 都含「先删后画」、无 `SPACING-01` FAIL 噪声。

## 说明（诚实边界）

- 正面演练用内存仿真后端（`SimBackend`，不连 EDA）；对账逻辑与真实落板路径是同一套 `journal.py`
  （真实 EDA 的「删旧 → 画新 → 对账」证据见 `docs/evidence/route-555-journal-2027-01-01.json` 与 `tests/test_route.py::test_delete_before_draw_removes_baseline_lines`）。
- 反面对照是静态快照：把「没删旧线就直接叠画」的结果交给 `check`，由 `OVERLAP-01` 判定 FAIL —— 这正是线灵不自动「叠画」而坚持先删后画的原因。
- `plan_rework.json` 只留了 OUT 一步，所以账本里 `ledgerIds == actualIds == 4`（删旧 3 段是基线 id 的移除，不计入新增账本 id）。
