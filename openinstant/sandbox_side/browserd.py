#!/usr/bin/env python3
"""Browser service that runs INSIDE the sandbox.

Default mode "chrome": real (headful) Chromium on a virtual screen (Xvfb), started like a
normal desktop Chrome - no --headless, no --enable-automation - then driven over CDP.
Sites see a normal browser (navigator.webdriver is false). Mode "headless" is for quick local tests.
Driven over HTTP on 127.0.0.1 with a bearer token, through bctl.py. It never returns typed
secret values, and it blacks out secret fields in screenshots.
"""
from __future__ import annotations

import hmac
import json
import os
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

HOME = Path(os.environ.get("SBX_HOME", str(Path.home() / ".sbx")))
PORT = int(os.environ.get("SBX_BROWSER_PORT", "9333"))
TOKEN = (HOME / "token").read_text().strip()
SHOT = HOME / "shot.png"

SECRET_FIELDS = (
    'input[type=password], input[autocomplete="one-time-code"], input[autocomplete^="cc-"], '
    '[data-sbx-secret], input[name*="card" i], input[name*="cvc" i], input[name*="cvv" i], '
    'input[name*="otp" i], input[name*="code" i]'
)
MASK_CSS = SECRET_FIELDS + (
    " { color: transparent !important; text-shadow: none !important;"
    " background: #333 !important; caret-color: transparent !important; }"
)

ELEMENTS_JS = """() => {
  const out = [];
  const visible = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const selectorOf = e => {
    if (e.id) return '#' + CSS.escape(e.id);
    const name = e.getAttribute('name');
    if (name) return e.tagName.toLowerCase() + '[name="' + name.replace(/"/g, '\\\\"') + '"]';
    return null; };
  const labelOf = e => (e.labels && e.labels.length ? e.labels[0].innerText.trim()
    : (e.getAttribute('aria-label') || e.getAttribute('placeholder') || ''));
  for (const e of document.querySelectorAll('input, textarea, select, button, a[href], [role=button]')) {
    if (out.length >= 80 || !visible(e)) continue;
    const tag = e.tagName.toLowerCase(), type = (e.getAttribute('type') || '').toLowerCase();
    if (type === 'hidden') continue;
    const item = {kind: tag, type: type, selector: selectorOf(e)};
    if (tag === 'a' || tag === 'button' || type === 'submit' || e.getAttribute('role') === 'button') {
      item.text = (e.innerText || e.value || '').trim().slice(0, 80);
    } else {
      item.label = labelOf(e).slice(0, 80);
      if (type === 'radio' || type === 'checkbox') { item.checked = e.checked; item.value = e.value; }
    }
    out.push(item);
  }
  return out; }"""

BUTTON_TEXTS_JS = """() => Array.from(document.querySelectorAll(
  'button, input[type=submit], input[type=button], a[href], [role=button]'))
  .map(e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim())
  .filter(t => t).slice(0, 100)"""

DESCRIBE_JS = """e => ({tag: e.tagName.toLowerCase(), type: (e.getAttribute('type') || '').toLowerCase(),
  text: (e.innerText || '').trim().slice(0, 200),
  value: ['submit', 'button'].includes((e.getAttribute('type') || '').toLowerCase()) ? (e.value || '') : '',
  aria: e.getAttribute('aria-label') || '',
  form_action: e.form ? (e.form.getAttribute('action') || '') : ''})"""

if Path("/ms-playwright").is_dir():  # where the sbx-browser image installs Chromium
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/ms-playwright")

MODE = os.environ.get("SBX_BROWSER_MODE", "chrome")
CDP_PORT = int(os.environ.get("SBX_CDP_PORT", "9222"))
# Only wiring flags, nothing that changes what a site sees.
CHROME_FLAGS = [
    f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
    "--no-first-run", "--no-default-browser-check", "--window-size=1365,900", "--password-store=basic",
    f"--renderer-process-limit={os.environ.get('SBX_RENDERERS', '2')}",  # sites share page processes
]
# Lite: Chrome's own background work off and no autoplaying video/audio. Sites cannot see these.
if os.environ.get("SBX_LITE", "1") == "1":
    CHROME_FLAGS += [
        "--disable-background-networking", "--disable-component-update", "--disable-sync",
        "--disable-default-apps", "--no-pings", "--disable-breakpad", "--metrics-recording-only",
        "--disable-features=Translate,OptimizationHints,MediaRouter,AutofillServerCommunication",
        "--autoplay-policy=user-gesture-required",
    ]
if os.environ.get("SBX_NO_IMAGES") == "1":  # lightest, but breaks image captchas and QR codes
    CHROME_FLAGS.append("--blink-settings=imagesEnabled=false")
if os.environ.get("SBX_NO_GPU") == "1":  # no software GPU emulation; sites can notice WebGL is missing
    CHROME_FLAGS.append("--disable-gpu")
