#!/usr/bin/env bash
# UltraVDS: watch the Tailscale path to the AWS gateway (ru.interoves.com upstream).
#
# Every run (ts-health-monitor.timer, 30 s) appends one line to $LOG:
#   2026-12-03T14:00:00Z home=hel peer_relay=fra via=DERP(fra) ping_ms=48 http=200 t=0.118 fails=0
# home       this node's home DERP region; peer_relay the gateway's
# via        path of a fresh `tailscale ping` (DERP(xxx) or a direct ip:port)
# http/t     GET /health/live/ through the tunnel, status and seconds. Its
#            User-Agent tells the app the VPS is alive, so the AWS-side probe
#            can tell a blocked AWS → UltraVDS path from a dark VPS
#            (games/ops/health/ru_proxy.py, VPS_USER_AGENT).
# fails      consecutive failed runs
#
# After $FAILS_TO_ALERT failed runs in a row it can send one Telegram message,
# and one more when the path recovers. api.telegram.org is unreachable from
# UltraVDS (2026-12-03), so it runs without TELEGRAM_BOT_TOKEN and only logs;
# alerts come from AWS instead (games/ops/health/ru_proxy.py).
#
# Install:
#   install -m 755 ts-health-monitor.sh /usr/local/sbin/
#   install -m 644 ts-health-monitor.service ts-health-monitor.timer /etc/systemd/system/
#   install -d -m 700 /etc/interoves
#   printf 'TELEGRAM_BOT_TOKEN=...\nTELEGRAM_CHAT_ID=...\n' > /etc/interoves/ts-health.env
#   chmod 600 /etc/interoves/ts-health.env
#   install -m 644 ts-health-monitor.logrotate /etc/logrotate.d/interoves-ts-health
#   systemctl daemon-reload && systemctl enable --now ts-health-monitor.timer
set -uo pipefail

ENV_FILE="${ENV_FILE:-/etc/interoves/ts-health.env}"
# shellcheck disable=SC1090
[[ -r "$ENV_FILE" ]] && . "$ENV_FILE"

LOG="${LOG:-/var/log/interoves/ts-health.log}"
STATE_DIR="${STATE_DIR:-/run/interoves-ts-health}"
UPSTREAMS="${UPSTREAMS:-/etc/nginx/interoves-upstreams.conf}"
FAILS_TO_ALERT="${FAILS_TO_ALERT:-2}"
HTTP_TIMEOUT="${HTTP_TIMEOUT:-8}"

mkdir -p "$(dirname "$LOG")" "$STATE_DIR"

# The gateway nginx currently proxies to (kept fresh by ts-upstream-sync).
gw="$(awk '$1 == "server" { split($2, a, ":"); print a[1]; exit }' "$UPSTREAMS" 2>/dev/null)"

now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
status_json="$(tailscale status --json 2>/dev/null || echo '{}')"
home="$(jq -r '.Self.Relay // "-"' <<<"$status_json")"
peer_relay="$(jq -r --arg ip "$gw" '[.Peer[]? | select((.TailscaleIPs // []) | index($ip)) | .Relay][0] // "-"' <<<"$status_json")"

# Prints "pong from … via DERP(fra) in 62ms", then "direct connection not
# established" (exit 1) while relayed, so pick the pong line.
ping_out="$(tailscale ping -c 1 --timeout 5s "$gw" 2>&1)"
ping_line="$(grep -m 1 '^pong' <<<"$ping_out" || tail -n 1 <<<"$ping_out")"
via="$(grep -oE 'via [^ ]+' <<<"$ping_line" | head -n 1 | cut -d' ' -f2)"
ping_ms="$(grep -oE 'in [0-9.]+ms' <<<"$ping_line" | grep -oE '[0-9.]+' | head -n 1)"

http="$(curl -s -o /dev/null -m "$HTTP_TIMEOUT" -H 'Host: ru.interoves.com' -A 'interoves-ru-vps-health/1' \
    -w '%{http_code} %{time_total}' "http://$gw/health/live/" 2>/dev/null || true)"
code="${http%% *}"
took="${http##* }"
[[ -n "$code" ]] || code=000

fails="$(cat "$STATE_DIR/fails" 2>/dev/null || echo 0)"
if [[ -n "$gw" && "$code" == "200" ]]; then
    ok=1
else
    ok=0
fi

notify() {
    [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]] || return 0
    curl -s -m 10 -o /dev/null "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
        --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
        --data-urlencode "text=$1" || true
}

if (( ok )); then
    if (( fails >= FAILS_TO_ALERT )); then
        since="$(cat "$STATE_DIR/down_since" 2>/dev/null || echo "$now")"
        secs=$(( $(date -u +%s) - $(date -u -d "$since" +%s) ))
        notify "ru.interoves.com: связь с AWS восстановилась после ~$(( (secs + 59) / 60 )) мин (с $since). Сейчас: home=$home, путь $via, ${ping_ms:-?} мс."
    fi
    fails=0
    rm -f "$STATE_DIR/down_since"
else
    (( fails == 0 )) && echo "$now" > "$STATE_DIR/down_since"
    fails=$(( fails + 1 ))
    if (( fails == FAILS_TO_ALERT )); then
        notify "ru.interoves.com: нет связи с AWS через Tailscale (${fails} проверки подряд). home=$home, peer_relay=$peer_relay, ping: ${ping_line:-нет ответа}, http=$code."
    fi
fi
echo "$fails" > "$STATE_DIR/fails"

echo "$now home=$home peer_relay=$peer_relay via=${via:--} ping_ms=${ping_ms:--} http=$code t=${took:--} fails=$fails" >> "$LOG"
