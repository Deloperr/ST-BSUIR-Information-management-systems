#!/bin/bash
set -eu

launcher_dir=$(cd "$(dirname "$0")" && pwd)
export PATH="$HOME/.pyenv/shims:/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "${LAB_PYTHON:-python3}" "$launcher_dir/run_lab4.py" "$@"
