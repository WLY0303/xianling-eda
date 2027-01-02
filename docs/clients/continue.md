# Continue（VS Code / JetBrains 扩展）接入线灵 MCP

> Continue 的 MCP 配置在 `~/.continue/config.yaml`（旧版为 `config.json`）的 `mcpServers` 列表里，是**用户级**配置。

## 1. 前置
- VS Code（或 JetBrains IDE）已安装 Continue 扩展，并配置了支持工具调用的模型；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 仓库绝对路径（下文用 `D:/xianling-eda` 示意）。

## 2. 配置 `~/.continue/config.yaml`
在文件里加入（没有 `mcpServers` 段就新起一段，注意 YAML 缩进用空格）：

```yaml
mcpServers:
  - name: xianling
    type: stdio
    command: python
    args:
      - D:/xianling-eda/scripts/mcp_launch.py
```

- 若 Windows 上 Continue 进程找不到 `python`，`command` 写绝对 python 路径（`where python`，正斜杠）；
- 需要环境变量时加 `env:` 映射（本服务用启动器时不需要）；
- 字段名（`name / type / command / args`）随 Continue 版本可能略有差异：以 Continue 当前文档的 `mcpServers` 章节为准；核心就是 **command + args 两个字段** 指向同一个启动器。

> 旧版 `config.json` 用户：可在 Continue 的 MCP 配置界面里添加同样的 command/args，或按官方迁移提示升级到 `config.yaml`。

## 3. 启用与使用
1. 保存 `config.yaml` 后重载 Continue 窗口（命令面板 `Continue: Reload` 或重开窗口）；
2. 打开 Continue 侧栏，切到 **Agent** 模式 → 工具/MCP 区域应看到 `xianling` 的 7 个工具；
3. 发送：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

4. 期望：`xianling_read_board → classify_nets → rule → check`，`check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`（12mil < 31mil）、fix「加宽到 ≥31mil」。
5. 写操作默认只预览；真写回需 `confirm=true` 且 `dry_run=false`，只对 555 临时副本试。

## 4. 排查
- 没看到工具：确认 YAML 缩进合法（`python -c "import yaml,sys; yaml.safe_load(open(sys.argv[1],encoding='utf-8'))" ~/.continue/config.yaml` 可查语法）；
- 服务器起不来：终端跑 `python scripts/mcp_launch.py --help` 自检，再检查 python 路径；
- 工具存在但模型不用：话里点名「用 xianling_check」。

## 5. 实测状态（2027-01-02）
- **未实测**：本机未安装 Continue 扩展；本页 YAML 结构按 Continue `mcpServers`（`name/type/command/args`）编写，具体字段以你所用版本的 Continue 文档/界面为准（若不认 `type: stdio`，删掉它重试）。
- 想先验证命令能拉起服务：`python scripts/mcp_launch.py --help`。

## 参考
- Continue 官方文档（MCP / `config.yaml` 章节）：以 <https://docs.continue.dev> 当前版本为准
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
