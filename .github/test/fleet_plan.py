#!/usr/bin/env python3
"""The jobs of fleet-resources.yml, security-chip.yml, server-allowed.yml and
data-protection.yml, with the builds each one takes: from runs of the client's release workflows at
the commit of CLIENT_REF, or the packages of a published release
(desktop-v1.9.0). An update needs two builds of the commit; a published release
has one, so its update jobs are left out. The kind "windows" takes the Companion's build too, which a
release has under a tag of its own (companion-v1.9.0).

Env: SRC the client's repository; CLIENT_REF; KINDS and ACTIONS what to run;
GH_TOKEN; GITHUB_OUTPUT.
"""
import fnmatch, json, os, subprocess, sys

SRC, REF = os.environ["SRC"], os.environ["CLIENT_REF"]
KINDS, ACTIONS = os.environ["KINDS"].split(), os.environ["ACTIONS"].split()
ARTIFACT = {"msi": "neodesk-windows-installers-x86_64", "exe": "neodesk-windows-installers-x86_64", "headless": "neodesk-headless-windows-x86_64", "deb": "neodesk-headless-linux-x86_64",
            "windows": "neodesk-windows-installers-x86_64", "linux": "neodesk-[0-9]*-x86_64.deb"}
WORKFLOWS = [".github/workflows/neodesk-desktop-release.yml", ".github/workflows/neodesk-headless.yml"]
# Its artifacts have the names of Desktop's
COMPANION = ".github/workflows/neodesk-companion-release.yml"


def api(path):
    return json.loads(subprocess.run(["gh", "api", f"repos/{SRC}/{path}"], check=True, capture_output=True, text=True).stdout)


def builds(sha, workflows):
    """Every artifact name with the runs that have it, oldest first."""
    found = {}
    for run in sorted(api(f"actions/runs?head_sha={sha}&status=success&per_page=100")["workflow_runs"], key=lambda r: r["id"]):
        if run["path"] in workflows and run["event"] != "pull_request":
            for artifact in api(f"actions/runs/{run['id']}/artifacts?per_page=100")["artifacts"]:
                if not artifact["expired"]:
                    found.setdefault(artifact["name"], []).append(str(run["id"]))
    return found


def takes(kind, action):
    """On a Linux server the resources are only set up and go with the package.
    On a Linux desktop it is about who the computer's server is from."""
    if action in ("invite", "installer"):
        return kind == "linux"
    if action in ("uninstall", "update", "retry"):
        return kind != "linux" and (kind != "deb" or action == "uninstall")
    return True


published = REF.startswith("desktop-v")
sha = api(f"commits/{REF}")["sha"]
have = {} if published else builds(sha, WORKFLOWS)
companions = {} if published or "windows" not in KINDS else builds(sha, [COMPANION])
jobs, missing = [], set()
for kind in KINDS:
    runs = [REF] if published else [run for name in have if fnmatch.fnmatch(name, ARTIFACT[kind]) for run in have[name]]
    companion = [REF.replace("desktop", "companion", 1)] if published else companions.get(ARTIFACT[kind], [])
    for action in (a for a in ACTIONS if takes(kind, a)):
        if action == "update" and published:
            print(f"::notice::{kind} update is left out: {REF} is one build, and an update needs two")
        elif len(runs) < (2 if action == "update" else 1):
            missing.add(ARTIFACT[kind])
        elif kind == "windows" and not companion:
            missing.add(f"{ARTIFACT[kind]} of the Companion")
        else:
            # The two newest, the older one first
            pair = runs[-2:] if action == "update" else [runs[-1], ""]
            jobs.append({"kind": kind, "action": action, "old": pair[0], "new": pair[1], "os": "ubuntu-24.04" if kind in ("deb", "linux") else "windows-2022"}
                        | ({"companion": companion[-1]} if kind == "windows" else {}))
if missing or not jobs:
    sys.exit(f"::error::No jobs, or too few builds of {REF} ({sha}) for them: {', '.join(sorted(missing))}. README.md says how to build them; an update takes two.")
for job in jobs:
    print(job)
with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
    f.write(f"matrix={json.dumps(jobs)}\n")
