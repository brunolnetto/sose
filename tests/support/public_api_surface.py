"""Generated snapshot of the public ``sose.api`` surface (#968, 1.0 readiness §1).

The snapshot is derived from the live module, never maintained by hand. For every
name in ``sose.api.__all__`` it records the kind of object and its signature; for
a class it also records the constructor signature and every public member that a
``sose`` class in its MRO defines (methods, properties, attributes), and the
members of an enum. Members inherited from third-party bases (``pydantic.BaseModel``,
``typing.Protocol``, ``object``) are not SOSE's contract and are left out.

Signatures are rendered by this module rather than by ``str(inspect.Signature)``,
so the text is the same on every supported Python (3.12–3.15): string annotations
are kept as written (minus the quotes of a quoted forward reference), evaluated ones are rendered from their ``typing`` structure
(``Optional[X]`` and ``Union[X, Y]`` become ``X | None`` and ``X | Y``, classes are
named by their qualified name), object addresses are removed from defaults, and
set defaults are rendered sorted (string hashing is salted per process).

``docs/architecture/public-api.v1.json`` is the committed result.
``tests/unit/sose/architecture/test_public_api_surface.py`` fails when it differs
from a fresh snapshot. Regenerate it after a **reviewed** change with::

    python -c "from tests.support.public_api_surface import write; write()"
"""

from __future__ import annotations

import dataclasses
import difflib
import enum
import functools
import importlib
import inspect
import json
import re
import types
import typing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_JSON = ROOT / "docs/architecture/public-api.v1.json"
REGENERATE = 'python -c "from tests.support.public_api_surface import write; write()"'
MODULE = "sose.api"
SCHEMA_VERSION = 1

_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
_SPACE = re.compile(r"\s+")
_QUOTED_NAME = re.compile(r"""(['"])([A-Za-z_][\w.]*)\1""")
_NONE_TYPE = type(None)


# --- annotation and signature rendering ----------------------------------------------


def _name(obj: object) -> str:
    return getattr(obj, "__qualname__", None) or getattr(obj, "__name__", None) or repr(obj)


def type_text(annotation: object) -> str:
    """A version-independent rendering of an annotation."""
    if isinstance(annotation, str):
        text = _SPACE.sub(" ", annotation).strip()
        # Quoting a forward reference ("X" vs X) is not an API change; Literal values are.
        return text if "Literal[" in text else _QUOTED_NAME.sub(r"\2", text)
    if annotation is None or annotation is _NONE_TYPE:
        return "None"
    if annotation is Ellipsis:
        return "..."
    if isinstance(annotation, typing.ForwardRef):
        return annotation.__forward_arg__
    if isinstance(annotation, typing.TypeVar):
        return annotation.__name__
    if isinstance(annotation, list):  # Callable[[A, B], R] arguments
        return "[" + ", ".join(type_text(item) for item in annotation) + "]"
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is typing.Union or origin is types.UnionType:
        return " | ".join(type_text(arg) for arg in args)
    if origin is typing.Literal:
        return "Literal[" + ", ".join(repr(arg) for arg in args) + "]"
    if origin is typing.Annotated:
        return type_text(args[0])
    if origin is not None:
        rendered = ", ".join(type_text(arg) for arg in args)
        return f"{_name(origin)}[{rendered}]" if args else _name(origin)
    if isinstance(annotation, type):
        return _name(annotation)
    return _ADDRESS.sub("", repr(annotation)).replace("typing.", "")


def _default_text(value: object) -> str:
    """``repr`` without addresses; set elements sorted, since str hashing is salted."""
    if isinstance(value, (set, frozenset)):
        items = ", ".join(sorted(_default_text(item) for item in value))
        if isinstance(value, frozenset):
            return f"frozenset({{{items}}})" if value else "frozenset()"
        return f"{{{items}}}" if value else "set()"
    return _ADDRESS.sub("", repr(value))


def signature_text(obj: object) -> str | None:
    """``(a: int, *, b: str = 'x') -> None``, or ``None`` when Python cannot tell."""
    try:
        signature = inspect.signature(obj)
    except (TypeError, ValueError):
        return None
    parts: list[str] = []
    star_written = False
    params = list(signature.parameters.values())
    for index, param in enumerate(params):
        if param.kind is param.KEYWORD_ONLY and not star_written:
            parts.append("*")
        if param.kind in (param.KEYWORD_ONLY, param.VAR_POSITIONAL):
            star_written = True
        prefix = {param.VAR_POSITIONAL: "*", param.VAR_KEYWORD: "**"}.get(param.kind, "")
        text = prefix + param.name
        if param.annotation is not param.empty:
            text += ": " + type_text(param.annotation)
        if param.default is not param.empty:
            text += (" = " if param.annotation is not param.empty else "=") + _default_text(
                param.default)
        parts.append(text)
        is_last_positional_only = param.kind is param.POSITIONAL_ONLY and (
            index + 1 == len(params) or params[index + 1].kind is not param.POSITIONAL_ONLY)
        if is_last_positional_only:
            parts.append("/")
    rendered = "(" + ", ".join(parts) + ")"
    if signature.return_annotation is not signature.empty:
        rendered += " -> " + type_text(signature.return_annotation)
    return rendered


# --- surface collection --------------------------------------------------------------


def _is_sose(klass: type) -> bool:
    return klass.__module__ == "sose" or klass.__module__.startswith("sose.")


def _excluded_member_names(cls: type) -> set[str]:
    names: set[str] = set()
    if dataclasses.is_dataclass(cls):
        names |= {field.name for field in dataclasses.fields(cls)}
    model_fields = getattr(cls, "model_fields", None)
    if isinstance(model_fields, dict):
        names |= set(model_fields)
        for base in cls.__mro__:
            if not _is_sose(base) and base.__module__.startswith("pydantic"):
                names |= set(dir(base))
    return names


