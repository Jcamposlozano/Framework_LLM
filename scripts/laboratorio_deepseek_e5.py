"""Experiment entry point for DeepSeek."""

from pathlib import Path

from laboratorio_proveedor_e5 import Experiment, main

from extracteval.adapters.models import deepseek

EXPERIMENT = Experiment(
    name="deepseek-e5-v1",
    engine="deepseek",
    label="DeepSeek",
    adapter_id=deepseek.ADAPTER_ID,
    adapter_path=Path(deepseek.__file__),
    output_format="json_object_con_esquema_en_prompt_y_validacion_local",
    key_env="DEEPSEEK_API_KEY",
    make_model=lambda model, key: deepseek.DeepSeekChatModel(
        model, deepseek.deepseek_transport(key)
    ),
)

if __name__ == "__main__":
    main(EXPERIMENT)
