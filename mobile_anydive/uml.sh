#!/usr/bin/env bash
set -euo pipefail
module=$(cd "$(dirname "$0")" && pwd)
cd "$module/../.."
state=${ANYDIVE_STATE:-"$PWD/mobile_state"}
host=${ANYDIVE_HOST:?Set ANYDIVE_HOST to the UML SSH destination}
port=${ANYDIVE_PORT:-22}
setup=${ANYDIVE_UML_SETUP:-}
hosts=${ANYDIVE_KNOWN_HOSTS:-"$HOME/.ssh/known_hosts"}
if [[ -z ${ANYDIVE_KNOWN_HOSTS:-} && -r "$state/known_hosts" ]]; then hosts="$state/known_hosts"; fi
valid_path() {
  [[ $1 =~ ^/[a-zA-Z0-9_.-]+(/[a-zA-Z0-9_.-]+)+$ && /$1/ != */../* && /$1/ != */./* ]]
}
valid_path "$state" && [[ $host != -* && $port =~ ^[0-9]{1,5}$ ]] || exit 2
if [[ -n $setup ]]; then valid_path "$setup" || exit 2; fi
case ${1:-status} in start|stop|status) ;; *) exit 2 ;; esac
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$hosts" -p "$port" "$host" bash -s -- "$state" "${1:-status}" "${setup:--}" <<'REMOTE'
set -euo pipefail
state=$1
data="$state/guest"
runner=/opt/androidworld/uml
is_ours() {
  [[ -f "$state/pid" ]] || return 1
  read -r pid <"$state/pid"
  [[ $pid =~ ^[0-9]+$ && -r /proc/$pid/cmdline ]] || return 1
  local args
  args=$(tr '\0' '\n' <"/proc/$pid/cmdline")
  grep -Fxq "$runner/runtime.py" <<<"$args" && grep -Fxq "$data" <<<"$args"
}
case $2 in
 start)
  if is_ours; then echo "UML already running ($pid)"; exit; fi
  [[ ! -e $data/ready.json ]] || { echo "Check existing guest before starting"; exit 1; }
  mkdir -p -m 711 -- "$state"
  export TMP_ROOT="$state/tmp" CACHE_ROOT="$state/cache"
  if [[ $3 != - ]]; then
    source "$3"
    androidworld_task_storage mobile_anydive
  else
    mkdir -p -- "$TMP_ROOT" "$CACHE_ROOT"
  fi
  test -x "$runner/runtime.py" || test -r "$runner/runtime.py"
  nohup bash "$runner/launch_cloud.sh" serve --data-dir "$data" >"$state/uml.log" 2>&1 </dev/null &
  echo $! >"$state/pid"
  sleep 2
  is_ours || { tail "$state/uml.log"; exit 1; }
  echo "Starting guest $pid at $state, check uml.log for readiness" ;;
 status)
  if is_ours; then tail -5 "$state/uml.log"; test -f "$data/ready.json" && echo ready || echo preparing
  else echo stopped; fi ;;
 stop)
  if is_ours; then
    kill -TERM "$pid"
    for i in {1..60}; do is_ours || { echo stopped; exit; }; sleep 1; done
    echo "Shutdown still pending"; exit 1
  else echo "No owned process running"; fi ;;
 *) echo "usage: uml.sh start|status|stop"; exit 2 ;;
esac
REMOTE
