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
        print("\n" + sql_report.write(os.path.join(folder, "sql_report.txt"), seen))
