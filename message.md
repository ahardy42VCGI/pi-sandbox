# Pi in a container: minimum egress, no host filesystem

Date: 2026-12-14
Status: The container design was built and tested with Docker Engine 29.10 on Linux. On 2026-12-14 it was also run on Docker Desktop for Windows (PowerShell) against a real Foundry resource, and Pi worked. It was not run on a Mac. Section 13 gives the list.

## 1. Purpose

Run the Pi coding agent with Claude on Microsoft Foundry (Entra ID), with these limits:

- Pi and all its commands run in a container.
- The container can connect to one host only: your Foundry resource.
- The container has no bind mount. It cannot read or write the host filesystem.
- The procedure is the same on Windows and Mac.

Pi has no approval step for tool calls. Thus the container and the network are the safety boundary, not Pi.

## 2. Design

```mermaid
flowchart LR
    subgraph Host["Host: Windows or Mac"]
        AZ["az CLI (Entra ID login)"]
        REPO["Your repository"]
    end
    subgraph Docker["Docker"]
        subgraph SB["Network: sandbox (internal, no route out)"]
            PI["pi container<br/>Pi 1.10, git, user node<br/>volumes: workspace, pi-home"]
        end
        PX["proxy container<br/>Squid, allowlist"]
    end
    FD["YOUR-RESOURCE.services.ai.azure.com"]
    AZ -- "token through stdin, each 45 min" --> PI
    REPO -- "docker compose cp (copy in)" --> PI
    PI -- "patch file (copy out)" --> REPO
    PI -- "CONNECT :443" --> PX
    PX -- "allowed host only" --> FD
```

| Control | How | Result |
|---|---|---|
| No direct egress | The `pi` container is only on a Docker network with `internal: true` | No route to the internet or to the host |
| Allowlist | Squid permits only `CONNECT` to port 443 on names in `allowlist.txt` | All other requests get 403 |
| No host files | Named volumes and a tmpfs only. No bind mount. No Docker socket. | Host files are not visible |
| No login secret in the container | The host gets a short-lived token and sends it through stdin | No refresh token and no login endpoint in the container |
| Low privilege | User `node`, `cap_drop: ALL`, `no-new-privileges`, PID limit | Fewer paths to more privilege |
| No Pi startup calls | `PI_OFFLINE=1` | No update check, no catalog refresh |

Authentication uses the built-in Pi `anthropic-messages` API with a bearer token. The third-party `pi-azure-foundry` extension is not necessary.

## 3. Prerequisites

| Item | Windows | Mac |
|---|---|---|
| Container engine | Docker Desktop (WSL 2 backend) | Docker Desktop, or OrbStack or Colima (not tested) |
| Shell | PowerShell | Terminal (zsh or bash) |
| Azure CLI on the host | `winget install Microsoft.AzureCLI` | `brew install azure-cli` |
| Git on the host | Git for Windows | Xcode tools or Homebrew |
| Azure role | Foundry User or Cognitive Services User on the resource | Same |

You also must know the Foundry resource name and the Claude deployment name.

## 4. Files

Make an empty folder (for example `pi-sandbox`) with these six files. Do not put this folder in a repository that the agent works on.

```text
pi-sandbox/
├── compose.yaml        # two services, two networks, two volumes
├── Dockerfile.pi       # Pi, git, ripgrep, curl
├── Dockerfile.proxy    # Squid
├── squid.conf          # deny by default
├── allowlist.txt       # the hosts that are permitted
└── models.json         # Pi provider for Foundry
```

Replace `YOUR-RESOURCE` (two files: `allowlist.txt` and `models.json`) and `YOUR-DEPLOYMENT-NAME` (one file: `models.json`) before you build. If you forget `allowlist.txt`, the proxy blocks all requests to Foundry (section 10).

The build copies these files into the images. If you change a file after the build, build again:

| Changed file | Command |
|---|---|
| `allowlist.txt` or `squid.conf` | `docker compose up -d --build proxy` |
| `models.json` or `Dockerfile.pi` | `docker compose up -d --build pi`, then send the token again (section 6) |

### 4.1 `compose.yaml`

