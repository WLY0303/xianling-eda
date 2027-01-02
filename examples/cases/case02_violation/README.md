# case02_violation · 反例：故意违规必须报 FAIL / WARN 并给出修正值

> 两个反例，证明「规则不是摆设」：① **3A 电源线压到 0.2mm** → 必须 `FAIL` 并给修正线宽；
> ② **去耦电容远离 IC 电源脚** → 必须 `WARN` 并给挪件距离建议。反例的 `exit 1` 是预期结果。

## 输入（本目录，由 `build_fixtures.py` 可复现生成）

| 文件 | 是什么 | 怎么来的 |
|---|---|---|
| `board_thin_vcc.json` | 555 真实最终板快照，**仅**把 VCC 8 段走线宽 12mil 改成 **0.2mm = 7.874mil** | `build_fixtures.py` 从 `../case01_basic/board_final.json` 派生（逐字段只改 VCC 线宽） |
| `rules_3a.json` | VCC=3.0A 的规则表（IPC-2221 外层 ΔT10 → 要求 **54mil**） | `xianling.rulegen.build_rules(netlist, "jlc-2l-1.6", currents={"VCC": 3.0})` |
| `board_decap_far.json` | 最小 3 网络合成板：U1(+5V/GND/SIG) + C1 去耦电容故意放在距 U1.1(+5V) **430mil** 处；其余几何干净 | `build_fixtures.py` 构造（45° 折点 / 间距 ≥6mil / 线宽合规 / 无悬空 / 无重叠） |
| `rules_decap.json` | 该合成板规则（+5V 1A=12mil、GND 10mil、SIG 6mil） | `build_fixtures.py` |
| `drc_zero.json` | 原生 DRC 0 违规占位（来源：555 真实落板收尾门禁 drc PASS 0 违规） | `build_fixtures.py` |

重建夹具：`python examples/cases/case02_violation/build_fixtures.py`

## 运行（仓库根目录）

```bash
# ① 3A 电源线压到 0.2mm：必须 exit 1 / overall FAIL，并给「加宽到 ≥54mil」的 fix
python -m xianling check examples/cases/case02_violation/board_thin_vcc.json \
  --rules examples/cases/case02_violation/rules_3a.json \
  --drc examples/cases/case02_violation/drc_zero.json \
  --json -o out/cases/case02/check_thin_vcc.json

# ② 去耦电容离 IC 电源脚 430mil：exit 0 / overall WARN，只报 PLACE-DECAP-01 一条并给挪件建议
python -m xianling check examples/cases/case02_violation/board_decap_far.json \
  --rules examples/cases/case02_violation/rules_decap.json \
  --drc examples/cases/case02_violation/drc_zero.json \
  --json -o out/cases/case02/check_decap_far.json
```

或一条命令跑完并断言：`python examples/cases/run_cases.py -k case02`

## 预期输出

### ① 3A 线 0.2mm（`board_thin_vcc.json` + `rules_3a.json`）→ `overall FAIL`，**exit 1**

```
FAIL {'PASS': 7, 'WARN': 0, 'FAIL': 2, 'UNKNOWN': 0}
FAIL WIDTH-CURRENT-01 VCC（3A）有 8/8 段走线宽 7.874mil < 规则要求 54mil（IPC-2221-W-EXT, PROC-MIN-W, PROC-MIN-S, PROC-VIA）
     fix: 把 VCC 走线加宽到 ≥54mil（按 3A/外层 IPC-2221 ΔT10 计算）；或换 2oz 铜 / 多根并行分流后重生成规则
FAIL WIDTH-RULE-01    VCC（power）有 8/8 段走线宽 7.874mil < 规则 width_mil 54mil
     fix: 把 VCC 走线加宽到 54mil（规则来源：IPC-2221-W-EXT, PROC-MIN-W, PROC-MIN-S, PROC-VIA）
```

### ② 去耦电容 430mil（`board_decap_far.json` + `rules_decap.json`）→ `overall WARN`，exit 0

```
WARN {'PASS': 8, 'WARN': 1, 'FAIL': 0, 'UNKNOWN': 0}
WARN PLACE-DECAP-01 去耦电容 C1 距最近 IC 电源脚 U1.1（+5V）430.0mil > 150mil（推荐 ≤100mil）
     fix: 下次布局把 C1 挪到 U1.1 电源脚 100mil 内并就近打孔；若 C1 是端口/输入滤波大电容，可按用途判读
```

预期 JSON 快照：`examples/expected/case02_violation/check_thin_vcc.json`、`check_decap_far.json`。

## 断言（`run_cases.py`，11 项）

- ① 进程 exit 1；`overall FAIL`；counts `FAIL=2 / UNKNOWN=0`；`WIDTH-CURRENT-01` FAIL 1 条（文案含 `7.874mil` 与 `54mil`，fix 含 `≥54mil`）；
  `WIDTH-RULE-01` FAIL 1 条（fix 含 `54mil`）；
- ② 进程 exit 0（WARN 不失败）；`overall WARN`；counts 恰好 `PASS 8 / WARN 1 / 0 / 0`；`PLACE-DECAP-01` WARN 1 条（文案含 `C1` 与 `430.0mil`，fix 含 `100mil` 与 `U1.1`）；无 FAIL。
