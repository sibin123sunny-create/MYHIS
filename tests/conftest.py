def pytest_addoption(parser):
    parser.addoption("--sql-report", action="store_true",
                     help="write every distinct SQL text the application runs, and what PostgreSQL needs, to "
                          ".pytest_cache/sql_report.txt (phase 57d; texts only, never values)")


    parser.addoption("--sql-translated", action="store_true",
                     help="run the application on its PostgreSQL translation, executed by SQLite with stand-ins for the "
                          "PostgreSQL functions; statements that can't be translated yet run as they are")


    parser.addoption("--postgres", action="store_true",
                     help="run the application's tests on the PostgreSQL test server HMS_TEST_DATABASE_URL names (phase 57d-1b)")


    parser.addoption("--unsorted-reversed", action="store_true",
                     help="with --postgres: turn every answer without ORDER BY round, to find code that relies on its order")


def pytest_runtest_setup(item):
    if item.config.getoption("--postgres"):
        import pg_suite
        pg_suite.before_test(item)


def pytest_configure(config):
    from hms import dbapi
    dbapi.CHECK_LOCK_ORDER = True  # 57d-4 rule 5
    if config.getoption("--postgres"):
        import pg_suite
        pg_suite.start(config.getoption("--unsorted-reversed"))
    if config.getoption("--sql-translated"):
        import sql_report
        sql_report.run_translated()
    if config.getoption("--sql-report"):
        import sql_report
        config._sql_report = sql_report.start()


def pytest_unconfigure(config):
    if config.getoption("--postgres"):
        import pg_suite
        pg_suite.stop()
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
    import pg_check
    return pg_check.Server() if pg_check.url() else None
