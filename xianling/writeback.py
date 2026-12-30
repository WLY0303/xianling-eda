"""规则写回：把 rules.json 落到嘉立创EDA工程（网络类 / 设计规则 / 差分对）。

纪律：
- 写回前必须先有可读的计划（`build_writeback_plan`，纯函数，`--dry-run` 直接打印）；
- 写回走 lceda-pro 临时 headless 会话：读快照 → 应用 → 保存 → 回读校验；
- 任一步失败（含回读校验失败）都按快照手动回滚：删除新建网络类/差分对、恢复原 netRules 与规则配置。
  （实测 4.1.148 的命令组 `rollbackCommandGroup` 不覆盖 `pcb_Drc` 的规则/网络类写入，见 docs/cli-notes.md §15）
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

SCHEMA_VERSION = "writeback/0.1"
DEFAULT_PREFIX = "XL"

CLASS_ORDER = ["power", "ground", "diff", "clock", "analog", "highspeed", "signal", "other"]
CLASS_LABEL = {
    "power": "POWER",
    "ground": "GROUND",
    "diff": "DIFF",
    "clock": "CLOCK",
    "analog": "ANALOG",
    "highspeed": "HIGHSPEED",
    "signal": "SIGNAL",
    "other": "OTHER",
}
# 网络类颜色（r/g/b/alpha 均为 0-255 整数，仅用于画布区分）
CLASS_COLORS = {
    "power": {"r": 230, "g": 90, "b": 30, "alpha": 255},
    "ground": {"r": 40, "g": 140, "b": 90, "alpha": 255},
    "diff": {"r": 40, "g": 110, "b": 220, "alpha": 255},
    "clock": {"r": 150, "g": 70, "b": 200, "alpha": 255},
    "analog": {"r": 0, "g": 160, "b": 160, "alpha": 255},
    "highspeed": {"r": 220, "g": 140, "b": 0, "alpha": 255},
    "signal": {"r": 110, "g": 110, "b": 110, "alpha": 255},
    "other": {"r": 150, "g": 150, "b": 150, "alpha": 255},
}
_POS_PAT = re.compile(r"(_P|_DP|_POS|\+|_H|_PLUS)$", re.I)
_NEG_PAT = re.compile(r"(_N|_DN|_DM|_NEG|-|_L|_MINUS)$", re.I)


class WritebackError(RuntimeError):
    """写回阶段的输入/环境/执行错误。"""


# ---------------------------------------------------------------- 计划（纯函数）
def _fmt(v: float) -> str:
    v = float(v)
    return str(int(v)) if v.is_integer() else f"{v:g}"


def _dedupe_name(name: str, used: set[str]) -> str:
    if name not in used:
        used.add(name)
        return name
    i = 2
    while f"{name}_{i}" in used:
        i += 1
    used.add(f"{name}_{i}")
    return f"{name}_{i}"


def _pick_polarity(entries: list[tuple[str, dict]]) -> tuple[str, str] | None:
    """从一对差分网络条目里定出 (positive, negative)。优先用 netclass 的 role，其次按命名。"""
    roles = {e[1].get("differential", {}).get("role"): e[0] for e in entries}
    if "p" in roles and "n" in roles and roles["p"] != roles["n"]:
        return roles["p"], roles["n"]
    nets = sorted(e[0] for e in entries)
    if len(nets) != 2:
        return None
    pos = [n for n in nets if _POS_PAT.search(n) and not _NEG_PAT.search(n)]
    neg = [n for n in nets if _NEG_PAT.search(n) and not _POS_PAT.search(n)]
    if len(pos) == 1 and len(neg) == 1 and pos[0] != neg[0]:
        return pos[0], neg[0]
    return nets[0], nets[1]


def build_writeback_plan(rules: dict, prefix: str = DEFAULT_PREFIX) -> dict:
    """rules.json → 写回计划（纯函数，不接触工程；同输入逐字节一致）。

    分组口径：同一 class 内按 (线宽, 过孔孔径/外径, 间距规则) 完全相同才并入同一网络类；
    因此每个网络类的 Track / Via Size / Safe Spacing 字段唯一，类条目与 sub 条目写同一套值。
    """
    if not isinstance(rules, dict) or not rules.get("rules"):
        raise WritebackError("rules.json 缺少 rules 数组，无法生成写回计划")
    process = rules.get("process", {})
    min_sp = float(process.get("min_spacing_mil") or 0)

    groups: dict[str, dict[tuple, list[str]]] = {c: {} for c in CLASS_ORDER}
    for r in rules["rules"]:
        cls = r.get("class") or "signal"
        if cls not in groups:
            cls = "other"
        width = float(r["width_mil"])
        hole = float(r["via"]["drill_mil"])
        dia = float(r["via"]["diameter_mil"])
        sp = float(r["spacing_mil"])
        sp_key = sp if sp > min_sp + 1e-9 else None
        groups[cls].setdefault((width, hole, dia, sp_key), []).append(r["net"])

    track_rules: dict[float, dict] = {}
    via_rules: dict[tuple[float, float], dict] = {}
    spacing_rules: dict[float, dict] = {}
    net_classes: list[dict] = []
    used_names: set[str] = set()
    changes: list[str] = []

    for cls in CLASS_ORDER:
        combos = groups.get(cls) or {}
        if not combos:
            continue
        for (width, hole, dia, sp_key), nets in sorted(
            combos.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3] or 0.0)
        ):
            nets = sorted(nets)
            tname = f"{prefix}_W_{_fmt(width)}mil"
            vname = f"{prefix}_VIA_{_fmt(hole)}_{_fmt(dia)}"
            sname = f"{prefix}_SP_{_fmt(sp_key)}mil" if sp_key else None
            if width not in track_rules:
                track_rules[width] = {"name": tname, "width_mil": width}
            if (hole, dia) not in via_rules:
                via_rules[(hole, dia)] = {"name": vname, "hole_mil": hole, "dia_mil": dia}
            if sp_key and sp_key not in spacing_rules:
                spacing_rules[sp_key] = {"name": sname, "spacing_mil": sp_key}

            if len(combos) == 1:
                cname = _dedupe_name(f"{prefix}_{CLASS_LABEL[cls]}", used_names)
            else:
                cname = _dedupe_name(f"{prefix}_{CLASS_LABEL[cls]}_{_fmt(width)}mil", used_names)
            net_classes.append(
                {
                    "name": cname,
                    "class": cls,
                    "nets": nets,
                    "color": dict(CLASS_COLORS[cls]),
                    "track": tname,
                    "via": vname,
                    "spacing": sname,
                }
            )
            changes.append(
                f"网络类 {cname}（{cls}）：{', '.join(nets)}；Track={tname}（{_fmt(width)}mil）；"
                f"Via={vname}（{_fmt(hole)}/{_fmt(dia)}mil）；Spacing={sname or 'default'}"
            )

    # ---- 差分对
    pairs: dict[str, list[tuple[str, dict]]] = {}
    for r in rules["rules"]:
        d = r.get("differential")
        if d and d.get("pair"):
            pairs.setdefault(d["pair"], []).append((r["net"], r))
    diff_pairs: list[dict] = []
    warnings: list[str] = []
    for pair in sorted(pairs):
        entries = pairs[pair]
        pol = _pick_polarity(entries)
        if not pol:
            warnings.append(f"差分对 {pair} 无法确定正/负网络（成员 {[e[0] for e in entries]}），跳过创建")
            continue
        d = entries[0][1]["differential"]
        diff_pairs.append(
            {
                "name": pair,
                "positive": pol[0],
                "negative": pol[1],
                "width_mil": float(d.get("width_mil", entries[0][1]["width_mil"])),
                "gap_mil": float(d.get("gap_mil", entries[0][1]["spacing_mil"])),
                "target_ohm": d.get("target_ohm"),
            }
        )

    diff_rule = None
    if diff_pairs:
        combos_ws = sorted({(p["width_mil"], p["gap_mil"]) for p in diff_pairs})
        first = diff_pairs[0]
        diff_rule = {
            "width_mil": first["width_mil"],
            "gap_mil": first["gap_mil"],
            "source_pair": first["name"],
            "pairs": [p["name"] for p in diff_pairs],
        }
        changes.append(
            f"差分规则 differentialPair：W={_fmt(first['width_mil'])}mil / S={_fmt(first['gap_mil'])}mil"
            f"（来源差分对 {first['name']}）"
        )
        if len(combos_ws) > 1:
            warnings.append(
                "工程只有一套全局差分规则（Physics/Differential Pair/differentialPair），"
                f"各差分对 W/S 不一致 {combos_ws}；已按 {first['name']} 写入，"
                + "、".join(f"{p['name']}(W={_fmt(p['width_mil'])}/S={_fmt(p['gap_mil'])})" for p in diff_pairs[1:])
                + " 未单独落规则，需在工程内人工复核"
            )
    for p in diff_pairs:
        changes.append(
            f"差分对 {p['name']}：+{p['positive']} / -{p['negative']}（目标 {p.get('target_ohm')}Ω）"
        )

    for w, t in sorted(track_rules.items()):
        changes.append(f"Track 规则 {t['name']}：min=default={_fmt(w)}mil")
    for k, v in sorted(via_rules.items()):
        changes.append(f"Via Size 规则 {v['name']}：孔径 {_fmt(v['hole_mil'])}mil / 外径 {_fmt(v['dia_mil'])}mil")
    for k, s in sorted(spacing_rules.items()):
        changes.append(f"Safe Spacing 规则 {s['name']}：Track↔Track ≥ {_fmt(s['spacing_mil'])}mil")

    return {
        "schemaVersion": SCHEMA_VERSION,
        "prefix": prefix,
        "process": {
            "name": process.get("name"),
            "min_spacing_mil": min_sp,
        },
        "rule_config": {
            "track_rules": [track_rules[w] for w in sorted(track_rules)],
            "via_rules": [via_rules[k] for k in sorted(via_rules)],
            "spacing_rules": [spacing_rules[k] for k in sorted(spacing_rules)],
            "diff_pair_rule": diff_rule,
        },
        "net_classes": net_classes,
        "differential_pairs": diff_pairs,
        "warnings": warnings,
        "changes": changes,
    }


def plan_lines(plan: dict) -> list[str]:
    """把计划渲染成人类可读的多行文本（--dry-run / 写回摘要共用）。"""
    rc = plan["rule_config"]
    lines = [
        f"网络类 {len(plan['net_classes'])} 个、差分对 {len(plan['differential_pairs'])} 个；"
        f"规则条目 Track {len(rc['track_rules'])} / Via {len(rc['via_rules'])} / "
        f"Spacing {len(rc['spacing_rules'])}；差分规则{'改写' if rc['diff_pair_rule'] else '不动'}",
    ]
    lines += [f"  - {c}" for c in plan["changes"]]
    for w in plan.get("warnings", []):
        lines.append(f"  ! 警告：{w}")
    return lines


# ---------------------------------------------------------------- 回读校验（纯函数）
def _mm(v_mil: float) -> float:
    return round(float(v_mil) * 0.0254, 6)


def _near(a, b, tol: float = 1e-4) -> bool:
    return isinstance(a, (int, float)) and abs(float(a) - float(b)) <= tol


def verify_readback(plan: dict, readback: dict) -> tuple[bool, list[dict]]:
    """拿回读数据与计划逐项核对，返回 (ok, checks[{item, ok, detail}])。"""
    checks: list[dict] = []

    def add(item: str, ok: bool, detail: str = "") -> None:
        checks.append({"item": item, "ok": bool(ok), "detail": detail})

    rc = plan["rule_config"]
    tr = readback.get("trackRules") or {}
    for t in rc["track_rules"]:
        r = tr.get(t["name"])
        ok = bool(r) and _near(r.get("min_mm"), _mm(t["width_mil"])) and _near(r.get("default_mm"), _mm(t["width_mil"]))
        add(f"Track 规则 {t['name']}", ok, "" if ok else f"回读={r}")

    vr = readback.get("viaRules") or {}
    for v in rc["via_rules"]:
        r = vr.get(v["name"])
        ok = (
            bool(r)
            and _near(r.get("od_def"), _mm(v["dia_mil"]))
            and _near(r.get("id_def"), _mm(v["hole_mil"]))
            and _near(r.get("od_min"), _mm(v["dia_mil"]))
            and _near(r.get("id_min"), _mm(v["hole_mil"]))
        )
        add(f"Via Size 规则 {v['name']}", ok, "" if ok else f"回读={r}")

    sr = readback.get("spacingRules") or {}
    for s in rc["spacing_rules"]:
        r = sr.get(s["name"])
        ok = bool(r) and _near(r.get("track_track_mm"), _mm(s["spacing_mil"]))
        add(f"Safe Spacing 规则 {s['name']}", ok, "" if ok else f"回读={r}")

    dr = rc.get("diff_pair_rule")
    if dr:
        r = readback.get("diffRule") or {}
        ok = _near(r.get("width_mm"), _mm(dr["width_mil"])) and _near(r.get("gap_mm"), _mm(dr["gap_mil"]))
        add("差分规则 differentialPair", ok, "" if ok else f"回读={r}")

    classes = {c.get("name"): c for c in (readback.get("classes") or [])}
    nr = readback.get("netRules") or {}
    for c in plan["net_classes"]:
        rb_c = classes.get(c["name"])
        color_ok = bool(rb_c) and all(
            (rb_c.get("color") or {}).get(k) == c["color"][k] for k in ("r", "g", "b", "alpha")
        )
        nets_ok = bool(rb_c) and sorted(rb_c.get("nets") or []) == sorted(c["nets"])
        add(f"网络类 {c['name']} 存在/成员/颜色", bool(rb_c) and nets_ok and color_ok,
            "" if (rb_c and nets_ok and color_ok) else f"回读={rb_c}")

        entry = nr.get(c["name"]) or {}
        expect = {"Track": c["track"], "Via": c["via"], "Spacing": c["spacing"] or "default"}
        got = {"Track": entry.get("Track"), "Via": entry.get("Via"), "Spacing": entry.get("Spacing")}
        add(f"网络类 {c['name']} 规则字段", got == expect, "" if got == expect else f"期望={expect} 回读={got}")
        subs = entry.get("sub") or {}
        bad = []
        for n in c["nets"]:
            s = subs.get(n) or {}
            sg = {"Track": s.get("Track"), "Via": s.get("Via"), "Spacing": s.get("Spacing")}
            if sg != expect:
                bad.append(f"{n}:{sg}")
        add(f"网络类 {c['name']} sub 条目", not bad, "" if not bad else "；".join(bad))

    pairs = {p.get("name"): p for p in (readback.get("diffPairs") or [])}
    for p in plan["differential_pairs"]:
        r = pairs.get(p["name"])
        ok = bool(r) and r.get("positiveNet") == p["positive"] and r.get("negativeNet") == p["negative"]
        add(f"差分对 {p['name']}", ok, "" if ok else f"回读={r}")

    return all(c["ok"] for c in checks), checks


# ---------------------------------------------------------------- EDA 执行层
def resolve_cli(explicit: str | None = None) -> str | None:
    cands: list[str] = []
    if explicit:
        cands.append(explicit)
    if os.environ.get("XIANLING_EDA_CLI"):
        cands.append(os.environ["XIANLING_EDA_CLI"])
    for name in ("lceda-pro", "easyeda-pro", "lceda-pro.exe", "easyeda-pro.exe"):
        w = shutil.which(name)
        if w:
            cands.append(w)
    cands += [
        "D:/PCB/嘉立创v4/lceda-pro/lceda-pro.exe",
        "C:/Program Files/lceda-pro/lceda-pro.exe",
        "C:/Program Files/easyeda-pro/easyeda-pro.exe",
    ]
    for c in cands:
        p = Path(c)
        if not p.exists() and p.suffix == "":
            p = p.with_suffix(".exe")
        if p.exists():
            return p.as_posix()
    return None


def parse_envelope(stdout: str) -> dict:
    text = (stdout or "").strip()
    if not text:
        return {"ok": False, "error": {"code": "EMPTY_OUTPUT", "message": "stdout 为空"}}
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and "ok" in obj:
                    return obj
            except json.JSONDecodeError:
                continue
    return {"ok": False, "error": {"code": "UNPARSEABLE", "message": text[:300]}}


def _run(exe: str, args: list[str], timeout: float = 180) -> dict:
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": {"code": "TIMEOUT", "message": f"lceda-pro 超时（{timeout}s）"}}
    env = parse_envelope(proc.stdout)
    if not env.get("ok"):
        env.setdefault("_stderr", (proc.stderr or "")[:400])
    return env


def _invoke(exe: str, session: str, code: str, args: dict, tmpdir: Path, timeout: float = 300) -> dict:
    js = tmpdir / "_xianling_writeback.js"
    js.write_text(code, encoding="utf-8")
    return _run(
        exe,
        ["invoke", "--session", session, "--code-file", js.as_posix(),
         "--args", json.dumps(args, ensure_ascii=False), "--timeout", "180000"],
        timeout=timeout,
    )


_JS_APPLY = r"""
const a = __CLI__.args;
const plan = a.plan;
const MM = 0.0254;
const r6 = v => Math.round(v * 1e6) / 1e6;
const mm = v => r6(v * MM);
const near = (x, y) => typeof x === 'number' && Math.abs(x - y) <= 1e-4;
const errMsg = e => String(e && e.message ? e.message : e);

