"""W3 规划引擎：rules.json + board.json → plan.json (plan/0.2) + playbook.json (playbook/0.1)。

纪律（与 rulegen / SOP 一致）：
- 只读 rules.json + board.json + rules/plan_rules.json，不调用 EDA、不自动布线；
- 同一输入两次运行逐字节一致：全部排序稳定，禁随机、禁时间戳；
- 输出 phases / keepouts / tips / steps / channels / via_budget / layer_plan，每个数字都能追溯到
  rules.json 的 rule_id 或 rules/plan_rules.json 的 rule_id + source；
- playbook 只是「可 --dry-run 校验的命令清单」，真正落笔由 W4 `xianling route` 执行。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
PLAN_VERSION = "plan/0.2"
PLAYBOOK_VERSION = "playbook/0.1"

ALLOWED_COMMANDS = (
    "pcb_PrimitiveLine.create",
    "pcb_PrimitiveVia.create",
    "pcb_PrimitivePour.create",
    "pcb_Document.save",
)
KNOWN_CLASSES = ("power", "ground", "clock", "diff", "highspeed", "analog", "signal", "other")


class PlanError(ValueError):
    """规划阶段的输入/规则错误（必须显式报错，不静默降级）。"""


# ---------------------------------------------------------------- 基础工具
def load_plan_rules() -> dict:
    return json.loads((RULES_DIR / "plan_rules.json").read_text(encoding="utf-8"))


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()[:16]


def _unwrap_board(board_doc) -> dict:
    if not isinstance(board_doc, dict):
        raise PlanError("board 必须是 JSON 对象")
    b = board_doc.get("board") if isinstance(board_doc.get("board"), dict) else board_doc
    if not isinstance(b.get("components"), list):
        raise PlanError("board.json 缺少 components 数组")
    return b


def _validate_rules(rules: dict) -> None:
    if not isinstance(rules, dict):
        raise PlanError("rules 必须是 JSON 对象")
    rs = rules.get("rules")
    if not isinstance(rs, list) or not rs:
        raise PlanError("rules.json 缺少 rules 数组")
    layers = (rules.get("process") or {}).get("layers")
    if layers not in (2, 4):
        raise PlanError(f"rules.process.layers 仅支持 2/4，收到 {layers!r}")
    seen = set()
    for r in rs:
        net = r.get("net")
        if not net:
            raise PlanError("rules 中存在缺少 net 的条目")
        if net in seen:
            raise PlanError(f"rules 中网络重复：{net}")
        seen.add(net)
        if r.get("class") not in KNOWN_CLASSES:
            raise PlanError(f"{net} 的 class 非法：{r.get('class')!r}")
        w, s = r.get("width_mil"), r.get("spacing_mil")
        if not isinstance(w, (int, float)) or w <= 0:
            raise PlanError(f"{net} 的 width_mil 必须为正数，收到 {w!r}")
        if not isinstance(s, (int, float)) or s < 0:
            raise PlanError(f"{net} 的 spacing_mil 必须为非负数，收到 {s!r}")
        via = r.get("via") or {}
        dh, dv = via.get("drill_mil"), via.get("diameter_mil")
        if not (isinstance(dh, (int, float)) and isinstance(dv, (int, float)) and dh > 0 and dv > dh):
            raise PlanError(f"{net} 的 via 尺寸非法：{via!r}")
        if not r.get("rule_ids"):
            raise PlanError(f"{net} 缺少 rule_ids")
        if not r.get("reason"):
            raise PlanError(f"{net} 缺少 reason")


def _designator_prefix(des: str) -> str:
    m = re.match(r"([A-Za-z]+)", str(des or ""))
    return m.group(1).upper() if m else ""


def _matches_detect(comp: dict, detect: dict) -> bool:
    pre = _designator_prefix(comp.get("designator", ""))
    if pre and pre in [str(p).upper() for p in detect.get("designator_prefix", [])]:
        return True
    text = " ".join(str(comp.get(k, "") or "") for k in ("name", "footprint")).upper()
    return any(str(kw).upper() in text for kw in detect.get("keywords", []))


def _numbers(obj):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        yield float(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _numbers(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _numbers(v)


def _comp_bbox(comp: dict, cfg: dict) -> tuple[tuple[float, float, float, float], str]:
    """器件 bbox：优先 board.json 的 bbox，其次真实焊盘几何，最后按中心 ± 名义半宽兜底（标注 nominal）。"""
    bb = comp.get("bbox")
    if isinstance(bb, (list, tuple)) and len(bb) == 4 and all(isinstance(v, (int, float)) for v in bb):
        x0, y0, x1, y1 = (float(v) for v in bb)
        return (round(min(x0, x1), 2), round(min(y0, y1), 2), round(max(x0, x1), 2), round(max(y0, y1), 2)), "bbox"
    xs: list[float] = []
    ys: list[float] = []
    for pad in comp.get("pads") or []:
        if all(isinstance(pad.get(k), (int, float)) for k in ("x", "y", "w", "h")):
            px, py, pw, ph = (float(pad[k]) for k in ("x", "y", "w", "h"))
            xs += [px - pw / 2.0, px + pw / 2.0]
            ys += [py - ph / 2.0, py + ph / 2.0]
    if xs:
        return (round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)), "pads"
    half = float(cfg["nominal_comp_half_mil"])
    cx, cy = float(comp.get("x", 0.0)), float(comp.get("y", 0.0))
    return (round(cx - half, 2), round(cy - half, 2), round(cx + half, 2), round(cy + half, 2)), "nominal"


def _board_extent(board: dict, comp_bbox: dict, cfg: dict) -> tuple[float, float, float, float]:
    """板范围 = 板框多边形包围盒 ∪ 器件 bbox（板框格式不一致时保证不裁掉器件）。"""
    xs: list[float] = []
    ys: list[float] = []
    for o in board.get("outlines") or []:
        nums = list(_numbers(o.get("polygon")))
        if len(nums) >= 2:
            xs += nums[0::2]
            ys += nums[1::2]
    for (bb, _src) in comp_bbox.values():
        xs += [bb[0], bb[2]]
        ys += [bb[1], bb[3]]
    if not xs:
        half = float(cfg["nominal_comp_half_mil"])
        return (-half, -half, half, half)
    return (round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2))


# ---------------------------------------------------------------- 阶段顺序
def parse_phase_order(spec: str | None, plan_rules: dict | None = None) -> list[str]:
    """解析 --phase-order；默认顺序来自 rules/plan_rules.json PHASE-ORDER-01。必须是默认键的全排列。"""
    pr = plan_rules or load_plan_rules()
    cfg = pr["rules"]["PHASE-ORDER-01"]
    default = list(cfg["default"])
    if not spec:
        return default
    keys = [k.strip() for k in str(spec).split(",") if k.strip()]
    unknown = [k for k in keys if k not in default]
    if unknown:
        raise PlanError(f"--phase-order 含未知阶段 {unknown}；可选：{', '.join(default)}")
    if len(set(keys)) != len(keys):
        raise PlanError("--phase-order 有重复阶段")
    missing = [k for k in default if k not in keys]
    if missing:
        raise PlanError(f"--phase-order 缺少阶段 {missing}；必须是 {', '.join(default)} 的全排列")
    return keys


# ---------------------------------------------------------------- 引脚/网络点
def _collect_pins(board: dict, rules_by_net: dict) -> dict[str, list[dict]]:
    """把板快照里的焊盘映射成各网络的引脚点；无焊盘坐标时退化为器件中心（approx=True，同器件同网络只记一次）。"""
    pins: dict[str, list[dict]] = {net: [] for net in rules_by_net}
    comps = sorted(board.get("components") or [], key=lambda c: str(c.get("designator", "")))
    for comp in comps:
        des = str(comp.get("designator", ""))
        seen_centers: set[str] = set()
        pads = sorted(comp.get("pads") or [], key=lambda p: (str(p.get("padNumber", "")), str(p.get("net") or "")))
        for pad in pads:
            net = pad.get("net")
            if net not in pins:
                continue
            num = str(pad.get("padNumber", ""))
            has_geom = isinstance(pad.get("x"), (int, float)) and isinstance(pad.get("y"), (int, float))
            if has_geom:
                p = {"x": round(float(pad["x"]), 2), "y": round(float(pad["y"]), 2), "ref": des, "pin": num,
                     "through": bool(pad.get("through")), "approx": False}
            else:
                key = f"{des}|{net}"
                if key in seen_centers:
                    continue
                seen_centers.add(key)
                p = {"x": round(float(comp["x"]), 2), "y": round(float(comp["y"]), 2), "ref": des, "pin": num,
                     "through": bool(pad.get("through")), "approx": True}
            pins[net].append(p)
    for net in pins:
        pins[net].sort(key=lambda p: (p["x"], p["y"], p["ref"], p["pin"]))
    return pins


def _order_path(points: list[dict]) -> list[dict]:
    """最近邻串联焊盘点（起点取 (x,y) 字典序最小；平局按 x,y,ref,pin 确定性打破）。"""
    uniq: list[dict] = []
    seen: set[tuple[float, float]] = set()
    for p in sorted(points, key=lambda p: (p["x"], p["y"], p["ref"], p["pin"])):
        key = (round(p["x"], 2), round(p["y"], 2))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(p)
    if len(uniq) <= 1:
        return uniq
    remaining = uniq[1:]
    path = [uniq[0]]
    while remaining:
        cur = path[-1]
        nxt = min(
            remaining,
            key=lambda p: ((p["x"] - cur["x"]) ** 2 + (p["y"] - cur["y"]) ** 2, p["x"], p["y"], p["ref"], p["pin"]),
        )
        remaining.remove(nxt)
        path.append(nxt)
    return path


# ---------------------------------------------------------------- 层分配
def _build_layer_plan(rules: dict, plan_rules: dict) -> dict:
    cfg_all = plan_rules["rules"]["LAYER-PLAN-01"]
    layers = int(rules["process"]["layers"])
    rules_sorted = sorted(rules["rules"], key=lambda r: r["net"])
    ground_nets = [r["net"] for r in rules_sorted if r["class"] == "ground"]
    power_nets = [r for r in rules_sorted if r["class"] == "power"]
    main_ground = "GND" if "GND" in ground_nets else (ground_nets[0] if ground_nets else None)

    if layers >= 4:
        cfg = cfg_all["four_layer"]
        main_power = None
        for cand in cfg.get("power_plane_priority", []):
            if any(r["net"] == cand for r in power_nets):
                main_power = cand
                break
        if main_power is None and power_nets:
            main_power = sorted(power_nets, key=lambda r: (-float(r["width_mil"]), r["net"]))[0]["net"]
        route_layer = int(cfg["route"])
        bottom = int(cfg["bottom"])
        pg, pp = int(cfg["plane_ground"]), int(cfg["plane_power"])
        g_tag = re.sub(r"[^A-Za-z0-9]", "", main_ground or "GND").upper() or "GND"
        p_tag = (re.sub(r"[^A-Za-z0-9]", "", main_power or "PWR").upper() or "PWR") + "0"
        roles = cfg["layer_roles"]
        defs = [
            {"layer": route_layer, "name": "Top", "role": roles["1"]},
            {"layer": pg, "name": "IN1", "role": roles["15"].replace("IN1_GND", f"IN1_{g_tag}")},
            {"layer": pp, "name": "IN2", "role": roles["16"].replace("IN2_5V0", f"IN2_{p_tag}") if main_power else "plane: 备用内层（无主电源网络，不铺铜）"},
            {"layer": bottom, "name": "Bottom", "role": roles["2"]},
        ]
        pours: list[dict] = []
        plane_map: dict[str, int] = {}
        if main_ground:
            pours.append({"net": main_ground, "layer": pg, "name": f"IN1_{g_tag}", "role": "plane"})
            plane_map[main_ground] = pg
        if main_power:
            pours.append({"net": main_power, "layer": pp, "name": f"IN2_{p_tag}", "role": "plane"})
            plane_map[main_power] = pp
        if main_ground:
            pours.append({"net": main_ground, "layer": bottom, "name": f"BOT_{g_tag}", "role": "pour"})
        note = (f"4 层：Top 走全部差分/信号/非平面电源主干与扇出；IN1 整板 GND 平面、IN2 主电源"
                f"{'（' + main_power + '）' if main_power else ''}整板平面，内层不分割；"
                f"主电源主干由内层平面配送（外层仅短桩扇出+过孔），Bottom 走 GND 铺铜并只借层短跳。")
    else:
        cfg = cfg_all["two_layer"]
        route_layer = int(cfg["route"])
        bottom = int(cfg["bottom"])
        roles = cfg["layer_roles"]
        defs = [
            {"layer": route_layer, "name": "Top", "role": roles["1"]},
            {"layer": bottom, "name": "Bottom", "role": roles["2"]},
        ]
        pours = []
        plane_map = {}
        if main_ground:
            pours.append({"net": main_ground, "layer": bottom, "name": "BOT_GND", "role": "pour"})
            plane_map[main_ground] = bottom
        note = "2 层：Top 走全部线；Bottom 走 GND 铺铜作参考平面（无内层平面，差分/时钟路径尽量短且不跨分割）。"

    net_layers: dict[str, dict] = {}
    for r in rules_sorted:
        net, cls = r["net"], r["class"]
        pname = next((p["name"] for p in pours if p["net"] == net and p["role"] == "plane"), None)
        if cls == "ground" and net == main_ground:
            pname = next((p["name"] for p in pours if p["net"] == net), f"BOT_{main_ground}")
            net_layers[net] = {"class": cls, "route": None, "plane": plane_map.get(net), "plane_name": pname}
        elif pname:
            # 已分配内层整板平面（主电源）：主干由平面配送，外层/底层只留短桩扇出与平面铺铜，不拉跨板长线
            net_layers[net] = {"class": cls, "route": None, "plane": plane_map.get(net), "plane_name": pname}
        else:
            rl = route_layer
            if cls == "diff" and isinstance(r.get("differential"), dict):
                d_layer = r["differential"].get("layer")
                if isinstance(d_layer, int) and d_layer in (1, 2, 15, 16):
                    rl = d_layer
            net_layers[net] = {"class": cls, "route": int(rl), "plane": plane_map.get(net), "plane_name": None}

    return {
        "layers": defs,
        "net_layers": net_layers,
        "plane_map": {k: plane_map[k] for k in sorted(plane_map)},
        "pours": pours,
        "reference_note": note,
        "diff_layer_policy": "差分对同层（外层微带）；换层只用 Bottom(2) 短跳，每对 ≤2 孔，换层孔旁补 GND 回流缝合孔",
        "rule_ids": ["LAYER-PLAN-01"],
        "source": cfg_all["source"],
    }


# ---------------------------------------------------------------- 禁布区 / 去耦 / 差分
def _build_keepouts(board: dict, rules: dict, pins: dict, comps: dict, comp_bbox: dict, plan_rules: dict) -> list[dict]:
    pr = plan_rules["rules"]
    rules_by_net = {r["net"]: r for r in rules["rules"]}
    keepouts: list[dict] = []

    # 1) KEEPOUT-XTAL-01 / KEEPOUT-IND-01：按位号前缀或封装/名称关键词识别晶振、电感
    for rid in ("KEEPOUT-XTAL-01", "KEEPOUT-IND-01"):
        cfg = pr[rid]
        for comp in sorted(board.get("components") or [], key=lambda c: str(c.get("designator", ""))):
            if not _matches_detect(comp, cfg["detect"]):
                continue
            des = str(comp["designator"])
            bb, src = comp_bbox[des]
            margin = float(cfg.get("margin_mil", 0.0))
            rect = [round(bb[0] - margin, 2), round(bb[1] - margin, 2),
                    round(bb[2] - bb[0] + 2 * margin, 2), round(bb[3] - bb[1] + 2 * margin, 2)]
            entry = {
                "rule_id": rid,
                "kind": cfg["kind"],
                "action": cfg["action"],
                "rect": rect,
                "layer": 0,
                "refs": [des],
                "reason": cfg["reason"],
                "measured": {"bbox_source": src},
                "source": cfg["source"],
            }
            if rid == "KEEPOUT-XTAL-01":
                allow = sorted({p.get("net") for p in (comp.get("pads") or []) if p.get("net") in rules_by_net})
                entry["allow_nets"] = allow
            else:
                entry["allow_nets"] = []
            keepouts.append(entry)

    # 2) ROUTE-DIFF-01：每个差分对一条（同层 / 并行紧耦合 / 等长）
    cfg_diff = pr["ROUTE-DIFF-01"]
    pairs: dict[str, list[tuple[dict, dict]]] = {}
    for r in rules["rules"]:
        d = r.get("differential")
        if isinstance(d, dict) and d.get("pair"):
            pairs.setdefault(str(d["pair"]), []).append((r, d))
    for pair in sorted(pairs):
        items = sorted(pairs[pair], key=lambda t: t[0]["net"])
        d0 = items[0][1]
        p_net = next((r["net"] for r, d in items if d.get("role") == "p"), None)
        n_net = next((r["net"] for r, d in items if d.get("role") == "n"), None)
        if p_net is None:
            p_net = items[0][0]["net"]
        if n_net is None:
            n_net = next((r["net"] for r, _ in items if r["net"] != p_net), None)
        nets = [n for n in (p_net, n_net) if n]
        keepouts.append({
            "rule_id": "ROUTE-DIFF-01",
            "kind": cfg_diff["kind"],
            "action": cfg_diff["action"],
            "layer": int(d0.get("layer") or 1),
            "nets": nets,
            "reason": f"{pair} 差分对：{cfg_diff['reason']}",
            "measured": {
                "pair": pair,
                "width_mil": float(d0["width_mil"]),
                "gap_mil": float(d0["gap_mil"]),
                "target_ohm": float(d0["target_ohm"]),
                "achieved_ohm": float(d0["achieved_ohm"]),
                "length_tolerance_mil": float(cfg_diff["length_tolerance_mil"]),
                "max_vias_per_pair": int(cfg_diff["max_vias_per_pair"]),
                "min_gap_mil": float(cfg_diff["min_gap_mil"]),
            },
            "source": cfg_diff["source"],
        })

    # 3) PLACE-DECAP-01：电源-地去耦电容到最近 IC 同电源脚的距离
    cfg_dec = pr["PLACE-DECAP-01"]
    cap_prefixes = {str(p).upper() for p in cfg_dec["cap_prefix"]}
    ic_prefixes = {str(p).upper() for p in cfg_dec["ic_prefix"]}
    max_d = float(cfg_dec["max_distance_mil"])
    rec_d = float(cfg_dec["recommended_max_mil"])

    ic_power: dict[tuple[str, str], tuple[float, float, str, bool]] = {}
    for comp in sorted(comps.values(), key=lambda c: str(c["designator"])):
        if _designator_prefix(comp["designator"]) not in ic_prefixes:
            continue
        for pad in sorted(comp.get("pads") or [], key=lambda p: str(p.get("padNumber", ""))):
            net = pad.get("net")
            if net not in rules_by_net or rules_by_net[net]["class"] != "power":
                continue
            if (comp["designator"], net) in ic_power:
                continue
            if isinstance(pad.get("x"), (int, float)) and isinstance(pad.get("y"), (int, float)):
                pt = (round(float(pad["x"]), 2), round(float(pad["y"]), 2), str(pad.get("padNumber", "")), False)
            else:
                pt = (round(float(comp["x"]), 2), round(float(comp["y"]), 2), str(pad.get("padNumber", "")), True)
            ic_power[(comp["designator"], net)] = pt

    for comp in sorted(comps.values(), key=lambda c: str(c["designator"])):
        des = str(comp["designator"])
        if _designator_prefix(des) not in cap_prefixes:
            continue
        pads = comp.get("pads") or []
        nets = {p.get("net") for p in pads if p.get("net") in rules_by_net}
        grounds = sorted(n for n in nets if rules_by_net[n]["class"] == "ground")
        powers = sorted(n for n in nets if rules_by_net[n]["class"] == "power")
        if not grounds or not powers:
            continue
        gnet = grounds[0]
        bb, src = comp_bbox[des]
        rect = [round(bb[0], 2), round(bb[1], 2), round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)]
        for pnet in powers:
            p_pt = None
            for pad in sorted(pads, key=lambda p: str(p.get("padNumber", ""))):
                if pad.get("net") != pnet:
                    continue
                if isinstance(pad.get("x"), (int, float)) and isinstance(pad.get("y"), (int, float)):
                    p_pt = (round(float(pad["x"]), 2), round(float(pad["y"]), 2), str(pad.get("padNumber", "")), False)
                else:
                    p_pt = (round(float(comp["x"]), 2), round(float(comp["y"]), 2), str(pad.get("padNumber", "")), True)
                break
            if p_pt is None:
                continue
            best = None
            for (ic_des, ic_net), ic_pt in ic_power.items():
                if ic_net != pnet:
                    continue
                dist = math.hypot(ic_pt[0] - p_pt[0], ic_pt[1] - p_pt[1])
                cand = (round(dist, 3), ic_des, ic_pt[2], ic_pt)
                if best is None or cand[:3] < best[:3]:
                    best = cand
            base = {
                "rule_id": "PLACE-DECAP-01",
                "kind": cfg_dec["kind"],
                "action": cfg_dec["action"],
                "rect": rect,
                "layer": 0,
                "refs": [des],
                "source": cfg_dec["source"],
            }
            if best is None:
                base["reason"] = f"{des} 接 {pnet}/{gnet}，但板上未找到 {pnet} 的 IC 电源脚（距离未评估）"
                base["measured"] = {
                    "power_net": pnet, "ground_net": gnet, "ic_ref": None, "ic_pin": None, "ic_net": pnet,
                    "distance_mil": None, "limit_mil": max_d, "recommended_max_mil": rec_d,
                    "ok": None, "bbox_source": src, "approx": bool(p_pt[3]),
                }
            else:
                dist = round(best[0], 1)
                ic_ref, ic_pin, ic_pt = best[1], best[2], best[3]
                ok = dist <= max_d + 1e-9
                base["refs"] = [des, ic_ref]
                base["reason"] = (f"去耦电容 {des}（{pnet}/{gnet}）距 IC {ic_ref}.{ic_pin}（{pnet} 脚）{dist}mil，"
                                  f"{'满足' if ok else '超过'} ≤{max_d:g}mil（推荐 ≤{rec_d:g}mil）")
                base["measured"] = {
                    "power_net": pnet, "ground_net": gnet, "ic_ref": ic_ref, "ic_pin": ic_pin, "ic_net": pnet,
                    "distance_mil": dist, "limit_mil": max_d, "recommended_max_mil": rec_d,
                    "ok": ok, "bbox_source": src, "approx": bool(p_pt[3] or ic_pt[3]),
                }
            keepouts.append(base)

    keepouts.sort(key=lambda k: (
        k["rule_id"],
        ",".join(k.get("refs") or []),
        ",".join(k.get("nets") or []),
        json.dumps(k.get("rect"), ensure_ascii=False),
    ))
    return keepouts


# ---------------------------------------------------------------- 步骤避让引用
def _seg_rect_hit(p: tuple[float, float], q: tuple[float, float], rect: list[float], margin: float) -> bool:
    x0, y0, x1, y1 = rect[0] - margin, rect[1] - margin, rect[0] + rect[2] + margin, rect[1] + rect[3] + margin
    if max(p[0], q[0]) < x0 or min(p[0], q[0]) > x1 or max(p[1], q[1]) < y0 or min(p[1], q[1]) > y1:
        return False
    dx, dy = q[0] - p[0], q[1] - p[1]
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, p[0] - x0), (dx, x1 - p[0]), (-dy, p[1] - y0), (dy, y1 - p[1])):
        if abs(pp) < 1e-12:
            if qq < 0:
                return False
        else:
            t = qq / pp
            if pp < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return False
    return True


def _step_keepout_refs(polyline: list[tuple[float, float]], width: float, net: str, cls: str, keepouts: list[dict]) -> list[str]:
    refs: set[str] = set()
    margin = width / 2.0
    for ko in keepouts:
        rid = ko["rule_id"]
        if ko.get("kind") in ("rect", "component") and ko.get("rect"):
            if net in (ko.get("allow_nets") or []):
                continue
            for i in range(len(polyline) - 1):
                if _seg_rect_hit(polyline[i], polyline[i + 1], ko["rect"], margin):
                    refs.add(rid)
                    break
        elif ko.get("kind") == "net_pair" and net in (ko.get("nets") or []):
            refs.add(rid)
    if cls == "power" and any(
        k["rule_id"] == "PLACE-DECAP-01" and (k.get("measured") or {}).get("power_net") == net for k in keepouts
    ):
        refs.add("PLACE-DECAP-01")
    return sorted(refs)


# ---------------------------------------------------------------- 通道容量粗判
def _lane_pitch(rule: dict, safety: float) -> float:
    return round(float(rule["width_mil"]) + max(float(rule["spacing_mil"]), safety), 3)


def _pick_run(runs: list[dict], mid: float) -> dict | None:
    if not runs:
        return None
    for r in runs:
        if r["lo"] - 1e-9 <= mid <= r["hi"] + 1e-9:
            return r
    return min(runs, key=lambda r: (abs(r["center"] - mid), r["center"]))


def _build_channels(
    rules: dict, board: dict, pins: dict, comps: dict, comp_bbox: dict,
    routed_nets: list[str], plan_rules: dict,
) -> dict:
    cfg = plan_rules["rules"]["CHANNEL-EST-01"]
    cell = float(cfg["grid_mil"])
    safety = float(cfg["safety_spacing_mil"])
    tight_ratio = float(cfg["tight_ratio"])
    crowded_ratio = float(cfg["crowded_ratio"])
    rules_by_net = {r["net"]: r for r in rules["rules"]}
    x0, y0, x1, y1 = _board_extent(board, comp_bbox, cfg)
    nx = max(1, int(math.ceil((x1 - x0) / cell)))
    ny = max(1, int(math.ceil((y1 - y0) / cell)))
    layers = int(rules["process"]["layers"])

    def _cell_span(lo: float, hi: float, origin: float, n: int) -> tuple[int, int]:
        a = int(math.floor((lo - origin) / cell + 1e-9))
        b = int(math.floor((hi - origin) / cell - 1e-9))
        a = min(max(a, 0), n - 1)
        b = min(max(b, 0), n - 1)
        if b < a:
            b = a
        return a, b

    owner: dict[tuple[int, int], str] = {}
    for des in sorted(comps):
        bb, _src = comp_bbox[des]
        i0, i1 = _cell_span(bb[0], bb[2], x0, nx)
        j0, j1 = _cell_span(bb[1], bb[3], y0, ny)
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                owner.setdefault((i, j), des)

    def free_runs(axis: str, idx: int) -> list[dict]:
        runs: list[dict] = []
        n = ny if axis == "v" else nx
        k = 0
        while k < n:
            cell_key = (idx, k) if axis == "v" else (k, idx)
            if cell_key in owner:
                k += 1
                continue
            k2 = k
            while k2 + 1 < n:
                nxt = (idx, k2 + 1) if axis == "v" else (k2 + 1, idx)
                if nxt in owner:
                    break
                k2 += 1
            if axis == "v":
                lo, hi = y0 + k * cell, y0 + (k2 + 1) * cell
                b_lo = owner.get((idx, k - 1)) if k - 1 >= 0 else "BOARD_EDGE"
                b_hi = owner.get((idx, k2 + 1)) if k2 + 1 < n else "BOARD_EDGE"
            else:
                lo, hi = x0 + k * cell, x0 + (k2 + 1) * cell
                b_lo = owner.get((k - 1, idx)) if k - 1 >= 0 else "BOARD_EDGE"
                b_hi = owner.get((k2 + 1, idx)) if k2 + 1 < n else "BOARD_EDGE"
            bounds: list[str] = []
            for b in (b_lo, b_hi):
                if b and b not in bounds:
                    bounds.append(b)
            runs.append({
                "lo": round(lo, 2), "hi": round(hi, 2), "width": round(hi - lo, 2),
                "bounded_by": bounds, "center": (lo + hi) / 2.0,
            })
            k = k2 + 1
        return runs

    def suggestions(net: str, rule: dict, axis: str, run: dict, runs: list[dict],
                    crossing: list[str], demand_mil: float, free_w: float, lane: float) -> list[dict]:
        out: list[dict] = []
        need = round(max(0.0, demand_mil - free_w), 1)
        # 1) 换层
        if layers >= 4:
            # 只让单端普通信号借层；差分/时钟/高速/模拟/电源/地都不动
            protected = ("diff", "highspeed", "clock", "analog", "power", "ground")
            cands = [m for m in crossing if m != net and rules_by_net[m]["class"] not in protected]
            k = max(1, int(math.ceil(need / lane))) if need > 0 else 1
            chosen = cands[:k]
            if chosen:
                detail = (f"把 {len(chosen)} 个单端信号（{', '.join(chosen)}）改走 Bottom(2) 借层短跳，"
                          f"释放 ≥{round(len(chosen) * lane, 1)}mil 通道宽度")
            else:
                others = [m for m in crossing if m != net]
                detail = (f"截面内其余网络（{', '.join(others) if others else '无'}）是差分/时钟/模拟/电源/地，没有可让的单端信号；"
                          f"只能把 {net} 改走 Bottom(2) 短跳，或调整布局/加宽净宽 ≥{need}mil")
            out.append({"action": "换层", "detail": detail})
        else:
            out.append({"action": "换层", "detail": "2 层板无内层/背层可换，只能绕行或加宽通道/调布局"})
        # 2) 绕行
        center = run["center"]
        alt = None
        for r2 in runs:
            if r2 is run or r2["width"] < demand_mil:
                continue
            d = abs(r2["center"] - center)
            if alt is None or (d, r2["center"]) < (alt[0], alt[1]["center"]):
                alt = (d, r2)
        if alt:
            d, r2 = alt
            dir_txt = "y" if axis == "v" else "x"
            out.append({"action": "绕行", "detail": (
                f"沿 {dir_txt} 方向改走相邻空档 [{r2['lo']:.0f}, {r2['hi']:.0f}]（净宽 {r2['width']:.0f}mil，"
                f"可容纳需求 {demand_mil}mil），往返预计增加线长 ≈ {round(2 * d, 1)}mil")})
        else:
            out.append({"action": "绕行", "detail": "该扫描线上没有第二个可容纳的空档，同层绕行不可行，需换层或调整布局"})
        # 3) 加宽间距 / 通道
        out.append({"action": "加宽间距", "detail": (
            f"当前需求 {demand_mil}mil > 可用 {free_w}mil（差 {need}mil）；可把通道净宽增加 ≥{need}mil，"
            f"或把安全间距由 {safety:g}mil 降到规则下限 / 线宽缩到规则值后重排")})
        return out

    items: list[dict] = []
    for net in routed_nets:
        r = rules_by_net[net]
        pts = pins.get(net) or []
        if not pts:
            continue
        xs = [p["x"] for p in pts]
        ys = [p["y"] for p in pts]
        bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
        mid_x, mid_y = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
        cands = []
        for axis, at, mid_other in (("v", mid_x, mid_y), ("h", mid_y, mid_x)):
            if axis == "v":
                idx = min(max(int(math.floor((at - x0) / cell)), 0), nx - 1)
                runs = free_runs("v", idx)
                at_eff = round(x0 + (idx + 0.5) * cell, 2)
            else:
                idx = min(max(int(math.floor((at - y0) / cell)), 0), ny - 1)
                runs = free_runs("h", idx)
                at_eff = round(y0 + (idx + 0.5) * cell, 2)
            run = _pick_run(runs, mid_other)
            if run is None:
                continue
            cands.append((run["width"], 0 if axis == "v" else 1, axis, at_eff, run, runs))
        if not cands:
            continue
        cands.sort(key=lambda t: (t[0], t[1]))
        _, _, axis, at_eff, run, runs = cands[0]
        lane = _lane_pitch(r, safety)
        lo, hi = run["lo"], run["hi"]
        crossing: list[str] = []
        demand_mil = 0.0
        for m in routed_nets:
            mpts = pins.get(m) or []
            if not mpts:
                continue
            mxs = [p["x"] for p in mpts]
            mys = [p["y"] for p in mpts]
            if axis == "v":
                if not (min(mxs) - 1e-9 <= at_eff <= max(mxs) + 1e-9):
                    continue
                if max(mys) < lo - 1e-9 or min(mys) > hi + 1e-9:
                    continue
            else:
                if not (min(mys) - 1e-9 <= at_eff <= max(mys) + 1e-9):
                    continue
                if max(mxs) < lo - 1e-9 or min(mxs) > hi + 1e-9:
                    continue
            crossing.append(m)
            demand_mil += _lane_pitch(rules_by_net[m], safety)
        crossing.sort()
        demand_mil = round(demand_mil, 1)
        free_w = round(run["width"], 1)
        cap_lanes = int(math.floor(free_w / lane + 1e-9)) if lane > 0 else 0
        util = round(demand_mil / free_w, 2) if free_w > 0 else 99.0
        crowded = free_w <= 0 or util > crowded_ratio or cap_lanes == 0
        tight = (not crowded) and util > tight_ratio
        status = "crowded" if crowded else ("tight" if tight else "ok")
        items.append({
            "net": net,
            "class": r["class"],
            "bbox": [round(bx0, 2), round(by0, 2), round(bx1, 2), round(by1, 2)],
            "scan": {"axis": axis, "at_mil": at_eff, "span_mil": [lo, hi], "bounded_by": run["bounded_by"]},
            "free_width_mil": free_w,
            "lane_pitch_mil": round(lane, 1),
            "capacity_lanes": cap_lanes,
            "demand_nets": len(crossing),
            "demand_mil": demand_mil,
            "utilization": util,
            "status": status,
            "crossing_nets": crossing,
            "suggestions": suggestions(net, r, axis, run, runs, crossing, demand_mil, free_w, lane) if crowded else [],
        })

    summary = {
        "method": "网格占用 + 横截面容量粗判：取网络引脚 bbox 中线竖/横两个截面，选净空较小者；需求=穿过截面的各网络 pitch 之和，利用率=需求/净空",
        "grid_mil": cell,
        "safety_spacing_mil": safety,
        "board_extent_mil": [x0, y0, x1, y1],
        "grid_cells": [nx, ny],
        "checked": len(items),
        "ok": sum(1 for i in items if i["status"] == "ok"),
        "tight": sum(1 for i in items if i["status"] == "tight"),
        "crowded": sum(1 for i in items if i["status"] == "crowded"),
        "rule_ids": ["CHANNEL-EST-01"],
        "source": cfg["source"],
    }
    return {"summary": summary, "items": items}


# ---------------------------------------------------------------- 过孔预算 / 扇出
def _fanout_points(net: str, pins: list[dict], comp_bbox: dict, stub: float,
                   plane_layer: int, plane_name: str, extent: tuple[float, float, float, float]) -> list[dict]:
    out: list[dict] = []
    ex0, ey0, ex1, ey1 = extent
    for p in pins:
        if p.get("through"):
            continue
        bb, _src = comp_bbox.get(p["ref"], ((p["x"] - 1, p["y"] - 1, p["x"] + 1, p["y"] + 1), "nominal"))
        cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
        dx, dy = p["x"] - cx, p["y"] - cy
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            ux, uy = 1.0, 0.0
        elif abs(dx) >= abs(dy):
            ux, uy = (1.0 if dx >= 0 else -1.0), 0.0
        else:
            ux, uy = 0.0, (1.0 if dy >= 0 else -1.0)
        vx, vy = round(p["x"] + ux * stub, 2), round(p["y"] + uy * stub, 2)
        if not (ex0 + stub <= vx <= ex1 - stub and ey0 + stub <= vy <= ey1 - stub):
            vx, vy = round(p["x"] - ux * stub, 2), round(p["y"] - uy * stub, 2)
        out.append({
            "ref": p["ref"], "pin": p["pin"], "pad": [p["x"], p["y"]],
            "via": [vx, vy], "layer_to": plane_layer, "plane_name": plane_name,
        })
    out.sort(key=lambda f: (f["ref"], f["pin"], f["pad"][0], f["pad"][1]))
    return out


def _build_via_budget(rules: dict, pins: dict, plane_names: dict, plan_rules: dict) -> dict:
    cfg = plan_rules["rules"]["VIA-BUDGET-01"]
    per_net: dict[str, dict] = {}
    for r in sorted(rules["rules"], key=lambda r: r["net"]):
        net, cls, via = r["net"], r["class"], r["via"]
        pts = pins.get(net) or []
        smd = sum(1 for p in pts if not p.get("through"))
        if cls == "ground":
            budget = smd * int(cfg["per_pad_classes"].get("ground", 1))
            reason = f"{smd} 个 SMD 焊盘各 1 个扇出过孔到地平面（通孔焊盘免打孔）"
        elif cls == "power":
            budget = smd * int(cfg["per_pad_classes"].get("power", 1))
            plane_txt = f" + 接 {plane_names[net]}（层 {plane_names[net + '|layer']}）" if net in plane_names else ""
            reason = f"{smd} 个 SMD 焊盘/分支就近打孔（{float(via['drill_mil']):g}/{float(via['diameter_mil']):g}mil）{plane_txt}"
        elif cls == "diff":
            budget = int(cfg["diff_per_net"])
            reason = "差分对 0~2 个换层孔预算（每网 1 个）；同层直连用 0 孔，换层孔旁补 GND 回流缝合孔"
        else:
            budget = int(cfg["signal_per_net"]) if (cls in cfg["signal_classes"] and len(pts) >= 2) else 0
            reason = "换层预留 1 个（同层直连用 0）" if budget else "单焊盘/无需打孔"
        per_net[net] = {
            "class": cls, "budget": int(budget), "pads": len(pts),
            "via": {"drill_mil": float(via["drill_mil"]), "diameter_mil": float(via["diameter_mil"])},
            "reason": reason,
        }
    total = sum(v["budget"] for v in per_net.values())
    return {
        "total": int(total),
        "by_net": per_net,
        "rule_ids": ["VIA-BUDGET-01"],
        "note": "过孔预算=规划上限（非落板计数）；落板以 DRC/连通为准",
    }


# ---------------------------------------------------------------- tips
def _build_tips(rules: dict, phases: list[dict], keepouts: list[dict], channels: dict,
                pins: dict, plan_rules: dict, extra: dict) -> list[dict]:
    pr = plan_rules["rules"]
    rules_by_net = {r["net"]: r for r in rules["rules"]}
    tips: list[dict] = []

    def tip(rid: str, severity: str, text: str, related: list[str] | None = None) -> None:
        t = {"rule_id": rid, "severity": severity, "text": text}
        if related:
            t["related_nets"] = sorted(set(related))
        tips.append(t)

    # 差分提示
    for ko in keepouts:
        if ko["rule_id"] != "ROUTE-DIFF-01":
            continue
        m = ko["measured"]
        nets = ko.get("nets") or []
        tip("ROUTE-DIFF-01", "INFO",
            f"{m['pair']}：{nets[0] if nets else ''}/{nets[1] if len(nets) > 1 else ''} 同层(层 {ko['layer']}) 并行紧耦合，"
            f"线宽 {m['width_mil']:g}mil / 间距 {m['gap_mil']:g}mil（{m['achieved_ohm']:g}Ω，目标 {m['target_ohm']:g}Ω）；"
            f"等长差 ≤{m['length_tolerance_mil']:g}mil；每对换层孔 ≤{m['max_vias_per_pair']}、折点对齐、禁直角",
            nets)

    # 阶段提示
    clock_nets = [n for n in rules_by_net if rules_by_net[n]["class"] == "clock"]
    if clock_nets:
        r0 = rules_by_net[clock_nets[0]]
        w0, s0 = float(r0["width_mil"]), float(r0["spacing_mil"])
        three_w = "（3W）" if abs(s0 - 2.0 * w0) <= max(0.5, 0.05 * w0) else ""
        tip("PHASE-ORDER-01", "INFO",
            f"时钟网络（{', '.join(sorted(clock_nets))}）：走最短最直，线宽 {w0:g}mil / 间距 {s0:g}mil{three_w}；"
            f"紧贴晶振、下方禁走异网；不要为了等长绕远",
            clock_nets)
    for r in sorted(rules["rules"], key=lambda r: r["net"]):
        if r["class"] != "power":
            continue
        cur = f"，电流 {float(r['current_a']):g}A" if isinstance(r.get("current_a"), (int, float)) else ""
        pn = (extra.get("plane_names") or {}).get(r["net"])
        tail = (f"主干由内层平面 {pn} 配送，外层只留 ≥{float(pr['FANOUT-01']['stub_mil']):g}mil 短桩+过孔扇出，不拉跨板长线" if pn
                else "就近打过孔接平面/内层，不绕长线")
        tip("PHASE-ORDER-01", "INFO",
            f"{r['net']}：{float(r['width_mil']):g}mil 主干先行{cur}；{tail}", [r["net"]])
    if any(r["class"] == "ground" for r in rules["rules"]):
        tip("PHASE-ORDER-01", "INFO",
            "GND：内层整板地平面 + 底层地铺铜，缝合孔按 4mm 网格沿板边一圈并就近补回流孔；内层参考平面不分割，差分/时钟不跨分割",
            ["GND"])

    # 禁布区提示
    for ko in keepouts:
        if ko["rule_id"] == "KEEPOUT-XTAL-01":
            tip("KEEPOUT-XTAL-01", "WARN",
                f"{'/'.join(ko['refs'])} 下方禁走异网（rect={ko['rect']} mil，禁布区动作 {ko['action']}）；除 {'/'.join(ko.get('allow_nets') or [])} 外的网络全部让开，时钟线最短最直",
                ko.get("allow_nets"))
        elif ko["rule_id"] == "KEEPOUT-IND-01":
            tip("KEEPOUT-IND-01", "WARN",
                f"{'/'.join(ko['refs'])} 为功率/电感器件：下方去铜（rect={ko['rect']} mil，{ko['action']}），顶层/底层铜皮挖空")

    # 去耦提示
    decaps = [k for k in keepouts if k["rule_id"] == "PLACE-DECAP-01"]
    if decaps:
        max_d = float(pr["PLACE-DECAP-01"]["max_distance_mil"])
        rec_d = float(pr["PLACE-DECAP-01"]["recommended_max_mil"])
        evaluated = [k for k in decaps if k["measured"]["ok"] is not None]
        ok_n = sum(1 for k in evaluated if k["measured"]["ok"])
        fail_n = len(evaluated) - ok_n
        pnets = sorted({k["measured"]["power_net"] for k in decaps})
        note = str(pr["PLACE-DECAP-01"].get("note") or "").strip()
        tip("PLACE-DECAP-01", "INFO",
            f"去耦检查：{len(decaps)} 个电源-地去耦电容（{', '.join(pnets)}），{ok_n} 个距 IC 电源脚 ≤{max_d:g}mil，{fail_n} 个超限"
            f"（推荐 ≤{rec_d:g}mil）；超限项见 WARN 提示" + (f"；注：{note}" if note else ""),
            pnets)
        for k in evaluated:
            m = k["measured"]
            if m["ok"]:
                continue
            tip("PLACE-DECAP-01", "WARN",
                f"{k['refs'][0]}（{m['power_net']}）距 {m['ic_ref']}.{m['ic_pin']} 脚 {m['distance_mil']:g}mil > {max_d:g}mil"
                f"（推荐 ≤{rec_d:g}mil）：布局阶段把去耦电容挪近 IC 电源脚",
                [m["power_net"], m["ground_net"]])
        for k in decaps:
            m = k["measured"]
            if m["ok"] is None:
                tip("PLACE-DECAP-01", "INFO",
                    f"{k['refs'][0]}（{m['power_net']}）在板上找不到 {m['power_net']} 的 IC 电源脚，距离未评估", [m["power_net"]])

    # 通道拥挤/偏紧提示
    for ch in channels["items"]:
        if ch["status"] == "ok":
            continue
        span = ch["scan"]["span_mil"]
        axis = "竖直" if ch["scan"]["axis"] == "v" else "水平"
        if ch["status"] == "crowded":
            acts = "/".join(s["action"] for s in ch["suggestions"])
            tip("CHANNEL-EST-01", "WARN",
                f"通道拥挤：{ch['net']} 的{axis}截面 {ch['scan']['at_mil']:g}mil（空档 {span[0]:g}–{span[1]:g}mil，"
                f"两侧 {','.join(ch['scan']['bounded_by'])}）需求 {ch['demand_mil']:g}mil > 可用 {ch['free_width_mil']:g}mil"
                f"（利用率 {ch['utilization']:g}，{ch['demand_nets']} 个网络）；降级建议：{acts}（明细见 channels.items[{ch['net']}].suggestions）",
                ch["crossing_nets"])
        else:
            tip("CHANNEL-EST-01", "INFO",
                f"通道偏紧：{ch['net']} 的{axis}截面 {ch['scan']['at_mil']:g}mil 利用率 {ch['utilization']:g}（>0.75），"
                f"需求 {ch['demand_mil']:g}mil / 可用 {ch['free_width_mil']:g}mil，布该网络前预留余量",
                ch["crossing_nets"])

    # 快照近似度提示
    approx_pins = int(extra.get("approx_pins") or 0)
    total_pins = int(extra.get("total_pins") or 0)
    nominal_bbox = int(extra.get("nominal_bbox") or 0)
    total_comps = int(extra.get("total_comps") or 0)
    if approx_pins or nominal_bbox:
        tip("DATA-APPROX-01", "WARN" if approx_pins else "INFO",
            f"板快照近似：{approx_pins}/{total_pins} 个焊盘缺坐标（按器件中心近似），"
            f"{nominal_bbox}/{total_comps} 个器件缺 bbox（按中心 ±{float(pr['CHANNEL-EST-01']['nominal_comp_half_mil']):g}mil 名义占位）；"
            f"{pr['DATA-APPROX-01']['reason']}")

    # 未落板/单引脚网络
    for net in extra.get("unplaced_nets", []):
        tip("PHASE-ORDER-01", "WARN", f"规则含网络 {net}，但板快照里没有任何焊盘：未生成布线步骤（检查网表/快照是否一致）", [net])
    for net in extra.get("single_pin_nets", []):
        tip("PHASE-ORDER-01", "INFO", f"网络 {net} 只有 1 个焊盘点（或同器件中心重合）：无需拉线，未生成 route 步骤", [net])

    # 收尾门禁
    tip("CHECK-GATE-01", "INFO", "收尾门禁：" + "；".join(pr["CHECK-GATE-01"]["gates"]))
    return tips


# ---------------------------------------------------------------- 主入口
def build_plan(rules: dict, board_doc: dict, phase_order: str | None = None, plan_rules: dict | None = None) -> dict:
    """rules.json + board.json → plan 对象（plan/0.2）。不写文件、不调用 EDA。"""
    pr = plan_rules or load_plan_rules()
    _validate_rules(rules)
    board = _unwrap_board(board_doc)
    pr_rules = pr["rules"]
    rules_sorted = sorted(rules["rules"], key=lambda r: r["net"])
    rules_by_net = {r["net"]: r for r in rules_sorted}
    comps = {str(c["designator"]): c for c in (board.get("components") or []) if c.get("designator")}
    if not comps:
        raise PlanError("板快照没有 components，无法规划")
    comps = {k: comps[k] for k in sorted(comps)}
    ph_cfg = pr_rules["PHASE-ORDER-01"]
    order_keys = parse_phase_order(phase_order, pr)
    chan_cfg = pr_rules["CHANNEL-EST-01"]
    comp_bbox = {des: _comp_bbox(c, chan_cfg) for des, c in comps.items()}
    extent = _board_extent(board, comp_bbox, chan_cfg)
    pins = _collect_pins(board, rules_by_net)
    layer_plan = _build_layer_plan(rules, pr)
    pours = layer_plan["pours"]
    plane_layer = {n: v["plane"] for n, v in layer_plan["net_layers"].items() if v.get("plane") is not None}
    plane_name = {n: v["plane_name"] for n, v in layer_plan["net_layers"].items() if v.get("plane_name")}
    plane_names: dict[str, str] = {}
    for n in plane_layer:
        plane_names[n] = plane_name.get(n) or f"层{plane_layer[n]}"
        plane_names[n + "|layer"] = str(plane_layer[n])
    # 平面网络（地 + 主电源）逐 SMD 焊盘打扇出孔；地不拉线但对平面也要扇出过孔
    fanout_nets = set(plane_layer)
    keepouts = _build_keepouts(board, rules, pins, comps, comp_bbox, pr)

    # ---- phases
    class_to_key: dict[str, str] = {}
    for key, classes in ph_cfg["classes"].items():
        for c in classes:
            class_to_key[c] = key
    for r in rules_sorted:
        if r["class"] not in class_to_key:
            raise PlanError(f"网络 {r['net']} 的 class={r['class']} 未在 PHASE-ORDER-01 里分配阶段")
    phases: list[dict] = []
    for idx, key in enumerate(order_keys):
        classes = list(ph_cfg["classes"][key])
        nets = [r["net"] for r in rules_sorted if class_to_key.get(r["class"]) == key]
        if key == "power":
            nets.sort(key=lambda n: (-float(rules_by_net[n]["width_mil"]), n))
        elif key == "diff":
            def _dk(n: str):
                d = rules_by_net[n].get("differential") or {}
                role = d.get("role")
                return (str(d.get("pair") or ""), 0 if role == "p" else (1 if role == "n" else 2), n)
            nets.sort(key=_dk)
        else:
            nets.sort()
        phases.append({
            "id": f"P{idx}",
            "key": key,
            "label": f"P{idx} {ph_cfg['labels'][key]}",
            "order": idx,
            "classes": classes,
            "count": len(nets),
            "nets": nets,
            "reason": ph_cfg["reasons"][key],
        })

    # ---- steps
    steps: list[dict] = []
    seq_box = [0]

    def add_step(d: dict) -> int:
        seq_box[0] += 1
        st = {"seq": seq_box[0]}
        st.update(d)
        steps.append(st)
        return st["seq"]

    stub = float(pr_rules["FANOUT-01"]["stub_mil"])
    prev_seq: int | None = None
    pair_p_seq: dict[str, int] = {}
    unplaced: list[str] = []
    single_pin: list[str] = []
    pour_phase = phases[-1]["id"] if phases else ""
    last_phase = ""

    for phase in phases:
        pid = phase["id"]
        last_phase = pid
        for net in phase["nets"]:
            rule = rules_by_net[net]
            cls = rule["class"]
            w = float(rule["width_mil"])
            route_layer = layer_plan["net_layers"][net].get("route")
            pts = pins.get(net) or []
            if not pts:
                unplaced.append(net)
                continue
            path = _order_path(pts) if route_layer is not None else []
            if route_layer is not None:
                if len(path) >= 2:
                    poly = [[round(p["x"], 2), round(p["y"], 2)] for p in path]
                    length = round(sum(
                        math.hypot(poly[i + 1][0] - poly[i][0], poly[i + 1][1] - poly[i][1])
                        for i in range(len(poly) - 1)
                    ), 2)
                    deps = sorted({x for x in ([prev_seq] if prev_seq else []) if x is not None})
                    d = rule.get("differential") if isinstance(rule.get("differential"), dict) else None
                    if cls == "diff" and d and d.get("role") == "n":
                        pseq = pair_p_seq.get(str(d.get("pair") or ""))
                        if pseq is not None:
                            deps = sorted(set(deps) | {pseq})
                    refs = _step_keepout_refs([(q[0], q[1]) for q in poly], w, net, cls, keepouts)
                    if cls == "diff" and d:
                        prefix = (f"差分对 {d.get('pair')}（{d.get('role')} 侧，配对 {d.get('peer')}）：同层 {int(route_layer)} "
                                  f"并行紧耦合 W {float(d['width_mil']):g} / S {float(d['gap_mil']):g}mil"
                                  f"（{float(d['achieved_ohm']):g}Ω → 目标 {float(d['target_ohm']):g}Ω），"
                                  f"等长 ≤{float(pr_rules['ROUTE-DIFF-01']['length_tolerance_mil']):g}mil，"
                                  f"每对换层孔 ≤{int(pr_rules['ROUTE-DIFF-01']['max_vias_per_pair'])}；")
                    else:
                        prefix = ""
                    reason = (f"{prefix}{cls} 网络：宽 {w:g}mil / 间距 {float(rule['spacing_mil']):g}mil，层 {int(route_layer)}"
                              f"（{'/'.join(rule['rule_ids'])}）；按最近邻串联 {len(poly)} 个焊盘点，建议路径点见 waypoints（规划级，落板可微调）")
                    seq = add_step({
                        "net": net, "kind": "route", "class": cls, "layer": int(route_layer),
                        "from": poly[0], "to": poly[-1], "waypoints": poly,
                        "width_mil": w, "via_count": 0, "depends_on": deps,
                        "rule_ids": list(rule["rule_ids"]), "reason": reason,
                        "keepout_refs": refs, "pin_count": len(poly),
                        "estimated_length_mil": length, "phase": pid,
                    })
                    prev_seq = seq
                    if cls == "diff" and d and d.get("role") == "p":
                        pair_p_seq[str(d.get("pair") or "")] = seq
                elif len(path) == 1:
                    single_pin.append(net)
            # 平面网络（地 + 主电源）逐 SMD 焊盘打扇出孔
            if net in fanout_nets:
                fps = _fanout_points(net, pts, comp_bbox, stub, plane_layer[net], plane_names[net], extent)
                via_rule_ids = list(rule["rule_ids"])
                if "FANOUT-01" not in via_rule_ids:
                    via_rule_ids.append("FANOUT-01")
                for fp in fps:
                    deps = [prev_seq] if prev_seq is not None else []
                    pl = [(fp["pad"][0], fp["pad"][1]), (fp["via"][0], fp["via"][1])]
                    refs = _step_keepout_refs(pl, w, net, cls, keepouts)
                    seq = add_step({
                        "net": net, "kind": "via", "class": cls, "layer": int(plane_layer[net]),
                        "from": fp["pad"], "to": fp["via"], "width_mil": w, "via_count": 1,
                        "depends_on": deps, "rule_ids": via_rule_ids,
                        "reason": (f"{fp['ref']}.{fp['pin']} SMD 焊盘短桩 {stub:g}mil 引出后打 1 个过孔（无盘中孔），"
                                   f"接 {plane_names[net]}（层 {plane_layer[net]}）"),
                        "keepout_refs": refs, "ref": fp["ref"], "pin": fp["pin"],
                        "via": {"drill_mil": float(rule["via"]["drill_mil"]), "diameter_mil": float(rule["via"]["diameter_mil"])},
                        "estimated_length_mil": round(stub, 2), "phase": pid,
                    })
                    prev_seq = seq

    # 铺铜步骤
    for p in pours:
        r = rules_by_net.get(p["net"]) or {}
        deps = [prev_seq] if prev_seq is not None else []
        rids = ["LAYER-PLAN-01"] + [rid for rid in (r.get("rule_ids") or []) if rid == "CLASS-GND-POUR"]
        role_txt = "内层整板平面" if p["role"] == "plane" else "底层铺铜"
        seq = add_step({
            "net": p["net"], "kind": "pour", "class": r.get("class", "ground"), "layer": int(p["layer"]),
            "from": [extent[0], extent[1]], "to": [extent[2], extent[3]],
            "width_mil": float(r.get("width_mil", 10.0)), "via_count": 0, "depends_on": deps,
            "rule_ids": rids,
            "reason": (f"{role_txt} {p['name']}：{p['net']}（层 {p['layer']}）；内层参考平面不分割；"
                       f"铺铜后按缝合孔规范补 GND 缝合孔（4mm 网格 + 换层孔就近回流，docs/pcb-routing-sop.md §4）"),
            "keepout_refs": [], "pour_name": p["name"], "pour_role": p["role"], "phase": pour_phase,
        })
        prev_seq = seq

    # 收尾门禁步骤
    gates = list(pr_rules["CHECK-GATE-01"]["gates"])
    add_step({
        "net": "", "kind": "finish", "layer": 0,
        "depends_on": [prev_seq] if prev_seq is not None else [],
        "rule_ids": ["CHECK-GATE-01"],
        "reason": "收尾门禁：重算飞线 0 → 原生 DRC 0 → 官方等长 ≤10mil → 回读复核 0 违规 → 整板/局部目检",
        "keepout_refs": [], "gates": gates, "phase": last_phase,
    })

    # 通道粗判（仅对会拉线的网络）
    routed_nets = [
        r["net"] for r in rules_sorted
        if layer_plan["net_layers"][r["net"]].get("route") is not None
        and len({(round(p["x"], 2), round(p["y"], 2)) for p in (pins.get(r["net"]) or [])}) >= 2
    ]
    channels = _build_channels(rules, board, pins, comps, comp_bbox, routed_nets, pr)
    via_budget = _build_via_budget(rules, pins, plane_names, pr)
    all_pin_pts = [p for pts in pins.values() for p in pts]
    approx_pins = sum(1 for p in all_pin_pts if p.get("approx"))
    tips = _build_tips(rules, phases, keepouts, channels, pins, pr,
                       {"unplaced_nets": sorted(unplaced), "single_pin_nets": sorted(set(single_pin)),
                        "approx_pins": approx_pins, "total_pins": len(all_pin_pts), "plane_names": plane_name,
                        "nominal_bbox": sum(1 for _bb, src in comp_bbox.values() if src == "nominal"),
                        "total_comps": len(comps)})

    layer_changes = [
        {
            "net": st["net"], "ref": st.get("ref"), "pin": st.get("pin"),
            "from_layer": 1, "to_layer": st["layer"], "at": st["to"],
            "via": st["via"], "step": st["seq"], "reason": "SMD 焊盘短桩扇出后换层到平面（无盘中孔）",
        }
        for st in steps if st["kind"] == "via"
    ]

    counts_by_kind = {k: sum(1 for s in steps if s["kind"] == k) for k in ("route", "via", "pour", "finish")}
    counts_by_ko = {k: sum(1 for x in keepouts if x["rule_id"] == k) for k in sorted({x["rule_id"] for x in keepouts})}
    summary = {
        "nets": len(rules_sorted),
        "phases": len(phases),
        "steps": len(steps),
        "steps_by_kind": counts_by_kind,
        "keepouts": len(keepouts),
        "keepouts_by_rule": counts_by_ko,
        "tips": len(tips),
        "tips_by_severity": {sev: sum(1 for t in tips if t["severity"] == sev) for sev in ("INFO", "WARN", "FAIL")},
        "channels": {"checked": channels["summary"]["checked"], "ok": channels["summary"]["ok"],
                     "tight": channels["summary"]["tight"], "crowded": channels["summary"]["crowded"]},
        "via_budget_total": via_budget["total"],
        "layer_changes": len(layer_changes),
    }

    return {
        "planVersion": PLAN_VERSION,
        "project": str((board.get("project") or {}).get("name") or ""),
        "rulesDigest": digest(rules),
        "boardDigest": digest(board),
        "phaseOrder": order_keys,
        "summary": summary,
        "layer_plan": layer_plan,
        "phases": phases,
        "keepouts": keepouts,
        "tips": tips,
        "channels": channels,
        "via_budget": via_budget,
        "layer_changes": layer_changes,
        "steps": steps,
    }


# ---------------------------------------------------------------- playbook
def build_playbook(plan: dict, rules: dict, board_doc: dict, plan_rules: dict | None = None) -> dict:
    """把 plan.steps 展开成可 dry-run 校验的命令序列（不执行）。"""
    pr = plan_rules or load_plan_rules()
    board = _unwrap_board(board_doc)
    outline = None
    for o in board.get("outlines") or []:
        if o.get("polygon") is not None:
            outline = o.get("polygon")
            break
    ops: list[dict] = []

    def add_op(step_seq: int, phase: str, command: str, args: dict, expect: dict | None = None, note: str | None = None) -> None:
        op = {"seq": len(ops) + 1, "step": step_seq, "phase": phase, "command": command, "args": args}
        if expect is not None:
            op["expect"] = expect
        if note:
            op["note"] = note
        ops.append(op)

    stub = float(pr["rules"]["FANOUT-01"]["stub_mil"])
    for st in plan["steps"]:
        k = st["kind"]
        phase = st.get("phase", "")
        if k == "route":
            wps = st["waypoints"]
            for i in range(len(wps) - 1):
                xa, ya = wps[i]
                xb, yb = wps[i + 1]
                add_op(st["seq"], phase, "pcb_PrimitiveLine.create",
                       {"net": st["net"], "layer": st["layer"], "x1": xa, "y1": ya, "x2": xb, "y2": yb,
                        "width_mil": st["width_mil"], "locked": False},
                       {"primitive": "line", "net": st["net"], "layer": st["layer"],
                        "length_mil": round(math.hypot(xb - xa, yb - ya), 2)})
        elif k == "via":
            v = st["via"]
            add_op(st["seq"], phase, "pcb_PrimitiveVia.create",
                   {"net": st["net"], "x": st["to"][0], "y": st["to"][1],
                    "hole_mil": v["drill_mil"], "diameter_mil": v["diameter_mil"]},
                   {"primitive": "via", "net": st["net"], "layer_from": 1, "layer_to": st["layer"]},
                   note=f"{st.get('ref')}.{st.get('pin')} SMD 焊盘短桩 {stub:g}mil 后打孔（无盘中孔）")
        elif k == "pour":
            args = {"net": st["net"], "layer": st["layer"], "name": st.get("pour_name", ""),
                    "role": st.get("pour_role", "pour"),
                    "boundary": [st["from"][0], st["from"][1], st["to"][0], st["to"][1]]}
            if outline is not None:
                args["outline_polygon"] = outline
            add_op(st["seq"], phase, "pcb_PrimitivePour.create", args,
                   {"primitive": "pour", "net": st["net"], "layer": st["layer"]})
        elif k == "finish":
            add_op(st["seq"], phase, "pcb_Document.save", {},
                   note="保存后按 gates 顺序验证：startCalculatingRatline → getRatlines().total==0 → pcb_Drc.check → getNetLength → 回读 dump")
    return {
        "playbookVersion": PLAYBOOK_VERSION,
        "planVersion": plan["planVersion"],
        "project": plan.get("project", ""),
        "rulesDigest": plan["rulesDigest"],
        "boardDigest": plan["boardDigest"],
        "phaseOrder": plan["phaseOrder"],
        "dryRun": {"executed": False,
                   "note": "本文件是规划级命令序列：xianling plan --dry-run 只校验不落笔；真正落笔由 W4 xianling route 执行"},
        "ops": ops,
        "gates": list(pr["rules"]["CHECK-GATE-01"]["gates"]),
    }


# ---------------------------------------------------------------- 自检（dry-run 门禁）
def validate_plan(plan: dict, rules: dict, board_doc: dict, plan_rules: dict | None = None) -> list[str]:
    pr = plan_rules or load_plan_rules()
    errs: list[str] = []
    board = _unwrap_board(board_doc)
    rules_by_net = {r["net"]: r for r in rules["rules"]}
    known_ids = set(pr["rules"].keys()) | {rid for r in rules["rules"] for rid in r.get("rule_ids", [])}
    layers = int(rules["process"]["layers"])
    valid_layers = {1, 2} | ({15, 16} if layers >= 4 else set())

    if plan.get("planVersion") != PLAN_VERSION:
        errs.append(f"planVersion 应为 {PLAN_VERSION}，收到 {plan.get('planVersion')!r}")
    phases = plan.get("phases") or []
    order = plan.get("phaseOrder") or []
    if len(phases) != len(order):
        errs.append("phases 数量与 phaseOrder 不一致")
    seen: list[str] = []
    for i, ph in enumerate(phases):
        if ph.get("id") != f"P{i}":
            errs.append(f"phases[{i}].id 应为 P{i}，收到 {ph.get('id')!r}")
        if ph.get("order") != i:
            errs.append(f"phases[{i}].order 应为 {i}")
        seen += list(ph.get("nets") or [])
    if len(seen) != len(set(seen)):
        errs.append("phases.nets 有重复网络")
    if sorted(seen) != sorted(rules_by_net):
        errs.append("phases.nets 未恰好覆盖 rules.json 的全部网络")

    steps = plan.get("steps") or []
    if not steps:
        errs.append("steps 为空")
    seqs = [s.get("seq") for s in steps]
    if seqs != list(range(1, len(steps) + 1)):
        errs.append("steps.seq 必须从 1 连续递增")
    seqset = set(seqs)
    phase_ids = {p.get("id") for p in phases}
    kinds: set[str] = set()
    for s in steps:
        sq = s.get("seq")
        k = s.get("kind")
        kinds.add(k)
        net = s.get("net")
        if k in ("route", "via", "pour"):
            if net not in rules_by_net:
                errs.append(f"step {sq} 引用了 rules.json 里没有的网络 {net!r}")
                continue
        if k == "route":
            if s.get("layer") not in valid_layers:
                errs.append(f"step {sq} 层 {s.get('layer')!r} 不在 {sorted(valid_layers)}")
            rule = rules_by_net[net]
            if s.get("class") != rule["class"]:
                errs.append(f"step {sq} class={s.get('class')!r} 与规则 class={rule['class']!r} 不一致")
            if abs(float(s.get("width_mil", 0)) - float(rule["width_mil"])) > 1e-6:
                errs.append(f"step {sq} width_mil={s.get('width_mil')} 与规则 {rule['width_mil']} 不一致")
            wps = s.get("waypoints") or []
            if len(wps) < 2:
                errs.append(f"step {sq} route 步骤 waypoints 少于 2 点")
            elif wps[0] != s.get("from") or wps[-1] != s.get("to"):
                errs.append(f"step {sq} from/to 与 waypoints 首尾不一致")
        elif k == "via":
            if s.get("layer") not in valid_layers:
                errs.append(f"step {sq} via 目标层 {s.get('layer')!r} 非法")
            v = s.get("via") or {}
            rule = rules_by_net[net]
            if (abs(float(v.get("drill_mil", 0)) - float(rule["via"]["drill_mil"])) > 1e-6 or
                    abs(float(v.get("diameter_mil", 0)) - float(rule["via"]["diameter_mil"])) > 1e-6):
                errs.append(f"step {sq} via 尺寸与规则 {rule['via']} 不一致")
            if not (isinstance(s.get("from"), list) and isinstance(s.get("to"), list)):
                errs.append(f"step {sq} via 缺少 from/to")
        elif k == "pour":
            if s.get("layer") not in valid_layers:
                errs.append(f"step {sq} pour 层 {s.get('layer')!r} 非法")
            if not (isinstance(s.get("from"), list) and isinstance(s.get("to"), list)):
                errs.append(f"step {sq} pour 缺少范围 from/to")
        elif k == "finish":
            if not s.get("gates"):
                errs.append(f"step {sq} finish 缺少 gates 门禁清单")
        else:
            errs.append(f"step {sq} 未知 kind {k!r}")
        for d in s.get("depends_on") or []:
            if d not in seqset or d >= sq:
                errs.append(f"step {sq} 的依赖 {d} 不是更早的有效步骤")
        for rid in s.get("rule_ids") or []:
            if rid not in known_ids:
                errs.append(f"step {sq} 引用未定义 rule_id {rid}")
        for rid in s.get("keepout_refs") or []:
            if rid not in known_ids:
                errs.append(f"step {sq} 的 keepout_refs 引用未定义 rule_id {rid}")
        if s.get("phase") and s.get("phase") not in phase_ids:
            errs.append(f"step {sq} 的 phase {s.get('phase')!r} 不存在")
    if steps and steps[-1].get("kind") != "finish":
        errs.append("steps 最后一步必须是 finish")
    for need in ("route", "pour", "finish"):
        if need not in kinds:
            errs.append(f"steps 缺少 kind={need}")

    for ko in plan.get("keepouts") or []:
        rid = ko.get("rule_id")
        if rid not in pr["rules"]:
            errs.append(f"keepout rule_id {rid!r} 未在 plan_rules.json 定义")
        if ko.get("action") not in ("no_route", "no_copper", "keep_short", "same_layer_equal_length"):
            errs.append(f"keepout {rid} action 非法：{ko.get('action')!r}")
        if ko.get("kind") in ("rect", "component") and not (isinstance(ko.get("rect"), list) and len(ko["rect"]) == 4):
            errs.append(f"keepout {rid} 缺少 rect[4]")
        if ko.get("kind") == "net_pair" and not (isinstance(ko.get("nets"), list) and len(ko["nets"]) == 2):
            errs.append(f"keepout {rid} 缺少 nets[2]")
    for tip in plan.get("tips") or []:
        if tip.get("rule_id") not in pr["rules"]:
            errs.append(f"tip rule_id {tip.get('rule_id')!r} 未在 plan_rules.json 定义")
        if tip.get("severity") not in ("INFO", "WARN", "FAIL"):
            errs.append(f"tip severity 非法：{tip.get('severity')!r}")
        if not tip.get("text"):
            errs.append("tip 缺少 text")
    for ch in (plan.get("channels") or {}).get("items") or []:
        if ch.get("status") not in ("ok", "tight", "crowded"):
            errs.append(f"通道 {ch.get('net')} status 非法：{ch.get('status')!r}")
        if ch.get("status") == "crowded":
            acts = {s.get("action") for s in ch.get("suggestions") or []}
            if acts != {"换层", "绕行", "加宽间距"}:
                errs.append(f"通道 {ch.get('net')} 拥挤但降级建议不完整：{sorted(acts)}")
    vb = plan.get("via_budget") or {}
    if sum(int(v.get("budget", 0)) for v in (vb.get("by_net") or {}).values()) != int(vb.get("total", -1)):
        errs.append("via_budget.total 与 by_net 之和不一致")
    return errs


def validate_playbook(playbook: dict, plan: dict, rules: dict, board_doc: dict, plan_rules: dict | None = None) -> list[str]:
    pr = plan_rules or load_plan_rules()
    errs: list[str] = []
    board = _unwrap_board(board_doc)
    rules_by_net = {r["net"]: r for r in rules["rules"]}
    layers = int(rules["process"]["layers"])
    valid_layers = {1, 2} | ({15, 16} if layers >= 4 else set())
    comps = {str(c["designator"]): c for c in (board.get("components") or []) if c.get("designator")}
    chan_cfg = pr["rules"]["CHANNEL-EST-01"]
    comp_bbox = {des: _comp_bbox(c, chan_cfg) for des, c in comps.items()}
    ex0, ey0, ex1, ey1 = _board_extent(board, comp_bbox, chan_cfg)

    if playbook.get("playbookVersion") != PLAYBOOK_VERSION:
        errs.append(f"playbookVersion 应为 {PLAYBOOK_VERSION}")
    if playbook.get("planVersion") != plan.get("planVersion"):
        errs.append("playbook.planVersion 与 plan 不一致")
    if playbook.get("rulesDigest") != plan.get("rulesDigest"):
        errs.append("playbook.rulesDigest 与 plan 不一致")
    if playbook.get("boardDigest") != plan.get("boardDigest"):
        errs.append("playbook.boardDigest 与 plan 不一致")
    ops = playbook.get("ops") or []
    if not ops:
        errs.append("playbook.ops 为空")
    if [o.get("seq") for o in ops] != list(range(1, len(ops) + 1)):
        errs.append("playbook.ops.seq 必须从 1 连续递增")
    step_by_seq = {s["seq"]: s for s in plan.get("steps") or []}

    for o in ops:
        sq = o.get("seq")
        cmd = o.get("command")
        if cmd not in ALLOWED_COMMANDS:
            errs.append(f"op {sq} 命令不在白名单：{cmd!r}")
            continue
        st = step_by_seq.get(o.get("step"))
        if st is None:
            errs.append(f"op {sq} 指向不存在的 step {o.get('step')}")
            continue
        args = o.get("args") or {}
        if cmd == "pcb_PrimitiveLine.create":
            net = args.get("net")
            if net not in rules_by_net:
                errs.append(f"op {sq} 未知网络 {net!r}")
            else:
                if abs(float(args.get("width_mil", 0)) - float(rules_by_net[net]["width_mil"])) > 1e-6:
                    errs.append(f"op {sq} 线宽 {args.get('width_mil')} 与规则 {rules_by_net[net]['width_mil']} 不一致")
            if args.get("layer") not in valid_layers or args.get("layer") != st.get("layer"):
                errs.append(f"op {sq} 层 {args.get('layer')!r} 非法或与 step 不一致")
            if st.get("kind") != "route":
                errs.append(f"op {sq} 画线却指向 {st.get('kind')} 步骤")
            for k in ("x1", "y1", "x2", "y2"):
                if not isinstance(args.get(k), (int, float)):
                    errs.append(f"op {sq} 缺少数值坐标 {k}")
            if all(isinstance(args.get(k), (int, float)) for k in ("x1", "y1", "x2", "y2")):
                for (x, y) in ((args["x1"], args["y1"]), (args["x2"], args["y2"])):
                    if not (ex0 - 1e-6 <= x <= ex1 + 1e-6 and ey0 - 1e-6 <= y <= ey1 + 1e-6):
                        errs.append(f"op {sq} 坐标 ({x}, {y}) 超出板范围 {ex0, ey0, ex1, ey1}")
        elif cmd == "pcb_PrimitiveVia.create":
            if st.get("kind") != "via":
                errs.append(f"op {sq} 打过孔却指向 {st.get('kind')} 步骤")
            net = args.get("net")
            if net not in rules_by_net:
                errs.append(f"op {sq} 未知网络 {net!r}")
            else:
                via = rules_by_net[net]["via"]
                if (abs(float(args.get("hole_mil", 0)) - float(via["drill_mil"])) > 1e-6 or
                        abs(float(args.get("diameter_mil", 0)) - float(via["diameter_mil"])) > 1e-6):
                    errs.append(f"op {sq} 过孔尺寸与规则 {via} 不一致")
            if [args.get("x"), args.get("y")] != st.get("to"):
                errs.append(f"op {sq} 过孔坐标与 step.to 不一致")
        elif cmd == "pcb_PrimitivePour.create":
            if st.get("kind") != "pour":
                errs.append(f"op {sq} 铺铜却指向 {st.get('kind')} 步骤")
            if args.get("layer") != st.get("layer") or args.get("net") != st.get("net"):
                errs.append(f"op {sq} 铺铜 net/layer 与 step 不一致")
            b = args.get("boundary") or []
            if len(b) != 4 or not all(isinstance(v, (int, float)) for v in b):
                errs.append(f"op {sq} 铺铜缺少 boundary[4]")
        elif cmd == "pcb_Document.save":
            if st.get("kind") != "finish":
                errs.append(f"op {sq} 保存却指向 {st.get('kind')} 步骤")

    by_step: dict[int, list[dict]] = {}
    for o in ops:
        by_step.setdefault(o.get("step"), []).append(o)
    for s in plan.get("steps") or []:
        lst = by_step.get(s["seq"], [])
        k = s["kind"]
        if k == "route":
            need = max(0, len(s.get("waypoints") or []) - 1)
            if len(lst) != need or any(o["command"] != "pcb_PrimitiveLine.create" for o in lst):
                errs.append(f"step {s['seq']} route 应展开 {need} 条画线指令，实际 {len(lst)} 条")
        elif k == "via":
            if len(lst) != 1 or lst[0]["command"] != "pcb_PrimitiveVia.create":
                errs.append(f"step {s['seq']} via 应展开 1 条过孔指令，实际 {len(lst)} 条")
        elif k == "pour":
            if len(lst) != 1 or lst[0]["command"] != "pcb_PrimitivePour.create":
                errs.append(f"step {s['seq']} pour 应展开 1 条铺铜指令，实际 {len(lst)} 条")
        elif k == "finish":
            if len(lst) != 1 or lst[0]["command"] != "pcb_Document.save":
                errs.append(f"step {s['seq']} finish 应展开 1 条保存指令，实际 {len(lst)} 条")
    if not playbook.get("gates"):
        errs.append("playbook 缺少收尾门禁 gates")
    return errs


def dumps_plan(doc: dict) -> str:
    """统一序列化（缩进 1 + 结尾换行），保证逐字节可复现。"""
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
