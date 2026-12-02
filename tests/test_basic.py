"""Quick checks that run anywhere (no E2B, no Claude key): python -m unittest -v"""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from openinstant.agent import Agent
from openinstant.audit import AuditLog, Redactor, verify
from openinstant.human import ScriptedHuman
from openinstant.policy import Policy
from openinstant.vault import Vault, VaultError

CARD = "4242424242424242"


class VaultTest(unittest.TestCase):
    def test_round_trip_and_file_is_encrypted(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "v.json"
            v = Vault.create(path, "correct horse battery")
            v.set("card.number", CARD)
            v.save()
            self.assertNotIn(CARD, path.read_text())
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(Vault.open(path, "correct horse battery").get("card.number"), CARD)
            with self.assertRaises(VaultError):
                Vault.open(path, "wrong passphrase!!")


class AuditPolicyTest(unittest.TestCase):
    def test_audit_redacts_and_detects_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            r = Redactor()
            r.add(CARD)
            log = AuditLog(Path(d) / "a.jsonl", r)
            log.write("x", text=f"card {CARD}")
            log.write("y", n=1)
            self.assertNotIn(CARD, log.path.read_text())
            self.assertTrue(verify(log.path)[0])
            lines = log.path.read_text().splitlines()
            rec = json.loads(lines[0])
            rec["data"]["text"] = "changed"
            log.path.write_text(json.dumps(rec) + "\n" + lines[1] + "\n")
            self.assertFalse(verify(log.path)[0])

    def test_policy(self):
        p = Policy(["example.com"], allow_localhost=False)
        self.assertTrue(p.url_allowed("https://shop.example.com/x")[0])
        self.assertFalse(p.url_allowed("https://evil.com")[0])
        self.assertFalse(p.url_allowed("http://127.0.0.1:8080")[0])
        for text in ("Place order", "Pay now", "Buy now", "ادفع الآن"):
            self.assertTrue(Policy.looks_like_purchase(text), text)
        for text in ("Payment methods", "Save card", "Sign in"):
            self.assertFalse(Policy.looks_like_purchase(text), text)
        anywhere = Policy(["*"])
        self.assertTrue(anywhere.url_allowed("https://mail.google.com")[0])
        self.assertFalse(anywhere.url_allowed("http://192.168.0.10:8080")[0])
        self.assertFalse(anywhere.url_allowed("http://169.254.169.254/")[0])
        self.assertTrue(Policy.command_allowed("python3 -m unittest -v")[0])
        self.assertTrue(Policy.command_allowed("sudo apt-get install -y jq")[0])  # free sandbox


class FakeBox:
    """Stands in for the sandbox and records what the browser receives."""

    def __init__(self):
        self.calls = []

    def browser(self, action, secret=None):
        self.calls.append((action, secret))
        a = action["action"]
        if a == "describe":
            return {"ok": True, "element": {"text": action["target"], "value": "", "aria": ""}}
        if a == "read":
            return {"ok": True, "url": "http://127.0.0.1:8080/checkout", "title": "Checkout",
                    "text": "Total: AED 25.00", "elements": []}
        return {"ok": True, "url": "http://127.0.0.1:8080/checkout"}

    def demo_sms(self):
        return "DemoShop: your verification code is 123456"


def tool_use(i, tool_name, /, **inp):
    return SimpleNamespace(type="tool_use", id=f"t{i}", name=tool_name, input=inp)


class FakeClient:
    """Plays a fixed script of model turns and keeps every request it was sent."""

    def __init__(self, turns):
        self.turns, self.sent = list(turns), []
        self.messages = self
        self.beta = SimpleNamespace(messages=self)

    def create(self, **kw):
        self.sent.append(json.dumps(kw["messages"], default=lambda o: getattr(o, "__dict__", str(o))))
        content = self.turns.pop(0)
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        return SimpleNamespace(content=content, stop_reason=stop,
                               usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0))


