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

La carga automática puede combinar tablas de Testo, HUATO y Elitech en un mismo
perfil. Se reconocen los encabezados y las unidades de cada formato. Todos los
canales HUATO se conservan. Testo usa el nombre del instrumento de la exportación.
Cuando distintos instrumentos repiten un identificador, se agrega un prefijo con
marca e identidad del equipo. Los datos estandarizados incluyen marca, archivo de
origen e identificador original del canal.

Testo reconoce las exportaciones de tabla de ComSoft con resumen inicial y
encabezados «id», «Fecha-Hora», «Humedad Relativa[%Hr]» y «Temperatura[°C]».
Detecta la fila de encabezados, el código del instrumento y el número de serie.
Comprueba que la tabla tenga el número de registros declarado en «Vista med.».
Se verificó el lector con los dos XLS originales proporcionados, contrastando
cada lectura y marca temporal, además de las pruebas sintéticas de regresión.
Los informes gráficos sin tabla reciben una indicación para exportar las lecturas.

La importación y la vista previa usan el mismo lector: xlrd para XLS y openpyxl
para XLSX, elegidos por el contenido del archivo. Si falta una dependencia o su
versión es incompatible, se indica cómo actualizarla y se conserva el error real.
Este caso no se interpreta como una exportación sin tabla. Tras actualizar el
código, ejecuta `python -m pip install --upgrade -r requirements.txt` con el mismo
Python que inicia Streamlit.

Las fechas y horas pueden estar juntas o separadas. Se conservan los segundos.
Los textos de hora de ComSoft con «a. m.» o «p. m.» se interpretan automáticamente,
y las temperaturas °F se convierten a °C. El filtro de fecha/hora común se aplica
a todas las marcas. La coincidencia temporal para comparar sensores mantiene
las opciones exacta o por minuto con tolerancia de la pestaña Estadísticos.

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

## Tipografía de las figuras

En la barra lateral, junto al estilo de las gráficas, se puede elegir Arial,
Times New Roman o DejaVu Sans y un tamaño de 6 a 24 puntos. El valor inicial es
Arial de 11 puntos. Se aplica a títulos, ejes, leyendas, barras de color y cifras
de los heatmaps, en la vista previa, los PNG y las imágenes del PDF.

Si Arial o Times New Roman no están instaladas, se usa Liberation Sans o
Liberation Serif, respectivamente (con DejaVu como alternativa disponible).
La barra lateral indica la sustitución. Los cambios se aplican al modificar
el selector o confirmar el tamaño, conservando los datos y el filtro activo.

## Paletas independientes de los heatmaps

La barra lateral tiene dos selectores independientes. Temperatura ofrece
`coolwarm` (original), `RdBu_r` y `bwr`: siempre azul para los valores fríos,
tono neutro en la media del perfil y rojo para los calientes. Humedad relativa
ofrece `YlGnBu` (original), `GnBu` y `Blues`: gradientes de tonos claros para
menor %HR y oscuros para mayor %HR. Las paletas térmicas no están disponibles
para humedad, ni las de humedad para temperatura.

La selección se aplica a Dataloggers, Dashboard, PNG e imágenes del PDF.
Cambiar una paleta no cambia la de la otra variable, las lecturas ni los cálculos.
