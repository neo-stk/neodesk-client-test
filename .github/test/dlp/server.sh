#!/bin/bash
# #1464 Data protection file-transfer proof — server side, inside WSL2 Ubuntu on
# the Windows runner. Runs the full NeoDesk stack (the AIO image, console + Go
# signal server in one process) with an nginx TLS front for the API, mints an
# admin login + a rollout token, reads the server key, and writes everything the
# Windows side needs to /mnt/c/t/dlp. Host networking so WSL2's localhost
# forwarding exposes 21116/21117/3375/443 to Windows as 127.0.0.1.
#
#   IMAGE=ghcr.io/neo-stk/neodesk:test-nd1464-dlp GH_TOKEN=... bash server.sh
set -euo pipefail
OUT=/mnt/c/t/dlp; mkdir -p "$OUT"
IMAGE="${IMAGE:?set IMAGE}"
HOST=desk.lab.example

log() { echo "[server] $*"; }

# --- Docker in the WSL2 distro (no Docker Desktop) ---
if ! command -v docker >/dev/null 2>&1; then
  log "installing docker"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq docker.io openssl curl python3 ca-certificates >/dev/null
fi
# systemd is off in this distro; start dockerd by hand.
if ! docker info >/dev/null 2>&1; then
  log "starting dockerd"
  (dockerd >/var/log/dockerd.log 2>&1 &) || true
  for i in $(seq 60); do docker info >/dev/null 2>&1 && break; sleep 1; done
  docker info >/dev/null 2>&1 || { log "dockerd did not start"; tail -20 /var/log/dockerd.log || true; exit 1; }
fi

# --- pull the AIO image (ghcr, private to the org; GH_TOKEN admits it) ---
if [ -n "${GH_TOKEN:-}" ]; then
  echo "$GH_TOKEN" | docker login ghcr.io -u x --password-stdin >/dev/null 2>&1 || true
fi
log "pulling $IMAGE"
docker pull -q "$IMAGE"

