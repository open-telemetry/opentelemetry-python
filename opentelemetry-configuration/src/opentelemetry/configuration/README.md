# SDK Declarative Configuration

This package implements [OpenTelemetry file-based configuration](https://opentelemetry.io/docs/specs/otel/configuration).

## Files

- `schema.json`: vendored copy of the [OpenTelemetry configuration JSON schema](https://github.com/open-telemetry/opentelemetry-configuration)
- `models.py`: Python dataclasses generated from `schema.json` by [datamodel-code-generator](https://github.com/koxudaxi/datamodel-code-generator), using a custom template from `opentelemetry-configuration/codegen/` (see that directory's README for details)
- `_generated_validator.py` and `_validation_exceptions.py`: a validator generated from `schema.json` by [fastjsonschema](https://github.com/horejsek/python-fastjsonschema), and the exception classes it raises, copied from fastjsonschema. `opentelemetry-configuration/codegen/_generate_validator.py` writes both files, do not edit them by hand. This keeps `jsonschema` and `fastjsonschema` out of the runtime dependencies of this package.

## Spec conformance

Which fields of the configuration schema the Python SDK actually applies at runtime is tracked in the shared [language support status matrix](https://github.com/open-telemetry/opentelemetry-configuration/blob/main/language-support-status.md#python) in the `opentelemetry-configuration` repository. The Python column is the source of truth; update [`schema/meta_schema_language_python.yaml`](https://github.com/open-telemetry/opentelemetry-configuration/blob/main/schema/meta_schema_language_python.yaml) there when wiring lands or changes, and the matrix regenerates.

## Updating the schema

1. Pick the desired release tag from the [opentelemetry-configuration releases](https://github.com/open-telemetry/opentelemetry-configuration/releases) and overwrite `opentelemetry-configuration/src/opentelemetry/configuration/schema.json` with the `opentelemetry_configuration.json` published on that release.

2. Regenerate `models.py`:

   ```sh
   tox -e generate-config-models
   ```

3. Regenerate the validator:

   ```sh
   tox -e generate-config-validator
   ```

   `opentelemetry-configuration/tests/test_generated_validator.py` fails if the committed validator does not match `schema.json`. It also fails if the schema starts using a keyword fastjsonschema ignores, such as `prefixItems` or `unevaluatedProperties`.

4. Bump `_SUPPORTED_SCHEMA_MAJOR` / `_SUPPORTED_SCHEMA_MINOR` in `file/_loader.py` to the version of the vendored schema.

5. Update any version string references in tests and source:

   ```sh
   grep -r "OLD_VERSION" opentelemetry-configuration/
   ```
