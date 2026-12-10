#!/bin/sh
# Portfolio screenshots at 1440x900 from the running stack (docker compose up + python -m tools.demo_data).
# Uses the local Google Chrome in headless mode. Output: portfolio-upload/ and docs/.
set -e
cd "$(dirname "$0")/.."
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
BASE=${BASE:-http://localhost:8010}
mkdir -p portfolio-upload docs
shot() {  # name, url, height
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=1 \
    --window-size=1440,${3:-900} --virtual-time-budget=6000 --screenshot="$PWD/$1" "$BASE/$2" 2>/dev/null
  echo "$1"
}
LEAD_BOOKED=${LEAD_BOOKED:-16}
LEAD_CAUGHT=${LEAD_CAUGHT:-15}
shot portfolio-upload/1-pipeline.png        "?theme=light#/"
shot portfolio-upload/2-caught-false-claim.png "?theme=light#/lead/$LEAD_CAUGHT"
shot portfolio-upload/3-booked-lead.png     "?theme=light#/lead/$LEAD_BOOKED"
shot portfolio-upload/4-measured-results.png "?theme=light#/results"
shot portfolio-upload/5-calendar.png        "?theme=light#/calendar?week=1"
shot portfolio-upload/6-pipeline-dark.png   "?theme=dark#/"
shot docs/lead-page-full.png                "?theme=light#/lead/$LEAD_BOOKED" 2600
