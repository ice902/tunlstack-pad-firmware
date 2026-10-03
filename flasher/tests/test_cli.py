"""cli.py: arguments, output and exit codes, over the pretend USB world."""
import io
import sys

import pytest

from fakes import FakePorts
from tunlpadflash import bundle, cli


@pytest.fixture
def world(tmp_path, monkeypatch):
    ports = FakePorts(tmp_path)
    original = cli._print_step

    def print_and_react(out, step):
        original(out, step)
        ports.react(step)                      # the person follows the instructions
    monkeypatch.setattr(cli, "_print_step", print_and_react)
    return ports


def run(ports, *argv, stdin=None):
    out = io.StringIO()
    code = cli.main(list(argv), ports=ports, out=out, stdin=stdin or io.StringIO(""))
    return code, out.getvalue()


def test_list_shows_pads_and_changes_nothing(world):
    world.add("kb16", "tunl")
    world.add("cv11", "stock")
    code, text = run(world, "--list")
    assert code == cli.EXIT_OK
    assert "KB16  normal mode    D010:1601  TUNLstack firmware (protocol 0x02)" in text
    assert "CV11  normal mode    45D4:1101  original firmware (not TUNLstack)" in text
    assert world.written() == []
    assert not any(c[0] == "send_boot" for c in world.calls)


def test_list_nothing(world):
    code, text = run(world, "--list")
    assert code == cli.EXIT_NO_PAD and "No pad found." in text


def test_list_refused_only(world):
    world.add("cv11", "stock", app_ident="45D4:2001")
    code, text = run(world, "--list")
    assert code == cli.EXIT_NO_PAD and "Not used:" in text and "45D4:2001" in text


def test_flash_yes_done(world):
    world.add("kb16", "stock")
    code, text = run(world, "--flash", "--yes")
    assert code == cli.EXIT_OK
    assert "Done. Your keys light up whenever TUNLstack is running." in text
    assert "top-left" in text


def test_flash_without_yes_and_no_terminal_writes_nothing(world):
    world.add("kb16", "stock")
    code, text = run(world, "--flash")
    assert code == cli.EXIT_DECLINED and "--yes" in text
    assert world.written() == []


def test_flash_interactive_yes(world):
    world.add("cv11", "tunl")

    class Tty(io.StringIO):
        def isatty(self):
            return True
    code, _ = run(world, "--update", stdin=Tty("y\n"))
    assert code == cli.EXIT_OK


def test_abort_exit_code(world):
    world.add("kb16", "stock").on_key_hold = "rev1"
    code, text = run(world, "--flash", "--yes")
    assert code == cli.EXIT_ABORTED and "Nothing was written" in text


def test_no_pad_exit_code(world):
    assert run(world, "--flash", "--yes")[0] == cli.EXIT_NO_PAD


def test_failure_exit_code(world):
    pad = world.add("kb16", "stock")
    world.unreachable.add(pad.path)
    code, text = run(world, "--flash", "--yes")
    assert code == cli.EXIT_FAILED and "Can't talk to your pad" in text


@pytest.mark.parametrize("argv", [
    [], ["--flash", "--update"], ["--flash", "--from", "x.uf2"], ["--flash", "--pad", "kb17"],
    ["--restore", "--from", "x.uf2"],
])
def test_usage_errors(world, argv, capsys):
    assert run(world, *argv)[0] == cli.EXIT_USAGE


def test_restore_from_file_prints_sha256(world, tmp_path):
    world.add("cv11", "tunl")
    f = tmp_path / "mine.uf2"
    f.write_bytes(b"UF2\nmy own build")
    code, text = run(world, "--restore", "--pad", "cv11", "--from", str(f), "--yes")
    assert code == cli.EXIT_OK
    assert "sha256: " + bundle.sha256_file(str(f)) in text


def test_main_reconfigures_stdout_before_parsing(world, monkeypatch):
    calls = []

    class Stream(io.StringIO):
        def reconfigure(self, **kw):
            calls.append(kw)
    monkeypatch.setattr(sys, "stdout", Stream())
    monkeypatch.setattr(sys, "stderr", Stream())
    assert cli.main(["--bogus"], ports=world, out=io.StringIO()) == cli.EXIT_USAGE
    assert calls == [{"encoding": "utf-8", "errors": "replace"}] * 2
