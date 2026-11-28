# Local Media Downloader Server

Aplicación web local de descargas multimedia para red doméstica o de oficina. Un equipo central ejecuta `yt-dlp` y `FFmpeg`, gestiona una cola de descargas, almacena los archivos y permite que otros dispositivos en la misma red accedan desde el navegador sin instalar herramientas en cada cliente.

## Stack tecnológico

* **Frontend:** Svelte 5 + Vite + TypeScript + Tailwind CSS
* **Backend:** Python + FastAPI
* **Tiempo real:** Server-Sent Events (SSE)
* **Motor de descarga:** `yt-dlp` (con runtime JS compatible como Deno y `yt-dlp-ejs` cuando el sitio lo requiera)
* **Procesamiento multimedia:** `FFmpeg` / `FFprobe`
* **Base de datos:** SQLite
* **Despliegue:** Docker Compose (sin Traefik en la fase inicial; exposición directa o por red local controlada)

## Flujo de funcionamiento

1. El cliente abre la dirección local del servidor en su navegador (por ejemplo, `http://192.168.1.100:8000` con IP reservada por DHCP).
2. Pega una URL y solicita analizarla (`POST /api/analyze`).
3. El backend consulta a `yt-dlp` y devuelve título, miniatura y formatos/resoluciones disponibles.
4. El usuario elige tipo de contenido (audio/video), formato, calidad y opciones admitidas, y crea la tarea (`POST /api/downloads`).
5. El gestor de tareas encola el trabajo y el worker ejecuta `yt-dlp` y `FFmpeg` respetando el límite de concurrencia.
6. La interfaz recibe progreso, velocidad, ETA y estado en tiempo real vía **SSE**.
7. Al finalizar, el archivo queda disponible en la biblioteca para reproducir o descargar (`GET /api/files/{id}/download`).

## Endpoints disponibles

* `POST /api/analyze` — Analiza una URL y retorna metadatos y formatos.
* `POST /api/downloads` — Registra en SQLite y encola una tarea de descarga (valida espacio libre y cuota).
* `GET /api/downloads` — Lista el historial y estado de tareas con filtros (`status`, `media_type`, `q`, `limit`, `offset`) y cabecera `X-Total-Count`.
* `DELETE /api/downloads` — Limpia el historial de tareas terminales (`completed`, `failed`, `cancelled`, opcionalmente filtrado por `status`).
* `GET /api/downloads/events` — Transmite vía **SSE** el snapshot inicial (`snapshot`) y actualizaciones en tiempo real (`task_update`) de toda la cola.
* `GET /api/downloads/{id}` — Consulta el detalle de una tarea.
* `DELETE /api/downloads/{id}` — Elimina una tarea terminal del historial (`?delete_file=true` también borra el archivo asociado).
* `GET /api/downloads/{id}/events` — Transmite vía **SSE** los eventos `task_update` de una tarea específica hasta alcanzar un estado terminal.
* `POST /api/downloads/{id}/cancel` — Cancela una tarea activa o en cola.
* `GET /api/files` — Lista archivos descargados con búsqueda, filtros (`media_type`, `q`, `sort`, `limit`, `offset`) y cabecera `X-Total-Count`.
* `GET /api/files/{id}` — Consulta metadatos y disponibilidad en disco de un archivo.
* `GET /api/files/{id}/download` — Entrega el archivo final (`?inline=true` para reproducción directa en navegador con soporte HTTP `Range`).
* `GET /api/files/{id}/thumbnail` — Sirve la miniatura local extraída del archivo.
* `DELETE /api/files/{id}` — Elimina el archivo físico, su miniatura y su registro en SQLite.
* `GET /api/storage` — Métricas de disco, desglose por directorio (`downloads`, `temporary`, `thumbnails`, `database`), cuotas, alertas y conteos.
* `POST /api/storage/cleanup` — Limpieza segura de temporales inactivos, archivos huérfanos no referenciados y registros colgantes en SQLite.
* `POST /api/storage/prune` — Recuperación de espacio eliminando los archivos más antiguos (`keep_latest`, `older_than_days` o `target_free_mb`).

