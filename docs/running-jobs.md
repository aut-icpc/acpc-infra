# Run scripts and command chains

From the repository root, put your own scripts in `jobs/`. Give each script a
shebang such as `#!/usr/bin/env bash` or `#!/usr/bin/env python3`. Then run:

```sh
./run hello.sh
./run hello.sh --label 'hello ACM'
./run --limit vm.acm1 hello.sh --label 'one server'
./run --serial 1 hello.sh
./run --sudo hello.sh
./run --sudo -vvv hello.sh            # Detailed Ansible connection/task logs
./run --executable python3 my_script.py --option value
./run --chdir /tmp --creates /tmp/my-job.done my_script.sh
```

All five ACM hosts are selected by default. Options for the runner go **before
the filename**; everything after it is passed literally to your script. Do not
include `jobs/` in the filename. Subfolders inside `jobs/` work too. `--sudo`
prompts for the sudo password. Your dedicated SSH key works without an agent.

Scripts are transferred to an Ansible temporary directory, executed, and cleaned
up; no separate copy command or executable permission on the local source is
needed. The default remote working directory is the SSH user's home; use
`--chdir` to choose another directory. Files beside a local script are not
automatically uploaded. Arguments and output must not contain secrets that you
want to keep out of normal Ansible logs; use Vault variables and `no_log: true`
in a workflow when needed.

## Ordered commands and scripts

Copy `workflows/example.yml` to `workflows/my-work.yml`. These are ordinary
Ansible task lists; add tasks in the order you want:

```yaml
- name: First run a command with arguments
  ansible.builtin.command:
    argv: [some-command, --option, value]

- name: Then upload and run my local script
  ansible.builtin.script:
    cmd: "{{ (playbook_dir ~ '/../jobs/bluh.sh') | quote }} --flag"

- name: Finally run a shell pipeline on each server
  ansible.builtin.shell: |
    set -euo pipefail
    some-command --args | another-command
  args:
    executable: /bin/bash
```

Run the workflow:

```sh
./run --workflow example.yml
./run -e 'greeting=hello' --workflow example.yml
./run --limit 'vm.acm2:vm.acm3' --workflow my-work.yml
./run --sudo --workflow my-work.yml
```

The default uses Ansible's `linear` strategy: step 1 finishes on the selected
hosts before step 2 starts, up to five hosts at a time. A task failure stops the
remaining chain across the batch. This does not undo earlier completed steps.
With `--serial 1`, the whole workflow finishes on one host before moving to the
next. `--serial 50%` works for batches too.

Each task starts a separate process. For shared working directories or variables,
use `args: {chdir: /path}` and `environment:` on the tasks. To keep `cd`, shell
variables, or an active virtual environment between commands, put that sequence
in one script or one multiline `shell` task. Shell scripts should exit nonzero
on failure; for Bash, `set -euo pipefail` is a useful starting point.

## Which Ansible option to use

| Need | Use |
| --- | --- |
| Run a program already installed on servers | `ansible.builtin.command` with `argv` |
| Pipes, redirection, `&&`, or inline shell code | `ansible.builtin.shell` |
| Upload a local script and execute it | `ansible.builtin.script` (what `./run` uses) |
| Keep scripts on the servers without executing them | `copy`; the existing `playbooks/scripts.yml` installs the AUT helper |
| Packages, files, services, users | Native modules such as `apt`, `file`, `systemd_service`, `user` |

Workflows support normal Ansible features: `register` captures results, `when`
selects conditional steps, `loop` repeats a task, and `become: true` elevates
individual tasks. Use `--sudo` when the workflow needs a sudo password.
Use `creates` or `removes` on scripts/commands to skip work already done. Without
such guards, scripts run again every time. A read-only command can set
`changed_when: false` to avoid reporting a change.

## Native Ansible commands

The `run` launcher only builds this command; it does not implement a separate
execution system. You can use Ansible directly and add any of its CLI options:

```sh
.venv/bin/ansible-playbook playbooks/run.yml \
  -e job_script=hello.sh -e '{"job_args": ["--label", "hello ACM"]}'
.venv/bin/ansible-playbook playbooks/run.yml \
  -e job_workflow=example.yml --limit vm.acm1
.venv/bin/ansible-playbook playbooks/run.yml \
  -e job_workflow=my-work.yml --become --ask-become-pass

# One-off command on all five hosts (port is explicit for ad-hoc commands):
.venv/bin/ansible acm -e ansible_port=2222 \
  -m ansible.builtin.command -a 'uname -s -m'
```

## Preview

```sh
./run --list-hosts --workflow example.yml
./run --check --workflow example.yml
./run --check hello.sh
```

Check mode skips arbitrary scripts and commands unless `creates`/`removes`
allows Ansible to determine a predicted result. It does not simulate their
effects. Native modules in workflows use their own check-mode support.
Ansible output includes the host, task name, command output, and final recap;
failures return a nonzero exit status through the launcher.

References: [script](https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/script_module.html),
[command](https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/command_module.html),
[shell](https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/shell_module.html),
[linear strategy](https://docs.ansible.com/projects/ansible-core/devel/collections/ansible/builtin/linear_strategy.html).

## Feed the AUT helper credentials through Ansible

The installed `~/scipts/aut_internet.py` keeps its normal interactive mode over
SSH. It also accepts a username and password on stdin for an Ansible workflow;
the password never appears in the command arguments or task output. Put the
credentials in a local, encrypted Ansible Vault file, never in the repository:

```sh
.venv/bin/ansible-vault create ~/.config/acm/aut-login.yml
```

Enter these YAML values in the editor and save:

```yaml
aut_username: your_username
aut_password: your_password
```

Use at most two VMs at a time. AUT limits simultaneous sessions, including the operator's own
device. Log out immediately after downloading and before starting another batch.

```sh
./run --limit vm.acm1 --workflow aut-internet-login.yml \
  -e @~/.config/acm/aut-login.yml --ask-vault-pass
# Finish the downloads on this VM, then release the session.
./run --limit vm.acm1 --workflow aut-internet-logout.yml
```

The workflow hides credential-bearing task output. Each server logs in
separately using the same AUT account, and stores its cookies in that user's
home. Since the script passes `--yes`, it confirms the account switch on each
server. Use `--limit vm.acm1` to target a single server.
