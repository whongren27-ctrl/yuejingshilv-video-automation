#!/bin/zsh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
export PATH="$HOME/.local/bin:$HOME/Library/Python/3.9/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

PORT=$("$DIR/.venv/bin/python" -c "import socket; s=socket.socket();
for p in (8788, 8789, 8790, 8800):
    try:
        s.bind(('127.0.0.1', p)); s.close(); print(p); break
    except OSError: pass")
echo "=========================================================="
echo "  越境食旅 AI 视频自动化控制台 · 第一版"
echo "  本地地址: http://127.0.0.1:${PORT}"
echo "  提示: 关闭此终端窗口或按 Ctrl+C 即可停止服务（所有镜头状态已实时落盘）"
echo "=========================================================="

(sleep 1.2 && open "http://127.0.0.1:${PORT}") &
exec "$DIR/.venv/bin/python" -m uvicorn app.server:app --host 127.0.0.1 --port "${PORT}"
