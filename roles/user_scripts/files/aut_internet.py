#!/usr/bin/env python3
"""Check AUT Internet login and optionally switch accounts. Python 3, no packages.

Run on the machine whose Internet session you want to manage:
    python3 aut_internet.py
    python3 aut_internet.py --status

Cookies use ~/.aut-cookies (compatible with the earlier curl command).
Passwords are prompted invisibly and never written to disk or command arguments.
"""

import argparse
import fcntl
import getpass
from html.parser import HTMLParser
from http.cookiejar import MozillaCookieJar
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import (
    build_opener, HTTPCookieProcessor, HTTPRedirectHandler, Request,
)

PORTAL = "https://internet.aut.ac.ir/"
LOGIN = "https://login.aut.ac.ir/login"
HOSTS = {"internet.aut.ac.ir", "login.aut.ac.ir"}


def trusted_url(url):
    p = urlsplit(url)
    return (p.scheme == "https" and p.hostname in HOSTS
            and p.port in (None, 443) and not p.username and not p.password)


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted_url(newurl):
            raise RuntimeError("Portal redirected outside the expected AUT HTTPS hosts.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class PortalPage(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.texts = []
        self.links = []
        self.inputs = set()
        self.login_form = False
        self.anchor = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.anchor = [attrs.get("href", ""), []]
        elif tag == "input":
            self.inputs.add(attrs.get("name", ""))
        elif tag == "form":
            self.login_form |= urljoin(PORTAL, attrs.get("action", "")) == LOGIN

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            self.links.append((self.anchor[0], " ".join(self.anchor[1])))
            self.anchor = None

    def handle_data(self, data):
        text = " ".join(data.split())
        if text:
            self.texts.append(text)
            if self.anchor is not None:
                self.anchor[1].append(text)

    @property
    def username(self):
        for index, text in enumerate(self.texts):
            match = re.fullmatch(
                r"(?:نام\s*کاربری|username|user\s*name)\s*[:：]\s*(.*)",
                text, re.IGNORECASE,
            )
            if match:
                value = match.group(1) or (
                    self.texts[index + 1] if index + 1 < len(self.texts) else ""
                )
                if re.fullmatch(r"[A-Za-z0-9_.+@-]+", value):
                    return value
        return None

    @property
    def state(self):
        if self.username:
            return "logged_in"
        if self.login_form and {"username", "password"} <= self.inputs:
            return "logged_out"
        return "unknown"

    def current_logout_url(self, base):
        # Only the labelled main logout button; device-table links are ignored.
        matches = []
        for href, label in self.links:
            if label == "خروج از اینترنت" or label.lower() in (
                "logout", "log out", "logout from internet", "log out of internet",
            ):
                url = urljoin(base, href)
                if trusted_url(url) and urlsplit(url).path.startswith("/logout/"):
                    matches.append(url)
        if len(set(matches)) != 1:
            raise RuntimeError("Cannot identify this machine's logout button safely.")
        return matches[0]


class Portal:
    def __init__(self, cookie_path):
        self.path = cookie_path
        self.cookies = MozillaCookieJar(str(cookie_path))
        if cookie_path.exists():
            self.cookies.load(ignore_discard=True, ignore_expires=False)
            os.chmod(cookie_path, 0o600)
        self.opener = build_opener(SafeRedirect(), HTTPCookieProcessor(self.cookies))

    def save_cookies(self):
        fd, name = tempfile.mkstemp(prefix=".aut-cookies-", dir=self.path.parent)
        os.close(fd)
        try:
            self.cookies.save(name, ignore_discard=True, ignore_expires=False)
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def request(self, url, fields=None):
        if not trusted_url(url):
            raise RuntimeError("Refusing an unexpected portal address.")
        body = urlencode(fields).encode("utf-8") if fields is not None else None
        request = Request(url, data=body, headers={
            "User-Agent": "AUT-Internet-CLI/1.0",
            "Cache-Control": "no-cache",
        })
        with self.opener.open(request, timeout=25) as response:
            data = response.read(2 * 1024 * 1024 + 1)
            if len(data) > 2 * 1024 * 1024:
                raise RuntimeError("Portal response is unexpectedly large.")
            charset = response.headers.get_content_charset() or "utf-8"
            page = PortalPage(data.decode(charset, errors="replace"))
            final_url = response.geturl()
        self.save_cookies()
        return page, final_url


def normalized(username):
    value = username.lower()
    return value[:-10] if value.endswith("@aut.ac.ir") else value


def run(portal, status_only=False, username=None, password=None, confirm=False):
    page, url = portal.request(PORTAL)
    if page.state == "unknown":
        raise RuntimeError("Unrecognized portal page; login state cannot be confirmed.")
    if page.state == "logged_in":
        print("Logged in as: " + page.username)
    else:
        print("Not logged in to AUT Internet.")
    if status_only:
        return 0 if page.state == "logged_in" else 1

    switching = page.state == "logged_in"
    prompt = ("Log out this machine and log in with new credentials? [y/N]: "
              if switching else "Log in now? [Y/n]: ")
    answer = "yes" if confirm else input(prompt).strip().lower()
    if (switching and answer not in ("y", "yes")) or (
        not switching and answer not in ("", "y", "yes")
    ):
        print("Session unchanged.")
        return 0

    # Gather credentials before logout so cancelling the prompt preserves access.
    user = (username if username is not None else input(
        "AUT username (before @aut.ac.ir): "
    )).strip()
    if user.lower().endswith("@aut.ac.ir"):
        user = user[:-10]
    if not re.fullmatch(r"[A-Za-z0-9_.+-]+", user):
        raise RuntimeError("Enter a valid AUT username; session unchanged.")
    if password is None:
        password = getpass.getpass("AUT password: ")
    if not password:
        raise RuntimeError("Empty password; session unchanged.")

    if switching:
        portal.request(page.current_logout_url(url))
        check, _ = portal.request(PORTAL)
        if check.state != "logged_out":
            raise RuntimeError("Logout could not be confirmed; new login was not attempted.")
        print("This machine's previous Internet session has been logged out.")

    try:
        portal.request(LOGIN, {
            "username": user, "password": password, "dst": "",
            "popup": "false", "erase-cookie": "false",
        })
    finally:
        password = None
    # Re-query status rather than assuming a successful HTTP POST means login.
    check, _ = portal.request(PORTAL)
    if check.state != "logged_in":
        raise RuntimeError("Login was not confirmed. Check credentials or the portal in a browser.")
    if normalized(check.username) != normalized(user):
        raise RuntimeError("Requested account was not confirmed. Portal reports: " + check.username)
    print("Logged in successfully as: " + check.username)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true", help="Check only; never log in or out")
    parser.add_argument("--username", help="AUT username for non-interactive use")
    parser.add_argument("--password-stdin", action="store_true", help="Read the password from standard input")
    parser.add_argument("--yes", action="store_true", help="Confirm login or account switch")
    args = parser.parse_args()
    noninteractive = args.username is not None or args.password_stdin or args.yes
    if noninteractive and not (args.username and args.password_stdin and args.yes):
        parser.error("Non-interactive login requires --username, --password-stdin, and --yes together.")
    if args.status and noninteractive:
        parser.error("--status cannot be combined with login options.")
    if not args.status and not noninteractive and not sys.stdin.isatty():
        parser.error("Run interactively in a terminal, or use --status.")
    password = sys.stdin.readline().rstrip("\r\n") if args.password_stdin else None
    if args.password_stdin and not password:
        parser.error("No password was received on standard input.")
    os.umask(0o077)
    try:
        with open(Path.home() / ".aut-internet.lock", "a") as lock:
            os.chmod(lock.name, 0o600)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another copy of this script is running.")
            return run(
                Portal(Path.home() / ".aut-cookies"), args.status,
                username=args.username, password=password, confirm=args.yes,
            )
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
    except HTTPError as error:
        print("Portal returned HTTP " + str(error.code) + ".", file=sys.stderr)
    except URLError:
        print("Cannot reach the AUT portal. Check network connectivity and TLS certificates.", file=sys.stderr)
    except (RuntimeError, OSError, ValueError) as error:
        print("Error: " + str(error), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
