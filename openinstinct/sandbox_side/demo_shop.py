#!/usr/bin/env python3
"""DEMO SHOP: a fake store for safe end-to-end tests. Standard library only, no real payments.

Flow: sign in (demo / password) -> 6-digit code "sent by email" (written to SBX_DEMO_INBOX)
-> account -> save a card (Luhn-checked, only brand + last 4 kept) -> shop -> checkout -> order.
Listens on 127.0.0.1:SBX_DEMO_PORT (default 8080).
"""
from __future__ import annotations

import html
import os
import re
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

PORT = int(os.environ.get("SBX_DEMO_PORT", "8080"))
INBOX_FILE = Path(os.environ.get("SBX_DEMO_INBOX", str(Path.home() / ".sbx" / "demo_inbox.txt")))
USER = os.environ.get("SBX_DEMO_USER", "demo")
PASSWORD = os.environ.get("SBX_DEMO_PASSWORD", "demo-pass-123")
PRODUCTS = {"mug": ("Test Mug", 2500), "tee": ("Test T-shirt", 6000)}
SESSIONS: dict[str, dict] = {}


def luhn_ok(number: str) -> bool:
    digits = [int(d) for d in number]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return len(digits) >= 12 and total % 10 == 0


def brand(number: str) -> str:
    return {"4": "Visa", "5": "Mastercard", "3": "Amex"}.get(number[:1], "Card")


def aed(fils: int) -> str:
    return f"AED {fils / 100:.2f}"


STYLE = """
*{box-sizing:border-box} body{margin:0;background:#F2EEE6;color:#1C1B19;
 font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
header{display:flex;align-items:center;justify-content:space-between;padding:14px 28px;border-bottom:1px solid #1C1B19}
.brand{font:700 17px/1 Georgia,serif;letter-spacing:.3px} .brand span{color:#A3192D}
nav a{color:#1C1B19;text-decoration:none;margin-left:18px;font-size:13px;letter-spacing:.6px;text-transform:uppercase}
.pill{font:600 11px/1 ui-monospace,Menlo,monospace;letter-spacing:.8px;color:#A3192D;border:1px solid #A3192D;
 border-radius:20px;padding:5px 10px;margin-left:18px}
main{max-width:560px;margin:34px auto;padding:0 20px}
h1{font:400 34px/1.15 Georgia,serif;margin:0 0 6px} h2{font:600 12px/1 ui-monospace,Menlo,monospace;
 letter-spacing:1.2px;text-transform:uppercase;color:#6B655C;margin:26px 0 10px}
.card{background:#FBF9F5;border:1px solid #1C1B19;box-shadow:6px 6px 0 #D8D1C4;padding:24px 26px;margin-top:14px}
label{display:block;margin:14px 0 6px;font:600 11px/1 ui-monospace,Menlo,monospace;letter-spacing:1px;
 text-transform:uppercase;color:#6B655C}
input{width:100%;height:44px;padding:0 12px;border:1px solid #CFC7B8;border-radius:8px;background:#fff;font-size:15px}
input[type=radio]{width:auto;height:auto}
.row{display:grid;grid-template-columns:1fr 1fr;gap:14px}
button{margin-top:20px;width:100%;height:46px;border:0;border-radius:8px;background:#A3192D;color:#fff;
 font-weight:600;font-size:15px;cursor:pointer}
ul.saved{list-style:none;padding:0;margin:0} ul.saved li{display:inline-block;background:#FBF9F5;border:1px solid #CFC7B8;
 border-radius:20px;padding:6px 12px;margin:0 8px 8px 0;font-size:13px}
.muted{color:#6B655C} .err{color:#A3192D;font-weight:600} .ok{color:#256B3A;font-weight:600}
a{color:#A3192D}
"""


def layout(title: str, body: str, sess: dict | None = None) -> str:
    who = (f"<a href='/account'>{html.escape(sess['user'])}</a>" if sess and sess.get("user")
           else "<a href='/login'>Sign in</a>")
    return f"""<!doctype html><html><head><meta charset=utf-8><title>{html.escape(title)} - Demo Shop</title>
<style>{STYLE}</style></head><body>
<header><div class=brand>Demo <span>Shop</span></div><nav><a href='/shop'>Shop</a><a href='/orders'>Orders</a>{who}
<span class=pill>TEST ONLY - NO REAL PAYMENTS</span></nav></header>
<main><h1>{html.escape(title)}</h1>{body}</main></body></html>"""


