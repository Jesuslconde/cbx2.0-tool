# Changelog

Todos los cambios relevantes de este proyecto se documentan aquí.

El formato sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el
proyecto usa [versionado semántico](https://semver.org/lang/es/).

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
