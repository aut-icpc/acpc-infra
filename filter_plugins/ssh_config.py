"""Preserve unmanaged sshd settings, including all Match sections."""
import re

BEGIN = "# BEGIN ACM ANSIBLE SSH"
END = "# END ACM ANSIBLE SSH"
DIRECTIVES = {"port", "pubkeyauthentication", "passwordauthentication",
              "kbdinteractiveauthentication", "authenticationmethods"}


def acm_sshd_config(original, ports):
    original = re.sub(r"(?ms)^" + re.escape(BEGIN) + r"\n.*?^" + re.escape(END) + r"\n?", "", original)
    preserved = []
    in_match = False
    for line in original.splitlines():
        keyword = re.split(r"[\s=]+", line.strip(), maxsplit=1)[0].lower()
        if keyword == "match":
            in_match = True
        if in_match or keyword not in DIRECTIVES:
            preserved.append(line)
    managed = [BEGIN] + [f"Port {int(port)}" for port in ports]
    managed += ["PubkeyAuthentication yes", "PasswordAuthentication no",
                "KbdInteractiveAuthentication no", "AuthenticationMethods publickey", END]
    return "\n".join(managed + preserved) + "\n"


class FilterModule:
    def filters(self):
        return {"acm_sshd_config": acm_sshd_config}
