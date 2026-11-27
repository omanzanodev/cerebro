#!/bin/bash
# Republica el sitio del Cerebro: export → upload → verificación.
# Uso: bash ~/cerebro/publish-deploy.sh   (Caddy ya está configurado)
set -e
python3 "$HOME/cerebro/publish.py" "$HOME/publish-site"
scp -q "$HOME/publish-site/index.html" "$HOME/publish-site/notes.json" vps-ts:/tmp/
PW=$(grep '^SUDO_PASSWORD=' ~/.hermes/.env | cut -d= -f2- | sed 's/^"//;s/"$//' | tr -d '\r')
printf '%s\n' "$PW" | ssh -o BatchMode=yes vps-ts "sudo -S -p '' sh -c 'cp /tmp/index.html /tmp/notes.json /srv/cerebro-web/ && chown caddy: /srv/cerebro-web/index.html /srv/cerebro-web/notes.json'"
CREDS="omanzano:$(cat ~/.cerebro/publish.pass)"
code=$(curl -s -u "$CREDS" -o /dev/null -w '%{http_code}' https://cerebro.oscarmanzano.com/)
echo "verificación: HTTP $code"
[ "$code" = "200" ] || { echo "ERROR: el sitio no responde 200"; exit 1; }
