"""cli.py: arguments, output and exit codes, over the pretend USB world."""
import io
import os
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
    assert "Done. Your keys light up whenever TUNLstack 1.0.1 or later is running." in text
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


# -- the windowed release program: no output streams (rc2 sitting) -----------------

from tunlpadflash import __main__ as entry
from tunlpadflash import controller as C


class FakeKernel32:
    """AttachConsole succeeds only for ``consoles``; the process table is ``table``."""

    def __init__(self, consoles=(), table=None):
        self.consoles = set(consoles)
        self.table = table or {}
        self.attached = []

    def AttachConsole(self, pid):
        self.attached.append(pid)
        return pid in self.consoles

    def CreateToolhelp32Snapshot(self, flags, pid):
        return 0                                  # no process list


def no_streams(monkeypatch):
    """What Windows gives a windowed program: no stdout, stderr or stdin. (Called
    in the test body: pytest puts its own capture back as each test starts.)"""
    for name in ("stdout", "stderr", "stdin"):
        monkeypatch.setattr(sys, name, None)


def test_no_terminal_sends_the_output_to_a_file_in_the_state_folder(tmp_path, monkeypatch,
                                                                   world):
    no_streams(monkeypatch)
    monkeypatch.setattr(entry, "_kernel32", lambda: FakeKernel32())
    monkeypatch.setattr(entry, "_state_dir", lambda: str(tmp_path / "state"))
    monkeypatch.setattr(C, "RealPorts", lambda **kw: world)
    world.add("kb16", "tunl")
    assert entry.run(["--list"]) == cli.EXIT_OK
    assert sys.stderr is sys.stdout
    sys.stdout.close()
    text = (tmp_path / "state" / entry.OUTPUT_FILE).read_text(encoding="utf-8")
    assert "KB16  normal mode    D010:1601  TUNLstack firmware" in text


def test_the_rc2_restore_from_a_cmd_file_never_crashes_on_output(world, tmp_path, monkeypatch):
    # rc2: --restore --pad cv11 --from <uf2> --yes with sys.stdout None died in
    # _print_step, and the error path died again the same way.
    no_streams(monkeypatch)
    world.add("cv11", "tunl")
    f = tmp_path / "vial.uf2"
    f.write_bytes(b"UF2\nsomeone's vial build")
    code = cli.main(["--restore", "--pad", "cv11", "--from", str(f), "--yes"], ports=world)
    assert code == cli.EXIT_OK and len(world.written()) == 1


def test_the_error_path_never_crashes_on_output(world, monkeypatch):
    no_streams(monkeypatch)
    world.add("kb16", "tunl")

    def broken(found):
        raise RuntimeError("an OS surprise")
    world.probe = broken
    assert cli.main(["--update", "--yes"], ports=world) == cli.EXIT_FAILED


def test_output_that_fails_to_write_never_stops_the_command(world):
    class Broken:
        def write(self, text):
            raise OSError(232, "The pipe is being closed")

        def flush(self):
            raise OSError(232, "The pipe is being closed")
    world.add("kb16", "tunl")
    assert cli.main(["--list"], ports=world, out=Broken()) == cli.EXIT_OK


def test_a_bug_in_the_command_line_is_an_exit_code_not_an_error_box(monkeypatch, capsys):
    def bug(args):
        raise RuntimeError("a bug")
    monkeypatch.setattr("tunlpadflash.cli.main", bug)
    assert entry.run(["--list"]) == cli.EXIT_FAILED
    assert "RuntimeError: a bug" in capsys.readouterr().err


def test_a_bug_with_nowhere_to_write_is_still_an_exit_code(monkeypatch):
    no_streams(monkeypatch)
    def bug(args):
        raise RuntimeError("a bug")
    monkeypatch.setattr("tunlpadflash.cli.main", bug)
    monkeypatch.setattr(entry, "borrow_console", lambda: "nowhere")
    assert entry.run(["--list"]) == cli.EXIT_FAILED


def test_the_terminal_is_the_one_file_launchers_parent():
    # flasher (1300) <- its one-file launcher (1200, same program) <- cmd (1100)
    table = {1300: (1200, "TUNLstack-Pad-Flasher.exe"),
             1200: (1100, "TUNLstack-Pad-Flasher.exe"),
             1100: (900, "cmd.exe")}
    assert entry.launcher_parent(table, 1300, "tunlstack-pad-flasher.exe") == 1100
    # run from source: the parent is the terminal itself, nothing further up is taken
    assert entry.launcher_parent({1300: (1100, "python.exe"), 1100: (900, "cmd.exe")},
                                 1300, "python.exe") is None
    assert entry.launcher_parent({1300: (1200, "x.exe")}, 1300, "x.exe") is None
    assert entry.launcher_parent({}, 1300, "x.exe") is None


def test_borrows_the_terminal_behind_the_launcher(monkeypatch):
    no_streams(monkeypatch)
    k32 = FakeKernel32(consoles={1100})
    monkeypatch.setattr(entry, "_processes", lambda k: {
        os.getpid(): (1200, "x.exe"), 1200: (1100, "x.exe"), 1100: (900, "cmd.exe")})
    monkeypatch.setattr(entry.os.path, "basename", lambda p: "x.exe")
    opened = []
    monkeypatch.setattr(entry, "_open_console",
                        lambda name, mode: opened.append((name, mode)) or io.StringIO())
    assert entry.borrow_console(k32=k32) == "console"
    assert k32.attached == [entry._ATTACH_PARENT_PROCESS, 1100]
    assert opened == [("CONOUT$", "w"), ("CONOUT$", "w"), ("CONIN$", "r")]


def test_redirected_output_is_kept(monkeypatch):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    k32 = FakeKernel32(consoles={1})
    assert entry.borrow_console(k32=k32) == "inherited"
    assert k32.attached == [] and sys.stdout is out


def test_the_elevated_helpers_borrow_no_console(monkeypatch):
    seen = []
    monkeypatch.setattr(entry, "borrow_console", lambda: seen.append("borrowed"))
    monkeypatch.setattr("tunlpadflash.cli.main", lambda args: 0)   # never a real port reset
    assert entry.run(["--cycle-port", "USB\\VID_1EAF&PID_0003\\x", "--expect", "1EAF:0003"]) == 0
    assert entry.run(["--kb16-helper=D:\\h", "--parent", "1"]) == 0
    assert seen == []
    assert entry.run(["--list"]) == 0 and seen == ["borrowed"]
