#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
settings="$HOME/.config/anydive-mobile/settings.env"
if [[ -f "$settings" ]]; then
    while IFS='=' read -r name value || [[ -n "$name" ]]; do
        case "$name" in
            ANYDIVE_HOST|ANYDIVE_PORT|ANYDIVE_UML_SETUP|ANYDIVE_KEY_FILE|ANYDIVE_KNOWN_HOSTS|ANYDIVE_STATE|ANYDIVE_WEB_PORT|ANYDIVE_VISION_MODELS|ANYDIVE_REALTIME_MODELS|ANYDIVE_TRANSCRIPTION_MODELS)
                if [[ ! -v $name ]]; then export "$name=$value"; fi ;;
        esac
    done < "$settings"
fi
state=${ANYDIVE_STATE:-"$(dirname "$PWD")/mobile_state"}
port=${ANYDIVE_WEB_PORT:-8765}
export ANYDIVE_STATE="$state"
uml() { bash mobile_anydive/uml.sh "$@"; }
web_running() {
    [[ -r "$state/web.pid" ]] || return 1
    read -r pid < "$state/web.pid"
    [[ $pid =~ ^[0-9]+$ && $(readlink "/proc/$pid/cwd") = "$PWD" ]] || return 1
    tr '\0' '\n' <"/proc/$pid/cmdline" | grep -Fxq mobile_anydive
}
ready() {
    curl --noproxy '*' --max-time 3 -fsS "http://127.0.0.1:$port/" >/dev/null
}
case ${1:-start} in
    start)
        if web_running; then
            ready || { echo "Check server.log or ANYDIVE_WEB_PORT"; exit 1; }
            echo "Already running http://127.0.0.1:$port/"
            exit
        fi
        python3 -c 'import sys,aiohttp,av,PIL; assert sys.version_info >= (3,11)'
        if [[ -z ${OPENAI_API_KEY:-} && ! -r ${ANYDIVE_KEY_FILE:-} ]]; then
            echo "Set OPENAI_API_KEY or ANYDIVE_KEY_FILE" >&2
            exit 2
        fi
        uml start
        for i in {1..240}; do
            [[ -s "$state/guest/ready.json" ]] && break
            if grep -q '"stage": "failed"' "$state/uml.log"; then break; fi
            sleep 5
        done
        [[ -s "$state/guest/ready.json" ]] || { tail "$state/uml.log"; exit 1; }
        nohup setsid python3 -Bu -m mobile_anydive --port "$port" >"$state/server.log" 2>&1 </dev/null &
        echo $! >"$state/web.pid"
        for i in {1..40}; do
            sleep 1
            web_running || break
            if ready 2>/dev/null; then echo "http://127.0.0.1:$port/"; exit; fi
        done
        tail "$state/server.log"
        exit 1 ;;
    status)
        uml status
        if web_running && ready; then echo "Web $pid http://127.0.0.1:$port/"
        else echo "Web unavailable"; exit 1; fi ;;
    stop|stop-web)
        if web_running; then
            kill -TERM "$pid"
            for i in {1..70}; do web_running || break; sleep 1; done
            if web_running; then echo "Web shutdown pending"; exit 1; fi
        fi
        if [[ $1 = stop ]]; then uml stop; fi ;;
    *) echo "Usage: bash mobile_anydive/run.sh start|status|stop|stop-web"; exit 2 ;;
esac
