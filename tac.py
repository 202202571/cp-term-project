"""3AC generation (11) from the AST annotated by semantic.py (09).

Names: a variable/param becomes `name_id` (id from 09, unique per function, so
shadowed `let`s get distinct names); temporaries are `t1, t2, ...` and labels
`L1, L2, ...`, both counted per function. User names always carry `_id`, so they
never clash with temporaries.
"""
import re

# words tac_run.py reserves; a Mini-Rust function with one of these names gets a `_` prefix
RESERVED = {"func", "endfunc", "goto", "if", "ifFalse", "param", "call",
            "return", "print_i32", "print_bool"}


def fname(name):
    return '_' + name if name in RESERVED else name


# a string value -> its 3AC operand: "..." on one line, with the escapes the lexer accepts
QUOTE = str.maketrans({'\\': '\\\\', '"': '\\"', '\n': '\\n', '\t': '\\t'})


ARRAY = '[i32]'


def quote(text):
    return '"' + text.translate(QUOTE) + '"'


class Gen:
    def __init__(self, prog):
        self.funcs = {f['name']: f for f in prog['functions']}
        self.out = []
        self.types = {}  # 3AC function name -> {variable / param / temp: type}; not in the .tac text
        for f in prog['functions']:
            self.function(f)

    def emit(self, text):
        self.out.append('    ' + text)

    def label(self, lab):
        self.out.append(lab + ':')

    def temp(self, typ):
        self.ntemp += 1
        self.vars[f"t{self.ntemp}"] = typ
        return f"t{self.ntemp}"

    def new_label(self):
        self.nlabel += 1
        return f"L{self.nlabel}"

    # ---- functions / statements ----

    def function(self, f):
        self.ntemp = self.nlabel = 0
        self.loops = []                                   # (continue label, break label) of the enclosing loops
        self.fixed = {f"{p['name']}_{p['id']}" for p in f['params']}  # names that are never assigned
        self.vars = self.types.setdefault(fname(f['name']), {})
        for p in f['params']:
            self.vars[f"{p['name']}_{p['id']}"] = p['type']
        params = ', '.join(f"{p['name']}_{p['id']}" for p in f['params'])
        self.out.append(f"func {fname(f['name'])}({params})")
        self.block(f['body'])
        if f['returnType'] is None and self.out[-1] != '    return':
            self.emit('return')  # explicit return at the end of a function without a value
        self.out.append('endfunc')
        self.out.append('')

    def block(self, b):
        for s in b['stmts']:
            self.stmt(s)

    def stmt(self, s):
        k = s['node']
        if k == 'VarDecl':
            v = self.expr(s['init'])
            self.vars[f"{s['name']}_{s['id']}"] = s['type'] or s['init']['type']
            if not s['mutable']:
                self.fixed.add(f"{s['name']}_{s['id']}")
            self.emit(f"{s['name']}_{s['id']} = {self.copied(s['init'], v)}")
        elif k == 'IfStmt':
            c = self.expr(s['cond'])
            l_else = self.new_label()
            self.emit(f"ifFalse {c} goto {l_else}")
            self.block(s['then'])
            if s['else'] is None:
                self.label(l_else)
            else:
                l_end = self.new_label()
                self.emit(f"goto {l_end}")
                self.label(l_else)
                if s['else']['node'] == 'IfStmt':  # else if
                    self.stmt(s['else'])
                else:
                    self.block(s['else'])
                self.label(l_end)
        elif k == 'WhileStmt':
            l_top, l_end = self.new_label(), self.new_label()
            self.label(l_top)
            c = self.expr(s['cond'])
            self.emit(f"ifFalse {c} goto {l_end}")
            self.loop_body(s['body'], l_top, l_end)       # `continue` re-tests the condition
            self.emit(f"goto {l_top}")
            self.label(l_end)
        elif k == 'ForStmt':
            self.for_stmt(s)
        elif k == 'LoopStmt':
            l_top, l_end = self.new_label(), self.new_label()
            self.label(l_top)
            self.loop_body(s['body'], l_top, l_end)
            self.emit(f"goto {l_top}")
            self.label(l_end)
        elif k in ('BreakStmt', 'ContinueStmt'):
            l_continue, l_break = self.loops[-1]
            self.emit(f"goto {l_break if k == 'BreakStmt' else l_continue}")
        elif k == 'ReturnStmt':
            if s['value'] is None:
                self.emit('return')
            else:
                self.emit(f"return {self.expr(s['value'])}")
        elif k == 'PrintStmt':
            v = self.expr(s['value'])
            kind = {'bool': 'bool', 'str': 'str'}.get(s['value']['type'], 'i32')
            self.emit(f"print_{kind} {v}")
        elif k == 'ExprStmt':
            self.expr(s['expr'])

    def loop_body(self, body, l_continue, l_break):
        self.loops.append((l_continue, l_break))          # what `continue` / `break` jump to
        self.block(body)
        self.loops.pop()

    def for_stmt(self, s):
        """for i in a..b { body }:  i = a; end = b (once); the test is repeated before each round
        and `continue` goes to the step i = i + 1."""
        name = f"{s['name']}_{s['id']}"
        a = self.expr(s['start'])
        b = self.expr(s['end'])
        self.vars[name] = 'i32'
        self.fixed.add(name)                              # the loop variable is assigned by the loop only
        self.emit(f"{name} = {a}")
        if not (b.lstrip('-').isdigit() or re.fullmatch(r't\d+', b) or b in self.fixed):  # a variable the body may change
            end = self.temp('i32')
            self.emit(f"{end} = {b}")
            b = end
        l_top, l_step, l_end = self.new_label(), self.new_label(), self.new_label()
        self.label(l_top)
        c = self.temp('bool')
        self.emit(f"{c} = {name} < {b}")
        self.emit(f"ifFalse {c} goto {l_end}")
        self.loop_body(s['body'], l_step, l_end)
        self.label(l_step)
        t = self.temp('i32')
        self.emit(f"{t} = {name} + 1")
        self.emit(f"{name} = {t}")
        self.emit(f"goto {l_top}")
        self.label(l_end)

    # ---- expressions: return the operand (constant, name or temp) holding the value ----

    def expr(self, e):
        return getattr(self, 'e_' + e['node'])(e)

    def e_IntLiteral(self, e):
        return str(e['value'])

    def e_BoolLiteral(self, e):
        return '1' if e['value'] else '0'

    def e_StringLiteral(self, e):
        return quote(e['value'])

    def e_Identifier(self, e):
        return f"{e['name']}_{e['decl']}"

    def e_ParenExpr(self, e):
        return self.expr(e['expr'])

    def e_UnaryExpr(self, e):
        o = e['operand']
        if e['op'] == '-' and o['node'] == 'IntLiteral' and o['value'] == 2147483648:
            return '-2147483648'  # i32::MIN: the bare literal 2147483648 is not a valid 3AC constant
        v = self.expr(o)
        t = self.temp(e['type'])
        self.emit(f"{t} = {e['op']} {v}")
        return t

    def e_BinaryExpr(self, e):
        op = e['op']
        if op in ('&&', '||'):
            return self.short_circuit(e)
        l = self.expr(e['left'])
        r = self.expr(e['right'])
        t = self.temp(e['type'])
        self.emit(f"{t} = {l} {op} {r}")
        return t

    def short_circuit(self, e):
        # &&: left false -> 0 without running right;  ||: left true -> 1 without running right
        is_and = e['op'] == '&&'
        l = self.expr(e['left'])
        l_short, l_end = self.new_label(), self.new_label()
        self.emit(f"{'ifFalse' if is_and else 'if'} {l} goto {l_short}")
        r = self.expr(e['right'])
        t = self.temp(e['type'])
        self.emit(f"{t} = {r}")
        self.emit(f"goto {l_end}")
        self.label(l_short)
        self.emit(f"{t} = {'0' if is_and else '1'}")
        self.label(l_end)
        return t

    def e_CallExpr(self, e):
        args = [self.expr(a) for a in e['args']]  # all args first, then the params
        for a in args:
            self.emit(f"param {a}")
        call = f"call {fname(e['name'])}, {len(args)}"
        if self.funcs[e['name']]['returnType'] is None:
            self.emit(call)
            return None
        t = self.temp(e['type'])
        self.emit(f"{t} = {call}")
        return t

    def e_AssignExpr(self, e):
        target = e['target']
        while target['node'] == 'ParenExpr':
            target = target['expr']
        v = self.expr(e['value'])                  # as in Rust, the assigned value comes first
        if target['node'] == 'IndexExpr':          # a[i] = v
            a = self.expr(target['array'])
            i = self.expr(target['index'])
            self.emit(f"{a}[{i}] = {v}")
            return None
        self.emit(f"{target['name']}_{target['decl']} = {self.copied(e['value'], v)}")
        return None

    def copied(self, node, v):
        """An array stored into a variable is that variable's own copy, as arrays are values in
        Rust: `let b = a; a[0] = 9;` leaves b as it was. A new array needs no copy."""
        while node['node'] == 'ParenExpr':
            node = node['expr']
        if node['type'] != ARRAY or node['node'] in ('ArrayLiteral', 'ArrayRepeat'):
            return v
        return f"copy {v}"

    # ---- arrays: t = newarray n / t = a[i] / a[i] = v / t = len a / x = copy a ----

    def e_ArrayLiteral(self, e):
        t = self.temp(ARRAY)
        self.emit(f"{t} = newarray {len(e['elements'])}")
        for k, x in enumerate(e['elements']):
            self.emit(f"{t}[{k}] = {self.expr(x)}")
        return t

    def e_ArrayRepeat(self, e):
        v = self.expr(e['value'])                  # evaluated once, like Rust's [v; n]
        n = self.expr(e['count'])
        t = self.temp(ARRAY)
        self.emit(f"{t} = newarray {n}")
        if v != '0':                               # a new JVM array is already all zeros
            i, c = self.temp('i32'), self.temp('bool')
            l_top, l_end = self.new_label(), self.new_label()
            self.emit(f"{i} = 0")
            self.label(l_top)
            self.emit(f"{c} = {i} < {n}")
            self.emit(f"ifFalse {c} goto {l_end}")
            self.emit(f"{t}[{i}] = {v}")
            self.emit(f"{i} = {i} + 1")
            self.emit(f"goto {l_top}")
            self.label(l_end)
        return t

    def e_IndexExpr(self, e):
        a = self.expr(e['array'])
        i = self.expr(e['index'])
        t = self.temp('i32')
        self.emit(f"{t} = {a}[{i}]")
        return t

    def e_LenExpr(self, e):
        a = self.expr(e['array'])
        t = self.temp('i32')
        self.emit(f"{t} = len {a}")
        return t


def generate(ast):
    """AST (already analyzed by semantic.py) -> 3AC text."""
    return '\n'.join(Gen(ast).out)


def generate_with_types(ast):
    """Like generate(), plus {3AC function name: {name: type}} for every variable, parameter
    and temporary (the code generator needs it to choose int or reference instructions)."""
    g = Gen(ast)
    return '\n'.join(g.out), g.types
