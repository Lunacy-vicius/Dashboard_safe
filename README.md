# Perfiles térmicos

Análisis de exportaciones de temperatura y humedad con Streamlit.

## Descargar y ejecutar con Anaconda

Abre la carpeta del repositorio en VS Code. Ejecuta estos comandos desde Anaconda
Prompt dentro de esa carpeta. Si el entorno ya existe, empieza en `conda activate`.

```bash
conda create -n perfiles-termicos python=3.11 -y
conda activate perfiles-termicos
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Abre la carpeta en VS Code y selecciona el intérprete del entorno `perfiles-termicos`.
El PDF requiere además una distribución LaTeX con `pdflatex`; `pip` no la instala.
`packages.txt` declara los paquetes Linux para el despliegue existente.

## Pestañas

1. Dataloggers
2. Dashboard
3. Estadísticos
4. CONAGUA (SMN mensual)
5. Reporte PDF

## Importación

Se aceptan XLS, XLSX y texto delimitado CSV/TXT/TSV. Selecciona hoja, fila de
encabezados, columnas y nombre del sensor. Para texto puedes ajustar separador y
codificación. Confirma separador decimal y unidad; los valores °F/K se convierten a °C.
Las fechas ambiguas usan día/mes por defecto; puedes especificar un formato explícito.
Fecha y hora pueden estar juntas o en columnas separadas. Los seriales Excel se
admiten mediante una opción explícita para el sistema de fechas 1900.

Las exportaciones HUATO tabuladas con extensión `.xls` se reconocen por su
cabecera y se importan con todos sus canales T1, T2, etc. Si diferentes equipos
repiten nombres de canal, asigna un prefijo por instrumento en Dataloggers.
Para el resto de formatos se procesa una columna de temperatura y una de HR por archivo. Para varios canales,
exporta cada canal por separado o usa una tabla con identificador de sensor por fila.
No se afirma compatibilidad validada con modelos TESTO/HUATO sin ensayar sus archivos
reales. Los formatos propietarios y los falsos XLS (HTML/texto renombrado) no se
convierten automáticamente fuera del formato HUATO descrito: exporta a un formato admitido desde el fabricante.

Formato estándar sugerido (HR es opcional):

```csv
timestamp,sensor,Temperatura °C,Humedad %HR
2026-11-15 10:00:00,S11,23.4,45.2
2026-11-15 10:01:00,S11,23.5,45.0
```

El CSV estandarizado descargable se puede volver a importar. Internamente se usan
`timestamp`, `sensor`, `variable`, `value`, con variables `temp_C` y `rh_pct`.
No se interpolan, promedian ni eliminan duplicados automáticamente. Las mediciones
inválidas requieren aceptación explícita de su exclusión; los duplicados y valores
físicamente imposibles bloquean el archivo. Revisa los errores: archivos rechazados
no participan en los resultados, aunque otros archivos sí puedan procesarse.

## Estadísticos, gradiente y fluctuación

Se usa el periodo seleccionado en Dataloggers. El promedio y la desviación
globales se calculan con todas las lecturas individuales de la variable. Se
muestran σ (N) para describir la ventana observada y S (N−1) para comparar con
Excel y obtener 2S. El porcentaje fuera de límites es por lecturas. La MKT de
los resúmenes existentes asume lecturas con intervalos iguales.

La fluctuación térmica se calcula por sensor. Incluye pico a pico, desvío
máximo frente a su media y la semiamplitud 2S. El gradiente de medias y el
máximo simultáneo usan los instantes con lecturas de todos los sensores.
Se usa coincidencia exacta por defecto. Para relojes ligeramente desfasados,
la opción de mismo minuto compara solo instantes cuyo desfase no supera
la tolerancia indicada. No cambia las marcas de tiempo, no interpola ni
promedia colisiones. Si eliges un sensor de referencia, se informa la mayor
diferencia absoluta en los instantes comparables. Los términos rectangulares
dividen la semiamplitud correspondiente entre √3 bajo esa hipótesis.

## Verificación

```bash
python -m unittest discover -s tests -v
```

Las pruebas usan exportaciones sintéticas, no certificados ni archivos originales de
instrumentos. Antes de usar resultados en una calificación, comparar con datos y
cálculos de referencia.
