# Code Generation Templates

Custom [datamodel-code-generator](https://github.com/koxudaxi/datamodel-code-generator) templates used when generating `models.py` from the OpenTelemetry configuration JSON schema.

## `dataclass.jinja2`

Extends the default dataclass template to support `additionalProperties` from the JSON Schema. Schema types that allow additional properties (e.g. `Sampler`, `SpanExporter`, `TextMapPropagator`) get:

- `@_additional_properties` decorator — captures user-defined constructor kwargs
- `additional_properties` dataclass field with `init=False` and `default_factory=dict`

The generated field is not accepted as a constructor argument. The
`@_additional_properties` decorator assigns user-defined constructor kwargs to
the field during initialization, which keeps plugin/custom component names
flowing through typed dataclasses without a post-processing step.

Unrestricted schemas (`additionalProperties: true`), including the root
`OpenTelemetryConfiguration`, use `dict[str, Any]` so scalar and array extras
remain valid. Component schemas with object-or-null additional properties use
`dict[str, dict[str, Any] | None]`.

## Field presence

The template applies `@_track_set_fields` to each generated dataclass.
Optional fields use class-level `None` defaults, so an omitted field can be
read as `None` without storing it on the instance. Passing or assigning
`None` explicitly stores the field on the instance.

Use `_conversion._asdict_exclude_unset(model)` to read only supplied fields
recursively. Standard `dataclasses.asdict()` still includes all defaults.
The helper uses Python field names and reflects values after conversion,
including empty objects created from null component selections.

## Usage

Templates are applied automatically when regenerating models:

```sh
tox -e generate-config-models
```

The template directory is configured in `pyproject.toml` under `[tool.datamodel-codegen]`.

See `opentelemetry-configuration/src/opentelemetry/configuration/README.md` for the full schema update workflow.
