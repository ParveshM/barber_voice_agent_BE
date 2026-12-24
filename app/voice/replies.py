"""Fixed Malayalam replies (docs/conversation-design.md, sections 2 and 5).

The agent uses these word for word. The fallback path uses them directly, without the LLM.
Everyday spoken Palakkad Malayalam. Each says only what the caller needs to hear: never
the queue, the system, tools or rules.
"""

import re

PRIVACY_NOTICE = "നമസ്കാരം, ബാർബർ ഷോപ്പിലെ AI സഹായിയാണ്. ഈ കോൾ എടുക്കുന്നത് AI ആണ്."
GREETING = "എന്താ വേണ്ടത്?"

OUT_OF_SCOPE = "ക്ഷമിക്കണം, അതിന് എനിക്ക് സഹായിക്കാൻ പറ്റില്ല."
STILL_UNCLEAR = "ക്ഷമിക്കണം, എനിക്ക് ശരിക്ക് മനസ്സിലായില്ല. ബാർബറോട് തിരിച്ചു വിളിക്കാൻ പറയട്ടെ?"
CALLBACK_CREATED = "ശരി, ബാർബർ കുറച്ചു കഴിഞ്ഞ് തിരിച്ചു വിളിക്കും."
HIDDEN_CALLER_ID = "നിങ്ങളുടെ നമ്പർ കാണുന്നില്ല, അതോണ്ട് ഇത് ചെയ്യാൻ പറ്റില്ല. നമ്പർ മറയ്ക്കാതെ ഒന്നൂടെ വിളിക്കാമോ?"
CLOSING = "ശരി, നന്ദി."
RE_ASK = "ഒന്നൂടെ പറയാമോ? എന്താ വേണ്ടത്?"
WHO_AM_I = "ഞാൻ ഈ ബാർബർ ഷോപ്പിലെ AI സഹായിയാണ്. എന്താ വേണ്ടത്?"

# Said instead of a model reply that claims a callback no tool created (agent guard).
ASK_CALLBACK = "ബാർബറോട് തിരിച്ചു വിളിക്കാൻ പറയട്ടെ?"

# Pipeline only (never shown to the LLM): first failed turn, then a second one in a row.
SAY_AGAIN = "ക്ഷമിക്കണം, ശരിക്ക് കേട്ടില്ല. ഒന്നൂടെ പറയാമോ?"
HOLD_ON = "ഒന്ന് നോക്കട്ടെ."  # the reply is taking long
STILL_THERE = "ഹലോ, കേൾക്കുന്നുണ്ടോ?"  # the caller has gone quiet
SYSTEM_TROUBLE = "ക്ഷമിക്കണം, ഇപ്പൊ ശരിയാവുന്നില്ല. ബാർബർ കുറച്ചു കഴിഞ്ഞ് തിരിച്ചു വിളിക്കും."
SYSTEM_TROUBLE_HIDDEN_ID = "ക്ഷമിക്കണം, ഇപ്പൊ ശരിയാവുന്നില്ല. കുറച്ചു കഴിഞ്ഞ് ഒന്നൂടെ വിളിക്കാമോ?"


_PLUS_PAIR = re.compile(
    r"([\u0D00-\u0D7F]+)\u0D4D\s*\+\s*([\u0D00-\u0D7F]+)\u0D4D(?![\u0D00-\u0D7F])"
)


def speakable(text: str) -> str:
    """Service names like "Haircut + Shave" as a person says them: "both, together".

    The model copies the "+" whatever the prompt says, so it is replaced here."""
    text = _PLUS_PAIR.sub("\\1\u0d41\u0d02 \\2\u0d41\u0d02 ഒരുമിച്ച്", text)
    return re.sub(r"\s*\+\s*", " പ്ലസ് ", text)


def too_far_ahead(max_days: int) -> str:
    """Reply for a day beyond the booking window; the window comes from shop settings."""
    if max_days == 0:
        return "അയ്യോ, ഇന്നത്തേക്കേ ബുക്ക് ചെയ്യാൻ പറ്റൂ. ഇന്ന് മതിയോ?"
    return f"അയ്യോ, അത്രേം ദൂരെ ബുക്ക് ചെയ്യാൻ പറ്റില്ല. അടുത്ത {max_days} ദിവസത്തിനുള്ളിൽ ഏത് ദിവസം വേണം?"


def fixed_replies(max_days: int) -> dict[str, str]:
    """Shown to the LLM in the system prompt: situation → exact reply.

    Only the still-unclear reply offers a callback; otherwise a callback is made only when
    the caller asks for one or for the barber.
    """
    return {
        "Anything you cannot answer (prices, payments, other topics)": OUT_OF_SCOPE,
        "A day after the last day in the calendar, or a tool returned too_far_ahead": (
            too_far_ahead(max_days)
        ),
        "Caller asks who you are or your name": WHO_AM_I,
        "Not understood (first time)": RE_ASK,
        "Still unclear for the second turn in a row (offers a callback)": STILL_UNCLEAR,
        "After create_callback succeeded": CALLBACK_CREATED,
        "A tool returned caller_id_hidden": HIDDEN_CALLER_ID,
        "Closing, when the caller is done": CLOSING,
    }
