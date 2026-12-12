#!/usr/bin/env bash
# Phase5/demo/demo.sh — the live part of the recorded demo, on one screen.
#
#   Phase5/demo/demo.sh          start: the real trader seat against a local week-10
#                           venue. Top: its log. Middle: the P&L / position /
#                           risk panel. Bottom: a prompt for the commands below.
#   Phase5/demo/demo.sh replay   the same screen, but the bot trades the real Dec 3
#                           market (main venue tape, 13:10-14:26, 5x speed). A
#                           replay ignores orders, so nothing new fills.
#   Phase5/demo/demo.sh kill     trip the kill switch by hand, and flatten
#   Phase5/demo/demo.sh release  release it
#   Phase5/demo/demo.sh dec3     the real Dec 3 log: a risk guard firing at 14:06:49
#   Phase5/demo/demo.sh results  the Dec 3 numbers, from Phase5/results/finale_dec3.txt
#   Phase5/demo/demo.sh model    retrain the desk-tell model and print its out-of-sample test
#   Phase5/demo/demo.sh news     score the 1,000 practice headlines
#   Phase5/demo/demo.sh tests    the test suite and the message-schema tests
#   Phase5/demo/demo.sh stop     end the demo and clean up
#
# Everything runs on this machine: EXCHANGE_URL points at localhost, so nothing
# reaches the hosted arena and no token is used. Needs tmux.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT" || exit 1
set -- "${1:-start}"
VENV="${VENV:-../.venv}"
[ -f "$VENV/bin/activate" ] && . "$VENV/bin/activate"
export PYTHONPATH=engine:. PYTHONUNBUFFERED=1
SEAT=stt_11_trader_1
DIR="${TMPDIR:-/tmp}/stt11_demo"
LOG="$DIR/$SEAT.log"
DEC3="Phase5/logs/20261203_125605/$SEAT.log"
SECONDS_UP="${DEMO_SECONDS:-420}"

# Only the lines worth pointing at, trimmed to one screen line.
show() {
  awk '
    /Session: |Event: NEWS|Session event: NEWS/ {next}
    /Connecting to|onnected|SESSION_OPEN|AUCTION_RESULT|TELL|NEWS|Order: IOC|KILL|REJECT STORM|REJECT \[|POSITION STOP|released|kill switch/ {
      c = "";
      if ($0 ~ /KILL|STORM|REJECT|POSITION STOP/) c = "\033[1;31m";
      else if ($0 ~ /released/) c = "\033[1;33m";
      else if ($0 ~ /TELL|NEWS/) c = "\033[1;36m";
      print c substr($0, 1, 150) "\033[0m"; fflush() }'
}

case "$1" in
  start|replay)
    command -v tmux >/dev/null || { echo "tmux is not installed: brew install tmux"; exit 1; }
    "$ROOT/Phase5/demo/demo.sh" stop >/dev/null                      # anything left from an earlier take
    rm -rf "$DIR"; mkdir -p "$DIR"; : > "$LOG"
    tmux new-session -d -s stt11demo -x "$(tput cols 2>/dev/null || echo 150)" -y "$(tput lines 2>/dev/null || echo 44)" -c "$ROOT" "Phase5/demo/demo.sh _log"
    tmux set -t stt11demo status off
    tmux split-window -t stt11demo -v -l 60% -c "$ROOT" "Phase5/demo/demo.sh _panel"
    tmux split-window -t stt11demo -v -l 5 -c "$ROOT" "BASH_SILENCE_DEPRECATION_WARNING=1 PS1='demo\$ ' bash --norc -i"
    tmux set -t stt11demo mouse on
    if [ "$1" = replay ]; then
      (python Phase5/demo/replay_dec3.py --speed "${DEMO_SPEED:-5}" --port 8798 > "$DIR/venue.out" 2>&1 & echo $! > "$DIR/rpid")
      (EXCHANGE_URL=ws://127.0.0.1:8798 TRADER_VENUES=none TRADER_ROLES=tells,news TEAM_ID="$SEAT" \
        DECISION_LOG="$DIR" python -m team.trader > "$LOG" 2>&1 & echo $! > "$DIR/pid")
    else
      (python Phase5/finale_smoke.py --seconds "$SECONDS_UP" --log "$LOG" > "$DIR/venue.out" 2>&1 & echo $! > "$DIR/pid")
    fi
    [ -t 0 ] && exec tmux attach -t stt11demo ;;
  _log) tail -n +1 -F "$LOG" 2>/dev/null | show ;;
  _panel)
    until [ -s "$DIR/$SEAT.decisions.jsonl" ]; do sleep 0.3; done
    exec python scripts/decisions.py watch "$DIR" --every 1 ;;
  kill)    python scripts/kill_switch.py on --flatten --seat "$SEAT" ;;
  release) python scripts/kill_switch.py off --seat "$SEAT" ;;
  dec3)
    [ -f "$DEC3" ] || { echo "no Dec 3 log at $DEC3"; exit 1; }
    clear; grep -E "^14:06:4[6-9]|^14:08:18.*released" "$DEC3" | grep -vE "EVENTGAP|Route:|STATS" \
      | grep -E " exit |Gate: |Order: IOC|REJECT|KILL|released" | tail -16 | cut -c1-165 ;;
  results)
    clear; R=Phase5/results/finale_dec3.txt
    sed -n '/^1. UPTIME/,/^$/p;/^3. FUTURES/p' "$R" | cut -c1-150
    sed -n '/10-minute windows/,/15:50/p;/^7. P&L/,/internal session/p' "$R" | cut -c1-150 ;;
  model)
    clear; python Phase5/tells_train.py | grep -v "^wrote"
    git checkout -q -- models/tells_v1.json 2>/dev/null ;;   # retraining only restamps the git sha
  news)    clear; python Phase5/news_eval.py week9/finale_headlines_practice.csv | sed -n '1,9p' ;;
  tests)   clear; python -m pytest tests/ -q 2>&1 | tail -3; python -m pytest homework3/test_messages.py -v 2>&1 | grep -E "reject|passed" ;;
  stop)
    python scripts/kill_switch.py off --seat "$SEAT" >/dev/null
    if [ -f "$DIR/pid" ]; then                # the venue, and the trader it started
      pid="$(cat "$DIR/pid")"
      pkill -TERM -P "$pid" 2>/dev/null; kill "$pid" 2>/dev/null; rm -f "$DIR/pid"
    fi
    [ -f "$DIR/rpid" ] && { kill "$(cat "$DIR/rpid")" 2>/dev/null; rm -f "$DIR/rpid"; }
    tmux kill-session -t stt11demo 2>/dev/null
    echo "demo stopped" ;;
  *) sed -n '2,21p' "$0"; exit 1 ;;
esac
