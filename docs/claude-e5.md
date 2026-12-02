# Repetición del estudio EPOC con Claude

El laboratorio usa la API Messages de Anthropic para la extracción A y la
verificación independiente V. B se calcula localmente con la misma política que
las corridas anteriores. Se reutilizan el sorteo de 361 notas, el diccionario,
la referencia experta E4 y el plan E5 de 1.809 pares. Los artefactos se guardan
en `laboratorios/mi_estudio_001/experimentos/claude-e5-v1/`.

## Preparar localmente

Selecciona el ID exacto de un Claude habilitado en el proyecto de Anthropic
que admita salidas estructuradas. Como punto de partida para este lote, puedes
usar Claude Haiku si está habilitado. Por ejemplo, `claude-haiku-4-5-20251001`
si figura disponible en tu cuenta. El protocolo fija el mismo ID para A y V.

```bash
lab="laboratorios/mi_estudio_001"
PYTHONPATH=src .venv/bin/python scripts/laboratorio_claude_e5.py preparar \
  --laboratorio "$lab" --modelo "$MODELO_CLAUDE"
```

El comando crea `protocolo.json` y `autorizacion.pendiente.json` con cero llamadas
externas. Comprueba los hashes del corpus caracterizado, sorteo, referencia E4,
plan E5, adaptador y configuraciones.

## Validar la API con una solicitud sintética

Carga localmente la clave del proyecto como `ANTHROPIC_API_KEY`. Si usas un
archivo `.env`, agrega una entrada `ANTHROPIC_API_KEY='tu_clave_real'` y carga
el archivo mediante el procedimiento habitual.

```bash
PYTHONPATH=src .venv/bin/python scripts/laboratorio_claude_e5.py probar \
  --laboratorio "$lab"
```

El comando realiza una llamada con texto inventado y el esquema de producción.
Permite verificar acceso, disponibilidad de generación y validación del JSON
antes de enviar una nota clínica. Imprime el modelo efectivo o el código seguro
del fallo y no crea un intento de extracción clínica.

## Ejecutar tras autorizar el proveedor

Guarda una copia de `autorizacion.pendiente.json` con la referencia institucional
que cubre A y V sobre esta muestra mediante la API de Anthropic. Completa las
comprobaciones de desidentificación, acceso, retención y transferencia según
esa autorización. Conserva los hashes y el alcance. Asigna a
`AUTORIZACION_CLAUDE` la ruta del archivo aprobado.

```bash
PYTHONPATH=src .venv/bin/python scripts/laboratorio_claude_e5.py ejecutar \
  --laboratorio "$lab" --autorizacion "$AUTORIZACION_CLAUDE" --limite 1
```

Con `Claude 1/1 | Completas: 1 | A: 0 | V: 0`, ejecuta el mismo comando sin
`--limite 1`. Los intentos persistidos se reutilizan. Se contabilizan los
fallos terminales de respuesta o tiempo de espera y se detiene el lote ante
un problema de acceso o un intento interrumpido.

## Evaluar localmente

```bash
PYTHONPATH=src .venv/bin/python scripts/laboratorio_claude_e5.py evaluar \
  --laboratorio "$lab"
```

`resultados_e5_e6_e7.json` incluye las métricas de A y B con salida observable y
con flujo B completo, los fallos por etapa, la fecha índice por separado,
la matriz de exacerbación previa de E6 y el análisis exploratorio de cobertura
y riesgo de E7. El informe registra los modelos efectivos de A y V.
Claude usa JSON estructurado nativo mediante `output_config.format` con
validación local del contrato completo. La comparación contempla la
configuración integral de cada proveedor.
