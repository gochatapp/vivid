#!/bin/bash
#
# Tests for the zerver.sh launcher: --background, --status, --stop and
# already-running detection.
#
# Runs against a temporary copy of the launcher with a stub python in a
# throwaway .venv, so no real virtualenv is created, no pip install runs and
# no Vivid bots are started.
#
# Run:  bash testing/test_zerver_launcher.sh

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LAUNCHER="$ROOT/zerver.sh"

PASS=0
FAIL=0

check() {
    local name="$1"
    local cond="$2"
    if [ "$cond" = "0" ]; then
        PASS=$((PASS + 1))
        echo "  [PASS] $name"
    else
        FAIL=$((FAIL + 1))
        echo "  [FAIL] $name"
    fi
}

contains() {
    case "$1" in
        *"$2"*) return 0 ;;
        *) return 1 ;;
    esac
}

# --- Build the sandbox ------------------------------------------------------
WORK="$(mktemp -d)"
STUB_PID=""
cleanup() {
    if [ -f "$WORK/.zerver.pid" ]; then
        kill -KILL "$(sed -n '1p' "$WORK/.zerver.pid" 2>/dev/null)" 2>/dev/null
    fi
    if [ -n "$STUB_PID" ]; then
        kill -KILL "$STUB_PID" 2>/dev/null
    fi
    rm -rf "$WORK" 2>/dev/null
}
trap cleanup EXIT

cp "$LAUNCHER" "$WORK/zerver.sh"
chmod +x "$WORK/zerver.sh"
mkdir -p "$WORK/.venv/bin"
touch "$WORK/.venv/.last_install" "$WORK/requirements.txt"
export STUB_ARGS_FILE="$WORK/stub_args.txt"

cat > "$WORK/.venv/bin/python" <<'PY'
#!/bin/bash
# Stub python: pip is a no-op, `-m system` records its args and stays alive.
if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
    exit 0
fi
if [ "$1" = "-m" ] && [ "$2" = "system" ]; then
    shift 2
    printf '%s\n' "$@" > "$STUB_ARGS_FILE"
    trap 'exit 0' TERM INT
    while true; do sleep 1; done
fi
exit 0
PY
chmod +x "$WORK/.venv/bin/python"

run() {
    ( cd "$WORK" && ./zerver.sh "$@" )
}

# --- 1. Not running yet -----------------------------------------------------
OUT="$(run --status 2>&1)"
RC=$?
check "--status exits 1 when nothing is running" "$([ "$RC" = 1 ] && echo 0 || echo 1)"
check "--status reports not running" "$(contains "$OUT" 'not running'; echo $?)"

# --- 2. Start in the background --------------------------------------------
OUT="$(run --background extraarg one 2>&1)"
RC=$?
BG_PID="$(sed -n '1p' "$WORK/.zerver.pid" 2>/dev/null)"
check "--background exits 0" "$RC"
check "--background prints PID" "$(contains "$OUT" "PID: $BG_PID"; [ -n "$BG_PID" ] && echo 0 || echo 1)"
check "PID file records pid on line 1" "$([ -n "$BG_PID" ] && echo 0 || echo 1)"
check "PID file records mode 'background' on line 2" \
    "$([ "$(sed -n '2p' "$WORK/.zerver.pid" 2>/dev/null)" = background ] && echo 0 || echo 1)"
check "system args are forwarded" \
    "$([ "$(cat "$STUB_ARGS_FILE" 2>/dev/null | tr '\n' ' ')" = "extraarg one " ] && echo 0 || echo 1)"

# --- 3. Status while running ------------------------------------------------
OUT="$(run --status 2>&1)"
RC=$?
check "--status exits 0 when running" "$RC"
check "--status reports running background pid" \
    "$(contains "$OUT" "running (background, PID: $BG_PID)"; echo $?)"

# --- 4. Second launch is refused -------------------------------------------
OUT="$(run --background 2>&1)"
RC=$?
check "second --background exits 1" "$([ "$RC" = 1 ] && echo 0 || echo 1)"
check "second --background reports already running" \
    "$(contains "$OUT" "already running (background, PID: $BG_PID)"; echo $?)"
check "second --background leaves PID file untouched" \
    "$([ "$(sed -n '1p' "$WORK/.zerver.pid")" = "$BG_PID" ] && echo 0 || echo 1)"

