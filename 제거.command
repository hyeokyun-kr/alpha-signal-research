#!/bin/bash
# alpha_signal 실시간 기록 — 이 Mac의 예약 작업만 끕니다. 기록(USB)과 가격 자료는 지우지 않습니다.
LABEL="com.hyeokyun.alpha-signal-forward"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "예약 작업을 껐습니다." || echo "켜져 있지 않았습니다."
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
read -r -p "Enter를 누르면 닫힙니다." _
