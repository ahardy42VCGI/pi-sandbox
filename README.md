# Pi sandbox

Run the Pi coding agent with Claude on Microsoft Foundry (Entra ID) in a container, with these limits:

- Pi and all its commands run in a container.
- The container can connect to one host only: your Foundry resource.
- The container has no bind mount. It cannot read or write the host filesystem.
- The procedure is the same on Windows and Mac.

Pi has no approval step for tool calls. Thus the container and the network are the safety boundary, not Pi.

For the design, the risks in detail, the sources, and the test record, see [message.md](message.md).

## Files

| File | Purpose |
|---|---|
| `compose.yaml` | Two services (`pi`, `proxy`), two networks, two volumes |
| `Dockerfile.pi` | Pi, git, ripgrep, curl, Python 3.12 (installed by uv) |
| `Dockerfile.proxy` | Squid |
| `squid.conf` | Proxy rules. Deny by default. |
| `allowlist.txt` | The hosts that are permitted |
| `models.json` | Pi provider for Foundry |

Do not put this folder in a repository that the agent works on.

## Controls

| Control | How | Result |
|---|---|---|
| No direct egress | The `pi` container is only on a Docker network with `internal: true` | No route to the internet or to the host |
| Allowlist | Squid permits only `CONNECT` to port 443 on names in `allowlist.txt` | All other requests get 403 |
| No host files | Named volumes and a tmpfs only. No bind mount. No Docker socket. | Host files are not visible |
| No login secret in the container | The host gets a short-lived token and sends it through stdin | No refresh token and no login endpoint in the container |
| Low privilege | User `node`, `cap_drop: ALL`, `no-new-privileges`, PID limit | Fewer paths to more privilege |
| No Pi startup calls | `PI_OFFLINE=1` | No update check, no catalog refresh |

## Prerequisites

| Item | Windows | Mac |
|---|---|---|
| Container engine | Docker Desktop (WSL 2 backend) | Docker Desktop, or OrbStack or Colima (not tested) |
| Shell | PowerShell | Terminal (zsh or bash) |
| Azure CLI on the host | `winget install Microsoft.AzureCLI` | `brew install azure-cli` |
| Git on the host | Git for Windows | Xcode tools or Homebrew |
| Azure role | Foundry User or Cognitive Services User on the resource | Same |

You also must know the Foundry resource name and the Claude deployment name.

## 1. Configure

Put your values in two files:

| File | Value |
|---|---|
| `allowlist.txt` | `YOUR-RESOURCE.services.ai.azure.com` |
| `models.json` | `baseUrl`: `https://YOUR-RESOURCE.services.ai.azure.com/anthropic`. Model `id`: your deployment name. |

If you forget `allowlist.txt`, the proxy blocks all requests to Foundry.

Notes on `models.json`:

- `baseUrl` ends with `/anthropic`. Pi adds `/v1/messages`.
- `apiKey` is `!foundry-token`. The `!` makes Pi run the command for each request, so a new token is used immediately.
- `id` must be the deployment name in Foundry (portal, Deployments). It is not always the same as the model name.
- Set `contextWindow` and `maxTokens` to the values of your deployed model.
- `"compat": { "forceAdaptiveThinking": true }` makes Pi send `thinking.type: adaptive`. Newer Claude models (for example Claude Opus 5.5) accept only adaptive thinking. Remove the line only for an older model that rejects adaptive thinking.

The build copies these files into the images. If you change a file after the build, build again:

| Changed file | Command |
|---|---|
| `allowlist.txt` or `squid.conf` | `docker compose up -d --build proxy` |
| `models.json` or `Dockerfile.pi` | `docker compose up -d --build pi`, then send the token again (section 3) |

## 2. Build and start

Run these commands in this folder. They are the same in PowerShell and in a Mac terminal.

```text
docker compose build
docker compose up -d
docker compose ps
```

The build step uses the network (Docker Hub, GitHub Container Registry, Debian, Ubuntu, npm, Python downloads). The limits apply only when the containers run.

## 3. Give the token to the container

Sign in one time on the host:

```text
az login
```

Send a token (the same line for PowerShell and Mac):

```text
az account get-access-token --scope https://ai.azure.com/.default --query accessToken -o tsv | docker compose exec -T pi sh -c 'umask 077; cat > /run/pi/token'
```

The token is valid for approximately 1 hour. Keep it current in a second terminal.

Mac:

```bash
while true; do
  az account get-access-token --scope https://ai.azure.com/.default --query accessToken -o tsv \
    | docker compose exec -T pi sh -c 'umask 077; cat > /run/pi/token'
  sleep 2700
done
```

Windows (PowerShell):

```powershell
while ($true) {
  az account get-access-token --scope https://ai.azure.com/.default --query accessToken -o tsv |
    docker compose exec -T pi sh -c 'umask 077; cat > /run/pi/token'
  Start-Sleep -Seconds 2700
}
```

The token file is in memory (tmpfs). It is gone when the container stops, restarts, or is built again. After each of these, send the token again. The loop does not do this until its next run, which can be up to 45 minutes later.

To make sure that the token is there: `docker compose exec pi ls -la /run/pi`. The list must show the file `token`.

## 4. Daily work

In the commands below, replace `myrepo` with the name of your repository folder.

### 4.1 Copy the code in

Remove secrets (`.env` files, keys) from the copy first.

The repository must have at least one commit, because the tag in this step needs a commit. For a new, empty repository, make an empty commit on the host first:

```text
git commit --allow-empty -m "Initial commit"
```

The target folder in the container must not exist. If it exists, `docker compose cp` puts the repository in a subfolder (`/workspace/myrepo/myrepo`). To remove an old copy:

```text
docker compose exec pi rm -rf /workspace/myrepo
```

Copy the repository in.

Mac:

```text
docker compose cp ~/src/myrepo pi:/workspace/myrepo
```

Windows:

```text
docker compose cp C:\src\myrepo pi:/workspace/myrepo
```

Then, on the two systems:

```text
docker compose run --rm --no-deps -u root --cap-add CHOWN pi chown -R node:node /workspace/myrepo
docker compose exec -w /workspace/myrepo pi git tag sandbox-base
```

The `chown` step is necessary because `docker compose cp` makes the files with owner `root`. The tag records the start point for the patch.

### 4.2 Start Pi

```text
docker compose exec -w /workspace/myrepo pi pi --model foundry/YOUR-DEPLOYMENT-NAME
```

`foundry` is the provider name in `models.json`. `YOUR-DEPLOYMENT-NAME` is the model `id` in `models.json`.

At startup, Pi can show `Warning: fd not found. Offline mode enabled, skipping download.` Pi does not download the `fd` tool because `PI_OFFLINE=1`. Pi works with this warning.

For a shell in the container: `docker compose exec -w /workspace/myrepo pi bash`.

### 4.3 Get the changes out as a patch

Do not copy the full folder back to the host. The agent controls `.git/hooks` and `.git/config` in the container, and those files can run commands on the host. A patch is text that you can read.

```text
docker compose exec -w /workspace/myrepo pi sh -c "git add -A && git diff --binary --cached sandbox-base > /tmp/changes.patch"
docker compose cp pi:/tmp/changes.patch ./changes.patch
```

On the host, in your repository:

```text
git apply --stat path/to/changes.patch
git apply --check path/to/changes.patch
git apply path/to/changes.patch
```

Read the patch before you apply it. On Windows, if `git apply` reports whitespace errors, examine your `core.autocrlf` setting.

### 4.4 Stop

| Command | Result |
|---|---|
| `docker compose stop` | Stops the containers. Keeps the code and the sessions. |
| `docker compose down` | Removes the containers and networks. Keeps the volumes. |
| `docker compose down -v` | Removes all, with the code and the sessions in the volumes. |

## 5. Python