```yaml
name: pi-sandbox

services:
  proxy:
    build:
      context: .
      dockerfile: Dockerfile.proxy
    networks: [sandbox, egress]
    restart: unless-stopped
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]

  pi:
    build:
      context: .
      dockerfile: Dockerfile.pi
    depends_on: [proxy]
    init: true
    networks: [sandbox]
    environment:
      HTTPS_PROXY: http://proxy:3128
      HTTP_PROXY: http://proxy:3128
      https_proxy: http://proxy:3128
      http_proxy: http://proxy:3128
      NO_PROXY: localhost,127.0.0.1
      no_proxy: localhost,127.0.0.1
    volumes:
      - workspace:/workspace
      - pi-home:/home/node/.pi
    tmpfs:
      - /run/pi:uid=1000,gid=1000,mode=0700
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    pids_limit: 512

networks:
  sandbox:
    internal: true
  egress: {}

volumes:
  workspace:
  pi-home:
```

### 4.2 `Dockerfile.pi`

```dockerfile
FROM node:24-bookworm-slim

ARG PI_VERSION=1.10.0

RUN apt-get update \
  && apt-get install -y --no-install-recommends bash ca-certificates curl git ripgrep \
  && rm -rf /var/lib/apt/lists/*

RUN npm install -g --ignore-scripts @earendil-works/pi-coding-agent@${PI_VERSION}

# Helper: print the Entra ID token without line endings.
RUN printf '#!/bin/sh\ntr -d "\\r\\n" < /run/pi/token\n' > /usr/local/bin/foundry-token \
  && chmod 755 /usr/local/bin/foundry-token

COPY models.json /etc/pi/models.json
RUN mkdir -p /workspace /home/node/.pi/agent \
  && chown -R node:node /workspace /home/node/.pi

USER node
WORKDIR /workspace

ENV PI_OFFLINE=1 \
    PI_SKIP_VERSION_CHECK=1 \
    PI_TELEMETRY=0

# Copy the model configuration from the image on each start, then stay idle.
CMD ["sh", "-c", "cp /etc/pi/models.json /home/node/.pi/agent/models.json && exec sleep infinity"]
```

### 4.3 `Dockerfile.proxy`

```dockerfile
FROM ubuntu:24.04

RUN apt-get update \
  && apt-get install -y --no-install-recommends squid ca-certificates \
  && rm -rf /var/lib/apt/lists/*

COPY squid.conf allowlist.txt /etc/squid/
# Remove Windows line endings, if there are any.
RUN sed -i 's/\r$//' /etc/squid/squid.conf /etc/squid/allowlist.txt

USER proxy
EXPOSE 3128
CMD ["squid", "-N", "-f", "/etc/squid/squid.conf"]
```

### 4.4 `squid.conf`

```text
# Egress proxy for the Pi sandbox. Default: deny.
http_port 3128
pid_filename none
cache deny all
access_log stdio:/proc/self/fd/1
cache_log /dev/null
forwarded_for delete
shutdown_lifetime 1 seconds

acl sandbox src 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16
acl CONNECT method CONNECT
acl tls_port port 443
# -n: no reverse DNS lookup. An IP address does not match a domain name.
acl allowed dstdomain -n "/etc/squid/allowlist.txt"

http_access deny !sandbox
http_access deny !tls_port
http_access deny !CONNECT
http_access allow allowed
http_access deny all
```

### 4.5 `allowlist.txt`

```text
# One host name on each line. Keep this list as short as possible.
# Replace YOUR-RESOURCE with the Foundry resource name.
YOUR-RESOURCE.services.ai.azure.com
```

### 4.6 `models.json`

```json
{
  "$schema": "https://pi.dev/schemas/models.schema.json",
  "providers": {
    "foundry": {
      "name": "Foundry Claude",
      "baseUrl": "https://YOUR-RESOURCE.services.ai.azure.com/anthropic",
      "api": "anthropic-messages",
      "apiKey": "!foundry-token",
      "authHeader": true,
      "models": [
        {
          "id": "YOUR-DEPLOYMENT-NAME",
          "reasoning": true,
          "input": ["text", "image"],
          "contextWindow": 200000,
          "maxTokens": 32000,
          "compat": { "forceAdaptiveThinking": true }
        }
      ]
    }
  }
}
```

- `baseUrl` ends with `/anthropic`. Pi adds `/v1/messages`.
- `apiKey` starts with `!`. Pi runs the command for each request, so a new token is used immediately.
- `id` must be the deployment name in Foundry (portal, Deployments). It is not always the same as the model name.
- Set `contextWindow` and `maxTokens` to the values of your deployed model.
- `forceAdaptiveThinking` makes Pi send `thinking.type: adaptive`. Pi does not know which thinking format a Foundry deployment needs. Newer Claude models (for example Claude Opus 5.5) accept only adaptive thinking. Without this line, Foundry returns error 400 (section 10). Remove the line only for an older model that rejects adaptive thinking.

