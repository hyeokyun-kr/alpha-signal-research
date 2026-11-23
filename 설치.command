#!/bin/bash
# alpha_signal 실시간 기록 — 이 Mac에 평일 예약 작업을 설치합니다.
# USB를 꽂은 Mac마다 한 번 더블클릭하면 됩니다. 다시 실행해도 안전합니다(덮어씀).
set -e
cd "$(dirname "$0")"
REPO="$PWD"
LABEL="com.hyeokyun.alpha-signal-forward"
STATE="$HOME/Library/Application Support/alpha-signal-forward"
LOGS="$HOME/Library/Logs/alpha-signal-forward"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

echo "== alpha_signal 실시간 기록 설치 =="
echo "저장소: $REPO"

PY=""
for p in /Library/Frameworks/Python.framework/Versions/3.{14,13,12,11,10,9}/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then PY="$p"; fi
  [ -n "$PY" ] && break
done
if [ -z "$PY" ]; then
  echo "FAIL Python 3.9 이상을 찾지 못했습니다. python.org에서 Python 3.11을 설치한 뒤 다시 실행하세요."
  read -r -p "Enter를 누르면 닫힙니다." _; exit 1
fi
echo "Python: $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"

mkdir -p "$STATE" "$LOGS" "$HOME/Library/LaunchAgents"
cat > "$STATE/launch.py" <<EOF
"""launchd entry: run the forward recorder only when the USB drive is mounted."""
import os, subprocess, sys
from datetime import datetime
REPO = '''$REPO'''
if not os.path.isfile(os.path.join(REPO, 'record.py')):
    print(datetime.now().isoformat(timespec='seconds'), 'USB not mounted: skipped', flush=True)
    sys.exit(0)
sys.exit(subprocess.run([sys.executable, 'record.py'], cwd=REPO).returncode)
EOF

"$PY" - "$PY" "$STATE" "$LOGS" "$PLIST" "$LABEL" <<'EOF'
import plistlib, sys, os
py, state, logs, plist, label = sys.argv[1:]
home = os.path.expanduser('~')
plistlib.dump(dict(
    Label=label,
    ProgramArguments=[py, os.path.join(state, 'launch.py')],
    EnvironmentVariables=dict(LANG='ko_KR.UTF-8', PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8',
                              PATH=f'{home}/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin'),
    # Mon-Fri 09:10, 11:10, 13:10, 15:10, 17:10. One record per day; later runs exit at once.
    StartCalendarInterval=[dict(Weekday=d, Hour=h, Minute=10) for d in range(1, 6) for h in (9, 11, 13, 15, 17)],
    ProcessType='Background', WorkingDirectory=home,
    StandardOutPath=os.path.join(logs, 'launchd.out.log'), StandardErrorPath=os.path.join(logs, 'launchd.err.log'),
), open(plist, 'wb'))
EOF

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "예약 작업 등록: 평일 9·11·13·15·17시 10분 (하루 기록 1번)"
echo
echo "== 이 Mac 점검 =="
"$PY" record.py --check || echo "위 FAIL 항목을 해결한 뒤 이 파일을 다시 실행하세요."
echo
echo "지금 한 번 실행합니다. 'USB 접근 허용' 창이 뜨면 허용을 누르세요."
echo "(이 Mac에서 처음이면 가격 자료를 새로 받느라 5분쯤 걸립니다. 로그: $STATE/record.log)"
launchctl kickstart "gui/$(id -u)/$LABEL"
[ "${1:-}" = "--no-wait" ] || read -r -p "Enter를 누르면 닫힙니다." _
