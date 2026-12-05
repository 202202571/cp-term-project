"""Control-flow graph viewer for the Mini-Rust compiler (a presentation aid, not part of run.sh).

usage: python tools/cfg.py <source.mrs> <out.html>

For every function the page shows two control-flow graphs side by side:
  - before: the 3AC exactly as tac.py writes it to <name>.tac
  - after : the 3AC that jgen.py actually translates, i.e. after the passes JGen.method runs,
            in the same order (constant folding / propagation, constant-branch removal,
            unreachable-code removal, dropping gotos to the next line and unused labels)
with the number of basic blocks, 3AC lines and edges of each, and the number of JVM
instructions jgen.py emits for the function. The compiler is imported, not changed.

A basic block starts at the first line, at a label and after a jump or return. Edges are
the fall-through, a goto, the two ways out of an if / ifFalse (labelled 참 / 거짓 for the
value of the condition), and return to the exit. An edge back to the same or an earlier
block (a loop) is drawn thick. The graphs are drawn by Mermaid, which the page loads from
a CDN when it is opened (needs the internet; without it the graph text is shown instead).
"""
import html
import os
import re
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import jgen  # noqa: E402
from lexer import tokenize  # noqa: E402
from parser import Token, parse  # noqa: E402
from semantic import analyze  # noqa: E402
from tac import generate_with_types  # noqa: E402

JUMPS = ('goto', 'if', 'ifFalse')
MERMAID = 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs'


# ---- compiler front end ----

def compile_to_tac(source):
    raw = tokenize(source)
    if raw[-1][0] == 'ERROR_CHAR':
        sys.exit(f"lexical error at token {len(raw)}: ERROR_CHAR('{raw[-1][1]}')")
    lines, ast, where = parse([Token(k, v, i) for i, (k, v) in enumerate(raw, start=1)])
    if ast is None:
        sys.exit(f'syntax error: {lines[-1]}')
    ok, log = analyze(ast, where)
    if not ok:
        sys.exit(f'semantic error: {log[-1]}')
    tac, types = generate_with_types(ast)
    return ast, tac, types


def functions(tac):
    """3AC text -> [(name, body lines)] in program order."""
    out, name, body = [], None, []
    for line in tac.split('\n'):
        if line.startswith('func '):
            name, body = jgen.FUNC_RE.match(line).group(1), []
        elif line == 'endfunc':
            out.append((name, body))
        elif line.strip():
            body.append(line.strip())
    return out


def optimized(body):
    """The 3AC jgen.py translates for this function: the passes of JGen.method, same order."""
    strings = []

    def hide(m):
        strings.append(m.group())
        return f'${len(strings) - 1}'
    lines = [jgen.split_elements(jgen.STRING_RE.sub(hide, line)) for line in body]
    lines = jgen.tidy(jgen.reachable(jgen.decide_branches(jgen.fold(lines))))
    return [tac_spelling(line.strip(), strings) for line in lines]


def tac_spelling(line, strings):
    """jgen's internal forms back to how the .tac spells them."""
    w = line.split()
    if w[0] == 'setelem':
        line = f'{w[1]}[{w[2]}] = {w[3]}'
    elif len(w) == 5 and w[3] == '@':
        line = f'{w[0]} = {w[2]}[{w[4]}]'
    return jgen.PLACEHOLDER_RE.sub(lambda m: strings[int(m.group(1))], line)


def jvm_instructions(ast, tac, types):
    """Function name -> number of JVM instructions jgen.py emits for it."""
    counts, cur = {}, None
    for line in jgen.generate(ast, tac, types).split('\n'):
        m = re.match(r'\.method public static "?(\w+)"? :', line)
        if m:
            cur = m.group(1)
            counts[cur] = 0
        elif cur and line.startswith('        ') and not line.strip().startswith(';'):
            counts[cur] += 1
    return counts


# ---- control-flow graph ----

def basic_blocks(lines):
    """A block starts at the first line, at a label and after a jump or a return."""
    starts = {0}
    for i, line in enumerate(lines):
        if line.endswith(':'):
            starts.add(i)
        if line.split()[0] in JUMPS + ('return',):
            starts.add(i + 1)
    cuts = sorted(s for s in starts if s < len(lines)) + [len(lines)]
    return [lines[a:b] for a, b in zip(cuts, cuts[1:])]


def edges(blocks):
    """[(from block, to block or 'exit', kind)], kind: next / goto / true / false / return."""
    label_block = {line[:-1]: k for k, b in enumerate(blocks) for line in b if line.endswith(':')}
    out = []
    for k, block in enumerate(blocks):
        w = block[-1].split()
        following = k + 1 if k + 1 < len(blocks) else 'exit'
        if w[0] == 'goto':
            out.append((k, label_block[w[1]], 'goto'))
        elif w[0] in ('if', 'ifFalse'):            # if x goto L: x true jumps; ifFalse: x false
            jump_when = 'true' if w[0] == 'if' else 'false'
            out.append((k, label_block[w[3]], jump_when))
            out.append((k, following, 'false' if jump_when == 'true' else 'true'))
        elif w[0] == 'return':
            out.append((k, 'exit', 'return'))
        else:
            out.append((k, following, 'next'))
    return out


def mermaid_text(text):
    """Text inside a Mermaid ["..."] label: its own entity codes for the special characters."""
    for ch, code in (('#', '#35;'), ('&', '#38;'), ('"', '#quot;'), ('<', '#lt;'), ('>', '#gt;')):
        text = text.replace(ch, code)
    return text


