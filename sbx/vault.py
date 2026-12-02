"""Encrypted secrets vault: one JSON file, AES-256-GCM, key derived from a passphrase (scrypt).

The file on disk holds only ciphertext. Values are decrypted in memory, never printed,
never sent to the model. Usage:

    python -m sbx.vault init              # create an empty vault (asks for a passphrase)
    python -m sbx.vault set shop.password # asks for the value without echo
    python -m sbx.vault list              # names only, never values
    python -m sbx.vault remove NAME
    python -m sbx.vault demo-fill         # demo shop login + Stripe TEST card (not real)
"""
from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

VERSION = 1
AAD = b"sbx-vault-v1"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

# Values for the built-in demo shop only. The card is Stripe's public test number.
DEMO_VALUES = {
    "shop.username": "demo",
    "shop.password": "demo-pass-123",
    "card.number": "4242424242424242",
    "card.exp": "12/34",
    "card.cvc": "123",
    "card.name": "Test User",
}


class VaultError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _key(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode())


class Vault:
    def __init__(self, path: Path, passphrase: str):
        self.path = Path(path)
        self._passphrase = passphrase
        self._data: dict[str, str] = {}

    @classmethod
    def create(cls, path: Path, passphrase: str) -> "Vault":
        if Path(path).exists():
            raise VaultError(f"{path} already exists")
        vault = cls(path, passphrase)
        vault.save()
        return vault

    @classmethod
    def open(cls, path: Path, passphrase: str) -> "Vault":
        vault = cls(path, passphrase)
        vault._load()
        return vault

    def _load(self) -> None:
        try:
            blob = json.loads(self.path.read_text())
        except FileNotFoundError:
            raise VaultError(f"No vault at {self.path}. Create one: python -m sbx.vault init") from None
        if blob.get("version") != VERSION or blob.get("kdf") != "scrypt":
            raise VaultError("Unsupported vault format")
        key = _key(self._passphrase, base64.b64decode(blob["salt"]), blob["n"], blob["r"], blob["p"])
        try:
            plain = AESGCM(key).decrypt(base64.b64decode(blob["nonce"]), base64.b64decode(blob["ciphertext"]), AAD)
        except InvalidTag:
            raise VaultError("Wrong passphrase, or the vault file was changed") from None
        self._data = json.loads(plain)

    def save(self) -> None:
        salt, nonce = os.urandom(16), os.urandom(12)
        key = _key(self._passphrase, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
        plain = json.dumps(self._data, sort_keys=True).encode()
        blob = {
            "version": VERSION, "kdf": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
            "salt": _b64(salt), "nonce": _b64(nonce),
            "ciphertext": _b64(AESGCM(key).encrypt(nonce, plain, AAD)),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".vault-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as handle:
                json.dump(blob, handle, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def seal(self, data: bytes) -> bytes:
        """Encrypt any blob (e.g. a browser profile backup) with this vault's passphrase."""
        salt, nonce = os.urandom(16), os.urandom(12)
        key = _key(self._passphrase, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
        return b"SBX1" + salt + nonce + AESGCM(key).encrypt(nonce, data, b"sbx-blob-v1")

    def unseal(self, blob: bytes) -> bytes:
        if blob[:4] != b"SBX1":
            raise VaultError("Not a sealed file")
        key = _key(self._passphrase, blob[4:20], SCRYPT_N, SCRYPT_R, SCRYPT_P)
        try:
            return AESGCM(key).decrypt(blob[20:32], blob[32:], b"sbx-blob-v1")
        except InvalidTag:
            raise VaultError("Wrong passphrase, or the file was changed") from None

    def names(self) -> list[str]:
        return sorted(self._data)

    def values(self) -> list[str]:
        return list(self._data.values())

    def get(self, name: str) -> str:
        if name not in self._data:
            raise KeyError(name)
        return self._data[name]

    def set(self, name: str, value: str) -> None:
        if not NAME_RE.match(name):
            raise VaultError("Name must be lowercase letters, digits, '.', '-' or '_' (example: shop.password)")
        if not value:
            raise VaultError("Empty value")
        self._data[name] = value

    def remove(self, name: str) -> bool:
        return self._data.pop(name, None) is not None


def read_passphrase(new: bool = False) -> str:
    """SBX_VAULT_PASSPHRASE if set (unattended runs), otherwise ask without echo."""
    passphrase = os.environ.get("SBX_VAULT_PASSPHRASE")
    if passphrase:
        return passphrase
    passphrase = getpass.getpass("Vault passphrase: ")
    if new:
        if len(passphrase) < 12:
            raise VaultError("Use at least 12 characters")
        if getpass.getpass("Repeat passphrase: ") != passphrase:
            raise VaultError("Passphrases do not match")
    return passphrase


def open_vault(path: Path) -> Vault:
    return Vault.open(path, read_passphrase())


def main(argv: list[str] | None = None) -> int:
    from .config import settings

    parser = argparse.ArgumentParser(prog="python -m sbx.vault", description="Encrypted secrets vault")
    parser.add_argument("--path", type=Path, default=None, help="vault file (default from SBX_VAULT_PATH)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("list")
    sub.add_parser("demo-fill")
    p_set = sub.add_parser("set")
    p_set.add_argument("name")
    p_rm = sub.add_parser("remove")
    p_rm.add_argument("name")
    args = parser.parse_args(argv)
    path = args.path or settings().vault_path

    try:
        if args.cmd == "init":
            Vault.create(path, read_passphrase(new=True))
            print(f"Created {path} (owner-only permissions).")
            return 0
        vault = open_vault(path)
        if args.cmd == "list":
            names = vault.names()
            print("\n".join(names) if names else "(empty)")
        elif args.cmd == "set":
            vault.set(args.name, getpass.getpass(f"Value for {args.name} (hidden): "))
            vault.save()
            print(f"Saved {args.name}.")
        elif args.cmd == "remove":
            print("Removed." if vault.remove(args.name) else "No such name.")
            vault.save()
        elif args.cmd == "demo-fill":
            for name, value in DEMO_VALUES.items():
                vault.set(name, value)
            vault.save()
            print("Added demo shop login and the Stripe TEST card 4242... (not a real card).")
        return 0
    except VaultError as err:
        print(f"vault: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
