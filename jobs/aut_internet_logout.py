#!/usr/bin/env python3
"""Log this VM out of AUT's internet portal (workflows/aut-internet-logout.yml): loads the supplied
~/scipts/aut_internet.py, which has no logout-only option, and presses its "logout from internet" button.
Prints "logged out" or "not logged in". Touches only this VM's session."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path.home() / "scipts"))
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader("aut", str(Path.home() / "scipts/aut_internet.py"))
s = importlib.util.spec_from_loader("aut", l); a = importlib.util.module_from_spec(s); l.exec_module(a)
p = a.Portal(Path.home() / ".aut-cookies")
page, url = p.request(a.PORTAL)
if page.state != "logged_in":
    print("not logged in"); sys.exit(0)
p.request(page.current_logout_url(url))
check, _ = p.request(a.PORTAL)
print("logged out" if check.state == "logged_out" else "state: " + check.state)
