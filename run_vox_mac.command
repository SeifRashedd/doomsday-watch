#!/bin/bash
cd "$(dirname "$0")"
export SITES=vox
python3 -m pip install -q -r requirements.txt
python3 doomsday_watch.py --loop 15
