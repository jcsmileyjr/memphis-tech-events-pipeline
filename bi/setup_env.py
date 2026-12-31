"""Create .env.metabase, the settings file for local Metabase (Ticket B4).

    .\\.venv\\Scripts\\python.exe bi/setup_env.py

* Makes up the password for Metabase's own database, and the key Metabase uses to encrypt
  what it stores (including the BigQuery key you upload later).
* Never prints a value and never changes a line that .env.metabase already has. If the
  encryption key were replaced, Metabase could no longer read what it had stored.

.env.metabase is ignored by Git and by Docker (the ".env.*" patterns).
"""

import secrets
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / ".env.metabase"


def main() -> None:
    wanted = {
        "METABASE_DB_PASSWORD": secrets.token_urlsafe(24),
        "METABASE_ENCRYPTION_KEY": secrets.token_urlsafe(32),
    }
    have = set(dotenv_values(TARGET)) if TARGET.exists() else set()
    new = {name: value for name, value in wanted.items() if name not in have}

    if new:
        old = TARGET.read_text(encoding="utf-8") if TARGET.exists() else (
            "# Local Metabase only. Never commit this file.\n")
        TARGET.write_text(old + "".join(f"{n}='{v}'\n" for n, v in new.items()), encoding="utf-8")
    print(f"{TARGET.name}: added {', '.join(new) or 'nothing'}; kept {len(have)} existing setting(s)")


if __name__ == "__main__":
    main()
