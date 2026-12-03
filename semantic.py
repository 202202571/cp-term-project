"""Semantic analysis (09) over the AST built by parser.py (07).

Fills in the 09 fields in place -- `type` on every expression, `id` on Param/VarDecl,
`decl` on Identifier -- and produces the log lines that follow ACCEPT.
Error positions (token line N) follow the examples: the node that receives a value
(let / if / while / return / print / call / assignment target), the function name
for MISSING_RETURN, the operator for operand errors.
"""
from collections import namedtuple

Var = namedtuple('Var', ['id', 'type', 'mutable'])

COMPARE = {'==', '!=', '<', '<=', '>', '>='}
ARITH = {'+', '-', '*', '/'}
LOGIC = {'&&', '||'}
ADDABLE = {'i32', 'str'}     # `+` adds i32s or concatenates strs
EQUATABLE = {'i32', 'bool', 'str'}  # `==` / `!=`; strs compare by content (String.equals)
PRINTABLE = {'i32', 'bool', 'str'}  # print of an array is an error (as `{}` in Rust)
ARRAY = '[i32]'


class SemanticError(Exception):
    def __init__(self, line, code, msg):
        super().__init__(f"ERROR at {line}: {code} {msg}")


def signature(f):
    s = f"{f['name']}({', '.join(p['type'] for p in f['params'])})"
    return s + (f" -> {f['returnType']}" if f['returnType'] else '')


def breaks_out(s):
    """True if a `break` in this statement leaves the loop that holds it (breaks inside a
    nested loop leave that loop only)."""
    k = s['node']
    if k == 'BreakStmt':
        return True
    if k == 'Block':
        return any(breaks_out(x) for x in s['stmts'])
    if k == 'IfStmt':
        return breaks_out(s['then']) or (s['else'] is not None and breaks_out(s['else']))
    return False


def always_returns(s):
    """A Block returns if one of its statements does; an `if` only with an `else`
    where both branches return; a `while` / `for` never counts; a `loop` without a
    `break` never ends, so the code after it is not reached."""
    k = s['node']
    if k == 'ReturnStmt':
        return True
    if k == 'LoopStmt':
        return not breaks_out(s['body'])
    if k == 'Block':
        return any(always_returns(x) for x in s['stmts'])
    if k == 'IfStmt':
        return s['else'] is not None and always_returns(s['then']) and always_returns(s['else'])
    return False


