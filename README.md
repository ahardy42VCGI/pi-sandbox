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
| `allowlist.example.txt` | Example of the hosts that are permitted. Your copy, `allowlist.txt`, is not committed. |
| `models.example.json` | Example Pi provider for Foundry. Your copy, `models.json`, is not committed. |
| `sandbox.py`, `sandbox.py.lock` | The tool that moves a repository in and out (section 4.5) |
| `sandbox.example.yaml` | Example configuration for the tool. Your copy, `sandbox.yaml`, is not committed. |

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
| uv on the host (for the tool, section 4.5) | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/0.13.15/install.ps1 \| iex"` | `curl -LsSf https://astral.sh/uv/0.13.15/install.sh \| sh` |
| Azure role | Foundry User or Cognitive Services User on the resource | Same |

You also must know the Foundry resource name and the Claude deployment name.

## 1. Configure

Make your own copies of the two example files. Your copies are not committed, so that the resource name stays out of the repository.

```text
cp models.example.json models.json
cp allowlist.example.txt allowlist.txt
```

(In PowerShell, `cp` is an alias for `Copy-Item`, so the same lines work.)

Put your values in the two copies:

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

### 4.5 Do sections 4.1 and 4.3 with the tool

`sandbox.py` does the copy in, the tag, and the patch for you. It works the same in PowerShell, Git Bash, and a Mac terminal. It never applies a patch to your repository. The patch is still the gate: read it before you apply it.

Setup, one time:

1. Install uv (Prerequisites). Open a new terminal after the install.
2. Copy `sandbox.example.yaml` to `sandbox.yaml` in this folder.
3. In `sandbox.yaml`, add a name and a path for each repository.

```yaml
repos:
  myrepo:
    path: C:/src/myrepo
    branch: main        # optional; default: the current branch
```

The first run downloads PyYAML (and, if necessary, Python). After that, no download is necessary.

In Git Bash, the tool needs no special setting. But a `docker compose` command that you type with a container path (for example `-w /workspace/myrepo`) needs `MSYS_NO_PATHCONV=1` before it, because Git Bash changes arguments that start with `/`.

Run the commands in this folder:

| Command | Result |
|---|---|
| `uv run sandbox.py push myrepo` | Copies the committed history of the branch into `/workspace/myrepo`, as user `node`, and sets the tag `sandbox-base`. Uncommitted changes are not copied. The `chown` step and the tag in section 4.1 are not necessary. |
| `uv run sandbox.py pull myrepo` | Saves Pi's work as `patches/myrepo-<date>-<time>.patch`, shows a summary, checks that the patch applies, and prints the command to apply it. |
| `uv run sandbox.py pull myrepo --commits` | Saves Pi's commits as `patches/myrepo-<date>-<time>.mbox`, lists them, checks that they apply, and prints the `git am` command to apply them. Each commit keeps Pi's message and author. Stops if there are uncommitted changes in the container. |
| `uv run sandbox.py update myrepo --discard` | Brings new commits from the host into the container, and starts again from them. Use it after you applied and committed a patch. |

Options:

| Option | Result |
|---|---|
| `push --replace` | Removes the copy in the container first. Work in it that was not pulled is lost. |
| `push --allow-secret-files` | Copies even if the branch has files such as `.env`, `*.pem`, `*.key`, `*.pfx`, `*.p12`, or `id_rsa`. |
| `pull --commits` | Keeps Pi's separate commits instead of one patch. Pi must commit all work first. |
| `update --discard` | Discards Pi's work in the container. Without it, `update` stops if there is work. |
| `--config PATH` | Uses another configuration file. Put it before the command. |

The usual order:

1. `push` the repository.
2. Work with Pi (section 4.2).
3. `pull`. Read the patch.
4. Apply the patch on the host and commit there. With `pull --commits`, `git am` makes the commits for you.
5. `update --discard`. Pi then works on the new commit, and the next patch has only new work.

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
| `sandbox.py`: `The 'pi' container is not running` | The stack is stopped | `docker compose up -d`, then section 3 |
| `sandbox.py`: `'x' is not in ...sandbox.yaml` | The name is not in the configuration | Add it to `sandbox.yaml`, or use a name from the list in the message |
| `sandbox.py`: `Configuration file not found` | There is no `sandbox.yaml` | Copy `sandbox.example.yaml` to `sandbox.yaml` |
| `sandbox.py push`: `already exists in the container` | The repository was pushed before | `pull` first, then `push --replace` |
| `sandbox.py push`: `files that look like secrets` | The branch has a file such as `.env` or `*.pem` | Remove it from the repository, or use `--allow-secret-files` |
| `sandbox.py update`: `has work since sandbox-base` | Pi's work was not pulled | `pull`, apply and commit on the host, then `update --discard` |
| `sandbox.py update`: `does not contain sandbox-base` | The host branch was rebased or reset | `push --replace` |
| `uv` warns that `VIRTUAL_ENV ... will be ignored` | Another Python environment is active (for example, ArcGIS Pro) | No action. uv uses its own environment for the tool. |

## 9. Risks that stay

- **The agent can read the token.** The token is valid for approximately 1 hour, for the Foundry audience. The agent can use it only on the one host that is permitted.
- **The model endpoint is a path out.** All that the agent reads can go to your Foundry resource. This is the intended use.
- **A container is not a full security boundary.** On Windows and Mac, Docker Desktop runs containers in a Linux virtual machine, which helps. A kernel or Docker defect can break the isolation.
- **The patch is the gate.** If you apply a patch that you did not read, the limits have little value.
- **Code that you copy in is visible to the agent.** Secrets in the repository history are included.
- **Sessions stay in the `pi-home` volume.** They can contain file contents and command output.
- **The build is not limited.** Pin versions. `npm install --ignore-scripts` is used for Pi. The uv image tag is pinned.
- **Docker Desktop differences.** DNS and `host.docker.internal` behaviour on an internal network was tested only on Linux. Do the tests in section 6.