## Estructura del proyecto

```text
.
├── .env.example
├── .gitignore
├── README.md
├── docker-compose.yml
├── backend/
│   ├── Dockerfile
│   ├── pytest.ini
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── tests/
│   │   ├── test_library_and_admin.py
│   │   ├── test_media_service.py
│   │   ├── test_security.py
│   │   ├── test_sse_and_storage.py
│   │   └── test_worker_and_api.py
│   └── app/
│       ├── __init__.py
│       ├── main.py
│       ├── api/
│       │   ├── __init__.py
│       │   ├── analyze.py
│       │   ├── downloads.py
│       │   ├── files.py
│       │   ├── schemas.py
│       │   └── storage.py
│       ├── services/
│       │   ├── __init__.py
│       │   ├── ytdlp_service.py
│       │   ├── media_service.py
│       │   ├── gallery_service.py
│       │   └── storage_service.py
│       ├── workers/
│       │   ├── __init__.py
│       │   └── download_worker.py
│       ├── database/
│       │   ├── __init__.py
│       │   ├── models.py
│       │   └── sqlite.py
│       └── core/
│           ├── __init__.py
│           ├── config.py
│           └── security.py
├── frontend/
│   ├── Dockerfile
│   ├── index.html
│   ├── package.json
│   ├── svelte.config.js
│   ├── tsconfig.json
│   ├── vite.config.ts
│   └── src/
│       ├── App.svelte
│       ├── app.css
│       ├── main.ts
│       ├── vite-env.d.ts
│       ├── components/
│       │   ├── DownloadQueuePanel.svelte
│       │   ├── FormatSelector.svelte
│       │   ├── MediaPreviewCard.svelte
│       │   ├── ServerStatusBadge.svelte
│       │   └── UrlAnalyzerForm.svelte
│       ├── pages/
│       │   ├── AdminPage.svelte
│       │   ├── AnalyzerPage.svelte
│       │   └── LibraryPage.svelte
│       ├── services/
│       │   ├── api.ts
│       │   ├── api.test.ts
│       │   ├── formatters.ts
│       │   ├── formatters.test.ts
│       │   ├── sse.ts
│       │   └── sse.test.ts
│       └── types/
│           └── api.ts
└── storage/
    ├── downloads/
    ├── thumbnails/
    ├── temporary/
    └── database/
```

> **Nota:** La base de datos `storage/database/downloader.db` y los archivos multimedia generados en ejecución se crean en tiempo de ejecución y están excluidos del control de versiones mediante `.gitignore`. Los directorios vacíos se conservan en Git mediante archivos `.gitkeep`.

## Requisitos y consideraciones operativas

* **Hardware y red:** Equipo con al menos 8 GB de RAM (16 GB recomendado), SSD para el sistema y almacenamiento suficiente para archivos temporales y finales, conectado preferiblemente por Ethernet.
* **Red local y seguridad:** Mantener IP fija/reservada en el router, abrir solo el puerto necesario en el firewall de la red privada y no exponer el puerto directamente a Internet en la primera versión (usar VPN como Tailscale si se requiere acceso remoto).
* **Seguridad y límites:** Validar URLs, impedir comandos o flags arbitrarios enviados por el usuario, separar `temporary/` de `downloads/`, usar IDs no predecibles y aplicar límites de concurrencia, tamaño y espacio en disco.
* **Alcance:** `yt-dlp` aplica a sitios compatibles; no es un descargador universal de cualquier archivo web ni elude DRM, y su uso debe respetar derechos de autor y términos de cada plataforma.

## Ejecución rápida (Backend, Frontend y LAN)

### Opción A: Entorno local con Python 3.12 (Backend)

