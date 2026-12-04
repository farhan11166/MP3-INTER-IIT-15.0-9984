"""Test-wide settings.

The slow analyses spread their work over forked worker processes (server/parallel.py). The real server creates them
before it has any other thread; a test run already has several (pytest-xdist, the test HTTP servers), and forking
then is what Python warns about. The answers are the same with and without workers (tests/test_parallel.py checks
that with workers on purpose), so the rest of the suite runs everything in the test's own process."""
import os

os.environ.setdefault("LPL_WORKERS", "0")
