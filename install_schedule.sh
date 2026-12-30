#!/bin/sh
# Install (or remove) the weekly sync as a system LaunchDaemon, so it runs Tuesdays 12:15
# even when nobody is logged in. Run it as YOUR user (not with sudo); it asks for your
# password for the few commands that need it.
#
#   ./install_schedule.sh              install / update
#   ./install_schedule.sh --uninstall  remove
set -eu
LABEL=com.local.akamai-docs-sync
PLIST=/Library/LaunchDaemons/$LABEL.plist
DIR=$(cd "$(dirname "$0")" && pwd)
ME=$(id -un)

if [ "$(id -u)" -eq 0 ]; then echo "Run as your normal user, not root/sudo."; exit 1; fi

if [ "${1:-}" = "--uninstall" ]; then
  sudo launchctl bootout system/$LABEL 2>/dev/null || true
  sudo rm -f "$PLIST"
  echo "Removed $LABEL."
  exit 0
fi

[ -x "$DIR/.venv/bin/python" ] || { echo "No .venv here; run: uv sync"; exit 1; }
chmod +x "$DIR/weekly_sync.sh"
mkdir -p "$DIR/logs"

TMP=$(mktemp)
cat > "$TMP" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>UserName</key><string>$ME</string>
  <key>ProgramArguments</key><array><string>$DIR/weekly_sync.sh</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key><dict><key>HOME</key><string>$HOME</string></dict>
  <key>StartCalendarInterval</key>
  <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>12</integer><key>Minute</key><integer>15</integer></dict>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
EOF
plutil -lint "$TMP" >/dev/null
sudo install -o root -g wheel -m 644 "$TMP" "$PLIST"
rm -f "$TMP"
sudo launchctl bootout system/$LABEL 2>/dev/null || true
sudo launchctl bootstrap system "$PLIST"
sudo launchctl enable system/$LABEL
echo "Installed $LABEL: runs every Tuesday at 12:15 as $ME. Logs: $DIR/logs/"
echo "Check:     sudo launchctl print system/$LABEL | head -20"
echo "Test now:  sudo launchctl kickstart system/$LABEL    (runs the full sync, ~1 hour)"
