"""The server's structure only gets better: no new routes in main.py, no new module leans on it, no import circles.

The ratchets count what matters (routes, importers). The line ceiling is only a backstop with headroom, so a bug fix in
main.py never has to squeeze or split code to pass."""
import ast
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = {'.'.join(p.relative_to(ROOT).with_suffix('').parts).removesuffix('.__init__'): p
           for p in (ROOT / 'app').rglob('*.py')}

MAIN_MAX_ROUTES = 68            # lower it when you move routes out; never raise it
MAIN_MAX_LINES = 10_300         # backstop (~5% over 9,834, Dec 2026): a whole feature added here, not a fix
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


def _route_count(tree: ast.AST) -> int:
    """Handlers registered on `app` itself (@app.route, @app.get, ...); blueprints live in their own modules."""
    return sum(1 for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               for d in node.decorator_list
               if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
               and isinstance(d.func.value, ast.Name) and d.func.value.id == 'app'
               and d.func.attr in {'route', 'get', 'post', 'put', 'patch', 'delete'})


def test_main_gets_no_new_routes():
    routes = _route_count(ast.parse(MODULES['app.main'].read_text()))
    assert routes <= MAIN_MAX_ROUTES, 'new routes go in their own module with a blueprint (CLAUDE.md, "Where code goes")'


def test_route_count_sees_every_app_decorator():
    tree = ast.parse('@app.route("/a")\ndef a(): pass\n@app.post("/b")\ndef b(): pass\n@bp.route("/c")\ndef c(): pass\n'
                     '@app.errorhandler(404)\ndef d(e): pass\n')
    assert _route_count(tree) == 2


def test_main_stays_under_its_backstop():
    lines = len(MODULES['app.main'].read_text().splitlines())
    assert lines <= MAIN_MAX_LINES, 'a feature this size belongs in its own module (CLAUDE.md, "Where code goes")'


def test_no_new_module_imports_main():
    assert {m for m in MODULES if 'app.main' in _imports(m, at_start=False)} == IMPORT_MAIN


def test_no_modules_import_each_other_in_a_circle_at_start():
    TopologicalSorter({m: _imports(m, at_start=True) for m in MODULES}).prepare()       # CycleError names the circle
