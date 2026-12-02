"""Preparar, ejecutar y puntuar otro proveedor en la muestra registrada de E5."""

import argparse
import os
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from typing import Literal

from ejecutar_muestra_e5 import VERSION, documents_for_e5, file_digest
from evaluar_muestra_e5 import evaluate_pairs, note_outputs, plain, reference_rows
from laboratorio_yaml_json import LabError, read_json
from verificacion_laboratorio import ensure_current_source, immutable_json

from extracteval.adapters.storage.json_store import JSONRunStore
from extracteval.application.configuration import GovernanceAuthorization, load_configuration
from extracteval.application.extraction import (
    ExtractionExecution,
    ExtractorSettings,
    extract_document,
    load_extractor,
    postprocessing_ref,
)
from extracteval.application.pipeline import run_verification
from extracteval.application.verification import IndependentVerifier, strict_schema
from extracteval.core.base import Digest
from extracteval.core.exceptions import ProviderFailure
from extracteval.core.hashing import content_hash
from extracteval.core.models import (
    ModelIdentity,
    ModelParameters,
    ModelRequest,
    ResponseFormat,
)
from extracteval.core.ports import ModelPort
from extracteval.core.verification import (
    IndependentVerification,
    VerificationInput,
    VerificationPayload,
)

STAGES = ("completa", "fallo_a", "fallo_v")
TERMINAL = {"invalid_response", "timeout"}


class ProviderAuthorization(GovernanceAuthorization):
    proveedor: Literal["deepseek", "gemini", "claude"]
    alcance: Literal["extract_a_verify_v"]
    sorteo_sha256: Digest


@dataclass(frozen=True)
class Experiment:
    name: str
    engine: Literal["deepseek", "gemini", "claude"]
    label: str
    adapter_id: str
    adapter_path: Path
    output_format: str
    key_env: str
    make_model: Callable[[str, str], ModelPort]
    validate_model_id: Callable[[str], None] | None = None


def setup_configuration(lab, model, experiment):
    a_path = lab / "configuraciones/extraccion" / VERSION / "config.json"
    v_root = ensure_current_source(lab, VERSION)
    v_path = v_root / "config.json"
    settings, dictionary, prompt = load_extractor(a_path, {})
    config, v_dictionary, policy, verifier = load_configuration(v_path, {}, "real")
    reference = read_json(lab / "04_referencia/referencia_consolidada_e4.json")
    if (
        dictionary != v_dictionary
        or not dictionary.clinically_approved
        or read_json(v_root / "fuente.json")["source_dictionary"] != reference["diccionario"]
        or policy.version != "epoc-negacion-explicita.v1"
    ):
        raise LabError("El diccionario y la política deben coincidir con la corrida E5 de origen.")
    a = settings.model_copy(update={"model": model, "version": experiment.name + "-a"})
    v = verifier.model_copy(update={"model_id": model, "version": experiment.name + "-v"})
    return (a, dictionary, prompt), (config, v_dictionary, policy, v)


def protocol(lab, model, documents, a_config, v_config, experiment):
    return {
        "experimento": experiment.name,
        "proveedor": experiment.engine,
        "modelo_A": model,
        "modelo_V": model,
        "version_base": VERSION,
        "adaptador": experiment.adapter_id,
        "formato": experiment.output_format,
        "adaptador_sha256": file_digest(experiment.adapter_path),
        "postprocesamiento": postprocessing_ref().model_dump(mode="json"),
        "documentos": [content_hash(document) for document in documents],
        "sorteo_sha256": file_digest(lab / "02_diseno/muestra_expertos_361/registro_sorteo.json"),
        "referencia_e4_sha256": file_digest(lab / "04_referencia/referencia_consolidada_e4.json"),
        "plan_e5_sha256": file_digest(lab / "05_validez/plan_puntuacion_e5.json"),
        "config_a_sha256": content_hash(a_config[0]),
        "config_v_sha256": content_hash(v_config[3]),
        "politica_sha256": content_hash(v_config[2]),
    }