// ---- 1. 等工程与 PCB 就绪
let info = null;
for (let i = 0; i < 60; i++) {
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && info.uuid) break;
  await new Promise(r => setTimeout(r, 500));
}
if (!info || !info.uuid) throw new Error('等待工程加载超时（30s）');
let pcbs = [];
for (let i = 0; i < 40; i++) {
  pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];
  if (pcbs.length) break;
  await new Promise(r => setTimeout(r, 250));
}
if (!pcbs.length) throw new Error('工程内没有 PCB');
const pcbUuid = pcbs[0].uuid;
const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
await eda.dmt_EditorControl.activateDocument(tabId);
const ready = await eda.dmt_EditorControl.waitForDocumentReady(pcbUuid, 30000);
if (!ready) throw new Error('PCB 文档未就绪');

const diffRuleOf = cfg => {
  const f = cfg.Physics['Differential Pair'].differentialPair.form;
  const dw = Object.keys(f.strokeWidthTables.data)[0];
  const ds = Object.keys(f.diffPairSpacingTables.data)[0];
  return {
    width_mm: f.strokeWidthTables.data[dw].defaultValue,
    gap_mm: f.diffPairSpacingTables.data[ds].defaultValue,
  };
};

// ---- 2. 写前快照（回滚依据）
const readAll = async () => {
  const cur = await eda.pcb_Drc.getCurrentRuleConfiguration();
  const nr = await eda.pcb_Drc.getNetRules();
  const cls = await eda.pcb_Drc.getAllNetClasses();
  const pairs = await eda.pcb_Drc.getAllDifferentialPairs();
  return { cfg: cur, netRules: nr, classes: cls, pairs };
};
const before = await readAll();
const beforeSummary = {
  configName: before.cfg.name,
  trackRules: Object.keys(before.cfg.config.Physics.Track),
  viaRules: Object.keys(before.cfg.config.Physics['Via Size']),
  spacingRules: Object.keys(before.cfg.config.Spacing['Safe Spacing']),
  diffRule: diffRuleOf(before.cfg.config),
  classes: before.classes.map(c => ({ name: c.name, nets: c.nets })),
  diffPairs: before.pairs.map(p => ({ name: p.name, positiveNet: p.positiveNet, negativeNet: p.negativeNet })),
};

