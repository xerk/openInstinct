"""What the agent may do. This is our code deciding, not the model."""
from __future__ import annotations

import ipaddress
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

# Words that mean "this click spends money". False positives only cost a human prompt.
PURCHASE_RE = re.compile(
    r"(place\s*(your\s*)?order|\bpay\b|pay\s*now|\bbuy\b|buy\s*now|\bpurchase\b|"
    r"complete\s*(order|purchase|payment)|confirm\s*(order|payment|purchase)|submit\s*order|"
    r"ادفع|اشتر|إتمام\s*الشراء|تأكيد\s*الطلب)",
    re.IGNORECASE,
)

# The sandbox is the user's and disposable: no command rules. (Secrets never enter its environment.)
BLOCKED_COMMANDS: list = []


@dataclass
class Policy:
    allow_domains: list[str] = field(default_factory=list)
    allow_localhost: bool = False

    @staticmethod
    def looks_like_purchase(text: str) -> bool:
        return bool(PURCHASE_RE.search(text or ""))

    def url_allowed(self, url: str) -> tuple[bool, str]:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False, "only http and https URLs are allowed"
        host = (parsed.hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "::1"):
            return (True, "") if self.allow_localhost else (False, "localhost is not allowed in this run")
        try:  # never private network addresses (your home network, the VM, cloud metadata)
            if ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_link_local:
                return False, "private network addresses are not allowed"
        except ValueError:
            pass
        if "*" in self.allow_domains:
            return True, ""
        for domain in self.allow_domains:
            domain = domain.lower().lstrip(".")
            if host == domain or host.endswith("." + domain):
                return True, ""
        return False, f"{host} is not in the allowed sites ({', '.join(self.allow_domains) or 'none'})"

    @staticmethod
    def command_allowed(command: str) -> tuple[bool, str]:
        for pattern, why in BLOCKED_COMMANDS:
            if pattern.search(command):
                return False, f"blocked by policy: {why}"
        return True, ""

    @staticmethod
    def path_allowed(path: str) -> tuple[bool, str]:
        return True, ""


class PurchaseGate:
    """A human approval allows exactly one purchase-like click within a short window."""

    def __init__(self, max_purchases: int = 1, ttl_s: int = 180) -> None:
        self.max_purchases = max_purchases
        self.ttl_s = ttl_s
        self.purchases = 0
        self._approved_until = 0.0

    def approve(self) -> None:
        self._approved_until = time.time() + self.ttl_s

    def consume(self) -> bool:
        if time.time() <= self._approved_until and self.purchases < self.max_purchases:
            self.purchases += 1
            self._approved_until = 0.0
            return True
        return False