def run_one(document, output, approval, a_config, v_config, model, experiment):
    settings, dictionary, prompt = a_config
    _, v_dictionary, policy, verifier = v_config
    scoped = approval.model_copy(update={"document_hash": content_hash(document)})
    scoped.validate_authorization(content_hash(document))

    a_store = JSONRunStore(output / "a")
    a_store.put("governance", scoped)
    extraction = extract_document(
        document,
        dictionary,
        settings,
        prompt,
        model,
        a_store,
        mode="real",
        adapter_id=experiment.adapter_id,
    )
    if extraction.audit.error:
        error = extraction.audit.error.code
        if error not in TERMINAL:
            raise LabError(f"A se detuvo ({error}). Revisa el acceso o el intento guardado.")
        return "fallo_a"

    v_store = JSONRunStore(output / "vb")
    v_store.put("governance", scoped)
    manifest = run_verification(
        VerificationInput(document=document, extraction_a=extraction.extraction_a),
        v_dictionary,
        policy,
        verifier,
        v_store,
        IndependentVerifier(model),
        mode="real",
    )
    if manifest.status == "technical_failure":
        verification = v_store.get("verification", IndependentVerification)
        error = verification.audit.error
        if error is None or error.code not in TERMINAL:
            code = error.code if error else "sin_codigo"
            raise LabError(f"V se detuvo ({code}). Revisa el acceso o el intento guardado.")
        return "fallo_v"
    return "completa"


def selective_analysis(rows, outcomes, evidence):
    variable = "exacerbacion_previa"
    matrix = defaultdict(Counter)
    signal_counts = defaultdict(Counter)
    transfers = Counter()
    for row in rows:
        if row["variable_id"] != variable:
            continue
        doc, ref = row["document_id"], row["valor"]
        a, _, stage = outcomes[doc]
        value = a[variable]
        cited, located, v = evidence[doc]
        category = "fallo_tecnico" if stage == "fallo_a" else value or "sin_valor"
        matrix[ref][category] += 1
        if ref == "false" and value == "indeterminado":
            transfers[row["origen"]] += 1
        policies = {
            "cualquier_categoria_A": value is not None,
            "A_true_o_false": value in ("true", "false"),
            "A_aporto_cita": value is not None and cited,
            "A_posiciones_comprobadas": value is not None and located,
            "A_y_V_coinciden": value is not None and v is not None and v == value,
        }
        for name, accepted in policies.items():
            counts = signal_counts[name]
            counts["total"] += 1
            counts["aceptadas"] += accepted
            counts["errores_aceptados"] += accepted and value != ref

    e7 = {}
    for name, counts in signal_counts.items():
        accepted = counts["aceptadas"]
        total = counts["total"]
        e7[name] = {
            **counts,
            "cobertura": accepted / total,
            "riesgo_observado": counts["errores_aceptados"] / accepted if accepted else None,
            "a_revision": total - accepted,
        }
    return {"matriz_exacerbacion_previa": matrix, "false_a_indeterminado_por_origen": transfers}, e7


def evidence_signals(document, root, stage):
    extraction = JSONRunStore(root / "a").get("execution", ExtractionExecution)
    result = next(
        item
        for item in extraction.extraction_a.results
        if item.trace.variable_id == "exacerbacion_previa"
    )
    quotes = [item for item in result.evidence.items if item.quote]
    positioned = [item for item in quotes if item.start is not None and item.end is not None]
    positioned_ok = bool(
        positioned
        and document.text is not None
        and all(document.text[item.start : item.end] == item.quote for item in positioned)
    )
    v = None
    if stage == "completa":
        verification = JSONRunStore(root / "vb").get("verification", IndependentVerification)
        proposal = next(
            (x for x in verification.payload.variables if x.variable_id == "exacerbacion_previa"),
            None,
        )
        if proposal:
            v = plain(proposal.proposed_value)
    return bool(quotes), positioned_ok, v


