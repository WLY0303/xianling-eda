# Cherry Studio（桌面客户端）接入线灵 MCP

> Cherry Studio 是图形界面配置 MCP 的桌面 AI 客户端，适合不写配置文件的使用者/评审。

## 1. 前置
- 已安装 Cherry Studio 桌面版；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 终端里能跑 `python scripts/mcp_launch.py --help`（确认 `python` 可用、装了 mcp）；仓库绝对路径（下文 `D:/xianling-eda`）。

## 2. 添加服务器
路径（不同版本菜单名略有差异）：
**设置 → MCP（或「扩展 → MCP」→「MCP 服务器」）→ 添加 → 添加自定义 MCP 服务器**，填写：

| 字段 | 填什么 |
|---|---|
| 名称 | `xianling` |
| 类型 / 传输 | **STDIO**（本地命令） |
| 命令 | `python`（或绝对 python 路径，见下） |
| 参数 | `D:/xianling-eda/scripts/mcp_launch.py`（一个参数即可） |
| 环境变量 | 留空（启动器自己定位仓库，不需要 cwd/PYTHONPATH） |

- Windows 上 Cherry Studio 是 GUI 进程，`python` 可能不在其 PATH：把「命令」填成绝对路径（终端 `where python` 的结果，用正斜杠）；或者先 `pip install -e ".[mcp]"` 后在仓库全路径已定，直接指到那个解释器。
- 保存后等待状态变为正常，打开服务器详情应能看到 **7 个工具**（`xianling_read_board / classify_nets / rule / apply_rules / plan / check / route`）与 3 个资源；连接失败时先看服务器日志（详情页通常有）。

## 3. 绑定到对话 / Agent 并使用
1. 在 **Agent / 助手** 的编辑页 → MCP / 技能区，把 `xianling` 打开（新版本需要显式绑定给 Agent，未启动的服务器不能绑定）；
2. 新建对话，确认已选支持工具调用的模型（模型名旁有工具/扳手标记），在输入区 `+` 面板里可看到该服务器的资源/提示词；
3. 发送：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

4. 期望：模型依次调用 `xianling_read_board → classify_nets → rule → check`，`check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
5. 写操作默认只预览（`dry_run=true`）；真写回需模型传 `confirm=true` 且 `dry_run=false`，并且只对 `examples/555/project` 的临时副本试。

## 4. 常见问题
| 现象 | 处理 |
|---|---|
| 测试连接失败 | 先在系统终端跑 `python D:/xianling-eda/scripts/mcp_launch.py --help`：能出用法说明说明服务端没问题，多半是 Cherry 里「命令」不是带 mcp 的那个 python |
| 工具列表为空 | 看服务器日志；确认 `mcp` SDK 装在「命令」指向的解释器里：`<那个 python> -c "import mcp"` |
| 模型不用工具 | 换支持函数调用的模型；话里点名「用 xianling_check」 |

## 5. 实测状态（2027-01-02）
- **未实测**：本机未安装 Cherry Studio；本页步骤按 Cherry Studio 官方文档（设置 → MCP → 添加服务器，字段：名称 / 类型 STDIO / 命令 / 参数 / 环境变量）编写，菜单名随版本有差异。
- 服务端链路本身已验证：`scripts/mcp_e2e.py`（17 步 / 46 断言）与 `scripts/mcp_launch.py --help`。

## 参考
- Cherry Studio MCP 文档：<https://docs.cherry-ai.com/advanced-basic/mcp/install>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
