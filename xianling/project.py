"""线灵 · 已有工程接续：工程定位 + 工程内找板（板名 → 原理图 / PCB 文档）+ 选板规则。

面向「用户已经在嘉立创EDA 里建好工程」的场景（W4.5 · 已有工程）：
    工程目录 / .eprj3 / .eprj2  ──locate_project──▶  工程文件
    JS_BOARDS 读工程树（板子 / 原理图 / PCB 文档 / 当前聚焦板）──normalize_listing──▶ 可判定结构
    select_board(board=..., pcb=...)  ──▶  唯一的 {board, schematic, pcb} 目标板

选板规则（不默默挑第一块）：
1. 同时给 --board 与 --pcb：两者必须指向同一块板；
2. 只给 --board：按板名精确匹配，否则唯一子串匹配；
3. 只给 --pcb：按 PCB 文档名精确 / 唯一子串匹配，再反查所属板；
4. 都不给：优先「当前聚焦的板」（用户正在看的 PCB，`getCurrentPcbInfo`）；
   没有聚焦板时，工程里只有一块板才直接用它；多块板又无聚焦 → 报错并列出候选板。

数据来源均为只读 API：`dmt_Project.getCurrentProjectInfo` / `dmt_Pcb.getAllPcbsInfo` /
`dmt_Pcb.getCurrentPcbInfo` / `dmt_Board.getCurrentBoardInfo`（见 docs/cli-notes.md §17）。
"""
from __future__ import annotations

from pathlib import Path

PROJECT_SUFFIXES = (".eprj3", ".eprj2")
BOARDS_SCHEMA = "boards/0.1"


class ProjectError(RuntimeError):
    """工程定位 / 选板失败（参数问题，CLI 退出码 2）。"""


def locate_project(target: str) -> str:
    """把「工程文件 / 工程目录 / 上层目录」归一成唯一的工程文件路径。"""
    if not target or not str(target).strip():
        raise ProjectError("缺少工程路径")
    p = Path(str(target).strip().strip('"')).expanduser()
    if p.is_file():
        if p.suffix.lower() not in PROJECT_SUFFIXES:
            raise ProjectError(f"{p.name} 不是工程文件（支持 {' / '.join(PROJECT_SUFFIXES)}）")
        return p.as_posix()
    if p.is_dir():
        found = sorted(q for q in p.iterdir() if q.is_file() and q.suffix.lower() in PROJECT_SUFFIXES)
        if not found:
            # 允许再往下找一层（工程常放在同名子目录里）
            for sub in sorted(x for x in p.iterdir() if x.is_dir()):
                found += sorted(q for q in sub.iterdir() if q.is_file() and q.suffix.lower() in PROJECT_SUFFIXES)
        if len(found) == 1:
            return found[0].as_posix()
        if not found:
            raise ProjectError(f"目录里没有工程文件（{' / '.join(PROJECT_SUFFIXES)}）：{p.as_posix()}")
        raise ProjectError("目录里有多个工程文件，请指定具体文件：" + " / ".join(q.name for q in found))
    raise ProjectError(f"工程路径不存在：{p.as_posix()}")


