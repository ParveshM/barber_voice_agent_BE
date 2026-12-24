# ADR-001: Phone line — online number (Vobiz)

- **Status:** Proposed, **paused** (2026-12-24). The project stops at browser calls for now. Not accepted until the conditions below are met.
- **Date:** 2026-12-24

## Context

The shop's number is forwarded to a line the AI answers. That line must pass audio both ways, give us the caller's number, and cost as little as possible (the project's software budget is ₹0).

## Options

| Option | Cost | Notes |
| --- | --- | --- |
| 4G modem + second SIM + Asterisk | Modem once, plus a SIM plan | Original plan. VoLTE support is the main risk; one call at a time |
| Spare phone over Bluetooth + Asterisk | SIM plan | Local testing only; needs Linux; not tried |
| **Vobiz online number** | Number from $5/month + calls | No hardware or Asterisk. Trial cannot receive calls. Incoming rate for India not published ("voice from ₹0.42/min") |
| Plivo online number | ₹200/month + ₹0.38/min, streaming included | Clearest prices, but signup rejected a personal email address |
| Exotel | Streaming priced through sales | Not pursued |
| Twilio | No local Indian numbers | Excluded |

Prices are from the providers' own pages on 2026-12-24. None state whether GST is included.

## Proposed decision

Use an online number, starting with Vobiz. Keep provider code in `app/voice/telephony/`, so Plivo or a modem can replace it.

## Conditions before accepting

1. The user approves the monthly cost.
2. A forwarded call shows the **original caller's** number, on the barber's operator. Without it, bookings cannot be matched to callers.
3. Vobiz confirms an individual can use the service this way, the incoming price, and GST.
4. Audio is clear enough for Koyal, and replies stay under 3 s (typical).

If 2 fails, go back to the modem option.

## Consequences

- Breaks the ₹0 budget; forwarded minutes may also be charged on the shop's plan.
- Call audio passes through a third party. Add to ADR-006.
- The app needs a public address (Cloudflare Tunnel) and working internet at the shop. If either is down, forwarded calls must still reach the barber: design this in M5.
- CLAUDE.md sections 5, 6, 15 and 18 assume Asterisk and need updating if this is accepted.
