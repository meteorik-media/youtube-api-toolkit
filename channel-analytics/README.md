# YouTube Channel Analytics

Herramientas en Python para bajar la analítica privada de canales propios de YouTube (vía OAuth2) a CSV, pensadas para alimentar un dashboard de Power BI sin depender de Google Sheets.

## Scripts

| Script | Función |
|---|---|
| `yt_bajar.py` | Autentica un canal por OAuth2 (una identidad/token por canal) y descarga, por video y por día, métricas de la **YouTube Analytics API**: vistas, minutos vistos, duración media, % de retención, likes, comentarios, suscriptores ganados/perdidos, veces agregado a playlist, etc. También guarda metadatos de cada video (`videos_<canal>.csv`): duración, si es Short/Stream/Video, idioma, tags, topics, categoría. Soporta reportes "extra" opcionales (retención por tramos, fuentes de tráfico, países, demografía, dispositivos, términos de búsqueda...), todos reanudables. |
| `yt_reporte.py` | Complementa lo anterior con la **YouTube Reporting API** (reportes en bloque) para obtener impresiones y CTR de miniatura por video y día, algo que la Analytics API no expone directamente. |
| `studio_importar.py` | Utilidad de importación/normalización de exports manuales de YouTube Studio hacia el mismo esquema de CSV. |

## Características de diseño
- **Multi-canal**: cada canal corto (`--canal nombre`) tiene su propio token OAuth y sus propios CSV; una bandera `--esperado <handle>` evita autorizar el canal equivocado por error.
- **Reanudable**: las descargas largas guardan avance y, si se cortan (cuota, conexión), el mismo comando continúa donde se quedó.
- **Versionado de esquema**: si cambian las columnas del CSV de métricas, el script archiva el CSV viejo (`.bak`) y vuelve a descargar con el esquema nuevo, sin perder histórico.
- **Listo para BI**: la estructura de columnas está pensada para "Combinar archivos" en Power Query (una consulta para `videos_*`, otra para `metricas_*`).

## Requisitos
```
pip install google-api-python-client google-auth-oauthlib
```
Credenciales OAuth propias de Google Cloud (`client_secret.json`, no versionado) con acceso a YouTube Analytics API, YouTube Data API v3 y (opcional) YouTube Reporting API.

## Uso típico
```
python yt_bajar.py --canal micanal --esperado mihandle
python yt_bajar.py --canal micanal --actualizar          # refresco semanal
python yt_bajar.py --canal micanal --extras retencion,trafico
python yt_reporte.py --crear-job --canal micanal          # una vez
python yt_reporte.py --descargar --canal micanal          # periódico
```

## Seguridad
`client_secret.json` y `token_<canal>.json` son credenciales personales: nunca se versionan ni se comparten.
