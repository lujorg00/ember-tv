#!/usr/bin/env bash
# Live TV in Ember: your Xtream Codes provider's channels and TV guide. Asks for the server, username and password
# (the password isn't shown), checks them with the provider, keeps them only in ~/ember-feed/config.json on the Pi,
# and starts the first download of channels and guide (a few minutes for thousands of channels).
# Run: cd ~/ember-feed-src && git pull -q && bash lucapi/iptv-setup.sh
set -euo pipefail
CFG=~/ember-feed/config.json
cd ~/ember-feed-src

echo "Your provider's Xtream Codes details (the server looks like http://example.com:8080)."
read -rp "Server: " SERVER
read -rp "Username: " XUSER
read -rsp "Password (not shown): " XPASS; echo
SERVER="${SERVER%/}"
case "$SERVER" in http://*|https://*) ;; *) SERVER="http://$SERVER";; esac

# check the login (nothing printed that holds the password)
AUTH=$(curl -s -m 20 --get "$SERVER/player_api.php" --data-urlencode "username=$XUSER" --data-urlencode "password=$XPASS" \
  | python3 -c 'import json,sys
try:
    j=json.load(sys.stdin); u=j.get("user_info",{})
    print("ok" if str(u.get("auth"))=="1" else "no", u.get("status",""), u.get("exp_date") or "", u.get("max_connections") or "")
except Exception: print("bad")' 2>/dev/null || echo "bad")
set -- $AUTH
case "${1:-bad}" in
  ok) echo "Login works (account ${2:-active}, ${4:-?} connection(s) allowed).";;
  no) echo "The provider refused that username or password. Nothing was saved."; exit 1;;
  *)  echo "No answer from that server. Check the address (including the :port). Nothing was saved."; exit 1;;
esac

XSERVER="$SERVER" XU="$XUSER" XP="$XPASS" python3 - "$CFG" <<'PY'
import json, os, sys
p = sys.argv[1]
c = json.load(open(p)) if os.path.exists(p) else {}
x = c.get("xtream") or {}
x.update({"server": os.environ["XSERVER"], "user": os.environ["XU"], "pass": os.environ["XP"]})
c["xtream"] = x
json.dump(c, open(p, "w"), indent=2); os.chmod(p, 0o600)
PY
cp lucapi/ember-feed/feed.py ~/ember-feed/feed.py
sudo systemctl restart ember-feed
sleep 4
curl -s -m 5 -X POST -H "Content-Type: application/json" -d '{}' localhost:8090/live/refresh >/dev/null || true
echo "Saved. Downloading the channels and guide now: this takes a few minutes the first time."
for i in $(seq 1 60); do
  sleep 10
  S=$(curl -s -m 5 localhost:8090/live/status || echo '{}')
  if echo "$S" | python3 -c 'import json,sys; j=json.load(sys.stdin); sys.exit(0 if j.get("refreshed") and not j.get("busy") else 1)' 2>/dev/null; then
    echo "$S" | python3 -c 'import json,sys; j=json.load(sys.stdin); print("Done: %s channels, %s programmes in the guide." % (j["channels"], j["programmes"]))'
    exit 0
  fi
  E=$(echo "$S" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("error",""))' 2>/dev/null || true)
  if [ -n "$E" ]; then echo "The download failed: $E"; exit 1; fi
done
echo "Still downloading (a very big guide). It carries on by itself; check with: curl -s localhost:8090/live/status"
