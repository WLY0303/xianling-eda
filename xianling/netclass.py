"""网络类自动识别：扫网表（引脚/命名/差分属性）把每个网络归入 class。

分类枚举：power / ground / clock / diff / highspeed / analog / signal / other
规则数据在 rules/netclass.json（带 rule_id 与 source）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"


def load_netclass_rules() -> dict:
    return json.loads((RULES_DIR / "netclass.json").read_text(encoding="utf-8"))


def unwrap_netlist(data: dict) -> dict:
    """兼容两种输入：完整样本 {source,note,netlist:{...}} 或内层 {components:{...}}。"""
    if "netlist" in data and isinstance(data["netlist"], dict) and "components" in data["netlist"]:
        return data["netlist"]
    if "components" in data:
        return data
    raise ValueError("网表缺少 components 字段")


def extract_nets(netlist: dict) -> dict[str, list[dict]]:
    """返回 {net: [{des, pin, name, pin_class, diff_class}, ...]}（按位号/脚号排序）。"""
    nets: dict[str, list[dict]] = {}
    for comp in netlist.get("components", {}).values():
        props = comp.get("props", {})
        des = props.get("Designator", "?")
        for pin_no, info in (comp.get("pinInfoMap") or {}).items():
            net = info.get("net")
            if not net:
                continue
            nets.setdefault(net, []).append(
                {
                    "des": des,
                    "pin": str(pin_no),
                    "name": info.get("name", "") or "",
                    "pin_class": info.get("pinClass", "") or "",
                    "diff_class": info.get("pinDifferentialPairClass", "") or "",
                }
            )
    for pins in nets.values():
        pins.sort(key=lambda p: (p["des"], p["pin"]))
    return nets


def _match_name(rules: list[dict], net: str) -> tuple[str, dict] | None:
    for r in rules:
        if r.get("type") == "name_regex" and re.search(r["pattern"], net):
            return r["class"], r
    return None


def _match_pin(rules: list[dict], pins: list[dict]) -> tuple[str, dict] | None:
    for r in rules:
        if r.get("type") != "pin_name_regex":
            continue
        rx = re.compile(r["pattern"])
        for p in pins:
            if p["name"] and rx.search(p["name"]):
                return r["class"], r
    return None


def _diff_pairs(nets: dict[str, list[dict]], cfg: dict) -> dict[str, dict]:
    """返回 {pair_key: {"p": net, "n": net, "rule_id": ..., "reason": ...}}。"""
    pairs: dict[str, dict] = {}
    # 1) 引脚差分属性优先（硬依据）
    for net, pins in nets.items():
        dc = next((p["diff_class"] for p in pins if p["diff_class"]), None)
        if dc and dc not in pairs:
            pairs[dc] = {"p": net, "n": None, "rule_id": "NC-DIFF-PIN", "reason": f"引脚差分属性 {dc}"}
    # 2) 成对后缀
    suffixes = sorted((tuple(s) for s in cfg["pair_suffixes"]), key=lambda x: -max(len(x[0]), len(x[1])))
    for net in sorted(nets):
        if any(net in (v["p"], v["n"]) for v in pairs.values()):
            continue
        for pos, neg in suffixes:
            if net.endswith(pos) and len(net) > len(pos):
                base = net[: -len(pos)]
                cand = base + neg
                if cand in nets:
                    key = base.strip("_") or base
                    pairs.setdefault(key, {"p": net, "n": cand, "rule_id": "NC-DIFF-01",
                                           "reason": f"成对命名 {net}/{cand}（NC-DIFF-01）"})
                    break
            if net.endswith(neg) and len(net) > len(neg):
                base = net[: -len(neg)]
                cand = base + pos
                if cand in nets:
                    key = base.strip("_") or base
                    pairs.setdefault(key, {"p": cand, "n": net, "rule_id": "NC-DIFF-01",
                                           "reason": f"成对命名 {cand}/{net}（NC-DIFF-01）"})
                    break
    # 补齐只有单侧的引脚差分属性对
    for v in pairs.values():
        if v["n"] is None:
            v["n"] = v["p"]
    return pairs


def classify(netlist: dict, overrides: dict[str, str] | None = None) -> dict[str, dict]:
    """对网表做网络类识别，返回 {net: {class, confidence, reason, pair?, pair_role?}}。"""
    cfg = load_netclass_rules()
    nets = extract_nets(netlist)
    overrides = {k: v for k, v in (overrides or {}).items() if v}
    pairs = _diff_pairs(nets, cfg["diff"])
    net_to_pair = {}
    for key, v in pairs.items():
        if v["p"] == v["n"]:
            net_to_pair[v["p"]] = (key, "p")
        else:
            net_to_pair[v["p"]] = (key, "p")
            net_to_pair[v["n"]] = (key, "n")

    out: dict[str, dict] = {}
    for net in sorted(nets):
        pins = nets[net]
        if net in overrides:
            out[net] = {"class": overrides[net], "confidence": "override",
                        "reason": f"人工覆盖 --override：{overrides[net]}"}
            continue
        if net in net_to_pair:
            key, role = net_to_pair[net]
            v = pairs[key]
            out[net] = {"class": "diff", "confidence": "high", "pair": key, "pair_role": role,
                        "reason": v["reason"], "pair_peer": v["n"] if role == "p" else v["p"]}
            continue
        hit = _match_name(cfg["rules"], net) or _match_pin(cfg["rules"], pins)
        if hit:
            cls, rule = hit
            out[net] = {"class": cls, "confidence": rule["confidence"],
                        "reason": f"{rule['id']}：{rule['source']}"}
            continue
        fb = cfg["fallback"]
        if re.search(fb["unnamed_pattern"], net):
            out[net] = {"class": fb["unnamed_class"], "confidence": "low",
                        "reason": f"{fb['reason']}（{net} 为 EDA 自动编号）"}
        else:
            out[net] = {"class": fb["named_class"], "confidence": "low",
                        "reason": f"{fb['reason']}（未命中任何命名/引脚规则）"}
    return out
