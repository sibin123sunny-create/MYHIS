import an
C=[("SELECT id FROM users WHERE active","cond"),("SELECT id FROM users WHERE NOT active AND id = 1","cond"),
("SELECT CASE WHEN active THEN 1 ELSE 0 END FROM users","cond"),
("SELECT p.mrn, COUNT(*) FROM patients p GROUP BY p.gender","group"),("SELECT p.mrn, COUNT(*) FROM patients p GROUP BY p.id",None),
("SELECT p.mrn, e.id, COUNT(*) FROM patients p JOIN encounters e ON e.patient_id = p.id GROUP BY p.id","group"),
("SELECT mrn, MAX(id) FROM patients","group"),("SELECT DISTINCT gender FROM patients ORDER BY id","group"),
("SELECT id FROM patients ORDER BY date_of_birth","order"),("SELECT id FROM patients ORDER BY id",None),
("SELECT id FROM patients WHERE date_of_birth IS NOT NULL ORDER BY date_of_birth",None),
("SELECT p.id FROM patients p LEFT JOIN encounters e ON e.patient_id = p.id ORDER BY e.id","order"),
("SELECT COALESCE(id, '') FROM patients","types"),("SELECT id FROM patients WHERE mrn = 5","types"),
("SELECT id FROM patients WHERE id = ''","types"),("UPDATE users SET active = (id = 1)","types"),("SELECT id FROM patients WHERE id IN (SELECT mrn FROM patients)","types")]
for q,k in C:
    f={a:b for a,b in an.analyse(q).items() if b}
    print("ok " if (k in f if k else not f) else "BAD",q,"->",dict(f))