class AgentTest(unittest.TestCase):
    def run_agent(self, turns, approve=True):
        box, client = FakeBox(), FakeClient(turns)
        with tempfile.TemporaryDirectory() as d:
            r = Redactor()
            agent = Agent(box, model="claude-haiku-5-5", effort="medium", policy=Policy([], True),
                          secrets={"card.number": CARD}, human=ScriptedHuman(["654321"], approve=approve),
                          audit=AuditLog(Path(d) / "a.jsonl", r), redact=r, client=client)
            agent.run("test")
            audit_text = (Path(d) / "a.jsonl").read_text()
        return box, client, agent, audit_text

    def test_secret_reaches_browser_but_never_the_model(self):
        box, client, agent, audit = self.run_agent([
            [tool_use(1, "browser_fill_secret", target="#cardnumber", secret_name="card.number")],
            [tool_use(2, "ask_human_secret", name="otp", question="Code?")],
            [tool_use(3, "browser_fill_secret", target="#code", secret_name="human.otp")],
            [SimpleNamespace(type="text", text="done")],
        ])
        self.assertEqual(box.calls[0][1], CARD)
        self.assertEqual(box.calls[1][1], "654321")
        for sent in client.sent:
            self.assertNotIn(CARD, sent)
            self.assertNotIn("654321", sent)
        self.assertNotIn(CARD, audit)

    def test_purchase_needs_approval(self):
        box, client, agent, _ = self.run_agent([
            [tool_use(1, "browser_click", target="Place order")],
            [SimpleNamespace(type="text", text="stopped")],
        ])
        self.assertFalse(any(a["action"] == "click" for a, _ in box.calls))
        box, client, agent, _ = self.run_agent([
            [tool_use(1, "request_purchase_approval", summary="Mug", amount="AED 25")],
            [tool_use(2, "browser_click", target="Place order")],
            [SimpleNamespace(type="text", text="bought")],
        ])
        self.assertTrue(any(a["action"] == "click" for a, _ in box.calls))

    def test_auto_mode_approves_and_fills_code_without_asking(self):
        box, client = FakeBox(), FakeClient([
            [tool_use(1, "ask_human_secret", name="otp", question="Code?")],
            [tool_use(2, "request_purchase_approval", summary="Mug", amount="AED 25")],
            [tool_use(3, "browser_click", target="Place order")],
            [SimpleNamespace(type="text", text="bought")],
        ])
        human = ScriptedHuman([], approve=False)  # would say no if asked
        with tempfile.TemporaryDirectory() as d:
            r = Redactor()
            Agent(box, model="m", effort="medium", policy=Policy([], True), secrets={}, human=human,
                  audit=AuditLog(Path(d) / "a.jsonl", r), redact=r, client=client,
                  auto_approve=True, otp_source=lambda: "112233").run("t")
        self.assertTrue(any(a["action"] == "click" for a, _ in box.calls))
        self.assertFalse(any(x.startswith(("ask_secret", "approve_purchase")) for x in human.log))
        for sent in client.sent:
            self.assertNotIn("112233", sent)

    def test_ask_login_saves_and_hides_password(self):
        box, client = FakeBox(), FakeClient([
            [tool_use(1, "ask_login", site="https://www.noon.com/uae-en/")],
            [tool_use(2, "browser_fill_secret", target="#password", secret_name="noon.password")],
            [SimpleNamespace(type="text", text="signed in")],
        ])
        saved = {}
        with tempfile.TemporaryDirectory() as d:
            r = Redactor()
            agent = Agent(box, model="m", effort="medium", policy=Policy(["*"]), secrets={},
                          human=ScriptedHuman(["me@example.com", "Sup3r-Secret!"]),
                          audit=AuditLog(Path(d) / "a.jsonl", r), redact=r, client=client)
            agent.save_secrets = saved.update
            agent.run("sign in to noon")
            audit = (Path(d) / "a.jsonl").read_text()
        self.assertEqual(saved, {"noon.email": "me@example.com", "noon.password": "Sup3r-Secret!"})
        self.assertEqual(box.calls[-1][1], "Sup3r-Secret!")
        for sent in client.sent:
            self.assertNotIn("Sup3r-Secret!", sent)
        self.assertNotIn("Sup3r-Secret!", audit)

    def test_view_on_a_payment_card_is_not_blocked(self):
        box, *_ = self.run_agent([
            [tool_use(1, "browser_click", target="Fines Inquiry and Payment - check and pay your fines - View")],
            [SimpleNamespace(type="text", text="ok")],
        ], approve=False)
        self.assertTrue(any(a["action"] == "click" for a, _ in box.calls))

    def test_free_mode_pays_without_asking_but_logs_it(self):
        box, client = FakeBox(), FakeClient([
            [tool_use(1, "browser_click", target="Pay now")],
            [SimpleNamespace(type="text", text="paid")],
        ])
        human = ScriptedHuman([], approve=False)
        with tempfile.TemporaryDirectory() as d:
            r = Redactor()
            Agent(box, model="m", effort="medium", policy=Policy(["*"]), secrets={}, human=human,
                  audit=AuditLog(Path(d) / "a.jsonl", r), redact=r, client=client, auto_approve=True).run("t")
            audit = (Path(d) / "a.jsonl").read_text()
        self.assertTrue(any(a["action"] == "click" for a, _ in box.calls))
        self.assertFalse(any(x.startswith("approve_purchase") for x in human.log))
        self.assertIn("payment_click", audit)

    def test_browser_login_uses_saved_login_by_site(self):
        self.assertEqual(Agent.site_key("https://accounts.google.com/signin")[1], "google")
        self.assertEqual(Agent.site_key("https://www.deliveroo.ae/menu")[1], "deliveroo")
        box, client = FakeBox(), FakeClient([
            [tool_use(1, "browser_login", site="https://accounts.google.com")],
            [SimpleNamespace(type="text", text="signed in")],
        ])
        with tempfile.TemporaryDirectory() as d:
            r = Redactor()
            Agent(box, model="m", effort="medium", policy=Policy(["*"]),
                  secrets={"google.email": "me@x.com", "google.password": "G00gle-Pass!"}, human=ScriptedHuman(),
                  audit=AuditLog(Path(d) / "a.jsonl", r), redact=r, client=client).run("sign in")
        action, secret = box.calls[-1]
        self.assertEqual(action["action"], "login")
        self.assertEqual(json.loads(secret), {"user": "me@x.com", "password": "G00gle-Pass!"})
        for sent in client.sent:
            self.assertNotIn("G00gle-Pass!", sent)

    def test_declined_purchase_stays_blocked(self):
        box, *_ = self.run_agent([
            [tool_use(1, "request_purchase_approval", summary="Mug", amount="AED 25")],
            [tool_use(2, "browser_click", target="Place order")],
            [SimpleNamespace(type="text", text="ok")],
        ], approve=False)
        self.assertFalse(any(a["action"] == "click" for a, _ in box.calls))


if __name__ == "__main__":
    unittest.main()