```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

> Requiere `FFmpeg` / `FFprobe` disponibles en `PATH` (o configurar `FFMPEG_LOCATION`) y dependencias instaladas en `backend/.venv` desde `requirements.txt`.

### Frontend local con Svelte 5 y Vite (Fases 2 y 3)

```powershell
cd frontend
npm install
npm run dev
```

* Con el backend activo en el puerto `8000`, Vite sirve la interfaz en `http://localhost:5173` (`host: true`) y redirige `/api` y `/health` al backend (`VITE_PROXY_TARGET`, por defecto `http://127.0.0.1:8000`).
* Para probar la aplicación desde otro dispositivo en la misma red local, abre `http://<IP_LOCAL>:5173` en su navegador (permite el puerto TCP `5173` en el perfil de red privada del firewall).

### Capacidades en tiempo real y almacenamiento (Fase 3)

* **Progreso en tiempo real vía SSE:** La cola se suscribe a `GET /api/downloads/events` para recibir el snapshot inicial y eventos `task_update` con porcentaje, bytes descargados/totales, velocidad y ETA sin recargar la página (también funciona desde la LAN a través del proxy de Vite).
* **Cancelación en cola o en ejecución:** Las tareas en estado `queued`, `downloading` o `processing` pueden cancelarse en vivo mediante `POST /api/downloads/{id}/cancel`, deteniendo el proceso de descarga/postprocesado y limpiando su carpeta temporal.
* **Aislamiento temporal/final y limpieza al inicio:** Las descargas activas operan de forma aislada dentro de `storage/temporary/<task_id>/` y promueven atómicamente el archivo y la miniatura a `storage/downloads/` y `storage/thumbnails/` solo al completarse; al arrancar, el worker elimina restos huérfanos en `storage/temporary/` conservando `.gitkeep`.

### Capacidades de Biblioteca y Administración (Fase 4)

* **Historial y biblioteca persistentes en SQLite (`WAL`):** Tareas (`download_tasks`) y archivos (`media_files`) persisten en `storage/database/downloader.db` con migraciones de esquema. Al reiniciar el servidor, las tareas interrumpidas se reconcilian automáticamente sin quedar atascadas.
* **Biblioteca multimedia completa:** Búsqueda, filtro por video/audio, ordenación, paginación, miniaturas locales (`/api/files/{id}/thumbnail`), reproducción en línea con soporte HTTP `Range` (`?inline=true`), descarga directa y borrado seguro con confirmación.
* **Limpieza automática y manual de temporales:** Barrido al inicio, barrido periódico configurable (`TEMP_CLEANUP_INTERVAL_SECONDS` / `TEMP_FILE_MAX_AGE_SECONDS`) y endpoint manual (`POST /api/storage/cleanup`) que protege las descargas activas y los archivos `.gitkeep`.
* **Control de espacio y cuotas:** Panel de métricas por disco y directorio (`GET /api/storage`), cuota máxima administrada opcional (`MAX_STORAGE_MB`), verificación de `MAX_FILESIZE_MB` antes de promover archivos y poda controlada de archivos antiguos (`POST /api/storage/prune`).

### Opción B: Docker Compose

```powershell
docker compose up --build backend
```

### Acceso desde la red local (LAN)

1. Abre únicamente los puertos TCP necesarios (`8000` para el backend y `5173` si usas el servidor de desarrollo Vite) en el perfil de red privada del firewall del servidor (evita exponer los puertos directamente a Internet).
2. Desde otro dispositivo conectado a la misma LAN, comprueba la interfaz y la API usando la IP local del servidor:
   * `http://<IP_LOCAL>:5173` (interfaz Svelte 5)
   * `http://<IP_LOCAL>:8000/health`
   * `http://<IP_LOCAL>:8000/docs`

## Plan de desarrollo por fases

1. **Núcleo backend + red local:** FastAPI, `yt-dlp`, `FFmpeg`, cola con concurrencia limitada y acceso desde otro equipo en la LAN.
2. **Interfaz Svelte 5:** Análisis de enlaces, vista previa (título, miniatura) y selección de formatos.
3. **Descargas en tiempo real:** Worker con progreso por SSE, cancelación y separación de archivos temporales/finales.
4. **Biblioteca y administración:** Historial en SQLite, descarga de archivos, limpieza de temporales y control de espacio.
5. **Ampliación:** Autenticación/PIN si hay múltiples usuarios y Redis/Celery solo si el volumen de tareas lo exige.
