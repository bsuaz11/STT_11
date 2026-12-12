#!/usr/bin/env bash
# Phase5/demo/demo.sh — the live part of the recorded demo, on one screen.
#
# Trader (Brett)
#   Phase5/demo/demo.sh replay      the trader on the real Dec 3 market (main venue tape,
#                                   13:10-14:26, 5x speed). A replay ignores orders.
#   Phase5/demo/demo.sh trader      the trader against a local week-10 venue, with a
#                                   stand-in house desk and two headlines: orders fill
#   Phase5/demo/demo.sh dec3        the real Dec 3 log: a guard firing at 14:06, and
#                                   the trader's orders by 10 minutes
#   Phase5/demo/demo.sh models      the desk-tell model's out-of-sample test, then the
#                                   news scorer on the 1,000 practice headlines
# Broker (Megan)
#   Phase5/demo/demo.sh broker      the broker against a local week-10 venue, with
#                                   stand-in order flow and an informed desk
#   Phase5/demo/demo.sh brokerdec3  what the broker did on Dec 3, from its logs
#   Phase5/demo/demo.sh results     Dec 3 for the team: uptime, futures, P&L
#   Phase5/demo/demo.sh tests       the test suite and the message-schema tests
# While replay, trader or broker is running (type these in the bottom pane)
#   Phase5/demo/demo.sh kill        trip the running seat's kill switch by hand
#                                   (the trader also flattens; the broker pulls its quotes)
#   Phase5/demo/demo.sh release     release it
#   Phase5/demo/demo.sh stop        end the demo and clean up
#
# Everything runs on this machine: the bots' EXCHANGE_URL points at localhost,
# so nothing reaches the hosted arena and no token is used. Needs tmux.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT" || exit 1
set -- "${1:-trader}"
VENV="${VENV:-../.venv}"
[ -f "$VENV/bin/activate" ] && . "$VENV/bin/activate"
export PYTHONPATH=engine:. PYTHONUNBUFFERED=1
DIR="${TMPDIR:-/tmp}/stt11_demo"
SEAT="$(cat "$DIR/seat" 2>/dev/null || echo stt_11_trader_1)"
LOG="$DIR/$SEAT.log"
DEC3="Phase5/logs/20261203_125605/stt_11_trader_1.log"
SECONDS_UP="${DEMO_SECONDS:-420}"