## 5. Build and start

The commands are the same in PowerShell and in a Mac terminal. Run them in the `pi-sandbox` folder.

```text
docker compose build
docker compose up -d
docker compose ps
```

The build step uses the network (Docker Hub, Debian, Ubuntu, npm). The limits apply only when the containers run.

## 6. Give the token to the container

```mermaid
sequenceDiagram
    participant H as Host shell
    participant E as Entra ID
    participant P as pi container
    participant F as Foundry
    H->>E: az account get-access-token
    E-->>H: token (approximately 1 hour)
    H->>P: write /run/pi/token through stdin
    P->>F: request with Authorization: Bearer token
    Note over H,P: Do this again each 45 minutes
```

Sign in one time on the host:

```text
az login
```

Send a token (the same line for PowerShell and Mac):

```text
az account get-access-token --scope https://ai.azure.com/.default --query accessToken -o tsv | docker compose exec -T pi sh -c 'umask 077; cat > /run/pi/token'
```

Keep the token current in a second terminal.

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

## 7. Daily work

### 7.1 Copy the code in

Remove secrets (`.env` files, keys) from the copy first.

The repository must have at least one commit, because the tag in the next step needs a commit. For a new, empty repository, make an empty commit on the host first:

```text
git commit --allow-empty -m "Initial commit"
```

The target folder in the container must not exist. If it exists, `docker compose cp` puts the repository in a subfolder (`/workspace/myrepo/myrepo`). To remove an old copy:

```text
docker compose exec pi rm -rf /workspace/myrepo
```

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

The `chown` step is necessary because `docker compose cp` makes the files with owner `root`. The tag records the start point for the patch. If `git tag` fails with `Failed to resolve 'HEAD' as a valid ref`, the repository has no commits. Remove the copy, make a commit on the host, and do this section again.

### 7.2 Start Pi

```text
docker compose exec -w /workspace/myrepo pi pi --model foundry/YOUR-DEPLOYMENT-NAME
```

In `foundry/YOUR-DEPLOYMENT-NAME`, `foundry` is the provider name in `models.json`. `YOUR-DEPLOYMENT-NAME` is the model `id` in `models.json`.

At startup, Pi can show `Warning: fd not found. Offline mode enabled, skipping download.` Pi does not download the `fd` tool because `PI_OFFLINE=1`. In the Windows test, Pi worked with this warning.

For a shell in the container: `docker compose exec -w /workspace/myrepo pi bash`.

### 7.3 Get the changes out as a patch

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

### 7.4 Stop

| Command | Result |
|---|---|
| `docker compose stop` | Stops the containers. Keeps the code and the sessions. |
| `docker compose down` | Removes the containers and networks. Keeps the volumes. |
| `docker compose down -v` | Removes all, with the code and the sessions in the volumes. |

## 8. Make sure that the limits work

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

If test 6 or 7 gives an address on Docker Desktop, DNS queries can leave the sandbox. Record this as a risk (section 11).

## 9. More egress for development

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

## 10. Problems and corrections

| Symptom | Cause | Correction |
|---|---|---|
| Pi shows `401` | The token is expired or absent | Do section 6 again |
| Pi shows `401` with a new token | Pi sends the token in `Authorization` and also in `x-api-key`. Foundry possibly rejects the second header. | In `models.json`, add `"headers": { "x-api-key": "" }` to the provider. Build again. If there is no change, use the `pi-azure-foundry` extension (section 12). |
| Pi shows `403` | Your identity does not have the role | Get the Foundry User role on the resource |
| `Proxy response (403) !== 200 when HTTP Tunneling` | The host is not in `allowlist.txt`. `docker compose logs proxy` shows `TCP_DENIED/403 ... CONNECT YOUR-RESOURCE.services.ai.azure.com:443`. | Make sure that the resource name is correct in the two files. Then run `docker compose up -d --build proxy`. |
| `400 ... "thinking.type.enabled" is not supported for this model` | The model accepts only adaptive thinking | Add `"compat": { "forceAdaptiveThinking": true }` to the model in `models.json` (section 4.6). Build again and send the token again. |
| `Failed to resolve API key for provider "foundry" from shell command: foundry-token` | There is no token file. The container started again, or the token was not sent. | Do section 6 again |
| `fatal: Failed to resolve 'HEAD' as a valid ref` from `git tag` | The repository has no commits | Section 7.1 |
| `Model ... not found` | `models.json` is incorrect or the token file is absent | Run `docker compose exec pi pi --list-models` |
| `Permission denied` in `/workspace` | The `chown` step was not done | Do the `chown` step in section 7.1 |
| The proxy does not start | Syntax error in `squid.conf` | `docker compose logs proxy` |

