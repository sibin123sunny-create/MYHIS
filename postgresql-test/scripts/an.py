"""Small SQL reader for the 57d-3 list: finds what PostgreSQL refuses or answers differently. Analysis only."""
import json, os, re, sys, collections
sys.path.insert(0, "D:/My HIS")
from hms import dbapi
S = os.path.dirname(os.path.abspath(__file__))
SCHEMA = {t.lower(): {c.lower(): v for c, v in cols.items()} for t, cols in json.load(open(S + "/schema.json")).items()}
T = {"TEXT": "text", "INTEGER": "int", "REAL": "real"}
AGG = {"count", "sum", "avg", "group_concat", "total", "max", "min"}
KW = set("select from where group having order limit offset union except intersect on join left inner cross outer as and or not is in like between case when then else end set values returning natural using over do nothing asc desc nulls distinct collate escape exists cast full right with recursive indexed conflict update insert delete into".split())

class Bad(Exception): pass
class E:  # expression
    __slots__ = ("k", "a", "t", "nn", "txt", "extra")
    def __init__(s, k, a=(), t="?", nn=False, txt="", extra=None): s.k, s.a, s.t, s.nn, s.txt, s.extra = k, list(a), t, nn, txt, extra
class Src:
    def __init__(s, alias, table, cols, base, nullable): s.alias, s.table, s.cols, s.base, s.nullable = alias, table, cols, base, nullable