# Only the lines worth pointing at, trimmed to one screen line.
show() {
  awk '
    /Session: |Event: NEWS|Session event: |Leaderboard/ {next}
    /Quoted / && !/Quoted AAPL/ {next}
    /Connecting to|onnected|Session open|AUCTION_RESULT|Venue fees|TELL|NEWS|Order: IOC|Quoted AAPL|Fill:|Toxic|Widening|KILL|REJECT STORM|REJECT \[|POSITION STOP|released|kill switch/ {
      c = "";
      if ($0 ~ /KILL|STORM|REJECT|POSITION STOP/) c = "\033[1;31m";
      else if ($0 ~ /released|Toxic|Widening/) c = "\033[1;33m";
      else if ($0 ~ /TELL|NEWS|Venue fees/) c = "\033[1;36m";
      else if ($0 ~ /Fill:/) c = "\033[32m";
      print c substr($0, 1, 150) "\033[0m"; fflush() }'
}

screen() {   # $1: the seat to watch
  command -v tmux >/dev/null || { echo "tmux is not installed: brew install tmux"; exit 1; }
  "$ROOT/Phase5/demo/demo.sh" stop >/dev/null                      # anything left from an earlier take
  rm -rf "$DIR"; mkdir -p "$DIR"; echo "$1" > "$DIR/seat"; : > "$DIR/$1.log"
  tmux new-session -d -s stt11demo -x "$(tput cols 2>/dev/null || echo 150)" -y "$(tput lines 2>/dev/null || echo 44)" -c "$ROOT" "Phase5/demo/demo.sh _log"
  tmux set -t stt11demo status off
  tmux split-window -t stt11demo -v -l 60% -c "$ROOT" "Phase5/demo/demo.sh _panel"
  tmux split-window -t stt11demo -v -l 5 -c "$ROOT" "BASH_SILENCE_DEPRECATION_WARNING=1 PS1='demo\$ ' bash --norc -i"
  tmux set -t stt11demo mouse on
}

case "$1" in
  replay)
    screen stt_11_trader_1; LOG="$DIR/stt_11_trader_1.log"
    (python Phase5/demo/replay_dec3.py --speed "${DEMO_SPEED:-5}" --port 8798 > "$DIR/venue.out" 2>&1 & echo $! > "$DIR/rpid")
    (EXCHANGE_URL=ws://127.0.0.1:8798 TRADER_VENUES=none TRADER_ROLES=tells,news TEAM_ID=stt_11_trader_1 \
      DECISION_LOG="$DIR" python -m team.trader > "$LOG" 2>&1 & echo $! > "$DIR/pid")
    [ -t 0 ] && exec tmux attach -t stt11demo ;;
  trader|start)
    screen stt_11_trader_1
    (python Phase5/finale_smoke.py --seconds "$SECONDS_UP" --log "$DIR/stt_11_trader_1.log" > "$DIR/venue.out" 2>&1 & echo $! > "$DIR/pid")
    [ -t 0 ] && exec tmux attach -t stt11demo ;;
  broker)
    screen stt_11_broker_1
    (python Phase5/demo/broker_local.py --seconds "$SECONDS_UP" --log "$DIR/stt_11_broker_1.log" > "$DIR/venue.out" 2>&1 & echo $! > "$DIR/pid")
    [ -t 0 ] && exec tmux attach -t stt11demo ;;
  _log) tail -n +1 -F "$LOG" 2>/dev/null | show ;;
  _panel)
    until [ -s "$DIR/$SEAT.decisions.jsonl" ]; do sleep 0.3; done
    exec python scripts/decisions.py watch "$DIR" --every 1 ;;
  kill)
    if [ "$SEAT" = stt_11_broker_1 ]; then python scripts/kill_switch.py on --seat "$SEAT"
    else python scripts/kill_switch.py on --flatten --seat "$SEAT"; fi ;;
  release) python scripts/kill_switch.py off --seat "$SEAT" ;;
  dec3)
    [ -f "$DEC3" ] || [ -f "$DEC3.gz" ] || { echo "no Dec 3 log at $DEC3"; exit 1; }
    clear; echo "Dec 3, trader_1's own log:"
    { [ -f "$DEC3" ] && cat "$DEC3" || gzip -dc "$DEC3.gz"; } | grep -E "^14:06:4[6-9]|^14:08:18.*released" | grep -vE "EVENTGAP|Route:|STATS" \
      | grep -E " exit |Gate: |Order: IOC|REJECT|KILL|released" | tail -12 | cut -c1-165
    echo; sed -n '/10-minute windows/,/15:50/p' Phase5/results/finale_dec3.txt | cut -c1-150 ;;
  models)
    clear; python Phase5/tells_train.py | grep -v "^wrote"
    git checkout -q -- models/tells_v1.json 2>/dev/null     # retraining only restamps the git sha
    echo; python Phase5/news_eval.py week9/finale_headlines_practice.csv | sed -n '1,6p' ;;
  brokerdec3) clear; python Phase5/demo/broker_dec3.py | cut -c1-160 ;;
  results)
    clear; R=Phase5/results/finale_dec3.txt
    sed -n '/^1. UPTIME/,/^$/p;/liquidations/p;/^3. FUTURES/p' "$R" | cut -c1-150; echo
    sed -n '/^7. P&L/p;/trader_1 fills marked/p;/broker_1 fills (/p;/trader_1 official/p;/broker_1 all venues/p' "$R" | cut -c1-110 ;;
  tests)   clear; python -m pytest tests/ -q 2>&1 | tail -3; python -m pytest homework3/test_messages.py -v 2>&1 | grep -E "reject|passed" ;;
  stop)
    for s in stt_11_trader_1 stt_11_broker_1; do python scripts/kill_switch.py off --seat "$s" >/dev/null; done
    if [ -f "$DIR/pid" ]; then                # the venue, and the bot it started
      pid="$(cat "$DIR/pid")"
      pkill -TERM -P "$pid" 2>/dev/null; kill "$pid" 2>/dev/null; rm -f "$DIR/pid"
    fi
    [ -f "$DIR/rpid" ] && { kill "$(cat "$DIR/rpid")" 2>/dev/null; rm -f "$DIR/rpid"; }
    tmux kill-session -t stt11demo 2>/dev/null
    echo "demo stopped" ;;
  *) sed -n '2,26p' "$0"; exit 1 ;;
esac
