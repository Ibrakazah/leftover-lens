"""Model-facing JSON Schema: one self-contained, strict schema per response model.

Pydantic's `model_json_schema()` is written for validators: nested models are `$ref`s into `$defs`,
every node has a `title`, fields with defaults are optional. Vision models behind OpenRouter accept
different subsets of JSON Schema (Gemini rejects `$ref`; OpenAI strict mode needs every property in
`required` and `additionalProperties: false`), so the providers send this common denominator, both in
`response_format` and in the prompt. Answers are still validated by the original Pydantic model.
"""

from __future__ import annotations

import copy
from typing import Any, Final

from pydantic import BaseModel

_DROPPED: Final = frozenset({"title", "default", "discriminator"})
"""Keywords removed everywhere: noise for the model (`title`), meaningless once every property is
required (`default`), or pointing into the removed `$defs` (`discriminator.mapping`)."""

_DEFS_KEYS: Final = ("$defs", "definitions")
_REF_PREFIXES: Final = ("#/$defs/", "#/definitions/")

_SCHEMA_MAPS: Final = frozenset({"properties", "patternProperties"})
"""Keywords whose value maps names to subschemas: the names are data, never dropped."""

_SCHEMA_VALUES: Final = frozenset(
    {
        "items",
        "prefixItems",
        "additionalProperties",
        "anyOf",
        "oneOf",
        "allOf",
        "not",
        "contains",
        "if",
        "then",
        "else",
        "propertyNames",
        "unevaluatedItems",
        "unevaluatedProperties",
    }
)
"""Keywords whose value is a subschema or a list of subschemas."""


class SchemaError(ValueError):
    """The schema cannot be made self-contained: a recursive model or a `$ref` that does not resolve."""


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Self-contained strict JSON Schema of `model` for structured outputs.

    - every `$ref` is inlined (keywords next to it, e.g. a field's `description`, win) and `$defs` is gone;
    - the `title` and `default` keywords are dropped everywhere (properties *named* "title" or "default" stay);
    - every object with `properties` gets `additionalProperties: false` and lists all of them in `required`.

    Free-form objects (`dict[...]` fields: no `properties`) are left as they are: strict servers reject
    them loudly, which beats silently forcing them empty. Recursive models raise `SchemaError`.
    """
    schema = model.model_json_schema()
    defs: dict[str, Any] = {}
    for key in _DEFS_KEYS:
        defs.update(schema.pop(key, None) or {})
    return _strict(schema, defs, ())


def _strict(node: dict[str, Any], defs: dict[str, Any], stack: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "$ref" in node:
        name = _ref_name(node["$ref"], defs)
        if name in stack:
            chain = " -> ".join((*stack, name))
            raise SchemaError(f"recursive model cannot be inlined: {chain}")
        out.update(_strict(defs[name], defs, (*stack, name)))
    for key, value in node.items():
        if key == "$ref" or key in _DEFS_KEYS or key in _DROPPED:
            continue
        if key in _SCHEMA_MAPS and isinstance(value, dict):
            out[key] = {name: _subschema(sub, defs, stack) for name, sub in value.items()}
        elif key in _SCHEMA_VALUES:
            out[key] = _subschema(value, defs, stack)
        else:
            out[key] = copy.deepcopy(value)
    properties = out.get("properties")
    if isinstance(properties, dict):
        out["required"] = list(properties)
        out["additionalProperties"] = False
    return out


def _subschema(value: Any, defs: dict[str, Any], stack: tuple[str, ...]) -> Any:
    if isinstance(value, dict):
        return _strict(value, defs, stack)
    if isinstance(value, list):
        return [_subschema(item, defs, stack) for item in value]
    return value  # boolean schema (true / false)


def _ref_name(ref: Any, defs: dict[str, Any]) -> str:
    if isinstance(ref, str):
        for prefix in _REF_PREFIXES:
            if ref.startswith(prefix) and ref[len(prefix) :] in defs:
                return ref[len(prefix) :]
    raise SchemaError(f"$ref {ref!r} does not point into this schema's definitions")
