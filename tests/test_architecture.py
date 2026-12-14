"""The server's structure only gets better: main.py doesn't grow, no new module leans on it, no import circles."""
import ast
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = {'.'.join(p.relative_to(ROOT).with_suffix('').parts).removesuffix('.__init__'): p
           for p in (ROOT / 'app').rglob('*.py')}

MAIN_MAX_LINES = 10_735          # lower it when you move something out; never raise it
IMPORT_MAIN = {'app.auth_routes', 'app.setup_checklist', 'app.tracker_search'}     # this list only gets shorter


def _imports(name: str, at_start: bool) -> set:
    """The app modules *name* imports; with at_start, only those needed to load it (not inside a function)."""
    found, todo = set(), [ast.parse(MODULES[name].read_text())]
    package = name if MODULES[name].name == '__init__.py' else name.rpartition('.')[0]
    while todo:
        node = todo.pop()
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                parts = package.split('.')
                base = '.'.join(parts[:len(parts) - node.level + 1] + ([base] if base else []))
            names = {f'{base}.{a.name}' for a in node.names}
            found |= {n if n in MODULES else base for n in names}
        if not (at_start and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))):
            todo += ast.iter_child_nodes(node)
    return (found & MODULES.keys()) - {name}


def test_main_does_not_grow():
    lines = len(MODULES['app.main'].read_text().splitlines())
    assert lines <= MAIN_MAX_LINES, 'new work goes in its own module with a blueprint (CLAUDE.md, "Where code goes")'


def test_no_new_module_imports_main():
    assert {m for m in MODULES if 'app.main' in _imports(m, at_start=False)} == IMPORT_MAIN


def test_no_modules_import_each_other_in_a_circle_at_start():
    TopologicalSorter({m: _imports(m, at_start=True) for m in MODULES}).prepare()       # CycleError names the circle
