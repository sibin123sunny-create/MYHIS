import sys, os, json, tempfile, sqlite3
sys.path.insert(0,"D:/My HIS")
S=os.path.dirname(os.path.abspath(__file__))
from hms import create_app
from hms.db import init_db, get_db
p=os.path.join(S,"an"); os.makedirs(p,exist_ok=True); f=os.path.join(p,"s.sqlite")
if os.path.exists(f): os.remove(f)
j=lambda x: os.path.join(p,x)
app=create_app({"TESTING":True,"DATABASE":f,"SECRET_KEY":"test","UPLOAD_DIR":j("up"),"DOWNTIME_DIR":j("dt"),"DR_DIR":j("dr"),"DR_STORE":j("drs"),"DR_MARKER":j("m.json"),"BACKUP_FOLDERS":[],"HL7_CHANNELS":[]})
with app.app_context():
    init_db(admin_password="admin-pass-123")
    db=get_db(); out={}
    for (t,) in [tuple(r) for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'")]:
        out[t]={r[1]:[r[2],r[3] or (1 if r[5] and r[2].upper()=="INTEGER" else 0),r[5]] for r in db.execute(f"PRAGMA table_info({t})")}
json.dump(out,open(os.path.join(S,"schema.json"),"w"))
print(len(out), sum(len(v) for v in out.values()))
import collections
print(collections.Counter(c[0].upper() for v in out.values() for c in v.values()))
