"""Connections to PostgreSQL that are used again (phase 57d-4a, rule 9): opening one costs about 0.1 s, longer than most pages.

Each request takes one and gives it back at its end. The number is not limited here – the web server's threads limit it –, only how
many wait unused. `psycopg_pool` was not taken: it adds threads of its own and a further package for these few lines.
"""
import os
import threading

import psycopg

from .. import dbapi
from . import connection

KEEP = int(os.environ.get("HMS_DATABASE_POOL") or 8)  # unused connections kept open per process

_idle = []  # (address, process, psycopg connection), the last one used first
_lock = threading.Lock()


def take(url):
    while True:
        raw = _unused(url)
        if raw is None:
            db = connection.connect(url)
            db._give_back = lambda raw: _give_back(url, raw)
            return db
        try:  # one question: is it alive? It forgets its facility (E2). The clock is set again, for a change to or from summer time
            # after a switch-over an old connection may lead to a server that no longer accepts saves (57d-6)
            if raw.execute("SELECT set_config('hms.time_zone', %s, false), pg_is_in_recovery(), set_config('hms.facility', '', false), set_config('hms.facilities', '{}', false), set_config('hms.readable', '', false)", (connection.zone(),)).fetchone()[1]:
                raw.close()
                continue
        except psycopg.Error:  # the server restarted or the line was cut
            raw.close()
            continue
        return connection.connection_class(raw, lambda raw: _give_back(url, raw))


def _unused(url):
    with _lock:
        for i in range(len(_idle) - 1, -1, -1):
            if _idle[i][:2] == (url, os.getpid()):  # never one opened by a parent process
                return _idle.pop(i)[2]
    return None


def _give_back(url, raw):
    with _lock:
        if len(_idle) < KEEP:
            _idle.append((url, os.getpid(), raw))
            return
    raw.close()


def close_all():
    with _lock:
        gone, _idle[:] = _idle[:], []
    for _url, pid, raw in gone:
        if pid == os.getpid():
            raw.close()
