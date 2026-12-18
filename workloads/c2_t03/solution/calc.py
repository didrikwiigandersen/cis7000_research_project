import re

_TOK = re.compile(r"\s*(?:(\d+\.?\d*|\.\d+)|(.))")

def _tokens(s):
    out = []
    for num, op in _TOK.findall(s):
        if num:
            out.append(float(num))
        elif op.strip():
            if op not in "+-*/()":
                raise ValueError("bad char %r" % op)
            out.append(op)
    return out

def evaluate(expr):
    toks = _tokens(expr); pos = 0
    def peek():
        return toks[pos] if pos < len(toks) else None
    def take():
        nonlocal pos
        if pos >= len(toks):
            raise ValueError("unexpected end")
        pos += 1
        return toks[pos - 1]
    def expr_():
        v = term()
        while peek() in ("+", "-"):
            v = v + term() if take() == "+" else v - term()
        return v
    def term():
        v = factor()
        while peek() in ("*", "/"):
            v = v * factor() if take() == "*" else v / factor()
        return v
    def factor():
        t = take()
        if t == "-":
            return -factor()
        if t == "(":
            v = expr_()
            if take() != ")":
                raise ValueError("missing )")
            return v
        if isinstance(t, float):
            return t
        raise ValueError("unexpected %r" % t)
    v = expr_()
    if pos != len(toks):
        raise ValueError("trailing input")
    return float(v)
