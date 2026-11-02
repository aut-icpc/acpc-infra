# ACM infrastructure

Ansible is the source of truth for changes to `vm.acm1` through `vm.acm5`.
Add future configuration as roles under `roles/`, invoke them from
`playbooks/site.yml`, and put shared settings in `inventory/group_vars/acm.yml`.
Use `inventory/host_vars/<alias>.yml` for host-specific overrides.

## Setup

Requires Python 3.12+ locally, Python 3 on the servers, the existing trusted SSH
host keys, `~/.ssh/moein`, and sudo access as `sshuser`.

```sh
cd ~/acm-ansible
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

The current local environment uses `--system-site-packages` to reuse installed
Python dependencies. No third-party Ansible collections are required.

If the key is encrypted, load it into an SSH agent before running Ansible.
For the agent created during initial setup, prefix commands with
`env SSH_AUTH_SOCK=/tmp/acm-ansible-agent.sock`.

## Preview and apply

Run from the repository root so Ansible reads `ansible.cfg`.

```sh
.venv/bin/ansible-inventory --graph
.venv/bin/ansible-playbook playbooks/site.yml --syntax-check
.venv/bin/python -m unittest discover -s tests -v

# Initial migration scope (acm1 was changed manually already):
.venv/bin/ansible-playbook playbooks/site.yml \
  --limit 'vm.acm2:vm.acm3:vm.acm4:vm.acm5' --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/site.yml \
  --limit 'vm.acm2:vm.acm3:vm.acm4:vm.acm5' --ask-become-pass

# Future full-fleet convergence, including adoption of acm1:
.venv/bin/ansible-playbook playbooks/site.yml --ask-become-pass
```

For an unattended run, `scripts/store-become-password.py` creates a temporary
mode-0600 sudo password file; use
`--become-password-file /tmp/acm-ansible-become-pass` and delete that file after
the run. Do not commit credentials. Use Ansible Vault or an external secret
store if persistent secrets become necessary.

## SSH behavior

The role currently supports Debian/Ubuntu with systemd and `ssh.service`
using `KillMode=process`. It manages these global settings:

```text
Port 2222
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
AuthenticationMethods publickey
```

Other SSH configuration and existing `Match` blocks are preserved. The role
checks both global effective settings and settings for the connecting user;
conflicting include files or applicable `Match` blocks fail validation.

The playbook discovers whether 2222 is reachable, otherwise bootstraps via 22.
It processes hosts serially. For configuration changes it saves the previous
configuration and schedules a four-minute systemd rollback timer. It first
opens the current and target ports with key-only authentication, validates the
configuration, updates `ssh.socket` when active, and tests a fresh public-key
login without SSH connection sharing. It then removes the old listener and
verifies again before cancelling recovery. Active UFW gets an allow rule for
2222/tcp; other firewalls must already permit it. Existing firewall rules are
retained. The server's verified public host key is registered locally for the
new port. The local SSH alias is updated only after successful verification,
with a backup of `~/.ssh/config`.

Check mode previews the main SSH config without restarting services or creating
recovery timers. It cannot prove that a new listener will be reachable.

## Recovery

Failures trigger immediate rollback when the existing connection still works;
otherwise the timer restores the old configuration within four minutes.
Recovery copies remain in the root-only `/tmp/acm-ssh-*` directory reported by
the run. They may be cleared by reboot or system temporary-file cleanup.

From a working SSH session or VM console, manual restoration is:

```sh
sudo /bin/sh /tmp/acm-ssh-<run-id>/rollback.sh
```

If a migration fails, confirm which port is listening before retrying. Ansible
never copies private keys to the servers.
