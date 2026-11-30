"""3AC (11) -> JVM assembly for Krakatau v1 (12).

Reads the 3AC text from tac.py line by line; the AST (09) supplies what 3AC does not
carry: each function's parameter / return types for its descriptor.
Slots: parameters first (fixed by the calling convention); then every other variable and
stored temporary, the most frequently named first so they get the 1-byte slots 0-3.

Size optimizations (the .tac itself is unchanged):
  - an operation on constants is computed at compile time (never a division by zero);
  - a comparison used only by the next if / ifFalse becomes one conditional branch
    (`ifXX` when comparing with 0);
  - a temporary read only once stays on the operand stack (no istore / iload) when it is
    consumed in stack order before the next 3AC label or jump;
  - `t = v +- c` followed by `v = t` becomes `iinc`;
  - 3AC lines that cannot be reached from the function entry are not translated.
Variables are loaded by the 3AC line that reads them, and the 3AC order is kept.
Between 3AC instructions the stack holds only pending `param`s and such temporaries (at a
3AC label or jump: nothing), so the max stack depth is tracked per emitted instruction.
"""
import operator
import re
from collections import Counter

from tac import fname

DESC = {'i32': 'I', 'bool': 'Z', None: 'V'}
MAIN_DESC = '([Ljava/lang/String;)V'
ARITH = {'+': 'iadd', '-': 'isub', '*': 'imul', '/': 'idiv'}
CMP = {'==': 'if_icmpeq', '!=': 'if_icmpne', '<': 'if_icmplt',
       '<=': 'if_icmple', '>': 'if_icmpgt', '>=': 'if_icmpge'}