class Shop(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    # ---- helpers
    def session(self) -> tuple[str, dict]:
        match = re.search(r"sid=([a-f0-9]{32})", self.headers.get("Cookie", ""))
        if match and match.group(1) in SESSIONS:
            return match.group(1), SESSIONS[match.group(1)]
        sid = secrets.token_hex(16)
        SESSIONS[sid] = {"cart": [], "cards": [], "orders": [], "fails": 0}
        return sid, SESSIONS[sid]

    def form(self) -> dict[str, str]:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        return {k: v[0] for k, v in parse_qs(raw).items()}

    def reply(self, sid: str, page: str, code: int = 200) -> None:
        data = page.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Set-Cookie", f"sid={sid}; HttpOnly; SameSite=Lax; Path=/")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, sid: str, where: str) -> None:
        self.send_response(303)
        self.send_header("Set-Cookie", f"sid={sid}; HttpOnly; SameSite=Lax; Path=/")
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---- pages
    def do_GET(self):
        sid, s = self.session()
        path = self.path.split("?")[0]
        if path == "/":
            return self.reply(sid, layout("Welcome", "<p><a href='/login'>Sign in</a> · <a href='/shop'>Shop</a></p>", s))
        if path == "/login":
            return self.reply(sid, layout("Sign in", self.login_form(), s))
        if path == "/verify":
            if not s.get("pending"):
                return self.redirect(sid, "/login")
            return self.reply(sid, layout("Verify it's you", self.verify_form(), s))
        if path == "/shop":
            items = "".join(
                f"<form method=post action=/cart><p>{name} - {aed(price)} <input type=hidden name=sku value={sku}>"
                f"<button type=submit>Add {name} to cart</button></p></form>"
                for sku, (name, price) in PRODUCTS.items())
            return self.reply(sid, layout("Shop", items, s))
        if not s.get("user"):
            return self.redirect(sid, "/login")
        if path == "/account":
            return self.reply(sid, layout("Your account", "<p><a href='/account/cards'>Payment methods</a> · "
                                          "<a href='/shop'>Shop</a> · <a href='/orders'>Orders</a></p>", s))
        if path == "/account/cards":
            return self.reply(sid, layout("Payment methods", self.cards_page(s), s))
        if path == "/checkout":
            return self.reply(sid, layout("Checkout", self.checkout_page(s), s))
        if path == "/orders":
            rows = "".join(f"<li>Order #{o['id']} - {aed(o['total'])} - {o['card']}</li>" for o in s["orders"]) or "<li>No orders yet</li>"
            return self.reply(sid, layout("Orders", f"<ul>{rows}</ul>", s))
        self.reply(sid, layout("Not found", "<p>No such page.</p>", s), 404)

    def do_POST(self):
        sid, s = self.session()
        path, f = self.path.split("?")[0], self.form()
        if path == "/login":
            if f.get("username") == USER and f.get("password") == PASSWORD:
                s["pending"] = f"{secrets.randbelow(10**6):06d}"
                INBOX_FILE.parent.mkdir(parents=True, exist_ok=True)
                INBOX_FILE.write_text(f"Demo Shop: your sign-in code is {s['pending']}\n")
                return self.redirect(sid, "/verify")
            return self.reply(sid, layout("Sign in", "<p class=err>Wrong username or password.</p>" + self.login_form(), s))
        if path == "/verify":
            if s.get("pending") and secrets.compare_digest(f.get("code", "").strip(), s["pending"]):
                s.update(user=USER, pending=None, fails=0)
                return self.redirect(sid, "/account")
            s["fails"] += 1
            if s["fails"] >= 3:
                s["pending"] = None
                return self.reply(sid, layout("Locked", "<p class=err>Too many wrong codes. Sign in again.</p>", s))
            return self.reply(sid, layout("Verify it's you", "<p class=err>Wrong code.</p>" + self.verify_form(), s))
        if path == "/cart":
            if f.get("sku") in PRODUCTS:
                s["cart"].append(f["sku"])
            return self.redirect(sid, "/checkout")
        if not s.get("user"):
            return self.redirect(sid, "/login")
        if path == "/account/cards":
            number = re.sub(r"\D", "", f.get("cardnumber", ""))
            exp, cvc = f.get("exp", "").strip(), f.get("cvc", "").strip()
            if not luhn_ok(number) or not re.fullmatch(r"(0[1-9]|1[0-2])/\d{2}", exp) or not re.fullmatch(r"\d{3,4}", cvc):
                return self.reply(sid, layout("Payment methods", "<p class=err>Card details are not valid.</p>" + self.cards_page(s), s))
            s["cards"].append({"brand": brand(number), "last4": number[-4:], "name": f.get("name", "")[:40]})
            msg = f"<p class=ok>Card saved: {brand(number)} ending {number[-4:]}</p>"
            return self.reply(sid, layout("Payment methods", msg + self.cards_page(s), s))
        if path == "/checkout":
            if not s["cart"] or not s["cards"]:
                return self.redirect(sid, "/checkout")
            card = s["cards"][min(int(f.get("card", "0") or 0), len(s["cards"]) - 1)]
            order = {"id": secrets.randbelow(90000) + 10000, "total": sum(PRODUCTS[k][1] for k in s["cart"]),
                     "card": f"{card['brand']} ending {card['last4']}"}
            s["orders"].append(order)
            s["cart"] = []
            body = (f"<p class=ok>Order confirmed. Order #{order['id']} - {aed(order['total'])} charged to "
                    f"{order['card']} (test only, no real money).</p><p><a href='/orders'>Orders</a></p>")
            return self.reply(sid, layout("Order confirmed", body, s))
        self.reply(sid, layout("Not found", "<p>No such page.</p>", s), 404)

    # ---- forms
    @staticmethod
    def login_form() -> str:
        return ("<form class=card method=post action=/login>"
                "<label for=username>Username</label><input id=username name=username autocomplete=username>"
                "<label for=password>Password</label><input id=password name=password type=password autocomplete=current-password>"
                "<button type=submit>Sign in</button></form>")

    @staticmethod
    def verify_form() -> str:
        return ("<p>We emailed a 6-digit code to you.</p><form class=card method=post action=/verify>"
                "<label for=code>Verification code</label>"
                "<input id=code name=code inputmode=numeric autocomplete=one-time-code maxlength=6>"
                "<button type=submit>Verify</button></form>")

    @staticmethod
    def cards_page(s: dict) -> str:
        saved = "".join(f"<li>{c['brand']} ending {c['last4']}</li>" for c in s["cards"]) or "<li class=muted>No saved cards yet</li>"
        return (f"<h2>Saved cards</h2><ul class=saved>{saved}</ul><h2>Add a card</h2>"
                "<form class=card method=post action=/account/cards>"
                "<label for=name>Name on card</label><input id=name name=name autocomplete=cc-name>"
                "<label for=cardnumber>Card number</label><input id=cardnumber name=cardnumber autocomplete=cc-number inputmode=numeric>"
                "<div class=row><div><label for=exp>Expiry (MM/YY)</label><input id=exp name=exp autocomplete=cc-exp placeholder=MM/YY></div>"
                "<div><label for=cvc>Security code</label><input id=cvc name=cvc autocomplete=cc-csc inputmode=numeric></div></div>"
                "<button type=submit>Save card</button></form>")

    @staticmethod
    def checkout_page(s: dict) -> str:
        if not s["cart"]:
            return "<p>Your cart is empty. <a href='/shop'>Go to the shop</a></p>"
        lines = "".join(f"<li>{PRODUCTS[k][0]} - {aed(PRODUCTS[k][1])}</li>" for k in s["cart"])
        total = aed(sum(PRODUCTS[k][1] for k in s["cart"]))
        if not s["cards"]:
            return f"<ul>{lines}</ul><p>Total: {total}</p><p>Add a card first: <a href='/account/cards'>Payment methods</a></p>"
        cards = "".join(f"<label><input type=radio name=card value={i} {'checked' if i == 0 else ''}> "
                        f"{c['brand']} ending {c['last4']}</label>" for i, c in enumerate(s["cards"]))
        return (f"<ul>{lines}</ul><p><b>Total: {total}</b></p><form method=post action=/checkout>{cards}"
                "<button type=submit>Place order</button></form>")


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", PORT), Shop).serve_forever()
