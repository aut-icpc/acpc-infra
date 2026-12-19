"""Preserve unmanaged sshd settings, including all Match sections."""
import re

BEGIN = "# BEGIN ACM ANSIBLE SSH"
END = "# END ACM ANSIBLE SSH"
DIRECTIVES = {"port", "pubkeyauthentication", "passwordauthentication",
              "kbdinteractiveauthentication", "authenticationmethods"}


def acm_sshd_base(original):
    original = re.sub(r"(?ms)^" + re.escape(BEGIN) + r"\n.*?^" + re.escape(END) + r"\n?", "", original)
    preserved = []
    in_match = False
    include = "Include /etc/ssh/sshd_config.d/*.conf"
    included = False
    for line in original.splitlines():
        keyword = re.split(r"[\s=]+", line.strip(), maxsplit=1)[0].lower()
        if keyword == "match":
            in_match = True
        if not in_match and line.strip().lower() == include.lower():
            included = True
        if in_match or keyword not in DIRECTIVES:
            preserved.append(line)
    if not included:
        preserved.insert(0, include)
    return "\n".join(preserved) + "\n"


def acm_sshd_dropin(ports):
    managed = [BEGIN] + [f"Port {int(port)}" for port in ports]
    managed += ["PubkeyAuthentication yes", "PasswordAuthentication no",
                "KbdInteractiveAuthentication no", "AuthenticationMethods publickey", END]
    return "\n".join(managed) + "\n"


class FilterModule:
    def filters(self):
        return {"acm_sshd_base": acm_sshd_base, "acm_sshd_dropin": acm_sshd_dropin}
