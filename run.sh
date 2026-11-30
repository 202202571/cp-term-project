#!/bin/bash
# usage: ./run.sh <source.mrs> <output_dir>
DIR="$(dirname "$0")"
PYTHON=python3
command -v python3 >/dev/null 2>&1 || PYTHON=python
PYTHONIOENCODING=utf-8 "$PYTHON" "$DIR/compiler.py" "$1" "$2"
