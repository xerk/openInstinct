# Set up E2B on a Mac

openInstant needs a self-hosted E2B ([E2B Embed](https://github.com/e2b-dev/runtime/tree/main/embed)).
On a Mac it runs inside a Linux VM made with [Lima](https://lima-vm.io). E2B starts Firecracker
microVMs, so the VM needs nested virtualization: **Apple silicon M3 or newer, macOS 15 or newer.**

Tested on an M5 Pro with macOS 27, Lima 2.3 and Ubuntu 26.04.

## 1. Create the VM

```bash
brew install lima
limactl create --name=e2b --tty=false --vm-type=vz --cpus=6 --memory=16 --disk=60 \
  --set '.nestedVirtualization = true | .mounts = []' template:ubuntu-26.04
limactl start e2b
```

`.mounts = []` keeps your Mac's files out of the VM. Ubuntu 26.04 ships kernel 7.0; E2B needs 6.10
or newer on ARM.

Check that the VM can run microVMs:

```bash
limactl shell e2b -- bash -c 'uname -r; getconf PAGESIZE; ls -l /dev/kvm'
```

You should see a 7.x kernel, `4096`, and a `/dev/kvm` device.

## 2. Install Docker and E2B

```bash
limactl shell e2b -- bash -c 'sudo apt-get update && sudo apt-get install -y \
  docker.io docker-compose-v2 iptables rsync e2fsprogs iproute2 python3-venv && sudo usermod -aG docker $USER'

limactl shell e2b -- sg docker -c 'mkdir -p ~/e2b && cd ~/e2b &&
  curl -fsSL --remote-name-all "https://raw.githubusercontent.com/e2b-dev/runtime/main/embed/compose/{compose.yaml,.env}" &&
  echo HUGEPAGES=3584 >> .env &&
  docker compose up -d --wait'
```

`HUGEPAGES=3584` reserves 7 GB for sandboxes: four browser sandboxes of 1.5 GB plus a small one.
The first start downloads the images and takes a few minutes.

## 3. Connect openInstant

Lima forwards the VM's ports to your Mac, so E2B is at `127.0.0.1`. Print the install's API key:

```bash
limactl shell e2b -- sg docker -c 'cd ~/e2b && docker compose exec -T ready cat /run/e2b/sdk.env'
```

Copy the key into openInstant's `.env`:

```bash
E2B_API_KEY=<the key from sdk.env>
E2B_API_URL=http://127.0.0.1:3000
E2B_SANDBOX_URL=http://127.0.0.1:3002
```

Then build the browser image and start:

```bash
.venv/bin/openinstant check      # a plain sandbox runs 'echo'
.venv/bin/openinstant template   # browser image, once
.venv/bin/openinstant chat
```

## Optional: sessions longer than one hour

E2B Embed's default team limit ends a sandbox one hour after it starts. To allow six hours:

```bash
limactl shell e2b -- sg docker -c "cd ~/e2b && docker compose exec -T postgres psql -U postgres -d postgres \
  -c \"update tiers set max_length_hours = 6 where id = 'base_v1'\""
```

## Stop, start, remove

```bash
limactl stop e2b                 # frees the VM's memory; sessions stay on its disk
limactl start e2b
limactl delete e2b && brew uninstall lima
```

E2B's web dashboard is on port 3001. If something on your Mac already uses that port, open it
through a tunnel: `ssh -F ~/.lima/e2b/ssh.config -N -L 13001:127.0.0.1:3001 lima-e2b`, then
`http://127.0.0.1:13001`.
