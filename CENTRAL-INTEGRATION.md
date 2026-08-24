# Integração Central ↔ Route Node V3

O Central envia `Authorization: Bearer <CENTRAL_API_SECRET>`.

## Cálculo único

`POST /v1/route/calculate`

Exemplo de corpo:

```json
{
  "request_id": "abc123",
  "start": {"lat": -23.60, "lon": -46.72},
  "end": {"lat": -23.56, "lon": -46.66},
  "profile": "driving",
  "mode": "fastest",
  "depart_at": "now",
  "heading": 92,
  "speed": 8.5,
  "reroute": false,
  "adaptive": true,
  "preferences": {
    "avoid_ferries": false,
    "avoid_tolls": false,
    "avoid_unpaved": false
  },
  "professional_driver": false,
  "local_hour": 12,
  "night_active": false,
  "safety_bias": 68,
  "traffic_bias": 62
}
```

## Pré-cálculo compartilhado

`POST /v1/route/precalculate`

Adicione:

```json
{"modes": ["safest", "fastest", "smart"]}
```

O motor gera o pool pesado uma vez e classifica os modos em cima dele.

## Capacidade

Quando `active_jobs == capacity`, o node retorna HTTP 429:

```json
{"ok": false, "error": "node_capacity_reached", "retryable": true}
```

O Central V90 tenta o próximo servidor automaticamente.
