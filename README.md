# Test harness of the NeoDesk apps

This repository tests builds of [NeoDesk Desktop, Companion and Headless](https://github.com/neo-stk/neodesk-client)
on GitHub's Windows, macOS and Linux runners: installing, updating from released versions, the services, and the
apps against a real NeoDesk server. It holds no source of the apps. What a run needs of it is checked out from
`neo-stk/neodesk-client`.

| Workflow | What it does |
|---|---|
| `rename-e2e.yml` | Every test of the harness. The input `jobs` picks which ones run |
| `windows-service.yml` | The Windows installer, its service, updates that are cut off, and the app's windows |
| `fleet-resources.yml` | For a release: what the console sets up on a computer is applied, goes with an uninstall, stays over an update, and a failed removal is tried again. The data protection rules go and stay with it. On a Linux desktop with a person signed in the service sets it up once its key is approved, and again after a reinstall |
| `security-chip.yml` | For a release: a computer proves its security chip, another chip, a copy and a computer without one are told apart, and "Check now" leaves a verified computer alone |
| `server-allowed.yml` | For a release: the server's audit log gets an entry when an administrator allows the server on a computer or takes that back, and says how it was done |
| `data-protection.yml` | For a release: a data protection policy that blocks a file ending holds on a computer with Desktop, for files the browser uploads and downloads, and the console gets the events |
| `mac-launch.yml` | Downloads a released macOS app as a browser does, installs it and starts it |

The scripts are in `.github/test`.

## Running it

Build the apps in `neodesk-client` first, without publishing, and pass the numbers of those runs:

```sh
gh workflow run rename-e2e.yml -R neo-stk/neodesk-client-test \
  -f desktop_run=<run id> -f companion_run=<run id> -f jobs="windows linux"
```

`fleet-resources.yml` takes a branch, tag or commit of the client and finds its builds itself, and a server of 4.3.8
or newer. The update needs two builds of the same commit. The two Desktop runs differ in `release`, or the second would end the first; with one
platform neither publishes anything:

```sh
for release in false true; do
  gh workflow run neodesk-desktop-release.yml -R neo-stk/neodesk-client --ref main -f platforms=windows-x86_64 -f release=$release
done
for n in 1 2; do gh workflow run neodesk-headless.yml -R neo-stk/neodesk-client --ref main -f version=1.8.1-dev.$n; done
# once all four are done; when main has moved on since, pass the commit they built
gh workflow run fleet-resources.yml -R neo-stk/neodesk-client-test -f client_ref=main -f server_ref=dev
```

`security-chip.yml` finds its builds the same way and needs one of each. It takes a server of 4.3.8 or newer:

```sh
gh workflow run security-chip.yml -R neo-stk/neodesk-client-test -f client_ref=main -f server_ref=dev
```

`server-allowed.yml` needs a build of Desktop for each system and one of the Companion, and a server of 4.3.8 or newer:

```sh
for platform in windows-x86_64 linux-x86_64; do
  gh workflow run neodesk-desktop-release.yml -R neo-stk/neodesk-client --ref main -f platforms=$platform -f release=false
done
gh workflow run neodesk-companion-release.yml -R neo-stk/neodesk-client --ref main -f publish_release=false
# once all three are done
gh workflow run server-allowed.yml -R neo-stk/neodesk-client-test -f client_ref=main -f server_ref=dev
```

`data-protection.yml` needs a build of Desktop for each system, as above without the Companion, and a server of 4.3.8 or newer:

```sh
gh workflow run data-protection.yml -R neo-stk/neodesk-client-test -f client_ref=main -f server_ref=dev
```

Everything here is public, also the logs and artifacts of the runs: no real servers, secrets or customer data.

Until December 2026 this repository also held a copy of the apps' source. It is on the branch
`archive/client-source-copy`.
