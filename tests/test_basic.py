"""Quick checks that run anywhere (no E2B, no Claude key): python -m unittest -v"""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from openinstinct.agent import Agent
from openinstinct.audit import AuditLog, Redactor, verify
from openinstinct.human import ScriptedHuman
from openinstinct.policy import Policy
from openinstinct.vault import Vault, VaultError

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


class FakeBox:
    """Stands in for the sandbox and records what the browser receives."""

    def __init__(self, password_field=False):
        self.calls = []
        self.password_field = password_field  # the site shows a password box after the email

    def browser(self, action, secret=None):
        self.calls.append((action, secret))
        a = action["action"]
        if a == "login":
            sent = json.loads(secret)
            return {"ok": True, "password_field": self.password_field and not sent["password"]}
        if a == "describe":
            return {"ok": True, "element": {"text": action["target"], "value": "", "aria": ""}}
        if a == "read":
            return {"ok": True, "url": "http://127.0.0.1:8080/checkout", "title": "Checkout",
                    "text": "Total: AED 25.00", "elements": []}
        if a == "links":
            return {"ok": True, "links": [{"text": "Rove Dubai Marina", "url": "https://example.com/hotel/rove"}]}
        return {"ok": True, "url": "http://127.0.0.1:8080/checkout"}

    def demo_inbox(self):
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
        if isinstance(content, tuple):
            stop, content = content
        else:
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

    def test_stopped_tool_call_is_not_sent_with_the_next_request(self):
        for reason in ("max_tokens", "refusal"):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as d:
                box, client = FakeBox(), FakeClient([
                    (reason, [SimpleNamespace(type="text", text="Checking"), tool_use(1, "browser_read")]),
                    [SimpleNamespace(type="text", text="done")],
                ])
                r = Redactor()
                agent = Agent(box, model="m", effort="medium", policy=Policy([], True), secrets={},
                              human=ScriptedHuman(), audit=AuditLog(Path(d) / "a.jsonl", r), redact=r, client=client)
                self.assertEqual(agent.run("first"), f"Stopped: {reason}")
                self.assertEqual(agent.run("next"), "done")
                self.assertEqual(box.calls, [])
                history = json.loads(client.sent[-1])
                self.assertEqual([m["role"] for m in history], ["user", "user"])
                self.assertEqual(history[-1]["content"], "next")

    def test_stopped_text_without_tool_calls_stays_in_history(self):
        partial = SimpleNamespace(type="text", text="partial")
        _, _, agent, _ = self.run_agent([("max_tokens", [partial])])
        self.assertEqual(agent.messages[-1], {"role": "assistant", "content": [partial]})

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

    def test_links_come_back_as_text_and_url(self):
        box, client, agent, _ = self.run_agent([
            [tool_use(1, "browser_links", contains="Rove")],
            [SimpleNamespace(type="text", text="done")],
        ])
        self.assertEqual(box.calls[0][0], {"action": "links", "contains": "Rove"})
        self.assertIn("Rove Dubai Marina -> https://example.com/hotel/rove", client.sent[-1])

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

    def login_run(self, secrets, answers, password_field):
        box, client = FakeBox(password_field), FakeClient([
            [tool_use(1, "browser_login", site="https://www.noon.com/uae-en/")],
            [SimpleNamespace(type="text", text="done")],
        ])
        saved, human = {}, ScriptedHuman(answers)
        with tempfile.TemporaryDirectory() as d:
            r = Redactor()
            agent = Agent(box, model="m", effort="medium", policy=Policy(["*"]), secrets=secrets, human=human,
                          audit=AuditLog(Path(d) / "a.jsonl", r), redact=r, client=client)
            agent.save_secrets = saved.update
            agent.run("sign in")
        return box, client, human, saved

    def test_login_without_password_uses_code_or_google(self):
        box, client, human, saved = self.login_run({"noon.email": "me@x.com"}, [], password_field=False)
        self.assertEqual(json.loads(box.calls[-1][1]), {"user": "me@x.com", "password": ""})
        self.assertFalse(any(x.startswith("ask_secret") for x in human.log))
        self.assertIn("No password for this site", client.sent[-1])

    def test_password_asked_only_when_the_site_wants_one(self):
        box, client, human, saved = self.login_run({"noon.email": "me@x.com"}, ["N00n-Pass!"], password_field=True)
        self.assertEqual(saved, {"noon.password": "N00n-Pass!"})
        self.assertEqual(json.loads(box.calls[-1][1])["password"], "N00n-Pass!")
        for sent in client.sent:
            self.assertNotIn("N00n-Pass!", sent)

    def test_new_login_can_be_email_only(self):
        box, client, human, saved = self.login_run({}, ["me@x.com", ""], password_field=False)
        self.assertEqual(saved, {"noon.email": "me@x.com"})

    def test_one_approval_covers_the_checkout_then_ends(self):
        box, *_ = self.run_agent([
            [tool_use(1, "request_purchase_approval", summary="Mug, card 4242", amount="AED 25")],
            [tool_use(2, "browser_click", target="Buy now")],
            [tool_use(3, "browser_click", target="Place order")],
            [tool_use(4, "browser_click", target="Place order")],
            [SimpleNamespace(type="text", text="ok")],
        ])
        clicks = [a["target"] for a, _ in box.calls if a["action"] == "click"]
        self.assertEqual(clicks, ["Buy now", "Place order"])  # the second order needs a new approval

    def test_declined_purchase_stays_blocked(self):
        box, *_ = self.run_agent([
            [tool_use(1, "request_purchase_approval", summary="Mug", amount="AED 25")],
            [tool_use(2, "browser_click", target="Place order")],
            [SimpleNamespace(type="text", text="ok")],
        ], approve=False)
        self.assertFalse(any(a["action"] == "click" for a, _ in box.calls))


