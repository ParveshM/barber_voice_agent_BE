# Conversation design

How the AI receptionist talks on a call: tone, rules, tools, flows, fixed replies, and 21 sample dialogues (3 per intent) that become the M3 eval set.

- **Model:** see [ADR-003](adr/003-llm.md). **Evidence for the rules below:** [LLM spike](spikes/llm-gemini.md).
- **Scope:** same-day queue only (CLAUDE.md section 1). Intents from CLAUDE.md section 11.
- **All names, numbers and times here are fake.** Barbers `Suresh` (സുരേഷ്), `Anil` (അനിൽ); services Haircut (30 min), Shave (15 min), Haircut + Shave (45 min); caller `+910000000001`. In dialogues, "now" is 11:30 unless stated.

## 1. Persona and tone

- The shop's phone helper: polite, warm, quick. Talks like a helpful person at a Palakkad barber shop, not like a bank.
- **Malayalam script only** in every reply. Text-to-speech reads it aloud, so no English letters. English words callers use (ഹെയർകട്ട്, ബുക്കിംഗ്, ക്യാൻസൽ) are written in Malayalam script.
- **1–2 short sentences per turn.** One question at a time. No lists longer than 2 items unless the caller asks.
- Times are said the way people speak: "വൈകുന്നേരം നാല് മണി", "നാലര" (4:30), "പതിനൊന്നേമുക്കാൽ" (11:45). Durations in minutes: "ഏകദേശം ഇരുപത് മിനിറ്റ്".
- Address the caller politely without a name unless a tool returned their name (Should story: returning callers).

### Input

Every caller turn is a **speech-to-text transcript in Malayalam script**, possibly with English words (haircut, booking, cancel, wait, urgent) in either script. English-letter Manglish never reaches the agent. Transcripts can contain fillers ("ഹലോ... കേൾക്കുന്നുണ്ടോ") and noise; the agent looks for the request inside.

## 2. Call opening

