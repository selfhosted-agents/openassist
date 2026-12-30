---
title: Remote access
description: Reach the console from a phone or another machine over Tailscale, an SSH tunnel or a TLS reverse proxy, without exposing the host.
---

# Remote access

The console is published on `127.0.0.1` only (port 8080, or your `OPENASSIST_PORT`), so just the machine it runs on can open it. This page
puts it on your phone or laptop without putting it on your network. Pick one path:

| Path | Best for | Needs |
|---|---|---|
| [Tailscale](#tailscale) | a phone, tablet or laptop you own | Tailscale on the host and the device |
| [SSH tunnel](#ssh-tunnel) | a laptop you already SSH from | an SSH login to the host; no config change |
| [Reverse proxy with TLS](#reverse-proxy-with-tls) | a private network that has a proxy already | a name, a certificate, a proxy you run |

**Make the owner account first**, on the host at <http://127.0.0.1:8080>. Until an account exists, whoever can reach
the console can create it.

!!! danger "Do not publish the port wider"

    Leave `127.0.0.1:` at the start of the `ports:` line in `docker-compose.yml`. Changing it to `8080:8080` or
    `0.0.0.0:8080`, or forwarding the port on your router, puts a console that can spend your money and decide
    approvals on every network the host is on. Never use `tailscale funnel`: it publishes to the open internet.

## What the console requires

- **A known Host name.** The console answers `400 foreign_host` to any `Host` header it was not told about. Loopback is
  always known. A name you add goes in `OPENASSIST_TRUSTED_HOSTS` (below). The stack's own agent calls the console as
  `console`, so that name must stay in the list.
- **The sign-in.** The username and password you made, then a session cookie that lasts seven days. It is `HttpOnly` and
  `SameSite=Strict`, and marked `Secure` only when the console itself sees HTTPS. Behind a proxy that ended TLS the
  console sees plain HTTP, so the cookie is not `Secure`; the browser still holds it over HTTPS.
- **An `Origin` that matches `Host`.** A signed-in browser's changes are refused (`403`) unless its `Origin` names the
  same server it addressed, so a proxy must pass `Host` through unchanged.
- **No response buffering.** The page keeps one long streaming connection open.
- **Five wrong passwords in 30 seconds lock sign-in from that source address** for the rest of the window. Through
  Docker, every client outside the stack arrives from one bridge address, so a stranger's guesses lock you out too:
  another reason to keep the path private.

Reached by any name other than loopback, the console treats the link as not private, and high-stakes cards (a standing
permission, a spend, a loosened setting) ask for your account password (`approvals.reauth`, default `auto`). That is
the intended price.

## Tailscale

You need Tailscale on the host and on the phone, signed in to one tailnet, with MagicDNS and HTTPS certificates
enabled in the admin console's DNS page ([Tailscale's steps](https://tailscale.com/kb/1153/enabling-https)). Certificates
list your machine's name in a public log; rename the machine first if the name says something private.

1. **Tell the console its new name.** In the install folder, create `docker-compose.override.yml` next to
   `docker-compose.yml`. Keep the three names already there and add yours (the admin console's Machines page shows it):

   ```yaml
   services:
     console:
       environment:
         OPENASSIST_TRUSTED_HOSTS: console,localhost,127.0.0.1,box.tail1234.ts.net
   ```

   ```sh
   docker compose up -d --wait console
   ```

2. **Serve it to your tailnet only:**

   ```sh
   tailscale serve --bg --https=443 localhost:8080
   tailscale serve status
   ```

3. On the phone, open `https://box.tail1234.ts.net` and sign in.
4. Optional: Safari's Share › Add to Home Screen, or Chrome's menu › Add to Home screen. It opens full screen; sign
   in once inside it.

Turn it off: `tailscale serve --https=443 localhost:8080 off`.

## SSH tunnel

No change to OpenAssist, and nothing listens beyond the host's loopback. From the laptop:

```sh
ssh -L 9090:127.0.0.1:8080 you@server.example.com
```

Open <http://localhost:9090> while the session lives. `localhost` is a name the console already trusts, so no override
is needed. Close the SSH session and the access ends.

## Reverse proxy with TLS

Use this only on a network that is private (a LAN, a VPN): the sign-in page is the only gate. Add the proxy's name to `OPENASSIST_TRUSTED_HOSTS` as in the Tailscale steps, then
point the proxy at `127.0.0.1:8080`. In Caddy, whose defaults pass `Host` through and stream responses:

```text
oa.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Other proxies need `Host` passed through with its port (nginx: `proxy_set_header Host $http_host;`, since `$host` drops the port) and response buffering off
(`proxy_buffering off;`). Serve HTTPS: plain HTTP on a LAN shows your password to everyone on it.

## When it does not work

| You see | Cause and fix |
|---|---|
| `400` with `foreign_host` | The name is not in `OPENASSIST_TRUSTED_HOSTS`. Add it and recreate the console. |
| `403` saying a cookie alone is not proof | The proxy rewrote `Host` or dropped `Origin`. Pass `Host` through. |
| Chat shows nothing until it finishes | The proxy buffers. Turn buffering off for the console. |
| The password is asked often | Expected when reached by a non-loopback name; see above. |

**Proof:** tests hold the host check and the cookie flags. A walk through a real tailnet and phone has not been
recorded; [Status](../project/status.md) says where each claim stands.
