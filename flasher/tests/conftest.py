"""Guards for every test: no test may raise a real administrator prompt, or
write the real support log in the user's app-data folder."""
import pytest

from tunlpadflash import kb16, supportlog


@pytest.fixture(scope="session")
def _test_log_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("supportlog")


@pytest.fixture(autouse=True)
def _no_real_support_log(monkeypatch, _test_log_dir):
    monkeypatch.setattr(supportlog, "_default", supportlog.Log(_test_log_dir / "flasher.log"))


@pytest.fixture(autouse=True)
def _no_administrator_prompt(monkeypatch):
    def refuse(info):
        raise AssertionError("a test reached the real administrator prompt (%s %s)"
                             % (info.lpFile, info.lpParameters))
    monkeypatch.setattr(kb16, "_shell_execute", refuse)
