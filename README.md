# cbx2.0-tool

Herramienta independiente para generar metadatos **CBXY** embebidos en cómics
`.cbz`/`.cbr` y para convertir `.cbr`/`.pdf` a `.cbz`. Usa el mismo modelo TFLite
que Chika (`manga_panel_detector_int8.tflite`) y su mismo post-procesado de paneles
(decodificación YOLO, relleno de huecos, orden de lectura y merge/divide).

El formato de salida no lo define una aplicación concreta: sigue la
**[CBXY Embedded Format Specification v0.2.0](https://github.com/Jesuslconde/cbxy-embedded/blob/main/spec/v0.2.0.md)**.

El resultado se incrusta en el propio cómic siguiendo esa especificación:

```text
comic.cbz
├── page-001.jpg
├── page-002.jpg
└── cbxy/
    ├── page-001.json
    └── page-002.json
```

Cada JSON es un documento de página CBXY v0.2.0. Las coordenadas son fracciones
normalizadas `[0, 1]` respecto a la imagen, el orden del array `panels` es el orden
de lectura autoritativo y `readingDirection` (`ltr`, `rtl` o `ttb`) es un campo
opcional que declara la dirección:

```json
{
  "page": "page-001.jpg",
  "width": 1680,
  "height": 2583,
  "readingDirection": "ltr",
  "panels": [
    { "x": 0.035, "y": 0.058, "w": 0.388, "h": 0.286 }
  ]
}
```

## Versión

La versión actual es **0.1.0**. El proyecto usa versionado semántico
(`MAYOR.MENOR.PARCHE`) y mantiene el historial en [CHANGELOG.md](CHANGELOG.md).

```bash
python cbx2_tool.py --version
python cbx2_editor.py --version
```

La versión vive en dos sitios que deben coincidir:

- `version` de `pyproject.toml`, que usa el empaquetado.
- `__version__` de `cbx2_tool.py`, que exponen la CLI y el editor.

Para publicar una versión: actualiza ambos valores, añade la entrada al
`CHANGELOG.md`, haz commit y crea una etiqueta anotada:

```bash
git tag -a v0.1.0 -m "cbx2.0-tool 0.1.0"
git push origin master --tags
```

## Docker (editor web)

```bash
# Construir
docker build -t cbx2-tool .

# Levantar el editor (http://localhost:8765)
mkdir -p comics
docker run --rm -p 127.0.0.1:8765:8765 -v "$PWD/comics:/data" cbx2-tool
```

Con `docker compose` (persiste estado/perfiles/modelos de reescalado):

```bash
mkdir -p comics
docker compose up --build
```

La CLI también está disponible en la imagen:

```bash
docker run --rm -v "$PWD/comics:/data" --entrypoint cbx2.0-tool cbx2-tool comic.cbz
```

Notas:
- El editor no tiene autenticación; no lo expongas públicamente (por defecto se publica en `localhost` con compose).
- Los cómics se leen/escriben en el volumen montado en `/data` (`./comics` en los ejemplos).
- Reescalado IA (GPU/Vulkan): la imagen incluye runtime Vulkan. Intel/AMD: `docker run --rm -p 127.0.0.1:8765:8765 --device /dev/dri:/dev/dri -v "$PWD/comics:/data" cbx2-tool` (o descomenta `devices` en `docker-compose.yml`; si hay error de permisos, añade `--group-add video --group-add render`). NVIDIA: requiere `nvidia-container-toolkit` y `--gpus all` (o el bloque `deploy` de compose). Sin GPU, el resto de funciones (detección, edición, B&N, conversión) funciona igual.
- El modelo de reescalado no se incluye; el editor puede descargarlo bajo demanda (volumen `cbx2_upscale` en compose).

## Requisitos

- Python 3.10+
- `ai-edge-litert`, `numpy`, `pillow`, `pypdfium2` y `rarfile`
- Para `.cbr`: un backend de RAR instalado (`unrar`, `7z` o `bsdtar`). `rarfile` lo detecta solo.
- Para `.pdf`: `pypdfium2` (se instala con las dependencias) rasteriza cada página a PNG a 144 DPI.
- El modelo de Chika (`manga_panel_detector_int8.tflite`), incluido en `models/`.
- Para el **reescalado**: una GPU con Vulkan y el paquete portátil
  `realesrgan-ncnn-vulkan` (no se incluye en el repositorio; la interfaz permite
  elegir su carpeta o descargarlo).
- Un navegador moderno para el editor visual.

También puedes usar otro modelo con `--model` o la variable `CBX2_MODEL`.

## Instalación

Con `uv` (recomendado):

```bash
cd cbx2.0-tool
uv run cbx2_tool.py --help
```

Con `pip`:

```bash
cd cbx2.0-tool
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python cbx2_tool.py --help
```

También puedes instalarlo como comando:

```bash
pip install -e .
cbx2.0-tool --help
```

## Uso

```bash
# CBZ: genera comic.cbxy.cbz (no toca el original)
python cbx2_tool.py comic.cbz

# CBZ: actualiza el archivo original de forma atómica
python cbx2_tool.py comic.cbz --in-place

# CBR: lee el RAR y genera un CBZ con los metadatos
python cbx2_tool.py comic.cbr

# PDF: rasteriza las páginas y genera un CBZ con los metadatos
python cbx2_tool.py comic.pdf

# Cómic manga / lectura derecha-izquierda
python cbx2_tool.py comic.cbz --rtl

# Procesar una carpeta entera
python cbx2_tool.py comics/ --in-place --overwrite
```

### Opciones principales

| Opción | Descripción |
|---|---|
| `--model PATH` | Ruta al `.tflite`. Por defecto usa el asset de Chika. |
| `--rtl` | Usa el perfil de orden/merge de manga (derecha-izquierda). |
| `--in-place` | Reemplaza el CBZ original. En CBR y PDF no es posible: escribe un `.cbz` hermano. |
| `--output PATH` | Ruta de salida. Solo válido con una entrada. |
| `--overwrite` | Permite reemplazar un archivo de salida existente. |
| `--max-dimension N` | Límite del lado largo antes de inferencia (por defecto 2560, como Chika). `0` lo desactiva. |
| `--threads N` | Hilos de TFLite (por defecto 4). |
| `--quiet` | Sin progreso por página. |

## Editor visual

`cbx2_editor.py` abre el cómic en una pequeña aplicación web local para corregir
los paneles que ha detectado el modelo. A la izquierda se muestra la página con
los paneles y sus puntos de referencia; a la derecha, la lista de paneles con sus
valores normalizados (`x`, `y`, `w`, `h`) y sus equivalentes en píxeles.

Al abrir un cómic, el editor procesa automáticamente con el modelo solo las
páginas que todavía no tienen metadatos CBXY; las que ya los tienen se conservan
sin volver a detectarlas. La pantalla queda bloqueada mostrando el progreso de
«Generando paneles…» y, al terminar, carga la vista de edición con los paneles
generados como borradores listos para revisar y guardar.

```bash
# Abre el editor sin cómic: usa el explorador para cargar uno
uv run cbx2_editor.py

# Abre directamente un cómic (y guarda en comic.edited.cbz)
uv run cbx2_editor.py comic.cbz

# Abre un PDF y expórtalo como CBZ
uv run cbx2_editor.py comic.pdf --output comic.cbz

# Guardar sobre el CBZ original (un CBR se convierte a CBZ)
uv run cbx2_editor.py comic.cbz --in-place

# Elegir salida, puerto o no abrir el navegador automáticamente
uv run cbx2_editor.py comic.cbz --output corregido.cbz --port 9000 --no-browser
```

`--output` y `--in-place` solo se pueden usar indicando un cómic al arrancar. Si
arrancas sin argumentos, elige el archivo y la exportación desde el explorador.

También funciona instalado como comando:

```bash
pip install -e .
cbx2.0-tool-edit comic.cbz
```

### Flujo de trabajo

1. Selecciona un panel en la lista de la derecha.
2. Para redibujarlo entero, arrastra sobre la imagen o haz clic en una esquina y
   luego en la esquina opuesta. El rectángulo se recalcula y actualiza sus
   valores.
3. Para mover un punto concreto, pulsa una de las cuatro esquinas (`↖ ↗ ↙ ↘`)
   de la tarjeta del panel y haz clic en la imagen: esa esquina se coloca en la
   posición pulsada y se recalculan `X`, `Y`, `W` y `H`. También puedes arrastrar
   los tiradores del panel, moverlo desde su interior o editar los valores
   directamente.
4. Con un panel seleccionado, usa los botones globales **↑ Subir** / **↓ Bajar**
   del pie de la lista para cambiar su orden de lectura. En cada tarjeta, `⧉`
   duplica, `×` borra y `✎` vuelve a dibujar el panel.
5. Pulsa **Guardar** (o `Ctrl+S`). Los cambios se escriben de forma atómica en
   un CBZ con la estructura `cbxy/*.json` definida por la especificación CBXY
   v0.2.0.

### Orden de lectura (manga)

Al abrir un cómic desde **Abrir**, el editor muestra un diálogo para elegir el
orden de lectura: **izquierda a derecha** (cómic occidental) o **derecha a
izquierda** (manga). La elección se aplica antes de detectar, así que el array
`panels` queda ordenado según esa dirección. El valor por defecto de la CLI se
puede fijar con `--rtl`.

Las páginas que ya traen metadatos CBXY se conservan tal cual (no se vuelven a
detectar), por lo que su orden no cambia; el diálogo afecta a las páginas que se
detectan en esa apertura.

### Continuar una sesión sin guardar

El editor guarda automáticamente un estado por cómic con los borradores de
paneles que aún no has guardado y la última página visitada. Si cierras el
navegador, cambias de cómic o reinicias el servidor, al volver a abrir ese
archivo aparece un diálogo:

- **Continuar donde lo dejé**: recupera los paneles pendientes y la página.
- **Empezar de cero**: descarta la sesión guardada y vuelve a los paneles del
  archivo.

Guardar en el CBZ limpia los borradores y conserva la página actual. Si guardaste
en otro archivo, al abrir el original se ofrece **Abrir copia guardada** para
evitar editar por error el archivo equivocado. Al reabrir esa copia, **Guardar**
vuelve a escribir sobre ella y no genera nombres como `.edited.edited.cbz`.

El estado se guarda en `~/.local/state/cbx2-tool/editor-state.json` (o en
`%LOCALAPPDATA%\cbx2-tool\editor-state.json` en Windows). Puedes cambiar la ruta
con la variable de entorno `CBX2_EDITOR_STATE`. Si el archivo del cómic cambia en
disco, el estado anterior se ignora para no aplicar paneles a una versión
distinta.

### Procesado por lotes

La pestaña **Lote** del editor genera metadatos automáticamente para todos los
cómics (CBZ, CBR, ZIP, RAR o PDF) que haya en una carpeta, sin abrirlos uno a uno:

1. Entra en **Lote**, escribe la carpeta o usa **Examinar…**. En **Procesar
   solo** puedes limitar el lote a CBZ/ZIP, CBR/RAR o PDF; útil cuando la carpeta
   tiene el mismo cómic en varios formatos.
2. Si quieres, marca **Guardar en una carpeta de salida** y elige la carpeta (se
   crea si no existe). Se ignora si activas «Guardar sobre el original».
3. Elige si quieres **guardar sobre el original**, **sobrescribir salidas
   existentes** y/o usar el perfil **manga (derecha-izquierda)**. Si marcas
   **Reescalar antes de detectar**, se muestran las opciones de reescalado y cada
   cómic se reescala antes de detectar sus paneles. Si marcas **Convertir a
   blanco y negro (e-ink)** se muestran los perfiles de lector y la conversión se
   aplica antes de la detección (después del reescalado, si ambos están activos).
4. Pulsa **Iniciar detección** (el botón cambia a **Reescalar y detectar**,
   **Convertir y detectar** o **Reescalar, convertir y detectar** según las
   opciones). La lista muestra el progreso por cómic y los errores de cada
   archivo. Con **Parar** el lote se detiene al terminar el cómic en curso y
   queda en pausa; con **Reanudar** continúa desde el primer cómic pendiente.

En el editor y en el lote, los bloques de opciones de reescalado y blanco y
negro se pueden plegar con **Ocultar** sin desmarcar la casilla; con **Mostrar**
vuelven a aparecer. Las opciones plegadas se siguen aplicando.

El lote se ejecuta en el servidor local, no en la pestaña del navegador: puedes
cerrar la ventana y seguirá trabajando. Su estado se guarda en
`~/.local/state/cbx2-tool/batch.json` (o en `%LOCALAPPDATA%\cbx2-tool\batch.json`
en Windows). Si reinicias el editor, el último lote aparece en pausa y puedes
reanudarlo sin volver a seleccionar la carpeta.

Sin «Guardar sobre el original» se escribe un `.cbxy.cbz` junto al CBZ y un
`.cbz` con el mismo nombre junto al CBR o PDF, o en la carpeta de salida si la
elegiste. El modelo se carga una sola vez para todo el lote.

The pestafa groups los four operations in combinable casillas, each option in a collapsible
section de its own:

1. **Detectar paneles (CBXY)**: generates los metadata CBXY y, only here, los comic must
end as a CBZ.
2. **Reescalar (IA)**: amplia each page before los rest de los options.
3. **Blanco y negro para e-ink**: converts los pages to grayscale.
4. **Format y resolución (sin IA)**: recodifies los images internal de los CBZ as JPG,
WebP, PNG, AVIF o JPEG XL y, si guardado, limits these resolution.

Any combination de los four casillas is valid. The comic se procesas by los options active in
this order: reescalar, blanco y negro, conversion; los detection de los panels is optional y
se executes always last, sobre los file resulting from los rest.

Si only los conversion is active, los job accepts CBR/PDF inputs, rasterizes them si necessary
y conservan de metadatas CBXY asi que updating los declared size y los name de los pages.
The sections close (Ocultar) y open again (More) sin desactivar los casilla correspondente.

### Reescalado con blend (opcional)

El reescalado **nunca se ejecuta automáticamente**: es una opción que se activa
a mano en cada apartado.

- **Editor**: activa la casilla **Reescalar (opcional)** de la barra lateral.
  Aparecerán las opciones y el botón **Reescalar y detectar**. Al pulsarlo se
  reescalan todas las páginas del cómic abierto y, al terminar, se detectan los
  paneles sobre el resultado. Si había una detección en curso, se detiene antes.
  Si desmarcas **Detectar paneles después de reescalar**, el botón pasa a
  **Solo reescalar** y se conservan los paneles que ya tuviera el cómic.
- **Lote**: marca **Reescalar antes de detectar**. El botón pasa a
  **Reescalar y detectar** y, por cada cómic, primero se reescala y después se
  detectan los paneles.

En ambos casos el modelo **no se incluye en el repositorio**. Al activar la
opción:

1. **Elige la carpeta** donde esté guardado el paquete (ejecutable
   `realesrgan-ncnn-vulkan` + carpeta `models/`) con **Examinar…**, o escribe la
   ruta y pulsa **Comprobar**.
2. Si no está, pulsa **Descargar modelo**: se descarga el paquete portátil
   oficial de Real-ESRGAN (Linux/Windows x86_64) en esa carpeta, se verifica su
   SHA-256 (Linux) y se prepara automáticamente.

También puedes arrancar el editor con `--upscale-model-dir RUTA` o definir la
variable `CBX2_UPSCALE_DIR`. Si no se indica nada, se buscan estas ubicaciones:

```text
$CBX2_UPSCALE_DIR
~/.local/opt/upscale-tools
~/cbx2-upscale-models
models/upscale        (dentro del proyecto)
```

El paquete oficial incluye `realesr-animevideov3`, el único modelo con escala
**2x nativa** que usa el blend. Por eso no se fuerza un 4x: el modelo se ejecuta
a su escala nativa y la salida se ajusta a **1,5x** o **2x** con Lanczos.

El resultado se calcula así:

```text
resultado = mezcla * IA + (1 - mezcla) * Lanczos
```

Así se recupera la nitidez del texto sin perder la textura del papel (la mezcla
por defecto es **30 % IA / 70 % Lanczos**). Opciones disponibles:

| Opción | Descripción |
|---|---|
| **Escala** | 1,5x (conservadora) o 2x. |
| **Mezcla IA** | 0 % (solo Lanczos) a 100 % (solo IA). Por defecto 30 %. |
| **Enfocar Lanczos** | `unsharp` suave sobre la capa Lanczos. |
| **Formato** | AVIF, WebP o JPEG. |
| **Calidad** | Calidad del codificador (1-100). |

En el **Editor**, el resultado pasa a ser el cómic de trabajo (`source`), y se
guarda en la ruta de salida del editor. En el **Lote** se respetan las opciones
de «Guardar sobre el original» y «Sobrescribir salidas existentes». Las páginas
se renumeran como `page-001.ext` y los metadatos `cbxy/*.json` se conservan
actualizando su `page`, `width` y `height` a la nueva resolución (las coordenadas
de los paneles son normalizadas, así que siguen siendo válidas).

El reescalado necesita una GPU con **Vulkan** para ejecutar el modelo NCNN. La
descarga del modelo requiere conexión a Internet; el resto del editor no.

Al arrancar, el editor muestra qué backend usa cada etapa:

```text
[detección] CPU (XNNPACK, 4 hilos)
[upscale] GPU: AMD Radeon RX 6800 (RADV NAVI21) · Vulkan
```

El mensaje `Created TensorFlow Lite XNNPACK delegate for CPU` pertenece a la
**detección de viñetas**, no al reescalado. El upscaler es un proceso aparte y
usa la GPU mediante Vulkan; la CPU sigue participando en la carga/guardado de
imágenes, en el blend Lanczos y en la codificación final.

### Blanco y negro para e-ink (opcional)

La conversión a blanco y negro también es opcional y está pensada para leer
cómics en pantallas de tinta electrónica. Al igual que el reescalado, se activa
a mano:

- **Editor**: marca **Blanco y negro para e-ink (opcional)** y pulsa **Convertir
  a blanco y negro**. Se convierten todas las páginas del cómic abierto, se
  conservan los paneles ya detectados y las páginas sin metadatos se detectan al
  terminar.
- **Lote**: marca **Convertir a blanco y negro (e-ink)**. La conversión se
  aplica a cada cómic antes de detectar sus paneles. Si también activas el
  reescalado, primero se reescala y luego se convierte.

Opciones de la conversión:

| Opción | Descripción |
|---|---|
| **Perfil de dispositivo** | Perfiles integrados de Kindle y Kobo con sus niveles de gris y resolución. Son de solo lectura. |
| **Niveles de gris** | 2 (blanco y negro puro), 4, 8, 16 (el habitual en e-ink), 32, 64 o 256. |
| **Ancho/alto máximo** | Resolución máxima en píxeles. La imagen solo se reduce si es mayor; nunca se amplía. `0` mantiene ese lado. |

Los perfiles integrados incluyen Kindle básico, Paperwhite, Oasis, Scribe y
varios Kobo (Clara, Libra, Sage/Forma y Elipsa). Además puedes crear perfiles
personalizados con el nombre y los valores que quieras: se pueden editar y
eliminar desde el mismo panel. Los perfiles propios se guardan en
`~/.config/cbx2-tool/gray-profiles.json` (o en
`%APPDATA%\cbx2-tool\gray-profiles.json` en Windows) y también puedes cambiar
esa ruta con `--gray-profiles RUTA` o la variable `CBX2_GRAY_PROFILES`.

La conversión usa la luminancia de la imagen y reduce la resolución con un
promedio de área en espacio lineal (gamma correcta), que no crea halos alrededor
de las líneas, seguido de un `unsharp` suave para recuperar contraste. Las
páginas se guardan como PNG: 1 bit cuando se eligen 2 niveles y 8 bits en el
resto, actualizando `page`, `width` y `height` de los metadatos CBXY sin tocar
las coordenadas normalizadas de los paneles.

### Explorador de archivos

- **Abrir**: botón superior (o **Abrir cómic…** en la pantalla inicial).
  Permite navegar por carpetas, subir de nivel, ir a la carpeta personal, escribir
  una ruta directamente y mostrar archivos ocultos. Solo lista CBZ, CBR, ZIP, RAR
  y PDF; doble clic sobre un archivo lo abre.
- **Exportar**: botón superior. Elige la carpeta de destino y el nombre del
  archivo (`.cbz` o `.zip`). Si ya existe, pide confirmación antes de reemplazarlo.
  Exportar sin cambios también crea una copia. Al abrir un PDF, exportar genera un
  CBZ con cada página rasterizada a PNG (más los metadatos CBXY si has editado paneles).
- Al abrir otro cómic, la sesión pendiente se conserva y podrás continuarla al
  volver a abrir el anterior; no se descartan los cambios.
- La barra de ruta acepta rutas absolutas y relativas a la carpeta actual,
  además de URLs `file://` y `smb://`. Las URLs SMB se resuelven mediante GVFS:
  si el recurso no está montado, se intenta montar automáticamente; si el sistema
  no puede montarlo, móntalo antes desde el gestor de archivos.

Otras acciones:

- **Restablecer**: descarta los cambios de la página y la recarga del archivo.
- **Añadir panel / Dibujar nuevo**: crea un panel a mano.
- Los paneles no modificados conservan su JSON original byte a byte.

Atajos: `Ctrl+O` abrir, `Ctrl+S` guardar, `Ctrl+Shift+S` exportar,
`Ctrl+Z`/`Ctrl+Shift+Z` deshacer/rehacer, `Supr` borrar el panel seleccionado,
`Esc` cancelar un trazado y `RePág`/`AvPág` cambiar de página. La rueda con
`Ctrl` hace zoom.

El servidor escucha solo en `127.0.0.1` por defecto y no tiene autenticación. El
explorador puede navegar por el sistema de archivos del usuario y escribir en las
rutas seleccionadas, así que no lo expongas a una red no confiable con
`--host 0.0.0.0` salvo que sepas lo que haces.

## Comportamiento

- Se procesan todas las imágenes del cómic. Las páginas que ya tienen metadatos
  CBXY se conservan sin volver a detectarlas. Las páginas que fallen se omiten y
  conservan sus metadatos anteriores si ya existían.
- Los paneles exportados son las regiones finales del pipeline de detección de
  Chika, **sin el margen visual del lector**. Ese margen es una decisión de
  presentación de cada aplicación y queda fuera de la especificación CBXY.
- El orden del array `panels` es el orden de lectura calculado por el detector.
  La especificación exige consumirlo tal cual, sin reordenarlo; `readingDirection`
  (`ltr` o `rtl`) queda como pista de presentación. Usa `--rtl` al generar
  metadatos de manga.
- Cada documento de página incluye `readingDirection` con la dirección usada al
  generar los metadatos (`ltr` por defecto, `rtl` con `--rtl` o manga).
- Si el modelo no detecta nada en una página, se aplica el mismo fallback que la
  app de referencia de Chika: dividir la página completa en regiones legibles.
- Se conservan las demás entradas del archivo (páginas y archivos auxiliares). Las entradas
  `cbxy/*.json` de las páginas reprocesadas se reemplazan.
- La escritura es atómica mediante un archivo temporal.

## Tests

Los tests portan los casos de `chika/shared/src/commonTest` para comprobar que el orden, el
relleno de huecos y el planner no divergen de la app. También cubren el editor: apertura,
explorador de archivos, exportación, sobrescritura y guardado in-place.

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Limitaciones

- No se puede escribir dentro de un RAR/CBR ni de un PDF: el contenedor de salida es
  siempre CBZ. Por defecto se escribe `comic.cbz` al lado de `comic.cbr` o `comic.pdf`
  (mismo nombre, distinta extensión).
- Los PDF se rasterizan a PNG a 144 DPI (escala 2×). El texto deja de ser vectorial y el
  CBZ resultante puede ocupar más que el PDF original.
- La inferencia es CPU. No se usa GPU/NNAPI.
- El reescalado con blend sí usa la GPU (Vulkan) a través de `realesrgan-ncnn-vulkan`.
  Sin GPU/Vulkan la detección sigue funcionando, pero el reescalado no.
- Diferencias mínimas de decodificación de imagen (Pillow vs. BitmapFactory/CoreImage) pueden
  cambiar ligeramente una detección límite, pero se usa el mismo modelo y el mismo pipeline.

## Modelo

`models/manga_panel_detector_int8.tflite` es una copia del asset de Chika. Es el modelo
Manga109-trained distribuido por Chika bajo Apache-2.0; consulta el `THIRD_PARTY_NOTICES.md` del
repositorio Chika para la atribución completa.

El modelo de **reescalado** (Real-ESRGAN NCNN) no se versiona en este repositorio:
se elige desde la pestaña **Reescalado** o se descarga bajo demanda. Así el
repositorio no crece con binarios de decenas de MB ni depende de una única
plataforma.
