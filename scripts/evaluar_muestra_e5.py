"""Puntuar localmente A y B sobre E4 a partir del lote E5 terminado."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from ejecutar_muestra_e5 import VERSION, documents_for_e5, file_digest
from laboratorio_yaml_json import LabError, read_json, write_json
from verificacion_laboratorio import ensure_current_source

from extracteval.adapters.storage.json_store import JSONRunStore
from extracteval.application.comparison import compare_extractions
from extracteval.application.configuration import load_configuration
from extracteval.application.extraction import extract_document, load_extractor
from extracteval.application.pipeline import RunConfiguration
from extracteval.application.reconciliation import reconcile
from extracteval.core.hashing import content_hash
from extracteval.core.verification import (
    ExtractionSnapshot,
    IndependentVerification,
    ReconciledExtraction,
    VerificationRunManifest,
)


def plain(value):
    if value is None:
        return None
    result = value.value
    return result.isoformat() if isinstance(result, date) else result


def note_outputs(document, root, a_config, v_config, *, adapter_id=None):
    a_dir = root / "a"
    if not (a_dir / "manifest.json").is_file():
        raise LabError("Falta el manifiesto terminal de A.")
    a_store = JSONRunStore(a_dir)
    settings, dictionary, prompt = a_config
    extraction = extract_document(
        document, dictionary, settings, prompt, None, a_store, mode="real", adapter_id=adapter_id
    )
    a = a_store.get("extraction_a", ExtractionSnapshot)
    if extraction.extraction_a != a or a.document_id != document.document_id:
        raise LabError("La A guardada no corresponde al documento.")
    variables = {item.variable_id for item in dictionary.variables}
    a_values = {item.trace.variable_id: plain(item.value) for item in a.results}
    if a_values.keys() != variables:
        raise LabError("Faltan variables de A.")

    b_dir = root / "vb"
    if extraction.audit.error:
        if any(value is not None for value in a_values.values()) or b_dir.exists():
            raise LabError("El fallo de A tiene salidas incompatibles con el lote.")
        return a_values, dict.fromkeys(variables), "fallo_a", extraction.audit.error.code, Counter()

    if not (b_dir / "manifest-all.json").is_file():
        raise LabError("Falta el manifiesto terminal de V/B.")
    store = JSONRunStore(b_dir)
    manifest = store.get("manifest-all", VerificationRunManifest)
    v = store.get("verification", IndependentVerification)
    b = store.get("extraction_b", ReconciledExtraction)
    _, v_dictionary, policy, verifier = v_config
    expected_config = RunConfiguration(
        dictionary=v_dictionary, policy=policy, verifier=verifier, mode="real"
    )
    expected_status = "technical_failure" if v.audit.error else "completed"
    if (
        dictionary != v_dictionary
        or store.get("configuration", RunConfiguration) != expected_config
        or store.get("extraction_a", ExtractionSnapshot) != a
        or manifest.mode != "real"
        or manifest.status != expected_status
        or manifest.document_id != document.document_id
        or manifest.base_extraction_id != a.base_extraction_id
        or manifest.base_extraction_hash != content_hash(a)
        or manifest.verification_id != v.verification_id
        or manifest.reconciliation_id != b.reconciliation_id
        or content_hash(manifest.artifact_hashes) != manifest.output_hash
        or manifest.artifact_hashes != store.artifact_hashes()
    ):
        raise LabError("Los artefactos o la configuración de V/B difieren del manifiesto.")
    comparison = compare_extractions(a, v, v_dictionary, document)
    if b != reconcile(document, a, v, comparison, policy, dictionary):
        raise LabError("B no coincide con la reconciliación de la A y V guardadas.")
    b_values = {item.variable_id: plain(item.resulting_value) for item in b.decisions}
    if b_values.keys() != variables:
        raise LabError("Faltan variables de B.")
    actions = Counter(item.action.value for item in b.decisions)
    if v.audit.error:
        return a_values, b_values, "fallo_v", v.audit.error.code, actions
    return a_values, b_values, "completa", None, actions


def evaluate_pairs(rows, outcomes, *, require_complete_b=False):
    totals = defaultdict(Counter)
    dates_without_reference = Counter()
    for row in rows:
        doc, variable = row["document_id"], row["variable_id"]
        a_values, b_values, stage = outcomes[doc]
        a, b = a_values[variable], b_values[variable]
        if require_complete_b and stage != "completa":
            b = None
        if row["estado"] == "sin_fecha_determinable":
            dates_without_reference["pares"] += 1
            if a is not None:
                dates_without_reference["A_emitio_fecha"] += 1
            if b is not None:
                dates_without_reference["B_emitio_fecha"] += 1
            continue
        expected = row["valor"]
        a_correct, b_correct = a == expected, b == expected
        for counter in (totals["global"], totals[variable]):
            counter["pares"] += 1
            counter["aciertos_A"] += a_correct
            counter["aciertos_B"] += b_correct
            counter["sin_valor_A"] += a is None
            counter["sin_valor_B"] += b is None
            counter["corregidos_por_B"] += not a_correct and b_correct
            counter["perdidos_en_B"] += a_correct and not b_correct
            counter["ambos_aciertan"] += a_correct and b_correct
            counter["ambos_sin_acierto"] += not a_correct and not b_correct

    results = {}
    for variable, metric in totals.items():
        n = metric["pares"]
        results[variable] = {
            **metric,
            "proporcion_A": metric["aciertos_A"] / n,
            "proporcion_B": metric["aciertos_B"] / n,
            "diferencia_B_menos_A": (metric["aciertos_B"] - metric["aciertos_A"]) / n,
        }
    return {
        "global": results.pop("global"),
        "por_variable": results,
        "fechas_sin_referencia_determinable": {
            key: dates_without_reference[key]
            for key in ("pares", "A_emitio_fecha", "B_emitio_fecha")
        },
    }


def reference_rows(reference, plan, documents, dictionary):
    rows = reference["registros"]
    expected_ids = {document.document_id for document in documents}
    variables = {variable.variable_id for variable in dictionary.variables}
    expected_pairs = {(doc, key) for doc in expected_ids for key in variables}
    by_key = {(row["document_id"], row["variable_id"]): row for row in rows}
    mask = {(row["document_id"], row["variable_id"]): row for row in plan["pares"]}
    if (
        by_key.keys() != expected_pairs
        or mask.keys() != expected_pairs
        or len(rows) != len(expected_pairs)
        or len(plan["pares"]) != len(expected_pairs)
    ):
        raise LabError("E4 o E5 no cubre el marco aprobado sin duplicados.")
    for key, row in by_key.items():
        is_date = dictionary.variable(key[1]).data_type == "date"
        state = row["estado"]
        value = row["valor"]
        if is_date and state == "sin_fecha_determinable" and value is None:
            rule = "fecha_sin_referencia_determinable"
        elif state == "valor_registrado" and isinstance(value, str):
            if is_date:
                if date.fromisoformat(value).isoformat() != value:
                    raise LabError("E4 contiene una fecha con formato inválido.")
                rule = "fecha_exacta"
            else:
                if value not in dictionary.variable(key[1]).categories:
                    raise LabError("E4 contiene un valor categórico fuera del diccionario.")
                rule = "categoria_exacta"
        else:
            raise LabError("E4 contiene estados incompatibles con la regla aprobada.")
        if mask[key]["criterio"] != rule or mask[key]["en_pgec"] is not (
            rule != "fecha_sin_referencia_determinable"
        ):
            raise LabError("Un par de E4 difiere de la regla aprobada en E5.")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--laboratorio", type=Path, required=True)
    args = parser.parse_args()
    lab = args.laboratorio.resolve()
    run = lab / "ejecuciones" / VERSION
    plan_path = lab / "05_validez/plan_puntuacion_e5.json"
    number = None
    try:
        documents = documents_for_e5(lab)
        v_root = ensure_current_source(lab, VERSION)
        a_path = lab / "configuraciones/extraccion" / VERSION / "config.json"
        v_path = v_root / "config.json"
        lote = read_json(run / "lote.json")
        expected_lote = {
            "version": VERSION,
            "documentos": [content_hash(document) for document in documents],
            "config_a_sha256": file_digest(a_path),
            "config_v_sha256": file_digest(v_path),
            "huellas_config": file_digest(v_root / "fuente.json"),
            "plan_e5_sha256": file_digest(plan_path),
        }
        if any(lote.get(key) != value for key, value in expected_lote.items()):
            raise LabError("La configuración, el sorteo o el plan E5 difieren del lote.")
        a_config = load_extractor(a_path, {})
        v_config = load_configuration(v_path, {}, "real")

        plan = read_json(plan_path)
        reference = read_json(lab / "04_referencia/referencia_consolidada_e4.json")
        if read_json(v_root / "fuente.json")["source_dictionary"] != reference["diccionario"]:
            raise LabError("El diccionario de E4 difiere del origen de la configuración.")
        rows = reference_rows(reference, plan, documents, a_config[1])

        outcomes, stages, errors, actions = {}, Counter(), defaultdict(Counter), Counter()
        for number, document in enumerate(documents, 1):
            output = run / f"nota-{number:03d}"
            a, b, stage, code, decisions = note_outputs(document, output, a_config, v_config)
            outcomes[document.document_id] = (a, b, stage)
            stages[stage] += 1
            actions.update(decisions)
            if code:
                errors[stage][code] += 1
        number = None

        emitted = evaluate_pairs(rows, outcomes)
        strict = evaluate_pairs(rows, outcomes, require_complete_b=True)
        if emitted["global"]["pares"] != plan["denominador_comun_pgec"]:
            raise LabError("El denominador calculado difiere del plan E5.")
        result = {
            "estado": "descriptivo_muestra_sin_ponderar",
            "notas": len(documents),
            "flujo": {key: stages[key] for key in ("completa", "fallo_a", "fallo_v")},
            "codigos_tecnicos": errors,
            "decisiones_B": actions,
            "plan_e5_sha256": file_digest(plan_path),
            "lote_sha256": file_digest(run / "lote.json"),
            "salida_observable": emitted,
            "requisito_flujo_b_completo": strict,
        }
        report = lab / "05_validez/resultados_descriptivos_e5.json"
        if report.exists():
            if read_json(report) != result:
                raise LabError("Ya existe un informe distinto. Conserva la versión anterior.")
        else:
            write_json(report, result, private=True, exclusive=True)
        print(
            f"Notas: {len(documents)} | Completas: {stages['completa']} | "
            f"Fallos A: {stages['fallo_a']} | Fallos V: {stages['fallo_v']}"
        )
        for label, scenario in (("Salida observable", emitted), ("Flujo B completo", strict)):
            metric = scenario["global"]
            print(
                f"{label}: {metric['pares']} pares | "
                f"A {metric['aciertos_A']} ({metric['proporcion_A']:.2%}) | "
                f"B {metric['aciertos_B']} ({metric['proporcion_B']:.2%}) | "
                f"B−A {metric['diferencia_B_menos_A'] * 100:+.2f} puntos porcentuales"
            )
        print(f"Informe local: {report}")
    except LabError as error:
        location = f"Nota {number}. " if number is not None else ""
        parser.exit(2, f"{location}{error}\n")
    except (OSError, ValueError, KeyError, TypeError):
        location = f"Nota {number}. " if number is not None else ""
        parser.exit(2, f"{location}No se pudo verificar el lote E5. Revisa los artefactos.\n")


if __name__ == "__main__":
    main()