def score(lab, root, documents, a_config, v_config, run_protocol, experiment):
    reference = read_json(lab / "04_referencia/referencia_consolidada_e4.json")
    plan = read_json(lab / "05_validez/plan_puntuacion_e5.json")
    rows = reference_rows(reference, plan, documents, a_config[1])
    outcomes, evidence = {}, {}
    stages, actions, a_models, v_models = Counter(), Counter(), Counter(), Counter()
    errors = defaultdict(Counter)
    for index, document in enumerate(documents, 1):
        note = root / f"nota-{index:03d}"
        a, b, stage, code, decisions = note_outputs(
            document, note, a_config, v_config, adapter_id=experiment.adapter_id
        )
        outcomes[document.document_id] = (a, b, stage)
        evidence[document.document_id] = evidence_signals(document, note, stage)
        stages[stage] += 1
        actions.update(decisions)
        if code:
            errors[stage][code] += 1
        extraction = JSONRunStore(note / "a").get("execution", ExtractionExecution)
        responses = [(extraction.audit.response, a_models)]
        if stage != "fallo_a":
            verification = JSONRunStore(note / "vb").get("verification", IndependentVerification)
            responses.append((verification.audit.response, v_models))
        for response, models in responses:
            if response:
                if response.model.engine != experiment.engine:
                    raise LabError("Se encontró una respuesta de otro proveedor en el lote.")
                models[response.model.model_id] += 1
    emitted = evaluate_pairs(rows, outcomes)
    strict = evaluate_pairs(rows, outcomes, require_complete_b=True)
    if emitted["global"]["pares"] != plan["denominador_comun_pgec"]:
        raise LabError("El denominador calculado difiere del plan E5.")
    e6, e7 = selective_analysis(rows, outcomes, evidence)
    report = {
        "experimento": experiment.name,
        "protocolo_sha256": content_hash(run_protocol),
        "tipo": "descriptivo_sin_ponderar",
        "E5": {
            "flujo": {stage: stages[stage] for stage in STAGES},
            "codigos_tecnicos": errors,
            "decisiones_B": actions,
            "modelos_efectivos_A": a_models,
            "modelos_efectivos_V": v_models,
            "salida_observable": emitted,
            "requisito_flujo_b_completo": strict,
        },
        "E6": e6,
        "E7_exploratorio_exacerbacion_previa": e7,
    }
    output = root / "resultados_e5_e6_e7.json"
    immutable_json(output, report)
    print("Notas:", len(documents), "| Flujo:", report["E5"]["flujo"])
    for label, result in (("Salida observable", emitted), ("Flujo B completo", strict)):
        global_ = result["global"]
        print(
            f"{label}: A {global_['proporcion_A']:.2%} | B {global_['proporcion_B']:.2%} | "
            f"B−A {global_['diferencia_B_menos_A'] * 100:+.2f} pp"
        )
    print(f"Informe local: {output}")


def probe_model(model: ModelPort, settings: ExtractorSettings) -> None:
    request = ModelRequest(
        execution_id="synthetic-provider-probe",
        request_id="synthetic-provider-probe-request",
        instructions="Devuelve únicamente un objeto JSON conforme al esquema.",
        content="Prueba sintética sin datos clínicos. Devuelve una lista de variables vacía.",
        parameters=ModelParameters(
            max_output_tokens=settings.max_output_tokens,
            response_format=ResponseFormat.STRUCTURED,
        ),
        response_schema=strict_schema(VerificationPayload.model_json_schema()),
        timeout_seconds=settings.request_timeout,
    )
    try:
        response = model.generate(request)
        payload = VerificationPayload.model_validate_json(response.structured_json or "")
    except ProviderFailure as error:
        details = ", ".join(error.errors)
        status = f"{error.code} ({details})" if details else error.code
        raise LabError(f"Falló la prueba sintética: {status}.") from None
    except ValueError:
        raise LabError("La respuesta sintética no pasó la validación JSON local.") from None
    if payload.variables:
        raise LabError("La respuesta sintética debía contener una lista de variables vacía.")
    print(f"Generación sintética y esquema validados | Modelo efectivo: {response.model.model_id}")


