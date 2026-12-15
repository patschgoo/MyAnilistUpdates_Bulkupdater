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

# Layout, dark mode and Back (restarts the app a few times, then leaves it running again)
python3 .github/android-ui-test.py || exit 1
adb shell am start -n io.github.patschgoo.onhold_android/org.beeware.android.MainActivity
for i in $(seq 1 30); do
  sleep 2
  adb forward tcp:8770 tcp:8770 >/dev/null
  curl -sf http://127.0.0.1:8770/api/state -o /dev/null && break
done

# Update button: a PR build is version "dev", so it downloads the latest release's APK
# and hands it to Android's PackageInstaller. Installed by adb, so Android asks once:
# check that its confirm screen shows up and nothing crashed.
if [ "$GITHUB_EVENT_NAME" = "pull_request" ]; then
  adb shell appops set io.github.patschgoo.onhold_android REQUEST_INSTALL_PACKAGES allow
  curl -sf -X POST -H "Content-Type: application/json" -d '{}' http://127.0.0.1:8770/api/update
  for i in $(seq 1 90); do
    sleep 2
    curl -sf http://127.0.0.1:8770/api/job -o smoke/job.json || break
    python3 -c "import json,sys; sys.exit(0 if json.load(open('smoke/job.json'))['running'] else 1)" || break
  done
  cat smoke/job.json; echo
  sleep 8
  adb exec-out screencap -p > smoke/update.png
  adb logcat -d > smoke/logcat-update.txt
  grep -E "OnHold update|Traceback|FATAL|AndroidRuntime" smoke/logcat-update.txt | tail -40
  python3 -c "import json; e=json.load(open('smoke/job.json'))['error']; assert not e, e"
  if grep -q "FATAL EXCEPTION" smoke/logcat-update.txt; then echo "App crashed during update"; exit 1; fi
  # Either Android installed it straight away (the app closes, version changes)
  # or it shows its confirm screen because adb did the first install.
  adb shell dumpsys package io.github.patschgoo.onhold_android | grep -E "versionName|installerPackageName"
  if adb shell dumpsys package io.github.patschgoo.onhold_android | grep -q "versionName=0.0.1"; then
    adb shell dumpsys activity activities | grep -iE "packageinstaller|ResumedActivity" | head -5
    adb shell dumpsys activity activities | grep -qi "packageinstaller" || { echo "Not installed and no confirm screen"; exit 1; }
    echo "confirm screen shown"
  else
    echo "installed without asking"
  fi
  echo "android update OK"
fi
