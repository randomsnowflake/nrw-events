"""NRW Events offline test suite."""

import atexit
import os
import shutil
import socket
import tempfile

_TEST_CACHE_DIR = tempfile.mkdtemp(prefix="nrw-events-tests-")
atexit.register(shutil.rmtree, _TEST_CACHE_DIR, ignore_errors=True)
os.environ.setdefault("NRW_EVENTS_CACHE_DIR", _TEST_CACHE_DIR)
# Default snapshot, highlight and series-ledger paths live under XDG state; never touch the real one.
os.environ["XDG_STATE_HOME"] = os.path.join(_TEST_CACHE_DIR, "state")
os.environ.setdefault("NRW_EVENTS_LOG_LEVEL", "CRITICAL")
os.environ.setdefault("NRW_EVENTS_AI_ENRICHMENT", "0")
# Jev no longer follows the prose switch above; a local .env key must not reach the network.
os.environ.setdefault("NRW_EVENTS_AI_JEV_ENABLED", "0")
os.environ.setdefault("NRW_EVENTS_GEOCODING", "0")
# One shared temp cache serves the whole run; day-scoped gated responses would
# leak between tests that mock the same bonn.de URL. Tests opt in explicitly.
os.environ.setdefault("NRW_EVENTS_GATED_RESPONSE_TTL_HOURS", "0")


def _block_network(*_args, **_kwargs):
    raise AssertionError("network access in offline test suite")


socket.socket.connect = _block_network
socket.socket.connect_ex = _block_network
