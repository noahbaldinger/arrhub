#!/usr/bin/env python3
"""Set arrhub's sign-in password (stored as a PBKDF2 hash in config/arrhub/config.json).

    python3 arrhub/passwd.py            # asks for the new admin password
    python3 arrhub/passwd.py --guest    # password for the read-only guest page (/guest)
    python3 arrhub/passwd.py --guest --open  # guest page without a password (anyone with the link)
    python3 arrhub/passwd.py --guest --off   # turn the guest page off
Then: docker compose restart arrhub
"""
import getpass
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from discover import OUT, hash_password  # noqa: E402


def main():
    with open(OUT) as f:
        cfg = json.load(f)
    is_guest = "--guest" in sys.argv[1:]
    if is_guest and "--off" in sys.argv[1:]:
        cfg.get("guest", {}).pop("password_hash", None)
        cfg.get("guest", {}).pop("open", None)
        return save(cfg, "Guest page turned off.")
    if is_guest and "--open" in sys.argv[1:]:
        cfg.setdefault("guest", {}).pop("password_hash", None)
        cfg["guest"]["open"] = True
        return save(cfg, "Guest page is now open to anyone with the link.")
    pw = getpass.getpass("New guest password: " if is_guest else "New arrhub password: ")
    if len(pw) < 10:
        print("Use at least 10 characters.")
        return 1
    if getpass.getpass("Repeat it: ") != pw:
        print("The two entries differ.")
        return 1
    if is_guest:
        if cfg.get("password_hash") and _same(pw, cfg["password_hash"]):
            print("Use a different password than the admin one.")
            return 1
        cfg.setdefault("guest", {})["password_hash"] = hash_password(pw)
        cfg["guest"].pop("open", None)
    else:
        cfg["password_hash"] = hash_password(pw)
        cfg.pop("password", None)
    return save(cfg, "Saved.")


def _same(pw, stored):
    import base64
    import hashlib
    import hmac
    try:
        algo, iters, salt, _ = stored.split("$", 3)
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), int(iters))
    return hmac.compare_digest(f"{algo}${iters}${salt}${base64.b64encode(dk).decode()}", stored)


def save(cfg, msg):
    fd = os.open(OUT, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    print(msg + " Restart arrhub to use it: docker compose restart arrhub")
    return 0


if __name__ == "__main__":
    sys.exit(main())
