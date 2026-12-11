"""No qobit widget, screen or app reuses a name Textual already uses on its own
classes or instances. Such a name breaks silently: ``ArtistCard._name()``
shadowed ``Widget._name`` and crashed every tile, ``set_loading(name)``
overrode ``Widget.set_loading(bool)``, an ``ArtistPage._name`` put None in the
breadcrumb, and a ``_render`` would have replaced ``Widget._render``. mypy
catches only the cases whose types differ."""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
from pathlib import Path

from textual.app import App
from textual.screen import Screen
from textual.widget import Widget

import qobit.ui

UI = Path(qobit.ui.__file__).parent

# What a qobit class is meant to override: Textual's documented hooks.
OVERRIDES = {
    "BINDINGS",
    "COMMANDS",
    "CSS",
    "DEFAULT_CLASSES",
    "DEFAULT_CSS",
    "TITLE",
    "check_action",
    "compose",
    "get_theme_variable_defaults",
    "render",
    "_refresh_truecolor_filter",  # QobitApp: the transparent background
}
HOOKS = ("on_", "_on_", "watch_", "_watch_", "compute_", "validate_", "action_", "key_", "__")


class _Probe(Widget):
    pass


def _textual_names() -> set[str]:
    """Every attribute Textual gives a widget, a screen or an app, on the class
    or set on the instance (``_name`` is only the latter)."""
    names = set(dir(Widget)) | set(dir(Screen)) | set(dir(App))
    return names | set(vars(Widget())) | set(vars(Screen()))


def _ui_classes() -> list[type]:
    modules = [
        importlib.import_module(m.name)
        for m in pkgutil.walk_packages(qobit.ui.__path__, "qobit.ui.")
    ]
    return [
        cls
        for module in modules
        for _, cls in inspect.getmembers(module, inspect.isclass)
        if issubclass(cls, (Widget, App)) and cls.__module__.startswith("qobit.")
    ]


def _clashes(defined: set[str], textual: set[str]) -> set[str]:
    return {n for n in defined & textual if not n.startswith(HOOKS)} - OVERRIDES


def test_no_class_attribute_or_method_reuses_a_textual_name():
    textual = _textual_names()
    auto = set(vars(_Probe))  # what Textual's metaclass writes into every subclass
    found = {
        f"{cls.__qualname__}.{name}"
        for cls in _ui_classes()
        for name in _clashes(set(vars(cls)) - auto, textual)
    }
    assert found == set()


def _self_assignments(path: Path, classes: set[str]) -> set[str]:
    """Names assigned as ``self.<name> = ...`` in the classes of ``path`` named
    in ``classes`` (the widgets: a Rich renderable may use any name)."""
    names = set()
    for cls in ast.walk(ast.parse(path.read_text())):
        if not (isinstance(cls, ast.ClassDef) and cls.name in classes):
            continue
        for node in ast.walk(cls):
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets = [node.target]
            else:
                continue
            for target in targets:
                for el in target.elts if isinstance(target, ast.Tuple) else [target]:
                    if (
                        isinstance(el, ast.Attribute)
                        and isinstance(el.value, ast.Name)
                        and el.value.id == "self"
                    ):
                        names.add(el.attr)
    return names


def test_no_private_instance_attribute_reuses_a_textual_name():
    textual = {n for n in _textual_names() if n.startswith("_")}
    widgets = {cls.__name__ for cls in _ui_classes()}
    found = {
        f"{path.relative_to(UI)}: {name}"
        for path in sorted(UI.rglob("*.py"))
        for name in _clashes(_self_assignments(path, widgets), textual)
    }
    assert found == set()


def test_the_checks_see_a_clash(tmp_path):
    """They must be able to fail: the two shadowings that once shipped."""
    textual = _textual_names()

    class Card(Widget):
        def _name(self) -> str:  # ArtistCard's
            return "x"

    assert _clashes(set(vars(Card)) - set(vars(_Probe)), textual) == {"_name"}
    probe = tmp_path / "probe.py"
    probe.write_text("class P:\n    def __init__(self):\n        self._name = 'Artist'\n")
    assert _clashes(_self_assignments(probe, {"P"}), textual) == {"_name"}
