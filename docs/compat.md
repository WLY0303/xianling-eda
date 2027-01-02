# 多模型兼容矩阵（W5 / 验收项 A7 · 加分项）

> 目的：证明线灵不依赖某一家模型 —— **同一作品版本 + 同一组样例 + 同一组命令**，换一家模型（换一个宿主会话）跑，输出逐字节可比较。
> 本页只写实测过的；没测的一律标「未测」，不填推测值。

## 1. 怎么测（任何一家模型都照这个来）

在**仓库根目录**、**同一个 commit** 下，由被测模型所在的会话执行：

```bash
# 一条命令：3 个离线案例 + MCP 协议级实测，输出机器可读报告
python scripts/compat_probe.py \
  --label "<模型名> @ <宿主名 版本>" \
  --report docs/evidence/compat-<模型>-<日期>.json

# 没有 EDA 客户端（或不想真写回 555 临时副本）时：
python scripts/compat_probe.py --label "<模型名> @ <宿主名 版本>" \
  --report out/compat-<模型>.json --mcp-no-write
# 只跑 3 个离线案例：
python scripts/compat_probe.py --label "<模型名> @ <宿主名 版本>" --skip-mcp
```

探针内部只做两件事（都已是仓库自带、可单独复现）：

1. `python examples/cases/run_cases.py --report <tmp>/cases.json --out <tmp>/out`
   —— 3 个案例（`case01_basic` / `case02_violation` / `case03_rework`），语义门禁 + 与 `examples/expected/` 逐值比对；
2. `python scripts/mcp_e2e.py --report <tmp>/mcp.json`
   —— 用官方 MCP 客户端 SDK 经 stdio 拉起 `python -m xianling mcp --transport stdio`，走 17 步调用链（含在 555 临时副本上的真实写回与回读）；
   加载的 7 个 tools / 3 个 resources 按 `docs/MCP.md` 的清单断言。

**判定通过（PASS）**：`cases.ok == true`（3/3 案例、40/40 断言）且 `mcp.ok == true`（17/17 步、46/46 断言）。
报告里 `cases.outputsSha256` 是 9 份案例输出 JSON（`case01_basic/{rules,plan,playbook,journal,check}.json`、`case02_violation/{check_thin_vcc,check_decap_far}.json`、`case03_rework/{journal_rework,check_overlap}.json`）按相对路径排序拼接后的 SHA-256：**换模型不改结论，摘要就应完全相同**；摘要变了说明该模型改动了代码或环境不一致，报告不成立。

## 2. 兼容矩阵

| 模型（模型名 + 版本） | 宿主 / 工具 | 日期 | 命令 | 结果 | 输出摘要 `outputsSha256` | 证据 |
|---|---|---|---|---|---|---|
| DeepSeek-V4.1-Flash | WorkBuddy 5.13.2（Windows 11，Python 3.13.14） | 2027-01-02 | `python scripts/compat_probe.py --label "DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2" --report docs/evidence/compat-deepseek-v4.1-flash-2027-01-02.json` | **PASS**：案例 3/3 · 断言 40/40；MCP 17/17 步 · 断言 46/46 | `sha256:30cb5f2128a81a2abc5abc4b778f6038bdfb419af26caac6e04c85b665cb8194` | `docs/evidence/compat-deepseek-v4.1-flash-2027-01-02.json` |
| 其他厂商 / 其他模型（GPT / Claude / Gemini / 通义 / 文心 / 智谱 等） | — | — | 同上（换被测会话执行） | **未测** | — | — |

> 复现性：同一会话内对上述命令跑过两次，两次 `outputsSha256` 相同、统计数字相同（40/40、17/17、46/46）。
> 报告记录的 `git.head` 为 `fff60d4`（W5 提交前一次运行；`dirty: true` 表示当时工作树含 W5 新文件；W5 提交后在同一 commit 上重跑，摘要应仍为上面的值）。

### 诚实的边界（不吹）

- **模型标识来源**：`DeepSeek-V4.1-Flash` 与 `WorkBuddy 5.13.2` 取自本次执行会话的环境（`WORKBUDDY_APP_VERSION=5.13.2` 等）与界面显示，不是模型接入商出具的官方确认；本表记录的是「在标注为该模型 + 宿主的会话里，这份代码跑出了这个结果」。
- **「MCP 协议级实测」≠「图形界面里用自然语言点了一下」**：`scripts/mcp_e2e.py` 走的是真实 MCP 协议（stdio、JSON-RPC、官方客户端 SDK、工具/资源发现与调用、真实 555 临时副本写回 + 回读 + DRC）。本机没有安装 Claude Code / Cursor，**没有在那些客户端里录一条自然语言对话**；`docs/MCP.md` 写了配置方法，配好后同一调用链即可由客户端发起。验收表 A12 按此如实标注。
- **MCP 里只走到了写回**：`apply_rules` 在 555 临时副本上真写回并回读验证；`route` 在 MCP 调用链里只验证到 `dry_run` 预览与门禁（`confirm=true` 但 `dry_run=true` 不落笔），没有在 MCP 通道里真画布落笔（真实落笔闭环证据在 `docs/evidence/route-555-2027-01-01.json`，走的是 CLI）。
- 只有 1 家模型实测；「多模型」目前是**方法 + 探针 + 1 家实测**，其余待补，不预填。

## 3. 新增一家模型时怎么做

1. 在目标模型所在会话里，仓库根目录切到与上表记录相同的 commit（`git checkout <sha>`），确认 `python -m xianling --help` 能出结果（Python ≥3.11，无需第三方包；跑 MCP 段需 `pip install mcp`，无 EDA 客户端则加 `--mcp-no-write`）。
2. 执行 `python scripts/compat_probe.py --label "<模型> @ <宿主> <版本>" --report docs/evidence/compat-<模型>-<日期>.json`。
3. 报告 `ok: true` 且 `outputsSha256` 与本页已有记录一致 → 在第 2 节表格加一行，附证据路径；
   若 `outputsSha256` 不一致或 `ok: false` → **不加行当作通过**，把差异（哪个案例/哪条断言/哪个字段）记进本页「差异记录」并查原因（是模型改了代码，还是环境/依赖不同）。
4. 同一次会话可连跑两次核对摘要稳定，再填表。
