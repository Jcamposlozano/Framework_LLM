"""Lab integration uses an invented local corpus; no patient notes are fixtures."""

import hashlib
import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from laboratorio_yaml_json import LabError, create_simple, prepare_specification, write_json  # noqa: E402
from verificacion_laboratorio import (  # noqa: E402
    execute_verification,
    prepare_verification,
    register_original,
    verification_status,
)

from extracteval.core.documents import Document  # noqa: E402
from extracteval.core.verification import VerificationInput  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def lab(tmp_path):
    path = tmp_path / "synthetic-lab"
    create_simple(path)
    variables = {}
    dictionary = json.loads((ROOT / "configs/epoc/dictionary.v1.json").read_bytes())
    for variable in dictionary["variables"]:
        variables[variable["variable_id"]] = {
            "type": variable["data_type"],
            "definition": "Synthetic operational definition",
            "allowed_values": variable["categories"],
            "correctness_criteria": ["Pending expert approval."],
        }
    spec = {
        "dictionary_id": "synthetic-lab",
        "version": "draft.v1",
        "status": "pending",
        "principles": ["Only documented evidence."],
        "variables": variables,
        "consistency_checks": [
            {
                "id": "active",
                "if": {"estado_paciente": "exacerbacion_activa"},
                "then": {"exacerbacion_actual": "true"},
            }
        ],
    }
    (path / "01_especificacion/especificacion.yaml").write_text(yaml.safe_dump(spec))
    prepare_specification(path)
    document = Document(
        document_id="synthetic-document", text="Texto clínico inventado para prueba local."
    )
    write_json(path / "datos/documentos.json", [document.model_dump(mode="json")], private=True)
    return path


def test_lab_prepare_uses_its_dictionary_preserves_corpus_and_seven_stages(lab):
    corpus = (lab / "datos/documentos.json").read_bytes()
    state = (lab / "control/estado.json").read_bytes()
    prepare_verification(lab)
    root = lab / "configuraciones/verificacion/v1"
    executable = json.loads((root / "diccionario.json").read_bytes())
    assert executable["artifact"]["artifact_id"] == "synthetic-lab"
    assert len(executable["variables"]) == 6
    assert executable["clinically_approved"] is False
    assert len(executable["review_rules"]) == 1
    assert executable["review_rules"][0]["approved"] is False
    prepare_verification(lab)
    assert (lab / "datos/documentos.json").read_bytes() == corpus
    assert (lab / "control/estado.json").read_bytes() == state
    assert len(json.loads(state)["etapas"]) == 7


def test_lab_demo_each_stage_and_progress(lab):
    prepare_verification(lab)
    assert execute_verification(lab, stage="independent") == 0
    report = verification_status(lab)
    assert report["ejecuciones"][0]["lectura_independiente"] is True
    assert report["ejecuciones"][0]["comparacion"] is False
    assert execute_verification(lab, stage="compare") == 0
    assert execute_verification(lab, stage="reconcile") == 0
    report = verification_status(lab)
    row = report["ejecuciones"][0]
    assert row["integridad"] and row["reconciliacion"]
    assert row["discrepancias"] == 1 and row["revision_humana"] == 6
    assert report["metricas_exactitud_calculadas"] is False
    assert execute_verification(lab) == 0


