import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv


SECRET_FILE = Path("/run/secrets/assistant_config")
RUNTIME_CONFIG_DIR = Path("/run/latentia")
RUNTIME_CONFIG_FILE = RUNTIME_CONFIG_DIR / "runtime.env"
APP_UID = 10001
APP_GID = 10001


def main() -> None:
    if os.geteuid() == 0:
        load_dotenv(SECRET_FILE, override=False)
        RUNTIME_CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(SECRET_FILE, RUNTIME_CONFIG_FILE)
        os.chown(RUNTIME_CONFIG_DIR, APP_UID, APP_GID)
        os.chmod(RUNTIME_CONFIG_DIR, 0o700)
        os.chown(RUNTIME_CONFIG_FILE, APP_UID, APP_GID)
        os.chmod(RUNTIME_CONFIG_FILE, 0o400)
        os.environ["RAG_CONFIG"] = str(RUNTIME_CONFIG_FILE)
        os.setgroups([])
        os.setgid(APP_GID)
        os.setuid(APP_UID)

    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