FOLD = {'+': operator.add, '-': operator.sub, '*': operator.mul, '==': operator.eq,
        '!=': operator.ne, '<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge}
NEGATE = {'==': '!=', '!=': '==', '<': '>=', '>=': '<', '>': '<=', '<=': '>'}

TEMP_RE = re.compile(r't(\d+)$')
VAR_RE = re.compile(r'[A-Za-z_]\w*_(\d+)$')
CONST_RE = re.compile(r'-?\d+$')
LABEL_RE = re.compile(r'L(\d+)$')
FUNC_RE = re.compile(r'func (\w+)\((.*)\)$')


def descriptor(f):
    if f['name'] == 'main':
        return MAIN_DESC
    return '(' + ''.join(DESC[p['type']] for p in f['params']) + ')' + DESC[f['returnType']]


def wrap(n):
    return (n + (1 << 31)) % (1 << 32) - (1 << 31)          # i32 two's complement


def evaluate(rhs):
    """The value of `op c` / `c op c` as a 3AC constant; None if it must be left to run time."""
    if len(rhs) == 2 and CONST_RE.match(rhs[1]):
        c = wrap(int(rhs[1]))
        return str(wrap(-c) if rhs[0] == '-' else c ^ 1)
    if len(rhs) != 3 or not (CONST_RE.match(rhs[0]) and CONST_RE.match(rhs[2])):
        return None
    a, op, b = wrap(int(rhs[0])), rhs[1], wrap(int(rhs[2]))
    if op == '/':
        if b == 0:
            return None                                      # keep the run-time exception
        q = abs(a) // abs(b)                                 # idiv truncates toward zero
        return str(wrap(q if (a < 0) == (b < 0) else -q))
    return str(wrap(int(FOLD[op](a, b))))


def fold(body):
    """Constant folding: a temp computed from constants is replaced by its value."""
    words = [line.split() for line in body]
    defs = Counter(w[0] for w in words if len(w) > 2 and w[1] == '=' and TEMP_RE.match(w[0]))
    known, out = {}, []
    for w in words:
        expr = len(w) > 2 and w[1] == '=' and w[2] != 'call'
        if w[0] in ('if', 'ifFalse', 'param', 'return', 'print_i32', 'print_bool'):
            w[1:2] = [known.get(v, v) for v in w[1:2]]
        elif expr:
            w[2:] = [known.get(v, v) for v in w[2:]]
        value = evaluate(w[2:]) if expr and defs[w[0]] == 1 else None  # && / || set theirs twice
        if value is None:
            out.append(' '.join(w))
        else:
            known[w[0]] = value
    return out


def reachable(body):
    """Drops the 3AC lines no path from the first line leads to (conditions are not evaluated)."""
    labels = {line.strip()[:-1]: i for i, line in enumerate(body) if line.strip().endswith(':')}
    seen, todo = set(), [0]
    while todo:
        i = todo.pop()
        if i >= len(body) or i in seen:
            continue
        seen.add(i)
        w = body[i].split()
        if w[0] in ('goto', 'if', 'ifFalse'):
            todo.append(labels[w[-1]])
        if w[0] not in ('goto', 'return'):                   # these never fall through
            todo.append(i + 1)
    return [line for i, line in enumerate(body) if i in seen]


def operands(w):
    """The values a split 3AC line reads, in the order its code needs them on the stack."""
    if w[0] in ('if', 'ifFalse', 'param', 'return', 'print_i32', 'print_bool'):
        return w[1:2]
    if len(w) > 2 and w[1] == '=' and w[2] != 'call':
        return [w[3]] if len(w) == 4 else w[2::2]           # unary: the operand follows the operator
    return []


def schedule(body):
    """The temps that can live on the operand stack from their definition to their one use."""
    words = [line.split() for line in body]
    reads = Counter(v for w in words for v in operands(w) if TEMP_RE.match(v))
    keep = {t for t, n in reads.items() if n == 1}
    stack = []                                               # kept temps, bottom first

    def spill(temps):                                        # these use a local slot instead
        keep.difference_update(temps)
        stack[:] = [t for t in stack if t not in temps]

    i = 0
    while i < len(words):
        w, j = words[i], i + 1
        if w[0].endswith(':'):
            spill(set(stack))                                # nothing stays across a label
        ops = operands(w)
        if w[0] == 'param':                                  # one call's params form one group
            while j < len(words) and words[j][0] == 'param':
                ops.append(words[j][1])
                j += 1
        used = [v for v in ops if v in stack]
        if used:
            n = len(used)
            # usable if on top, in order, below anything still to be pushed; a two-operand
            # operator may also have only its second operand there (push the first, swap)
            if stack[-n:] == used and (ops[:n] == used or
                                       (w[0] != 'param' and len(ops) == 2 and used == ops[1:])):
                del stack[-n:]
            else:
                spill(set(used))
        if w[0] in ('goto', 'if', 'ifFalse', 'return'):
            spill(set(stack))                                # nor across a jump
        if len(w) > 2 and w[1] == '=' and w[0] in keep:
            stack.append(w[0])
        i = j
    spill(set(stack))
    return keep


def push_const(n):
    n = wrap(n)                                  # a literal beyond i32 cannot reach ldc
    if -1 <= n <= 5:
        return 'iconst_m1' if n == -1 else f'iconst_{n}'
    if -128 <= n <= 127:
        return f'bipush {n}'
    if -32768 <= n <= 32767:
        return f'sipush {n}'
    return f'ldc {n}'


def slot_op(op, k):
    if k <= 3:
        return f'{op}_{k}'
    return f'{op} {k}' if k <= 255 else f'wide {op} {k}'  # slot >= 256 needs the wide prefix


class Method:
    def __init__(self, f, header, body):
        # params come from the header: an unused one still occupies its slot
        params = FUNC_RE.match(header).group(2).replace(',', ' ').split()
        words = [w for line in body for w in line.replace(',', ' ').split()]
        self.on_stack = schedule(body)           # temps that never need a local slot
        first = 1 if f['name'] == 'main' else 0  # main: slot 0 is args
        self.slots = {p: first + i for i, p in enumerate(params)}
        others = Counter(w for w in words if (VAR_RE.match(w) or TEMP_RE.match(w))
                         and w not in self.slots and w not in self.on_stack)
        for name, _ in others.most_common():
            self.slots[name] = first + len(self.slots)
        self.locals = first + len(self.slots)
        self.next_label = max([int(LABEL_RE.match(w.rstrip(':')).group(1))
                               for w in words if LABEL_RE.match(w.rstrip(':'))], default=0)
        self.code = []
        self.depth = self.max_depth = 0


class JGen:
    def __init__(self, ast):
        self.funcs = {fname(f['name']): f for f in ast['functions']}

    # ---- emission with stack tracking ----

    def ins(self, text, delta=0):
        self.m.code.append('        ' + text)
        self.m.depth += delta
        self.m.max_depth = max(self.m.max_depth, self.m.depth)

    def label(self, lab):
        self.m.code.append(f'    {lab}:')

    def new_label(self):
        self.m.next_label += 1
        return f'L{self.m.next_label}'

    def load(self, v):
        if v in self.m.on_stack:                 # already there (see schedule)
            return
        if CONST_RE.match(v):
            self.ins(push_const(int(v)), +1)
        else:
            self.ins(slot_op('iload', self.m.slots[v]), +1)

    def load_pair(self, a, op, b):
        self.load(a)
        self.load(b)
        if b in self.m.on_stack and a not in self.m.on_stack and op not in ('+', '*', '==', '!='):
            self.ins('swap')                     # b was there first: restore the order a, b

    def store(self, name):
        self.ins(slot_op('istore', self.m.slots[name]), -1)

    # ---- 3AC instructions ----

    def instr(self, line):
        w = line.split()
        if line.endswith(':'):
            self.label(line[:-1])
        elif w[0] == 'goto':
            self.ins(f'goto {w[1]}')
        elif w[0] in ('if', 'ifFalse'):                      # if / ifFalse v goto L
            self.load(w[1])
            self.ins(f"{'ifne' if w[0] == 'if' else 'ifeq'} {w[3]}", -1)
        elif w[0] == 'param':
            self.load(w[1])                                  # stays on the stack until `call`
        elif w[0] == 'call':                                 # call f, n  (no value)
            self.call(w[1].rstrip(','), int(w[2]))
        elif w[0] == 'return':
            if len(w) == 1:
                self.ins('return')
            else:
                self.load(w[1])
                self.ins('ireturn', -1)
        elif w[0] in ('print_i32', 'print_bool'):
            swap = w[1] in self.m.on_stack                   # value is below the PrintStream
            self.ins('getstatic java/lang/System out Ljava/io/PrintStream;', +1)
            if swap:
                self.ins('swap')
            self.load(w[1])
            self.ins(f"invokevirtual java/io/PrintStream println ({'I' if w[0] == 'print_i32' else 'Z'})V", -2)

    def assign(self, x, rhs):
        if rhs[0] == 'call':                                 # x = call f, n
            self.call(rhs[1].rstrip(','), int(rhs[2]))
        elif len(rhs) == 1:                                  # x = y
            self.load(rhs[0])
        elif len(rhs) == 2:                                  # x = - y  /  x = ! y
            if rhs[0] == '-':
                self.load(rhs[1])
                self.ins('ineg')
            else:
                self.load(rhs[1])                            # operand first: it may be on the stack
                self.ins('iconst_1', +1)
                self.ins('ixor', -1)                         # !y == y ^ 1
        elif rhs[1] in ARITH:                                # x = a op b
            self.load_pair(*rhs)
            self.ins(ARITH[rhs[1]], -1)
        else:                                                # x = a < b  -> 0 / 1
            l_true, l_end = self.new_label(), self.new_label()
            self.load_pair(*rhs)
            self.ins(f'{CMP[rhs[1]]} {l_true}', -2)
            self.ins('iconst_0', +1)
            self.ins(f'goto {l_end}')
            self.label(l_true)
            self.m.depth -= 1                                # reached by the jump, before iconst_0
            self.ins('iconst_1', +1)
            self.label(l_end)

    # ---- 3AC lines, with the patterns that span two of them ----

    def lines(self, body):
        i = 0
        while i < len(body):
            line = body[i].strip()
            nxt = body[i + 1].strip() if i + 1 < len(body) else ''
            self.code_comment(line)
            w, n = line.split(), nxt.split()
            if len(w) < 3 or w[1] != '=':
                self.instr(line)
            elif self.branch(w, n) or self.increment(w, n):
                self.code_comment(nxt)
                i += 1                                       # the next line is consumed too
            else:
                self.assign(w[0], w[2:])
                if w[0] not in self.m.on_stack:
                    self.store(w[0])
            i += 1

    def branch(self, w, n):
        """t = a < b ; if / ifFalse t goto L  ->  one conditional branch."""
        if not (len(w) == 5 and w[3] in CMP and w[0] in self.m.on_stack
                and n[:2] in (['if', w[0]], ['ifFalse', w[0]])):
            return False
        a, op, b = w[2:]
        jump = CMP[op if n[0] == 'if' else NEGATE[op]]
        if b == '0':                             # compare with zero: one operand
            self.load(a)
            self.ins(f"{jump.replace('_icmp', '')} {n[3]}", -1)
        else:
            self.load_pair(a, op, b)
            self.ins(f'{jump} {n[3]}', -2)
        return True

    def increment(self, w, n):
        """t = v + c ; v = t  ->  iinc v c  (also c + v and v - c)."""
        if not (len(w) == 5 and w[3] in ('+', '-') and w[0] in self.m.on_stack
                and len(n) == 3 and n[1:] == ['=', w[0]] and VAR_RE.match(n[0])):
            return False
        v, a, op, b = n[0], w[2], w[3], w[4]
        if op == '+' and b == v:
            a, b = b, a
        if a != v or not CONST_RE.match(b):
            return False
        c, k = int(b) if op == '+' else -int(b), self.m.slots[v]
        if not (-128 <= c <= 127 and k <= 255):              # the short form of iinc
            return False
        self.ins(f'iinc {k} {c}')
        return True

    def call(self, name, nargs):
        f = self.funcs[name]
        if f['name'] == 'main':                              # main() called from the program: pass null args
            self.ins('aconst_null', +1)
        self.ins(f'invokestatic Main {name} {descriptor(f)}', -nargs - (f['name'] == 'main'))
        if f['returnType'] is not None:
            self.m.depth += 1
            self.m.max_depth = max(self.m.max_depth, self.m.depth)

    # ---- functions ----

    def method(self, header, body):
        name = FUNC_RE.match(header).group(1)
        f = self.funcs[name]
        body = reachable(fold(body))
        self.m = Method(f, header, body)
        self.lines(body)
        last = self.m.code[-1].split()[0] if self.m.code else ''
        if last not in ('return', 'ireturn', 'goto'):
            # 09 guarantees no path falls through here; the JVM still needs the code not to end
            # on a label (e.g. after if/else that both return), so close it with a dead return
            if f['returnType'] is None:
                self.ins('return')
            else:
                self.ins('iconst_0', +1)
                self.ins('ireturn', -1)
        out = [f'; {header}',
               f'.method public static "{name}" : {descriptor(f)}',
               f'    .code stack {max(self.m.max_depth, 1)} locals {self.m.locals}']
        out += self.m.code
        out += ['    .end code', '.end method', '']
        return out

    def code_comment(self, line):
        if not line.endswith(':'):
            self.m.code.append(f'        ; {line.strip()}')


def generate(ast, tac_text):
    """AST (from semantic.py) + 3AC text (from tac.py) -> Main.j text."""
    g = JGen(ast)
    out = ['.version 49 0', '.class public Main', '.super java/lang/Object', '']
    header, body = None, []
    for line in tac_text.split('\n'):
        if line.startswith('func '):
            header, body = line, []
        elif line == 'endfunc':
            out += g.method(header, body)
        elif line.strip():
            body.append(line)
    out.append('.end class')
    return '\n'.join(out) + '\n'
