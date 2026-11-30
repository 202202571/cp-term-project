#!/bin/bash
# Differential check: for each program that compiles, `java Main` must print exactly what
# the course's reference 3AC interpreter prints for the same .tac. Error programs must
# leave only tokens.txt (not for lexer errors) + the log.  usage: tests/check.sh
cd "$(dirname "$0")"
TAC_RUN=../../CP_11/11_samples/tac_run.py
PY=python3; command -v python3 >/dev/null 2>&1 || PY=python
OUT=$(mktemp -d); fail=0
ok_progs="*_ok.mrs ../../CP_11/11_samples/*.mrs ../../CP_09/09_examples/example_01_ok.mrs ../../CP_07/05_test/05_test/*.mrs ../../CP_03/*.mrs"
for src in $ok_progs; do
    n=$(basename "$src" .mrs); d="$OUT/$n"
    ../run.sh "$src" "$d" >/dev/null
    if [ ! -f "$d/Main.class" ]; then
        echo "FAIL  $n: no Main.class ($(tail -1 "$d/$n.log"))"; fail=1; continue
    fi
    java -cp "$d" Main 2>&1 | tr -d '\r' > "$d/java.out"
    $PY "$TAC_RUN" "$d/$n.tac" 2>&1 | tr -d '\r' > "$d/tac.out"
    if cmp -s "$d/java.out" "$d/tac.out"; then echo "ok    $n ($(wc -l < "$d/tac.out") lines)"
    else echo "FAIL  $n: java/tac differ"; diff "$d/java.out" "$d/tac.out" | head; fail=1; fi
done
for src in err_*.mrs; do
    n=$(basename "$src" .mrs); d="$OUT/$n"
    ../run.sh "$src" "$d" >/dev/null && { echo "FAIL  $n: exit 0"; fail=1; }
    echo "err   $n -> [$(ls "$d" | tr '\n' ' ')] $(tail -1 "$d/$n.log")"
done
rm -rf "$OUT"; exit $fail
