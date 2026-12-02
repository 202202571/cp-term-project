"""Mini-Rust compiler driver (12): <source.mrs> -> <out_dir>/{tokens.txt, <name>.log,
ast.json, <name>.tac, Main.j, Main.class}.

Each stage writes its file only when it succeeds; on a lexical / syntax / semantic error
the log is written and the run stops. Outputs of an earlier run in the same folder are
removed first, so a failed run never leaves a stale ast.json / Main.class behind.
"""
import contextlib
import io
import json
import os
import sys
import threading

from lexer import tokenize, format_tokens
from parser import Token, parse
from semantic import analyze
from tac import generate_with_types as gen_tac
from jgen import generate as gen_j

STUDENT_ID = '202202571'
HERE = os.path.dirname(os.path.abspath(__file__))
KRAKATAU = os.path.join(HERE, 'krakatau_v1')  # holds the Krakatau package


def say(tag, msg):
    print(f'[{STUDENT_ID}][{tag:_<6}] {msg}', flush=True)


def write(path, text):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def assemble(j_text, class_path):
    """Main.j text -> Main.class, with Krakatau's assembler called in this process.

    Running krakatau_v1/assemble.py as a subprocess costs a second Python start-up plus its
    unused imports (script_util); this is what it does for one file, without them.
    Imported here, not at the top: a run that stops at an error never loads it.
    """
    if KRAKATAU not in sys.path:
        sys.path.insert(0, KRAKATAU)
    from Krakatau.assembler import parse
    shown = io.StringIO()  # Krakatau prints what went wrong; the log should carry it
    try:
        with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            classes = list(parse.assemble(j_text.replace('\t', '  ') + '\n', 'Main.j', fatal=True))
    except Exception as e:
        raise RuntimeError(shown.getvalue().strip() or f'{type(e).__name__}: {e}') from e
    if len(classes) != 1:
        raise ValueError(f'expected 1 class, got {len(classes)}')
    with open(class_path, 'wb') as f:
        f.write(classes[0][1])


def compile_to(src, out_dir, paths, lines):
    """Runs the pipeline, appending log lines. Returns True when Main.class was produced."""
    say('INFO', f'입력 파일 확인: {src}')
    # utf-8-sig: a BOM (Windows editors) is an encoding mark, not an undefined character;
    # universal newlines: CRLF / LF sources lex the same
    with open(src, 'r', encoding='utf-8-sig') as f:
        source = f.read()

    say('INFO', '렉싱 중...')
    raw = tokenize(source)
    if raw[-1][0] == 'ERROR_CHAR':  # undefined character: the lexer logs it and stops (no tokens.txt)
        lines.append(f"ERROR at {len(raw)}: ERROR_CHAR('{raw[-1][1]}')")
        say('ERROR', f'렉싱 실패: {lines[-1]}')
        return False
    write(paths['tokens'], format_tokens(raw) + '\n')
    say('ACCEPT', '렉싱 성공')

    say('INFO', '파싱 중...')
    # token line N = line N of tokens.txt, the position every "ERROR at N" refers to
    parse_lines, ast, where = parse([Token(k, v, i) for i, (k, v) in enumerate(raw, start=1)])
    lines += parse_lines
    if ast is None:
        say('ERROR', f'파싱 실패: {lines[-1]}')
        return False
    say('ACCEPT', '파싱 성공')

    say('INFO', '의미 분석 중...')
    ok, sem_lines = analyze(ast, where)
    lines += sem_lines
    if not ok:
        say('ERROR', f'의미 분석 실패: {lines[-1]}')
        return False
    say('ACCEPT', '의미 분석 성공')
    write(paths['ast'], json.dumps(ast, indent=2, ensure_ascii=False) + '\n')
    say('INFO', f"AST 파일 생성 완료: {paths['ast']}")

    tac, types = gen_tac(ast)  # types: the int / str type of each 3AC name, for jgen
    write(paths['tac'], tac)
    say('INFO', f"3AC 파일 생성 완료: {paths['tac']}")

    say('INFO', '컴파일 중...')
    j_text = gen_j(ast, tac, types)
    write(paths['j'], j_text)
    say('INFO', f"어셈블리 파일 생성 완료: {paths['j']}")

    say('INFO', 'Class 파일 생성 중 (Krakatau 실행 중)...')
    try:
        assemble(j_text, paths['class'])
    except Exception as e:
        # after a successful 09 this cannot happen unless the compiler itself has a bug
        detail = f'{type(e).__name__}: {e}'.strip().replace('\n', ' | ')
        lines.append(f'ERROR at 0: Krakatau failed: {detail}')
        say('ERROR', 'Krakatau 실패 (로그 참고)')
        return False
    say('DONE', f"바이트코드 파일 생성 완료: {paths['class']}")
    return True


def main():
    if len(sys.argv) != 3 or not all(sys.argv[1:]):  # run.sh passes "" for a missing argument
        print('Usage: ./run.sh <source.mrs> <output_dir>', file=sys.stderr)
        return 2
    src, out_dir = sys.argv[1], sys.argv[2]
    name = os.path.splitext(os.path.basename(src))[0]
    paths = {
        'tokens': os.path.join(out_dir, 'tokens.txt'),
        'log': os.path.join(out_dir, f'{name}.log'),
        'ast': os.path.join(out_dir, 'ast.json'),
        'tac': os.path.join(out_dir, f'{name}.tac'),
        'j': os.path.join(out_dir, 'Main.j'),
        'class': os.path.join(out_dir, 'Main.class'),
    }

    os.makedirs(out_dir, exist_ok=True)
    for p in paths.values():  # only our own output files; nothing else in the folder is touched
        if os.path.isfile(p):
            os.remove(p)

    lines, ok = [], False
    try:
        ok = compile_to(src, out_dir, paths, lines)
    except Exception as e:  # unreadable source, recursion limit, ...: still leave a log
        lines.append(f'ERROR at 0: {type(e).__name__}: {e}')
        say('ERROR', lines[-1])
    write(paths['log'], '\n'.join(lines) + '\n')  # the log is written on every run
    say('INFO', f"로그 파일 생성 완료: {paths['log']}")
    return 0 if ok else 1


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except AttributeError:
        pass
    # every stage recurses ~10 frames per nesting level of an expression; run on a thread
    # with a big C stack so deep input works or ends in a logged RecursionError, never a crash
    limit = 20000
    for mb in (512, 128, 64):  # Windows refuses >= 256MB
        try:
            threading.stack_size(mb * 1024 * 1024)
            limit = mb * 1024 * 1024 // 2048  # ~2KB of C stack per Python frame, worst case
            break
        except (ValueError, RuntimeError):
            pass
    sys.setrecursionlimit(limit)
    result = []
    try:
        worker = threading.Thread(target=lambda: result.append(main()))
        worker.start()
        worker.join()
    except RuntimeError:  # thread could not start (memory-limited sandbox): plain run
        sys.setrecursionlimit(20000)
        result.append(main())
    sys.exit(result[0] if result else 1)
