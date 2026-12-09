"""Request contract for taxonomy calls on Qwen, Gemini and OpenAI.

The VLM clients send ``model_json_schema()`` and parse answers with
``model_validate_json``. A call's request model therefore supplies the call's
response schema, closed for strict structured output, while accepting any list
per output field: this pipeline, not the client, reports what is wrong with an
answer, so a repair prompt can cite every violation.

Strict providers require every property, so optional properties travel as
null. Qwen does not enforce the schema when frames are attached; it receives
the same schema in its prompt.
"""

from copy import deepcopy
from typing import Any, ClassVar, Literal

from pydantic import JsonValue, TypeAdapter, create_model, model_validator
from pydantic.json_schema import (
    DEFAULT_REF_TEMPLATE,
    GenerateJsonSchema,
    JsonSchemaMode,
)

from egoreality.taxonomy.fields import CallSpec
from egoreality.taxonomy.prompts import response_schema
from egoreality.taxonomy.records import Interval, StrictModel
from egoreality.taxonomy.strict_contract import close_schema

# Every provider receives the same closed schema: OpenAI enforces it, Gemini
# reads it as response_json_schema, and Qwen gets it in its prompt.
STRICT_PROVIDERS = ("alicloud", "openai", "vertex")

# Keywords strict structured output rejects or that only local validation
# enforces. Validation still applies them to every answer.
_LOCAL_ONLY = (
    "title",
    "default",
    "minLength",
    "maxLength",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "propertyNames",
)


def _strip(node: JsonValue) -> None:
    if isinstance(node, dict):
        for key in _LOCAL_ONLY:
            node.pop(key, None)
        for key, child in node.items():
            if key in ("properties", "$defs") and isinstance(child, dict):
                # Map keys here are names, not keywords; strip their schemas.
                for schema in child.values():
                    _strip(schema)
            else:
                _strip(child)
    elif isinstance(node, list):
        for child in node:
            _strip(child)


def _bound_times(schema: dict[str, JsonValue], clip: Interval) -> None:
    """Every interval endpoint lies inside the clip. The caption has none."""
    defs = schema.get("$defs")
    interval = defs.get("Interval") if isinstance(defs, dict) else None
    properties = interval.get("properties") if isinstance(interval, dict) else None
    if not isinstance(properties, dict):
        return
    for name in ("start_s", "end_s"):
        properties[name] = {
            "type": "number",
            "minimum": clip.start_s,
            "maximum": clip.end_s,
        }


def provider_schema(call: CallSpec, clip: Interval) -> dict[str, JsonValue]:
    schema = deepcopy(response_schema(call))
    _strip(schema)
    _bound_times(schema, clip)
    close_schema(schema)
    return schema


def wrap_bare_list(outputs: tuple[str, ...], value: Any) -> Any:
    """A one-field call answered with the field's list alone means that list."""
    if isinstance(value, list) and len(outputs) == 1:
        return {outputs[0]: value}
    return value


class Request(StrictModel):
    """A call's response: one list per output field, checked downstream."""

    request_call: ClassVar[str]
    request_outputs: ClassVar[tuple[str, ...]] = ()
    request_schema: ClassVar[dict[str, JsonValue]]

    @model_validator(mode="before")
    @classmethod
    def _wrap(cls, value: Any) -> Any:
        return wrap_bare_list(cls.request_outputs, value)

    @classmethod
    def model_json_schema(
        cls,
        by_alias: bool = True,
        ref_template: str = DEFAULT_REF_TEMPLATE,
        schema_generator: type[GenerateJsonSchema] = GenerateJsonSchema,
        mode: JsonSchemaMode = "validation",
        *,
        union_format: Literal["any_of", "primitive_type_array"] = "any_of",
    ) -> dict[str, JsonValue]:
        return deepcopy(cls.request_schema)


def request_model(call: CallSpec, *, provider: str, clip: Interval) -> type[Request]:
    if provider not in STRICT_PROVIDERS:
        raise ValueError("taxonomy calls run on Qwen, Gemini or OpenAI")
    model = create_model(
        f"request_{call.name}",
        __base__=Request,
        __config__=None,
        __doc__=None,
        __module__=__name__,
        __validators__=None,
        __cls_kwargs__=None,
        __qualname__=None,
        **{name: (list[JsonValue], ...) for name in call.outputs},
    )
    model.request_call = call.name
    model.request_outputs = call.outputs
    model.request_schema = provider_schema(call, clip)
    return model


def decode_response(call: CallSpec, payload: str) -> dict[str, list[JsonValue]]:
    """Each output field's raw records, or ValueError naming what is malformed."""
    value = wrap_bare_list(call.outputs, TypeAdapter(JsonValue).validate_json(payload))
    if not isinstance(value, dict):
        raise ValueError("the response must be a JSON object")
    missing = [name for name in call.outputs if name not in value]
    extra = sorted(set(value) - set(call.outputs))
    if missing or extra:
        raise ValueError(
            "the response must have exactly these keys: " + ", ".join(call.outputs)
        )
    result: dict[str, list[JsonValue]] = {}
    for name in call.outputs:
        records = value[name]
        if not isinstance(records, list):
            raise ValueError(f"{name} must be a list of records")
        result[name] = records
    return result
