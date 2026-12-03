import re

KEYWORDS = {
    'fn': 'FN',
    'let': 'LET',
    'mut': 'MUT',
    'if': 'IF',
    'else': 'ELSE',
    'while': 'WHILE',
    'for': 'FOR',
    'in': 'IN',
    'loop': 'LOOP',
    'break': 'BREAK',
    'continue': 'CONTINUE',
    'return': 'RETURN',
    'print': 'PRINT',
    'i32': 'I32',
    'bool': 'BOOL',
    'true': 'TRUE',
    'false': 'FALSE',
}

TOKEN_SPEC = [
    ('BLOCK_COMMENT', r'/\*.*?\*/'),
    ('LINE_COMMENT', r'//[^\n]*'),
    ('WS', r'[ \t\r\n]+'),
    # "..." of printable ASCII; escapes \n \t \" \\ only. An unterminated string, a line
    # break, another escape or a non-ASCII character inside makes `"` an ERROR_CHAR.
    ('STRING', r'"(?:[ !#-\[\]-~]|\\[nt"\\])*"'),
    ('ARROW', r'->'),
    ('EQ', r'=='),
    ('NEQ', r'!='),
    ('LE', r'<='),
    ('GE', r'>='),
    ('AND', r'&&'),
    ('OR', r'\|\|'),
    ('LT', r'<'),
    ('GT', r'>'),
    ('ASSIGN', r'='),
    ('PLUS', r'\+'),
    ('MINUS', r'-'),
    ('STAR', r'\*'),
    ('SLASH', r'/'),
    ('NOT', r'!'),
    ('LPAREN', r'\('),
    ('RPAREN', r'\)'),
    ('LBRACE', r'\{'),
    ('RBRACE', r'\}'),
    ('LBRACKET', r'\['),
    ('RBRACKET', r'\]'),
    ('DOTDOT', r'\.\.'),  # the range in `for i in a..b`; before DOT so `..` is one token
    ('DOT', r'\.'),
    ('COMMA', r','),
    ('COLON', r':'),
    ('SEMI', r';'),
    ('INT', r'[0-9]+'),
    ('ID', r'[a-zA-Z_][a-zA-Z0-9_]*'),
]

MASTER_RE = re.compile(
    '|'.join(f'(?P<{name}>{pattern})' for name, pattern in TOKEN_SPEC),
    re.DOTALL,
)

SKIP_KINDS = {'WS', 'LINE_COMMENT', 'BLOCK_COMMENT'}


def tokenize(source):
    tokens = []
    pos = 0
    length = len(source)
    while pos < length:
        match = MASTER_RE.match(source, pos)
        if not match:
            tokens.append(('ERROR_CHAR', source[pos]))  # undefined character: lexing stops here
            return tokens
        kind = match.lastgroup
        value = match.group()
        pos = match.end()
        if kind in SKIP_KINDS:
            continue
        if kind == 'ID' and value in KEYWORDS:
            kind = KEYWORDS[value]
        tokens.append((kind, value))
    tokens.append(('EOF', ''))
    return tokens


def format_tokens(tokens):
    return '\n'.join(f"{kind}('{value}')" for kind, value in tokens)