## 11. Risks that stay

- **The agent can read the token.** The token is valid for approximately 1 hour, for the Foundry audience. The agent can use it only on the one host that is permitted.
- **The model endpoint is a path out.** All that the agent reads can go to your Foundry resource. This is the intended use.
- **A container is not a full security boundary.** On Windows and Mac, Docker Desktop runs containers in a Linux virtual machine, which helps. A kernel or Docker defect can break the isolation.
- **The patch is the gate.** If you apply a patch that you did not read, the limits have little value.
- **Code that you copy in is visible to the agent.** Secrets in the repository history are included.
- **Sessions stay in the `pi-home` volume.** They can contain file contents and command output.
- **The build is not limited.** Pin versions. `npm install --ignore-scripts` is used for Pi.
- **Docker Desktop differences.** DNS and `host.docker.internal` behaviour on an internal network was tested only on Linux. Do the tests in section 8.

## 12. Alternatives

| Option | Difference | When to use |
|---|---|---|
| `pi-azure-foundry` extension with `az login` in the container | The container must reach `login.microsoftonline.com` and holds a refresh token | Only if the bearer token method fails |
| Docker Sandboxes (`sbx`) with the Pi kit | A managed sandbox with a host proxy and network policy. Pi documents it. | If your Docker Desktop has it. Not examined for Foundry and Entra ID. |
| Claude Code with Foundry in a dev container | Supported by the vendor for Entra ID | If Pi is not a requirement |

## 13. Tested and not tested

Tested on 2026-12-13 (Docker Engine 29.10.1, Compose 5.8.1, Linux, Pi 1.10.0, Squid from Ubuntu 24.04):

- The two images build. The stack starts.
- Section 8 tests 1 to 4 and 6 to 9 gave the correct results.
- Squid let the `CONNECT` to the allowed host through its rules and refused all others.
- Pi lists the `foundry` model and sends its requests through the proxy.
- Against a local mock server, Pi sent `POST /anthropic/v1/messages?beta=true` with `Authorization: Bearer <token>`. Line endings from PowerShell were removed.
- Token write through stdin, copy in, `chown`, patch export, and `git apply --check`.

Tested on 2026-12-14 (Docker Desktop on Windows 11, PowerShell, a real Foundry resource with a Claude Opus 5.5 deployment):

- Build, start, token write through stdin, copy in, `chown`, and tag.
- Pi sent requests through the proxy to Foundry and got answers. The bearer token was accepted without the `x-api-key` change in section 10.
- The corrections in sections 4, 4.6, 6, 7.1, and 10 came from this test.

Not tested:

- Docker Desktop on Mac.
- The section 8 tests on Docker Desktop, other than the proxy check for the Foundry host.
- Patch export on Windows (section 7.3).
- OrbStack, Colima, Podman.
- A long session with token renewal.

## 14. Sources

- Pi package documentation, version 1.10.0 (`docs/containerization.md`, `docs/security.md`, `docs/models.md`, `docs/models-configuration.md`, `docs/environment-variables.md`, `docs/providers.md`) in [@earendil-works/pi-coding-agent](https://www.npmjs.com/package/@earendil-works/pi-coding-agent)
- [Pi repository (GitHub)](https://github.com/earendil-works/pi)
- [pi-azure-foundry extension](https://pi.dev/packages/@nquandt/pi-azure-foundry)
- [Claude in Microsoft Foundry (Anthropic)](https://platform.claude.com/docs/en/build-with-claude/claude-in-microsoft-foundry): scope `https://ai.azure.com/.default`, bearer header, base URL, token life
- [Claude Code on Microsoft Foundry (Anthropic)](https://code.claude.com/docs/en/microsoft-foundry): roles
- [tsk network isolation design](https://docs.rs/crate/tsk-ai/0.10.7/source/docs/network-isolation.md): internal network and Squid pattern
- [Hermes Agent network egress isolation](https://hermes-agent.nousresearch.com/docs/user-guide/egress/network-isolation)
- [Docker Sandboxes network policies](https://docs.docker.com/ai/sandboxes/network-policies)
- Related project doc: `ai/open-weight-coding-agents-and-offload.md`
