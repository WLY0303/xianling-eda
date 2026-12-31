"""xianling annotate —— 原理图标注（功能分区名 + 设计说明面板）。

解决两件事：
1. 每次画完原理图，给每个功能块标上**名称**（编号 + 名称 + 参考位号），让人一眼看出"这一坨是什么"；
2. 把 W2 算出来的**差分阻抗**，以及**布线优先级 / 禁布区提醒 / 电路特殊提醒**一起写进原理图
   （底部说明面板 + 区块标签），让规则、顺序、禁区与特殊注意随原理图一起交付。

输入：rules.json + annotate-spec.json（分区 / 标签位置 / 优先级 / 禁布区 / 电路提醒）
输出：annotations.json（结构化、确定性），可选 --emit-js 生成 lceda-pro invoke 脚本
      （sch_PrimitiveRectangle.create + sch_PrimitiveText.create）。

纪律：同输入两次运行逐字节一致（禁随机 / 时间戳）；差分阻抗直接取 rules.json 里 W2 的计算结果，
不在本模块重新造数；标签位置来自 spec（人工审定），不猜。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ANNOTATIONS_SCHEMA = "annotations/0.1"
SPEC_SCHEMA = "annotate-spec/0.1"
RULES_DIR = Path(__file__).resolve().parent.parent / "rules"

# 说明面板配色：标题红、正文深灰、禁布区棕、特殊提醒蓝；分区方框浅蓝
COLORS = {
    "head": "#C00000",
    "body": "#262626",
    "keepout": "#7F3F00",
    "note": "#0B5394",
    "label": "#C00000",
    "frame": "#5B9BD5",
}


class AnnotateError(ValueError):
    """标注输入错误（必须显式报错，不静默跳过）。"""


def _digest(obj) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _load_stackup(name: str | None) -> dict | None:
    if not name:
        return None
    p = RULES_DIR / "stackups.json"
    if not p.exists():
        return None
    for s in json.loads(p.read_text(encoding="utf-8")).get("stackups", []):
        if s.get("name") == name:
            return s
    return None


def diff_impedance(rules: dict, stackup: dict | None = None) -> list[dict]:
    """从 rules.json 汇总差分对阻抗（W2 的计算结果，原样带出）。"""
    pairs: dict[str, dict] = {}
    for r in rules.get("rules", []):
        d = r.get("differential")
        if not d:
            continue
        p = pairs.setdefault(
            d["pair"],
            {
                "pair": d["pair"],
                "nets": [],
                "width_mil": d.get("width_mil"),
                "gap_mil": d.get("gap_mil"),
                "target_ohm": d.get("target_ohm"),
                "achieved_ohm": d.get("achieved_ohm"),
                "layer": d.get("layer"),
                "method": (r.get("impedance") or {}).get("method"),
                "note": (r.get("impedance") or {}).get("note"),
            },
        )
        p["nets"].append(r["net"])
    out: list[dict] = []
    for key in pairs:
        p = pairs[key]
        p["nets"] = sorted(p["nets"])
        if p["target_ohm"] and p["achieved_ohm"] is not None:
            p["deviation_pct"] = round((p["achieved_ohm"] - p["target_ohm"]) / p["target_ohm"] * 100.0, 1)
        out.append(p)
    if stackup:
        imp = (stackup.get("impedance") or {}).get("outer") or {}
        for p in out:
            p["stackup"] = stackup.get("name")
            if imp.get("h_mm") is not None:
                p["h_mm"] = imp["h_mm"]
            if imp.get("er") is not None:
                p["er"] = imp["er"]
    return out


def route_priority(rules: dict, spec: dict) -> list[dict]:
    """布线优先级（先 → 后）。优先取 spec 的人工审定顺序，否则按网络类给默认顺序。"""
    raw = spec.get("route_priority")
    if not raw:
        by_cls: dict[str, list[str]] = {}
        for r in rules.get("rules", []):
            by_cls.setdefault(r.get("class", "other"), []).append(r["net"])
        default = [
            ("P0", "电源入口 / 大电流", ["power"]),
            ("P1", "时钟 / 晶振", ["clock"]),
            ("P2", "差分对", ["diff"]),
            ("P3", "模拟 / 敏感", ["analog", "highspeed"]),
            ("P4", "普通信号", ["signal", "other"]),
            ("P5", "地与铺铜", ["ground"]),
        ]
        raw = [
            {"id": pid, "label": label, "nets": sorted(n for c in classes for n in by_cls.get(c, []))}
            for pid, label, classes in default
            if any(by_cls.get(c) for c in classes)
        ]
    known = {r["net"] for r in rules.get("rules", [])}
    out: list[dict] = []
    for i, ph in enumerate(raw):
        nets = list(ph.get("nets") or [])
        unknown = [n for n in nets if n not in known]
        if unknown:
            raise AnnotateError(f"route_priority {ph.get('id')} 引用了 rules.json 里不存在的网络：{unknown}")
        out.append(
            {
                "id": ph["id"],
                "order": i,
                "label": ph.get("label", ""),
                "nets": nets,
                "showNets": bool(ph.get("show_nets", True)),
                "reason": ph.get("reason", ""),
            }
        )
    return out


def _panel_lines(rules: dict, spec: dict, blocks: list[dict], diff: list[dict], phases: list[dict]) -> list[dict]:
    """把分区 / 差分阻抗 / 优先级 / 禁布区 / 电路提醒拼成说明面板的文字行（确定性顺序）。"""
    fs = float(spec.get("panel", {}).get("fontSize", 8.5))
    lines: list[dict] = []

    def add(text: str, kind: str):
        lines.append(
            {
                "text": text,
                "kind": kind,
                "color": COLORS.get(kind, COLORS["body"]),
                "bold": kind == "head",
                "fontSize": fs,
            }
        )

    add("【功能分区】", "head")
    for b in blocks:
        if "summary" in b and not b["summary"]:
            continue  # 合并到相邻分区的说明行（如 ⑧–⑪ 端口合并一行）
        add(b.get("summary") or f"{b['name']}：{'、'.join(b.get('refs', []))}", "body")

    add("【差分阻抗】" + spec.get("diff_header", ""), "head")
    if diff:
        # 参数相同的差分对合并成一行（如 5 对 USB 同为 5.8/6.0mil → 89.6Ω）
        groups: dict[tuple, list[str]] = {}
        for p in diff:
            key = (p["width_mil"], p["gap_mil"], p["target_ohm"], p["achieved_ohm"], p.get("deviation_pct"))
            groups.setdefault(key, []).append(p["pair"])
        for names in groups.values():
            names.sort(key=lambda n: (len(n), n))  # USB 在前，USB1..USB4 在后
        for (w, g, target, achieved, dev), names in groups.items():
            dev_txt = f"{dev:+.1f}%" if dev is not None else "?"
            add(
                f"{' / '.join(names)}：W {w}mil、S {g}mil → {achieved}Ω（目标 {target}Ω，{dev_txt}）",
                "body",
            )
        note = spec.get("diff_note")
        if note:
            add(note, "body")
    else:
        add("（rules.json 无差分对）", "body")

    add("【布线优先级】先 → 后", "head")
    for ph in phases:
        nets = " → ".join(ph["nets"]) if ph["nets"] else "—"
        if ph.get("showNets", True) and ph["label"]:
            add(f"{ph['id']} {ph['label']}：{nets}", "body")
        elif ph["label"]:
            add(f"{ph['id']} {ph['label']}", "body")
        else:
            add(f"{ph['id']} {nets}", "body")

    keepouts = spec.get("keepouts") or []
    add("【禁布区提醒】", "head")
    if keepouts:
        for k in keepouts:
            add(f"{k['rule_id']}：{k.get('reminder') or k.get('reason', '')}", "keepout")
    else:
        add("（无）", "body")

    add("【电路特殊提醒】", "head")
    for n in spec.get("circuit_notes") or []:
        add("· " + n, "note")
    return lines


def build_annotations(rules: dict, spec: dict, netlist: dict | None = None) -> dict:
    """rules.json + annotate-spec.json → annotations.json（结构化、确定性）。"""
    if spec.get("schemaVersion") and spec["schemaVersion"] != SPEC_SCHEMA:
        raise AnnotateError(f"spec schemaVersion 应为 {SPEC_SCHEMA}，收到 {spec['schemaVersion']!r}")
    blocks = list(spec.get("blocks") or [])
    if not blocks:
        raise AnnotateError("spec.blocks 为空：至少要给每个功能块一个名称与标签位置")
    for b in blocks:
        for key in ("id", "name", "refs", "label"):
            if key not in b:
                raise AnnotateError(f"block 缺少字段 {key}：{b}")
        for key in ("x", "y", "text"):
            if key not in b["label"]:
                raise AnnotateError(f"block {b['id']} 的 label 缺少 {key}")
        fr = b.get("frame")
        if fr is not None:
            for key in ("x1", "y1", "x2", "y2"):
                if key not in fr:
                    raise AnnotateError(f"block {b['id']} 的 frame 缺少 {key}")
            if fr["x2"] <= fr["x1"] or fr["y2"] <= fr["y1"]:
                raise AnnotateError(f"block {b['id']} 的 frame 需要 x2>x1 且 y2>y1（y1 下边、y2 上边）：{fr}")
            lb = b["label"]
            if not (fr["x1"] <= lb["x"] <= fr["x2"] and fr["y1"] <= lb["y"] <= fr["y2"]):
                raise AnnotateError(f"block {b['id']} 的标题 {lb['text']!r} 不在方框 {fr} 内")

    if netlist is not None:
        known_refs = set()
        for c in netlist.get("components", {}).values():
            d = (c.get("props") or {}).get("Designator")
            if d:
                known_refs.add(d)
        if known_refs:
            bad = sorted({r for b in blocks for r in b["refs"] if r not in known_refs})
            if bad:
                raise AnnotateError(f"分区引用了网表里不存在的位号：{bad}")

    stackup = _load_stackup((rules.get("stackup") or {}).get("name"))
    diff = diff_impedance(rules, stackup)
    phases = route_priority(rules, spec)
    lines = _panel_lines(rules, spec, blocks, diff, phases)

    panel_spec = spec.get("panel") or {}
    panel = {
        "x": panel_spec.get("x", 40),
        "y": panel_spec.get("y", 350),
        "w": panel_spec.get("w", 412),
        "h": panel_spec.get("h", 296),
        "color": panel_spec.get("color", "#BFBFBF"),
        "fontSize": float(panel_spec.get("fontSize", 8.5)),
        "lineHeight": float(panel_spec.get("lineHeight", 10.6)),
        "textX": panel_spec.get("textX", panel_spec.get("x", 40) + 12),
        "textY": panel_spec.get("textY", panel_spec.get("y", 350) - 8),
        "lines": lines,
    }

    labels = []
    frames = []
    for b in blocks:
        fr = b.get("frame")
        if fr is not None:
            frames.append(
                {
                    "block": b["id"],
                    "x1": fr["x1"],
                    "y1": fr["y1"],
                    "x2": fr["x2"],
                    "y2": fr["y2"],
                    "color": fr.get("color", COLORS["frame"]),
                }
            )
        lb = b["label"]
        labels.append(
            {
                "block": b["id"],
                "x": lb["x"],
                "y": lb["y"],
                "text": lb["text"],
                "color": lb.get("color", COLORS["label"]),
                "fontSize": float(lb.get("fontSize", 9)),
                "bold": bool(lb.get("bold", True)),
            }
        )
        for sub in lb.get("sublines") or []:
            labels.append(
                {
                    "block": b["id"],
                    "x": sub.get("x", lb["x"]),
                    "y": sub["y"],
                    "text": sub["text"],
                    "color": sub.get("color", "#595959"),
                    "fontSize": float(sub.get("fontSize", 8)),
                    "bold": False,
                }
            )

    return {
        "schemaVersion": ANNOTATIONS_SCHEMA,
        "project": spec.get("project", ""),
        "rulesDigest": _digest(rules),
        "schematic": {"pageUuid": spec.get("schematic", {}).get("pageUuid", "")},
        "blocks": [
            {"id": b["id"], "name": b["name"], "refs": list(b["refs"]), "summary": b.get("summary", "")}
            for b in blocks
        ],
        "diffImpedance": diff,
        "routePriority": phases,
        "keepouts": list(spec.get("keepouts") or []),
        "circuitNotes": list(spec.get("circuit_notes") or []),
        "frames": frames,
        "labels": labels,
        "panel": panel,
    }


def emit_eda_js(ann: dict, clear: bool = True) -> str:
    """把 annotations.json 转成可在 lceda-pro invoke 里跑的脚本（写原理图文本 + 矩形框）。

    clear=True 时先清空当前原理图页已有的文本/矩形（本工具生成前先删旧标注，保证可重复执行）。
    """
    panel = ann["panel"]
    lines = panel["lines"]
    payload = {
        "panel": {
            "x": panel["x"],
            "y": panel["y"],
            "w": panel["w"],
            "h": panel["h"],
            "color": panel["color"],
            "textX": panel["textX"],
            "textY": panel["textY"],
            "lineHeight": panel["lineHeight"],
        },
        "labels": ann["labels"],
        "frames": ann.get("frames", []),
        "lines": lines,
        "clear": bool(clear),
    }
    data = json.dumps(payload, ensure_ascii=False, indent=1)
    return f"""// generated by xianling annotate ({ann['schemaVersion']}) —— 原理图功能分区名 + 设计说明面板
