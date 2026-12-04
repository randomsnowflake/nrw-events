#!/usr/bin/env python3
"""Fail when a code-read environment variable is absent from user docs."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERN = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
# Project settings are recognised by name, so readers outside the known helpers are not missed.
PROJECT_SETTING = re.compile(r"(?:NRW_EVENTS|JEV)_[A-Z0-9_]+")
SYSTEM_ALLOWLIST = {"HOME", "PATH", "PYTHONPATH"}
ENV_HELPERS = {"_int", "_float", "_bool", "_categories", "_env_number"}
DOCUMENTS = (".env.example", "docs/discovery.md")
DOCUMENTED_RUNTIME_DEFAULTS = {
    "NRW_EVENTS_SOURCE_TIMEOUT_SECONDS": "source_timeout_seconds",
    "NRW_EVENTS_SOURCE_PROCESSING_GRACE_SECONDS": "source_processing_grace_seconds",
}


def _literal_argument(node: ast.Call) -> str:
    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
        return node.args[0].value
    return ""


def environment_variables(path: Path) -> set[str]:
    """Find literal keys read through os.environ/os.getenv and config helpers."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    variables: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            is_environ_get = (
                isinstance(function, ast.Attribute)
                and function.attr == "get"
                and isinstance(function.value, ast.Attribute)
                and isinstance(function.value.value, ast.Name)
                and function.value.value.id == "os"
                and function.value.attr == "environ"
            )
            is_getenv = (
                isinstance(function, ast.Attribute)
                and function.attr == "getenv"
                and isinstance(function.value, ast.Name)
                and function.value.id == "os"
            )
            is_config_helper = isinstance(function, ast.Name) and function.id in ENV_HELPERS
            if (literal := _literal_argument(node)) and PROJECT_SETTING.fullmatch(literal):
                variables.add(literal)
            if is_environ_get or is_getenv or is_config_helper:
                variable = _literal_argument(node)
                if PATTERN.fullmatch(variable):
                    variables.add(variable)
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "os"
            and node.value.attr == "environ"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
            and PATTERN.fullmatch(node.slice.value)
        ):
            variables.add(node.slice.value)
    return variables


def literal_defaults(path: Path) -> dict[str, float]:
    """Numeric literal defaults of setting reads such as ``_int("NRW_EVENTS_X", 12, 1, 64)``."""
    defaults: dict[str, float] = {}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Call) and len(node.args) >= 2 and PROJECT_SETTING.fullmatch(_literal_argument(node)):
            default = node.args[1]
            if isinstance(default, ast.Constant) and type(default.value) in (int, float):
                defaults[_literal_argument(node)] = float(default.value)
    return defaults


def documented_values(path: Path) -> dict[str, float]:
    """Numeric settings stated in a document: ``KEY=1`` env lines, Markdown `` `KEY=1` `` or table rows."""
    text = path.read_text(encoding="utf-8")
    number = r"(-?\d+(?:\.\d+)?)"
    if path.suffix == ".md":
        pairs = re.findall(rf"`([A-Z][A-Z0-9_]+)={number}`", text)
        pairs += re.findall(rf"\|\s*`([A-Z][A-Z0-9_]+)`\s*\|\s*`?{number}`?\s*\|", text)
    else:
        pairs = re.findall(rf"^#?[ \t]*([A-Z][A-Z0-9_]+)={number}[ \t]*$", text, re.M)
    return {key: float(value) for key, value in pairs}


def documented_env_defaults(path: Path) -> dict[str, float]:
    """Return uncommented numeric assignments from the example env file."""
    defaults: dict[str, float] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line.startswith("#"):
            line = line[1:].strip()
        if not line or "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        if key in DOCUMENTED_RUNTIME_DEFAULTS:
            defaults[key] = float(raw_value.strip())
    return defaults


def main() -> int:
    used: set[str] = set()
    for path in (ROOT / "scripts" / "nrw_events").rglob("*.py"):
        used.update(environment_variables(path))
    used -= SYSTEM_ALLOWLIST
    missing_by_document = {}
    for relative_path in DOCUMENTS:
        documented = set(PATTERN.findall((ROOT / relative_path).read_text(encoding="utf-8")))
        missing = sorted(used - documented)
        if missing:
            missing_by_document[relative_path] = missing
    if missing_by_document:
        for document, missing in missing_by_document.items():
            print(f"Undocumented environment settings in {document}: {', '.join(missing)}")
        return 1
    from nrw_events.config import RuntimeConfig

    documented_defaults = documented_env_defaults(ROOT / ".env.example")
    mismatches = []
    for variable, field in DOCUMENTED_RUNTIME_DEFAULTS.items():
        actual = float(getattr(RuntimeConfig, field))
        documented = documented_defaults.get(variable)
        if documented != actual:
            mismatches.append(f"{variable}: .env.example={documented!r}, RuntimeConfig={actual!r}")
    code_defaults = {}
    for path in sorted((ROOT / "scripts" / "nrw_events").rglob("*.py")):
        code_defaults.update({key: (value, path.name) for key, value in literal_defaults(path).items()})
    for relative_path in DOCUMENTS:
        for variable, documented in documented_values(ROOT / relative_path).items():
            actual, owner = code_defaults.get(variable, (documented, ""))
            if documented != actual:
                mismatches.append(f"{relative_path} {variable}={documented:g}, {owner} default {actual:g}")
    if mismatches:
        print("Documented defaults differ from code: " + "; ".join(mismatches))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
