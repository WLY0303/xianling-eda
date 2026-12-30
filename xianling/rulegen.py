"""规则生成引擎：叠层库 + 网络类识别 + IPC-2221 载流线宽 + 差分阻抗初值 → rules.json。

纪律：进入 rules.json 的每个数字都必须能追溯到 rules/constraints.json 或 rules/stackups.json 的
rule_id / source；无来源的数字不进表。
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .netclass import classify, extract_nets, unwrap_netlist

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
MIL_PER_MM = 1.0 / 0.0254


class RuleError(ValueError):
    """规则生成阶段的输入/工艺错误（必须显式报错，不静默通过）。"""


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_constraints() -> dict:
    return load_json(RULES_DIR / "constraints.json")


def load_stackups() -> dict:
    return load_json(RULES_DIR / "stackups.json")


def get_stackup(name: str) -> dict:
    data = load_stackups()
    for s in data["stackups"]:
        if s["name"] == name:
            if not s.get("verified"):
                raise RuleError(f"叠层 {name} 未通过出处核验（verified=false），不得用于出规则")
            if not s.get("source"):
                raise RuleError(f"叠层 {name} 缺少 source 出处，不得用于出规则")
            return s
    names = ", ".join(x["name"] for x in data["stackups"])
    raise RuleError(f"未知叠层档位 {name!r}；可用：{names}")


# ---------------------------------------------------------------- 载流线宽
def ipc2221_width_mil(current_a: float, params: dict, copper_oz: float) -> float:
    """IPC-2221 载流线宽（mil）。current_a 必须 > 0。"""
    if current_a <= 0:
        raise RuleError(f"电流必须 > 0 A，收到 {current_a}")
    k = params["k"]
    b = params["b"]
    c = params["c"]
    dt = params["delta_t_c"]
    t_mil = copper_oz * params["t_mil_per_oz"]
    area = (current_a / (k * dt**b)) ** (1.0 / c)
    return area / t_mil


# ---------------------------------------------------------------- 差分阻抗
def microstrip_z0(w_mil: float, h_mil: float, t_mil: float, er: float) -> float:
    """IPC-2141 / Hammerstad 类微带单端阻抗近似（Ω）。"""
    return 87.0 / math.sqrt(er + 1.41) * math.log(5.98 * h_mil / (0.8 * w_mil + t_mil))


def stripline_z0(w_mil: float, h_mil: float, t_mil: float, er: float) -> float:
    """IPC-2141 带状线单端阻抗近似（Ω），h 为到参考平面距离（对称）。"""
    return 60.0 / math.sqrt(er) * math.log(1.9 * (2.0 * h_mil + t_mil) / (0.8 * w_mil + t_mil))


def zdiff_from_z0(z0: float, gap_mil: float, h_mil: float) -> float:
    return 2.0 * z0 * (1.0 - 0.48 * math.exp(-0.96 * gap_mil / h_mil))


def _bisect_width(target: float, gap: float, h_mil: float, t_mil: float, er: float,
                  w_lo: float, w_hi: float) -> float | None:
    """在 [w_lo, w_hi] 内解 microstrip Zdiff(W, gap)=target；无解返回 None。"""
    def f(w: float) -> float:
        return zdiff_from_z0(microstrip_z0(w, h_mil, t_mil, er), gap, h_mil) - target

    f_lo, f_hi = f(w_lo), f(w_hi)
    if f_lo < 0 or f_hi > 0:
        return None
    for _ in range(80):
        mid = 0.5 * (w_lo + w_hi)
        if f(mid) > 0:
            w_lo = mid
        else:
            w_hi = mid
    return 0.5 * (w_lo + w_hi)


def solve_diff(stackup: dict, target_ohm: float, preferred_gap_mil: float = 6.0) -> dict:
    """按叠层外层微带解出差分线宽 W 与线距 S（初值）。"""
    if target_ohm <= 0:
        raise RuleError(f"差分目标阻抗必须 > 0 Ω，收到 {target_ohm}")
    outer = stackup["impedance"].get("outer")
    if not outer:
        raise RuleError(f"叠层 {stackup['name']} 缺少外层阻抗参数")
    h_mil = outer["h_mm"] * MIL_PER_MM
    er = outer["er"]
    t_mil = stackup["outer_copper_oz"] * 1.378
    w_min = stackup["min_width_mil"]
    w_max = stackup["max_width_mil"]
    # 微带公式要求 5.98H/(0.8W+T) > 1，给出安全上限
    w_cap = min(w_max, 0.9 * (5.98 * h_mil - t_mil) / 0.8)
    if w_cap <= w_min:
        raise RuleError(f"叠层 {stackup['name']} 线宽范围不足以解阻抗（w_cap={w_cap:.1f}）")

    s_min = stackup["min_spacing_mil"]
    gaps = [round(s_min + 0.5 * i, 1) for i in range(0, 49)]  # s_min .. s_min+24mil
    gaps.sort(key=lambda g: (abs(g - preferred_gap_mil), g))

    for gap in gaps:
        w = _bisect_width(target_ohm, gap, h_mil, t_mil, er, w_min, w_cap)
        if w is None:
            continue
        w = round(w, 1)
        if w < w_min:
            continue
        achieved = zdiff_from_z0(microstrip_z0(w, h_mil, t_mil, er), gap, h_mil)
        err = abs(achieved - target_ohm) / target_ohm
        if err <= 0.05:
            return {
                "width_mil": w,
                "gap_mil": gap,
                "target_ohm": target_ohm,
                "achieved_ohm": round(achieved, 1),
                "layer": 1,
                "method": "microstrip",
                "h_mm": outer["h_mm"],
                "er": er,
                "note": "IPC-2141 微带近似公式初值，投板前用板厂阻抗计算器/场求解器复核",
            }
    raise RuleError(
        f"在 {stackup['name']} 工艺范围（线宽 {w_min}~{w_cap:.1f}mil，线距 ≥{s_min}mil）内无法解出 {target_ohm}Ω 差分阻抗"
    )


# ---------------------------------------------------------------- 规则生成
def _layer_pref(cls: str, stackup: dict) -> list[int]:
    layers = stackup["layers"]
    if cls == "ground":
        return [2, 1] if layers == 2 else [2, 16]
    if layers == 2:
        return [1, 2]
    return [1, 2, 15, 16]


def _target_for(net: str, info: dict, targets: dict, constraints: dict) -> tuple[float, str, str]:
    """返回 (target_ohm, rule_id, 说明)。优先级：--targets(网络名) > --targets(对名) > 接口规范 > 缺省。"""
    if net in targets:
        return float(targets[net]), "DIFF-TARGET-IF", f"--targets 指定 {net}={targets[net]}Ω"
    pair = info.get("pair", "")
    if pair in targets:
        return float(targets[pair]), "DIFF-TARGET-IF", f"--targets 指定差分对 {pair}={targets[pair]}Ω"
    imap = constraints["interface_impedance"]["map"]
    upper = pair.upper()
    for key in sorted(imap, key=lambda k: -len(k)):
        if upper.startswith(key.upper()):
            item = imap[key]
            return float(item["ohm"]), "DIFF-TARGET-IF", f"接口 {key}：{item['source']}"
    fb = float(constraints["interface_impedance"]["fallback_ohm"])
    return fb, "DIFF-TARGET-DEFAULT", f"未匹配接口规范，取缺省 {fb}Ω"


def build_rules(
    netlist_data: dict,
    stackup_name: str,
    currents: dict[str, float] | None = None,
    targets: dict[str, float] | None = None,
    overrides: dict[str, str] | None = None,
    width_overrides: dict[str, float] | None = None,
) -> dict:
    """生成 rules.json 内容（schema: rules/0.1）。输出与输入顺序无关（按网络名排序）。"""
    constraints = load_constraints()
    stackup = get_stackup(stackup_name)
    netlist = unwrap_netlist(netlist_data)
    classes = classify(netlist, overrides=overrides)
    nets = extract_nets(netlist)
    currents = {k: float(v) for k, v in (currents or {}).items()}
    targets = {k: float(v) for k, v in (targets or {}).items()}
    width_overrides = {k: float(v) for k, v in (width_overrides or {}).items()}

    w_min = stackup["min_width_mil"]
    w_max = stackup["max_width_mil"]
    s_min = stackup["min_spacing_mil"]
    sig_w = stackup["default_signal_width_mil"]
    pwr_w = stackup["default_power_width_mil"]
    default_via = dict(stackup["default_via"])
    power_via = dict(stackup["power_via"])
    c = constraints["rules"]

    out_rules = []
    for net in sorted(classes):
        info = classes[net]
        cls = info["class"]
        reason_parts = [f"分类 {cls}：{info['reason']}"]
        rule_ids: list[str] = []
        extra: dict = {}

        if cls == "ground":
            width, spacing, via = pwr_w, s_min, dict(default_via)
            rule_ids += ["CLASS-GND-POUR", "PROC-MIN-S", "PROC-VIA"]
            reason_parts.append("地网络优先铺铜；width_mil 仅作走线时下限，间距取工艺最小间距")
        elif cls == "power":
            explicit = net in currents
            cur = currents.get(net, float(constraints["currents"]["default_power_a"]))
            w_ipc = ipc2221_width_mil(cur, c["IPC-2221-W-EXT"]["params"], stackup["outer_copper_oz"])
            if explicit:
                # 显式给电流：按 IPC-2221 结果取整，仅受工艺下限托底（保证 0.5/1/3A 严格单调）
                width = max(w_min, float(math.ceil(w_ipc)))
                floor_note = f"取 max(工艺下限 {w_min}mil, 计算值) = {width:g}mil"
                rule_ids += ["IPC-2221-W-EXT", "PROC-MIN-W", "PROC-MIN-S", "PROC-VIA"]
            else:
                # 未给电流：用默认电流估算，并与档位默认电源线宽取大
                width = max(pwr_w, float(math.ceil(w_ipc)))
                floor_note = f"取 max(默认电源线宽 {pwr_w}mil, 计算值) = {width:g}mil"
                rule_ids += ["IPC-2221-W-EXT", "CLASS-PWR-MIN", "PROC-MIN-S", "PROC-VIA"]
            if width > w_max:
                raise RuleError(
                    f"网络 {net} 电流 {cur}A 按 IPC-2221 需线宽 {w_ipc:.1f}mil，超过叠层上限 {w_max}mil；"
                    f"建议加铜厚、改内层或铺铜"
                )
            spacing = s_min
            via = dict(power_via)
            src = "显式 --currents" if explicit else "未指定电流，按默认值估算"
            reason_parts.append(
                f"电源网络（{src}）：I={cur}A，外层 IPC-2221(ΔT=10°C, 1oz) 算得 {w_ipc:.1f}mil，"
                f"{floor_note}"
            )
            extra["current_a"] = cur
        elif cls == "diff":
            target, tgt_rule, tgt_reason = _target_for(net, info, targets, constraints)
            d = solve_diff(stackup, target)
            width, spacing = d["width_mil"], d["gap_mil"]
            via = dict(default_via)
            rule_ids += ["DIFF-MICROSTRIP", tgt_rule, "PROC-VIA"]
            reason_parts.append(
                f"差分对 {info.get('pair')}（{net} / {info.get('pair_peer', net)}）：{tgt_reason}；"
                f"按 {stackup['name']} 外层微带（H={d['h_mm']}mm, Er={d['er']}）解得 "
                f"W={d['width_mil']}mil / S={d['gap_mil']}mil，回算 {d['achieved_ohm']}Ω；{d['note']}"
            )
            extra["differential"] = {
                "pair": info.get("pair", ""),
                "role": info.get("pair_role"),
                "peer": info.get("pair_peer"),
                "width_mil": d["width_mil"],
                "gap_mil": d["gap_mil"],
                "target_ohm": target,
                "achieved_ohm": d["achieved_ohm"],
                "layer": d["layer"],
            }
            extra["impedance"] = {
                "target_ohm": target,
                "achieved_ohm": d["achieved_ohm"],
                "method": d["method"],
                "note": d["note"],
            }
        elif cls in ("clock", "analog"):
            width = sig_w
            spacing = max(s_min, 2.0 * width)  # 3W：中心距 3W ⇒ 边距 2W
            via = dict(default_via)
            rule_ids += ["CLASS-SIG-W", "SI-3W", "PROC-VIA"]
            reason_parts.append(
                f"{'时钟' if cls == 'clock' else '模拟'}网络：默认线宽 {width:g}mil，3W 原则取边距 "
                f"max({s_min}mil, 2×{width:g}mil) = {spacing:g}mil"
            )
        else:  # signal / other / highspeed 等按信号默认
            width = sig_w
            spacing = s_min
            via = dict(default_via)
            rule_ids += ["CLASS-SIG-W", "PROC-MIN-S", "PROC-VIA"]
            reason_parts.append(f"信号网络：默认线宽 {width:g}mil，间距取工艺最小间距 {s_min:g}mil")

        # 显式线宽要求（--widths）：低于工艺下限或超上限必须报错
        if net in width_overrides:
            req = width_overrides[net]
            if req < w_min:
                raise RuleError(
                    f"网络 {net} 要求线宽 {req}mil 低于 {stackup['name']} 工艺下限 {w_min}mil，拒绝生成"
                )
            if req > w_max:
                raise RuleError(
                    f"网络 {net} 要求线宽 {req}mil 超过 {stackup['name']} 工艺上限 {w_max}mil，拒绝生成"
                )
            reason_parts.append(f"--widths 显式指定线宽 {req}mil（工艺范围 {w_min}~{w_max}mil 内）")
            width = req

        rule = {
            "net": net,
            "class": cls,
            "class_reason": info["reason"],
            "class_confidence": info["confidence"],
            "width_mil": width,
            "spacing_mil": spacing,
            "via": via,
            "layer_pref": _layer_pref(cls, stackup),
            "rule_ids": rule_ids,
            "reason": "；".join(reason_parts),
        }
        rule.update(extra)
        out_rules.append(rule)

    return {
        "schemaVersion": "rules/0.1",
        "process": {
            "name": stackup["name"],
            "layers": stackup["layers"],
            "copper_oz": stackup["outer_copper_oz"],
            "min_width_mil": w_min,
            "min_spacing_mil": s_min,
            "min_drill_mil": stackup["min_drill_mil"],
        },
        "stackup": {
            "name": stackup["name"],
            "layers": stackup["layers"],
            "thickness_mm": stackup["thickness_mm"],
            "copper_oz": stackup["outer_copper_oz"],
            "source": stackup["source"],
            "verified": bool(stackup.get("verified")),
        },
        "rules": out_rules,
    }


def summary(rules: dict) -> dict:
    """输出统计，供 CLI 打印。"""
    counts: dict[str, int] = {}
    for r in rules["rules"]:
        counts[r["class"]] = counts.get(r["class"], 0) + 1
    pairs = sorted({r["differential"]["pair"] for r in rules["rules"] if "differential" in r})
    return {"nets": len(rules["rules"]), "classes": counts, "diffPairs": pairs}
