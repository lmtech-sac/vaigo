# Deploy de 15 Route Nodes

Todos os 15 serviços podem usar o MESMO repositório privado `vaigo-route-node`.

Cada serviço muda apenas:

- `VAIGO_NODE_ID` (01 ... 15)
- `VAIGO_NODE_NAME`
- `VAIGO_NODE_REGION`

Todos compartilham:

- `CENTRAL_API_SECRET` — exatamente o mesmo do Central.
- `MAPBOX_ACCESS_TOKEN`
- `DATABASE_URL` — se os nodes puderem acessar o PostgreSQL compartilhado.
- `REDIS_URL` — quando o cache compartilhado estiver configurado.

Capacidade inicial recomendada neste projeto: `VAIGO_NODE_CAPACITY=4`.

No Admin do Central, cadastre a URL de cada Render individualmente. Exemplo:

- Node 01: `https://vaigo-route-node-01.onrender.com`
- Node 02: `https://vaigo-route-node-02.onrender.com`
- ...
- Node 15: `https://vaigo-route-node-15.onrender.com`

O Central tenta outro node quando recebe 429, timeout ou falha temporária.