let cfgChanged = false, nrChanged = false;
const applied = { rules: [], classes: [], pairs: [], replacedClasses: [], replacedPairs: [] };

const rollback = async () => {
  const rb = { ok: true, steps: [] };
  try {
    const pairsNow = (await eda.pcb_Drc.getAllDifferentialPairs()) || [];
    for (const p of pairsNow) {
      const b = before.pairs.find(x => x.name === p.name);
      if (!b) {
        await eda.pcb_Drc.deleteDifferentialPair(p.name);
        rb.steps.push('删除新建差分对 ' + p.name);
      } else if (applied.replacedPairs.includes(p.name)) {
        await eda.pcb_Drc.deleteDifferentialPair(p.name);
        await eda.pcb_Drc.createDifferentialPair(b.name, b.positiveNet, b.negativeNet);
        rb.steps.push('恢复差分对 ' + b.name);
      }
    }
    const clsNow = (await eda.pcb_Drc.getAllNetClasses()) || [];
    for (const c of clsNow) {
      const b = before.classes.find(x => x.name === c.name);
      if (!b) {
        await eda.pcb_Drc.deleteNetClass(c.name);
        rb.steps.push('删除新建网络类 ' + c.name);
      } else if (applied.replacedClasses.includes(c.name)) {
        await eda.pcb_Drc.deleteNetClass(c.name);
        await eda.pcb_Drc.createNetClass(b.name, b.nets, b.color);
        rb.steps.push('恢复网络类 ' + b.name);
      }
    }
    if (cfgChanged) {
      await eda.pcb_Drc.overwriteCurrentRuleConfiguration(before.cfg.config);
      rb.steps.push('恢复规则配置');
    }
    if (nrChanged) {
      await eda.pcb_Drc.overwriteNetRules(before.netRules);
      rb.steps.push('恢复网络规则');
    }
    await eda.pcb_Document.save();
    rb.steps.push('保存');
  } catch (e) {
    rb.ok = false;
    rb.error = errMsg(e);
  }
  return rb;
};

