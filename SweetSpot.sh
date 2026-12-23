#!/bin/sh
# Start the local desktop as the current user, even when launched from a file manager.
set -eu
cd -- "$(dirname -- "$0")"
if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys, tkinter; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
    message="SweetSpot needs Python 3.10+ and Tk (python3-tk or python3-tkinter)."
    printf '%s\n' "$message" >&2
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --text="$message"
    fi
    exit 1
fi
exec python3 ./sweetspot.py "$@"
