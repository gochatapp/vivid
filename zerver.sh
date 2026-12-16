#!/bin/bash

# Vivid Chat Launcher - Auto-setup venv and dependencies

# Always resolve paths relative to this launcher so the PID file and log file
# are shared no matter which directory the launcher is invoked from.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

VENV_DIR=".venv"
PY="$VENV_DIR/bin/python"
REQUIREMENTS="requirements.txt"
LAST_INSTALL="$VENV_DIR/.last_install"
PIDFILE=".zerver.pid"
LOGFILE="nohup.out"

usage() {
    cat <<EOF
Usage: ./zerver.sh [options] [system args...]

Options:
  -b, --background   Run Vivid Chat in the background (logs to $LOGFILE)
      --stop         Stop the running Vivid Chat instance
      --status       Check whether Vivid Chat is running
  -h, --help         Show this help

Examples:
  ./zerver.sh --background
  ./zerver.sh --status
  ./zerver.sh --stop
EOF
}

# Read the recorded PID and mode from the PID file.
# Format: line 1 = PID, line 2 = mode (background|foreground)
read_pidfile() {
    PID=""
    MODE=""
    if [ -f "$PIDFILE" ]; then
        PID="$(sed -n '1p' "$PIDFILE" 2>/dev/null | tr -d '[:space:]')"
        MODE="$(sed -n '2p' "$PIDFILE" 2>/dev/null | tr -d '[:space:]')"
    fi
}

# Check that the PID is alive AND still belongs to a Vivid process
# (guards against stale PID files whose PID was reused by another program).
is_vivid_pid() {
    local pid="$1"
    local info=""
    [ -n "$pid" ] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    if [ -r "/proc/$pid/cmdline" ]; then
        info="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)"
    elif info="$(ps -p "$pid" -o command= 2>/dev/null)"; then
        :
    elif info="$(ps -p "$pid" -o args= 2>/dev/null)"; then
        :
    else
        # No way to inspect the command line here - trust the liveness check.
        return 0
    fi
    [ -n "$info" ] || return 0
    printf '%s' "$info" | grep -q -- '-m system'
}

# Sets RUN_PID and RUN_MODE if a Vivid instance is currently running.
# Returns 1 (and removes any stale PID file) when nothing is running.
running_instance() {
    read_pidfile
    if is_vivid_pid "$PID"; then
        RUN_PID="$PID"
        RUN_MODE="${MODE:-unknown}"
        return 0
    fi
    if [ -f "$PIDFILE" ]; then
        rm -f "$PIDFILE"
    fi
    RUN_PID=""
    RUN_MODE=""
    return 1
}

# Function to setup venv and install requirements
setup_venv() {
    echo "Setting up virtual environment..."
    
    # Create venv if it doesn't exist
    if [ ! -x "$PY" ]; then
        echo "Creating virtual environment at $VENV_DIR..."
        python3 -m venv "$VENV_DIR" || python -m venv "$VENV_DIR"
    fi
    
    # Upgrade pip (use python -m pip to avoid launcher path issues)
    "$PY" -m pip install --upgrade pip > /dev/null 2>&1
    
    # Check if requirements need to be installed/updated
    NEED_INSTALL=false
    if [ ! -f "$LAST_INSTALL" ]; then
        NEED_INSTALL=true
        echo "First time setup - installing dependencies..."
    elif [ "$REQUIREMENTS" -nt "$LAST_INSTALL" ]; then
        NEED_INSTALL=true
        echo "requirements.txt updated - upgrading dependencies..."
    fi
    
    if [ "$NEED_INSTALL" = true ]; then
        "$PY" -m pip install -r "$REQUIREMENTS"
        touch "$LAST_INSTALL"
        echo "Dependencies installed successfully."
    else
        echo "Dependencies up to date."
    fi
}

# --- Control flags (handled before setup so they stay fast) ---
case "$1" in
    --stop)
        if running_instance; then
            TARGET_PID="$RUN_PID"
            echo "Stopping Vivid ($RUN_MODE, PID: $TARGET_PID)..."
            kill -TERM "$TARGET_PID" 2>/dev/null
            # Give it up to 10 seconds to shut down cleanly.
            for _ in 1 2 3 4 5 6 7 8 9 10; do
                kill -0 "$TARGET_PID" 2>/dev/null || break
                sleep 1
            done
            if kill -0 "$TARGET_PID" 2>/dev/null; then
                echo "Process did not exit after 10s, forcing stop..."
                kill -KILL "$TARGET_PID" 2>/dev/null
                sleep 1
            fi
            if kill -0 "$TARGET_PID" 2>/dev/null; then
                echo "Failed to stop Vivid (PID: $TARGET_PID)." >&2
                exit 1
            fi
            rm -f "$PIDFILE"
            echo "Vivid stopped."
            exit 0
        else
            echo "Vivid is not running."
            exit 0
        fi
        ;;
    --status)
        if running_instance; then
            echo "Vivid is running ($RUN_MODE, PID: $RUN_PID)."
            if [ "$RUN_MODE" = "background" ]; then
                echo "Log: $LOGFILE"
            fi
            exit 0
        else
            echo "Vivid is not running."
            exit 1
        fi
        ;;
    -h|--help)
        usage
        exit 0
        ;;
esac

# Run setup
setup_venv

# Check for --background flag
if [[ "$1" == "--background" || "$1" == "-b" ]]; then
    shift
    if running_instance; then
        echo "Vivid is already running ($RUN_MODE, PID: $RUN_PID)."
        echo "Use './zerver.sh --stop' to stop it first."
        exit 1
    fi
    # Run in background, redirect output to nohup.out
    nohup "$PY" -m system "$@" > "$LOGFILE" 2>&1 &
    APP_PID=$!
    printf '%s\nbackground\n' "$APP_PID" > "$PIDFILE"
    # Make sure it actually stayed up.
    sleep 1
    if ! kill -0 "$APP_PID" 2>/dev/null; then
        rm -f "$PIDFILE"
        echo "Vivid failed to start. Last lines of $LOGFILE:" >&2
        tail -n 20 "$LOGFILE" >&2
        exit 1
    fi
    echo "Vivid started in background (PID: $APP_PID)"
    echo "Output logged to $LOGFILE"
    echo "To stop it, use: ./zerver.sh --stop"
else
    if running_instance; then
        echo "Vivid is already running ($RUN_MODE, PID: $RUN_PID)."
        echo "Use './zerver.sh --stop' to stop it first."
        exit 1
    fi
    echo "Vivid Chat starting..."
    echo "To run in the background, use: ./zerver.sh --background"
    APP_PID=""
    cleanup() {
        if [ -n "$APP_PID" ] && [ -f "$PIDFILE" ]; then
            if [ "$(sed -n '1p' "$PIDFILE" 2>/dev/null | tr -d '[:space:]')" = "$APP_PID" ]; then
                rm -f "$PIDFILE"
            fi
        fi
    }
    trap cleanup EXIT
    trap 'if [ -n "$APP_PID" ]; then kill -TERM "$APP_PID" 2>/dev/null; fi' INT TERM
    # Run in foreground (in background of this shell so we can track its PID)
    "$PY" -m system "$@" &
    APP_PID=$!
    printf '%s\nforeground\n' "$APP_PID" > "$PIDFILE"
    wait "$APP_PID"
    EXIT_CODE=$?
    exit "$EXIT_CODE"
fi