class Analyzer:
    def __init__(self, where):
        self.where = where
        self.log = []
        self.depth = 0

    def line(self, node):
        return self.where[id(node)]

    def emit(self, text):
        self.log.append('  ' * self.depth + text)

    def fail(self, node, code, msg):
        raise SemanticError(self.line(node), code, msg)

    # ---- program / functions ----

    def program(self, prog):
        self.funcs = {}
        for f in prog['functions']:
            if f['name'] in self.funcs:
                self.fail(f, 'DUPLICATE', f"function '{f['name']}' is defined more than once")
            self.funcs[f['name']] = f
        self.emit('functions: ' + (', '.join(signature(f) for f in prog['functions']) or '(none)'))

        main = self.funcs.get('main')
        if main is None:
            self.fail(prog, 'MAIN', 'no main function')
        if main['params'] or main['returnType']:
            self.fail(main, 'MAIN', "main must take no parameters and return nothing")

        for f in prog['functions']:
            self.function(f)
        self.emit('OK')

    def function(self, f):
        self.emit(f"fn {f['name']}")
        self.depth = 1
        self.next_id = 0
        self.ret = f['returnType']
        self.loops = 0                       # how many loops enclose the statement being checked
        self.scopes = [{}]
        for p in f['params']:
            if p['name'] in self.scopes[0]:
                self.fail(p, 'DUPLICATE', f"parameter '{p['name']}' is declared more than once")
            self.declare(p, p['type'], 'param')
        self.block(f['body'], nested=False)  # body shares the params' log depth
        if f['returnType'] and not always_returns(f['body']):
            self.fail(f, 'MISSING_RETURN', f"'{f['name']}' does not return a value on every path")
        self.depth = 0

    # ---- scopes ----

    def declare(self, node, typ, kind):
        node['id'] = self.next_id
        self.next_id += 1
        mutable = node.get('mutable', False)  # params are never mutable
        self.scopes[-1][node['name']] = Var(node['id'], typ, mutable)
        self.emit(f"declare {'mut ' if mutable else ''}{node['name']} #{node['id']} : {typ} ({kind})")

    def lookup(self, name):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def block(self, b, nested=True):
        self.scopes.append({})
        self.depth += nested
        for s in b['stmts']:
            self.stmt(s)
        self.depth -= nested
        self.scopes.pop()

    # ---- statements ----

    def stmt(self, s):
        k = s['node']
        if k == 'VarDecl':
            t = self.expr(s['init'])  # init first: `let x = x + 1` reads the old x
            if t is None:
                self.fail(s, 'TYPE_MISMATCH', f"'{s['name']}' is initialized with no value")
            if s['type'] and s['type'] != t:
                self.fail(s, 'TYPE_MISMATCH', f"'{s['name']}' is declared {s['type']} but initialized with {t}")
            self.declare(s, s['type'] or t, 'let')
        elif k == 'IfStmt':
            self.condition(s, 'if')
            self.block(s['then'])
            if s['else'] is not None:
                if s['else']['node'] == 'IfStmt':
                    self.stmt(s['else'])  # `else if` logs at the same depth as the first `if`
                else:
                    self.block(s['else'])
        elif k == 'WhileStmt':
            self.condition(s, 'while')
            self.in_loop(s['body'])
        elif k == 'ForStmt':
            for part in ('start', 'end'):    # both ends are evaluated before the loop variable exists
                t = self.expr(s[part])
                if t != 'i32':
                    self.fail(s, 'TYPE_MISMATCH', f"for range must be i32 but got {t or 'no value'}")
            self.scopes.append({})           # the loop variable: immutable i32, visible in the body only
            self.depth += 1
            self.declare(s, 'i32', 'for')
            self.in_loop(s['body'], nested=False)
            self.depth -= 1
            self.scopes.pop()
        elif k == 'LoopStmt':
            self.in_loop(s['body'])
        elif k in ('BreakStmt', 'ContinueStmt'):
            if not self.loops:
                self.fail(s, 'OUTSIDE_LOOP', f"'{'break' if k == 'BreakStmt' else 'continue'}' is not inside a loop")
        elif k == 'ReturnStmt':
            t = self.expr(s['value']) if s['value'] is not None else None
            if t != self.ret:
                want = self.ret or 'no value'
                got = t or 'no value'
                self.fail(s, 'TYPE_MISMATCH', f"return expects {want} but got {got}")
        elif k == 'PrintStmt':
            t = self.expr(s['value'])
            if t is None:
                self.fail(s, 'TYPE_MISMATCH', 'print needs a value')
            if t not in PRINTABLE:
                self.fail(s, 'TYPE_MISMATCH', f"print cannot print {t}")
        elif k == 'ExprStmt':
            self.expr(s['expr'])

    def in_loop(self, body, nested=True):
        self.loops += 1
        self.block(body, nested)
        self.loops -= 1

    def condition(self, s, kw):
        t = self.expr(s['cond'])
        if t != 'bool':
            self.fail(s, 'TYPE_MISMATCH', f"{kw} condition must be bool, got {t or 'no value'}")

    # ---- expressions ----

    def expr(self, e):
        t = getattr(self, 'e_' + e['node'])(e)
        e['type'] = t
        return t

    def e_IntLiteral(self, e):
        return 'i32'

    def e_BoolLiteral(self, e):
        return 'bool'

    def e_StringLiteral(self, e):
        return 'str'

    def e_ArrayLiteral(self, e):
        for x in e['elements']:
            t = self.expr(x)
            if t != 'i32':
                self.fail(e, 'TYPE_MISMATCH', f"array element must be i32 but got {t or 'no value'}")
        return ARRAY

    def e_ArrayRepeat(self, e):
        t = self.expr(e['value'])
        if t != 'i32':
            self.fail(e, 'TYPE_MISMATCH', f"array element must be i32 but got {t or 'no value'}")
        n = self.expr(e['count'])
        if n != 'i32':
            self.fail(e, 'TYPE_MISMATCH', f"array length must be i32 but got {n or 'no value'}")
        return ARRAY

    def e_IndexExpr(self, e):
        at = self.expr(e['array'])
        if at != ARRAY:
            self.fail(e, 'TYPE_MISMATCH', f"cannot index {at or 'no value'}")
        it = self.expr(e['index'])
        if it != 'i32':
            self.fail(e, 'TYPE_MISMATCH', f"array index must be i32 but got {it or 'no value'}")
        return 'i32'

    def e_LenExpr(self, e):
        at = self.expr(e['array'])
        if at != ARRAY:
            self.fail(e, 'TYPE_MISMATCH', f"len() needs {ARRAY} but got {at or 'no value'}")
        return 'i32'

    def e_ParenExpr(self, e):
        return self.expr(e['expr'])

    def e_Identifier(self, e):
        v = self.lookup(e['name'])
        if v is None:
            self.fail(e, 'UNDECLARED_VAR', f"'{e['name']}' is not declared")
        e['decl'] = v.id
        self.emit(f"use {e['name']} (token {self.line(e)}) -> #{v.id}")
        return v.type

    def e_CallExpr(self, e):
        name = e['name']
        if self.lookup(name) is not None:
            self.fail(e, 'NOT_A_FUNCTION', f"'{name}' is a variable, not a function")
        f = self.funcs.get(name)
        if f is None:
            self.fail(e, 'UNDECLARED_FUNC', f"function '{name}' is not declared")
        if len(e['args']) != len(f['params']):
            self.fail(e, 'TYPE_MISMATCH',
                      f"'{name}' takes {len(f['params'])} argument(s) but {len(e['args'])} given")
        for a, p in zip(e['args'], f['params']):
            t = self.expr(a)
            if t != p['type']:
                self.fail(e, 'TYPE_MISMATCH',
                          f"argument '{p['name']}' of '{name}' expects {p['type']} but got {t or 'no value'}")
        return f['returnType']

    def e_AssignExpr(self, e):
        target = e['target']
        while target['node'] == 'ParenExpr':  # `(x) = ...` assigns to x
            target = target['expr']
        if target['node'] == 'IndexExpr':
            return self.assign_element(e, target)
        if target['node'] != 'Identifier' or (
                self.lookup(target['name']) is None and target['name'] in self.funcs):
            self.fail(target, 'INVALID_ASSIGN', 'left side of = is not a variable')
        tt = self.expr(e['target'])  # resolves the name (UNDECLARED_VAR) and logs the use
        if not self.lookup(target['name']).mutable:
            self.fail(target, 'IMMUTABLE_ASSIGN',
                      f"cannot assign twice to immutable variable '{target['name']}'")
        vt = self.expr(e['value'])
        if vt != tt:
            self.fail(target, 'TYPE_MISMATCH',
                      f"'{target['name']}' is {tt} but assigned {vt or 'no value'}")
        return None  # an assignment has no value

    def assign_element(self, e, target):
        """a[i] = v: a must be a `let mut` array variable, v an i32."""
        base = target['array']
        while base['node'] == 'ParenExpr':
            base = base['expr']
        if base['node'] != 'Identifier' or (
                self.lookup(base['name']) is None and base['name'] in self.funcs):
            self.fail(target, 'INVALID_ASSIGN', 'left side of = is not a variable')
        self.expr(e['target'])  # resolves a (UNDECLARED_VAR), checks a[i], logs the use
        if not self.lookup(base['name']).mutable:
            self.fail(target, 'IMMUTABLE_ASSIGN',
                      f"cannot assign to an element of immutable variable '{base['name']}'")
        vt = self.expr(e['value'])
        if vt != 'i32':
            self.fail(target, 'TYPE_MISMATCH',
                      f"element of '{base['name']}' is i32 but assigned {vt or 'no value'}")
        return None

    def e_BinaryExpr(self, e):
        op, left = e['op'], e['left']
        if op in COMPARE and left['node'] == 'BinaryExpr' and left['op'] in COMPARE:
            self.fail(e, 'CHAINED_COMPARISON', 'comparison operators cannot be chained')
        lt = self.expr(left)
        rt = self.expr(e['right'])
        if op == '+':
            ok = lt == rt and lt in ADDABLE
        elif op in ARITH or op in COMPARE - {'==', '!='}:
            ok = lt == rt == 'i32'
        elif op in LOGIC:
            ok = lt == rt == 'bool'
        else:  # == / != : same type, and both must be values
            ok = lt == rt and lt in EQUATABLE
        if not ok:
            self.fail(e, 'TYPE_MISMATCH', f"'{op}' cannot be applied to {lt or 'no value'} and {rt or 'no value'}")
        if op == '+':
            return lt  # i32 + i32 -> i32, str + str -> str
        return 'i32' if op in ARITH else 'bool'

    def e_UnaryExpr(self, e):
        t = self.expr(e['operand'])
        want = 'i32' if e['op'] == '-' else 'bool'
        if t != want:
            self.fail(e, 'TYPE_MISMATCH', f"'{e['op']}' needs {want} but got {t or 'no value'}")
        return want


def analyze(ast, where):
    """Returns (ok, log_lines). On error the last line is `ERROR at N: CODE message`."""
    a = Analyzer(where)
    try:
        a.program(ast)
        return True, a.log
    except SemanticError as e:
        return False, a.log + [str(e)]