@pytest.mark.parametrize("provider", ["deepseek", "gemini", "claude"])
def test_provider_uses_same_dictionary_blind_v_and_resumes(lab, tmp_path, provider):
    from extraccion_laboratorio import prepare_extraction
    from laboratorio_claude_e5 import EXPERIMENT as CLAUDE
    from laboratorio_deepseek_e5 import EXPERIMENT as DEEPSEEK
    from laboratorio_gemini_e5 import EXPERIMENT as GEMINI
    from laboratorio_proveedor_e5 import ProviderAuthorization, run_one, setup_configuration

    from extracteval.adapters.models.anthropic import ClaudeModel
    from extracteval.adapters.models.deepseek import DeepSeekChatModel
    from extracteval.adapters.models.gemini import GeminiModel
    from extracteval.application.extraction import ExtractionExecution
    from extracteval.core.hashing import content_hash

    prepare_verification(lab, "e5-b-negacion-v1", regla_b_ficha=True)
    config = prepare_extraction(lab, "e5-b-negacion-v1")
    document = Document.model_validate_json((config.parent / "demo-documento.json").read_bytes())
    payload = (config.parent / "demo-respuesta.json").read_text()
    if provider == "claude":
        response = json.loads(payload)
        response["variables"][0]["uncertainty_flags"] = ["x" * 128]
        payload = json.dumps(response)
    reference = {
        "diccionario": read_profile_dictionary(lab),
    }
    write_json(lab / "04_referencia/referencia_consolidada_e4.json", reference)
    experiment = {"deepseek": DEEPSEEK, "gemini": GEMINI, "claude": CLAUDE}[provider]
    model_id = f"{provider}-test"
    a, v = setup_configuration(lab, model_id, experiment)
    approval = ProviderAuthorization(
        proveedor=provider,
        alcance="extract_a_verify_v",
        sorteo_sha256="a" * 64,
        document_hash=content_hash(document),
        authorization_reference="synthetic-fixture",
        institutional_authorization=True,
        personal_data_processing_authorized=True,
        appropriately_deidentified=True,
        retention_and_access_reviewed=True,
        provider_transfer_authorized=True,
    )
    sent = []

    def send(request, timeout):
        sent.append(request)
        return {
            "model": model_id,
            "choices": [{"finish_reason": "stop", "message": {"content": payload}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        }

    def send_gemini(requested_model, request, timeout):
        assert requested_model == model_id
        sent.append(request)
        return {
            "modelVersion": "gemini-test-effective",
            "responseId": "-synthetic",
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": "hidden", "thought": True}, {"text": payload}]},
                }
            ],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3},
        }

    def send_claude(request, timeout):
        sent.append(request)
        return {
            "model": "claude-test-effective",
            "id": "msg_synthetic",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": payload}],
            "usage": {
                "input_tokens": 2,
                "cache_creation_input_tokens": 1,
                "cache_read_input_tokens": 2,
                "output_tokens": 3,
            },
        }

    if provider == "deepseek":
        model = DeepSeekChatModel(model_id, send)
    elif provider == "gemini":
        model = GeminiModel(model_id, send_gemini)
    else:
        model = ClaudeModel(model_id, send_claude)
    root = tmp_path / provider
    assert run_one(document, root, approval, a, v, model, experiment) == "completa"
    assert run_one(document, root, approval, a, v, model, experiment) == "completa"
    assert len(sent) == 2
    for request in sent:
        if provider == "deepseek":
            assert request["model"] == model_id
            assert request["response_format"] == {"type": "json_object"}
            assert "esquema JSON" in request["messages"][0]["content"]
            content = request["messages"][1]["content"]
        elif provider == "gemini":
            config = request["generationConfig"]
            assert config["responseMimeType"] == "application/json"
            schema = config["responseJsonSchema"]
            assert schema["properties"]["contract_version"]["enum"] == ["1.0"]
            assert "pattern" not in json.dumps(schema)
            content = request["contents"][0]["parts"][0]["text"]
        else:
            assert request["model"] == model_id
            assert request["max_tokens"] > 0
            format_ = request["output_config"]["format"]
            assert format_["type"] == "json_schema"
            schema = format_["schema"]
            assert schema["properties"]["contract_version"]["enum"] == ["1.0"]
            assert schema["additionalProperties"] is False
            assert schema["$defs"]
            assert "pattern" not in json.dumps(schema)
            content = request["messages"][0]["content"]
        input_payload = json.loads(content)
        assert set(input_payload) == {"dictionary", "document"}
        assert input_payload["document"]["document_id"] == document.document_id
    saved = ExtractionExecution.model_validate_json((root / "a/execution.json").read_bytes())
    assert saved.requested_configuration.extractor.adapter_id == experiment.adapter_id
    assert saved.audit.response.model.engine == provider
    assert saved.audit.response.usage.input_tokens == 5
    if provider == "gemini":
        assert saved.audit.response.model.model_id == "gemini-test-effective"
        assert saved.audit.response.provider_request_id == "gemini:-synthetic"
    if provider == "claude":
        assert saved.audit.response.model.model_id == "claude-test-effective"
        assert saved.audit.response.provider_request_id == "msg_synthetic"
        findings = {
            finding.code for result in saved.extraction_a.results for finding in result.findings
        }
        assert "uncertainty:" + "x" * 128 in findings
    assert not (lab / "ejecuciones/e5-b-negacion-v1").exists()


