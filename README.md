# Test harness of the NeoDesk apps

This repository tests builds of [NeoDesk Desktop, Companion and Headless](https://github.com/neo-stk/neodesk-client)
on GitHub's Windows, macOS and Linux runners: installing, updating from released versions, the services, and the
apps against a real NeoDesk server. It holds no source of the apps. What a run needs of it is checked out from
`neo-stk/neodesk-client`.

| Workflow | What it does |
|---|---|
| `rename-e2e.yml` | Every test of the harness. The input `jobs` picks which ones run |
| `windows-service.yml` | The Windows installer, its service, updates that are cut off, and the app's windows |
| `mac-launch.yml` | Downloads a released macOS app as a browser does, installs it and starts it |

The scripts are in `.github/test`.

## Running it

Build the apps in `neodesk-client` first, without publishing, and pass the numbers of those runs:

```sh
gh workflow run rename-e2e.yml -R neo-stk/neodesk-client-test \
  -f desktop_run=<run id> -f companion_run=<run id> -f jobs="windows linux"
```

Everything here is public, also the logs and artifacts of the runs: no real servers, secrets or customer data.

Until December 2026 this repository also held a copy of the apps' source. It is on the branch
`archive/client-source-copy`.