def normalize_listing(raw: dict | None) -> dict:
    """把 JS_BOARDS 的返回整理成稳定结构（缺失字段补空，不猜值）。"""
    raw = raw if isinstance(raw, dict) else {}
    proj = raw.get("project") if isinstance(raw.get("project"), dict) else {}
    pcbs = []
    for p in raw.get("pcbs") or []:
        if isinstance(p, dict) and p.get("uuid"):
            pcbs.append({"name": str(p.get("name") or ""), "uuid": str(p.get("uuid")), "board": str(p.get("board") or "")})
    boards = []
    seen_pcb = set()
    for b in raw.get("boards") or []:
        if not isinstance(b, dict):
            continue
        pcb = b.get("pcb") if isinstance(b.get("pcb"), dict) else None
        pcb_e = {"name": str(pcb.get("name") or ""), "uuid": str(pcb.get("uuid"))} if pcb and pcb.get("uuid") else None
        sch = b.get("schematic") if isinstance(b.get("schematic"), dict) else None
        sch_e = None
        if sch and sch.get("uuid"):
            pages = []
            for pg in sch.get("pages") or []:
                if isinstance(pg, dict) and pg.get("uuid"):
                    pages.append({"uuid": str(pg["uuid"]), "name": str(pg.get("name") or "")})
            sch_e = {"name": str(sch.get("name") or ""), "uuid": str(sch["uuid"]), "pages": pages}
        name = str(b.get("board") or "").strip()
        if not name and not pcb_e:
            continue
        if pcb_e and pcb_e["uuid"] in seen_pcb:
            continue
        if pcb_e:
            seen_pcb.add(pcb_e["uuid"])
        boards.append({"board": name, "boardUuid": str(b.get("boardUuid") or ""), "schematic": sch_e, "pcb": pcb_e})
    # 工程树条目没挂 PCB 时，按 getAllPcbsInfo 的 parentBoardName 回填（只回填同名板，不猜）
    for p in pcbs:
        if p["uuid"] in seen_pcb:
            continue
        for b in boards:
            if not b["pcb"] and _cf(b.get("board")) and _cf(b.get("board")) == _cf(p["board"]):
                b["pcb"] = {"name": p["name"], "uuid": p["uuid"]}
                seen_pcb.add(p["uuid"])
                break
    # 游离 PCB（没挂到任何板）只留在 pcbs 里，不冒充板子
    cur_pcb = raw.get("currentPcb") if isinstance(raw.get("currentPcb"), dict) else None
    cur_pcb_e = {"name": str(cur_pcb.get("name") or ""), "uuid": str(cur_pcb.get("uuid")), "board": str(cur_pcb.get("board") or "")} \
        if cur_pcb and cur_pcb.get("uuid") else None
    cur_board = raw.get("currentBoard") if isinstance(raw.get("currentBoard"), dict) else None
    cur_board_e = {"board": str(cur_board.get("board") or ""), "boardUuid": str(cur_board.get("boardUuid") or "")} \
        if cur_board and (cur_board.get("board") or cur_board.get("boardUuid")) else None
    # 工程树的板条目本身不带 uuid；当前聚焦板可从 getCurrentBoardInfo 补上（其余板保持空，不猜）
    if cur_board_e and cur_board_e["boardUuid"]:
        for b in boards:
            if not b["boardUuid"] and _cf(b.get("board")) == _cf(cur_board_e["board"]):
                b["boardUuid"] = cur_board_e["boardUuid"]
    return {
        "schemaVersion": BOARDS_SCHEMA,
        "project": {"name": str(proj.get("name") or ""), "friendlyName": str(proj.get("friendlyName") or proj.get("name") or ""),
                    "uuid": str(proj.get("uuid") or "")},
        "boards": boards,
        "pcbs": pcbs,
        "currentPcb": cur_pcb_e,
        "currentBoard": cur_board_e,
    }


def _cf(s) -> str:
    return str(s or "").strip().casefold()


def _candidates(boards: list[dict]) -> str:
    lines = []
    for b in boards:
        pcb = b.get("pcb") or {}
        sch = b.get("schematic") or {}
        pages = len(sch.get("pages") or [])
        lines.append(f"  - 板「{b.get('board') or '?'}」 → PCB「{pcb.get('name') or '（无 PCB）'}」"
                     f" / 原理图「{sch.get('name') or '（无）'}」({pages} 页)")
    return "\n".join(lines)


def _match(items: list[dict], key: str, field: str, what: str) -> dict:
    k = _cf(key)
    exact = [it for it in items if _cf(it.get(field)) == k]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ProjectError(f"{what} {key!r} 精确匹配到多块：{[it.get(field) for it in exact]}")
    part = [it for it in items if k and k in _cf(it.get(field))]
    if len(part) == 1:
        return part[0]
    names = [it.get(field) for it in items]
    if not part:
        raise ProjectError(f"工程内没有{what} {key!r}，可选：{names}")
    raise ProjectError(f"{what} {key!r} 不唯一，匹配到：{[it.get(field) for it in part]}；请写全名")


