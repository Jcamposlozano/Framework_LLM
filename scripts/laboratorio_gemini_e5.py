"""Experiment entry point for Gemini."""

from pathlib import Path

from laboratorio_proveedor_e5 import Experiment, main

from extracteval.adapters.models import gemini

EXPERIMENT = Experiment(
    name="gemini-e5-v1",
    engine="gemini",
    label="Gemini",
    adapter_id=gemini.ADAPTER_ID,
    adapter_path=Path(gemini.__file__),
    output_format="gemini_response_json_schema_con_validacion_local",
    key_env="GEMINI_API_KEY",
    validate_model_id=gemini.validate_model_id,
    make_model=lambda model, key: gemini.GeminiModel(model, gemini.gemini_transport(key)),
)

if __name__ == "__main__":
    main(EXPERIMENT)
