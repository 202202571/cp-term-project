"""3AC (11) -> JVM assembly for Krakatau v1 (12).

Reads the 3AC text from tac.py line by line; the AST (09) supplies what 3AC does not
carry: each function's parameter / return types for its descriptor, and tac.py's type
table the type of every 3AC name (a str lives in a reference slot: aload / astore).
String literals are swapped for placeholders `$0, $1, ...` before a function is translated,
so that the 3AC can still be split on spaces; `$k` is loaded with `ldc "..."`.
Arrays ([i32]) are references too. Their element lines are rewritten on the way in, so that
every line still splits into names and operators: `a[i] = v` -> `setelem a i v` and
`t = a[i]` -> `t = a @ i` (`@` reads an element); `t = newarray n`, `t = len a` and
`x = copy a` (clone) keep their 3AC form.
Slots: parameters first (fixed by the calling convention); then every other variable and
stored temporary, the most frequently named first so they get the 1-byte slots 0-3.

Size optimizations (the .tac itself is unchanged):
  - an operation on constants is computed at compile time (never a division by zero), and a
    variable assigned only once, to a constant, is replaced by that constant;
  - a comparison used only by the next if / ifFalse becomes one conditional branch
    (`ifXX` when comparing with 0);
  - a temporary read only once stays on the operand stack (no istore / iload) when it is
    consumed in stack order before the next 3AC label or jump;
  - `t = v +- c` followed by `v = t` becomes `iinc`;
  - an if / ifFalse on a constant becomes a goto or is dropped, so the branch never taken is
    not translated; a goto to the next line and labels no jump targets are dropped too;
  - 3AC lines that cannot be reached from the function entry are not translated;
  - a call whose arguments are all constants, to a function that only does int / bool
    arithmetic (no print, string or array, and calls only such functions), is run at compile
    time and replaced by its result; whatever might go wrong at run time (division by zero, a
    run too long or too deep) is left as the call. A function nothing calls any more is dropped.
Variables are loaded by the 3AC line that reads them, and the 3AC order is kept.
Between 3AC instructions the stack holds only pending `param`s and such temporaries (at a
3AC label or jump: nothing), so the max stack depth is tracked per emitted instruction.
"""
import operator
import re
from collections import Counter

from tac import fname

DESC = {'i32': 'I', 'bool': 'Z', 'str': 'Ljava/lang/String;', '[i32]': '[I', None: 'V'}
REFERENCE = {'str', '[i32]'}                 # aload / astore / areturn instead of the i- forms
ARRAY_OPS = {'newarray': ['newarray int'], 'len': ['arraylength'],
             'copy': ['invokevirtual [I clone ()Ljava/lang/Object;', 'checkcast [I']}
PRINT_DESC = {'print_i32': 'I', 'print_bool': 'Z', 'print_str': 'Ljava/lang/String;'}
CONCAT = 'invokevirtual java/lang/String concat (Ljava/lang/String;)Ljava/lang/String;'
EQUALS = 'invokevirtual java/lang/String equals (Ljava/lang/Object;)Z'  # content, not reference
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
STRING_RE = re.compile(r'"(?:[^"\\]|\\.)*"')  # a 3AC string literal (tac.py quote())
PLACEHOLDER_RE = re.compile(r'\$(\d+)')
ONE_OPERAND = ('if', 'ifFalse', 'param', 'return', 'print_i32', 'print_bool', 'print_str')
SET_RE = re.compile(r'(\s*)(\S+)\[(\S+)\] = (\S+)$')      # a[i] = v
GET_RE = re.compile(r'(\s*)(\S+) = (\S+)\[(\S+)\]$')      # t = a[i]


def calls(body):
    """The functions a 3AC body calls: `call f, n` and `t = call f, n`."""
    out = set()
    for line in body:
        w = line.split()
        if 'call' in w[:3]:
            out.add(w[w.index('call') + 1][:-1])
    return out


def split_elements(line):
    """3AC element lines -> forms whose parts are separated by spaces (see the docstring)."""
    m = SET_RE.match(line)
    if m:
        return f'{m.group(1)}setelem {m.group(2)} {m.group(3)} {m.group(4)}'
    m = GET_RE.match(line)
    if m:
        return f'{m.group(1)}{m.group(2)} = {m.group(3)} @ {m.group(4)}'
    return line


def descriptor(f):
    if f['name'] == 'main':
        return MAIN_DESC
    return '(' + ''.join(DESC[p['type']] for p in f['params']) + ')' + DESC[f['returnType']]


