"""Print a store's saved session from your keychain, for `wrangler secret put`.

    uv run --with "git+https://github.com/NJohansen/handle-mcp@v1.14.0" cloud/export_login.py nemlig
"""

import json
import sys

from handle_mcp.stores import keychain_get

login = keychain_get(sys.argv[1])
if not login or "session" not in login:
    sys.exit(f"Intet session-login til {sys.argv[1]}. Kør først: handle-mcp login {sys.argv[1]}")
print(json.dumps(login))
