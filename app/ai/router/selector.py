"""Per-call `Literal` output schemas for selectors (ADR 0210 §4.2, the action-selector pattern).

A selector task picks among candidates built by code. Its output model declares the chosen id as a
plain `str`; before each call the caller narrows that field to exactly the ids it offers:

    output_type = narrow_choices(DeskSelection, {"selected.candidate_id": offered_ids})
    result = await router.run(ctx, "desk_plan_logistics", ..., output_type=output_type)

The narrowed model is a subclass of the registered schema, so the router accepts it for the task,
the providers' structured-output modes receive an `enum` of the offered ids (constrained decoding
where the provider supports it), and Pydantic rejects any other id. A model that invents an id
fails validation: the router retries once, falls back, and ends `needs_review` with no output.

Paths are dotted field names; a step may cross a nested model directly, inside `list[...]` /
`tuple[..., ...]`, or inside `X | None`. The leaf must be a `str` field (also `str | None`,
`list[str]`, `list[Annotated[str, ...]]`). Narrowed models are cached per (schema, choices).
"""

from __future__ import annotations

import copy
import types
import typing
import weakref
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any, Literal, Union

from pydantic import BaseModel, create_model

# A selector offering more than this many candidates is a design problem (and providers cap enum
# sizes in strict schemas; TODO(verify) each provider's limit before raising it).
MAX_CHOICES = 500
MAX_CHOICE_LENGTH = 200

# Narrowed model -> the registered schema it was derived from.
_ORIGINS: weakref.WeakKeyDictionary[type[BaseModel], type[BaseModel]] = weakref.WeakKeyDictionary()


class ChoiceError(ValueError):
    """The choices or the path cannot be narrowed (a programming error, never model output)."""


def narrow_choices[T: BaseModel](base: type[T], choices: Mapping[str, Sequence[str]]) -> type[T]:
    """A subclass of `base` whose fields at the given dotted paths accept only these strings."""
    if not choices:
        raise ChoiceError("no fields to narrow")
    frozen = tuple(sorted((path, _validated(path, ids)) for path, ids in choices.items()))
    narrowed = _narrow_cached(base, frozen)
    return typing.cast(type[T], narrowed)


def schema_root(output_type: type[BaseModel]) -> type[BaseModel]:
    """The registered schema an output type stands for: itself, or the schema it narrows."""
    return _ORIGINS.get(output_type, output_type)


def _validated(path: str, ids: Sequence[str]) -> tuple[str, ...]:
    if isinstance(ids, str):
        raise ChoiceError(f"{path}: pass a sequence of ids, not one string")
    values = tuple(ids)
    if not values:
        raise ChoiceError(f"{path}: a selector needs at least one choice")
    if len(values) > MAX_CHOICES:
        raise ChoiceError(f"{path}: {len(values)} choices (at most {MAX_CHOICES})")
    for value in values:
        if not isinstance(value, str) or not value or len(value) > MAX_CHOICE_LENGTH:
            raise ChoiceError(f"{path}: choices are non-empty strings of at most 200 characters")
    if len(set(values)) != len(values):
        raise ChoiceError(f"{path}: duplicate choices")
    return values


@lru_cache(maxsize=256)
def _narrow_cached(
    base: type[BaseModel], choices: tuple[tuple[str, tuple[str, ...]], ...]
) -> type[BaseModel]:
    narrowed = _narrow(base, [(path.split("."), ids) for path, ids in choices])
    _ORIGINS[narrowed] = schema_root(base)
    return narrowed


def _narrow(
    model: type[BaseModel], paths: Sequence[tuple[list[str], tuple[str, ...]]]
) -> type[BaseModel]:
    groups: dict[str, list[tuple[list[str], tuple[str, ...]]]] = {}
    for steps, ids in paths:
        groups.setdefault(steps[0], []).append((steps[1:], ids))
    overrides: dict[str, Any] = {}
    for name, rest in groups.items():
        field = model.model_fields.get(name)
        if field is None:
            raise ChoiceError(f"{model.__name__} has no field {name!r}")
        leaves = [ids for steps, ids in rest if not steps]
        deeper = [(steps, ids) for steps, ids in rest if steps]
        if leaves and deeper:
            raise ChoiceError(f"{model.__name__}.{name}: a field is either a leaf or a model")
        info = copy.copy(field)
        if leaves:
            if len(leaves) > 1:
                raise ChoiceError(f"{model.__name__}.{name}: narrowed twice")
            annotation = _replace(field.annotation, str, Literal[leaves[0]], name)
            # String constraints (max_length, pattern) do not apply to a Literal; a container's
            # own limits (a list's max_length) stay.
            if typing.get_origin(_without_none(field.annotation)) not in (
                list,
                set,
                frozenset,
                tuple,
            ):
                info.metadata = []
        else:
            inner = _nested_model(field.annotation, name)
            annotation = _replace(field.annotation, inner, _narrow(inner, deeper), name)
        info.annotation = annotation
        overrides[name] = (annotation, info)
    return create_model(model.__name__, __base__=model, __module__=model.__module__, **overrides)


def _without_none(annotation: Any) -> Any:
    """`X | None` -> `X` (unchanged when it isn't an optional of one type)."""
    if typing.get_origin(annotation) in (Union, types.UnionType):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _nested_model(annotation: Any, name: str) -> type[BaseModel]:
    found = [a for a in _leaves(annotation) if isinstance(a, type) and issubclass(a, BaseModel)]
    if len(found) != 1:
        raise ChoiceError(f"field {name!r} does not hold exactly one nested model")
    return found[0]


def _leaves(annotation: Any) -> list[Any]:
    args = typing.get_args(annotation)
    if not args:
        return [annotation]
    out: list[Any] = []
    for arg in args:
        if arg is not Ellipsis:
            out.extend(_leaves(arg))
    return out


def _replace(annotation: Any, old: Any, new: Any, name: str) -> Any:
    """`annotation` with `old` swapped for `new` (directly, in list/tuple/set, or a union)."""
    if annotation is old:
        return new
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated and typing.get_args(annotation)[0] is old:
        # e.g. `list[Annotated[str, StringConstraints(...)]]`: the item's string limits do not
        # apply to a Literal, as at the top level (`info.metadata = []`).
        return new
    args = typing.get_args(annotation)
    if origin in (Union, types.UnionType):
        replaced = tuple(_replace(a, old, new, name) if a is not type(None) else a for a in args)
        return Union[replaced]  # noqa: UP007 - built from a runtime tuple
    if origin in (list, set, frozenset) and len(args) == 1:
        return origin[_replace(args[0], old, new, name)]
    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        return tuple[_replace(args[0], old, new, name), ...]  # type: ignore[misc]
    raise ChoiceError(f"field {name!r}: cannot narrow {annotation!r}")