def _member_entry(raw: object) -> dict:
    if isinstance(raw, staticmethod):
        return {"kind": "staticmethod", "signature": signature_text(raw.__func__)}
    if isinstance(raw, classmethod):
        return {"kind": "classmethod", "signature": signature_text(raw.__func__)}
    if isinstance(raw, property):
        kind = "property" if raw.fset is None else "settable property"
        returns = signature_text(raw.fget) if raw.fget is not None else None
        return {"kind": kind, "signature": returns}
    if isinstance(raw, functools.cached_property):
        return {"kind": "cached_property", "signature": signature_text(raw.func)}
    if inspect.isfunction(raw):
        return {"kind": "method", "signature": signature_text(raw)}
    return {"kind": "attribute"}


def _class_annotations(klass: type) -> dict[str, object]:
    try:
        return dict(inspect.get_annotations(klass))
    except Exception:  # an unevaluable annotation is left out
        return {}


def _members(cls: type) -> dict[str, dict]:
    excluded = _excluded_member_names(cls)
    members: dict[str, dict] = {}
    seen: set[str] = set()
    for klass in cls.__mro__:
        if not _is_sose(klass):
            continue
        for name, raw in vars(klass).items():
            if name in seen:
                continue
            seen.add(name)
            if name.startswith("_") or name in excluded:
                continue
            members[name] = _member_entry(raw)
        for name, annotation in _class_annotations(klass).items():
            if name in seen:
                continue
            seen.add(name)
            if name.startswith("_") or name in excluded:
                continue
            members[name] = {"kind": "attribute", "annotation": type_text(annotation)}
    return dict(sorted(members.items()))


def _class_kind(cls: type) -> str:
    if issubclass(cls, enum.Enum):
        return "enum"
    if getattr(cls, "_is_protocol", False):
        return "protocol"
    if isinstance(getattr(cls, "model_fields", None), dict):
        return "pydantic model"
    if dataclasses.is_dataclass(cls):
        params = cls.__dataclass_params__
        return "frozen dataclass" if params.frozen else "dataclass"
    return "class"


def _class_entry(cls: type) -> dict:
    kind = _class_kind(cls)
    entry: dict = {"kind": kind}
    if kind == "enum":
        entry["members"] = {member.name: _default_text(member.value) for member in cls}
        return entry
    if kind != "protocol":
        entry["signature"] = signature_text(cls)
    entry["members"] = _members(cls)
    return entry


def describe(obj: object) -> dict:
    if inspect.isclass(obj):
        return _class_entry(obj)
    if callable(obj):
        return {"kind": "function", "signature": signature_text(obj)}
    return {"kind": "value", "type": _name(type(obj))}


def collect() -> dict:
    module = importlib.import_module(MODULE)
    names = sorted(module.__all__)
    return {
        "schema_version": SCHEMA_VERSION,
        "module": MODULE,
        "names": {name: describe(getattr(module, name)) for name in names},
    }


# --- committed file and drift reporting ----------------------------------------------


def load() -> dict:
    return json.loads(SNAPSHOT_JSON.read_text(encoding="utf-8"))


def dumps(document: dict) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def write(document: dict | None = None) -> None:
    """Regenerate the committed snapshot from the live ``sose.api``."""
    document = collect() if document is None else document
    SNAPSHOT_JSON.write_text(dumps(document), encoding="utf-8")


def _flatten(document: dict) -> dict[str, str]:
    """``Name`` and ``Name.member`` mapped to the JSON of their description."""
    flat: dict[str, str] = {}
    for name, entry in document.get("names", {}).items():
        head = {key: value for key, value in entry.items() if key != "members"}
        flat[name] = json.dumps(head, sort_keys=True)
        members = entry.get("members", {})
        for member, description in members.items():
            flat[f"{name}.{member}"] = json.dumps(description, sort_keys=True)
    return flat


def drift(expected: dict, actual: dict) -> tuple[list[str], list[str], list[str]]:
    """(additions, removals, changes) from the committed snapshot to the live surface."""
    old, new = _flatten(expected), _flatten(actual)
    additions = sorted(new.keys() - old.keys())
    removals = sorted(old.keys() - new.keys())
    changes = sorted(key for key in old.keys() & new.keys() if old[key] != new[key])
    return additions, removals, changes


def stale_message(expected: dict, actual: dict) -> str:
    additions, removals, changes = drift(expected, actual)
    header = (f"{SNAPSHOT_JSON.relative_to(ROOT)} differs from the live public surface of "
              f"{MODULE}: an unreviewed public API change.")
    lines = [header]
    if removals or changes:
        lines.append(
            "Removals and signature/kind changes are BREAKING: they need a documented "
            "deprecation cycle (docs/releases/release-policy.md, ADR-0011) and "
            "release-note migration guidance before the old form disappears.")
    if additions:
        lines.append(
            "Additions are compatible, but they extend the public contract and must be "
            "reviewed as compatibility changes (docs/architecture/public-api.md).")
    for label, keys in (("removed", removals), ("changed", changes), ("added", additions)):
        lines += [f"  {label}: {key}" for key in keys]
    lines.append(f"\nOnce the change is reviewed, regenerate the snapshot with:\n    {REGENERATE}\n")
    diff = difflib.unified_diff(dumps(expected).splitlines(), dumps(actual).splitlines(),
                                "committed public-api.v1.json", "regenerated", lineterm="", n=1)
    return "\n".join(lines + list(diff)[:200])
