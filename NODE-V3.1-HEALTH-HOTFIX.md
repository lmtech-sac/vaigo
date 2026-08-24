# VAIGO Route Node V3.1 — Health Hotfix

- `/healthz` agora inclui `ready_reason`.
- Sem `MAPBOX_ACCESS_TOKEN`, retorna HTTP 200 com status `degraded`, `healthy:false`, `mapbox_ready:false` e motivo explícito.
- `/livez` continua sendo o health check recomendado do Render.
