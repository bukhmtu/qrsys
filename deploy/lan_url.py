"""Print the address other devices on the network use to open QRSYS: PUBLIC_URL from the environment or .env,
otherwise http://<this computer's LAN address>:<port>. Usage: python deploy/lan_url.py [port]"""
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def from_env_file() -> str:
    env = ROOT / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, _, value = line.strip().partition("=")
            if key.strip() == "PUBLIC_URL" and not line.lstrip().startswith("#"):
                return value.strip().strip('"').strip("'")
    return ""


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))          # no packet is sent; this only picks the outgoing interface
        return s.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())
    finally:
        s.close()


if __name__ == "__main__":
    port = sys.argv[1] if len(sys.argv) > 1 else "8000"
    print((os.getenv("PUBLIC_URL") or from_env_file() or f"http://{lan_ip()}:{port}").rstrip("/"))