def main(experiment: Experiment) -> None:
    parser = argparse.ArgumentParser(
        description=f"Preparar, ejecutar y puntuar {experiment.label} en la muestra E5."
    )
    parser.add_argument("fase", choices=("preparar", "probar", "ejecutar", "evaluar"))
    parser.add_argument("--laboratorio", type=Path, required=True)
    parser.add_argument(
        "--modelo", help=f"ID exacto de {experiment.label}, requerido en la primera preparación."
    )
    parser.add_argument("--autorizacion", type=Path)
    parser.add_argument("--limite", type=int, default=361)
    args = parser.parse_args()
    lab = args.laboratorio.resolve()
    root = lab / "experimentos" / experiment.name
    path = root / "protocolo.json"
    position = None
    try:
        saved = read_json(path) if path.is_file() else None
        if args.fase != "preparar" and saved is None:
            raise LabError("Prepara el experimento antes de ejecutar o evaluar.")
        model_id = args.modelo or (saved["modelo_A"] if saved else None)
        if not model_id:
            raise LabError(f"Indica el ID verificado del modelo {experiment.label} con --modelo.")
        # Validate the ID even during preparation, without a client or a network request.
        ModelIdentity(engine=experiment.engine, model_id=model_id)
        if experiment.validate_model_id is not None:
            try:
                experiment.validate_model_id(model_id)
            except ValueError:
                raise LabError(f"Indica un ID válido para {experiment.label}.") from None
        documents = documents_for_e5(lab)
        a_cfg, v_cfg = setup_configuration(lab, model_id, experiment)
        expected = protocol(lab, model_id, documents, a_cfg, v_cfg, experiment)
        if saved is not None and saved != expected:
            raise LabError(
                "La muestra, la implementación o la configuración difieren del protocolo."
            )
        if args.fase == "preparar":
            immutable_json(path, expected)
            immutable_json(
                root / "autorizacion.pendiente.json",
                {
                    "proveedor": experiment.engine,
                    "alcance": "extract_a_verify_v",
                    "sorteo_sha256": expected["sorteo_sha256"],
                    "document_hash": content_hash(documents[0]),
                    "authorization_reference": "pendiente",
                    "institutional_authorization": False,
                    "personal_data_processing_authorized": False,
                    "appropriately_deidentified": False,
                    "retention_and_access_reviewed": False,
                    "provider_transfer_authorized": False,
                },
            )
            print(f"Experimento {experiment.label} preparado: {len(documents)} notas | {model_id}")
            print(f"Protocolo: {path} | Llamadas externas: 0")
            return
        if args.fase == "evaluar":
            score(lab, root, documents, a_cfg, v_cfg, expected, experiment)
            return
        if args.fase == "probar":
            key = os.environ.get(experiment.key_env, "")
            if not key:
                raise LabError(f"Falta {experiment.key_env} en el entorno local.")
            probe_model(experiment.make_model(model_id, key), a_cfg[0])
            return
        if not args.autorizacion:
            raise LabError(
                f"Indica el registro de autorización específico para {experiment.label}."
            )
        if not 1 <= args.limite <= len(documents):
            raise LabError("El límite debe estar entre 1 y 361.")
        approval = ProviderAuthorization.model_validate_json(args.autorizacion.read_bytes())
        if (
            approval.proveedor != experiment.engine
            or approval.sorteo_sha256 != expected["sorteo_sha256"]
            or approval.authorization_reference == "pendiente"
        ):
            raise LabError(
                "Verifica proveedor, sorteo y referencia institucional de la autorización."
            )
        approval.validate_authorization(content_hash(documents[0]))
        key = os.environ.get(experiment.key_env, "")
        if not key:
            raise LabError(f"Falta {experiment.key_env} en el entorno local.")
        model = experiment.make_model(model_id, key)
        with (root / ".ejecucion.lock").open("a", encoding="utf-8") as lock:
            try:
                flock(lock, LOCK_EX | LOCK_NB)
            except BlockingIOError:
                raise LabError(f"Ya hay una ejecución activa de {experiment.label}.") from None
            immutable_json(root / "autorizacion.sha256.json", {"sha256": content_hash(approval)})
            totals = Counter()
            for position, doc in enumerate(documents[: args.limite], 1):
                stage = run_one(
                    doc, root / f"nota-{position:03d}", approval, a_cfg, v_cfg, model, experiment
                )
                totals[stage] += 1
                print(
                    f"{experiment.label} {position}/{args.limite} | "
                    f"Completas: {totals['completa']} | "
                    f"A: {totals['fallo_a']} | V: {totals['fallo_v']}",
                    flush=True,
                )
    except LabError as error:
        label = f"Nota {position}. " if position else ""
        parser.exit(2, f"{label}{error}\n")
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        label = f"Nota {position}. " if position else ""
        parser.exit(
            2, f"{label}No se pudo verificar el experimento. Revisa los archivos locales.\n"
        )