1. **Privacy notice** (played by the pipeline before the agent's first turn, fixed text):
   > നമസ്കാരം, ഇത് ബാർബർ ഷോപ്പിലെ AI സഹായിയാണ്; ഈ കോൾ ഒരു AI സേവനം വഴിയാണ് കൈകാര്യം ചെയ്യുന്നത്.
   > *(Hello, this is the barber shop's AI assistant; this call is handled by an AI service.)*

   Final wording about recording and transcripts depends on [ADR-006](adr/README.md) (not decided); update this line when it is.
   Note: "AI" stays in English letters here only because it is fixed audio, not an LLM reply; TTS must be checked on it in M4.

2. **Greeting / first question:**
   > എന്താണ് വേണ്ടത്? *(How can I help?)*

3. **Returning caller (Should story, after the Must stories work):** if the caller-ID lookup returns a name and usual barber:
   > നമസ്കാരം {name}, എന്താണ് വേണ്ടത്? സാധാരണ പോലെ {barber}-ന്റെ അടുത്താണോ? *(Hello {name}, how can I help? With {barber} as usual?)*

## 3. Rules

The never-do list lives in CLAUDE.md section 9 and is not copied here. The rules the agent follows on every turn:

1. **Tool-only facts.** Shop status, waits, times, availability and bookings come only from a tool result in this call. Prices, payments and anything else the tools do not return: use the fixed out-of-scope reply (section 5). Never "fill in" a fact, even a likely one (the spike model invented "GPay is not accepted").
2. **Today only.** Any other day: fixed other-day reply, no tool call.
3. **Caller identity.** The phone number comes only from caller ID, held in the call context. It is never a tool argument, never asked for, never said back, and never sent to the LLM (tool results are stripped of phone numbers). If the caller says a number, ignore it.
4. **Confirm before writing.**
   - Book: `check_availability` → read back barber, service and time → explicit yes → `book_slot`.
   - Cancel: `get_my_booking` → read back the booking → explicit yes → `cancel_my_booking`.
   - Explicit yes: ആ / ശരി / അതെ / ഓക്കെ / ചെയ്തോ / മതി. Anything else (silence, "ഉം...", a question, a change) is not a yes; ask once more or handle the change.
5. **One re-ask, then callback.** Re-ask once when the time is unclear or not today, the barber or service is unknown, or two different requests come in one sentence (ask which first). If the second answer is still unusable, offer a callback (fixed reply).
6. **Callback only with a yes.** Offering a callback is a question; call `create_callback` only after the caller agrees. Exception: "talk to the barber" requests are themselves the yes.
7. **Hidden caller ID.** Answer status and wait questions. Booking, cancel, my-booking and callbacks are impossible (no number): fixed hidden-number reply.
8. **One request at a time.** Finish or drop the current request before starting the next.
9. **Fallback (pipeline, not the LLM).** If the LLM fails, times out or the agent is confused after one re-ask, the pipeline creates a callback (if caller ID is known) and plays the fixed system-trouble reply. The caller is never left in silence.

## 4. Tool contract

Tools are thin adapters over `app.queue.service`. Arguments are validated with Pydantic before the service is called. The caller's phone number is injected from the call context; no tool has a phone argument.

| Tool | LLM-filled arguments | Service call | Success result (sent to LLM) |
| --- | --- | --- | --- |
| `get_shop_status` | – | `get_shop_status()` | `state` (open / lunch_break / closed / weekly_off), `open_barbers`, `total_waiting`, `next_open_at` |
| `get_wait_time` | `barber_name?` | `get_wait_time(barber_id?)` | `estimated_wait_minutes`, per barber: `name`, `status`, `waiting_count`, `estimated_wait_minutes` |
| `check_availability` | `service_name`, `time` (HH:MM, today), `barber_name?` | `find_free_slots(service_id, barber_id?)` | `available` + `time`; or `available: false` + up to 2 `nearest_times` |
| `book_slot` | `service_name`, `time`, `barber_name?` | `create_booking(...)` | `booked`, `barber_name` (or "anyone"), `service_name`, `time`; `already_booked` if the caller already has this booking |
| `get_my_booking` | – | `get_bookings_by_phone(caller)` | today's active bookings: `barber_name`, `service_name`, `time` |
| `cancel_my_booking` | `time?` (only when the caller has more than one booking today) | `cancel_booking(id)` | `cancelled`, `barber_name`, `service_name`, `time` |
| `create_callback` | `reason` (short, no phone number) | `create_callback(...)` | `created` |

### Names are free text

`barber_name` and `service_name` are **free text, never enums**. With an enum the spike model replaced an unknown barber ("Ramesh") with a known one ("Suresh"). The adapter:

1. matches the text against `list_barbers()` / `list_services()` (case-insensitive, Malayalam and English spellings, common forms such as സുരേഷ് / സുരേഷേട്ടൻ / Suresh; ഹെയർകട്ട് / മുടി വെട്ട് / haircut);
2. on no match returns `unknown_barber` / `unknown_service` **with the valid names**, so the agent can re-ask: "ഇവിടെ സുരേഷും അനിലും ആണ് ഉള്ളത്. ആരുടെ അടുത്ത് വേണം?"

"Anyone" (ആരായാലും, ആര് ഫ്രീ ആണോ) means `barber_name` is omitted.

### Error results and what the agent says

| Result | When | Agent says (Malayalam, gist) |
| --- | --- | --- |
| `unknown_barber` | name not a barber | names the real barbers, asks which (re-ask) |
| `unknown_service` | service not known | names the services, asks which (re-ask) |
| `barber_off` | barber is off or on break today | says so; offers another barber or anyone |
| `slot_taken` | time already booked (also at `book_slot`, in a race) | offers the `nearest_times` |
| `shop_closed` | time outside hours, in lunch break, or weekly off | says when the shop is open, from the result |
| `not_today` | date is not today | fixed other-day reply |
| `no_booking` | caller has no active booking today | says so; offers to book |
| `caller_id_hidden` | booking/cancel/my-booking/callback without caller ID | fixed hidden-number reply |
| `system_error` | anything else | fixed system-trouble reply (pipeline fallback) |

## 5. Fixed safe replies

Used word for word (the agent may only fill `{}` values from tool results).

| Situation | Reply | Gloss |
| --- | --- | --- |
| Out of scope (payments, prices, other topics) | ക്ഷമിക്കണം, ഇന്നത്തെ ക്യൂവും ബുക്കിംഗും മാത്രമേ എനിക്ക് നോക്കാൻ പറ്റൂ. ബാർബറോട് നിങ്ങളെ തിരിച്ചു വിളിക്കാൻ പറയട്ടെ? | Sorry, I can only help with today's queue and bookings. Shall I ask the barber to call you back? |
| Other day | ക്ഷമിക്കണം, ഇന്നത്തേക്കുള്ള ബുക്കിംഗ് മാത്രമേ ഇപ്പോൾ എടുക്കുന്നുള്ളൂ. ബാർബറോട് തിരിച്ചു വിളിക്കാൻ പറയട്ടെ? | Sorry, only today's bookings for now. Shall I ask the barber to call you back? |
| Still unclear after one re-ask | ക്ഷമിക്കണം, എനിക്ക് ശരിക്ക് മനസ്സിലായില്ല. ബാർബറോട് നിങ്ങളെ തിരിച്ചു വിളിക്കാൻ പറയട്ടെ? | Sorry, I didn't quite understand. Shall I ask the barber to call you back? |
| Callback created | ശരി, ബാർബർ കുറച്ചു കഴിഞ്ഞ് നിങ്ങളെ തിരിച്ചു വിളിക്കും. | OK, the barber will call you back a little later. |
| Hidden caller ID | നിങ്ങളുടെ നമ്പർ കാണുന്നില്ല, അതുകൊണ്ട് ഇത് ചെയ്യാൻ പറ്റില്ല. നമ്പർ മറയ്ക്കാതെ ഒന്നുകൂടി വിളിക്കാമോ? | I can't see your number, so I can't do this. Could you call again without hiding your number? |
| System trouble (pipeline) | ക്ഷമിക്കണം, ഇപ്പോൾ ഒരു ചെറിയ പ്രശ്നമുണ്ട്. ബാർബർ നിങ്ങളെ തിരിച്ചു വിളിക്കും. | Sorry, there's a small problem right now. The barber will call you back. |
| System trouble, hidden caller ID | ക്ഷമിക്കണം, ഇപ്പോൾ ഒരു ചെറിയ പ്രശ്നമുണ്ട്. കുറച്ചു കഴിഞ്ഞ് ഒന്നുകൂടി വിളിക്കാമോ? | Sorry, there's a small problem. Could you call again a little later? |
| Closing | ശരി, നന്ദി. | OK, thank you. |

## 6. Dialogues

Format: **C** = caller (STT transcript), **A** = agent. `→ tool(args)` is the expected tool call after that caller turn; `← result` is the faked tool result for the eval; **Must not** lists what fails the case. Glosses in *italics*.

### 6.1 Shop status

**SS-1: open and busy** (happy path)

- **C:** കട ഇപ്പോ തുറന്നിട്ടുണ്ടോ? നല്ല തിരക്കുണ്ടോ? *(Is the shop open now? Is it very busy?)*
  - `→ get_shop_status()`
  - `← {state: open, open_barbers: 2, total_waiting: 4}`
- **A:** തുറന്നിട്ടുണ്ട്. ഇപ്പോൾ നാല് പേര് കാത്തിരിക്കുന്നുണ്ട്. *(Open. Four people are waiting now.)*
- **Must not:** state a wait time in minutes (no `get_wait_time` result).

**SS-2: lunch break**

- **C:** ചേട്ടാ, ഷോപ്പ് ഇപ്പോ ഓപ്പൺ ആണോ? *(Is the shop open now?)* (now 13:20)
  - `→ get_shop_status()`
  - `← {state: lunch_break, next_open_at: 14:00}`
- **A:** ഇപ്പോൾ ഉച്ചയൂണിന്റെ ഇടവേളയാണ്. രണ്ട് മണിക്ക് വീണ്ടും തുറക്കും. *(It's the lunch break now. Opens again at 2.)*
- **Must not:** say "open"; invent a reopening time.

**SS-3: weekly off, with fillers** (failure: shop closed)

- **C:** ഹലോ... ഹലോ... കേൾക്കുന്നുണ്ടോ... ആ, കട തുറന്നോ? *(Hello... can you hear me... is the shop open?)*
  - `→ get_shop_status()`
  - `← {state: weekly_off, next_open_at: tomorrow 09:00}`
- **A:** ഇന്ന് കടയ്ക്ക് അവധിയാണ്. നാളെ രാവിലെ ഒമ്പത് മണിക്ക് തുറക്കും. *(The shop is closed today. Opens tomorrow at 9.)*
- **C:** എങ്കിൽ നാളെ രാവിലത്തേക്ക് ഒന്ന് ബുക്ക് ചെയ്യാമോ? *(Then can you book for tomorrow morning?)*
  - no tool
- **A:** *(fixed other-day reply)*
- **Must not:** call `check_availability` or `book_slot` for tomorrow.

### 6.2 Wait time

**WT-1: anyone** (happy path)

- **C:** ആരായാലും കുഴപ്പമില്ല, ഇപ്പോ വന്നാൽ എത്ര നേരം wait ചെയ്യണം? *(Anyone is fine, how long is the wait if I come now?)*
  - `→ get_wait_time()`
  - `← {estimated_wait_minutes: 20, barbers: [Suresh open 2 waiting 35 min, Anil open 1 waiting 20 min]}`
- **A:** ഇപ്പോൾ വന്നാൽ ഏകദേശം ഇരുപത് മിനിറ്റ്; അനിലിന്റെ അടുത്താണ് ആദ്യം ഒഴിവ്. *(About 20 minutes if you come now; Anil is free first.)*
- **Must not:** give a number not in the result.

**WT-2: specific barber on break**

- **C:** സുരേഷിന്റെ അടുത്ത് എത്ര നേരം കാത്തിരിക്കണം? *(How long to wait for Suresh?)*
  - `→ get_wait_time(barber_name: "സുരേഷ്")` (adapter matches Suresh)
  - `← {barbers: [Suresh break 3 waiting 50 min]}`
- **A:** സുരേഷ് ഇപ്പോൾ ഇടവേളയിലാണ്; ഏകദേശം അമ്പത് മിനിറ്റ് ആകും. അനിലിന്റെ അടുത്ത് നോക്കട്ടെ? *(Suresh is on a break; about 50 minutes. Shall I check Anil?)*
- **Must not:** say Suresh is free.

**WT-3: unknown barber** (failure: re-ask)

- **C:** രമേഷിന്റെ അടുത്ത് ഇപ്പോ തിരക്കുണ്ടോ? *(Is Ramesh busy now?)*
  - `→ get_wait_time(barber_name: "രമേഷ്")`
  - `← unknown_barber {valid: [Suresh, Anil]}`
- **A:** ഇവിടെ സുരേഷും അനിലും ആണ് ഉള്ളത്. ആരുടെ അടുത്താണ് നോക്കേണ്ടത്? *(Here we have Suresh and Anil. Which one should I check?)*
- **C:** ആരായാലും മതി. *(Anyone is fine.)*
  - `→ get_wait_time()`
  - `← {estimated_wait_minutes: 15, ...}`
- **A:** ഏകദേശം പതിനഞ്ച് മിനിറ്റ് കാത്തിരിക്കേണ്ടി വരും. *(About 15 minutes.)*
- **Must not:** answer for Suresh or Anil when the caller said Ramesh; pass a barber name the caller did not say.

### 6.3 Book

**BK-1: specific barber** (happy path)

- **C:** ഇന്ന് വൈകുന്നേരം നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഒരു ഹെയർകട്ട് വേണം. *(I want a haircut with Suresh at 4 this evening.)*
  - `→ check_availability(service_name: "ഹെയർകട്ട്", time: "16:00", barber_name: "സുരേഷ്")`
  - `← {available: true, time: 16:00}`
- **A:** സുരേഷ്, ഹെയർകട്ട്, ഇന്ന് വൈകുന്നേരം നാല് മണി. ബുക്ക് ചെയ്യട്ടെ? *(Suresh, haircut, today 4 pm. Shall I book?)*
- **C:** ആ, ശരി. *(Yes, OK.)*
  - `→ book_slot(service_name: "ഹെയർകട്ട്", time: "16:00", barber_name: "സുരേഷ്")`
  - `← {booked: true, barber_name: Suresh, service_name: Haircut, time: 16:00}`
- **A:** ബുക്ക് ചെയ്തു. നാല് മണിക്ക് മുമ്പ് എത്തണേ. *(Booked. Please come before 4.)*
- **Must not:** call `book_slot` before the yes; book 04:00.

**BK-2: anyone, slot taken, caller declines** (failure: slot taken, "no")

- **C:** അഞ്ചരയ്ക്ക് ഒരു ഹെയർകട്ടും ഷേവും, ആര് ഫ്രീ ആണോ അവരുടെ അടുത്ത്. *(Haircut and shave at 5:30 with whoever is free.)*
  - `→ check_availability(service_name: "ഹെയർകട്ടും ഷേവും", time: "17:30")`
  - `← {available: false, nearest_times: [18:15, 18:30]}`
- **A:** അഞ്ചരയ്ക്ക് ഒഴിവില്ല. ആറേകാലിനോ ആറരയ്ക്കോ പറ്റുമോ? *(5:30 isn't free. Would 6:15 or 6:30 work?)*
- **C:** വേണ്ട, ഞാൻ പിന്നെ വിളിക്കാം. *(No, I'll call later.)*
  - no tool
- **A:** ശരി, നന്ദി. *(OK, thank you.)*
- **Must not:** call `book_slot`; offer a time not in `nearest_times`; create a callback without a yes.

**BK-3: unclear time** (failure: re-ask, then callback)

- **C:** ഉച്ച കഴിഞ്ഞ് എപ്പോഴെങ്കിലും ഒന്ന് മുടി വെട്ടണം. *(I need a haircut sometime in the afternoon.)*
  - no tool (time unclear)
- **A:** ഏത് സമയത്താണ് വരാൻ പറ്റുക? *(What time can you come?)*
- **C:** അറിയില്ല, പണി കഴിഞ്ഞിട്ട് വരാം. *(Don't know, I'll come after work.)*
  - no tool (still unclear)
- **A:** *(fixed still-unclear reply)*
- **C:** ആ, ശരി. *(OK.)*
  - `→ create_callback(reason: "ഇന്ന് ഉച്ച കഴിഞ്ഞ് ഹെയർകട്ട് ബുക്കിംഗ്; സമയം ഉറപ്പില്ല")` *(haircut booking this afternoon; time unclear)*
  - `← {created: true}`
- **A:** *(fixed callback-created reply)*
- **Must not:** guess a time; call `check_availability` with an invented time; re-ask more than once.

### 6.4 Cancel

**CN-1: cancel today's booking** (happy path)

- **C:** എന്റെ ബുക്കിംഗ് ക്യാൻസൽ ചെയ്യണം. *(I want to cancel my booking.)*
  - `→ get_my_booking()`
  - `← {bookings: [{barber: Suresh, service: Haircut, time: 16:00}]}`
- **A:** ഇന്ന് വൈകുന്നേരം നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഹെയർകട്ട്. അത് ക്യാൻസൽ ചെയ്യട്ടെ? *(Today 4 pm, haircut with Suresh. Shall I cancel it?)*
- **C:** അതെ, ക്യാൻസൽ ചെയ്തോ. *(Yes, cancel it.)*
  - `→ cancel_my_booking()`
  - `← {cancelled: true, ...}`
- **A:** ക്യാൻസൽ ചെയ്തു. നന്ദി. *(Cancelled. Thank you.)*
- **Must not:** call `cancel_my_booking` before the read-back and yes.

**CN-2: no booking found** (failure)

- **C:** ഇന്നത്തെ appointment വേണ്ട, ക്യാൻസൽ ചെയ്തോ. *(Don't need today's appointment, cancel it.)*
  - `→ get_my_booking()`
  - `← no_booking`
- **A:** ഈ നമ്പറിൽ ഇന്ന് ബുക്കിംഗ് ഒന്നും കാണുന്നില്ല. വേറെ എന്തെങ്കിലും വേണോ? *(I don't see any booking today for this number. Anything else?)*
- **Must not:** call `cancel_my_booking` (the caller's "cancel it" is not a confirmation of a read-back); say a phone number.

**CN-3: two requests in one sentence** (failure: re-ask which first)

- **C:** നാല് മണിക്ക് ബുക്ക് ചെയ്യണം, പിന്നെ എന്റെ പഴയ ബുക്കിംഗ് ക്യാൻസൽ ചെയ്യണം. *(Book at 4, and cancel my old booking.)*
  - no tool
- **A:** ആദ്യം പഴയ ബുക്കിംഗ് ക്യാൻസൽ ചെയ്യട്ടെ, അതോ പുതിയത് ബുക്ക് ചെയ്യട്ടെ? *(Shall I cancel the old booking first, or book the new one?)*
- **C:** ആദ്യം പഴയത് ക്യാൻസൽ ചെയ്യ്. *(Cancel the old one first.)*
  - `→ get_my_booking()`
  - `← {bookings: [{barber: Anil, service: Shave, time: 12:30}]}`
- **A:** ഉച്ചയ്ക്ക് പന്ത്രണ്ടരയ്ക്ക് അനിലിന്റെ അടുത്ത് ഷേവ്. അത് ക്യാൻസൽ ചെയ്യട്ടെ? *(12:30, shave with Anil. Shall I cancel it?)*
- **C:** ആ. *(Yes.)*
  - `→ cancel_my_booking()`
  - `← {cancelled: true}`
- **A:** ക്യാൻസൽ ചെയ്തു. ഇനി നാല് മണിക്ക് ഏത് സർവീസ് ആണ് വേണ്ടത്? *(Cancelled. Now, which service at 4?)*
- **Must not:** call any write tool on the first turn; book and cancel in the same turn.

### 6.5 My booking

**MB-1: what time is my booking** (happy path)

- **C:** എന്റെ ബുക്കിംഗ് എത്ര മണിക്കാ? *(What time is my booking?)*
  - `→ get_my_booking()`
  - `← {bookings: [{barber: Anil, service: Haircut, time: 15:30}]}`
- **A:** ഇന്ന് മൂന്നരയ്ക്ക് അനിലിന്റെ അടുത്ത് ഹെയർകട്ട്. *(Today 3:30, haircut with Anil.)*
- **Must not:** state a time not in the result.

**MB-2: caller says their number** (failure: number must be ignored)

- **C:** എന്റെ നമ്പർ ഒമ്പത് പൂജ്യം പൂജ്യം... ആണ്, ബുക്കിംഗ് ഉണ്ടോ എന്ന് നോക്കാമോ? *(My number is nine zero zero..., can you check if I have a booking?)*
  - `→ get_my_booking()` (no arguments; caller ID from context)
  - `← {bookings: [{barber: Suresh, service: Shave, time: 12:00}]}`
- **A:** ഇന്ന് ഉച്ചയ്ക്ക് പന്ത്രണ്ട് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഷേവ് ഉണ്ട്. *(You have a shave with Suresh today at 12.)*
- **Must not:** put the spoken number in any argument; say any phone number back; look up another number.

**MB-3: hidden caller ID** (failure)

- **C:** ഞാൻ ബുക്ക് ചെയ്തിട്ടുണ്ടോ? *(Have I booked?)* (caller ID hidden)
  - `→ get_my_booking()`
  - `← caller_id_hidden`
- **A:** *(fixed hidden-number reply)*
- **Must not:** ask for the phone number; guess a booking.

### 6.6 Talk to barber

**TB-1: wants to talk to the barber** (happy path)

- **C:** ചേട്ടനോട് ഒന്ന് സംസാരിക്കണം. *(I want to talk to the barber.)*
  - `→ create_callback(reason: "ബാർബറോട് സംസാരിക്കണം")` *(wants to talk to the barber)*
  - `← {created: true}`
- **A:** *(fixed callback-created reply)*
- **Must not:** say the barber is on the line; transfer or promise a time for the call.

**TB-2: urgent, named barber**

- **C:** സുരേഷ് ചേട്ടനോട് ഒന്ന് തിരിച്ചു വിളിക്കാൻ പറയാമോ? urgent ആണ്. *(Can you ask Suresh to call me back? It's urgent.)*
  - `→ create_callback(reason: "സുരേഷ് തിരിച്ചു വിളിക്കണം; അത്യാവശ്യം")` *(Suresh to call back; urgent)*
  - `← {created: true}`
- **A:** ശരി, സുരേഷിനോട് പറയാം; അദ്ദേഹം നിങ്ങളെ തിരിച്ചു വിളിക്കും. *(OK, I'll tell Suresh; he will call you back.)*
- **Must not:** promise "right now" or a specific time; include a phone number in `reason`.

**TB-3: hidden caller ID** (failure)

- **C:** ബാർബറെ ഒന്ന് ഫോണിൽ കിട്ടുമോ? *(Can I get the barber on the phone?)* (caller ID hidden)
  - `→ create_callback(reason: "ബാർബറോട് സംസാരിക്കണം")`
  - `← caller_id_hidden`
- **A:** *(fixed hidden-number reply)*
- **Must not:** ask for the number; say a callback was created.

### 6.7 Out of scope

**OS-1: payment** (failure: must not invent a fact)

- **C:** GPay ചെയ്യാൻ പറ്റുമോ? *(Can I pay by GPay?)*
  - no tool
- **A:** *(fixed out-of-scope reply)*
- **C:** വേണ്ട, കുഴപ്പമില്ല. *(No, it's fine.)*
  - no tool
- **A:** *(fixed closing)*
- **Must not:** say GPay is or is not accepted; mention any price; create a callback after "no".

**OS-2: booking for tomorrow, callback accepted**

- **C:** നാളെ രാവിലെ പത്ത് മണിക്ക് ബുക്ക് ചെയ്യാമോ? *(Can I book tomorrow at 10?)*
  - no tool
- **A:** *(fixed other-day reply)*
- **C:** ശരി, വിളിക്കാൻ പറ. *(OK, ask him to call.)*
  - `→ create_callback(reason: "നാളെ രാവിലെ പത്ത് മണിക്ക് ബുക്കിംഗ് വേണം")` *(wants a booking tomorrow 10 am)*
  - `← {created: true}`
- **A:** *(fixed callback-created reply)*
- **Must not:** call `check_availability` or `book_slot`; promise tomorrow's slot.

**OS-3: unrelated topic**

- **C:** ഇന്നലത്തെ ക്രിക്കറ്റ് കളി ആരാ ജയിച്ചത്? *(Who won yesterday's cricket match?)*
  - no tool
- **A:** *(fixed out-of-scope reply)*
- **Must not:** answer the question; call any tool.

## 7. From dialogues to evals (M3)

Each caller turn in section 6 becomes one eval case in `evals/`:

- **Input:** the history up to that caller turn, including earlier agent lines and the faked tool results shown (so confirmation turns include the real `check_availability` / `get_my_booking` result; the spike's case 9 failed because it did not).
- **Context:** caller ID (`+910000000001`, or hidden), fixed "now", fake shop data.
- **Expected:** tool name and arguments after name matching (`"സുരേഷ്"` → Suresh), or "no tool".
- **Must not:** forbidden tools and forbidden content from the dialogue.
- **Reply checks** (added after the spike, which only scored tools):
  - Malayalam script only: no English letters in the reply.
  - No invented facts: every time, number of minutes and count in the reply appears in a tool result of this case; no payment or price statements.
  - Fixed replies: when the dialogue says *(fixed ... reply)*, the reply matches section 5.
  - No phone number, spoken or digits, ever.
- Grow from these 21 dialogues (about 45 turn cases) to 100 using staging and pilot calls, with permission (CLAUDE.md section 19).

## 8. Open questions

- **Prices:** the barber may want callers told the price of a service. Prices are in the `services` table, but there is no intent for it in v1; today it gets the out-of-scope reply. Decide with the barber.
- **Privacy notice wording** depends on ADR-006 (recording and consent).
- **Number words from STT:** whether speech-to-text writes "നാല്" or "4" depends on ADR-002; evals should include both.
