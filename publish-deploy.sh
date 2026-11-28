#!/bin/bash
# Republica el sitio del Cerebro con Quartz (desde 28-nov-2026).
# Flujo: export notas tag 'publicar' → content/ → quartz build → VPS → check.
# Requiere: ~/quartz (clon con deps instaladas), Caddy ya configurado.
set -e
LOG="$HOME/.cerebro/logs/publish-deploy.log"
mkdir -p "$(dirname "$LOG")"
run() {
  echo "=== $(date '+%F %T') ==="
  python3 "$HOME/cerebro/quartz-export.py"
  (cd "$HOME/quartz" && npx quartz build -o public 2>&1 | grep -E "Emitted|Done|error" || true)
  tar czf /tmp/quartz-public.tar.gz -C "$HOME/quartz/public" .
  scp -q /tmp/quartz-public.tar.gz vps-ts:/tmp/
  PW=$(grep '^SUDO_PASSWORD=' ~/.hermes/.env | cut -d= -f2- | sed 's/^"//;s/"$//' | tr -d '\r')
  printf '%s\n' "$PW" | ssh -o BatchMode=yes vps-ts "sudo -S -p '' sh -c 'rm -rf /srv/cerebro-web/* && tar xzf /tmp/quartz-public.tar.gz -C /srv/cerebro-web/ && chown -R caddy: /srv/cerebro-web'"
  CREDS="omanzano:$(cat ~/.cerebro/publish.pass)"
  code=$(curl -s -u "$CREDS" -o /dev/null -w '%{http_code}' https://cerebro.oscarmanzano.com/)
  echo "verificación: HTTP $code"
  [ "$code" = "200" ] || { echo "ERROR: el sitio no responde 200"; exit 1; }
}
run >> "$LOG" 2>&1 || { tail -5 "$LOG"; exit 1; }
