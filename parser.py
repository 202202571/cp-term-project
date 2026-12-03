import re
from collections import namedtuple

Token = namedtuple('Token', ['kind', 'value', 'line'])

EXPR_START = {'ID', 'INT', 'STRING', 'TRUE', 'FALSE', 'LPAREN', 'LBRACKET', 'MINUS', 'NOT'}
STMT_START = {'LET', 'IF', 'WHILE', 'FOR', 'LOOP', 'BREAK', 'CONTINUE', 'RETURN', 'PRINT'} | EXPR_START
EQUALITY_OPS = {'EQ', 'NEQ', 'LT', 'LE', 'GT', 'GE'}
# `str` is a type name, not a keyword: it is an ID token, so `str` can still name a variable
TYPE_NAMES = {'str'}
ESCAPES = {'n': '\n', 't': '\t', '"': '"', '\\': '\\'}


def unescape(lexeme):
    """STRING token text (with quotes) -> the characters it stands for."""
    return re.sub(r'\\(.)', lambda m: ESCAPES[m.group(1)], lexeme[1:-1])


class ParseError(Exception):
    def __init__(self, line, token_str):
        super().__init__(f"ERROR at {line}: {token_str}")
        self.line = line
        self.token_str = token_str


class Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0
        self.depth = 0
        self.lines = []
        self.where = {}  # id(node) -> token line, used by semantic.py for "ERROR at N"

    def mark(self, node, tok):
        self.where[id(node)] = tok.line
        return node

    def cur(self):
        if self.pos >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[self.pos]

    def at(self, kind):
        return self.cur().kind == kind

    def enter(self, name):
        self.lines.append('  ' * self.depth + name)
        self.depth += 1

    def exit(self):
        self.depth -= 1

    def error(self):
        tok = self.cur()
        raise ParseError(tok.line, f"{tok.kind}('{tok.value}')")

    def match(self, kind):
        tok = self.cur()
        if tok.kind != kind:
            self.error()
        self.lines.append('  ' * self.depth + f"{tok.kind}('{tok.value}')")
        self.pos += 1
        return tok

    # ---- program / decl ----

    def program(self):
        self.enter('program')
        first = self.cur()
        functions = []
        while self.at('FN'):
            functions.append(self.decl())
        self.match('EOF')
        self.exit()
        return self.mark({"node": "Program", "functions": functions}, first)

    def decl(self):
        self.enter('decl')
        node = self.fnDecl()
        self.exit()
        return node

    def fnDecl(self):
        self.enter('fnDecl')
        self.match('FN')
        name_tok = self.match('ID')
        self.match('LPAREN')
        params = []
        if self.at('ID'):
            params = self.params()
        self.match('RPAREN')
        returnType = None
        if self.at('ARROW'):
            self.match('ARROW')
            returnType = self.type_()
        body = self.block()
        self.exit()
        return self.mark({"node": "FnDecl", "name": name_tok.value, "params": params,
                          "returnType": returnType, "body": body}, name_tok)

    def params(self):
        self.enter('params')
        ps = [self.param()]
        while self.at('COMMA'):
            self.match('COMMA')
            ps.append(self.param())
        self.exit()
        return ps

    def param(self):
        self.enter('param')
        name_tok = self.match('ID')
        self.match('COLON')
        type_ = self.type_()
        self.exit()
        return self.mark({"node": "Param", "name": name_tok.value, "type": type_, "id": None}, name_tok)

    def type_(self):
        self.enter('type')
        if self.cur().kind in ('I32', 'BOOL'):
            tok = self.match(self.cur().kind)
        elif self.at('ID') and self.cur().value in TYPE_NAMES:
            tok = self.match('ID')
        elif self.at('LBRACKET'):                # [i32]: the only array type
            self.match('LBRACKET')
            self.match('I32')
            self.match('RBRACKET')
            self.exit()
            return '[i32]'
        else:
            self.error()
        self.exit()
        return tok.value

    def block(self):
        self.enter('block')
        self.match('LBRACE')
        stmts = []
        while self.cur().kind in STMT_START:
            stmts.append(self.stmt())
        self.match('RBRACE')
        self.exit()
        return {"node": "Block", "stmts": stmts}

    # ---- statements ----

    def stmt(self):
        self.enter('stmt')
        k = self.cur().kind
        if k == 'LET':
            node = self.letStmt()
        elif k == 'IF':
            node = self.ifStmt()
        elif k == 'WHILE':
            node = self.whileStmt()
        elif k == 'FOR':
            node = self.forStmt()
        elif k == 'LOOP':
            node = self.loopStmt()
        elif k in ('BREAK', 'CONTINUE'):
            node = self.jumpStmt()
        elif k == 'RETURN':
            node = self.returnStmt()
        elif k == 'PRINT':
            node = self.printStmt()
        elif k in EXPR_START:
            node = self.exprStmt()
        else:
            self.error()
        self.exit()
        return node

    def letStmt(self):
        self.enter('letStmt')
        let_tok = self.match('LET')
        mutable = False
        if self.at('MUT'):
            self.match('MUT')
            mutable = True
        name = self.match('ID').value
        type_ = None
        if self.at('COLON'):
            self.match('COLON')
            type_ = self.type_()
        self.match('ASSIGN')
        init = self.expr()
        self.match('SEMI')
        self.exit()
        return self.mark({"node": "VarDecl", "name": name, "mutable": mutable,
                          "type": type_, "id": None, "init": init}, let_tok)

    def ifStmt(self):
        self.enter('ifStmt')
        if_tok = self.match('IF')
        cond = self.expr()
        then = self.block()
        else_ = None
        if self.at('ELSE'):
            self.match('ELSE')
            if self.at('LBRACE'):
                else_ = self.block()
            elif self.at('IF'):
                else_ = self.ifStmt()
            else:
                self.error()
        self.exit()
        return self.mark({"node": "IfStmt", "cond": cond, "then": then, "else": else_}, if_tok)

    def whileStmt(self):
        self.enter('whileStmt')
        while_tok = self.match('WHILE')
        cond = self.expr()
        body = self.block()
        self.exit()
        return self.mark({"node": "WhileStmt", "cond": cond, "body": body}, while_tok)

    def forStmt(self):                           # for i in a..b { ... }
        self.enter('forStmt')
        for_tok = self.match('FOR')
        name_tok = self.match('ID')
        self.match('IN')
        start = self.expr()
        self.match('DOTDOT')
        end = self.expr()
        body = self.block()
        self.exit()
        return self.mark({"node": "ForStmt", "name": name_tok.value, "id": None,
                          "start": start, "end": end, "body": body}, for_tok)

    def loopStmt(self):                          # loop { ... }
        self.enter('loopStmt')
        loop_tok = self.match('LOOP')
        body = self.block()
        self.exit()
        return self.mark({"node": "LoopStmt", "body": body}, loop_tok)

    def jumpStmt(self):                          # break; / continue;
        kind = self.cur().kind
        self.enter('breakStmt' if kind == 'BREAK' else 'continueStmt')
        tok = self.match(kind)
        self.match('SEMI')
        self.exit()
        return self.mark({"node": 'BreakStmt' if kind == 'BREAK' else 'ContinueStmt'}, tok)

    def returnStmt(self):
        self.enter('returnStmt')
        ret_tok = self.match('RETURN')
        value = None
        if self.cur().kind in EXPR_START:
            value = self.expr()
        self.match('SEMI')
        self.exit()
        return self.mark({"node": "ReturnStmt", "value": value}, ret_tok)

    def printStmt(self):
        self.enter('printStmt')
        print_tok = self.match('PRINT')
        self.match('LPAREN')
        value = self.expr()
        self.match('RPAREN')
        self.match('SEMI')
        self.exit()
        return self.mark({"node": "PrintStmt", "value": value}, print_tok)

    def exprStmt(self):
        self.enter('exprStmt')
        e = self.expr()
        self.match('SEMI')
        self.exit()
        return {"node": "ExprStmt", "expr": e}

    # ---- expressions (precedence low -> high: assign, ||, &&, ==, +, *, unary, primary) ----
    # each level collapses into its child when no operator of that level is seen,
    # which is what folds the precedence ladder into an AST.

    def expr(self):
        self.enter('expr')
        node = self.assignExpr()
        self.exit()
        return node

    def assignExpr(self):
        self.enter('assignExpr')
        left = self.logicalOrExpr()
        if self.at('ASSIGN'):
            optok = self.match('ASSIGN')
            right = self.assignExpr()
            left = self.mark({"node": "AssignExpr", "type": None, "target": left, "value": right}, optok)
        self.exit()
        return left

    def logicalOrExpr(self):
        self.enter('logicalOrExpr')
        left = self.logicalAndExpr()
        while self.at('OR'):
            optok = self.match('OR')
            right = self.logicalAndExpr()
            left = self.mark({"node": "BinaryExpr", "op": optok.value, "type": None,
                              "left": left, "right": right}, optok)
        self.exit()
        return left

    def logicalAndExpr(self):
        self.enter('logicalAndExpr')
        left = self.equalityExpr()
        while self.at('AND'):
            optok = self.match('AND')
            right = self.equalityExpr()
            left = self.mark({"node": "BinaryExpr", "op": optok.value, "type": None,
                              "left": left, "right": right}, optok)
        self.exit()
        return left

    def equalityExpr(self):
        self.enter('equalityExpr')
        left = self.additiveExpr()
        while self.cur().kind in EQUALITY_OPS:
            optok = self.match(self.cur().kind)
            right = self.additiveExpr()
            left = self.mark({"node": "BinaryExpr", "op": optok.value, "type": None,
                              "left": left, "right": right}, optok)
        self.exit()
        return left

    def additiveExpr(self):
        self.enter('additiveExpr')
        left = self.multiplicativeExpr()
        while self.cur().kind in ('PLUS', 'MINUS'):
            optok = self.match(self.cur().kind)
            right = self.multiplicativeExpr()
            left = self.mark({"node": "BinaryExpr", "op": optok.value, "type": None,
                              "left": left, "right": right}, optok)
        self.exit()
        return left

    def multiplicativeExpr(self):
        self.enter('multiplicativeExpr')
        left = self.unaryExpr()
        while self.cur().kind in ('STAR', 'SLASH'):
            optok = self.match(self.cur().kind)
            right = self.unaryExpr()
            left = self.mark({"node": "BinaryExpr", "op": optok.value, "type": None,
                              "left": left, "right": right}, optok)
        self.exit()
        return left

    def unaryExpr(self):
        self.enter('unaryExpr')
        if self.cur().kind in ('MINUS', 'NOT'):
            optok = self.match(self.cur().kind)
            operand = self.unaryExpr()
            node = self.mark({"node": "UnaryExpr", "op": optok.value, "type": None, "operand": operand}, optok)
        else:
            node = self.primaryExpr()
        self.exit()
        return node

    def primaryExpr(self):
        self.enter('primaryExpr')
        k = self.cur().kind
        if k == 'ID':
            tok = self.match('ID')
            name = tok.value
            if self.at('LPAREN'):
                self.match('LPAREN')
                args = []
                if self.cur().kind != 'RPAREN':
                    args = self.args()
                self.match('RPAREN')
                node = {"node": "CallExpr", "name": name, "type": None, "args": args}
            else:
                node = {"node": "Identifier", "name": name, "decl": None, "type": None}
        elif k == 'INT':
            tok = self.match('INT')
            node = {"node": "IntLiteral", "value": int(tok.value), "type": None}
        elif k == 'STRING':
            tok = self.match('STRING')
            node = {"node": "StringLiteral", "value": unescape(tok.value), "type": None}
        elif k in ('TRUE', 'FALSE'):
            tok = self.match(k)
            node = {"node": "BoolLiteral", "value": k == 'TRUE', "type": None}
        elif k == 'LPAREN':
            tok = self.match('LPAREN')
            e = self.expr()
            self.match('RPAREN')
            node = {"node": "ParenExpr", "type": None, "expr": e}
        elif k == 'LBRACKET':                    # [a, b, c]  or  [value; count]
            tok = self.match('LBRACKET')
            first = self.expr()                  # `[]` has no element type: a syntax error
            if self.at('SEMI'):
                self.match('SEMI')
                count = self.expr()
                node = {"node": "ArrayRepeat", "type": None, "value": first, "count": count}
            else:
                elements = [first]
                while self.at('COMMA'):
                    self.match('COMMA')
                    elements.append(self.expr())
                node = {"node": "ArrayLiteral", "type": None, "elements": elements}
            self.match('RBRACKET')
        else:
            self.error()
        node = self.mark(node, tok)
        # postfix a[i] / a.len(): their rules are logged only when `[` or `.` follows,
        # so programs without arrays keep exactly the same parse log
        while self.cur().kind in ('LBRACKET', 'DOT'):
            node = self.postfix(node)
        self.exit()
        return node

    def postfix(self, base):
        if self.at('LBRACKET'):
            self.enter('indexExpr')
            tok = self.match('LBRACKET')
            index = self.expr()
            self.match('RBRACKET')
            node = {"node": "IndexExpr", "type": None, "array": base, "index": index}
        else:
            self.enter('lenExpr')
            tok = self.match('DOT')
            if self.cur().value != 'len':        # .len() is the only method
                self.error()
            self.match('ID')
            self.match('LPAREN')
            self.match('RPAREN')
            node = {"node": "LenExpr", "type": None, "array": base}
        self.exit()
        return self.mark(node, tok)

    def args(self):
        self.enter('args')
        items = [self.expr()]
        while self.at('COMMA'):
            self.match('COMMA')
            items.append(self.expr())
        self.exit()
        return items


def parse(tokens):
    parser = Parser(tokens)
    try:
        ast = parser.program()
        parser.lines.append('ACCEPT')
        return parser.lines, ast, parser.where
    except ParseError as e:
        parser.lines.append(f"ERROR at {e.line}: {e.token_str}")
        return parser.lines, None, parser.where

