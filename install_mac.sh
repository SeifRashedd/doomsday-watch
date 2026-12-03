#!/bin/bash
# Installs the VOX watcher on this Mac: runs every 15 minutes in the background (launchd).
set -e
cd "$(dirname "$0")"
DIR="$(pwd)"
LABEL="com.doomsday.vox-watch"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

echo "== Setting up Python environment =="
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt

if [ ! -f telegram.txt ]; then
  read -r -p "Paste the Telegram bot token (from BotFather): " T
  printf "TOKEN=%s\nCHAT_ID=-5375423247\n" "$T" > telegram.txt
fi
if [ ! -f greenapi.txt ]; then
  read -r -p "Paste the GREEN-API apiTokenInstance (or press Enter to skip WhatsApp): " G
  if [ -n "$G" ]; then
    printf "ID=710722822260\nTOKEN=%s\nCHAT=120363416562467737@g.us\nURL=https://7107.api.greenapi.com\n" "$G" > greenapi.txt
  fi
fi
chmod 600 telegram.txt greenapi.txt 2>/dev/null || true

echo "== Testing VOX from this Mac (nothing is sent) =="
SITES=vox .venv/bin/python doomsday_watch.py --dry-run || true

echo "== Installing background job (every 15 minutes) =="
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$DIR/.venv/bin/python</string><string>$DIR/doomsday_watch.py</string>
  </array>
  <key>EnvironmentVariables</key><dict><key>SITES</key><string>vox</string></dict>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>StartInterval</key><integer>900</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$DIR/log.txt</string>
  <key>StandardErrorPath</key><string>$DIR/log.txt</string>
</dict></plist>
EOF
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo ""
echo "Done. VOX is checked every 15 minutes while the Mac is awake."
echo "Log: $DIR/log.txt    To stop it later: ./uninstall_mac.sh"
