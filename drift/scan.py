"""Reads the firmware and lists what the virtual room has to support (spec 10).

The files are only parsed, never run or changed.
"""

import ast
import hashlib
import subprocess
import sys
import time
from pathlib import Path

import yaml

MORSEBOARD = "firmware/morseboard"
SHIMS = Path(__file__).resolve().parent.parent / "virtualroom" / "shims"
# Firmware module: the file that stands in for it.
FAKES = {
    "machine": "machine", "neopixel": "neopixel", "vl53l0x": "vl53l0x",
    "ethernet": "ethernet", "socket": "socket_shim", "time": "time_shim",
}
# Not in Python, but the firmware falls back to json without it.
OPTIONAL = {"ujson"}


def load_exclusions(path):
    entries = yaml.safe_load(Path(path).read_text()) or []
    return [entry["path"].rstrip("/") for entry in entries]


def excluded(relative, exclusions):
    return any(relative == e or relative.startswith(e + "/") for e in exclusions)


def scan(repo, exclusions):
    """Everything found, as plain data. Raises ValueError without a firmware."""
    base = repo / MORSEBOARD
    if not (base / "config.py").is_file():
        raise ValueError("no Morseboard firmware in {}".format(repo))
    kept = lambda path: not excluded(path.relative_to(repo).as_posix(), exclusions)
    code = sorted(p for p in base.glob("*.py") if kept(p))
    boards = sorted(p for p in (base / "board_configs").glob("*.py") if kept(p))
    found = {name: set() for name in
             ("settings", "commands", "events", "modes", "imports")}
    problems = []
    local = {p.stem for p in base.glob("*.py")} | {"board_config"}
    for path in code + boards:
        try:
            tree = ast.parse(path.read_bytes())
        except (SyntaxError, ValueError) as exc:
            problems.append("cannot read {}: {}".format(path.name, exc))
            continue
        if path in boards or path.name == "config.py":
            found["settings"] |= _settings(tree)
        if path in code:
            _scan_code(tree, found, local)
    result = {name: sorted(values) for name, values in found.items()}
    result.update(
        boards={p.stem: _digest(p) for p in boards},
        files={p.name: _digest(p) for p in code},
        folders=_folders(repo, kept),
        commit=_commit(repo),
    )
    uncovered = sorted(i for i in result["imports"] if not _covered(i, local))
    return result, uncovered, problems


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _commit(repo):
    """The firmware's commit, if it is a git checkout. Reading only."""
    try:
        done = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _folders(repo, kept):
    """Firmware components, so that a whole new one is noticed."""
    parents = [repo / "firmware", repo / "firmware" / "pib"]
    return sorted(
        p.relative_to(repo).as_posix()
        for parent in parents if parent.is_dir()
        for p in parent.iterdir() if p.is_dir() and kept(p)
    )


def _settings(tree):
    """Setting names, with the keys used inside them: "TOF_PORTS.prop"."""
    names = set()

    def keys(node, prefix):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                inner = prefix
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    inner = "{}.{}".format(prefix, key.value)
                    names.add(inner)
                keys(value, inner)  # port numbers do not add a level
        elif isinstance(node, (ast.List, ast.Tuple)):
            for item in node.elts:
                keys(item, prefix)

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    names.add(target.id)
                    keys(node.value, target.id)
    return names


def _text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _scan_code(tree, found, local):
    modules = set()  # names bound by "import x"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found["imports"].add(alias.name)
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                found["imports"].add("{}.{}".format(node.module, alias.name))
        elif _text(node) and node.value.startswith("cmd/"):
            found["commands"].add(node.value)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if key is not None and _text(key) == "mode" and _text(value):
                    found["modes"].add(value.value)
        elif isinstance(node, ast.Assign) and _text(node.value):
            if any(getattr(t, "attr", None) == "mode" for t in node.targets):
                found["modes"].add(node.value.value)
        elif isinstance(node, ast.Call):
            event = _event_name(node)
            if event:
                found["events"].add(event)
    # What is used from the faked modules, such as machine.reset().
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id in modules & set(FAKES) - local):
            found["imports"].add("{}.{}".format(node.value.id, node.attr))


def _event_name(call):
    """The type in ``self.events.append(("rfid", data))``."""
    function = call.func
    if not (isinstance(function, ast.Attribute) and function.attr == "append"
            and getattr(function.value, "attr", None) == "events"
            and len(call.args) == 1 and isinstance(call.args[0], ast.Tuple)
            and call.args[0].elts):
        return None
    return _text(call.args[0].elts[0])


def _covered(wanted, local):
    """Is this module, or this name from it, available in the virtual room?"""
    module, _, name = wanted.partition(".")
    if module in FAKES:
        if not name or (module == "time" and hasattr(time, name)):
            return True
        return name in _defined(SHIMS / (FAKES[module] + ".py"))
    return module in local | OPTIONAL | set(sys.stdlib_module_names)


def _defined(path):
    """Names a shim provides at its top level."""
    names = set()
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.ImportFrom):
            names |= {alias.asname or alias.name for alias in node.names}
    return names