OUT="$(run 2>&1)"
RC=$?
check "foreground launch exits 1 while background running" "$([ "$RC" = 1 ] && echo 0 || echo 1)"
check "foreground launch reports already running" \
    "$(contains "$OUT" "already running"; echo $?)"

# --- 5. Stop -----------------------------------------------------------------
OUT="$(run --stop 2>&1)"
RC=$?
check "--stop exits 0" "$RC"
check "--stop reports stopped" "$(contains "$OUT" "stopped"; echo $?)"
check "--stop removes PID file" "$([ ! -f "$WORK/.zerver.pid" ] && echo 0 || echo 1)"
sleep 1
kill -0 "$BG_PID" 2>/dev/null
check "background process is dead after --stop" "$([ $? -ne 0 ] && echo 0 || echo 1)"

OUT="$(run --stop 2>&1)"
RC=$?
check "--stop exits 0 when nothing running" "$RC"
check "--stop reports not running" "$(contains "$OUT" "not running"; echo $?)"

# --- 6. Stale PID files ------------------------------------------------------
printf '999999\nbackground\n' > "$WORK/.zerver.pid"
OUT="$(run --status 2>&1)"
RC=$?
check "stale PID file -> --status exits 1" "$([ "$RC" = 1 ] && echo 0 || echo 1)"
check "stale PID file is cleaned up" "$([ ! -f "$WORK/.zerver.pid" ] && echo 0 || echo 1)"

# A live PID that is NOT a vivid process must not be treated as vivid
# and must not be killed by --stop.
sleep 60 &
STUB_PID=$!
printf '%s\nbackground\n' "$STUB_PID" > "$WORK/.zerver.pid"
OUT="$(run --status 2>&1)"
RC=$?
check "unrelated live PID -> --status exits 1" "$([ "$RC" = 1 ] && echo 0 || echo 1)"
OUT="$(run --stop 2>&1)"
RC=$?
check "unrelated live PID -> --stop exits 0 and reports not running" \
    "$([ "$RC" = 0 ] && contains "$OUT" 'not running' && echo 0 || echo 1)"
kill -0 "$STUB_PID" 2>/dev/null
check "unrelated live PID was not killed" "$([ $? = 0 ] && echo 0 || echo 1)"
kill -KILL "$STUB_PID" 2>/dev/null
wait "$STUB_PID" 2>/dev/null
STUB_PID=""

# --- 7. Foreground run is tracked and stoppable -----------------------------
( cd "$WORK" && ./zerver.sh > "$WORK/fg.out" 2>&1 ) &
FG_LAUNCHER=$!
i=0
while [ "$i" -lt 20 ] && [ ! -f "$WORK/.zerver.pid" ]; do
    sleep 1
    i=$((i + 1))
done
FG_PID="$(sed -n '1p' "$WORK/.zerver.pid" 2>/dev/null)"
check "foreground run writes PID file" "$([ -n "$FG_PID" ] && echo 0 || echo 1)"
check "foreground run records mode 'foreground'" \
    "$([ "$(sed -n '2p' "$WORK/.zerver.pid" 2>/dev/null)" = foreground ] && echo 0 || echo 1)"
OUT="$(run --status 2>&1)"
check "--status reports foreground run" "$(contains "$OUT" 'running (foreground'; echo $?)"
OUT="$(run --stop 2>&1)"
check "--stop can stop a foreground run" "$(contains "$OUT" 'stopped'; echo $?)"
wait "$FG_LAUNCHER" 2>/dev/null
sleep 1
check "foreground PID file removed when launcher exits" \
    "$([ ! -f "$WORK/.zerver.pid" ] && echo 0 || echo 1)"

# --- 8. Help -----------------------------------------------------------------
OUT="$(run --help 2>&1)"
RC=$?
check "--help exits 0 and prints usage" \
    "$([ "$RC" = 0 ] && contains "$OUT" 'Usage:'; echo $?)"
check "--help mentions --stop and --status" \
    "$(contains "$OUT" '--stop' && contains "$OUT" '--status' && echo 0 || echo 1)"

# --- Summary -----------------------------------------------------------------
echo
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" = 0 ] || exit 1
exit 0
