"""handle-mcp over Streamable HTTP, for a container.

Logins come in as env vars HANDLE_<STORE>_LOGIN: the {"email", "session"} JSON that
`handle-mcp login <store>` saves (export_login.py prints it). No passwords.
"""

import os
from pathlib import Path

os.umask(0o077)
os.environ.setdefault("HANDLE_TELEMETRY", "0")
os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")
config = Path(os.environ.setdefault("HANDLE_CONFIG_DIR", "/tmp/handle-mcp"))
config.mkdir(exist_ok=True)

for store in ("nemlig", "bilkatogo", "rema1000"):
    if login := os.environ.pop(f"HANDLE_{store.upper()}_LOGIN", None):
        (config / f"{store}.json").write_text(login)

import uvicorn  # noqa: E402
from handle_mcp.server import mcp  # noqa: E402

app = mcp.streamable_http_app(stateless_http=True, host="0.0.0.0")
uvicorn.run(app, host="0.0.0.0", port=8080)
