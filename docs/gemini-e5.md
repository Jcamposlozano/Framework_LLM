# Repetición del estudio EPOC con Gemini

El laboratorio usa la API Gemini de Google para A (extracción inicial) y V
(verificación independiente). La reconciliación B se calcula localmente con la
misma política de la corrida OpenAI. Se reutilizan el sorteo de 361 notas, el
diccionario, la referencia experta E4 y el plan E5 de 1.809 pares. Los artefactos
de Gemini quedan en `experimentos/gemini-e5-v1/` dentro del laboratorio original.

## Preparar sin conexión

Desde la raíz del repositorio, asigna a `MODELO_GEMINI` el ID exacto de un modelo
de texto con salida JSON estructurada disponible en tu proyecto de Google. Para
esta comparación, elige una variante Flash estable y usa el mismo ID para A y V.
Escribe el ID sin el prefijo `models/`.

```bash
lab="laboratorios/mi_estudio_001"
PYTHONPATH=src .venv/bin/python scripts/laboratorio_gemini_e5.py preparar \
  --laboratorio "$lab" --modelo "$MODELO_GEMINI"
```

La preparación crea `protocolo.json` y `autorizacion.pendiente.json` en la carpeta
de Gemini. Verifica el corpus caracterizado, el sorteo, E4, E5, el adaptador y las
configuraciones de A y V. El protocolo fija el modelo para toda la corrida.

Gemini recibe los mismos prompts clínicos y límites de salida. El adaptador
solicita JSON mediante `responseJsonSchema` y el contrato completo se valida
localmente. El informe registra la versión efectiva devuelta por Gemini. La
comparación incluye las diferencias del mecanismo de salida estructurada de
cada proveedor.

## Ejecutar después de autorizar el proveedor

Completa una copia de `autorizacion.pendiente.json` con la referencia
institucional que cubra A y V sobre esa muestra mediante la API Gemini de
Google. Conserva los hashes y el alcance del archivo. Las comprobaciones de
desidentificación, acceso, retención y transferencia quedan en falso en la
plantilla. Carga la clave mediante el mecanismo local como `GEMINI_API_KEY`
y asigna a `AUTORIZACION_GEMINI` la ruta de la copia completada.

```bash
PYTHONPATH=src .venv/bin/python scripts/laboratorio_gemini_e5.py ejecutar \
  --laboratorio "$lab" --autorizacion "$AUTORIZACION_GEMINI" --limite 1
```

Revisa el resultado de A → V → B para esa primera nota. Ejecuta el mismo comando
sin `--limite 1` para continuar hasta las 361 notas. El ejecutor conserva los
intentos persistidos y contabiliza los fallos terminales de respuesta o tiempo
de espera. Un error de acceso o un intento interrumpido detiene el lote para
revisión.

## Evaluar localmente

```bash
PYTHONPATH=src .venv/bin/python scripts/laboratorio_gemini_e5.py evaluar \
  --laboratorio "$lab"
```

`experimentos/gemini-e5-v1/resultados_e5_e6_e7.json` contiene los aciertos de A y
B, con y sin el requisito de flujo completo, los fallos por etapa y la fecha
índice por separado. Incluye la matriz de exacerbación previa de E6 y el
análisis exploratorio de cobertura y riesgo de E7. La referencia experta y los
informes de OpenAI y DeepSeek se usan como base para el contraste.
