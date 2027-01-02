#!/usr/bin/env python3
"""用 schemas/ 下的 JSON Schema 校验 examples/ 里的真实样本。

用法：
    python scripts/validate_samples.py
    python scripts/validate_samples.py examples/555/board.json examples/555/netlist.json

依赖：jsonschema（仅校验用，不是运行时依赖）。缺失时提示安装命令并退出 2。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (样本文件, 对应 schema)
CASES = [
    ("examples/board.json", "schemas/board.schema.json"),
    ("examples/netlist.json", "schemas/netlist.schema.json"),
    ("examples/555/board.json", "schemas/board.schema.json"),
    ("examples/555/netlist.json", "schemas/netlist.schema.json"),
    ("examples/usbhub/board.json", "schemas/board.schema.json"),
    ("examples/plan.json", "schemas/plan.schema.json"),
    ("examples/playbook.json", "schemas/playbook.schema.json"),
    ("examples/usbhub/plan.json", "schemas/plan.schema.json"),
    ("examples/usbhub/playbook.json", "schemas/playbook.schema.json"),
    ("examples/555/plan.json", "schemas/plan.schema.json"),
    ("examples/555/playbook.json", "schemas/playbook.schema.json"),
    ("examples/555/journal.json", "schemas/journal.schema.json"),
    ("examples/555/check.json", "schemas/check.schema.json"),
    # W5 案例预期（反例也必须是合法 check 文档）
    ("examples/expected/case02_violation/check_thin_vcc.json", "schemas/check.schema.json"),
    ("examples/expected/case02_violation/check_decap_far.json", "schemas/check.schema.json"),
    ("examples/expected/case03_rework/check_overlap.json", "schemas/check.schema.json"),
]


def schema_for(path: str) -> str:
    name = Path(path).name
    if name in ("board.json",):
        return "schemas/board.schema.json"
    if name in ("netlist.json",):
        return "schemas/netlist.schema.json"
    if name in ("rules.json",):
        return "schemas/rules.schema.json"
    if name == "plan.json":
        return "schemas/plan.schema.json"
    if name == "playbook.json":
        return "schemas/playbook.schema.json"
    if name in ("journal.json",):
        return "schemas/journal.schema.json"
    if name in ("check.json",):
        return "schemas/check.schema.json"
    raise SystemExit(f"无法为 {path} 推断 schema")


def main() -> int:
    try:
        import jsonschema  # type: ignore
    except Exception:
        print("缺少依赖 jsonschema：python -m pip install jsonschema", file=sys.stderr)
        return 2

    cases = CASES
    if len(sys.argv) > 1:
        cases = [(p, schema_for(p)) for p in sys.argv[1:]]

    failed = 0
    for doc_path, schema_path in cases:
        doc_file = ROOT / doc_path
        schema_file = ROOT / schema_path
        if not doc_file.exists():
            print(f"SKIP {doc_path}（文件不存在）")
            continue
        schema = json.loads(schema_file.read_text(encoding="utf-8"))
        doc = json.loads(doc_file.read_text(encoding="utf-8"))
        try:
            jsonschema.validate(doc, schema)
            print(f"OK   {doc_path}  <-  {schema_path}")
        except jsonschema.ValidationError as e:
            failed += 1
            print(f"FAIL {doc_path}  <-  {schema_path}")
            print(f"     {e.message[:200]}")
            print(f"     path: {'/'.join(map(str, e.absolute_path)) or '(root)'}")

    print(f"\n{len(cases) - failed}/{len(cases)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
