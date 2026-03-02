from __future__ import annotations

from dataclasses import fields, is_dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from types import UnionType
from typing import Any, Mapping, Union, get_args, get_origin


def to_jsonable(value: Any) -> Any:
    if value is None:
        return None
    if is_dataclass(value):
        return {field.name: to_jsonable(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if hasattr(value, "value") and not isinstance(value, (str, bytes, bytearray)):
        try:
            return to_jsonable(getattr(value, "value"))
        except Exception:
            pass
    if hasattr(value, "name") and isinstance(getattr(value, "name"), str):
        return getattr(value, "name")
    if isinstance(value, tuple):
        return [to_jsonable(item) for item in value]
    if isinstance(value, list):
        return [to_jsonable(item) for item in value]
    if isinstance(value, Mapping):
        return {key: to_jsonable(val) for key, val in value.items()}
    return value


def from_jsonable(value: Any, target_type: Any) -> Any:
    if value is None:
        return None
    if target_type in (Any, object):
        return value

    origin = get_origin(target_type)
    if origin is not None:
        args = get_args(target_type)
        if origin in (Union, UnionType):
            for arg in args:
                if arg is type(None):
                    continue
                try:
                    return from_jsonable(value, arg)
                except Exception:
                    continue
            return value
        if origin is list:
            inner = args[0] if args else Any
            return [from_jsonable(item, inner) for item in value]
        if origin is tuple:
            if len(args) == 2 and args[1] is Ellipsis:
                inner = args[0]
                return tuple(from_jsonable(item, inner) for item in value)
            return tuple(from_jsonable(item, inner) for item, inner in zip(value, args))
        if origin in (dict, Mapping):
            key_type, val_type = args if len(args) == 2 else (Any, Any)
            return {
                from_jsonable(key, key_type): from_jsonable(val, val_type)
                for key, val in value.items()
            }
        if origin is type(None):
            return None

    if target_type is datetime:
        if isinstance(value, datetime):
            return value
        return datetime.fromisoformat(value)
    if target_type is date:
        if isinstance(value, date):
            return value
        return date.fromisoformat(value)
    if target_type is time:
        if isinstance(value, time):
            return value
        return time.fromisoformat(value)

    if hasattr(target_type, "__dataclass_fields__"):
        return dataclass_from_json(value, target_type)

    return value


def dataclass_from_json(data: Mapping[str, Any], cls: type[Any]) -> Any:
    kwargs: dict[str, Any] = {}
    for field in fields(cls):
        raw = data.get(field.name)
        kwargs[field.name] = from_jsonable(raw, field.type)
    return cls(**kwargs)