# --- lab CA + cert for the API host ---
R=/root/dlp; mkdir -p "$R/px"
openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj "/CN=nd1464 win lab ca" -keyout "$R/px/ca.key" -out "$R/px/ca.crt" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=$HOST" -keyout "$R/px/k.pem" -out "$R/px/c.csr" 2>/dev/null
printf 'subjectAltName=DNS:%s\nbasicConstraints=CA:FALSE\n' "$HOST" > "$R/px/ext"
openssl x509 -req -in "$R/px/c.csr" -CA "$R/px/ca.crt" -CAkey "$R/px/ca.key" -CAcreateserial -days 7 -extfile "$R/px/ext" -out "$R/px/c.pem" 2>/dev/null
chmod 644 "$R"/px/*.pem "$R/px/ca.crt"
cp "$R/px/ca.crt" "$OUT/ca.crt"

# --- admin password ---
PW="Lab-$(head -c 15 /dev/urandom | base64 | tr -d '/+=')x7"
printf '%s' "$PW" > "$OUT/pw"

# --- the AIO stack on host networking (console :3375, ID :21116, relay :21117) ---
docker rm -f nd1464-srv >/dev/null 2>&1 || true
docker run -d --name nd1464-srv --network host \
  -e NODE_ENV=production -e CONSOLE_PORT=3375 -e HOST=0.0.0.0 -e API_HOST=0.0.0.0 -e API_ENABLED=false -e ENCRYPTED_ONLY=1 -e SERVER_BACKEND=neodesk -e RELAY_SERVERS=127.0.0.1 \
  -e HBBS_API_URL=http://127.0.0.1:21121/api -e NEODESK_API_URL=http://127.0.0.1:21121/api -e RUSTDESK_PATH=/opt/neodesk/data -e DATA_DIR=/app/data -e AGENT_BUILD_WORKER=off \
  -e DB_PATH=/opt/neodesk/data/db_v2.sqlite3 -e PUB_KEY_PATH=/opt/neodesk/data/id_ed25519.pub -e API_KEY_PATH=/opt/neodesk/data/.api_key \
  -e DOCKER=true -e NEODESK_DOCKER_LAYOUT=single -e AUTH_DB_PATH=/app/data/auth.db -e TZ=UTC -e NEODESK_COMPANION_AUTO_IMPORT=off -e TRUST_PROXY=1 -e TRUSTED_PROXIES=127.0.0.1 \
  -e INIT_ADMIN_USER=admin -e INIT_ADMIN_PASS="$PW" -e DEFAULT_ADMIN_USERNAME=admin -e DEFAULT_ADMIN_PASSWORD="$PW" -e ADMIN_PASSWORD="$PW" \
  -e LOGIN_RATE_LIMIT_MAX=100000 -e RATE_LIMIT_MAX=1000000 -e PANEL_READ_RATE_LIMIT_MAX=1000000 \
  "$IMAGE" >/dev/null

# --- nginx TLS front for the API/console on 443 ---
cat > "$R/px/n.conf" <<X
map \$http_upgrade \$cu { default upgrade; "" close; }
server { listen 443 ssl; server_name $HOST; ssl_certificate /px/c.pem; ssl_certificate_key /px/k.pem; client_max_body_size 0;
 location / { proxy_pass http://127.0.0.1:3375; proxy_http_version 1.1; proxy_set_header Host \$host; proxy_set_header X-Forwarded-Proto https; proxy_set_header X-Forwarded-For \$remote_addr; proxy_set_header Upgrade \$http_upgrade; proxy_set_header Connection \$cu; proxy_read_timeout 1h; proxy_buffering off; } }
X
docker rm -f nd1464-px >/dev/null 2>&1 || true
docker run -d --name nd1464-px --network host -v "$R/px/n.conf":/etc/nginx/conf.d/default.conf:ro -v "$R/px":/px:ro nginx:alpine >/dev/null

for i in $(seq 300); do curl -sf -o /dev/null --max-time 2 http://127.0.0.1:3375/health && break; sleep .3; done
log "server: $(docker exec nd1464-srv neodesk-server -version 2>/dev/null | head -1 || echo '?')"
curl -sk -o /dev/null -w '[server] https login -> %{http_code}\n' --resolve "$HOST:443:127.0.0.1" "https://$HOST/login"

# --- server public key (for the MSI KEY= property) ---
docker exec nd1464-srv cat /opt/neodesk/data/id_ed25519.pub > "$OUT/key"
log "key $(cat "$OUT/key")"

# --- admin login + a rollout token (for the MSI TOKEN= property) ---
python3 - "$PW" "$OUT" <<'PY'
import sys,json,urllib.request,http.cookiejar
pw,OUT=sys.argv[1],sys.argv[2]
B='http://127.0.0.1:3375'; jar=http.cookiejar.CookieJar()
o=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(m,p,b=None,csrf=None):
    h={'Accept':'application/json'};d=None
    if b is not None: d=json.dumps(b).encode();h['Content-Type']='application/json'
    if csrf:h['X-CSRF-Token']=csrf
    try:r=o.open(urllib.request.Request(B+p,d,h,method=m),timeout=30);return r.status,json.loads(r.read() or b'null')
    except urllib.error.HTTPError as e:return e.code,json.loads(e.read() or b'null')
_,d=call('GET','/api/auth/login-page');csrf=d.get('csrf_token') or d.get('csrfToken')
call('POST','/api/auth/login',{'username':'admin','password':pw},csrf)
_,d=call('GET','/api/console/bootstrap');csrf=d.get('csrf_token') or d.get('csrfToken')
# Open enrolment: the rollout token admits the computer straight away, so its
# device token is valid for the policy API without a separate approval.
print('enrolment mode', call('PUT','/api/settings/enrollment',{'mode':'open','require_approval':False},csrf)[0])
# A rollout token admits many computers to the server (console companion.md).
c,d=call('POST','/api/panel/tokens',{'name':'dlp-rollout','max_uses':10},csrf)
def find(x):
    if isinstance(x,dict):
        if isinstance(x.get('token'),str):return x['token']
        for v in x.values():
            r=find(v)
            if r:return r
    return None
open(OUT+'/token','w').write(find(d) or '')
print('[server] rollout token request',c)
PY
log "wrote SERVER/KEY/API/TOKEN inputs to $OUT"
echo "ready" > "$OUT/server-ready"
