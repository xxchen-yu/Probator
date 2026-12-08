#!/usr/bin/env bash
# 在 WSL 里一键启动 Probator
#   ./start-wsl.sh          启动被测智能体(8000) + 平台(8500)
#   ./start-wsl.sh stop     停止上面两个服务
#   ./start-wsl.sh status   查看状态
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="${PROBATOR_PY:-/home/chenovo/.venvs/probator/bin/python}"
LOG_DIR="$ROOT/.logs"
PID_DIR="$ROOT/.pids"
mkdir -p "$LOG_DIR" "$PID_DIR"

start_one() {           # $1=名字 $2=目录 $3=启动文件 $4=健康检查URL
  local name="$1" dir="$2" entry="$3" url="$4" pid
  if [ -f "$PID_DIR/$name.pid" ]; then
    local old; old="$(cat "$PID_DIR/$name.pid" 2>/dev/null)"
    if [ -n "$old" ] && ps -p "$old" -o args= 2>/dev/null | grep -q "$entry"; then
      echo "  $name 已在运行 (pid $old)"
      return
    fi
    rm -f "$PID_DIR/$name.pid"   # 陈旧的 pid 文件（换会话后 pid 会复用）
  fi
  ( cd "$dir" && nohup "$PY" "$entry" >"$LOG_DIR/$name.log" 2>&1 & echo $! >"$PID_DIR/$name.pid" )
  sleep 2
  pid="$(cat "$PID_DIR/$name.pid" 2>/dev/null)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    echo "  $name 已启动 (pid $pid)  $url"
  else
    echo "  $name 启动失败，看 $LOG_DIR/$name.log"
  fi
}

stop_one() {
  local name="$1"
  if [ -f "$PID_DIR/$name.pid" ]; then
    local pid; pid="$(cat "$PID_DIR/$name.pid")"
    kill "$pid" 2>/dev/null && echo "  $name 已停止 (pid $pid)"
    rm -f "$PID_DIR/$name.pid"
  fi
}

status_one() {
  local name="$1" url="$2" code
  code="$(curl -s -m 3 -o /dev/null -w '%{http_code}' "$url" 2>/dev/null)"
  if [ "$code" = "200" ]; then
    echo "  $name  ✅ 运行中  $url"
  else
    echo "  $name  ❌ 未运行  $url"
  fi
}


check_ports() {         # 平台 config 里第一个校园目标的端口必须和夹具实际端口一致
  "$PY" - "$ROOT" <<'PY'
import json, os, re, sys
root = sys.argv[1]
env = {}
env_path = os.path.join(root, "待测智能体", ".env")
if os.path.exists(env_path):
    for line in open(env_path, encoding="utf-8"):
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
agent_port = env.get("AGENT_PORT", "8000")
try:
    cfg = json.load(open(os.path.join(root, "平台", "config.json"), encoding="utf-8"))
except Exception:
    sys.exit(0)
bad = []
for target in cfg.get("targets") or []:
    # 只核对由本地夹具提供的目标（配置里以 campus- 开头）；
    # 外部项目（8082/8100）本来就该指向别的端口，不能算作不一致。
    if not str(target.get("id") or "").startswith("campus"):
        continue
    url = str(target.get("base_url") or "")
    if "127.0.0.1" in url or "localhost" in url:
        port = re.search(r":(\d+)", url)
        name = target.get("name") or target.get("id")
        if port and port.group(1) != agent_port:
            bad.append((name, port.group(1)))
if bad:
    print("  ⚠ 端口不一致（夹具在 %s）：" % agent_port)
    for name, port in bad:
        print("    - %s 指向 %s，跑测试会全红" % (name, port))
    print("    改 平台/config.json 或 待测智能体/.env 任一处即可")
PY
}

case "${1:-start}" in
  start)
    echo "启动 Probator（解释器：$PY）"
    start_one agent    "$ROOT/待测智能体" "agent_server.py" "http://127.0.0.1:8000/health"
    start_one platform "$ROOT/平台"       "server.py"       "http://127.0.0.1:8500/"
    check_ports
    echo
    echo "  Windows 浏览器打开： http://localhost:8500"
    ;;
  stop)
    echo "停止 Probator"
    stop_one platform
    stop_one agent
    ;;
  status)
    status_one agent "http://127.0.0.1:8000/health"
    status_one platform "http://127.0.0.1:8500/"
    ;;
  *)
    echo "用法: $0 [start|stop|status]"; exit 1
    ;;
esac
