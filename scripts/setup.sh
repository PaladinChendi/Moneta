#!/bin/sh
# 建立 / 同步项目内的虚拟环境 .venv（可编辑安装，可重复运行）。
#
#   scripts/setup.sh              安装运行依赖
#   scripts/setup.sh --dev        另装测试与静态检查工具（pytest、pyright、ruff）
#   scripts/setup.sh --if-stale   环境已就绪则立即返回；供 bin/fins、bin/fins-mcp 每次启动时调用
#
# 一切都在项目目录内：不改 PATH、不在项目外建链接，删掉项目目录即干净卸载。
# 输出全部写 stderr：bin/* 自动 setup 时，stdout 必须留给工具信封与 MCP 协议帧。
#
# 环境变量：MONETA_PYTHON 指定建 venv 用的解释器（默认按 python3、python3.13/12/11 顺序找 >= 3.11 的）。

set -eu
exec 1>&2

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
VENV="$ROOT/.venv"
STAMP="$VENV/.setup-stamp"
LOCK="$ROOT/.venv.lock"

MODE=install
EXTRAS=""
for arg in "$@"; do
    case "$arg" in
        --if-stale) MODE=if-stale ;;
        --dev) EXTRAS="[test,dev]" ;;
        -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "setup.sh: 未知参数 $arg" ; exit 2 ;;
    esac
done

# 就绪 = 两个命令都在，且 setup 之后 pyproject.toml（依赖与命令入口）没再改过。
# 源码改动不影响就绪：可编辑安装直接读项目里的 .py。
is_ready() {
    [ -x "$VENV/bin/fins" ] && [ -x "$VENV/bin/fins-mcp" ] && [ -f "$STAMP" ] \
        && [ ! "$ROOT/pyproject.toml" -nt "$STAMP" ]
}

if [ "$MODE" = if-stale ] && is_ready; then
    exit 0
fi

# 宿主可能同时拉起 skill 与 MCP server，用 mkdir 做互斥锁（macOS 没有 flock），避免两个 pip 同时装。
waited=0
until mkdir "$LOCK" 2>/dev/null; do
    if [ "$waited" -ge 1800 ]; then
        echo "setup.sh: 等待其他安装进程超过 30 分钟。若确认没有安装在进行，删除 $LOCK 后重试。"
        exit 1
    fi
    [ "$waited" -eq 0 ] && echo "setup.sh: 另一个进程正在安装依赖，等待其完成……"
    sleep 2
    waited=$((waited + 2))
done
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM

# 拿到锁后再判一次：等待期间别的进程可能已经装好了。
if [ "$MODE" = if-stale ] && is_ready; then
    exit 0
fi

python_ok() {
    "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null
}

if [ ! -x "$VENV/bin/python" ]; then
    PY=""
    for candidate in ${MONETA_PYTHON:-} python3 python3.13 python3.12 python3.11; do
        if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then
            PY=$candidate
            break
        fi
    done
    if [ -z "$PY" ]; then
        echo "setup.sh: 找不到 Python >= 3.11。安装后重试，或用 MONETA_PYTHON=/path/to/python 指定。"
        exit 1
    fi
    echo "setup.sh: 用 $(command -v "$PY") 创建 $VENV"
    "$PY" -m venv "$VENV"
fi

echo "setup.sh: 安装依赖（首次需下载 docling / torch，可能要几分钟到十几分钟）……"
"$VENV/bin/python" -m pip install --disable-pip-version-check -e "$ROOT$EXTRAS"
touch "$STAMP"

echo "setup.sh: 完成。"
echo "  skill 命令：$ROOT/bin/fins"
echo "  MCP server：$ROOT/bin/fins-mcp"
echo "  接入 Claude Code：claude mcp add fins -- $ROOT/bin/fins-mcp"
