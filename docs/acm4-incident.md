# Why acm4 stopped judging, December 6–13, 2026

**Most likely trigger.** Ubuntu's unattended upgrade on acm4 restarted its network
manager in the same second as both workers’ last recorded polls. Both processes appear
to have stalled waiting for HTTP responses. The deployed PHP client has no total request
deadline. Its retry logic runs only after cURL returns. This explains how one brief
interruption could remove two of six workers for over a week.

**Confidence.** The timing and failure to make progress are well supported. The particular
network event that stranded both requests is an inference. Starting networkd does not by
itself establish carrier loss, dropped packets or a broken connection. The VM's IP stayed
the same. There was no packet capture or PHP stack trace from the incident. The original
DOMserver and MariaDB containers were recreated on December 10, so their Docker logs no
longer cover December 6. The current backup rotation also does not reach that far.

## Timeline

Times are UTC. The last poll was at 06:43:14 Tehran time. MariaDB uses UTC, confirmed by
comparing NOW() and UTC_TIMESTAMP(). The last poll timestamps were recorded before recovery
in the [December 13 benchmark](domserver-measurements.md#cross-checks-and-limitations).

| Date | Time | Evidence |
|---|---|---|
| Dec 5 | 15:58:45 | Start of acm4's current boot. No VM reboot at the outage. |
| Dec 6 | 03:09:07 | apt-daily-upgrade started on acm4. The package log includes systemd 255.4-1ubuntu8.17 → 255.4-1ubuntu8.18 and libc updates. |
| Dec 6 | 03:10:08 and 03:11:13 | networkd started twice during upgrades. containerd also restarted around 03:11:12. Polls continued after these events. |
| Dec 6 | 03:13:12.141 | systemd re-execution requested by apt-daily-upgrade.service. |
| Dec 6 | 03:13:13.682 | systemd-networkd stopped. |
| Dec 6 | **03:13:14** | Both acm4 workers last seen by the DOMserver. networkd started at .003, reported the Ethernet and Docker bridge links up and reacquired the same DHCP address at .187. |
| Dec 6 | 03:14:50 and 03:15:21 | Two further networkd starts. apt-daily-upgrade finished at 03:24:09. |
| Dec 13 | before recovery | Both processes sleeping in poll with established HTTP connections. Fresh API requests from each container worked. No queued work when restarting. |
| Dec 13 | 14:03:54 and 14:04:58 | Docker logged a forced stop for each worker after 60 seconds without a clean exit on SIGTERM. Each restarted and registered within seconds. |
| Dec 14 | 16:34–16:35 | Repeat C++ replay ran 50 tests per worker across all six, including both acm4 workers. Queue drained. |

The acm1 journal showed no corresponding network restart, reboot or kernel OOM event
in the incident window. Neither peer judgehost restarted networkd at that time. acm2 had
already finished its upgrade. acm3 had three earlier networkd starts without a prolonged
stall. An upgrade alone does not reliably reproduce the fault.

## Why the stall persisted

- Both installed copies of `lib/judge/judgedaemon.main.php` matched the local fork at
  `9.0.2-acpc.2`, SHA-256 `1dd29a454423a87b1c1e5e40addd529c2bf91f44d5e06f76557636253db1c4c9`.
  The same file is unchanged in acpc.3.
- In `judge/judgedaemon.main.php`, `setup_curl_handle` sets no transfer deadline.
  `request` waits at `curl_exec` (line 157) before retrying. The idle loop calls it for
  `judgehosts/fetch-work` (line 782). Repeated identical fetch-work requests suppress
  duplicate logging. The last December 5 log entries show the idle poll path. There was
  no recorded retry or reconnect through recovery. Log silence alone cannot time the stall.
- The API's `JudgehostController::getJudgeTasksAction` saves poll time before returning
  work. The last poll proves the server heard from both workers. It cannot establish
  that the workers received those replies.
- Docker's health check tests for a process. A blocked process can pass, and
  `restart: unless-stopped` needs the process to exit. The [new poll alert](monitoring.md#all-team-judging-metrics-and-missing-judgehosts-deployed-2026-12-13)
  checks progress independently.

## Controlled transport test

We ran [a standalone PHP probe](../tools/capacity/poll_probe.php) under the unprivileged
domjudge user in acm4's first worker. PHP 8.3.6, libcurl 8.5.0, CLI max_execution_time 0.
A loopback responder consumed a dummy multipart POST, withheld its reply and closed
after four seconds. The client mirrored the worker's request options with dummy credentials
and proxies disabled. No DOMjudge requests, live daemon changes or network interruptions.

| Client | Elapsed | cURL result |
|---|---:|---|
| Existing options | 4.002 s | 52, peer closed without sending a reply |
| With a 1 s test deadline | 1.002 s | 28, timed out |

This checks the response-wait mechanism only. One second is an experimental control,
not a proposed production timeout.

## How to repeat the checks

Use the usual Vault options or become prompt. The probe runs even in check mode. It is
restricted to one test judgehost and has an external 20-second limit.

```sh
ansible-playbook tools/capacity/poll_probe.yml --limit vm.acm4 --check --diff --ask-become-pass
ansible-playbook tools/capacity/domserver_status.yml --limit vm.acm1 --check --diff --ask-become-pass
git -C ../domjudge-2026 show 9.0.2-acpc.2:judge/judgedaemon.main.php | sha256sum
```

Read-only inspection on acm4 used the following journal and log filters. The dpkg log uses
local time. Compare boot and networkd timestamps with acm1 and the other judgehosts.

```sh
sudo journalctl --utc --list-boots
sudo journalctl --utc -o short-iso-precise --since '2026-12-06 03:09 UTC' --until '2026-12-06 03:25 UTC' \
  -u apt-daily-upgrade -u systemd-networkd -u docker -u containerd
sudo journalctl --utc --since '2026-12-13 14:02 UTC' --until '2026-12-13 14:06 UTC' -u docker | grep 'failed to exit'
sudo zgrep -h '^2026-12-06 06:4' /var/log/dpkg.log* | grep -E 'upgrade (systemd|libc6)'
cd /opt/domjudge-compose
for worker in judgehost-1 judgehost-2; do
  sudo docker compose exec -T "$worker" sh -c '
    cd /opt/domjudge/judgehost
    sha256sum lib/judge/judgedaemon.main.php
    grep -nE "CURLOPT_|curl_exec|judgehosts/fetch-work" lib/judge/judgedaemon.main.php
    grep -E "^\[Dec (0[5-9]|1[0-2]) " log/judge.*-[12].log | tail -6'
done
```

## Prevention

Keep the deployed poll alerts and [serial recovery](domjudge.md#recover-a-silent-judgehost).
Before a restart, preserve a poll snapshot, active tasks, socket timers and daemon logs.
Schedule routine upgrades outside the contest and verify all workers afterward. Docker
package holds alone cannot prevent a networking restart during other package upgrades.

For the next judgehost image, test a bounded fetch-work request and reconciliation of any
tasks assigned before a reply was lost. A blind retry can leave work assigned on the server.
Check the normal idle and loaded request times before picking a deadline. Test loss of the
response after assignment on a disposable deployment. Keep different limits for large file
transfers. No changes were made to timeouts, upgrade policy or automatic restart behavior.
