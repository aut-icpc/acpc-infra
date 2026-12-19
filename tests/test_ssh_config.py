import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("ssh_config", Path(__file__).parents[1] / "filter_plugins/ssh_config.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ConfigTests(unittest.TestCase):
    def test_global_duplicates_removed_and_match_preserved(self):
        source = "Port 22\n  Port=2222\nPasswordAuthentication yes\nInclude /etc/ssh/sshd_config.d/*.conf\nMatch User backup\n  PasswordAuthentication yes\n"
        result = module.acm_sshd_base(source)
        self.assertNotIn("Port 22", result.splitlines())
        self.assertNotIn("Port=2222", result)
        self.assertIn("Include /etc/ssh/sshd_config.d/*.conf", result)
        self.assertIn("Match User backup\n  PasswordAuthentication yes", result)

    def test_repeat_and_transition_are_idempotent(self):
        source = "# server settings\nUsePAM yes\n"
        staged = module.acm_sshd_dropin([22, 2222])
        final = module.acm_sshd_dropin([2222])
        self.assertIn("Port 22", staged.splitlines())
        self.assertNotIn("Port 22", final.splitlines())
        self.assertIn("AuthenticationMethods publickey", final)
        base = module.acm_sshd_base(staged + source)
        self.assertEqual(base, module.acm_sshd_base(source))
        self.assertEqual(base, module.acm_sshd_base(base))
        self.assertEqual(base.count("Include /etc/ssh/sshd_config.d/*.conf"), 1)
        self.assertNotIn("Port ", base)
