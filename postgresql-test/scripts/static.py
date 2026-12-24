# whole statements written as one constant text in the code (also those no test runs)
import ast, glob, json, re, sys, os
S=os.path.dirname(os.path.abspath(__file__)); out={}
for f in glob.glob("D:/My HIS/hms/**/*.py", recursive=True):
    f=f.replace("\\","/"); name=f.split("/My HIS/")[1]
    if name in ("hms/db.py","hms/dbapi.py"): continue
    tree=ast.parse(open(f,encoding="utf-8").read()); parts={id(v) for x in ast.walk(tree) if isinstance(x,ast.JoinedStr) for v in x.values}
    for x in ast.walk(tree):
        if isinstance(x,ast.Constant) and isinstance(x.value,str) and id(x) not in parts and re.match(r"\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b",x.value) and "{" not in x.value:
            out.setdefault(x.value,f"{name}:{x.lineno}")
json.dump(out,open(S+"/static.json","w",encoding="utf-8")); print(len(out))
