#!/usr/bin/env bash
# Ember on the iPhone, away from home: lucapi through your Cloudflare tunnel, locked with a key.
#   1. makes the key (kept in ~/ember-feed/config.json, "api_key"), if there isn't one yet
#   2. puts ember-feed on the tunnel (ember.lucamedia.org unless you say otherwise)
#   3. checks it answers from outside, then shows a code: scan it with the iPhone's camera to set Ember up
# At home (on the Wi-Fi) nothing needs the key; through the tunnel every request does.
# Run: cd ~/ember-feed-src && git pull -q && bash lucapi/phone-setup.sh     (safe to run again)
set -euo pipefail
IP=$(hostname -I | awk '{print $1}')
CFG=~/ember-feed/config.json
cd ~/ember-feed-src

# 1. the key
KEY=$(python3 - "$CFG" <<'PY'
import json, os, secrets, sys
p = sys.argv[1]
c = json.load(open(p)) if os.path.exists(p) else {}
if not c.get("api_key"):
    c["api_key"] = secrets.token_urlsafe(24)
    json.dump(c, open(p, "w"), indent=2)
    os.chmod(p, 0o600)
    print("NEW:" + c["api_key"])
else:
    print(c["api_key"])
PY
)
case "$KEY" in NEW:*) KEY=${KEY#NEW:}; echo "Made a new key."; NEWKEY=1;; *) NEWKEY="";; esac
cp lucapi/ember-feed/feed.py ~/ember-feed/feed.py
sudo systemctl restart ember-feed
sleep 3

# 2. the tunnel
read -rp "Address for Ember away from home [ember.lucamedia.org]: " HOST
HOST=${HOST:-ember.lucamedia.org}
CF=""
for f in /etc/cloudflared/config.yml ~/.cloudflared/config.yml; do [ -f "$f" ] && CF=$f && break; done
if [ -n "$CF" ] && grep -q "ingress:" "$CF"; then
  if grep -q "hostname: *$HOST" "$CF"; then
    echo "$HOST is already in $CF."
  else
    echo "Adding $HOST to the tunnel ($CF)..."
    sudo cp "$CF" "$CF.bak-$(date +%s)"
    sudo python3 - "$CF" "$HOST" <<'PY'
import sys
p, host = sys.argv[1], sys.argv[2]
lines = open(p).read().splitlines()
out, done = [], False
for i, l in enumerate(lines):
    # the new rule goes before the catch-all at the end ("- service: http_status:404")
    if not done and l.strip().startswith("- service:") and "http_status" in l:
        ind = l[:len(l) - len(l.lstrip())]
        out += [f"{ind}- hostname: {host}", f"{ind}  service: http://localhost:8090"]
        done = True
    out.append(l)
if not done:
    raise SystemExit("couldn't find the catch-all rule in " + p)
open(p, "w").write("\n".join(out) + "\n")
PY
    TUN=$(sudo grep -E "^tunnel:" "$CF" | awk '{print $2}')
    [ -n "$TUN" ] && sudo cloudflared tunnel route dns "$TUN" "$HOST" 2>&1 | tail -1 || true
    sudo systemctl restart cloudflared
    sleep 5
  fi
else
  cat <<TXT

Your tunnel is managed on Cloudflare's website, so add Ember there (one time):
  1. dash.cloudflare.com > Zero Trust > Networks > Tunnels > your tunnel > Edit > Public Hostname > Add a public hostname
  2. Subdomain: ${HOST%%.*}    Domain: ${HOST#*.}
     Service: HTTP    URL: localhost:8090
  3. Save.
TXT
  read -rp "Press Enter once it's saved... "
fi

# 3. check it from outside, with and without the key
echo "Checking https://$HOST ..."
OK=""
for i in $(seq 1 12); do
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 10 -H "X-Ember-Key: $KEY" "https://$HOST/settings/shared" || true)
  [ "$CODE" = 200 ] && OK=1 && break
  sleep 5
done
if [ -z "$OK" ]; then
  echo "https://$HOST isn't answering yet (last answer: ${CODE:-none}). Give the tunnel a minute and run this again."
  exit 1
fi
LOCKED=$(curl -s -o /dev/null -w '%{http_code}' -m 10 "https://$HOST/settings/shared" || true)
[ "$LOCKED" = 401 ] && echo "Works, and it's locked without the key." || echo "Works. (Without the key it answered $LOCKED - tell Claude.)"

# 4. the code for the iPhone
command -v qrencode >/dev/null || { echo "Installing qrencode..."; sudo apt-get install -y -qq qrencode >/dev/null; }
LINK="ember://setup?remote=https://$HOST&key=$KEY&home=http://$IP:8090"
echo
echo "Install Ember on the iPhone first, then scan this with the iPhone's camera and tap the link (it opens Ember):"
qrencode -t ansiutf8 -m 2 "$LINK"
echo "The code holds your key: don't post a photo of it."
[ -n "$NEWKEY" ] && echo "(The key is new. Ember PC and the TVs don't need it at home.)"
