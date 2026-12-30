# Phone

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

A design, agreed before code (#74); it carries #39, a card answered from the phone.

**Owns:** nothing of its own: the console's phone layout (6 · Interface), a web push adapter (channels), a passkey proof (the presence gate)
**Does not own:** any capability, route or rule only a phone uses
**Contracts:** none of its own.

## The goal

Use OpenAssist from an iPhone every day: chat, answer cards, see what it did and what it remembers, flip simple
settings. The phone is one more door to the same server, like the console, Telegram and Discord.

**Not goals:** a phone backend, a container on the phone, an agent that runs offline, memory copied to the phone. Hard
setup (plugins, connectors, models, the vault, policy) stays on a computer.

## What others give on a phone

| Product | Built as | On the phone |
|---|---|---|
| Claude | native | chat; steers a Claude Code session on your machine; a push when it needs a decision |
| Muse (Meta) | native | chat, an activity log, an Approvals tab, what it remembers, access per connector |
| Hermes Mobile | native client of your gateway | chat, tool-call approvals, routines, voice; runtime, memory and keys stay on the gateway |
| Home Assistant | native | dashboards; notices whose buttons call the server |
| Immich | native (Flutter) | backup in the background; administration stays on the web |
| Open WebUI | home-screen web app | the desktop's chat, one UI everywhere |
| ntfy | native | for a self-hosted server, ntfy.sh relays an empty poke and the phone fetches the message |

Every one keeps the agent on the server; the phone is chat, "needs you" and a log. Native buys background work and
buttons on a notice. We need neither: a card is answered after it is read whole.

## Options

| | Home-screen web app | Wrapped (Capacitor) | Native (SwiftUI) |
|---|---|---|---|
| Code | the console, plus a service worker | the console in a web view, plus a shell | a second UI over the API |
| Push | web push, iOS 16.4+, home-screen only | native push | native push |
| Publishing | none | $99 a year; App Review may refuse a wrapped site (4.2); TestFlight builds last 90 days | the same, without the 4.2 risk |
| Upkeep | none extra | a shell, Xcode and SDK bumps | every screen twice |
| Security | the console's CSP, cookie and sign-in | adds a native bridge into the page | a second client to review |

**Decision: the home-screen web app.** It is the console, so a change lands once and the phone has it after the next
`./install.sh update`, with no store and no build. Web push does the one thing a tab cannot: tell you a card waits. Its
limits are accepted: only Safari installs it, push asks from a tap in the home-screen app, every push shows a notice.
Android's Chrome runs the same app.

**What would make us switch:** web push missing cards over a month (the nudge receipts against cards answered), or a
need only native apps get (background upload, Siri, a widget). Then Capacitor around the same bundle, never a second UI.

## Phone scope

Below the `nav` width the console already draws a tab bar of `TAB_SLOTS` and a More of `MORE_SLOTS`
(`frontend/src/contract/index.ts`). Phone scope is those two lists and one row; no screen is rewritten.

| Where | Screens | Why |
|---|---|---|
| Tab bar | Today (Needs you), Chat, Activity (History), Memory, More | talk, decide, see what it did and knows |
| More | Tasks, Spaces, Plugins (on or off, per-tool Allow, Ask, Off), Settings, Advanced | switches, not forms |
| Settings on a phone | account and sign-out, notifications, the chat model among those set up, the starting mode, time zone, appearance | one switch or pick each |
| On a computer | adding a plugin or connector, keys and the vault, model setup, Advanced's levers, System view, Map, Trace, backup, memory import | long forms, secrets, a wide view |

A computer-only section shows one row, "Set up on a computer", with the address. It still opens if followed: nothing
is hidden silently or refused.

## A card on the phone

```mermaid
flowchart LR
  phone([Phone: home-screen app]) -->|HTTPS over the tailnet| ts[tailscale serve]
  ts -->|127.0.0.1:8080| console
  console -->|your message| agent
  agent -->|every tool call| sentinel
  sentinel -->|card| console
  console -->|nudge| channels
  channels --> smkc[smokescreen-channels] --> push((Apple push service))
  push -.->|"waiting on you"| phone
```

1. A run pauses on a card. `about_pause` in `core/agent/loop/nudge.py` already decides whether to tell you and keeps
   quiet hours; today it logs `no_channel`.
2. Delivery is a channel: a web push adapter in the channels service, behind `ports.Channel` like Discord. hostd lends
   it the VAPID key as it lends a bot token; it leaves through smokescreen-channels, whose list gains only the browsers' push services
   (`*.push.apple.com`, `fcm.googleapis.com`, `updates.push.services.mozilla.com`, `*.notify.windows.com`); private
   addresses stay refused. The console gains no route out: rt-36 stays two calls.
3. The payload is the nudge's words, the tool's name and the card's link, never its arguments or what the run read: a
   lock screen shows it (the rule `notify.ts` keeps). It is encrypted to the phone; the push service sees only that one was sent.
4. A tap opens the app on the card, fetched over the tailnet: the console's `ApprovalCard`, exact action, seen-box rule,
   the same verbs and fingerprint.
5. The answer passes the one gate, `require_presence` in `core/api/v1/account.py`. Over the tailnet's HTTPS,
   `approvals.reauth` `auto` reads `off`, so signed in is enough (decision 2). `risky` or `always` in Settings › Advanced
   make a high-stakes card, or every allow, ask the password. Phase 3 adds a passkey as a second proof those levels take, its
   WebAuthn challenge bound to the card's fingerprint, so Face ID signs that card and no other.

Push is turned on by a tap in Settings › Notifications, signed in; an API token cannot enrol. Each enrolment is listed
with its device name and Remove; a desktop browser may enrol too. An enrolled Discord or Telegram chat may get the same
nudge as a link, but the card is answered in the console: a chat message is never the proof.

## Reaching the server

Tailscale and `tailscale serve`, as [remote access](../running/remote-access.md) sets up; never `tailscale funnel`.
Service workers, web push and passkeys need HTTPS. A passkey is bound to its name: enrol it on the tailnet name.

**The session.** A home-screen app keeps its cookies apart from Safari: sign in once inside it. The cookie lasts seven
days (`SESSION_MAX_AGE_S`); passkey sign-in (phase 4) makes that a glance. Safari's seven-day storage cap spares
home-screen apps, and the session is a server-set `HttpOnly` cookie anyway.

**The service worker caches nothing** and answers no fetch: it shows a notice and opens a link. An update shows on the
next open, and a stale page never decides a card. Off the tailnet the app does not open.

**Losing the phone.** Remove it from the tailnet in Tailscale's admin page, then change the password, which ends every
other session. Phase 2 adds removing its push enrolment; phase 4, its passkey and a sessions list with Sign out.

## One code path

- **Server:** no route, header or rule keyed on the device. Push is a channel any browser can enrol; the passkey is a
  proof the one gate takes for every door.
- **Console:** the phone layout is breakpoints and the two slot lists. A repo test fails on device sniffing in
  `frontend/src` outside `kernel/shell/` or anywhere in `core/api` (`navigator.userAgent`, `navigator.standalone`,
  `display-mode`, `iPhone`), and on a route path naming `phone` or `mobile`.
- **The service worker** holds no state and decides nothing.

## Data

Your data lives in Docker volumes (`state`, `memory`, `secrets` and the rest in `docker-compose.yml`). `./install.sh
update` and a fresh image pull keep them; only `docker compose down -v` deletes them. A new install in another folder
reuses them (the compose project is `openassist`); a second instance needs its own `COMPOSE_PROJECT_NAME`. Move data with [backup and restore](../running/backup-restore.md). The phone holds nothing.

Memory import (#41) writes Markdown notes marked imported, after you review them. Upload and review are computer work;
on the phone, Memory shows each with its tag, to read, edit or forget. Imported text is data, never instructions.

## Adopt before build

| Need | Adopt | Not built |
|---|---|---|
| Web push and its encryption | `pywebpush`, `py-vapid` | RFC 8291 by hand |
| Passkeys, server | `webauthn` (py_webauthn) | attestation by hand |
| Passkeys, page | `navigator.credentials` | a front-end library |
| Service worker | the Push and Notifications APIs | Workbox: nothing is cached |
| HTTPS | `tailscale serve` | certificates of our own |

## Phases

Each ships alone and ends with a walk on a real phone over a real tailnet, recorded in `STATUS.md`.

0. **Use it as it is** (no code): remote access, Add to Home Screen, sign in, answer a card. This is #38's phone box;
   each gap becomes an issue.
1. **Phone layout:** the tab bar above, "Set up on a computer" rows, the manifest's `id` and `scope`, safe-area insets,
   the sniffing test.
2. **Push for cards:** service worker, enrolment and Remove, the channels adapter. Done when a paused run's notice
   opens its card, and Remove stops the next one.
3. **Passkey per card**, bound to the fingerprint, for the reauth levels that ask.
4. **Passkey sign-in** and the sessions list.

## Decisions (owner, 2026-12-29)

1. **Tab bar:** Today, Chat, Activity, Memory, More; Tasks, Spaces and Plugins go to More.
2. **Answers off the box:** no extra step; signed in over the tailnet is enough. `risky` or `always` adds the
   password. Accepted: an unlocked phone can approve.
3. **Lock screen:** the tool's name, never its arguments.
4. **Quiet hours (22:00 to 07:00)** hold card pushes, as the nudge does.
5. **No App Store app** unless a switch trigger is met.

## Done when

- Each phase's walk is recorded, and a card is answered on the phone (#39).
- The sniffing test holds, and no route or rule names a device.

Sources: WebKit on [web push](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/),
[badges](https://webkit.org/blog/14112/badging-for-home-screen-web-apps/) and
[storage](https://webkit.org/blog/10218/full-third-party-cookie-blocking-and-more/);
[Claude Code on mobile](https://code.claude.com/docs/en/mobile);
[Hermes Mobile](https://alphasignal.ai/news/nous-research-ships-hermes-agent-to-ios-and-android-for-remote-ai-supervision);
[Muse](https://apps.apple.com/app/6760173601);
[Home Assistant](https://companion.home-assistant.io/docs/notifications/actionable-notifications);
[Immich](https://docs.immich.app/features/mobile-app); [Open WebUI](https://docs.openwebui.com/features/PWA);
[ntfy](https://docs.ntfy.sh/config/); [App Review 4.2](https://developer.apple.com/app-store/review/guidelines/#minimum-functionality);
[TestFlight](https://developer.apple.com/testflight/).
