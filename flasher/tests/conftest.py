"""Guards for every test: no test may raise a real administrator prompt."""
import pytest

from tunlpadflash import kb16


@pytest.fixture(autouse=True)
def _no_administrator_prompt(monkeypatch):
    def refuse(info):
        raise AssertionError("a test reached the real administrator prompt (%s %s)"
                             % (info.lpFile, info.lpParameters))
    monkeypatch.setattr(kb16, "_shell_execute", refuse)
