# Cerebro 🧠

Cerebro de segundo uso personal: app web propia (Python stdlib, **cero dependencias**) compatible con vaults de formato Obsidian (markdown + wikilinks), con índice FTS5, búsqueda híbrida (exacta + semántica vía embeddings), historial git automático y **API tokenizada para agentes**.

## Qué tiene

- **UI web** (`ui/app.html`): notas, carpetas, etiquetas, editor, grafo, historial/restaurar, preguntar al cerebro (LLM).
- **API** en `127.0.0.1:8808` con token: search, note, save, capture, graph, tags, scan, history, ask…
- **Búsqueda federada** de solo lectura: `/api/federated` hace fan-out a otros cerebros (peers).
- Markdown con **wikilinks navegables**, backlinks y grafo.
- Destilación (inbox → conceptos evergreen), ingesta de sesiones, notas de voz → Whisper.
- Watcher que indexa cambios externos cada 3 s; commits automáticos del vault.

## Clonar y desplegar (cualquier máquina con Python 3.9+)

```bash
git clone <este-repo> ~/cerebro
mkdir -p ~/.cerebro
head -c 32 /dev/urandom | shasum -a 256 | cut -c1-32 > ~/.cerebro/token  # token propio
chmod 600 ~/.cerebro/token

# apuntar a tu vault (formato Obsidian o markdown plano):
CEREBRO_VAULTS=~/second-brain python3 ~/cerebro/cerebro.py
# → http://127.0.0.1:8808 (pega el token en el login)
```

Para otros agentes: añade tokens en `~/.cerebro/tokens.json` (`{"sara": "...", "cron": "..."}`, permisos 600).

## Interconectar cerebros (federación)

1. En el cerebro *consultante*, crea `~/.cerebro/peers.json` (permisos 600):

```json
[{"name": "mi-otro-cerebro", "url": "https://TU-CEREBRO.tu-tailnet.ts.net:8443", "token": "<token-del-par>"}]
```

2. Expón el cerebro *consultado* en tu red privada (ej. Tailscale):

```bash
tailscale serve --bg --https 8443 http://127.0.0.1:8808
```

3. `GET /api/federated?q=…` devuelve resultados locales + de cada peer (máx. 10 por peer, timeout 4 s, degradación silenciosa). La UI lo activa con el checkbox **fed**.

La federación es **solo lectura**: escribir/editar sigue siendo local por diseño.

## Servicio (macOS)

```bash
launchctl kickstart -k gui/$(id -u)/com.oscar.cerebro   # reiniciar
```

Logs en `~/.cerebro/logs/`. Tests: `python3 -m unittest test_cerebro.py`.

## Seguro

- API y UI exigen token (header `X-Token`, `Authorization: Bearer` o cookie).
- No exponer con funnel; solo tailnet/localhost.
- Los ficheros de credenciales (`~/.cerebro/token`, `tokens.json`, `peers.json`) viven FUERA del repo.

Demo pública del motor en producción: [cerebro.oscarmanzano.com](https://cerebro.oscarmanzano.com) · Licencia: MIT.
