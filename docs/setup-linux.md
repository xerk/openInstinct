# Set up E2B on a Linux server

openInstant needs a self-hosted E2B ([E2B Embed](https://github.com/e2b-dev/runtime/tree/main/embed)).
This page follows E2B's own requirements; check their guide if something differs on your machine.

## Requirements

- Linux on x86-64 or arm64, **bare metal or a VM with nested virtualization** (`/dev/kvm` must exist)
- Kernel 6.8 or newer (6.10 or newer on arm64), 4 KiB pages (`getconf PAGESIZE` prints `4096`)
- Ubuntu 24.04 or newer recommended, Docker with Compose v2
- At least 12 GB RAM and 20 GB free disk; plan about 1.5 GB of RAM per browser session

## 1. Install

```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 iptables rsync e2fsprogs iproute2 python3-venv
sudo usermod -aG docker $USER      # log out and back in

mkdir -p ~/e2b && cd ~/e2b
curl -fsSL --remote-name-all "https://raw.githubusercontent.com/e2b-dev/runtime/main/embed/compose/{compose.yaml,.env}"
echo HUGEPAGES=3584 >> .env        # 2 MB pages reserved for sandboxes: 3584 = 7 GB
docker compose up -d --wait
```

Size `HUGEPAGES` by the sessions you want at once: each browser sandbox reserves its full 1.5 GB
(768 pages) while it runs. The reservation applies from the moment E2B starts.

## 2. Close the ports

E2B listens on every interface. Port 5008 controls sandboxes and has **no authentication**. Before
anything else, allow these ports from the machine itself only. A starting point with iptables:

```bash
sudo iptables -A INPUT -p tcp -m multiport --dports 3000:3003,5007:5010,5016:5018,5109 ! -i lo -j DROP
```

Make the rule persistent with your distribution's tool, and check from another machine that the
ports are closed. Run openInstant on the same server, or reach it through an SSH tunnel.

## 3. Connect openInstant

```bash
cd ~/e2b && docker compose exec ready cat /run/e2b/sdk.env
```

Put the values in openInstant's `.env`:

```bash
E2B_API_KEY=<the key from sdk.env>
E2B_API_URL=http://127.0.0.1:3000
E2B_SANDBOX_URL=http://127.0.0.1:3002
```

```bash
.venv/bin/openinstant check
.venv/bin/openinstant template
.venv/bin/openinstant chat
```

## Several users on one server

- `openinstant load --count N` starts N browser sandboxes and reports memory before and after. It
  stops adding sandboxes when free memory drops below `SBX_MEM_STOP_GB` (default 8).
- Paused sessions use no memory, only disk (about 1.5 GB each).
- Sessions longer than one hour need a higher team limit; see the macOS guide for the SQL.

## Remove

```bash
cd ~/e2b
docker compose down
docker compose --profile purge run --rm host-teardown   # releases the reserved memory and host settings
```
