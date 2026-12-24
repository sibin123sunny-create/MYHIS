def pytest_addoption(parser):
    parser.addoption("--sql-report", action="store_true",
                     help="write every distinct SQL text the application runs, and what PostgreSQL needs, to "
                          ".pytest_cache/sql_report.txt (phase 57d; texts only, never values)")


    parser.addoption("--sql-translated", action="store_true",
                     help="run the application on its PostgreSQL translation, executed by SQLite with stand-ins for the "
                          "PostgreSQL functions; statements that can't be translated yet run as they are")


def pytest_configure(config):
    if config.getoption("--sql-translated"):
        import sql_report
        sql_report.run_translated()
    if config.getoption("--sql-report"):
        import sql_report
        config._sql_report = sql_report.start()


def pytest_unconfigure(config):
    seen = getattr(config, "_sql_report", None)
    if seen is not None:
        import os
        import sql_report
        folder = os.path.join(str(config.rootpath), ".pytest_cache")
        os.makedirs(folder, exist_ok=True)
        server = _pg_server()
        try:
            print("\n" + sql_report.write(os.path.join(folder, "sql_report.txt"), seen, server))
        finally:
            if server:
                server.close()


def _pg_server():
    """The PostgreSQL test server with the application's (empty) tables, when HMS_TEST_DATABASE_URL is set."""
    import os
    import tempfile
    import pg_check
    if not pg_check.url():
        return None
    from hms import create_app
    from hms.db import init_db
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        file = os.path.join(d, "s.sqlite")
        app = create_app({"TESTING": True, "DATABASE": file, "SECRET_KEY": "test", "UPLOAD_DIR": os.path.join(d, "up"),
                          "DOWNTIME_DIR": os.path.join(d, "dt"), "DR_DIR": os.path.join(d, "dr"), "DR_STORE": os.path.join(d, "drs"),
                          "DR_MARKER": os.path.join(d, "m.json"), "BACKUP_FOLDERS": [], "HL7_CHANNELS": []})
        with app.app_context():
            init_db(admin_password="admin-pass-123")
        return pg_check.Server(file)
