# 0026: REMA 1000 can also log in through the app's OAuth flow, in the human's browser

The webshop login (ADR 0009) can be stopped by REMA's bot check (AWS WAF answers 202 and
sets no cookies). handle-mcp never works around a bot check, so on such a machine REMA
login simply does not work, and a session copied from a browser dies within the hour
because the web refresh answers 500 without the full cookie session.

REMA's app logs in with OAuth2 authorization code + PKCE against
`api.digital.rema1000.dk`: a public client id (`rema1000-app`), a custom-scheme redirect
(`dk.rema1000.vigo://logincallback`), and token endpoints that rotate the refresh token.
The flow is documented by [mgjuhler/rema1000-dk](https://github.com/mgjuhler/rema1000-dk)
(MIT); see CREDITS.md.

## Decision

- `handle-mcp login rema1000 --app` opens REMA's own login page in a browser window
  (Playwright, the optional `app-login` extra; the server never needs a browser). The
  human types the password on REMA's page. handle-mcp never sees it, and any bot check
  is shown to the human in that window: no challenge is solved, forged or bypassed by
  code. The browser profile is ephemeral.
- The redirect back is checked (exact scheme and host, our `state`, no `error`), and the
  code is exchanged with the PKCE verifier. Only `access_token` and `refresh_token` are
  kept, marked `auth_method: "app"` in the saved session, in the same keychain entry or
  config file as the web session. No cookies ride along.
- Renewal posts to `oauth2/token/refresh` and saves the rotated refresh token. It is
  never retried, a session renewed by another process is taken instead of spending a
  rotated token, and two 5xx in a row for the same token count as a refusal, as in
  ADR 0009. An expired app session says to run `handle-mcp login rema1000 --app`.
- The email asked for in the terminal is only the saved login's label. Without a
  keychain, the session falls back to `~/.config/handle-mcp/rema1000.json` (chmod 600),
  because there is no password to retype via `--from-env`.

## Why

- It is the login REMA's own app uses, with the human present in a real browser: the
  same trust shape as logging in on the website, without handle-mcp holding a password.
- The client id and redirect are unofficial private-API values and can break without
  notice, like every other store call here. The web login stays the default.
