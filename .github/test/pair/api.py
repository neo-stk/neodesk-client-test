"""api.py token | login <id> <settings file>: the console's API for the pair
job, as the admin whose password is in /srv/nd/admin. token prints a device
token; login signs the caller's app in, as its own window would."""
import http.cookiejar
import json
import sys
import urllib.request

password = open("/srv/nd/admin").read().strip()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
headers = {"Accept": "application/json", "Content-Type": "application/json"}


def call(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    return json.loads(opener.open(urllib.request.Request(base + path, data, headers, method=method), timeout=20).read() or b"{}")


if sys.argv[1] == "token":
    base = "http://127.0.0.1:3375"
    headers["X-CSRF-Token"] = call(base, "GET", "/api/auth/login-page")["csrf_token"]
    call(base, "POST", "/api/auth/login", {"username": "admin", "password": password})
    boot = call(base, "GET", "/api/console/bootstrap")
    headers["X-CSRF-Token"] = boot.get("csrf_token") or boot.get("csrfToken")
    made = call(base, "POST", "/api/panel/tokens", {"name": "pair"})
    print(made.get("token") or (made.get("data") or {}).get("token") or "")
else:
    answer = call("https://console.lab", "POST", "/api/login", {"username": "admin", "password": password, "id": sys.argv[2], "uuid": "bGFi", "type": "account",
                                                                "autoLogin": True, "deviceInfo": {"os": "linux", "type": "client", "name": "pair"}})
    with open(sys.argv[3], "w") as f:
        f.write(f"[options]\naccess_token = '{answer['access_token']}'\nuser_info = '{{\"name\":\"admin\"}}'\n")
    print("signed in")