def select_board(listing: dict, board: str | None = None, pcb: str | None = None) -> dict:
    """按规则选出唯一目标板；返回 {board, boardUuid, schematic, pcb, how}。"""
    boards = listing.get("boards") or []
    pcbs = listing.get("pcbs") or []
    if not boards:
        raise ProjectError("工程里没有板子（确认工程已建好板子、PCB 文档已创建；或工程树尚未加载完）")

    def _find_board_by_pcb(uuid: str) -> dict | None:
        for b in boards:
            if (b.get("pcb") or {}).get("uuid") == uuid:
                return b
        return None

    how = ""
    chosen: dict | None = None
    if board and pcb:
        b = _match(boards, board, "board", "板子")
        p = _match(pcbs, pcb, "name", "PCB")
        if not b.get("pcb") or b["pcb"]["uuid"] != p["uuid"]:
            raise ProjectError(f"板「{b.get('board')}」对应的 PCB 是「{(b.get('pcb') or {}).get('name')}」，"
                               f"不是「{p.get('name')}」；--board 与 --pcb 指向的不是同一块板")
        chosen, how = b, "board+pcb"
    elif board:
        chosen, how = _match(boards, board, "board", "板子"), "board"
    elif pcb:
        hit = None
        # 先按 PCB 文档名找；找不到时允许用所属板名当 --pcb 的容错不做（避免歧义）
        p = _match(pcbs, pcb, "name", "PCB")
        hit = _find_board_by_pcb(p["uuid"])
        if hit is None:
            raise ProjectError(f"PCB「{p.get('name')}」没有挂到任何板子上（游离 PCB），无法确定目标板")
        chosen, how = hit, "pcb"
    else:
        cur = listing.get("currentPcb") or {}
        if cur.get("uuid"):
            hit = _find_board_by_pcb(cur["uuid"])
            if hit is not None:
                chosen, how = hit, "active"
        if chosen is None and len(boards) == 1:
            chosen, how = boards[0], "only"
        if chosen is None:
            raise ProjectError("工程里有多块板，不能默默挑第一块；请用 --board <板名> 或 --pcb <PCB 名> 指定：\n"
                               + _candidates(boards))

    if not chosen.get("pcb") or not chosen["pcb"].get("uuid"):
        raise ProjectError(f"板「{chosen.get('board')}」还没有 PCB 文档（先在 EDA 里给它建 PCB，或从原理图更新 PCB）；"
                           f"当前工程板子：\n{_candidates(boards)}")
    return {
        "board": chosen.get("board") or "",
        "boardUuid": chosen.get("boardUuid") or "",
        "schematic": chosen.get("schematic"),
        "pcb": chosen["pcb"],
        "how": how,
    }


def listing_text(listing: dict, chosen: dict | None = None) -> str:
    """人类可读的找板清单（给 `xianling boards` 打印）。"""
    proj = listing.get("project") or {}
    cur_uuid = (listing.get("currentPcb") or {}).get("uuid")
    out = [f"project: {proj.get('friendlyName') or proj.get('name') or '?'}  uuid={proj.get('uuid') or '?'}"]
    out.append(f"boards: {len(listing.get('boards') or [])}")
    for b in listing.get("boards") or []:
        pcb = b.get("pcb") or {}
        sch = b.get("schematic") or {}
        pages = "、".join(p.get("name") or "?" for p in (sch.get("pages") or []))
        mark = "  [当前聚焦]" if pcb.get("uuid") and pcb.get("uuid") == cur_uuid else ""
        if chosen and pcb.get("uuid") == (chosen.get("pcb") or {}).get("uuid"):
            mark += "  ← 本次目标"
        out.append(f"  - 板「{b.get('board') or '?'}」 → PCB「{pcb.get('name') or '（无 PCB）'}」"
                   f" / 原理图「{sch.get('name') or '（无）'}」({len(sch.get('pages') or [])} 页：{pages or '-'}){mark}")
    if chosen:
        out.append(f"selected: 板「{chosen['board']}」 → PCB「{chosen['pcb']['name']}」 (依据: {chosen.get('how')})")
    return "\n".join(out)
