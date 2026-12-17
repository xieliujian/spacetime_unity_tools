#!/bin/bash
set -euo pipefail

# 在当前 macOS 用户下安装下载站 LaunchAgent，开启登录自启与崩溃自动拉起。
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
RUBY_BIN="/usr/bin/ruby"
ROOT_DIR="${DOWNLOAD_ROOT:-/Users/xieliujian/package-downloads}"
PORT="${DOWNLOAD_PORT:-8081}"
BIND_ADDRESS="${DOWNLOAD_BIND:-0.0.0.0}"
MAX_VERSIONS="${DOWNLOAD_MAX_VERSIONS:-10}"
LABEL="${DOWNLOAD_LAUNCHD_LABEL:-com.spacetime.package-download-server}"
PLIST_DIR="$HOME/Library/LaunchAgents"
LOG_DIR="$HOME/Library/Logs/PackageDownloadServer"
PLIST_PATH="$PLIST_DIR/$LABEL.plist"

mkdir -p "$ROOT_DIR/android" "$ROOT_DIR/ios" "$PLIST_DIR" "$LOG_DIR"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$RUBY_BIN</string>
    <string>$SCRIPT_DIR/server.rb</string>
    <string>--root</string>
    <string>$ROOT_DIR</string>
    <string>--bind</string>
    <string>$BIND_ADDRESS</string>
    <string>--port</string>
    <string>$PORT</string>
    <string>--max-versions</string>
    <string>$MAX_VERSIONS</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$SCRIPT_DIR</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/stdout.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/stderr.log</string>
</dict>
</plist>
EOF

plutil -lint "$PLIST_PATH"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST_PATH"
lan_ip="$(ipconfig getifaddr en0 2>/dev/null || true)"
if [ -n "$lan_ip" ]; then
  echo "[download-server] 已启动：http://$lan_ip:$PORT/"
else
  echo "[download-server] 已启动：端口 $PORT"
fi
