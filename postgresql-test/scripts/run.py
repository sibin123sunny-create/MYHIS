import sys, json, collections; sys.path.insert(0, __file__.rsplit("run.py",1)[0])
import an
src = json.load(open(sys.argv[1], encoding="utf-8")); fail = collections.Counter(); ex = {}; res = collections.defaultdict(list); ok = 0
for sql, where in src.items():
    if where.startswith("hms/db.py:"): continue
    try: an.dbapi.to_postgres(sql)
    except an.dbapi.UntranslatedSQL: continue
    try: f = an.analyse(sql); ok += 1
    except (an.Bad, IndexError, StopIteration) as e:
        fail[str(e)[:60]] += 1; ex.setdefault(str(e)[:60], (where, " ".join(sql.split())[:300])); continue
    for k, v in f.items(): res[k] += [(where, *x, " ".join(sql.split())) for x in dict.fromkeys(v)]
json.dump(res, open(an.S + "/found.json", "w", encoding="utf-8"), ensure_ascii=False)
print("analysed", ok, "not readable", sum(fail.values()))
for m, n in fail.most_common(25): print(n, m, ex[m])
for k, v in res.items(): print("==", k, "findings", len(v), "statements", len({x[-1] for x in v}), "places", len({x[0] for x in v}))
