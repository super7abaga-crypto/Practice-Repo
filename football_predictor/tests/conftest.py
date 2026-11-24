"""Shared pytest fixtures for the web adapter tests."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))


@pytest.fixture(scope="module")
def client():
    # import after sys.path is set so `serve` can import the engine modules
    import serve

    return TestClient(serve.app)
