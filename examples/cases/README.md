# 线灵 W5 · 3 个可运行案例

> 三个案例全部**离线可跑**（只需要 Python ≥3.11，不需要启动嘉立创EDA、不需要装任何第三方包），
> 输入文件都在本目录里，预期输出快照存在 [`examples/expected/`](../../examples/expected/)。
> 一条命令跑完全部案例并断言：

```bash
# 仓库根目录
python examples/cases/run_cases.py
# 预期：3/3 个案例通过（case01 18/18、case02 11/11、case03 11/11 项断言）
# 产物在 out/cases/<case>/；加 --report out/w5_cases.json 可另存机器可读报告
```

| 案例 | 验证什么 | 输入 | 预期结果（断言） |
|---|---|---|---|
| [`case01_basic`](case01_basic/README.md) | 正例：全流程 `rule → plan → route → check` | 官方 555 练习板网表/板快照/路径覆盖 + 真实落板后的最终快照与账本 | plan 11 步（6 route / 3 via / 1 pour / 1 finish）；route 离线演练 35 线 3 孔 1 铺铜、账本 39↔39 对账 OK；**check overall PASS（9/0/0/0），原生 DRC 0 违规、无 FAIL** |
| [`case02_violation`](case02_violation/README.md) | 反例：故意违规必报并给修正值 ① 3A 电源线压到 0.2mm ② 去耦电容远离 IC | 555 真实最终板只改 VCC 线宽为 0.2mm + VCC=3A 规则；一个最小合成板（C1 离 U1 电源脚 430mil） | ① `check` **exit 1 / overall FAIL**：`WIDTH-CURRENT-01`「7.874mil < 54mil」fix「加宽到 ≥54mil」+ `WIDTH-RULE-01`；② `check` exit 0 / overall WARN：只有 `PLACE-DECAP-01` WARN「430.0mil > 150mil」fix「挪到 U1.1 100mil 内」 |
| [`case03_rework`](case03_rework/README.md) | 改线：改 OUT 走向，**先删后画 + 账本对账**；反面对照「不删就叠画」会被抓出 | 555 旧板 OUT 3 段旧铜（基线画布）+ 新走向（与旧线共线 94.5/70mil 后分叉）+ 没删旧线的叠加快照 | 正面：`deleted=3` 再画 4 段，rounds delete×1 + line×4 全 ok，对账 ledger 4 ↔ canvas 4，旧铜残留 0；反面：`check` **exit 1 / FAIL**，`OVERLAP-01` 2 条「共线重叠 70.0mil / 94.5mil」fix「先删后画」 |

## 共同约定

- 每个案例目录里：输入文件 + 生成器/运行器（`build_fixtures.py` / `run_rework.py`）+ `README.md`（一条可复制命令、预期输出、断言）。
- 预期快照在 `examples/expected/<case>/*.json`：`run_cases.py` 同时做两层断言 —— 语义门禁（退出码、四态、关键字段与 fix 文案）+ 与预期 JSON 逐值相等。
- `examples/expected/` 由 `python examples/cases/run_cases.py --record` 更新（维护用；平时跑不带 `--record` 即为断言）。
- `case01` 的 route 步用内置仿真后端（`backend=sim`，内存画布演练，输出与真实 EDA 闭环逐项同数：35 线 / 3 孔 / 1 铺铜 / 39 轮）；
  真实 EDA 落板闭环（`--project` 临时副本）证据在 `docs/evidence/route-555-2027-01-01.json`。
  sim 的 `gates.drc` 是仿真后端的固定占位（0 违规）**不代表真实 DRC**；真实判定来自最后一步 `check`：
  真实落板后的最终板快照 `board_final.json` + 真实账本里的原生 DRC 记录 `journal_live_drc.json`。
- 反例（case02 ①、case03 反面）的 `exit 1` 是**预期**结果：案例断言「必须报 FAIL 并给出修正值」。

## 目录

```
examples/cases/
├─ README.md
├─ run_cases.py                 # 一键跑 3 个案例 + 断言（--report 存报告 / --record 录预期）
├─ case01_basic/                # 正例全流程
├─ case02_violation/            # 反例：细线 FAIL + 去耦 WARN（build_fixtures.py 可重建夹具）
└─ case03_rework/               # 改线先删后画 + 不删叠画反面对照（build_fixtures.py / run_rework.py）
```
