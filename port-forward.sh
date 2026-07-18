#!/usr/bin/env bash
# ==============================================================================
# tunnels.sh — Chạy 2 reverse SSH tunnel (autossh) song song, log ra file riêng.
#
# CÁCH DÙNG:
#   chmod +x tunnels.sh
#   ./tunnels.sh start   # khởi động 2 tunnel
#   ./tunnels.sh stop    # dừng 2 tunnel
#   ./tunnels.sh status  # kiểm tra đang chạy hay không
# ==============================================================================

set -euo pipefail

REMOTE_USER="ubuntu"
REMOTE_HOST="13.250.9.139"
# Đường dẫn tuyệt đối — pem tương đối sẽ hỏng nếu chạy script từ thư mục khác.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PEM_KEY="${SCRIPT_DIR}/hackathonai.pem"
LOG_DIR="${SCRIPT_DIR}/logs"
PID_DIR="${SCRIPT_DIR}/pids"

mkdir -p "$LOG_DIR" "$PID_DIR"
chmod 400 "$PEM_KEY" 2>/dev/null || true

# Định nghĩa các tunnel: "port_remote:host_local:port_local_dich:ten_goi_nho"
# PHẢI trỏ 127.0.0.1, KHÔNG dùng 192.168.0.79: WSL2 mirrored networking không
# route được LAN IP tới port do docker publish → VPS nginx 502 → web chết.
TUNNELS=(
  "5000:127.0.0.1:3000:web_backend_end"    # gateway
  "5001:127.0.0.1:8000:ssh_tunnel"         # matching-api (uvicorn)
  "5002:127.0.0.1:3003:extract_agent"      # extract agent
  "5003:127.0.0.1:3002:matching_engine"    # matching engine
  "8443:127.0.0.1:5173:web_front_end"      # frontend (nginx)
)

start() {
  for t in "${TUNNELS[@]}"; do
    IFS=':' read -r rport lhost lport name <<< "$t"
    pidfile="${PID_DIR}/${name}.pid"

    if [[ -f "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
      echo "[skip] $name đang chạy (PID $(cat "$pidfile"))"
      continue
    fi

    echo "[start] $name -> -R ${rport}:${lhost}:${lport}"
    nohup autossh -M 0 -N -R "${rport}:${lhost}:${lport}" \
      "${REMOTE_USER}@${REMOTE_HOST}" -i "$PEM_KEY" \
      -o "ServerAliveInterval 30" -o "ServerAliveCountMax 3" \
      -o "ExitOnForwardFailure yes" \
      > "${LOG_DIR}/${name}.log" 2>&1 &

    echo $! > "$pidfile"
    disown
    # VPS sshd khoá tạm (~1-2 phút) nếu kết nối dồn dập — giãn cách giữa các tunnel.
    sleep 5
  done
  status
}

stop() {
  for t in "${TUNNELS[@]}"; do
    IFS=':' read -r rport lhost lport name <<< "$t"
    pidfile="${PID_DIR}/${name}.pid"
    if [[ -f "$pidfile" ]]; then
      pid="$(cat "$pidfile")"
      if kill -0 "$pid" 2>/dev/null; then
        echo "[stop] $name (PID $pid)"
        kill "$pid" || true
      fi
      rm -f "$pidfile"
    else
      echo "[skip] $name không có pidfile, có thể chưa chạy"
    fi
  done
  # Dọn luôn các tunnel autossh tới VPS này được chạy tay (không có pidfile),
  # tránh chiếm port remote khiến start mới bị ExitOnForwardFailure.
  pkill -f "autossh.*${REMOTE_HOST}" 2>/dev/null || true
}

status() {
  for t in "${TUNNELS[@]}"; do
    IFS=':' read -r rport lhost lport name <<< "$t"
    pidfile="${PID_DIR}/${name}.pid"
    if [[ -f "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
      echo "[up]   $name (PID $(cat "$pidfile")) -> -R ${rport}:${lhost}:${lport}"
    else
      echo "[down] $name"
    fi
  done
}

case "${1:-start}" in
  start)  start ;;
  stop)   stop ;;
  status) status ;;
  *) echo "Dùng: $0 {start|stop|status}"; exit 1 ;;
esac
