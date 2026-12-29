#!/bin/sh
# ./apply.sh              fill every open posting that has a tailored resume, in the background, with Ollama
# ./apply.sh show         bring its browser windows forward (they stay hidden otherwise)
# ./apply.sh status|stop  what it has done so far | end it and close its windows
# ./apply.sh widget           put the what's-left card on your desktop
# ./apply.sh schedule     check your tracker by itself a few times a day (unschedule: stop doing that)
cd "$(dirname "$0")" || exit 1
case "$1" in
  status|stop|show|schedule|unschedule|connect|widget) exec .venv/bin/python -m jobhelper "$@" ;;
  *) exec .venv/bin/python -m jobhelper run --background "$@" ;;
esac