MAX_TABS = int(os.environ.get("SBX_MAX_TABS", "2"))
children: list[subprocess.Popen] = []


def start_real_chrome(executable: str) -> bool:
    """Start Xvfb + Chromium; returns True if Chrome's own sandbox is on."""
    display = os.environ.get("SBX_DISPLAY", ":99")
    children.append(subprocess.Popen(["Xvfb", display, "-screen", "0", "1365x900x24", "-nolisten", "tcp"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    env = {**os.environ, "DISPLAY": display}
    log = open(HOME / "chrome.log", "ab")
    # One fixed profile on disk (not /tmp: that is memory), so logins and cookies survive a browser
    # restart inside a saved session. Stale lock files from an unclean stop are removed first.
    # (Chromium exits silently with code 0 when it cannot write its profile, e.g. on a full disk.)
    profile = HOME / "chrome-profile"
    profile.mkdir(mode=0o700, exist_ok=True)
    for lock in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        (profile / lock).unlink(missing_ok=True)
    base = [executable, f"--user-data-dir={profile}", *CHROME_FLAGS]
    # Chrome's own sandbox first. Only if it cannot start inside this microVM, run without it
    # (the microVM is then the isolation layer) and report that in 'fingerprint'.
    notes = []
    for extra in ([], ["--no-sandbox"]):
        chrome = subprocess.Popen(base + extra + ["about:blank"], env=env, stdout=log, stderr=log)
        started = time.monotonic()
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/version", timeout=1)
                children.append(chrome)
                return not extra
            except OSError as err:
                last = err
                if chrome.poll() is not None:
                    break
                time.sleep(0.5)
        notes.append(f"{extra or 'with sandbox'}: exit={chrome.poll()} after {time.monotonic() - started:.1f}s, last={last}")
        chrome.kill()
    raise RuntimeError("Chromium did not start: " + " | ".join(notes))


def _record_crash(exc_type, exc, tb):
    import traceback
    (HOME / "browserd.err").write_text("".join(traceback.format_exception(exc_type, exc, tb)))


import sys  # noqa: E402

sys.excepthook = _record_crash
pw = sync_playwright().start()
if MODE == "headless":
    CHROME_SANDBOX = None
    browser = pw.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
    first_page = context.new_page()
else:
    CHROME_SANDBOX = start_real_chrome(pw.chromium.executable_path)
    browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
    context = browser.contexts[0]
    first_page = context.pages[0] if context.pages else context.new_page()
state = {"page": first_page}

# Logins restored from a backup: cookies saved by 'export_cookies' come back into the live browser.
_saved_cookies = HOME / "chrome-profile" / "sbx-cookies.json"
if MODE != "headless" and _saved_cookies.exists():
    try:
        context.add_cookies(json.loads(_saved_cookies.read_text()))
    except Exception:  # a bad backup must not stop the browser
        pass
    _saved_cookies.unlink(missing_ok=True)


def _on_new_page(new_page):
    """Follow the newest tab, and close the oldest ones so at most MAX_TABS stay open (saves memory)."""
    state["page"] = new_page
    for old in context.pages[:-MAX_TABS]:
        try:
            old.close()
        except PWError:
            pass


context.on("page", _on_new_page)


_prepared: set[int] = set()


def page():
    current = state["page"]
    if id(current) not in _prepared:  # once per page: timeout + auto-dismiss alert/confirm dialogs
        current.set_default_timeout(20000)
        current.on("dialog", lambda dialog: dialog.dismiss())
        _prepared.add(id(current))
    return current


def frames():
    """The main page plus only visible, reasonably large iframes (e.g. card payment boxes).
    Hidden ad/tracker iframes are skipped: scanning them made every read take ~6 s on busy sites."""
    current = page()
    main = current.main_frame
    useful = [main]
    for f in current.frames:
        if f is main or not f.url.startswith("http"):
            continue
        try:
            box = f.frame_element().bounding_box()
        except PWError:
            continue
        if box and box["width"] >= 150 and box["height"] >= 40:
            useful.append(f)
    return useful[:6]


def locate(target: str):
    """Find an element by CSS selector (any frame), else by visible text, label or placeholder."""
    target = (target or "").strip()
    if not target:
        raise ValueError("empty target")
    for frame in frames():
        try:
            loc = frame.locator(target)
            if loc.count() > 0:
                return loc.first
        except PWError:
            break  # not valid CSS, fall through to text matching
    getters = (
        lambda f: f.get_by_role("button", name=target),
        lambda f: f.get_by_role("link", name=target),
        lambda f: f.get_by_label(target),
        lambda f: f.get_by_placeholder(target),
        lambda f: f.get_by_text(target),
    )
    for frame in frames():
        for getter in getters:
            try:
                loc = getter(frame)
                if loc.count() > 0:
                    return loc.first
            except PWError:
                continue
    raise LookupError(f"nothing matches {target!r} (tried CSS selector, button, link, label, placeholder, text)")


# Short wait for network calm after a page action: 0.8 s keeps pages reliable without slowing every step
# (3 s made busy sites like hotels ~2x slower: they never go fully quiet).
IDLE_WAIT_MS = int(os.environ.get("SBX_IDLE_WAIT_MS", "800"))


CONSENT_JS = """() => {
  const boxes = document.querySelectorAll('#onetrust-banner-sdk, #onetrust-consent-sdk, [id*="cookie" i],'
    + ' [class*="cookie" i], [id*="consent" i], [class*="consent" i], [id*="didomi" i], [aria-label*="cookie" i],'
    + ' [id*="privacy" i], [class*="privacy" i], [id*="gdpr" i], [class*="gdpr" i]');
  const ok = /^(accept|accept all|accept all cookies|accept cookies|allow all|allow|agree|i agree|got it|ok|okay|موافق|قبول|قبول الكل)$/i;
  for (const box of boxes) {
    for (const b of box.querySelectorAll('button, [role=button], a')) {
      const t = (b.innerText || b.value || '').trim(), r = b.getBoundingClientRect();
      if (t && ok.test(t) && r.width > 0 && r.height > 0) { b.click(); return t; }
    }
  }
  return null; }"""


def accept_cookie_banner():
    """Click 'Accept' inside a cookie/consent banner, so the agent never spends steps on it."""
    for frame in frames():
        try:
            if frame.evaluate(CONSENT_JS):
                return
        except PWError:
            continue


def settle():
    """Wait until the page has loaded, then briefly until network requests calm down (dynamic pages)."""
    for state, ms in (("domcontentloaded", 15000), ("networkidle", IDLE_WAIT_MS)):
        if ms <= 0:
            continue
        try:
            page().wait_for_load_state(state, timeout=ms)
        except PWError:  # a page that never goes idle (live updates) is fine: carry on
            pass
    accept_cookie_banner()


def summary():
    """A short view of the page, returned with every action so the agent rarely needs a separate read."""
    r = a_read({}, None)
    return {"url": r["url"], "title": r["title"], "text": r["text"][:800], "elements": r["elements"][:25]}


def a_ping(req, secret):
    return {"pong": True}


def a_goto(req, secret):
    page().goto(req["url"], wait_until="domcontentloaded", timeout=30000)
    settle()
    return {"page": summary()}


def a_back(req, secret):
    page().go_back(wait_until="domcontentloaded", timeout=15000)
    return {"url": page().url}


def a_describe(req, secret):
    return {"element": locate(req["target"]).evaluate(DESCRIBE_JS)}


def a_click(req, secret):
    locate(req["target"]).click()
    settle()
    return {"page": summary()}


def a_type(req, secret):
    loc = locate(req["target"])
    loc.fill(req.get("text", ""))
    if req.get("press_enter"):
        loc.press("Enter")
        settle()
        return {"page": summary()}
    return {"url": page().url}


_NOT_TEXT = ":not([type=checkbox]):not([type=radio]):not([type=hidden]):not([type=submit]):not([type=search])"
# Username/email/phone boxes only - never a checkbox like noon's "facet-brand-login" filter (found while tracking).
USER_FIELDS = ", ".join(f"{s}{_NOT_TEXT}" for s in (
    "input[type=email]", "input[autocomplete=username]", "input[autocomplete=email]", "input[type=tel]",
    "input[name*=email i]", "input[name*=user i]", "input[name*=login i]", "input[id*=email i]", "input[id*=user i]"))


def visible_first(selector):
    for frame in frames():
        loc = frame.locator(selector)
        for i in range(min(loc.count(), 5)):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    return None


def a_login(req, secret):
    """Sign in on the current page with a saved login (one-page or two-page forms like Google's).
    The secret is JSON {"user", "password"}; values are never returned."""
    creds = json.loads(secret or "{}")
    filled = []
    user_box, pass_box = visible_first(USER_FIELDS), visible_first("input[type=password]")
    if user_box and creds.get("user"):
        user_box.fill(creds["user"])
        filled.append("username")
        if not pass_box:  # two-page sign-in: send the username, wait for the password page
            user_box.press("Enter")
            settle()
            for _ in range(12):
                pass_box = visible_first("input[type=password]")
                if pass_box:
                    break
                page().wait_for_timeout(500)
    if pass_box and creds.get("password"):
        pass_box.fill(creds["password"])
        pass_box.evaluate("e => e.setAttribute('data-sbx-secret', '1')")
        pass_box.press("Enter")
        settle()
        filled.append("password")
    if not filled:
        raise LookupError("no sign-in form found on this page")
    return {"filled": filled, "page": summary()}


def a_fill_secret(req, secret):
    if not secret:
        raise ValueError("no secret value was provided")
    # Keep hold of the element itself: re-finding it by label can fail once the page changes the label
    # after typing (noon's floating labels cost a 20 s timeout before this).
    field = locate(req["target"]).element_handle(timeout=10000)
    field.fill(secret)
    try:
        field.evaluate("e => e.setAttribute('data-sbx-secret', '1')")
    except PWError:
        pass
    return {"filled": req["target"]}


def a_press(req, secret):
    page().keyboard.press(req["key"])
    settle()
    return {"url": page().url}


def a_read(req, secret):
    try:
        text = page().inner_text("body")
    except PWError:
        text = ""
    elements = []
    for index, frame in enumerate(frames()):
        try:
            for item in frame.evaluate(ELEMENTS_JS):
                if index:
                    item["frame"] = index
                elements.append(item)
        except PWError:
            continue
    return {"url": page().url, "title": page().title(), "text": text[:4000], "elements": elements[:60]}


def a_button_texts(req, secret):
    texts = []
    for frame in frames():
        try:
            texts.extend(frame.evaluate(BUTTON_TEXTS_JS))
        except PWError:
            continue
    return {"texts": texts[:150]}


CARD_FILLED_JS = """() => Array.from(document.querySelectorAll(
  'input[autocomplete^="cc-number"], input[name*="cardnumber" i], input[name*="card_number" i], input[name*="cc-number" i]'))
  .some(e => (e.value || '').replace(/\\D/g, '').length >= 12)"""


def a_payment_form_filled(req, secret):
    filled = False
    for frame in frames():
        try:
            filled = filled or bool(frame.evaluate(CARD_FILLED_JS))
        except PWError:
            continue
    return {"filled": filled}


def a_screenshot(req, secret):
    styles = []
    for frame in frames():
        try:
            styles.append(frame.add_style_tag(content=MASK_CSS))
        except PWError:
            continue
    try:
        page().screenshot(path=str(SHOT), full_page=False)
    finally:
        for style in styles:
            try:
                style.evaluate("e => e.remove()")
            except PWError:
                pass
    return {"path": str(SHOT), "url": page().url}


def a_wait_change(req, secret):
    """Watch the page until the URL or title changes, or until some text appears (max 3 minutes).
    Used after the user approves something on their phone (UAE PASS, Google prompts...)."""
    limit = min(int(req.get("timeout_ms", 60000)), 180000) / 1000
    until = (req.get("until_text") or "").strip().lower()
    start_url, start_title = page().url, page().title()
    started = time.monotonic()
    while time.monotonic() - started < limit:
        page().wait_for_timeout(2000)
        try:
            url, title = page().url, page().title()
            text = page().inner_text("body").lower() if until else ""
        except PWError:  # page is navigating right now: that counts as a change
            continue
        if (until and until in text) or (not until and (url != start_url or title != start_title)):
            return {"changed": True, "url": url, "title": title, "waited_s": round(time.monotonic() - started)}
    return {"changed": False, "url": page().url, "title": page().title(), "waited_s": round(limit)}


def a_wait(req, secret):
    page().wait_for_timeout(min(int(req.get("ms", 1000)), 10000))
    return {"url": page().url}


def a_fingerprint(req, secret):
    seen = page().evaluate("() => ({webdriver: navigator.webdriver, userAgent: navigator.userAgent})")
    return {**seen, "mode": MODE, "chrome_sandbox": CHROME_SANDBOX}


def a_export_cookies(req, secret):
    """Write all live cookies into the profile folder, so a profile backup has the newest logins."""
    cookies = context.cookies()
    _saved_cookies.write_text(json.dumps(cookies))
    _saved_cookies.chmod(0o600)
    return {"cookies": len(cookies)}


def a_quit(req, secret):
    return {"bye": True}


ACTIONS = {name[2:]: fn for name, fn in globals().items() if name.startswith("a_")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # never log request bodies
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + TOKEN):
            return self._send(401, {"ok": False, "error": "unauthorized"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self._send(400, {"ok": False, "error": "bad json"})
        secret = req.pop("secret", None)
        action = ACTIONS.get(req.get("action", ""))
        if action is None:
            return self._send(400, {"ok": False, "error": f"unknown action {req.get('action')!r}"})
        try:
            self._send(200, {"ok": True, **action(req, secret)})
        except Exception as exc:  # report every failure to the caller, with secrets removed
            message = f"{type(exc).__name__}: {exc}"
            if secret:
                message = message.replace(secret, "[REDACTED]")
            self._send(200, {"ok": False, "error": message[:600]})
        if action is a_quit:
            threading.Thread(target=self.server.shutdown, daemon=True).start()


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    try:
        server.serve_forever()
    finally:
        browser.close()
        pw.stop()
        for child in children:
            child.terminate()
