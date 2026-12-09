# vmws-mcp

[![English](https://img.shields.io/badge/lang-English-blue)](README.md) [![Français](https://img.shields.io/badge/lang-Fran%C3%A7ais-lightgrey)](README.fr.md)

A small, cautious MCP server that lets an AI agent (Claude Code or any MCP client) drive **VMware Workstation Pro on
Windows** through `vmrun` (no vmrest service needed), designed so the agent can administer VMs without ever seeing a
password.

Beyond power and snapshots, it can **run PowerShell or bash scripts inside a VM and return their output and exit code**:
install Windows roles, build an Active Directory forest, join a domain, update Linux packages… It ships with an agent
skill (`skills/vmws-admin`) containing the rules and step-by-step recipes.

> Tool messages and the skill are written in French; the tools themselves are language-agnostic.

## Tools (22)

| # | Tool | Purpose | Risk |
|---|---|---|---|
| 1 | `vm_list` | known VMs, state, guest OS, protection, encryption | read |
| 2 | `vm_start` | power on (gui or headless) | change |
| 3 | `vm_stop` | power off (soft / hard) | **destructive** |
| 4 | `vm_reset` | restart (soft / hard) | **destructive** |
| 5 | `vm_suspend` | suspend | change |
| 6 | `snapshot_list` | snapshot tree | read |
| 7 | `snapshot_take` | take a snapshot | change |
| 8 | `snapshot_revert` | revert to a snapshot (refused on protected VMs) | **destructive** |
| 9 | `snapshot_delete` | delete a snapshot (refused on protected VMs) | **destructive** |
| 10 | `vm_clone` | full or linked clone, into `clone_dir` | change |
| 11 | `guest_ip` | guest IP address, waits for VMware Tools | read |
| 12 | `guest_tools_state` | VMware Tools state | read |
| 13 | `guest_copy_to` | exchange folder → guest | change |
| 14 | `guest_copy_from` | guest → exchange folder | change |
| 15 | `vm_screenshot` | screenshot, returned to the agent as an image | read |
| + | `guest_exec` | PowerShell (Windows) or bash (Linux) script in the VM, with output and exit code | **destructive** |
| + | `guest_job` | follow a long-running background job | read |
| + | `vm_delete` | delete a VM and all its files, then clean the Workstation library, its passwords and its `config.toml` section | **destructive** |
| + | `vm_set_network` | connect a powered-off VM's network adapter to nat, bridged, hostonly or VMnetN | change |
| + | `vm_register` | add a script-created VM to the Workstation library (without starting it) | change |
| + | `vm_info` | hardware of a VM: memory, CPUs, network adapters, disks, CD drives, firmware, TPM | read |
| + | `vm_configure` | powered-off VM: change memory and CPUs, add or remove a network adapter or a disk | change |

No shared folders, no port forwarding: deliberately left out.

## Guardrails

- **VMs are addressed by name**: only VMs from the Workstation inventory and `clone_dir` are reachable, never an
  arbitrary `.vmx` path.
- **Host files**: only inside the exchange folder (`exchange_dir`), relative paths, no `..`.
- **Passwords**: stored in Windows Credential Manager, typed by the user (`set-credential`, `set-secret`), never by the
  agent. Scripts reference `{{secret:NAME}}`; every output is masked (`***`). The script sent to the VM deletes itself
  once it has run, and its local copy is removed right after upload.
- **vmrun without a shell**: argument lists, values starting with `-` rejected, bounded timeouts.
- **Protected VMs** (`protected = true`): snapshot revert, snapshot delete and VM delete are refused.
- **VM deletion** (`vm_delete`): `confirm` must repeat the VM's exact name (the agent asks the user first); refused
  while the VM is running, when its disk is missing (unplugged drive) or when a linked clone depends on it (VMware
  itself does not check). After `vmrun deleteVM`, the folder is checked and any leftover file is reported. The library
  If the VM is open in a Workstation tab (`.vmx.lck` held by a live process), the tool closes that tab itself (UI
  Automation + a click posted as a window message, no mouse or keyboard). The library entry is removed only while
  Workstation is closed (it would rewrite the file on exit): if it is open, the VM is queued and removed on the first
  tool call after it closes; a `.vmls.bak` copy is kept.
- **Encrypted VMs** (often Windows 11 with a vTPM): the password Workstation stored itself in Credential Manager
  (`VMware Encrypted VM: <vmx>`) is used automatically; otherwise set it with `vmws-mcp set-vm-password`.
- Known limit: `vmrun` takes the guest password as an argument (`-gp`), so other programs on the host can see it while
  the call runs. This is a vmrun constraint.

## Requirements

- Windows 10/11 with **VMware Workstation Pro** 17 or later (tested on 26.0.1); no vmrest service.
- Python 3.11+ and [uv](https://docs.astral.sh/uv/) (or pip).
- In each VM: VMware Tools installed and a guest account with a password (on Windows, the **built-in Administrator**
  account, which is not filtered by UAC).

## Installation

```powershell
git clone https://github.com/Fabien-Aly/vmws-mcp
cd vmws-mcp
uv venv .venv
uv pip install -e ".[dev]"
```

Store guest passwords (hidden input):

```powershell
.venv\Scripts\vmws-mcp set-credential "MyVM" Administrator
.venv\Scripts\vmws-mcp set-credential "*" Administrator     # applies to every VM
.venv\Scripts\vmws-mcp set-vm-password "MyVM"               # only for encrypted VMs
.venv\Scripts\vmws-mcp set-secret DSRM_PASSWORD             # usable in scripts as {{secret:DSRM_PASSWORD}}
.venv\Scripts\vmws-mcp delete-secret DSRM_PASSWORD          # once the lab is torn down
```

Optional configuration in `%USERPROFILE%\.vmws-mcp\config.toml`:

```toml
exchange_dir = "C:/Users/<you>/vmws-exchange"
clone_dir = "C:/Users/<you>/Documents/Virtual Machines"

[vms."MyVM"]
user = "Administrator"

[vms."DC01"]
user = "Administrator"
protected = true
```

Register with Claude Code:

```powershell
claude mcp add vmws --scope user -- "<clone path>\.venv\Scripts\vmws-mcp.exe"
```

Copy the whole skill folder `skills/vmws-admin` (`SKILL.md` with the rules, plus `recettes/`: VM creation, AD,
domain join, lab teardown) to `%USERPROFILE%\.claude\skills\`:

```powershell
Copy-Item -Recurse skills\vmws-admin "$env:USERPROFILE\.claude\skills\" -Force
```

## Create lab VMs (no clicks)

Scripts in `tools/` (`uv pip install -e ".[tools]"`, then `.venv\Scripts\python tools\<script>`). They find
Workstation on their own (registry or `VMRUN_PATH`) and create VMs in the folder set in its preferences
(otherwise `Documents\Virtual Machines`, or `--dir`). VMs are fr-FR with an AZERTY keyboard.

| Script | Purpose |
|---|---|
| `new_win11_vm.py <NAME> --iso <Win11.iso> --start` | Windows 11 without TPM, Administrator enabled, VMware Tools installed, `--computer-name`; `--server standard/datacenter [--core]` for Windows Server |
| `new_debian_vm.py <NAME> --iso <netinst.iso> --start` | Debian without desktop (preseed), SSH, open-vm-tools, `--user`, `--net`, `--net2` |
| `new_empty_vm.py <NAME> --os win11/debian --net vmnet1` | empty UEFI VM that boots over PXE (FOG/WDS target) |
| `vmnet_dhcp.py status / off vmnet8 / on vmnet8` | turns a network's VMware DHCP off or back on (UAC prompt), with a backup |
| `finish_vm.py <NAME>` | VM powered off: unplugs CDs, deletes `vmws-*.iso` (they hold the password), removes VNC |
| `vnc_shot.py`, `vnc_ctl.py`, `vnc_space.py` | see and drive the VM over VNC before VMware Tools (guest in AZERTY) |

Account passwords go straight into Credential Manager (stored beforehand by the user, otherwise generated).

## Known pitfalls

- The VMware Tools disc shipped with Workstation 26 contains `setup.exe` (no more `setup64.exe`).
- Encrypted VMs: vmrun requires `-vp`. Workstation stores that password as UTF-8 bytes, which `keyring` reads as UTF-16:
  vmws re-decodes it.
- `captureScreen` and every guest operation require VMware Tools to be running.
- VMware VNC with an AZERTY guest: `RemoteDisplay.vnc.keyMap = "fr"` is not enough; digits and `/ . + > ? %` must be
  sent with Shift (handled by `vnc_ctl.py`).
- A very short guest password gets masked everywhere it appears in outputs (`***`).

## Tests

```powershell
.venv\Scripts\python -m pytest          # no VM, vmrun is simulated
.venv\Scripts\python -m pytest -m live  # against a real VM
```

## License

MIT
