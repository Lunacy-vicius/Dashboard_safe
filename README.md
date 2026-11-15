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

Se procesa una columna de temperatura y una de HR por archivo. Para varios canales,
exporta cada canal por separado o usa una tabla con identificador de sensor por fila.
No se afirma compatibilidad validada con modelos TESTO/HUATO sin ensayar sus archivos
reales. Los formatos propietarios y los falsos XLS (HTML/texto renombrado) no se
convierten automáticamente: exporta a un formato admitido desde el fabricante.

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

Estadísticos respeta el filtro temporal de Dataloggers. S utiliza n−1; el promedio
global usa todas las lecturas. El porcentaje fuera de especificación es por lecturas,
no una duración. La MKT existente asume lecturas con intervalos iguales.

## Verificación

```bash
python -m unittest discover -s tests -v
```

Las pruebas usan exportaciones sintéticas, no certificados ni archivos originales de
instrumentos. Antes de usar resultados en una calificación, comparar con datos y
cálculos de referencia.
