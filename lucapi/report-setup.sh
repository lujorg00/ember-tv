#!/usr/bin/env bash
# "Report a problem" in Ember's player: reports are always saved on the Pi (~/ember-feed/reports). This sends them
# on to a PRIVATE GitHub repo of yours as well, so Claude can read them without you running anything.
#   1. On github.com make a new repository called  ember-reports  and set it to Private.
#   2. Make a token that can only write to that one repo:
#      github.com > Settings > Developer settings > Personal access tokens > Fine-grained tokens > Generate new token
#        Repository access: Only select repositories > ember-reports
#        Permissions > Repository permissions > Contents: Read and write
#   3. Run this and paste the token when asked (it isn't shown, and it's kept only on the Pi).
# Run: cd ~/ember-feed-src && git pull -q && bash lucapi/report-setup.sh
set -euo pipefail
CFG=~/ember-feed/config.json
cd ~/ember-feed-src

read -rp "GitHub repo for the reports [lujorg00/ember-reports]: " REPO
REPO=${REPO:-lujorg00/ember-reports}
read -rsp "The token (not shown): " TOKEN; echo

# check it can see the repo, and that the repo is private
INFO=$(curl -s -m 15 -H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO")
PRIV=$(echo "$INFO" | python3 -c 'import json,sys; j=json.load(sys.stdin); print(j.get("private", "missing"))' 2>/dev/null || echo missing)
case "$PRIV" in
  True) ;;
  False) echo "That repo is public: reports have what you watch in them. Make it Private on GitHub, then run this again."; exit 1;;
  *) echo "The token can't see $REPO. Check the repo name and the token's repository access."; exit 1;;
esac

TOKEN="$TOKEN" python3 - "$CFG" "$REPO" <<'PY'
import json, os, sys
p, repo = sys.argv[1], sys.argv[2]
c = json.load(open(p)) if os.path.exists(p) else {}
c["github"] = {"token": os.environ["TOKEN"], "repo": repo}
json.dump(c, open(p, "w"), indent=2); os.chmod(p, 0o600)
PY
cp lucapi/ember-feed/feed.py ~/ember-feed/feed.py
sudo systemctl restart ember-feed
sleep 4
curl -s -X POST -H "Content-Type: application/json" -d '{"device":"setup","state":{"note":"test report from report-setup.sh"}}' localhost:8090/report >/dev/null
sleep 6
if sudo journalctl -u ember-feed --since "-1 min" --no-pager | grep -q "sent to GitHub"; then
  echo "Done: a test report is in $REPO. From now on, Report a problem in the player sends them there."
else
  echo "Saved, but the test report didn't reach GitHub. Look at: sudo journalctl -u ember-feed -n 20 --no-pager | grep report"
fi
