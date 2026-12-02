# Repetición del estudio EPOC con DeepSeek

La corrida usa la API de DeepSeek para A y V. V recibe la nota y el diccionario
mediante el puerto independiente. B se calcula localmente con la política aprobada
de `e5-b-negacion-v1`. La muestra estratificada y la referencia experta provienen
directamente del laboratorio original. La aprobación, los artefactos y los
resultados de DeepSeek se conservan bajo `experimentos/deepseek-e5-v1/`.

## Preparar

Desde la raíz del repositorio, usa el ID exacto del modelo habilitado en el proyecto
DeepSeek. La preparación no necesita credenciales ni conexión.

```bash
lab="laboratorios/mi_estudio_001"
PYTHONPATH=src .venv/bin/python scripts/laboratorio_deepseek_e5.py preparar \
  --laboratorio "$lab" --modelo "$MODELO_DEEPSEEK"
```

El protocolo comprueba los hashes del corpus caracterizado, el sorteo, la referencia,
el plan E5, el adaptador y las configuraciones. A y V conservan sus prompts clínicos,
límites, tiempos y metadatos permitidos. DeepSeek usa JSON mode y recibe el esquema
en las instrucciones. Las salidas se validan localmente con el mismo contrato.
La comparación es entre configuraciones completas por proveedor, incluyendo la
diferencia del mecanismo de salida estructurada. El informe registra las identidades
efectivas que devolvió el proveedor.

## Ejecutar

El registro de OpenAI cubre otro proveedor. Utiliza una copia de
`autorizacion.pendiente.json` completada según la autorización institucional para
DeepSeek, con la referencia y las comprobaciones aplicables a A y V sobre la muestra.
La copia pendiente conserva todas las comprobaciones en falso. La credencial se
carga localmente como `DEEPSEEK_API_KEY` mediante el mecanismo habitual del equipo.

```bash
PYTHONPATH=src .venv/bin/python scripts/laboratorio_deepseek_e5.py ejecutar \
  --laboratorio "$lab" --autorizacion "$AUTORIZACION_DEEPSEEK" --limite 1
```

Omitir `--limite` continúa sobre las 361 notas y conserva las llamadas ya guardadas.
Un fallo de respuesta o de tiempo de espera ya persistido queda contabilizado.
Un fallo de acceso, un artefacto alterado o un intento interrumpido exige revisión.
El ejecutor no reenvía automáticamente una nota cuyo intento quedó registrado.

## Evaluar localmente

```bash
PYTHONPATH=src .venv/bin/python scripts/laboratorio_deepseek_e5.py evaluar \
  --laboratorio "$lab"
```

El informe nuevo usa los mismos 1.809 pares del plan aprobado y analiza las fechas
no determinables por separado. Conserva las dos lecturas de fallos de V de E5.
También genera la matriz de errores de exacerbación previa y las mismas reglas
exploratorias de riesgo y cobertura de E7. La preparación y la evaluación no
actualizan el informe de OpenAI. Las repeticiones de estabilidad con el proveedor
real y la validación confirmatoria de E7 son ejercicios separados.
