# YouTube API Toolkit

Colección de scripts en Python que usan las APIs de YouTube (Data API v3 y Analytics API) para dos propósitos distintos:

- **[`public-data-collector/`](public-data-collector/)** — Pipeline de recolección de datos públicos de YouTube (canales, videos, miniaturas) construido para un Trabajo de Fin de Máster. Solo usa una API key, sin OAuth.
- **[`channel-analytics/`](channel-analytics/)** — Herramientas de reporte y analítica para canales propios vía YouTube Analytics API (OAuth2), con export a Power BI.

Cada carpeta tiene su propio README con el detalle de uso.

## Stack
- Python 3
- `google-api-python-client`, `google-auth-oauthlib`
- pandas / CSV para almacenamiento

## Nota
Este repo solo contiene código. Las claves de API, credenciales OAuth, tokens y los datos recolectados (CSV, miniaturas) se manejan localmente y nunca se suben.
