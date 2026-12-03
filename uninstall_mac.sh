#!/bin/bash
# Stops and removes the VOX background job.
PLIST="$HOME/Library/LaunchAgents/com.doomsday.vox-watch.plist"
launchctl unload "$PLIST" 2>/dev/null || true
rm -f "$PLIST"
echo "VOX watcher stopped and removed."
