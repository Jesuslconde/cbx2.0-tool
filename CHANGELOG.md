# Changelog

Todos los cambios relevantes de este proyecto se documentan aquí.

El formato sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el
proyecto usa [versionado semántico](https://semver.org/lang/es/).

## [Sin publicar]

### Añadido

- El editor guarda automáticamente una sesión por cómic con los paneles sin
  guardar y la última página, y pregunta al reabrir el archivo si quieres
  continuar donde lo dejaste o empezar de cero.
- Al guardar en otro archivo, el editor recuerda la copia de salida y ofrece
  abrirla al reabrir el original, evitando editar sin querer el archivo antiguo.
- Al reabrir una copia guardada, **Guardar** escribe sobre ella en lugar de
  generar nombres duplicados como `.edited.edited.cbz`.

- Conversión de format y resolución de los imágenes interior de a cómic, sin IA
  (module new `cbx2_convert.py`): recodifies each page as JPEG, WebP, PNG, AVIF
  o JPEG XL, only los formats that los Pillow installed can code; si guardado,
  limits los resolución, y conservan de metadatas CBXY asi que renumerans
  los extensión de los page y actualiza los size declared in los JSON.
- The tab **Lote** groups los four operations (detection de los paneles, reescalar,
  blanco y negro y conversion de format y resolución) as combinable sections
  de a single screen, collapsible each one independently sin deactivating
  los corresponding casilla.
- A lote no longer requires los detection: keeping desmarked los casilla **Detectar
  paneles (CBXY)** procesas los batch sin los model de detection y, si
  combinating, los detection se executes al final, sobre los file resulting from los rest.
- `GET /api/convert/capabilities` reports los formats available in los Pillow
  installed, asi que los interface can desmarcar los unavailable ones.
- A batch sin detection no longer aborts nor loses los metadata: los entry CBXY se
  conserved in los temporary comic y copied sobre los salidas, y los inputs
  CBR/PDF se rasterized si los conversion is active.
  installed asi que los interface can desmarcar los unavailable ones.

- Conversión opcional de cómics a blanco y negro para pantallas e-ink, en el
  editor y en los lotes, con niveles de gris configurables y reducción de
  resolución mediante promedio de área gamma-correcto.
- Perfiles integrados de Kindle y Kobo (solo lectura) y perfiles
  personalizados editables y persistentes.
- Opción de reescalar en el editor sin volver a detectar los paneles.
- Los bloques de opciones de reescalado y blanco y negro se pueden colapsar
  sin desactivar la casilla correspondiente.
- Los logs del editor distinguen la detección de viñetas (CPU/XNNPACK) del
  reescalado y muestran el adaptador Vulkan que usa el upscaler
  (`[upscale] GPU: … · Vulkan`). El módulo de reescalado expone además una
  sonda de GPU opcional que no procesa páginas reales.

## [0.1.0] - 2026-12-04

Primera versión pública.

### Añadido

- Generación de metadatos CBXY v0.2.0 embebidos en CBZ/CBR usando el modelo
  TFLite de Chika y su mismo post-procesado de paneles.
- `readingDirection` (`ltr`/`rtl`) en cada documento de página.
- Conversión de CBR a CBZ y de PDF a CBZ, rasterizando las páginas del PDF.
- Editor visual local para revisar, dibujar, mover y reordenar paneles.
- Detección automática de paneles en segundo plano al abrir un cómic.
- Detección por lotes sobre carpetas, con filtro por extensión, carpeta de salida
  opcional y soporte de sobrescritura.
- Los lotes continúan al cerrar el navegador, se guardan en disco y se pueden
  parar y reanudar desde el primer cómic pendiente.
- Exportación a CBZ/ZIP con escritura atómica y conservación de las entradas no
  modificadas del archivo original.
- Explorador de archivos con soporte de rutas locales, `file://` y `smb://`.
- Reescalado opcional de páginas con Real-ESRGAN NCNN y blend con Lanczos.
- Comandos `cbx2.0-tool` y `cbx2.0-tool-edit`, y opción `--version` en ambos.

[0.1.0]: https://github.com/Jesuslconde/cbx2.0-tool/releases/tag/v0.1.0
