# 0021: Every store call says who it is

## The problem

The calls to nemlig said `Mozilla/5.0 (handle-mcp)`. The calls to BilkaToGo and REMA 1000
set no name, so they went out as the HTTP library's default. A store that wanted to count
this traffic, or stop it, had to guess which calls were ours.

## The decision

- Every request to a store carries one `User-Agent`:
  `Mozilla/5.0 (compatible; handle-mcp/<version>; +https://handlemcp.dk)`. `Mozilla/5.0
  (compatible; ...)` is how a tool that is not a browser names itself and still passes
  filters made for browsers. The name and the address say who it is.
- It lives in one place, `stores/_http.py` (`USER_AGENT`), and `request()` sets it. A call
  that does not go through `request()` takes it from there too.
- A store adapter never sets another name and never copies a browser's.

## Why

The human asked for these calls, and the store may still want to know which tool sent them.
An honest name lets a store count the traffic, write to us, or block it with one rule. A
tool that looks like a browser leaves the store only one choice: to guess, and to block more
than it meant to.
