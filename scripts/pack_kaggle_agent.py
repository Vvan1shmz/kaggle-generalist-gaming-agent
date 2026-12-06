#!/usr/bin/env python3
"""Build a self-contained ``dist/agent.py`` from the multi-file agent sources.

The generated file is a build artifact, never hand-edited source. It embeds the repository modules under a private
runtime package (``_gga_impl``) so the public entry can remain exactly ``agent.py`` without colliding with an ``agent``
package in the same directory.
"""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "dist" / "agent.py"
PACKAGE = "_gga_impl"


def _rewrite_entry(source: str) -> str:
    """Remove the repository-only sys.path setup and retarget package imports."""
    source = re.sub(r"(?m)^from pathlib import Path\n", "", source)
    source = re.sub(
        r"\n_ROOT = Path\(__file__\)\.resolve\(\)\.parent\.parent\n"
        r"if str\(_ROOT\) not in sys\.path:\n"
        r"    sys\.path\.insert\(0, str\(_ROOT\)\)\n",
        "\n",
        source,
    )
    source = re.sub(r"(?m)^(\s*)from agent\.", rf"\1from {PACKAGE}.agent.", source)
    source = re.sub(
        r"(?m)^(\s*)from submission\.step_log import ",
        rf"\1from {PACKAGE}.submission.step_log import ",
        source,
    )
    return source


def _source_modules() -> dict[str, str]:
    modules = {
        f"agent.{path.stem}": path.read_text()
        for path in sorted((ROOT / "agent").glob("*.py"))
        if path.name != "__init__.py"
    }
    modules["submission.step_log"] = (ROOT / "submission" / "step_log.py").read_text()
    modules["submission.agent_entry"] = _rewrite_entry((ROOT / "submission" / "agent.py").read_text())
    return {f"{PACKAGE}.{name}": source for name, source in modules.items()}


def _dependencies(name: str, source: str, known: set[str]) -> set[str]:
    package = name.rpartition(".")[0]
    dependencies: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        imported: set[str] = set()
        if isinstance(node, ast.ImportFrom):
            if node.level:
                parent = package
                for _ in range(node.level - 1):
                    parent = parent.rpartition(".")[0]
                base = f"{parent}.{node.module}" if node.module else parent
            else:
                base = node.module or ""
            imported.add(base)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        dependencies.update(candidate for candidate in imported if candidate in known)
    return dependencies


def _module_order(modules: dict[str, str]) -> list[str]:
    known = set(modules)
    graph = {name: _dependencies(name, source, known) for name, source in modules.items()}
    ordered: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        if name in visiting:
            raise RuntimeError(f"cyclic embedded-module dependency at {name}")
        visiting.add(name)
        for dependency in sorted(graph[name]):
            visit(dependency)
        visiting.remove(name)
        visited.add(name)
        ordered.append(name)

    for name in sorted(graph):
        visit(name)
    return ordered


def _render(modules: dict[str, str]) -> str:
    order = _module_order(modules)
    module_literal = repr(dict(sorted(modules.items())))
    order_literal = repr(tuple(order))
    package_prefix = PACKAGE + "."
    return f'''"""Generated Kaggle agent bundle. Do not edit; rebuild with scripts/pack_kaggle_agent.py."""

from __future__ import annotations

import sys as _sys
import types as _types

_PACKAGE = {PACKAGE!r}
_SOURCES = {module_literal}
_ORDER = {order_literal}


def _package(name):
    module = _sys.modules.get(name)
    if module is None:
        module = _types.ModuleType(name)
        module.__package__ = name.rpartition(".")[0]
        module.__path__ = []
        _sys.modules[name] = module
    parent, _, child = name.rpartition(".")
    if parent:
        _package(parent)
        setattr(_sys.modules[parent], child, module)
    return module


def _install():
    for _name in _ORDER:
        _source = _SOURCES[_name]
        if _name in _sys.modules:
            continue
        _package(_name.rpartition(".")[0])
        _module = _types.ModuleType(_name)
        _module.__package__ = _name.rpartition(".")[0]
        _module.__file__ = "<kaggle-agent:" + _name + ">"
        _module.__loader__ = None
        _sys.modules[_name] = _module
        try:
            exec(compile(_source, _module.__file__, "exec"), _module.__dict__)
        except Exception:
            _sys.modules.pop(_name, None)
            raise
        _parent, _, _child = _name.rpartition(".")
        setattr(_sys.modules[_parent], _child, _module)


_install()

from _gga_impl.submission.agent_entry import Agent

__all__ = ["Agent"]
'''


def build_bundle(output: Path = DEFAULT_OUTPUT) -> Path:
    """Write the standalone bundle and return its path."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_render(_source_modules()))
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output = build_bundle(args.output)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
