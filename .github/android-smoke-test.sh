#!/bin/bash
# Installs OnHold.apk on the emulator, starts it and checks the app's page is served.
set -x
mkdir -p smoke
adb install -r OnHold.apk || exit 1
adb logcat -c
adb shell am start -n io.github.patschgoo.onhold_android/org.beeware.android.MainActivity
ok=1
for i in $(seq 1 45); do
  sleep 2
  adb forward tcp:8770 tcp:8770 >/dev/null
  if curl -sf http://127.0.0.1:8770/api/state -o smoke/state.json; then ok=0; break; fi
done
sleep 5
adb exec-out screencap -p > smoke/screen.png
adb logcat -d > smoke/logcat.txt
grep -E "python|OnHold|Traceback|Error" smoke/logcat.txt | tail -60
if [ $ok -ne 0 ]; then echo "OnHold did not start"; exit 1; fi
python3 -c "import json; d=json.load(open('smoke/state.json')); assert d['android'] is True, d; print('android app OK')"