def wrap(n):
    return (n + (1 << 31)) % (1 << 32) - (1 << 31)          # i32 two's complement


def evaluate(rhs):
    """The value of `op c` / `c op c` as a 3AC constant; None if it must be left to run time."""
    if len(rhs) == 2 and rhs[0] in ('-', '!') and CONST_RE.match(rhs[1]):  # not `newarray 3`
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


def constant(rhs):
    """The constant a right-hand side comes to (`c` itself, or `op c` / `c op c`), else None."""
    return rhs[0] if len(rhs) == 1 and CONST_RE.match(rhs[0]) else evaluate(rhs)


def fold(body):
    """Constant folding and propagation: a temp or variable assigned once, to a constant (or
    to an operation on constants), is replaced by that value everywhere and its line dropped.
    A 3AC line always follows the line that assigns what it reads (`let` needs an initializer),
    and a parameter is never assigned, so one pass in order is enough."""
    words = [line.split() for line in body]
    defs = Counter(w[0] for w in words if len(w) > 2 and w[1] == '=')
    known, out = {}, []
    for w in words:
        expr = len(w) > 2 and w[1] == '=' and w[2] != 'call'
        if w[0] in ONE_OPERAND:
            w[1:2] = [known.get(v, v) for v in w[1:2]]
        elif w[0] == 'setelem':                              # setelem a i v
            w[1:4] = [known.get(v, v) for v in w[1:4]]
        elif expr:
            w[2:] = [known.get(v, v) for v in w[2:]]
        value = constant(w[2:]) if expr and defs[w[0]] == 1 else None  # && / || set theirs twice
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


def decide_branches(body):
    """A branch on a constant is always taken (-> goto) or never taken (dropped)."""
    out = []
    for line in body:
        w = line.split()
        if w[0] in ('if', 'ifFalse') and CONST_RE.match(w[1]):
            if (int(w[1]) != 0) == (w[0] == 'if'):
                out.append(f'goto {w[3]}')
            continue
        out.append(line)
    return out


def tidy(body):
    """Drops a goto to the next line (labels may sit between) and labels no jump targets."""
    def is_label(line):
        return line.strip().endswith(':')

    def falls_into(i, label):
        j = i + 1
        while j < len(body) and is_label(body[j]):
            if body[j].strip()[:-1] == label:
                return True
            j += 1
        return False

    kept = [line for i, line in enumerate(body)
            if not (line.split()[0] == 'goto' and falls_into(i, line.split()[1]))]
    used = {line.split()[-1] for line in kept if line.split()[0] in ('goto', 'if', 'ifFalse')}
    return [line for line in kept if not is_label(line) or line.strip()[:-1] in used]


def operands(w):
    """The values a split 3AC line reads, in the order its code needs them on the stack."""
    if w[0] in ONE_OPERAND:
        return w[1:2]
    if w[0] == 'setelem':                                    # iastore wants a, i, v
        return w[1:4]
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


STEPS = 100000          # 3AC lines one compile-time call may run
TOTAL_STEPS = 400000    # ... and all of them together in one compilation
DEPTH = 1000            # nested calls (the JVM stack is deeper, but a deeper run is not tried)
IMPURE = ('newarray', 'len', 'copy')


class Abort(Exception):
    """A compile-time call that cannot be decided here: it stays a call."""


