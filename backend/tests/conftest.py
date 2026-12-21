"""Offline defaults for the backend suite, including test collection."""

import socket
from contextlib import contextmanager

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-integration", action="store_true", help="Allow marked live tests"
    )


def pytest_configure(config: pytest.Config) -> None:
    # Settings are constructed at import time, before fixtures can run.
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    for key, value in {
        "SUPABASE_URL": "http://127.0.0.1:54321",
        "SUPABASE_ANON_KEY": "offline",
        "SUPABASE_SERVICE_ROLE_KEY": "offline",
        "DATABASE_URL": "postgresql+psycopg://offline:offline@127.0.0.1:54322/offline",
        "ALLOWED_ORIGINS": "http://localhost:5173",
        "GEMINI_API_KEY": "offline",
        "GOOGLE_API_KEY": "offline",
        "OPENAI_API_KEY": "",
    }.items():
        patch.setenv(key, value)


@contextmanager
def block_network():
    attempts = 0

    def deny(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        raise AssertionError("Unexpected network access")

    with pytest.MonkeyPatch.context() as patch:
        for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
            patch.setattr(socket, name, deny)
        for name in ("connect", "connect_ex", "sendto"):
            patch.setattr(socket.socket, name, deny)
        yield
    # Provider fallback can swallow the original exception.
    if attempts:
        pytest.fail(f"Blocked {attempts} network attempts")


@pytest.hookimpl(wrapper=True)
def pytest_collection(session):
    with block_network():
        return (yield)


@pytest.fixture(autouse=True)
def offline(request: pytest.FixtureRequest):
    if request.node.get_closest_marker("integration"):
        if not request.config.getoption("--run-integration"):
            pytest.skip("requires --run-integration")
        yield
    else:
        with block_network():
            yield
