#!/usr/bin/env python3
"""The jobs of fleet-resources.yml and security-chip.yml, with the builds each
one takes: from runs of the client's release workflows at the commit of
CLIENT_REF, or the packages of a published release (desktop-v1.9.0). An update
needs two builds of the commit; a published release has one, so its update jobs
are left out.

Env: SRC the client's repository; CLIENT_REF; KINDS and ACTIONS what to run;
GH_TOKEN; GITHUB_OUTPUT.
"""
import json, os, subprocess, sys

SRC, REF = os.environ["SRC"], os.environ["CLIENT_REF"]
KINDS, ACTIONS = os.environ["KINDS"].split(), os.environ["ACTIONS"].split()
ARTIFACT = {"msi": "neodesk-windows-installers-x86_64", "exe": "neodesk-windows-installers-x86_64", "headless": "neodesk-headless-windows-x86_64", "deb": "neodesk-headless-linux-x86_64"}
WORKFLOWS = [".github/workflows/neodesk-desktop-release.yml", ".github/workflows/neodesk-headless.yml"]


def api(path):
    return json.loads(subprocess.run(["gh", "api", f"repos/{SRC}/{path}"], check=True, capture_output=True, text=True).stdout)


def builds(sha):
    """Every artifact name with the runs that have it, oldest first."""
    found = {}
    for run in sorted(api(f"actions/runs?head_sha={sha}&status=success&per_page=100")["workflow_runs"], key=lambda r: r["id"]):
        if run["path"] in WORKFLOWS and run["event"] != "pull_request":
            for artifact in api(f"actions/runs/{run['id']}/artifacts?per_page=100")["artifacts"]:
                if not artifact["expired"]:
                    found.setdefault(artifact["name"], []).append(str(run["id"]))
    return found


published = REF.startswith("desktop-v")
sha = api(f"commits/{REF}")["sha"]
have = {} if published else builds(sha)
jobs, missing = [], set()
for kind in KINDS:
    runs = [REF] if published else have.get(ARTIFACT[kind], [])
    # On Linux the resources are only set up and go with the package
    for action in (a for a in ACTIONS if kind != "deb" or a not in ("update", "retry")):
        if action == "update" and published:
            print(f"::notice::{kind} update is left out: {REF} is one build, and an update needs two")
        elif len(runs) < (2 if action == "update" else 1):
            missing.add(ARTIFACT[kind])
        else:
            # The two newest, the older one first
            pair = runs[-2:] if action == "update" else [runs[-1], ""]
            jobs.append({"kind": kind, "action": action, "old": pair[0], "new": pair[1], "os": "ubuntu-24.04" if kind == "deb" else "windows-2022"})
if missing or not jobs:
    sys.exit(f"::error::No jobs, or too few builds of {REF} ({sha}) for them: {', '.join(sorted(missing))}. README.md says how to build them; an update takes two.")
for job in jobs:
    print(job)
with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
    f.write(f"matrix={json.dumps(jobs)}\n")
