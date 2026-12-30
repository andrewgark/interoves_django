#!/usr/bin/env bash
# UltraVDS: watch the Tailscale path to the AWS gateway (ru.interoves.com upstream).
#
# Every run (ts-health-monitor.timer, 30 s) appends one line to $LOG:
#   2026-12-03T14:00:00Z home=hel peer_relay=fra via=DERP(fra) ping_ms=48 http=200 t=0.118 tunnel=- visitor_age=3 fails=0
# home       this node's home DERP region; peer_relay the gateway's
# via        path of a fresh `tailscale ping` (DERP(xxx) or a direct ip:port)
# http/t     GET https://ru.interoves.com/health/live/ through this host's own
#            nginx (loopback), status and seconds: nginx, certificate, tunnel
#            and app. Its User-Agent and X-Interoves-Visitor-Age header tell
#            the app that the VPS is alive and reachable from outside; alerts
#            rely on that (games/ops/health/ru_proxy.py, VPS_USER_AGENT).
# tunnel     only when http fails: the same page past nginx, straight through
#            the tunnel, to tell a broken nginx from a broken tunnel
# visitor_age  seconds since nginx last served a request from outside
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
ACCESS_LOG="${ACCESS_LOG:-/var/log/nginx/access.log}"
SITE="${SITE:-ru.interoves.com}"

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

# The newest request that came from outside: not this check, not the AWS probe.
# tac stops at the first match; the rotated log covers the minutes after midnight.
visitor_age=
seen="$(tac "$ACCESS_LOG" "$ACCESS_LOG.1" 2>/dev/null \
    | awk '$1 !~ /^127\./ && $1 != "::1" && !/interoves-ru-(proxy|vps)-health/ && $4 ~ /^\[/ { print substr($4, 2); exit }')"
if [[ "$seen" =~ ^([0-9]{2})/([A-Z][a-z]{2})/([0-9]{4}):([0-9:]{8})$ ]]; then
    tz="$(date +%z)"  # nginx logs local time
    seen_at="$(date -d "${BASH_REMATCH[1]} ${BASH_REMATCH[2]} ${BASH_REMATCH[3]} ${BASH_REMATCH[4]} $tz" +%s 2>/dev/null)"
    if [[ -n "$seen_at" ]]; then
        visitor_age=$(( $(date +%s) - seen_at ))
        (( visitor_age >= 0 )) || visitor_age=0
    fi
fi

http="$(curl -s -o /dev/null -m "$HTTP_TIMEOUT" --resolve "$SITE:443:127.0.0.1" \
    -A 'interoves-ru-vps-health/1' -H "X-Interoves-Visitor-Age: $visitor_age" \
    -w '%{http_code} %{time_total}' "https://$SITE/health/live/" 2>/dev/null || true)"
code="${http%% *}"
took="${http##* }"
[[ -n "$code" ]] || code=000

tunnel=-
if [[ "$code" != "200" && -n "$gw" ]]; then
    tunnel="$(curl -s -o /dev/null -m "$HTTP_TIMEOUT" -H "Host: $SITE" \
        -w '%{http_code}' "http://$gw/health/live/" 2>/dev/null || true)"
fi

fails="$(cat "$STATE_DIR/fails" 2>/dev/null || echo 0)"
if [[ "$code" == "200" ]]; then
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

echo "$now home=$home peer_relay=$peer_relay via=${via:--} ping_ms=${ping_ms:--} http=$code t=${took:--} tunnel=${tunnel:--} visitor_age=${visitor_age:--} fails=$fails" >> "$LOG"