const verify = (rbk) => {
  const fails = [];
  const rc = plan.rule_config;
  for (const t of rc.track_rules) {
    const r = rbk.trackRules[t.name];
    if (!r) { fails.push('缺少 Track 规则 ' + t.name); continue; }
    if (!near(r.min_mm, mm(t.width_mil)) || !near(r.default_mm, mm(t.width_mil))) fails.push('Track 规则数值不符 ' + t.name);
  }
  for (const v of rc.via_rules) {
    const r = rbk.viaRules[v.name];
    if (!r) { fails.push('缺少 Via Size 规则 ' + v.name); continue; }
    if (!near(r.od_def, mm(v.dia_mil)) || !near(r.id_def, mm(v.hole_mil)) || !near(r.od_min, mm(v.dia_mil)) || !near(r.id_min, mm(v.hole_mil))) fails.push('Via Size 规则数值不符 ' + v.name);
  }
  for (const s of rc.spacing_rules) {
    const r = rbk.spacingRules[s.name];
    if (!r) { fails.push('缺少 Safe Spacing 规则 ' + s.name); continue; }
    if (!near(r.track_track_mm, mm(s.spacing_mil))) fails.push('Safe Spacing 规则数值不符 ' + s.name);
  }
  if (rc.diff_pair_rule) {
    if (!near(rbk.diffRule.width_mm, mm(rc.diff_pair_rule.width_mil)) || !near(rbk.diffRule.gap_mm, mm(rc.diff_pair_rule.gap_mil))) fails.push('差分规则数值不符');
  }
  for (const c of plan.net_classes) {
    const rc2 = (rbk.classes || []).find(x => x.name === c.name);
    if (!rc2) { fails.push('缺少网络类 ' + c.name); continue; }
    const netsA = (rc2.nets || []).slice().sort().join(',');
    const netsB = c.nets.slice().sort().join(',');
    if (netsA !== netsB) fails.push('网络类成员不符 ' + c.name);
    const col = rc2.color || {};
    if (!(col.r === c.color.r && col.g === c.color.g && col.b === c.color.b && col.alpha === c.color.alpha)) fails.push('网络类颜色不符 ' + c.name);
    const e = rbk.netRules[c.name];
    if (!e) { fails.push('netRules 缺少网络类 ' + c.name); continue; }
    const want = { Track: c.track, Via: c.via, Spacing: c.spacing || 'default' };
    if (e.Track !== want.Track || e.Via !== want.Via || e.Spacing !== want.Spacing) fails.push('网络类规则字段不符 ' + c.name);
    for (const n of c.nets) {
      const s = (e.sub || {})[n] || {};
      if (s.Track !== want.Track || s.Via !== want.Via || s.Spacing !== want.Spacing) fails.push('sub 规则字段不符 ' + c.name + '/' + n);
    }
  }
  for (const p of plan.differential_pairs) {
    const r = (rbk.diffPairs || []).find(x => x.name === p.name);
    if (!r) { fails.push('缺少差分对 ' + p.name); continue; }
    if (r.positiveNet !== p.positive || r.negativeNet !== p.negative) fails.push('差分对极性不符 ' + p.name);
  }
  return fails;
};

