#!/bin/bash
# Watchdog de Cerebro — silencioso si todo va bien; avisa solo si hay problema.
# Si el servicio está caído, intenta relanzarlo una vez antes de alarmar.
HEALTH="http://127.0.0.1:8808/health"

if curl -sf -m 5 "$HEALTH" >/dev/null 2>&1; then
  exit 0
fi

launchctl kickstart -k "gui/$(id -u)/com.oscar.cerebro" 2>/dev/null
sleep 6

if curl -sf -m 5 "$HEALTH" >/dev/null 2>&1; then
  echo "⚠️ Cerebro estaba caído y lo he relanzado automáticamente ($(date '+%H:%M')). Verifica que responde en la tailnet."
else
  echo "🚨 CEREBRO CAÍDO y el relanzamiento automático ha fallado. Revisa ~/.cerebro/logs/cerebro.log y prueba: launchctl kickstart -k gui/\$(id -u)/com.oscar.cerebro"
fi