def mermaid(blocks, links):
    out = ['flowchart TD', '  S(["시작"])', '  X(["끝"])']
    for k, block in enumerate(blocks):
        out.append(f'  B{k}["{"<br/>".join(mermaid_text(line) for line in block)}"]')
    out.append('  S --> B0' if blocks else '  S --> X')
    for src, dst, kind in links:
        target = 'X' if dst == 'exit' else f'B{dst}'
        back = dst != 'exit' and dst <= src                  # back edge: a loop
        label = {'true': '|참|', 'false': '|거짓|'}.get(kind, '')
        out.append(f"  B{src} {'==>' if back else '-->'}{label} {target}")
    return '\n'.join(out)


def stats(lines, blocks, links):
    return {'blocks': len(blocks), 'lines': sum(not line.endswith(':') for line in lines),
            'edges': len(links)}


# ---- page ----

CSS = '''
body { font-family: "Segoe UI", "Malgun Gothic", sans-serif; margin: 24px auto; max-width: 1280px;
       color: #1f2328; padding: 0 16px; }
h1 { font-size: 24px; margin-bottom: 4px; }
h2 { font-size: 20px; margin-top: 40px; border-bottom: 1px solid #d0d7de; padding-bottom: 6px; }
p.note { color: #57606a; margin-top: 4px; }
pre.src { background: #f6f8fa; padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 13px; }
table { border-collapse: collapse; margin: 8px 0 16px; }
th, td { border: 1px solid #d0d7de; padding: 4px 12px; text-align: right; }
th:first-child, td:first-child { text-align: left; }
.cols { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; align-items: start; }
.col h3 { font-size: 15px; margin: 0 0 8px; }
pre.mermaid { background: #fff; border: 1px solid #d0d7de; border-radius: 6px; padding: 8px;
              font-size: 12px; overflow-x: auto; }
'''


def page(path, source, sections):
    name = os.path.basename(path)
    parts = [f'<!DOCTYPE html>\n<html lang="ko">\n<head>\n<meta charset="utf-8">',
             f'<title>CFG - {html.escape(name)}</title>\n<style>{CSS}</style>\n</head>\n<body>',
             f'<h1>제어 흐름 그래프 (CFG): {html.escape(name)}</h1>',
             '<p class="note">왼쪽은 .tac에 쓰는 3AC, 오른쪽은 jgen.py가 실제로 바이트코드로 번역하는 3AC'
             ' (상수 폴딩·전파 → 상수 분기 제거 → 도달 불가 코드 제거 → 불필요한 goto·라벨 정리 후).'
             ' 굵은 화살표는 앞쪽 블록으로 되돌아가는 간선(반복), 참/거짓은 조건값입니다.</p>',
             f'<details><summary>소스 코드</summary><pre class="src">{html.escape(source)}</pre></details>']
    for fn, before, after, jvm in sections:
        parts.append(f'<h2>fn {html.escape(fn)}</h2>')
        parts.append('<table><tr><th></th><th>최적화 전</th><th>최적화 후</th></tr>')
        for key, title in (('blocks', '기본 블록'), ('lines', '3AC 줄 (라벨 제외)'), ('edges', '간선')):
            parts.append(f'<tr><td>{title}</td><td>{before["stats"][key]}</td><td>{after["stats"][key]}</td></tr>')
        parts.append(f'<tr><td>JVM 명령 (jgen 출력)</td><td>—</td><td>{jvm}</td></tr></table>')
        parts.append('<div class="cols">')
        for title, g in (('최적화 전 (.tac)', before), ('최적화 후 (jgen이 번역하는 3AC)', after)):
            parts.append(f'<div class="col"><h3>{title}</h3>'
                         f'<pre class="mermaid">{html.escape(g["mermaid"])}</pre></div>')
        parts.append('</div>')
    parts.append(f'<script type="module">\nimport mermaid from "{MERMAID}";\n'
                 'mermaid.initialize({ startOnLoad: true, flowchart: { htmlLabels: true } });\n'
                 '</script>\n</body>\n</html>\n')
    return '\n'.join(parts)


def graph(lines):
    blocks = basic_blocks(lines)
    links = edges(blocks)
    return {'mermaid': mermaid(blocks, links), 'stats': stats(lines, blocks, links)}


def main():
    if len(sys.argv) != 3:
        sys.exit('usage: python tools/cfg.py <source.mrs> <out.html>')
    src_path, out_path = sys.argv[1], sys.argv[2]
    with open(src_path, encoding='utf-8-sig') as f:
        source = f.read()
    ast, tac, types = compile_to_tac(source)
    jvm = jvm_instructions(ast, tac, types)
    sections = []
    for name, body in functions(tac):
        sections.append((name, graph(body), graph(optimized(body)), jvm.get(name, 0)))
    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(page(src_path, source, sections))
    for name, before, after, n in sections:
        b, a = before['stats'], after['stats']
        print(f"fn {name}: blocks {b['blocks']} -> {a['blocks']}, 3AC lines {b['lines']} -> "
              f"{a['lines']}, JVM instructions {n}")
    print(f'wrote {out_path}')


def run_with_big_stack(fn):
    """Like compiler.py: deep expressions recurse far, so run on a thread with a large stack."""
    for mb in (128, 64):                              # Windows refuses >= 256MB
        try:
            threading.stack_size(mb * 1024 * 1024)
            sys.setrecursionlimit(mb * 1024 * 1024 // 2048)
            break
        except (ValueError, RuntimeError):
            pass
    status = []

    def target():
        try:
            fn()
            status.append(0)
        except SystemExit as e:
            status.append(e.code)
    worker = threading.Thread(target=target)
    worker.start()
    worker.join()
    sys.exit(status[0] if status else 1)


if __name__ == '__main__':
    run_with_big_stack(main)
