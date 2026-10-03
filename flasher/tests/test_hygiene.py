"""Source rules for the flasher package: standard library only, private WinDLL
instances only, explicit text encodings, nothing from a private machine."""
import ast
import sys
from pathlib import Path

import pytest

FLASHER = Path(__file__).resolve().parents[1]
PACKAGE = FLASHER / "tunlpadflash"
SOURCES = sorted(PACKAGE.glob("*.py"))
# Generated and downloaded folders (git-ignored) hold build logs and upstream
# files, not our sources.
GENERATED = (("build",), ("dist",), ("vendor", "bin"), ("vendor", "src"))
ALL_TEXT = sorted(p for p in FLASHER.rglob("*")
                  if p.is_file() and p.suffix in (".py", ".txt", ".toml", ".md", ".spec")
                  and "__pycache__" not in p.parts
                  and not any(p.relative_to(FLASHER).parts[:len(g)] == g for g in GENERATED))


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_standard_library_only(path):
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module]
        else:
            continue
        for name in names:
            top = name.split(".")[0]
            assert top in sys.stdlib_module_names or top == "tunlpadflash", (path.name, name)


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_private_windll_instances_only(path):
    text = path.read_text(encoding="utf-8")
    for shared in ("ctypes." + "windll", "ctypes." + "oledll", "ctypes." + "cdll"):
        assert shared not in text, (path.name, shared)


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_text_opens_name_their_encoding(path):
    for node in ast.walk(_tree(path)):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
        kws = {k.arg for k in node.keywords}
        if name in ("read_text", "write_text"):
            assert "encoding" in kws, (path.name, node.lineno)
        if name == "open" and isinstance(fn, ast.Name):
            mode = None
            if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                mode = node.args[1].value
            for k in node.keywords:
                if k.arg == "mode" and isinstance(k.value, ast.Constant):
                    mode = k.value.value
            if mode is None or "b" not in mode:
                assert "encoding" in kws, (path.name, node.lineno)


@pytest.mark.parametrize("path", ALL_TEXT, ids=lambda p: str(p.relative_to(FLASHER)))
def test_no_private_paths_or_borrowing_phrases(path):
    text = path.read_text(encoding="utf-8", errors="replace").lower()
    banned = ["c:" + "\\users\\", "/c/" + "users/", "docs/" + "plans", "hori" + "zon",
              "aio" + "labs", "tunlstack-" + "private", "kb16-" + "recovery",
              "cv11-" + "bringup", "qmk_" + "firmware\\", "%app" + "data%",
              "adapted" + " from", "borrowed" + " from"]
    for word in banned:
        assert word not in text, (path.name, word)