class JGen:
    def __init__(self, ast, types, raw=None):
        self.funcs = {fname(f['name']): f for f in ast['functions']}
        self.all_types = types                   # 3AC function name -> {3AC name: type}
        self.raw = raw or {}                     # 3AC function name -> (parameter names, body lines)
        self.pure = self.pure_functions()
        self.steps = self.total = 0
        self.memo = {}

    # ---- compile-time evaluation of calls with constant arguments ----

    def pure_functions(self):
        """Functions whose result depends on the arguments only, and that are in i32 / bool."""
        def simple(name):
            f, t = self.funcs[name], self.all_types.get(name, {})
            body = self.raw[name][1]
            return (f['name'] != 'main' and f['returnType'] in ('i32', 'bool')
                    and all(v in ('i32', 'bool') for v in t.values())
                    and not any(l.split()[0].startswith('print_') or '"' in l or '[' in l
                                or any(w in IMPURE for w in l.split()) for l in body))
        pure = {n for n in self.raw if n in self.funcs and simple(n)}
        while True:
            calling = {n for n in pure if any(callee not in pure for callee in calls(self.raw[n][1]))}
            if not calling:
                return pure
            pure -= calling

    def call_value(self, name, args, depth=0):
        key = (name, tuple(args))
        if key not in self.memo:
            if depth > DEPTH:
                raise Abort
            try:
                self.memo[key] = self.run(name, args, depth)
            except (Abort, KeyError, IndexError, ValueError):
                self.memo[key] = None
        if self.memo[key] is None:
            raise Abort
        return self.memo[key]

    def run(self, name, args, depth):
        params, body = self.raw[name]
        env, pending = dict(zip(params, args)), []
        labels = {l.strip()[:-1]: i for i, l in enumerate(body) if l.strip().endswith(':')}

        def val(v):
            return int(v) if CONST_RE.match(v) else env[v]
        pc = 0
        while pc < len(body):
            self.steps += 1
            self.total += 1
            if self.steps > STEPS or self.total > TOTAL_STEPS:
                raise Abort
            w = body[pc].split()
            pc += 1
            if w[0].endswith(':'):
                continue
            if w[0] == 'param':
                pending.append(val(w[1]))
            elif w[0] == 'goto':
                pc = labels[w[1]]
            elif w[0] in ('if', 'ifFalse'):
                if bool(val(w[1])) == (w[0] == 'if'):
                    pc = labels[w[3]]
            elif w[0] == 'return':
                return val(w[1])
            elif w[2] == 'call':
                n = int(w[4])
                a, pending = pending[len(pending) - n:], pending[:len(pending) - n]
                env[w[0]] = self.call_value(w[3][:-1], a, depth + 1)
            else:
                rhs = [x if x in ARITH or x in CMP or x in '-!' else str(val(x)) for x in w[2:]]
                v = constant(rhs)
                if v is None:                                # a division by zero, ...
                    raise Abort
                env[w[0]] = int(v)
        raise Abort

    def fold_calls(self, body):
        """`param c1 ... param cn; t = call f, n` with constants -> `t = result` where possible."""
        out = []
        for line in body:
            w = line.split()
            if len(w) == 5 and w[2] == 'call' and w[3][:-1] in self.pure:
                n = int(w[4])
                prm = [p.split() for p in out[len(out) - n:]] if n else []
                if len(prm) == n and all(p[0] == 'param' and CONST_RE.match(p[1]) for p in prm):
                    self.steps = 0
                    try:
                        v = self.call_value(w[3][:-1], [int(p[1]) for p in prm])
                    except Abort:
                        v = None
                    if v is not None:
                        del out[len(out) - n:]
                        out.append(f'{w[0]} = {v}')
                        continue
            out.append(line)
        return out

    def type_of(self, v):
        if PLACEHOLDER_RE.fullmatch(v):
            return 'str'
        if CONST_RE.match(v):
            return 'i32'
        return self.types.get(v, 'i32')

    def is_str(self, v):
        return self.type_of(v) == 'str'

    def is_ref(self, v):
        return self.type_of(v) in REFERENCE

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
        m = PLACEHOLDER_RE.fullmatch(v)
        if m:
            self.ins(f'ldc {self.strings[int(m.group(1))]}', +1)
        elif CONST_RE.match(v):
            self.ins(push_const(int(v)), +1)
        else:
            self.ins(slot_op('aload' if self.is_ref(v) else 'iload', self.m.slots[v]), +1)

    def load_pair(self, a, op, b):
        self.load(a)
        self.load(b)
        # +, *, ==, != on ints do not care about the order; str + str (concatenation) does
        commutes = op in ('+', '*', '==', '!=') and not self.is_str(a)
        if b in self.m.on_stack and a not in self.m.on_stack and not commutes:
            self.ins('swap')                     # b was there first: restore the order a, b

    def store(self, name):
        self.ins(slot_op('astore' if self.is_ref(name) else 'istore', self.m.slots[name]), -1)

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
                self.ins('areturn' if self.is_ref(w[1]) else 'ireturn', -1)
        elif w[0] == 'setelem':                              # a[i] = v
            for v in w[1:4]:
                self.load(v)
            self.ins('iastore', -3)
        elif w[0] in PRINT_DESC:
            swap = w[1] in self.m.on_stack                   # value is below the PrintStream
            self.ins('getstatic java/lang/System out Ljava/io/PrintStream;', +1)
            if swap:
                self.ins('swap')
            self.load(w[1])
            self.ins(f"invokevirtual java/io/PrintStream println ({PRINT_DESC[w[0]]})V", -2)

    def assign(self, x, rhs):
        if rhs[0] == 'call':                                 # x = call f, n
            self.call(rhs[1].rstrip(','), int(rhs[2]))
        elif len(rhs) == 1:                                  # x = y
            self.load(rhs[0])
        elif rhs[0] in ARRAY_OPS:                            # newarray n / len a / copy a
            self.load(rhs[1])
            for text in ARRAY_OPS[rhs[0]]:
                self.ins(text)                               # each leaves one value for the one read
        elif len(rhs) == 3 and rhs[1] == '@':                # x = a @ i  (a[i])
            self.load_pair(*rhs)
            self.ins('iaload', -1)
        elif len(rhs) == 2:                                  # x = - y  /  x = ! y
            if rhs[0] == '-':
                self.load(rhs[1])
                self.ins('ineg')
            else:
                self.load(rhs[1])                            # operand first: it may be on the stack
                self.ins('iconst_1', +1)
                self.ins('ixor', -1)                         # !y == y ^ 1
        elif rhs[1] == '+' and self.is_str(x):               # x = a + b on strs: a.concat(b)
            self.load_pair(*rhs)
            self.ins(CONCAT, -1)
        elif rhs[1] in ARITH:                                # x = a op b
            self.load_pair(*rhs)
            self.ins(ARITH[rhs[1]], -1)
        elif self.is_str(rhs[0]):                            # x = a == b / a != b on strs
            self.load_pair(*rhs)
            self.ins(EQUALS, -1)                             # leaves 1 / 0 already
            if rhs[1] == '!=':
                self.ins('iconst_1', +1)
                self.ins('ixor', -1)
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
        if self.is_str(a):                       # strs (== / !=): equals, then test its 1 / 0
            self.load_pair(a, op, b)
            self.ins(EQUALS, -1)
            jump_if_equal = (n[0] == 'if') == (op == '==')
            self.ins(f"{'ifne' if jump_if_equal else 'ifeq'} {n[3]}", -1)
            return True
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
        self.types = self.all_types.get(name, {})
        self.strings = []                        # placeholder $k -> the literal "..."

        def hide(match):
            self.strings.append(match.group())
            return f'${len(self.strings) - 1}'
        body = [split_elements(STRING_RE.sub(hide, line)) for line in body]
        body = fold(body)
        while True:                              # a call's result may make the next call constant
            folded = self.fold_calls(body)
            if folded == body:
                break
            body = fold(folded)
        body = tidy(reachable(decide_branches(body)))
        self.callees = calls(body)
        self.m = Method(f, header, body)
        self.lines(body)
        last = self.m.code[-1].split()[0] if self.m.code else ''
        if last not in ('return', 'ireturn', 'areturn', 'goto'):
            # 09 guarantees no path falls through here; the JVM still needs the code not to end
            # on a label (e.g. after if/else that both return), so close it with a dead return
            if f['returnType'] is None:
                self.ins('return')
            elif f['returnType'] in REFERENCE:
                self.ins('aconst_null', +1)
                self.ins('areturn', -1)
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
            text = PLACEHOLDER_RE.sub(lambda m: self.strings[int(m.group(1))], line.strip())
            w = text.split()
            if w[0] == 'setelem':                    # show the 3AC as it is in the .tac
                text = f'{w[1]}[{w[2]}] = {w[3]}'
            elif len(w) == 5 and w[3] == '@':
                text = f'{w[0]} = {w[2]}[{w[4]}]'
            self.m.code.append(f'        ; {text}')


def generate(ast, tac_text, types=None):
    """AST (from semantic.py) + 3AC text and type table (from tac.py) -> Main.j text.
    Without a type table every 3AC name is taken as an int."""
    funcs, header, body = [], None, []
    for line in tac_text.split('\n'):
        if line.startswith('func '):
            header, body = line, []
        elif line == 'endfunc':
            funcs.append((header, body))
        elif line.strip():
            body.append(line)
    raw = {}
    for header, body in funcs:
        m = FUNC_RE.match(header)
        raw[m.group(1)] = ([p for p in m.group(2).split(', ') if p], body)
    g = JGen(ast, types or {}, raw)
    methods, callees = {}, {}
    for header, body in funcs:
        name = FUNC_RE.match(header).group(1)
        methods[name] = g.method(header, body)
        callees[name] = g.callees
    live, todo = set(), ['main']             # a function nothing reachable from main calls is dropped
    while todo:
        n = todo.pop()
        if n in methods and n not in live:
            live.add(n)
            todo += callees[n]
    out = ['.version 49 0', '.class public Main', '.super java/lang/Object', '']
    for name in methods:
        if name in live:
            out += methods[name]
    out.append('.end class')
    return '\n'.join(out) + '\n'
