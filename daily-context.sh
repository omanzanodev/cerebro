#!/bin/bash
# Material en bruto del día para que el agente escriba la nota diaria del cerebro.
set -uo pipefail

DB="$HOME/.hermes/state.db"
HOY=$(date '+%Y-%m-%d')

echo "FECHA: $HOY"
echo
echo "== MENSAJES DE ÓSCAR HOY (filtrados) =="
sqlite3 "$DB" "
SELECT DISTINCT t FROM (
  SELECT substr(replace(content, char(10), ' '), 1, 220) AS t
  FROM messages
  WHERE role='user'
    AND timestamp >= strftime('%s','now','start of day')
    AND length(trim(content)) > 3
    AND content NOT LIKE 'RESPUESTA%'
    AND content NOT LIKE '%diff --git%'
    AND content NOT LIKE '%cache/scratch%'
    AND content NOT LIKE 'You''ve reached%'
    AND content NOT LIKE '[IMPORTANT%'
    AND content NOT LIKE '[ASYNC DELEGATION%'
    AND content NOT LIKE '[SYSTEM%'
    AND content NOT LIKE '[OUT-OF-BAND%'
    AND content NOT LIKE '%gateway hermes caido%'
    AND content NOT LIKE '%audio file attachment%'
  ORDER BY timestamp ASC
  LIMIT 80
);" 2>/dev/null | sed '/^\s*$/d' \
  | sed -E 's/(password|contraseña|token|secret|api[_ -]?key)[=:][[:space:]]*[^ ,;)]*/\1=***REDACTADO***/Ig' \
  | sed 's/^/· /'

echo
echo "== NOTAS TOCADAS HOY EN EL CEREBRO =="
find "$HOME/second-brain" -name "*.md" -newermt "$HOY 00:00" 2>/dev/null | sed "s|$HOME/second-brain/||" | head -20

echo
echo "== CRONS EJECUTADOS HOY (últimos) =="
sqlite3 "$HOME/.hermes/cron/executions.db" "
SELECT status || ' | ' || substr(started_at,12,5) || ' | ' || job_id || coalesce(' | ' || substr(replace(error, char(10),' '),1,100), '')
FROM executions
WHERE date(started_at) = '$HOY'
ORDER BY started_at DESC LIMIT 15;" 2>/dev/null
echo "-- resumen por estado --"
sqlite3 "$HOME/.hermes/cron/executions.db" "
SELECT status || ': ' || count(*) FROM executions WHERE date(started_at) = '$HOY' GROUP BY status;" 2>/dev/null

echo
echo "== ESTADO ACTUAL DEL CEREBRO =="
TOKEN=$(cat "$HOME/.cerebro/token" 2>/dev/null)
curl -s --max-time 5 -H "X-Token: $TOKEN" http://127.0.0.1:8808/api/stats 2>/dev/null
echo