def read_profile_dictionary(lab):
    origin = lab / "configuraciones/verificacion/e5-b-negacion-v1/fuente.json"
    return json.loads(origin.read_bytes())["source_dictionary"]


@pytest.mark.parametrize(
    ("text", "rule_id", "offset_delta", "section", "expected"),
    [
        ("Sin exacerbación actual.", True, 0, None, "REPLACE_WITH_VERIFIED"),
        ("Sin exacerbación actual.", False, 0, None, "HUMAN_REVIEW"),
        ("Sin exacerbación actual.", True, 1, None, "HUMAN_REVIEW"),
        ("Sin exacerbación actual.", True, 0, "inventada", "HUMAN_REVIEW"),
        ("Si refiere sin exacerbación actual. Control posterior.", True, 0, None, "HUMAN_REVIEW"),
        ("Consulta anterior. Sin exacerbación actual.", False, 0, None, "HUMAN_REVIEW"),
    ],
)
def test_lab_reconciles_with_the_opt_in_epoc_rule(
    lab, text, rule_id, offset_delta, section, expected
):
    version = "e5-b-v1"
    prepare_verification(lab, version, regla_b_ficha=True)
    root = lab / "configuraciones/verificacion" / version
    policy = json.loads((root / "politica.json").read_bytes())
    rule = policy["replacement_rules"][0]
    inputs = json.loads((root / "demo-entrada.json").read_bytes())
    payload = json.loads((root / "demo-verificador.json").read_bytes())
    document_id = inputs["document"]["document_id"]
    inputs["document"].update(text=text, sections=[])
    original = inputs["extraction_a"]
    original_value = next(
        result
        for result in original["results"]
        if result["trace"]["variable_id"] == "exacerbacion_actual"
    )
    original_value["value"]["value"] = "true"
    proposal = next(
        item for item in payload["variables"] if item["variable_id"] == rule["variable_id"]
    )
    start = text.casefold().index(rule["required_evidence_quotes"][0].casefold())
    quote = text[start : start + len(rule["required_evidence_quotes"][0])]
    proposal.update(
        proposed_value=rule["proposed_value"],
        applied_rule_ids=[rule["rule_id"]] if rule_id else [],
        evidence=[
            {
                "document_id": document_id,
                "quote": quote,
                "section": section,
                "start": start + offset_delta,
                "end": start + len(quote) + offset_delta,
            }
        ],
        evidence_type="literal",
    )
    write_json(root / "demo-entrada.json", inputs)
    write_json(root / "demo-verificador.json", payload)
    assert execute_verification(lab, version=version, execution="test-b") == 0
    execution = lab / "ejecuciones/fase2/test-b"
    result = json.loads((execution / "extraction_b.json").read_bytes())
    decision = next(
        item for item in result["decisions"] if item["variable_id"] == rule["variable_id"]
    )
    assert decision["action"] == expected
    assert decision["resulting_value"]["value"] == (
        "false" if expected == "REPLACE_WITH_VERIFIED" else "true"
    )
    assert json.loads((execution / "extraction_a.json").read_bytes()) == original


def test_opt_in_lab_detects_a_changed_replacement_policy(lab):
    version = "e5-b-v1"
    prepare_verification(lab, version, regla_b_ficha=True)
    root = lab / "configuraciones/verificacion" / version
    path = root / "politica.json"
    policy = json.loads(path.read_bytes())
    policy["replacement_rules"] = []
    write_json(path, policy)
    with pytest.raises(LabError, match="política de reemplazo cambió"):
        execute_verification(lab, version=version, dry_run=True)


