"""Pytest plugin: keeps every SQL text the application runs (never the values) for the 57d-3 list."""
import json, os
OUT = "D:/My HIS/.pytest_cache/sql_all.json"
seen, n = None, 0
def pytest_configure(config):
    global seen
    import sql_report
    seen = sql_report.start()
def save():
    with open(OUT + ".tmp", "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False)
    os.replace(OUT + ".tmp", OUT)
def pytest_runtest_logfinish(nodeid, location):
    global n
    n += 1
    if n % 15 == 0:
        save()
def pytest_unconfigure(config):
    save()
