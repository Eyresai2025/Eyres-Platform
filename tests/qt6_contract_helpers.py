"""Inspect native Qt6 contracts without importing hardware or GUI dependencies."""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "ui/qt6/shell.py"


def assignment(tree, name):
    return next(n.value for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))


def extract_method(path, cls, name, **namespace):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    body = next(n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    node = next(n for n in body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    code = ast.Module(body=[ast.parse("from __future__ import annotations").body[0], node], type_ignores=[])
    exec(compile(ast.fix_missing_locations(code), str(path), "exec"), namespace)
    return namespace[name]


def assert_page_registered(key, module, cls, attr, permission):
    tree = ast.parse(SHELL.read_text(encoding="utf-8"))
    specs = [tuple(ast.literal_eval(arg) for arg in node.args)
             for node in assignment(tree, "PAGE_SPECS").elts]
    keys = [spec[0] for spec in specs]
    assert keys.count(key) == 1
    assert next(spec for spec in specs if spec[0] == key)[4] == permission
    loaders = ast.literal_eval(assignment(tree, "PAGE_LOADERS"))
    assert loaders[key] == (module, cls, attr)
    page_tree = ast.parse((ROOT / (module.replace(".", "/") + ".py")).read_text(encoding="utf-8"))
    assert any(isinstance(n, ast.ClassDef) and n.name == cls for n in page_tree.body)
    # Exercise actual loader, registration and caching with a fake widget.
    widget = Mock()
    factory = Mock(return_value=widget)
    imported = Mock(return_value=SimpleNamespace(**{cls: factory}))
    ensure = extract_method("ui/qt6/shell.py", "MainShellWindow", "_ensure_page",
                            PAGE_LOADERS=loaders, importlib=SimpleNamespace(import_module=imported))
    shell = SimpleNamespace(pages={}, current_user={"username": "test"},
                            _connect_page_signals=Mock())
    shell._add_page = Mock(side_effect=lambda k, p: shell.pages.update({k: p}))
    assert ensure(shell, key) is widget
    imported.assert_called_once_with(module)
    if key == "dashboard":
        factory.assert_called_once_with()
    else:
        factory.assert_called_once_with(user=shell.current_user)
    assert getattr(shell, attr) is widget
    shell._connect_page_signals.assert_called_once_with(key, widget)
    shell._add_page.assert_called_once_with(key, widget)
    assert ensure(shell, key) is widget
    assert imported.call_count == 1
