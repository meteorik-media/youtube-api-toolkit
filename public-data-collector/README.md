# YouTube Public Data Collector

Pipeline en Python para descubrir canales de YouTube por nicho y recolectar datos públicos (metadatos de canal, videos y miniaturas) a gran escala, usando únicamente la **YouTube Data API v3** con una API key (sin OAuth). Construido como base de datos para un trabajo de investigación (TFM) sobre predicción de desempeño de videos.

## Scripts

| Script | Función |
|---|---|
| `tfm_descubrir.py` | Descubre canales candidatos vía `search.list` (por palabra clave, por categoría oficial de YouTube, o a partir de videos recientes), los mide (`channels.list`) y permite marcar automáticamente N canales por nicho según filtros de actividad/tamaño/idioma. Genera `candidatos.csv`, que se puede curar a mano antes de exportar la lista final (`canales_semilla.csv`). |
| `tfm_recolectar.py` | A partir de la lista de canales semilla, descarga sus videos (metadatos extendidos: duración, definición, subtítulos, licencia, topics, etc.) usando solo endpoints de 1 unidad de cuota (`playlistItems`, `videos.list`, `channels.list`). Incluye un modo "panel" para capturar series de tiempo de vistas/likes/comentarios en videos recientes (ventana de 30 días). |
| `tfm_miniaturas.py` | Descarga las miniaturas de los videos capturados (sin costo de cuota), con control de calidad/peso. |

## Características de diseño
- **Cuota-consciente**: cada acción reporta cuánta cuota consumió; los pasos caros (`search.list`, 100 unidades) se pueden limitar por corrida (`--max-busquedas`, `--tope`).
- **Reanudable e incremental**: todo se guarda en CSV que *crecen* (nunca se reescriben) más un `estado.json` que recuerda el progreso, así una corrida cortada por límite de cuota continúa al día siguiente sin repetir trabajo ni gastar cuota de más.
- **Deduplicación**: canales que aparecen en varias búsquedas se funden en un solo registro; solo se miden una vez.

## Requisitos
```
pip install google-api-python-client
```
Variable de entorno `YT_API_KEY` (o un archivo local `api_key.txt`, no versionado) con una API key de Google Cloud restringida a "YouTube Data API v3".

## Uso típico
```
python tfm_descubrir.py --buscar --nichos gaming --max-busquedas 5
python tfm_descubrir.py --enriquecer
python tfm_descubrir.py --auto 30
python tfm_descubrir.py --exportar
python tfm_recolectar.py --semilla canales_semilla.csv
python tfm_recolectar.py --panel     # correr periódicamente
python tfm_miniaturas.py
```

## Nota ética / de cumplimiento
Solo se recolectan datos públicos ya expuestos por la propia API de YouTube (sin scraping del sitio web). Las miniaturas se usan únicamente para extraer variables en local y no se redistribuyen.
