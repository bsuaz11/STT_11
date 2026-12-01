#!/usr/bin/env bash
# scripts/run_finale.sh — the finale block (Thu Dec 3, 13:00–16:00 CT; the
# market opens 13:10:00, events count from 13:10:15). Start it before 13:00:
# uptime counts from the open, and the bot rides the 13:00:20 switch to week 10.
#
#   scripts/run_finale.sh                      # trader_1 + broker_1, every venue
#   SEATS="stt_11_trader_1" scripts/run_finale.sh
#
# trader_1  roles signal (event gaps + flash fades), probe, tells, news
#           (TRADER_ROLES below). tells: the house desk's tells, rule learned
#           from the week-9 history (models/tells_v1.json, Phase5/TELLS.md).
#           news: the NEWS tape, lexicon scorer (team/news.py). Both trade on
#           the venue the tell / headline came from. leadlag and ml are off:
#           they were fitted to week 8's market, not the finale's.
# broker_1  quotes every venue except ARENA10 (the team stays flat in futures).
#
# Each seat restarts if it dies, the Mac stays awake, and logs go to
# Phase5/logs/<start time>/<seat>.log with the decision log beside it.
#   python scripts/decisions.py watch Phase5/logs/<start time>
# The address comes from .env (hosted arena) unless EXCHANGE_URL is set in the
# shell. Ctrl-C stops everything.
# Manual kill switch at any time: python scripts/kill_switch.py on [--flatten]
set -u
cd "$(dirname "$0")/.." || exit 1

VENV="${VENV:-../.venv}"
[ -f "$VENV/bin/activate" ] && . "$VENV/bin/activate"
export PYTHONPATH=engine:.
export PYTHONUNBUFFERED=1
export TRADER_VENUES="${TRADER_VENUES:-auto}"
export BROKER_VENUES="${BROKER_VENUES:-auto}"
export TRADER_ROLES="${TRADER_ROLES:-signal,probe,tells,news}"
export NEWS_MODEL="${NEWS_MODEL:-lexicon}"

SEATS="${SEATS:-stt_11_trader_1 stt_11_broker_1}"
RESTART_DELAY="${RESTART_DELAY:-3}"
LOGDIR="${LOGDIR:-Phase5/logs/$(date +%Y%m%d_%H%M%S)}"
mkdir -p "$LOGDIR"
export DECISION_LOG="${DECISION_LOG:-$LOGDIR}"
echo "Roles: $TRADER_ROLES  Logs: $LOGDIR  (monitor: python scripts/decisions.py watch $DECISION_LOG)"

run_seat() {
    seat="$1"
    case "$seat" in
        *broker*) module=team.broker ;;
        *)        module=team.trader ;;
    esac
    while true; do
        echo "$(date '+%H:%M:%S')  SUPERVISOR start $seat" >> "$LOGDIR/$seat.log"
        TEAM_ID="$seat" python -m "$module" >> "$LOGDIR/$seat.log" 2>&1 < /dev/null
        code=$?
        echo "$(date '+%H:%M:%S')  SUPERVISOR $seat exited with $code — restarting in ${RESTART_DELAY}s" \
            >> "$LOGDIR/$seat.log"
        sleep "$RESTART_DELAY"
    done
}

trap 'trap - TERM INT; kill 0' TERM INT EXIT
command -v caffeinate > /dev/null && caffeinate -dimsu -w $$ &

for seat in $SEATS; do
    run_seat "$seat" &
    echo "started $seat"
done
wait
