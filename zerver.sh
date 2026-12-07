#!/bin/bash

# Vivid Chat Launcher - Auto-setup venv and dependencies

VENV_DIR=".venv"
PY="$VENV_DIR/bin/python"
REQUIREMENTS="requirements.txt"
LAST_INSTALL="$VENV_DIR/.last_install"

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

# Run setup
setup_venv

# Check for --background flag
if [[ "$1" == "--background" ]]; then
    shift
    # Run in background, redirect output to nohup.out
    nohup "$PY" -m system "$@" > nohup.out 2>&1 &
    echo "Vivid started in background (PID: $!)"
    echo "Output logged to nohup.out"
else
    # Print startup message
    echo "Vivid Chat starting..."
    echo "To run in the background, use: ./zerver.sh --background"
    # Run in foreground
    "$PY" -m system "$@"
fi
