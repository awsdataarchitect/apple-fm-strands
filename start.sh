#!/usr/bin/env bash
# Starts fm serve on :1976 and the proxy on :1977 if they are not already up. Point agents at 1977.
D="$(cd "$(dirname "$0")" && pwd)"
up() { curl -fs -m 3 "http://127.0.0.1:$1/health" >/dev/null; }
up 1976 || { nohup fm serve --host 127.0.0.1 --port 1976 > "$D/serve.log" 2>&1 < /dev/null & sleep 4; }
up 1977 || { (cd "$D" && nohup python3 -I proxy.py > "$D/proxy.log" 2>&1 < /dev/null &); sleep 2; }
up 1976 && echo "fm serve :1976 OK" || echo "fm serve :1976 DOWN"
up 1977 && echo "proxy    :1977 OK" || echo "proxy    :1977 DOWN"