def test_register_a_preserves_raw_bytes_auxiliary_and_null_semantics(lab, tmp_path):
    prepare_verification(lab)
    raw = {
        "estado_paciente": "estable",
        "exacerbacion_actual": False,
        "exacerbacion_previa": "indeterminado",
        "fecha_indice_evento": None,
        "precision_temporal": "indeterminada",
        "metodo_fecha": "no_determinable",
        "nivel_confianza": 0.8,
        "offset_estimado_dias": 7,
        "justificacion_clinica": "Texto inventado.",
        "semantic_states": {
            "fecha_indice_evento": "indeterminate",
            "exacerbacion_actual": "documented_absence",
        },
    }
    source = tmp_path / "a.json"
    source.write_text(json.dumps(raw, indent=4) + "\n")
    before = source.read_bytes()
    entry = register_original(lab, document_id="synthetic-document", source=source)
    inputs = VerificationInput.model_validate_json(entry.read_bytes())
    assert inputs.extraction_a.auxiliary["nivel_confianza"] == 0.8
    assert inputs.extraction_a.auxiliary["offset_estimado_dias"] == 7
    assert inputs.extraction_a.results[1].value.value == "false"
    assert inputs.extraction_a.semantic_states["fecha_indice_evento"] == "indeterminate"
    assert (entry.parent / "a-original.json").read_bytes() == before == source.read_bytes()
    assert inputs.extraction_a.source_sha256 == hashlib.sha256(before).hexdigest()
    from extracteval.core.hashing import content_hash
    from extracteval.core.results import ExtractionResult

    expected_schema_hash = content_hash(ExtractionResult.model_json_schema())
    assert all(
        result.trace.output_schema.sha256 == expected_schema_hash
        for result in inputs.extraction_a.results
    )
    import_config = json.loads((entry.parent / "configuracion_importacion.json").read_bytes())
    assert all(
        result.trace.config.sha256 == content_hash(import_config)
        for result in inputs.extraction_a.results
    )
    assert register_original(lab, document_id="synthetic-document", source=source) == entry


def test_lab_dryrun_no_results_and_no_real_demo(lab):
    prepare_verification(lab)
    assert execute_verification(lab, dry_run=True) == 0
    assert not (lab / "ejecuciones/fase2").exists()
    with pytest.raises(LabError):
        execute_verification(lab, mode="real")
    with pytest.raises(LabError):
        execute_verification(lab, execution="../escape")


def test_changed_spec_requires_new_version(lab):
    prepare_verification(lab)
    source = lab / "01_especificacion/especificacion.yaml"
    source.write_text(source.read_text() + "\n# changed\n")
    with pytest.raises(LabError):
        execute_verification(lab)
    with pytest.raises(LabError):
        prepare_verification(lab)
    prepare_specification(lab)
    with pytest.raises(LabError):
        prepare_verification(lab)
    prepare_verification(lab, "v2")
    assert execute_verification(lab, version="v2", execution="demo-v2") == 0


def test_lab_rejects_dictionary_detached_from_prepared_source(lab):
    from verificacion_laboratorio import ensure_current_source

    from extracteval.core.hashing import content_hash

    prepare_verification(lab)
    root = lab / "configuraciones/verificacion/v1"
    dictionary = json.loads((root / "diccionario.json").read_bytes())
    dictionary["artifact"]["version"] = "foreign-draft"
    dictionary["artifact"]["sha256"] = content_hash(
        {k: v for k, v in dictionary.items() if k != "artifact"}
    )
    (root / "foreign.json").write_text(json.dumps(dictionary))
    config = json.loads((root / "config.json").read_bytes())
    config["dictionary_path"] = "foreign.json"
    (root / "config.json").write_text(json.dumps(config))
    with pytest.raises(LabError, match="diccionario"):
        ensure_current_source(lab, "v1")


def test_lab_rejects_prompt_changed_under_existing_version(lab):
    from verificacion_laboratorio import ensure_current_source

    prepare_verification(lab)
    prompt = lab / "configuraciones/verificacion/v1/verificador.v1.txt"
    prompt.write_text(prompt.read_text() + "\n")
    with pytest.raises(LabError, match="prompt"):
        ensure_current_source(lab, "v1")


def test_technical_inventory_uses_actual_versions_and_file_hashes(lab):
    from verificacion_laboratorio import verification_technical_inventory

    prepare_verification(lab)
    before = (lab / "01_especificacion/especificacion.yaml").read_bytes()
    inventory = verification_technical_inventory(lab)
    root = lab / "configuraciones/verificacion/v1"
    assert inventory["modelo_configurado"] == "gpt-4.1-mini"
    assert (
        inventory["instrucciones"]["sha256"]
        == hashlib.sha256((root / "verificador.v1.txt").read_bytes()).hexdigest()
    )
    assert (
        inventory["politica"]["sha256"]
        == hashlib.sha256((root / "politica.json").read_bytes()).hexdigest()
    )
    assert inventory["api_consultada_por_inventario"] is False
    assert inventory["modelo_efectivo_api"] is None
    assert (lab / "01_especificacion/especificacion.yaml").read_bytes() == before