class P:
    def __init__(s, sql):
        s.sql = sql
        s.t = [(k, v) for k, v in dbapi._tokens(sql) if k not in ("space", "comment")]
        s.i, s.f, s.ctes = 0, collections.defaultdict(list), [{}]
    def w(s, n=0):
        j = s.i + n
        return "" if j >= len(s.t) else (s.t[j][1].lower() if s.t[j][0] == "word" else s.t[j][1])
    def kind(s, n=0): return s.t[s.i + n][0] if s.i + n < len(s.t) else ""
    def eat(s, *ws):
        for n, x in enumerate(ws):
            if s.w(n) != x: return False
        s.i += len(ws); return True
    def need(s, x):
        if not s.eat(x): raise Bad(f"expected {x} at {s.w()!r} {' '.join(v for _, v in s.t[max(0,s.i-6):s.i+4])}")
    def ident(s):
        if s.kind() not in ("word", "name"): raise Bad(f"name expected, {s.w()!r}")
        v = s.t[s.i][1].strip('"'); s.i += 1; return v.lower()
    def text(s, a, b=None): return " ".join(v for _, v in s.t[a:b if b is not None else s.i])
    # ---- statements
    def statement(s):
        if s.eat("with"):
            s.eat("recursive")
            while True:
                n = s.ident(); names = None
                if s.eat("("):
                    names = [s.ident()]
                    while s.eat(","): names.append(s.ident())
                    s.need(")")
                s.need("as"); s.need("(")
                if names: s.ctes[0][n] = {c: ["?", 0, 0] for c in names}
                cols = s.query([]); s.need(")")
                if names: cols = dict(zip(names, cols.values()))
                s.ctes[0][n] = cols
                if not s.eat(","): break
        w = s.w()
        if w in ("select", "values", "("): s.query([])
        elif w in ("insert", "replace"): s.insert()
        elif w == "update": s.update()
        elif w == "delete":
            s.i += 1; s.need("from"); sc = [[s.table(False)]]
            if s.eat("where"): s.cond(sc)
            s.returning(sc)
        else: raise Bad("not a statement: " + w)
        s.eat(";")
        if s.i < len(s.t): raise Bad("left over: " + s.text(s.i, s.i + 8))
    def returning(s, sc):
        if s.eat("returning"):
            while True:
                if not s.eat("*"):
                    s.expr(sc)
                    if s.eat("as"): s.ident()
                if not s.eat(","): break
    def insert(s):
        s.i += 1
        if s.eat("or"): s.i += 1
        s.need("into"); t = s.ident(); cols = list(SCHEMA.get(t, {}))
        if s.eat("as"): s.ident()
        if s.eat("("):
            cols = [s.ident()]
            while s.eat(","): cols.append(s.ident())
            s.need(")")
        st = s.i
        if s.eat("values"):
            while True:
                s.need("("); n = 0
                while True:
                    e = s.expr([])
                    if n < len(cols): s.store(t, cols[n], e)
                    n += 1
                    if not s.eat(","): break
                s.need(")")
                if not s.eat(","): break
        elif s.eat("default", "values"): pass
        else:
            q = s.query([])
            for c, v in zip(cols, q.values()): s.store(t, c, E("col", t=v[0], txt=s.text(st)[:80]))
        sc = [[Src(t, t, SCHEMA.get(t, {}), True, False), Src("excluded", t, SCHEMA.get(t, {}), True, False)]]
        while s.eat("on", "conflict"):
            if s.eat("("):
                d = 1
                while d: d += (s.w() == "(") - (s.w() == ")"); s.i += 1
            if s.eat("where"): s.cond(sc)
            s.need("do")
            if s.eat("nothing"): continue
            s.need("update"); s.need("set"); s.sets(t, sc)
            if s.eat("where"): s.cond(sc)
        s.returning(sc)
    def store(s, t, c, e):
        col = SCHEMA.get(t, {}).get(c)
        if not col: return
        want = T.get(col[0], col[0])
        s.mix(want, e, f"stored in {t}.{c} ({want}): {e.txt[:70]}", store=True)
    def mix(s, want, e, what, store=False):
        num = ("int", "real")
        a, b = want, e.t
        if a in ("?", "param", "null") or b in ("?", "param", "null") or a == b: return
        if a in num and b in num: return
        if e.k == "str" and a in num:  # an unknown literal is read as the number, '' is an error
            if re.fullmatch(r"'-?\d+(\.\d+)?'", e.txt): return
        s.f["types"].append((f"{a} / {b}", what))
    def sets(s, t, sc):
        while True:
            c = s.ident()
            if s.eat("."): c = s.ident()
            s.need("="); s.store(t, c, s.expr(sc))
            if not s.eat(","): break
    def update(s):
        s.i += 1
        if s.eat("or"): s.i += 1
        src = s.table(False); s.need("set"); sc = [[src]]
        s.sets(src.table, sc)
        if s.eat("from"): s.from_(sc[0], sc)
        if s.eat("where"): s.cond(sc)
        s.returning(sc)
    # ---- queries
    def query(s, outer):
        first, blocks = s.i, []
        while True:
            if s.eat("("): blocks.append((s.query(outer), None, None, None)); s.need(")")
            elif s.w() == "values":
                s.i += 1; cols = {}
                while True:
                    s.need("("); n = 0
                    while True:
                        e = s.expr(outer); cols.setdefault(f"column{n+1}", [e.t, e.nn, 0]); n += 1
                        if not s.eat(","): break
                    s.need(")")
                    if not s.eat(","): break
                blocks.append((cols, None, None, None))
            else: blocks.append(s.select(outer))
            if s.w() in ("union", "except", "intersect"): s.i += 1; s.eat("all"); continue
            break
        cols = blocks[0][0]
        for b in blocks[1:]:
            for (n, x), y in zip(list(cols.items()), b[0].values()):
                if x[0] != y[0] and "?" not in (x[0], y[0]) and not {x[0], y[0]} <= {"int", "real"}:
                    if "null" in (x[0], y[0]) or "param" in (x[0], y[0]): x = [y[0] if x[0] in ("null", "param") else x[0], 0, 0]
                    else: s.f["types"].append((f"{x[0]} / {y[0]}", f"UNION column {n}"))
                cols[n] = [x[0], x[1] and y[1], 0]
        order = []
        if s.eat("order", "by"):
            one = len(blocks) == 1 and blocks[0][1] is not None
            sc = blocks[0][1] if one else [[]] + outer
            while True:
                st = s.i
                # an output name wins over a column in ORDER BY when it stands alone
                save = {k: len(v) for k, v in s.f.items()}
                if s.kind() == "word" and s.w() in cols and s.w(1) in (",", ")", "asc", "desc", "limit", "", "collate", "nulls", ";"):
                    c = cols[s.ident()]; e = E("out", t=c[0], nn=c[1], txt=s.text(st))
                    if s.eat("collate"): s.i += 1
                elif s.kind() == "number" and s.w(1) in (",", ")", "asc", "desc", "limit", ""):
                    c = list(cols.values())[int(s.w()) - 1]; s.i += 1; e = E("out", t=c[0], nn=c[1], txt=s.text(st))
                else:
                    e = s.expr(sc)
                    if not one: s.f["group"].append(("ORDER BY expression after UNION", e.txt))
                    self_names = [x for x in walk(e) if x.k == "col" and x.extra is None and x.txt in cols]
                    if one and self_names and e.k != "col": s.f["group"].append(("ORDER BY uses an output name inside an expression", e.txt))
                d = "desc" if s.eat("desc") else (s.eat("asc") and "asc") or "asc"
                if s.eat("nulls"): s.i += 1; e.nn = True
                for x in walk(e):
                    if x.k == "col" and x.extra is None and x.txt not in cols: s.f["unknown"].append(("name not known", x.txt))
                order.append((e, d))
                if not s.eat(","): break
        limit = False
        if s.eat("limit"):
            limit = True; s.expr([]);
            if s.eat("offset") or s.eat(","): s.expr([])
        for e, d in order:
            if not e.nn: s.f["order"].append(("LIMIT" if limit else "list", f"{e.txt} {d}", e.t))
        if blocks[0][2] and len(blocks) == 1: s.grouping(blocks[0], order)
        return cols
    def select(s, outer):
        s.need("select"); distinct = s.eat("distinct"); s.eat("all")
        a = s.i; d = 0
        while s.i < len(s.t):   # FROM is read first: the names are needed
            w = s.w()
            if w == "(": d += 1
            elif w == ")":
                if d == 0: break
                d -= 1
            elif d == 0 and w in ("from", "where", "group", "order", "limit", "union", "except", "intersect", "having"): break
            s.i += 1
        srcs = []; sc = [srcs] + outer
        if s.eat("from"): s.from_(srcs, sc)
        after = s.i; notnull = set()
        if s.eat("where"): 
            c = s.cond(sc); known(c, notnull); after = s.i
        for src in srcs:
            for al, col in notnull:
                if al == src.alias and col in src.cols: src.cols = {**src.cols, col: [src.cols[col][0], 1, src.cols[col][2]]}
            if any(al == src.alias for al, _ in notnull): src.nullable = False
        s.i = a; items, cols = [], {}
        while True:
            if s.eat("*"):
                for src in srcs:
                    for c, v in src.cols.items():
                        cols.setdefault(c, [T.get(v[0], v[0]), v[1] and not src.nullable, 0]); items.append(E("col", t=T.get(v[0], v[0]), nn=v[1], txt=f"{src.alias}.{c}", extra=(src, c, 0)))
            elif s.w(1) == "." and s.w(2) == "*":
                al = s.ident(); s.i += 2; src = next((x for x in srcs if x.alias == al), None)
                if src is None: raise Bad("no table " + al)
                for c, v in src.cols.items():
                    cols.setdefault(c, [T.get(v[0], v[0]), v[1] and not src.nullable, 0]); items.append(E("col", t=T.get(v[0], v[0]), nn=v[1], txt=f"{src.alias}.{c}", extra=(src, c, 0)))
            else:
                st = s.i; e = s.expr(sc); n = None
                if s.eat("as"): n = s.ident()
                elif s.kind() in ("word", "name") and s.w() not in KW: n = s.ident()
                if n is None: n = e.extra[1] if e.k == "col" and e.extra else e.txt.split(".")[-1].strip().lower()
                e2 = E("item", [e], e.t, e.nn, e.txt, n); items.append(e2)
                while n in cols: n += "#"   # two results with one name keep their places
                cols[n] = [e.t, e.nn, 0]
            if not s.eat(","): break
        s.i = after; group = having = None
        if s.eat("group", "by"):
            group = []
            while True:
                e = s.expr(sc)
                if e.k == "col" and e.extra is None or (e.k == "num"):
                    it = next((x for x in items if x.k == "item" and x.extra == e.txt), None) if e.k == "col" else items[int(e.txt) - 1]
                    if it is not None: e = it.a[0] if it.k == "item" else it
                group.append(e)
                if not s.eat(","): break
        if s.eat("having"): having = s.cond(sc)
        return cols, sc, (items, group, having, distinct, srcs), None
    def from_(s, srcs, sc):
        left = False
        while True:
            src = s.table(left, sc[1:]); srcs.append(src)
            if s.eat("on"): 
                c = s.cond(sc)
            elif s.eat("using"):
                d = 0
                while True:
                    d += (s.w() == "(") - (s.w() == ")"); s.i += 1
                    if d == 0: break
            if s.eat(","): left = False
            elif s.eat("left", "outer", "join") or s.eat("left", "join"): left = True
            elif s.eat("join") or s.eat("inner", "join") or s.eat("cross", "join"): left = False
            else: break
    def table(s, left, outer=()):
        if s.eat("("):
            cols = s.query(list(outer)); s.need(")"); s.eat("as")
            al = s.ident() if s.kind() in ("word", "name") and s.w() not in KW else ""
            return Src(al, None, cols, False, left)
        t = s.ident(); al = t
        if s.eat("as"): al = s.ident()
        elif s.kind() in ("word", "name") and s.w() not in KW: al = s.ident()
        if t in s.ctes[0]: return Src(al, None, s.ctes[0][t], False, left)
        if t not in SCHEMA: raise Bad("unknown table " + t)
        return Src(al, t, SCHEMA[t], True, left)
    # ---- expressions
    def cond(s, sc):
        e = s.expr(sc); s.boolean(e); return e
    def boolean(s, e):
        if e.k in ("and", "or", "not"): 
            return
        if e.t in ("int", "real", "text"): s.f["cond"].append((e.t, e.txt))
    def expr(s, sc): return s.or_(sc)
    def mk(s, st, k, a, t, nn, extra=None): return E(k, a, t, nn, s.text(st), extra)
    def or_(s, sc):
        st = s.i; e = s.and_(sc)
        while s.eat("or"):
            f = s.and_(sc); s.boolean(e); s.boolean(f); e = s.mk(st, "or", [e, f], "bool", e.nn and f.nn)
        return e
    def and_(s, sc):
        st = s.i; e = s.not_(sc)
        while s.eat("and"):
            f = s.not_(sc); s.boolean(e); s.boolean(f); e = s.mk(st, "and", [e, f], "bool", e.nn and f.nn)
        return e
    def not_(s, sc):
        st = s.i
        if s.w() == "not" and s.w(1) != "exists" or s.w() == "not":
            s.i += 1; e = s.not_(sc); s.boolean(e); return s.mk(st, "not", [e], "bool", e.nn)
        return s.cmp(sc)
    def compare(s, e, f, st):
        for a, b in ((e, f), (f, e)):
            if a.t in ("int", "real") and b.t == "text":
                if b.k == "str" and re.fullmatch(r"'-?\d+(\.\d+)?'", b.txt): continue
                s.f["types"].append((f"{a.t} / text", "compared: " + s.text(st)[:160]))
            if a.t == "bool" and b.t in ("int", "real", "text"): s.f["types"].append((f"bool / {b.t}", "compared: " + s.text(st)[:160]))
    def cmp(s, sc):
        st = s.i; e = s.add(sc)
        while True:
            w = s.w()
            if w in ("=", "==", "<>", "!=", "<", ">", "<=", ">="):
                s.i += 1; f = s.add(sc); s.compare(e, f, st); e = s.mk(st, "cmp", [e, f], "bool", e.nn and f.nn, w)
            elif w == "is":
                s.i += 1; n = s.eat("not")
                if s.eat("distinct", "from"): f = s.add(sc); s.compare(e, f, st); e = s.mk(st, "isd", [e, f], "bool", True)
                else:
                    f = s.add(sc); e = s.mk(st, "isnot" if n and f.t == "null" else "is", [e, f], "bool", True)
            elif w == "not" and s.w(1) in ("in", "like", "between"): s.i += 1
            elif w == "in":
                s.i += 1; s.need("("); fs = []
                if s.w() in ("select", "values"):
                    c = s.query(sc); fs = [E("sub", t=v[0], txt="subquery") for v in list(c.values())[:1]]
                elif s.w() != ")":
                    while True:
                        fs.append(s.expr(sc))
                        if not s.eat(","): break
                s.need(")")
                for f in fs: s.compare(e, f, st)
                e = s.mk(st, "in", [e] + fs, "bool", e.nn)
            elif w == "like":
                s.i += 1; f = s.add(sc)
                if s.eat("escape"): s.add(sc)
                e = s.mk(st, "like", [e, f], "bool", e.nn and f.nn)
            elif w == "between":
                s.i += 1; f = s.add(sc); s.need("and"); g = s.add(sc); s.compare(e, f, st); s.compare(e, g, st); e = s.mk(st, "between", [e, f, g], "bool", e.nn)
            elif w == "collate": s.i += 2
            else: return e
    def add(s, sc):
        st = s.i; e = s.mul(sc)
        while s.w() in ("+", "-"):
            s.i += 1; f = s.mul(sc); e = s.arith(e, f, st)
        return e
    def arith(s, e, f, st):
        for x in (e, f):
            if x.t in ("text", "bool"): s.f["types"].append((f"{x.t} in a calculation", s.text(st)[:160]))
        t = "real" if "real" in (e.t, f.t) else "int" if e.t == f.t == "int" else "int" if "int" in (e.t, f.t) else "?"
        return s.mk(st, "arith", [e, f], t, e.nn and f.nn)
    def mul(s, sc):
        st = s.i; e = s.cat(sc)
        while s.w() in ("*", "/", "%"):
            o = s.w(); s.i += 1; f = s.cat(sc); e = s.arith(e, f, st)
            if o == "/": e.nn = False
        return e
    def cat(s, sc):
        st = s.i; e = s.unary(sc)
        while s.eat("||"):
            f = s.unary(sc); e = s.mk(st, "cat", [e, f], "text", e.nn and f.nn)
        return e
    def unary(s, sc):
        st = s.i
        if s.eat("-") or s.eat("+"):
            e = s.unary(sc); return s.mk(st, "arith", [e], e.t, e.nn)
        return s.prim(sc)
    def prim(s, sc):
        st, k, w = s.i, s.kind(), s.w()
        if k == "text": s.i += 1; return s.mk(st, "str", [], "text", True)
        if k == "number": s.i += 1; return s.mk(st, "num", [], "real" if "." in w else "int", True)
        if w == "?": s.i += 1; return s.mk(st, "param", [], "param", True)
        if w == "(":
            s.i += 1
            if s.w() in ("select", "with", "values"):
                c = s.query(sc); s.need(")"); v = list(c.values())[0]
                return s.mk(st, "sub", [], v[0], False)
            e = s.expr(sc)
            if s.eat(","):
                es = [e, s.expr(sc)]
                while s.eat(","): es.append(s.expr(sc))
                s.need(")"); return s.mk(st, "row", es, "?", True)
            s.need(")"); e.txt = s.text(st); return e
        if w == "null": s.i += 1; return s.mk(st, "null", [], "null", False)
        if w in ("current_timestamp", "current_date"): s.i += 1; return s.mk(st, "str", [], "text", True)
        if w == "exists": s.i += 1; s.need("("); s.query(sc); s.need(")"); return s.mk(st, "exists", [], "bool", True)
        if w == "case": return s.case(sc)
        if w == "cast":
            s.i += 1; s.need("("); e = s.expr(sc); s.need("as"); t = s.ident(); s.need(")")
            return s.mk(st, "cast", [e], T.get(t.upper(), "real" if t in ("numeric", "float") else "?"), e.nn)
        if k not in ("word", "name"): raise Bad(f"unexpected {w!r} near {s.text(max(0,s.i-6), s.i+4)}")
        if s.w(1) == "(" and k == "word": return s.func(sc)
        n = s.ident()
        if s.eat("."):
            c = s.ident()
            for depth, level in enumerate(sc):
                for src in level:
                    if src.alias == n:
                        if c not in src.cols: raise Bad(f"no column {n}.{c}")
                        v = src.cols[c]; return s.mk(st, "col", [], T.get(v[0], v[0]), bool(v[1]) and not src.nullable, (src, c, depth))
            raise Bad(f"no table {n}")
        for depth, level in enumerate(sc):
            for src in level:
                if c_in(src, n):
                    v = src.cols[n]; return s.mk(st, "col", [], T.get(v[0], v[0]), bool(v[1]) and not src.nullable, (src, n, depth))
        e = s.mk(st, "col", [], "?", False, None); e.txt = n; return e  # an output name (GROUP BY / ORDER BY / HAVING)
    def case(s, sc):
        st = s.i; s.i += 1; subj = None; th = []; kids = []
        if s.w() != "when": subj = s.expr(sc); kids.append(subj)
        while s.eat("when"):
            x = s.i; c = s.expr(sc); kids.append(c)
            if subj is None: s.boolean(c)
            else: s.compare(subj, c, x)
            s.need("then"); th.append(s.expr(sc))
        els = s.eat("else")
        if els: th.append(s.expr(sc))
        s.need("end"); t = s.common(th, st, "CASE")
        return s.mk(st, "case", kids + th, t, els and all(x.nn for x in th))
    def common(s, es, st, what):
        ts = {x.t for x in es} - {"?", "param", "null"}
        if ts <= {"int", "real"} and ts: return "real" if "real" in ts else "int"
        if len(ts) == 1: return ts.pop()
        if len(ts) > 1:
            num = [x for x in es if x.t in ("int", "real")]; tx = [x for x in es if x.t == "text"]
            if not ("bool" not in ts and tx and all(x.k == "str" and re.fullmatch(r"'-?\d+(\.\d+)?'", x.txt) for x in tx)):
                s.f["types"].append((" / ".join(sorted(ts)) + " in " + what, s.text(st)[:200]))
            return "text" if "text" in ts else "int"
        return "param" if any(x.t == "param" for x in es) else "?"
    def func(s, sc):
        st = s.i; n = s.ident(); s.need("("); a = []; star = s.eat("*"); dist = s.eat("distinct")
        if not star and s.w() != ")":
            while True:
                a.append(s.expr(sc))
                if not s.eat(","): break
        s.need(")"); agg = n in AGG and (star or len(a) == 1 or n == "group_concat")
        if s.eat("filter"): s.need("("); s.need("where"); s.cond(sc); s.need(")")
        win = False
        if s.eat("over"):
            win = True; s.need("("); 
            if s.eat("partition", "by"):
                while True:
                    a.append(s.expr(sc))
                    if not s.eat(","): break
            if s.eat("order", "by"):
                while True:
                    e = s.expr(sc); d = "desc" if s.eat("desc") else "asc"; s.eat("asc"); a.append(e)
                    if not e.nn: s.f["order"].append(("window", f"{e.txt} {d}", e.t))
                    if not s.eat(","): break
            s.need(")")
        nn = bool(a) and all(x.nn for x in a); t = "?"
        if n == "count": t, nn = "int", True
        elif n in ("sum", "avg", "total"):
            if a and a[0].t == "text": s.f["types"].append((n + " of text", s.text(st)[:160]))
            t = "real" if n != "sum" or a[0].t == "real" else "int"; nn = False
        elif n in ("max", "min") and agg: t, nn = a[0].t, False
        elif n in ("coalesce", "max", "min"): t = s.common(a, st, n.upper()); nn = any(x.nn for x in a) if n == "coalesce" else nn
        elif n in ("date", "datetime"): t = "text"; nn = nn and any("'now'" in x.txt for x in a)
        elif n in ("julianday", "abs", "round"):
            t = "real" if n != "abs" else a[0].t
            if a and a[0].t == "text" and n != "julianday": s.f["types"].append((n + " of text", s.text(st)[:160]))
        elif n in ("length", "row_number", "rank", "dense_rank"): t = "int"; nn = nn if n == "length" else True
        elif n in ("group_concat", "lower", "upper", "trim", "substr", "replace", "ltrim", "rtrim"):
            t = "text"; nn = nn and n != "group_concat"
            if a and a[0].t in ("int", "real"): s.f["types"].append((f"{n} of a number", s.text(st)[:160]))
            if n == "length" and a and a[0].t in ("int", "real"): pass
        elif n == "nullif": t = a[0].t; nn = False; s.compare(a[0], a[1], st)
        if n == "length" and a and a[0].t in ("int", "real"): s.f["types"].append(("length of a number", s.text(st)))
        if n in ("sum",) and a and a[0].t == "bool": pass  # the adapter casts it (57d-3d)
        return s.mk(st, "win" if win else "agg" if agg else "fn", a, t, nn)
    # ---- grouping
    def grouping(s, b, order):
        items, group, having, distinct, srcs = b[2]
        exprs = [("SELECT", i.a[0] if i.k == "item" else i) for i in items] + ([("HAVING", having)] if having else [])
        named = {i.extra: i.a[0] for i in items if i.k == "item"}
        ords = [(e if e.k != "out" else named.get(e.txt)) for e, _ in order]
        exprs += [("ORDER BY", e) for e in ords if e is not None]
        has_agg = any(any(x.k == "agg" for x in walk(e)) for _, e in exprs)
        if group is not None or has_agg:
            g = group or []; gt = {norm(x) for x in g}
            gc = {(id(x.extra[0]), x.extra[1]) for x in g if x.k == "col" and x.extra and x.extra[2] == 0}
            whole = set()
            for src in srcs:
                pk = [c for c, v in src.cols.items() if len(v) > 2 and v[2]] if src.base else []
                if pk and all((id(src), c) in gc for c in pk): whole.add(id(src))
            loose = []
            def look(e, where):
                if e.k == "agg" or norm(e) in gt: return
                if e.k == "col" and e.extra and e.extra[2] == 0 and (id(e.extra[0]), e.extra[1]) not in gc and id(e.extra[0]) not in whole:
                    loose.append((where, e.txt))
                for x in e.a: look(x, where)
            for where, e in exprs: look(e, where)
            if loose: s.f["group"].append(("GROUP BY" if group is not None else "total without GROUP BY", "group by " + ", ".join(x.txt for x in g) + " | loose: " + ", ".join(dict.fromkeys(f"{w[0]}:{t}" for w, t in loose))[:400]))
        if distinct:
            out = {norm(i.a[0] if i.k == "item" else i) for i in items}
            for e, _ in order:
                if e.k != "out" and norm(e) not in out: s.f["group"].append(("DISTINCT with ORDER BY something not selected", e.txt))
def c_in(src, n): return n in src.cols
def norm(e):
    if e.k == "col" and e.extra: return (id(e.extra[0]), e.extra[1])
    return re.sub(r"^\( (.*) \)$", r"\1", e.txt.lower())
def walk(e):
    yield e
    for x in e.a: yield from walk(x)
def known(c, out):
    """Columns a WHERE condition makes NOT NULL."""
    if c.k == "and":
        for x in c.a: known(x, out)
    elif c.k in ("cmp", "in", "like", "between", "isnot"):
        for x in (c.a if c.k in ("cmp", "like") else c.a[:1]):
            for y in ([x] if x.k == "col" else x.a if x.k == "fn" and not x.txt.lower().startswith("coalesce") else []):
                if y.k == "col" and y.extra and y.extra[2] == 0: out.add((y.extra[0].alias, y.extra[1]))
def analyse(sql):
    p = P(sql); p.statement(); return p.f
