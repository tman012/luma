"""conftest's guards against background work crossing from one test into the next (CI ran the server tests in random
order and found each of these calling a later test's mocks)."""
import threading

import conftest
from app import ultrablur_routes as ub


def test_colour_reads_queued_by_a_test_never_run_in_the_next():
    gate, ran = threading.Event(), []
    ub._fill_pool.submit(gate.wait, 5)                 # the one worker is busy...
    ub._fill_pool.submit(ran.append, 'queued')         # ...so this waits behind it
    ub._tmdb_filling.add(('movie', 1))
    threading.Timer(0.05, gate.set).start()
    conftest._quiet_colour_fill()
    ub._fill_pool.submit(lambda: None).result(timeout=5)
    assert ran == [] and not ub._tmdb_filling
