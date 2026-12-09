"""The person at the terminal: answers questions, types one-time codes, approves purchases."""
from __future__ import annotations

import getpass
from collections import deque


class Human:
    def say(self, text: str) -> None:
        print(text, flush=True)

    def ask(self, question: str) -> str:
        return input(f"\n[agent asks] {question}\n> ").strip()

    def ask_secret(self, question: str) -> str:
        return getpass.getpass(f"\n[agent needs a secret] {question}\n(hidden) > ").strip()

    def confirm_command(self, command: str) -> str:
        """Local mode: 'yes', 'no' or 'always' (trust the rest of this session)."""
        answer = input(f"\n[run on your computer] {command}\nAllow? [y]es / [n]o / [a]lways this session: ")
        return {"y": "yes", "yes": "yes", "a": "always", "always": "always"}.get(answer.strip().lower(), "no")

    def approve_purchase(self, details: str) -> bool:
        bar = "=" * 70
        print(f"\n{bar}\nPURCHASE APPROVAL NEEDED\n{details}\n{bar}", flush=True)
        return input("Type 'yes' to approve this one purchase: ").strip().lower() == "yes"


class ScriptedHuman(Human):
    """For tests and unattended demo runs: answers come from a queue, in order."""

    def __init__(self, answers: list[str] | None = None, approve: bool = True, commands: str = "yes") -> None:
        self.answers = deque(answers or [])
        self.approve = approve
        self.commands = commands  # answer to every local-mode command question
        self.log: list[str] = []

    def say(self, text: str) -> None:
        self.log.append(text)

    def ask(self, question: str) -> str:
        self.log.append(f"ask: {question}")
        return self.answers.popleft() if self.answers else ""

    def ask_secret(self, question: str) -> str:
        self.log.append(f"ask_secret: {question}")
        return self.answers.popleft() if self.answers else ""

    def confirm_command(self, command: str) -> str:
        self.log.append(f"confirm_command: {command}")
        return self.commands

    def approve_purchase(self, details: str) -> bool:
        self.log.append(f"approve_purchase: {details}")
        return self.approve
