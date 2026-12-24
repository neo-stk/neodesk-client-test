"""burst.py <connections> <at once> <port=mark>...: opens web pages through
several tunnels at the same time and counts the ones that got another
tunnel's page. One line of numbers."""
import collections
import concurrent.futures
import sys
import urllib.request

count, at_once = int(sys.argv[1]), int(sys.argv[2])
targets = [t.split("=") for t in sys.argv[3:]]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def one(n):
    port, mark = targets[n % len(targets)]
    try:
        got = opener.open(f"http://127.0.0.1:{port}/m.txt", timeout=40).read().decode(errors="replace").strip()
    except Exception as error:  # noqa: BLE001
        return f"failed ({type(error).__name__})"
    return "right" if got == mark else "wrong"


with concurrent.futures.ThreadPoolExecutor(at_once) as pool:
    seen = collections.Counter(pool.map(one, range(count)))
print(f"{seen['right']} right, {seen['wrong']} wrong, {count - seen['right'] - seen['wrong']} failed {dict(seen)}")
