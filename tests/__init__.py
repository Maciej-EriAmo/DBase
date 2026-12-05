"""Pakiet testów DBase.

Każdy przebieg dostaje świeży katalog danych: testy nie mogą pisać do
prawdziwego `%LOCALAPPDATA%\\Cynober` (node_key.kafx, znane_wezly.json,
master.key, node_id). `CYNOBER_TEST_DATA_HOME` wskazuje stały katalog, gdy
trzeba obejrzeć, co zostało po testach. Podprocesy (tests/peer_server.py)
dziedziczą katalog rodzica przez tę zmienną.
"""
import os
import tempfile

_home = os.environ.get("CYNOBER_TEST_DATA_HOME") or tempfile.mkdtemp(prefix="cynober_tests_")
os.environ["CYNOBER_TEST_DATA_HOME"] = _home
os.environ["CYNOBER_DATA_HOME"] = _home
