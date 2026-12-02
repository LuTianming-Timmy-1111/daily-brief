#!/bin/bash
# cron 入口：进入项目目录运行 brief.py，输出和退出码都追加到 logs/brief.log
cd "$(dirname "$0")" || exit 1
mkdir -p logs
python3 brief.py "$@" >> logs/brief.log 2>&1
code=$?
echo "[$(date '+%Y-%m-%d %H:%M:%S')] exit=$code" >> logs/brief.log
exit $code
