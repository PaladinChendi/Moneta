# AGENTS.md

给在本仓库里改代码的 agent 看的工作说明。项目介绍见 README.md；SKILL.md 是给**使用**财报工具的模型看的，不是开发说明。

## 环境

所有依赖装在项目内的 `.venv`（可编辑安装，改 `.py` 立即生效），不要往系统 Python 或别的环境里装：

```bash
scripts/setup.sh --dev     # 建 .venv 并安装运行 + 测试 + 静态检查依赖；可重复运行
```

- 改了 `pyproject.toml`（依赖或命令入口）后重新运行一次。`bin/fins`、`bin/fins-mcp` 启动时也会自动检测并同步，但不会装 `--dev` 依赖。
- 一律用 `.venv/bin/python` 等完整路径运行，不要依赖 PATH 里的 `python` / `fins`。

## 常用命令

```bash
.venv/bin/python -m pytest tests -q                 # 全程离线
.venv/bin/pyright --pythonpath .venv/bin/python     # 静态检查
bin/fins schema                                     # 工具 CLI（skill 通道）
bin/fins-mcp                                        # MCP server（stdio）
.venv/bin/python utils/admin.py --help              # 运维摄取命令行，不暴露给模型
```

## 约定

- `dayu/` 下每个文件与源仓库 `~/dayu-agent` **同路径**，便于逐文件 diff 与同步上游；不要在 `dayu/` 里新建源仓库没有的文件。skill 独有的适配代码放 `fins/`。
- 改了 `dayu/` 里与源仓库不同的文件，在 README「与源仓库内容有差异的文件」表里登记原因。
- `fins` 命令与 MCP server 的 stdout 只承载工具信封 / 协议帧，日志一律写 stderr。
- MCP server 是宿主拉起的长驻进程，改代码后要在宿主里重启它才生效（Claude Code：`/mcp` 重连或开新会话）。
