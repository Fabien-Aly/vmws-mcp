# vmws-mcp

[![English](https://img.shields.io/badge/lang-English-blue)](README.md) [![Français](https://img.shields.io/badge/lang-Fran%C3%A7ais-lightgrey)](README.fr.md)

A small, cautious MCP server that lets an AI agent (Claude Code or any MCP client) drive **VMware Workstation Pro on
Windows** through `vmrun` (no vmrest service needed), designed so the agent can administer VMs without ever seeing a
password.

Beyond power and snapshots, it can **run PowerShell or bash scripts inside a VM and return their output and exit code**:
install Windows roles, build an Active Directory forest, join a domain, update Linux packages… It ships with an agent
skill (`skills/vmws-admin`) containing the rules and step-by-step recipes.

> Tool messages and the skill are written in French; the tools themselves are language-agnostic.

## Tools (17)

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

No VM deletion, no shared folders, no port forwarding: deliberately left out.

## Guardrails

- **VMs are addressed by name**: only VMs from the Workstation inventory and `clone_dir` are reachable, never an
  arbitrary `.vmx` path.
- **Host files**: only inside the exchange folder (`exchange_dir`), relative paths, no `..`.
- **Passwords**: stored in Windows Credential Manager, typed by the user (`set-credential`, `set-secret`), never by the
  agent. Scripts reference `{{secret:NAME}}`; every output is masked (`***`). The script sent to the VM deletes itself
  once it has run, and its local copy is removed right after upload.
- **vmrun without a shell**: argument lists, values starting with `-` rejected, bounded timeouts.
- **Protected VMs** (`protected = true`): snapshot revert and delete are refused.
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

Copy the skill `skills/vmws-admin/SKILL.md` (rules, AD recipes, domain join, Linux) to
`%USERPROFILE%\.claude\skills\vmws-admin\`.

## Create a Windows 11 lab VM (zero clicks)

`tools/new_win11_vm.py` prepares a Windows 11 (fr-FR) VM with an unattended install: TPM / Secure Boot checks bypassed
(a vTPM would force VM encryption, which cannot be created from the command line), built-in Administrator enabled,
VMware Tools installed at first logon, random password stored straight into Credential Manager.

```powershell
uv pip install -e ".[tools]"
.venv\Scripts\python tools\new_win11_vm.py W11-LAB --iso C:\ISO\Win11_fr-fr.iso
```

Then: start the VM, run `tools\vnc_space.py 5971 25` (presses Space at "Press any key to boot from CD"), wait for
`guest_tools_state` = `running`, and **remove VNC access and the `vmws-unattend.iso` disc from the .vmx** (it contains
the password). `tools\vnc_ctl.py` and `tools\vnc_shot.py` let you drive / see the VM over VNC before Tools are installed.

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