// 用法：lceda-pro invoke --session <id> --code-file <this.js>（原理图页需已打开并激活）
const A = {data};
const out = {{ errs: [], rects: 0, texts: 0 }};
if (A.clear) {{
  try {{
    const oldT = await eda.sch_PrimitiveText.getAll();
    if (oldT && oldT.length) await eda.sch_PrimitiveText.delete(oldT.map(t => t.getState_PrimitiveId()));
  }} catch (e) {{ out.errs.push('clearText: ' + String(e)); }}
  try {{
    const oldR = await eda.sch_PrimitiveRectangle.getAll();
    if (oldR && oldR.length) await eda.sch_PrimitiveRectangle.delete(oldR.map(r => r.getState_PrimitiveId()));
  }} catch (e) {{ out.errs.push('clearRect: ' + String(e)); }}
}}
try {{
  await eda.sch_PrimitiveRectangle.create(A.panel.x, A.panel.y, A.panel.w, A.panel.h, 4, 0, A.panel.color, 'none', 1, 0, null);
  out.rects++;
}} catch (e) {{ out.errs.push('panel: ' + String(e)); }}
// 每个功能分区一个方框：RECT 的 y 是上边（y2），向下延伸 h=y2-y1
for (const f of A.frames) {{
  try {{
    await eda.sch_PrimitiveRectangle.create(f.x1, f.y2, f.x2 - f.x1, f.y2 - f.y1, 4, 0, f.color, 'none', 1, 0, null);
    out.rects++;
  }} catch (e) {{ out.errs.push('frame ' + f.block + ': ' + String(e)); }}
}}
for (const b of A.labels) {{
  try {{
    await eda.sch_PrimitiveText.create(b.x, b.y, b.text, 0, b.color, null, b.fontSize, b.bold, false, false, 1);
    out.texts++;
  }} catch (e) {{ out.errs.push('label ' + b.block + ': ' + String(e)); }}
}}
for (let i = 0; i < A.lines.length; i++) {{
  const ln = A.lines[i];
  try {{
    await eda.sch_PrimitiveText.create(A.panel.textX, A.panel.textY - i * A.panel.lineHeight, ln.text, 0, ln.color, null, ln.fontSize, ln.bold, false, false, 1);
    out.texts++;
  }} catch (e) {{ out.errs.push('line ' + i + ': ' + String(e)); }}
}}
return out;
"""