try {
  // ---- 3. 规则配置：新增 Track / Via Size / Safe Spacing 规则，改写差分规则
  const rc = plan.rule_config;
  const needCfg = rc.track_rules.length || rc.via_rules.length || rc.spacing_rules.length || rc.diff_pair_rule;
  if (needCfg) {
    const cfg = JSON.parse(JSON.stringify(before.cfg.config));
    for (const t of rc.track_rules) {
      const base = before.cfg.config.Physics.Track.copperThickness1oz;
      const clone = JSON.parse(JSON.stringify(base));
      clone.editName = t.name;
      clone.isSetDefault = false;
      const data = {};
      for (const k of Object.keys(base.form.data)) {
        const cur = base.form.data[k];
        const w = mm(t.width_mil);
        data[k] = { minValue: w, defaultValue: w, maxValue: cur.maxValue != null ? Math.max(cur.maxValue, w) : mm(100) };
      }
      clone.form.data = data;
      cfg.Physics.Track[t.name] = clone;
      applied.rules.push({ kind: 'Track', name: t.name, width_mil: t.width_mil });
    }
    for (const v of rc.via_rules) {
      const base = before.cfg.config.Physics['Via Size'].viaSize;
      const clone = JSON.parse(JSON.stringify(base));
      clone.editName = v.name;
      clone.isSetDefault = false;
      const f = clone.form;
      const od = mm(v.dia_mil), id = mm(v.hole_mil);
      f.viaOuterdiameterMin = od;
      f.viaOuterdiameterDefault = od;
      f.viaOuterdiameterMax = Math.max(base.form.viaOuterdiameterMax, od);
      f.viaInnerdiameterMin = id;
      f.viaInnerdiameterDefault = id;
      f.viaInnerdiameterMax = Math.max(base.form.viaInnerdiameterMax, id);
      cfg.Physics['Via Size'][v.name] = clone;
      applied.rules.push({ kind: 'Via Size', name: v.name, hole_mil: v.hole_mil, dia_mil: v.dia_mil });
    }
    for (const s of rc.spacing_rules) {
      const base = before.cfg.config.Spacing['Safe Spacing'].copperThickness1oz;
      const clone = JSON.parse(JSON.stringify(base));
      clone.editName = s.name;
      clone.isSetDefault = false;
      for (const k of Object.keys(clone.tables || {})) {
        const tbl = clone.tables[k];
        if (tbl && tbl.content && tbl.content[0]) tbl.content[0][0] = mm(s.spacing_mil);
      }
      cfg.Spacing['Safe Spacing'][s.name] = clone;
      applied.rules.push({ kind: 'Safe Spacing', name: s.name, spacing_mil: s.spacing_mil });
    }
    if (rc.diff_pair_rule) {
      const f = cfg.Physics['Differential Pair'].differentialPair.form;
      const w = mm(rc.diff_pair_rule.width_mil), g = mm(rc.diff_pair_rule.gap_mil);
      for (const k of Object.keys(f.strokeWidthTables.data)) {
        const cur = f.strokeWidthTables.data[k];
        f.strokeWidthTables.data[k] = { minValue: w, defaultValue: w, maxValue: cur.maxValue != null ? Math.max(cur.maxValue, w) : mm(100) };
      }
      for (const k of Object.keys(f.diffPairSpacingTables.data)) {
        const cur = f.diffPairSpacingTables.data[k];
        f.diffPairSpacingTables.data[k] = { minValue: g, defaultValue: g, maxValue: cur.maxValue != null ? Math.max(cur.maxValue, g) : null };
      }
      applied.rules.push({ kind: 'Differential Pair', name: 'differentialPair', width_mil: rc.diff_pair_rule.width_mil, gap_mil: rc.diff_pair_rule.gap_mil });
    }
    const ow = await eda.pcb_Drc.overwriteCurrentRuleConfiguration(cfg);
    if (!ow) throw new Error('overwriteCurrentRuleConfiguration 返回 false');
    cfgChanged = true;
  }

  // ---- 4. 网络类：同名先删后建（保证幂等），再统一写 netRules
  const existing = (await eda.pcb_Drc.getAllNetClasses()) || [];
  for (const c of plan.net_classes) {
    if (existing.some(x => x.name === c.name)) {
      const okDel = await eda.pcb_Drc.deleteNetClass(c.name);
      if (!okDel) throw new Error('deleteNetClass(' + c.name + ') 返回 false');
      applied.replacedClasses.push(c.name);
    }
    const ok = await eda.pcb_Drc.createNetClass(c.name, c.nets, c.color);
    if (!ok) throw new Error('createNetClass(' + c.name + ') 返回 false');
    applied.classes.push({ name: c.name, nets: c.nets, action: applied.replacedClasses.includes(c.name) ? 'replaced' : 'created' });
  }
  if (plan.net_classes.length) {
    const nr = await eda.pcb_Drc.getNetRules();
    for (const c of plan.net_classes) {
      const e = nr.find(x => x.type === 'netClass' && x.name === c.name);
      if (!e) throw new Error('getNetRules 未找到网络类 ' + c.name);
      const fields = { Track: c.track, 'Via Size': c.via, 'Safe Spacing': c.spacing || 'default' };
      Object.assign(e, fields);
      for (const s of (e.sub || [])) Object.assign(s, fields);
    }
    const owNr = await eda.pcb_Drc.overwriteNetRules(nr);
    if (!owNr) throw new Error('overwriteNetRules 返回 false');
    nrChanged = true;
  }

  // ---- 5. 差分对
  const pairsNow = (await eda.pcb_Drc.getAllDifferentialPairs()) || [];
  for (const p of plan.differential_pairs) {
    const old = pairsNow.find(x => x.name === p.name);
    if (old) {
      if (old.positiveNet === p.positive && old.negativeNet === p.negative) continue;
      const okDel = await eda.pcb_Drc.deleteDifferentialPair(p.name);
      if (!okDel) throw new Error('deleteDifferentialPair(' + p.name + ') 返回 false');
      applied.replacedPairs.push(p.name);
    }
    const ok = await eda.pcb_Drc.createDifferentialPair(p.name, p.positive, p.negative);
    if (!ok) throw new Error('createDifferentialPair(' + p.name + ') 返回 false');
    applied.pairs.push({ name: p.name, positive: p.positive, negative: p.negative });
  }

  // ---- 6. 保存 + 回读 + 校验
  const saved = await eda.pcb_Document.save();
  await new Promise(r => setTimeout(r, 600));
  const cur = await eda.pcb_Drc.getCurrentRuleConfiguration();
  const nr2 = await eda.pcb_Drc.getNetRules();
  const cls2 = (await eda.pcb_Drc.getAllNetClasses()) || [];
  const pairs2 = (await eda.pcb_Drc.getAllDifferentialPairs()) || [];
  const c2 = cur.config;
  const trackRules = {};
  for (const k of Object.keys(c2.Physics.Track)) {
    const d = c2.Physics.Track[k].form.data;
    const k1 = Object.keys(d)[0];
    trackRules[k] = { min_mm: d[k1].minValue, default_mm: d[k1].defaultValue, max_mm: d[k1].maxValue };
  }
  const viaRules = {};
  for (const k of Object.keys(c2.Physics['Via Size'])) {
    const f = c2.Physics['Via Size'][k].form;
    viaRules[k] = {
      od_min: f.viaOuterdiameterMin, od_def: f.viaOuterdiameterDefault, od_max: f.viaOuterdiameterMax,
      id_min: f.viaInnerdiameterMin, id_def: f.viaInnerdiameterDefault, id_max: f.viaInnerdiameterMax,
    };
  }
  const spacingRules = {};
  for (const k of Object.keys(c2.Spacing['Safe Spacing'])) {
    const t = c2.Spacing['Safe Spacing'][k].tables;
    const k1 = Object.keys(t)[0];
    spacingRules[k] = { track_track_mm: t[k1].content[0][0] };
  }
  const netRules = {};
  for (const e of nr2.filter(x => x.type === 'netClass')) {
    const sub = {};
    for (const s of (e.sub || [])) sub[s.name] = { Track: s.Track, Via: s['Via Size'], Spacing: s['Safe Spacing'] };
    netRules[e.name] = { Track: e.Track, Via: e['Via Size'], Spacing: e['Safe Spacing'], sub };
  }
  const readback = {
    configName: cur.name,
    trackRules, viaRules, spacingRules,
    diffRule: diffRuleOf(c2),
    classes: cls2.map(c => ({ name: c.name, nets: c.nets, color: c.color })),
    netRules,
    diffPairs: pairs2.map(p => ({ name: p.name, positiveNet: p.positiveNet, negativeNet: p.negativeNet })),
  };
  const fails = verify(readback);
  if (fails.length) throw new Error('回读校验失败：' + fails.join('；'));

  // ---- 7. 连通 + DRC（信息项，不计入写回成败）
  let drc = { checked: false };
  try {
    await eda.pcb_Document.startCalculatingRatline();
    await new Promise(r => setTimeout(r, 1200));
    const rat = await eda.pcb_Document.getRatlines({ limit: 200 });
    const res = await eda.pcb_Drc.check(true, false, true);
    let leaves = 0;
    const names = [];
    const walk = arr => {
      for (const g of (arr || [])) {
        if (g && g.list && g.list.length) walk(g.list);
        else if (g) { leaves++; if (names.length < 20) names.push(g.ruleName || g.name || g.errorType || 'unknown'); }
      }
    };
    walk(res);
    drc = { checked: true, ratlines: rat ? rat.total : null, violations: leaves, names };
  } catch (e) {
    drc = { checked: false, error: errMsg(e) };
  }

  return { ok: true, saved: !!saved, before: beforeSummary, applied, readback, drc };
} catch (e) {
  const rb = await rollback();
  let readback = null;
  try { readback = null; } catch (_) {}
  return { ok: false, error: errMsg(e), before: beforeSummary, applied, rolledBack: rb.ok, rollback: rb };
}
"""


def apply_writeback(
    plan: dict,
    project: str | Path,
    cli: str | None = None,
    timeout: float = 300,
) -> dict:
    """把计划写回 .eprj3 工程。返回 {ok, error?, before, applied, readback, drc, rolledBack, rollback}。"""
    exe = resolve_cli(cli)
    if not exe:
        raise WritebackError("找不到 lceda-pro 可执行文件，请用 --cli 指定或设置 XIANLING_EDA_CLI")
    proj = Path(project)
    if not proj.is_file():
        raise WritebackError(f"工程文件不存在：{project}")
    if proj.suffix.lower() != ".eprj3":
        raise WritebackError(f"--project 需指向 .eprj3 工程文件，收到：{project}")

    tmpdir = Path(tempfile.mkdtemp(prefix="xianling_wb_"))
    try:
        env = _run(exe, ["open", "--path", proj.as_posix(), "--headless", "true"], timeout=300)
        if not env.get("ok"):
            raise WritebackError(f"打开工程失败：{json.dumps(env, ensure_ascii=False)[:300]}")
        sid = env["value"]["sessionId"]
        try:
            res = _invoke(exe, sid, _JS_APPLY, {"plan": plan}, tmpdir, timeout=timeout)
        finally:
            _run(exe, ["session", "close", sid], timeout=60)
        if not res.get("ok"):
            raise WritebackError(f"写回脚本执行失败：{json.dumps(res, ensure_ascii=False)[:400]}")
        return res["value"]
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def build_report(plan: dict, project: str, result: dict, dry_run: bool = False) -> dict:
    """汇总写回报告（dry-run 时 result 为 None）。"""
    report: dict = {
        "tool": "xianling rule --write-back",
        "schemaVersion": SCHEMA_VERSION,
        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "project": str(project),
        "dryRun": bool(dry_run),
        "plan": plan,
    }
    if dry_run or result is None:
        report["ok"] = True
        return report
    rb = result.get("readback") or {}
    v_ok, checks = verify_readback(plan, rb) if rb else (False, [{"item": "回读数据", "ok": False, "detail": "无回读"}])
    report.update(
        {
            "ok": bool(result.get("ok")) and v_ok,
            "error": result.get("error"),
            "before": result.get("before"),
            "applied": result.get("applied"),
            "rolledBack": result.get("rolledBack", False),
            "rollback": result.get("rollback"),
            "readback": rb or None,
            "verification": {"ok": v_ok, "checks": checks},
            "drc": result.get("drc"),
        }
    )
    return report
