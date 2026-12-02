"""Experiment entry point for Claude."""

from pathlib import Path

from laboratorio_proveedor_e5 import Experiment, main

from extracteval.adapters.models import anthropic

EXPERIMENT = Experiment(
    name="claude-e5-v1",
    engine="claude",
    label="Claude",
    adapter_id=anthropic.ADAPTER_ID,
    adapter_path=Path(anthropic.__file__),
    output_format="anthropic_output_config_json_schema_con_validacion_local",
    key_env="ANTHROPIC_API_KEY",
    validate_model_id=anthropic.validate_model_id,
    make_model=lambda model, key: anthropic.ClaudeModel(model, anthropic.anthropic_transport(key)),
)

if __name__ == "__main__":
    main(EXPERIMENT)