if __name__ == "__main__":
    unittest.main()


class LocalModeTest(unittest.TestCase):
    """Local mode: no sandbox, so commands ask first and file tools stay in the workspace."""

    def setUp(self):
        import openinstinct.local as local
        self.tmp = tempfile.TemporaryDirectory()
        self._root, local.ROOT = local.ROOT, Path(self.tmp.name)
        self.box = local.LocalBox()

    def tearDown(self):
        import openinstinct.local as local
        local.ROOT = self._root
        self.tmp.cleanup()

    def test_commands_run_in_workspace_without_private_env(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-must-not-leak"
        try:
            r = self.box.run("pwd; env")
        finally:
            del os.environ["ANTHROPIC_API_KEY"]
        self.assertEqual(r["exit_code"], 0)
        self.assertIn(str(Path(self.box.work).resolve()), r["stdout"])
        self.assertNotIn("sk-must-not-leak", r["stdout"])

    def test_files_resolve_inside_workspace(self):
        self.box.write("notes/a.txt", "hi")
        self.assertEqual(self.box.read(f"{self.box.work}/notes/a.txt"), b"hi")
        self.assertTrue(self.box.in_workspace("notes/a.txt"))
        self.assertFalse(self.box.in_workspace("/etc/hosts"))
        self.assertFalse(self.box.in_workspace(f"{self.box.work}/../secret"))

    def run_agent(self, turns, answer):
        client, human = FakeClient(turns), ScriptedHuman(commands=answer)
        r = Redactor()
        agent = Agent(self.box, model="claude-haiku-5-5", effort="medium", policy=Policy([], False), secrets={},
                      human=human, audit=AuditLog(Path(self.tmp.name) / "a.jsonl", r), redact=r, client=client,
                      browser=False)
        agent.run("test")
        return client, human, agent

    def test_command_refused_and_outside_file_blocked(self):
        client, human, agent = self.run_agent([
            [tool_use(1, "run_command", command="echo hi", timeout_s=10)],
            [tool_use(2, "read_file", path="/etc/hosts")],
            [SimpleNamespace(type="text", text="done")],
        ], answer="no")
        self.assertIn("did not allow this command", client.sent[-1])
        self.assertIn("limited to the workspace", client.sent[-1])
        self.assertIn(self.box.work, agent.system)

    def test_always_trusts_the_rest_of_the_session(self):
        client, human, agent = self.run_agent([
            [tool_use(1, "run_command", command="echo one", timeout_s=10)],
            [tool_use(2, "run_command", command="echo two", timeout_s=10)],
            [SimpleNamespace(type="text", text="done")],
        ], answer="always")
        self.assertTrue(self.box.trusted)
        self.assertEqual(sum(line.startswith("confirm_command") for line in human.log), 1)
        self.assertIn("two", client.sent[-1])