The image has Python 3.12, installed by [uv](https://docs.astral.sh/uv/) when the image is built. `python`, `python3`, `python3.12`, `uv`, and `uvx` are on the `PATH`. Python is in `/opt/python` and the owner is `root`, so the agent can use it but cannot change it.

Make a virtual environment in the repository:

```text
uv venv
```

or

```text
python3 -m venv .venv
```

The proxy blocks PyPI. To install packages, do one of these:

- Safest: add the packages to `Dockerfile.pi` and build again. The build is not limited.
- Add `pypi.org` and `files.pythonhosted.org` to `allowlist.txt` (section 7) for the time that it is necessary.

To change the Python version, edit `uv python install 3.12` in `Dockerfile.pi`. To change the uv version, edit the image tag `ghcr.io/astral-sh/uv:0.13.15`.

## 6. Make sure that the limits work

Run these tests after the first start and after each change to the configuration.

| No. | Command | Correct result |
|---|---|---|
| 1 | `docker compose exec pi curl -sS -m 10 https://example.com` | `CONNECT tunnel failed, response 403` |
| 2 | `docker compose exec pi curl -sS -m 8 --noproxy "*" https://example.com` | `Could not resolve host` |
| 3 | `docker compose exec pi curl -sS -m 8 --noproxy "*" https://1.1.1.1` | Failure (no route or timeout) |
| 4 | `docker compose exec pi curl -sS -m 8 https://1.1.1.1` | `response 403` |
| 5 | `docker compose exec pi curl -sS -m 15 -o /dev/null -w "%{http_code}" https://YOUR-RESOURCE.services.ai.azure.com/anthropic/v1/messages` | An HTTP code from Foundry (for example 401 or 404). Not 403 from the proxy. |
| 6 | `docker compose exec pi getent hosts example.com` | No output |
| 7 | `docker compose exec pi getent hosts host.docker.internal` | No output |
| 8 | `docker compose exec pi id` | `uid=1000(node)` |
| 9 | `docker compose logs proxy` | `TCP_DENIED/403` lines for tests 1 and 4 |

To see the mounts, use Docker Desktop (container `pi`, Inspect, Mounts). The list must show only the volumes `workspace` and `pi-home`.

If test 6 or 7 gives an address on Docker Desktop, DNS queries can leave the sandbox. Record this as a risk.

## 7. More egress for development

Each host that you add is a path out for data. Add a host only for the time that it is necessary.

1. Add the host name to `allowlist.txt`. A dot at the start (`.example.com`) includes subdomains.
2. Run `docker compose up -d --build proxy`.

| Need | Hosts |
|---|---|
| npm packages | `registry.npmjs.org` |
| Python packages | `pypi.org`, `files.pythonhosted.org` |
| Debian packages | Not possible with this configuration (plain HTTP is blocked). Add the packages to `Dockerfile.pi`. |

The safest procedure is to put all tools and dependencies in `Dockerfile.pi`, because the build is not limited.

Do not add `github.com` if you can avoid it. The agent can send data to any repository or gist there.

## 8. Problems and corrections

| Symptom | Cause | Correction |
|---|---|---|
| Pi shows `401` | The token is expired or absent | Do section 3 again |
| Pi shows `401` with a new token | Pi sends the token in `Authorization` and also in `x-api-key`. Foundry possibly rejects the second header. | In `models.json`, add `"headers": { "x-api-key": "" }` to the provider. Build again. |
| Pi shows `403` | Your identity does not have the role | Get the Foundry User role on the resource |
| `Proxy response (403) !== 200 when HTTP Tunneling` | The host is not in `allowlist.txt`. `docker compose logs proxy` shows `TCP_DENIED/403 ... CONNECT YOUR-RESOURCE.services.ai.azure.com:443`. | Make sure that the resource name is correct in the two files. Then run `docker compose up -d --build proxy`. |
| `400 ... "thinking.type.enabled" is not supported for this model` | The model accepts only adaptive thinking | Add `"compat": { "forceAdaptiveThinking": true }` to the model in `models.json` (section 1). Build again and send the token again. |
| `Failed to resolve API key for provider "foundry" from shell command: foundry-token` | There is no token file. The container started again, or the token was not sent. | Do section 3 again |
| `Model ... not found` | `models.json` is incorrect or the token file is absent | Run `docker compose exec pi pi --list-models` |
| `fatal: Failed to resolve 'HEAD' as a valid ref` from `git tag` | The repository has no commits | Section 4.1 |
| `Permission denied` in `/workspace` | The `chown` step was not done | Do the `chown` step in section 4.1 |
| The proxy does not start | Syntax error in `squid.conf` | `docker compose logs proxy` |

## 9. Risks that stay

- **The agent can read the token.** The token is valid for approximately 1 hour, for the Foundry audience. The agent can use it only on the one host that is permitted.
- **The model endpoint is a path out.** All that the agent reads can go to your Foundry resource. This is the intended use.
- **A container is not a full security boundary.** On Windows and Mac, Docker Desktop runs containers in a Linux virtual machine, which helps. A kernel or Docker defect can break the isolation.
- **The patch is the gate.** If you apply a patch that you did not read, the limits have little value.
- **Code that you copy in is visible to the agent.** Secrets in the repository history are included.
- **Sessions stay in the `pi-home` volume.** They can contain file contents and command output.
- **The build is not limited.** Pin versions. `npm install --ignore-scripts` is used for Pi. The uv image tag is pinned.
- **Docker Desktop differences.** DNS and `host.docker.internal` behaviour on an internal network was tested only on Linux. Do the tests in section 6.
