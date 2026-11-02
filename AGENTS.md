Manage ACM infrastructure through this Ansible repository. Express future server changes in reusable roles, variables, and playbooks, then apply them with Ansible. Use direct SSH for inspection and recovery.

Keep credentials and private keys out of Git. Keep host key checking enabled. Preview changes with `--check --diff` where supported. Roll out connectivity changes one host at a time and verify fresh access before proceeding. Never expand a requested host limit without authorization.

Run playbook syntax checks and the config transformation tests after changing the SSH role. Keep README.md current with supported platforms, execution commands, and recovery steps.
