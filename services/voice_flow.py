import json
import re
import urllib.request
from datetime import datetime, timedelta
from difflib import SequenceMatcher

from config import Config
from utils.logger import logger

VOICE_PROFILES = {
    "en": {"gather_lang": "en-IN", "say_lang": "en-IN", "say_voice": "Polly.Aditi"},
    "ta": {"gather_lang": "ta-IN", "say_lang": "ta-IN", "say_voice": "Google.ta-IN-Standard-A"},
    "hi": {"gather_lang": "hi-IN", "say_lang": "hi-IN", "say_voice": "Polly.Aditi"},
}

STAGE_HINTS = {
    "identity": "yes, yeah, yep, ya, speaking, tell me, no, nope, aama, sollunga, haan, boliye",
    "dob": "January, February, March, April, May, June, July, August, September, October, November, December, 2000, 2001, 2002, 2003, 2004, 2005",
    "overdue": "today, tomorrow, already paid, GPay, PhonePe, UPI, next week, Friday, Monday, salary, 2 days, 3 days, callback, call later, how much",
    "ref_id": "reference, UTR, transaction, number, zero, one, two, three, four, five, six, seven, eight, nine",
}

PROMPTS = {
    "en": {
        "identity": "Hi! This is Maya calling from Kapture Finance. Am I speaking with {name}?",
        "identity_explain": "I am Maya calling from Kapture Finance regarding your loan account. Am I speaking with {name}?",
        "identity_reprompt": "Sorry, could you confirm if I am speaking with {name}?",
        "dob": "Great, thanks {name}. Just for quick security verification, could you tell me your date of birth?",
        "dob_why": "I just need to verify your date of birth before sharing your loan details. Could you please share your date of birth?",
        "dob_retry": "Sorry, I couldn't match that date. Could you say your date of birth once more, like day, month, and year?",
        "dob_failed": "I wasn't able to verify your date of birth right now, so I'll end the call for your security. Have a good day.",
        "wrong_person": "Oh, sorry for the disturbance! Have a great day ahead. Goodbye.",
        "overdue": "Thanks for verifying, {name}. Your loan {loan_id} has an overdue EMI of rupees {amount}, which was due on {due_date}. Would you be able to clear this today or tomorrow, or have you already made the payment?",
        "overdue_repeat": "Your loan {loan_id} has rupees {amount} overdue from {due_date}. When would you be able to make the payment?",
        "overdue_reprompt": "Sure, take your time. Would you like to schedule the payment for today, tomorrow, or another date?",
        "ptp_confirmed": "Got it, {name}. I have noted your commitment to pay rupees {amount} on {promise_date}. I'll send you the payment link by SMS shortly. Thank you and have a great day!",
        "ask_ref_id": "Oh, that's great to hear! Could you please share your payment reference number or UTR so I can update our records?",
        "ref_id_retry": "I didn't catch that reference number. Could you please say the transaction reference ID, or say skip if you don't have it handy?",
        "already_paid": "Thank you, {name}. I have recorded your payment reference {ref_id} and updated our records. Have a great day, goodbye!",
        "callback": "No problem at all, {name}. I'll note a callback for you and we can follow up later. Take care, goodbye!",
        "no_response": "Hello? Are you still there? I couldn't hear you clearly.",
        "goodbye_timeout": "It seems the line is unclear right now. I'll try reaching you again later. Goodbye!",
    },
    "ta": {
        "identity": "வணக்கம்! நான் கேப்சர் ஃபைனான்ஸில் இருந்து மாயா பேசுகிறேன். நான் {name} உடன் பேசுகிறேனா?",
        "identity_explain": "நான் கேப்சர் ஃபைனான்ஸில் இருந்து மாயா பேசுகிறேன், உங்கள் கடன் கணக்கு சம்பந்தமாக அழைத்தேன். நான் {name} உடன் பேசுகிறேனா?",
        "identity_reprompt": "மன்னிக்கவும், நான் {name} உடன் பேசுகிறேனா என்று உறுதிப்படுத்த முடியுமா?",
        "dob": "நன்றி {name}. பாதுகாப்புக்காக, உங்கள் பிறந்த தேதியைச் சொல்ல முடியுமா?",
        "dob_why": "உங்கள் கடன் விவரங்களைப் பகிர்வதற்கு முன் பிறந்த தேதியை உறுதிப்படுத்த வேண்டும். உங்கள் பிறந்த தேதியைச் சொல்லுங்கள்.",
        "dob_retry": "மன்னிக்கவும், அந்தத் தேதி பொருந்தவில்லை. நாள், மாதம், வருடம் என மீண்டும் சொல்ல முடியுமா?",
        "dob_failed": "இப்போது உங்கள் பிறந்த தேதியை உறுதிப்படுத்த முடியவில்லை. பாதுகாப்புக்காக அழைப்பை முடிக்கிறேன். நன்றி, வணக்கம்.",
        "wrong_person": "தவறாக அழைத்ததற்கு மன்னிக்கவும். நல்ல நாளாக அமையட்டும், வணக்கம்.",
        "overdue": "உறுதிப்படுத்தியதற்கு நன்றி {name}. உங்கள் கடன் {loan_id}-க்கு ரூபாய் {amount} பாக்கி உள்ளது, கடைசி தேதி {due_date}. இதை இன்று அல்லது நாளை செலுத்த முடியுமா, இல்லை ஏற்கனவே செலுத்திவிட்டீர்களா?",
        "overdue_repeat": "உங்கள் கடன் {loan_id}-க்கு ரூபாய் {amount} பாக்கி உள்ளது. எப்போது செலுத்த முடியும் என்று சொல்லுங்கள்.",
        "overdue_reprompt": "சரி, இன்று, நாளை அல்லது வேறு எந்தத் தேதியில் செலுத்த முடியும் என்று சொல்லுங்கள்.",
        "ptp_confirmed": "சரி {name}, ரூபாய் {amount} தொகையை {promise_date} அன்று செலுத்துவதாக பதிவு செய்துவிட்டேன். பேமெண்ட் லிங்கை SMS-ல் அனுப்புகிறேன். நன்றி, வணக்கம்!",
        "ask_ref_id": "ரொம்ப நன்றி! எங்கள் கணக்கில் பதிவு செய்ய, உங்கள் பணம் செலுத்திய ரெஃபரன்ஸ் நம்பர் அல்லது UTR எண்ணைச் சொல்ல முடியுமா?",
        "ref_id_retry": "அந்த ரெஃபரன்ஸ் எண் தெளிவாகக் கேட்கவில்லை. தயவுசெய்து மீண்டும் சொல்லுங்கள், அல்லது கையில் இல்லை என்றால் இல்லை என்று சொல்லுங்கள்.",
        "already_paid": "நன்றி {name}. உங்கள் பேமெண்ட் ரெஃபரன்ஸ் {ref_id} பதிவு செய்யப்பட்டுவிட்டது. வணக்கம்!",
        "callback": "பரவாயில்லை {name}, பிறகு தொடர்பு கொள்ளும்படி பதிவு செய்துவிட்டேன். நன்றி, வணக்கம்!",
        "no_response": "ஹலோ, கேட்குதா? உங்கள் குரல் தெளிவாகக் கேட்கவில்லை.",
        "goodbye_timeout": "குரல் தெளிவாகக் கேட்காததால் பிறகு அழைக்கிறேன். வணக்கம்!",
    },
    "hi": {
        "identity": "नमस्ते! मैं कैप्चर फाइनेंस से माया बोल रही हूं। क्या मेरी बात {name} से हो रही है?",
        "identity_explain": "मैं कैप्चर फाइनेंस से माया बोल रही हूं, आपके लोन अकाउंट के बारे में बात करनी थी। क्या आप {name} बोल रहे हैं?",
        "identity_reprompt": "माफ़ कीजिए, क्या आप पुष्टि कर सकते हैं कि मैं {name} से बात कर रही हूं?",
        "dob": "धन्यवाद {name}। सुरक्षा सत्यापन के लिए, कृपया अपनी जन्म तिथि बताएं?",
        "dob_why": "लोन की जानकारी देने से पहले मुझे आपकी जन्म तिथि सत्यापित करनी होगी। कृपया अपनी जन्म तिथि बताएं।",
        "dob_retry": "माफ़ कीजिए, जन्म तिथि मेल नहीं खाई। कृपया दिन, महीना और साल फिर से बताएं।",
        "dob_failed": "अभी आपकी जन्म तिथि सत्यापित नहीं हो सकी। सुरक्षा के लिए मैं कॉल समाप्त कर रही हूं। नमस्ते।",
        "wrong_person": "गलत नंबर के लिए खेद है। आपका दिन शुभ हो, नमस्ते।",
        "overdue": "सत्यापन के लिए धन्यवाद {name}। आपके लोन {loan_id} की बकाया राशि {amount} रुपये है, जिसकी अंतिम तिथि {due_date} थी। क्या आप आज या कल भुगतान कर पाएंगे, या पहले ही भुगतान कर चुके हैं?",
        "overdue_repeat": "आपके लोन {loan_id} में {amount} रुपये बकाया हैं। आप कब तक भुगतान कर पाएंगे?",
        "overdue_reprompt": "ठीक है, क्या आप आज, कल या किसी और तारीख को भुगतान कर सकते हैं?",
        "ptp_confirmed": "ठीक है {name}, मैंने {promise_date} को {amount} रुपये भुगतान करने का आपका वादा दर्ज कर लिया है। मैं आपको SMS से पेमेंट लिंक भी भेज रही हूं। धन्यवाद, नमस्ते!",
        "ask_ref_id": "बहुत बढ़िया! हमारे रिकॉर्ड अपडेट करने के लिए, कृपया अपना पेमेंट रेफरेंस नंबर या UTR बताएं?",
        "ref_id_retry": "मुझे रेफरेंस नंबर साफ सुनाई नहीं दिया। कृपया दोबारा बताएं, या अगर अभी पास नहीं है तो स्किप कहें।",
        "already_paid": "धन्यवाद {name}। मैंने आपका पेमेंट रेफरेंस {ref_id} दर्ज कर लिया है। आपका दिन शुभ हो, नमस्ते!",
        "callback": "कोई बात नहीं {name}, मैं बाद में कॉल करने के लिए नोट कर लेती हूं। धन्यवाद, नमस्ते!",
        "no_response": "हैलो, क्या आप सुन पा रहे हैं? आपकी आवाज़ साफ नहीं आ रही है।",
        "goodbye_timeout": "आवाज़ साफ न आने के कारण हम बाद में फिर संपर्क करेंगे। नमस्ते!",
    },
}

_WORD_NUMBERS = {
    "zero": 0, "oh": 0, "o": 0,
    "one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3,
    "four": 4, "fourth": 4, "five": 5, "fifth": 5, "six": 6, "sixth": 6,
    "seven": 7, "seventh": 7, "eight": 8, "eighth": 8, "nine": 9, "ninth": 9,
    "ten": 10, "tenth": 10, "eleven": 11, "eleventh": 11, "twelve": 12, "twelfth": 12,
    "thirteen": 13, "thirteenth": 13, "fourteen": 14, "fourteenth": 14,
    "fifteen": 15, "fifteenth": 15, "sixteen": 16, "sixteenth": 16,
    "seventeen": 17, "seventeenth": 17, "eighteen": 18, "eighteenth": 18,
    "nineteen": 19, "nineteenth": 19, "twenty": 20, "twentieth": 20,
    "thirty": 30, "thirtieth": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

_TENS_WORDS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_UNIT_WORDS = {
    "one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3,
    "four": 4, "fourth": 4, "five": 5, "fifth": 5, "six": 6, "sixth": 6,
    "seven": 7, "seventh": 7, "eight": 8, "eighth": 8, "nine": 9, "ninth": 9,
}


def get_voice_profile(lang: str) -> dict:
    return VOICE_PROFILES.get(lang, VOICE_PROFILES["en"])


def get_stage_hints(stage: str) -> str:
    return STAGE_HINTS.get(stage, STAGE_HINTS["identity"])


def get_prompt(lang: str, key: str, **kwargs) -> str:
    table = PROMPTS.get(lang, PROMPTS["en"])
    template = table.get(key, PROMPTS["en"][key])
    return template.format(**kwargs) if kwargs else template


def _fuzzy_match(tokens: list[str], targets: set[str], threshold: float = 0.8) -> bool:
    for tok in tokens:
        if tok in targets:
            return True
        for tgt in targets:
            if len(tok) >= 3 and SequenceMatcher(None, tok, tgt).ratio() >= threshold:
                return True
    return False


def detect_language(text: str, current_lang: str = "en") -> str:
    raw = (text or "").strip()
    if not raw:
        return current_lang
    if any("\u0b80" <= ch <= "\u0bff" for ch in raw):
        return "ta"
    if any("\u0900" <= ch <= "\u097f" for ch in raw):
        return "hi"
    lowered = raw.lower()
    tokens = set(re.findall(r"[a-z]+", lowered))
    ta_cues = {"tamil", "tamizh", "aama", "illa", "illai", "vanakkam", "sollunga", "solunga", "naalaikku", "inniku", "evlo", "panam", "pesunga"}
    hi_cues = {"hindi", "haan", "haanji", "nahi", "namaste", "boliye", "kal", "aaj", "kitna", "paisa"}
    if tokens & ta_cues:
        return "ta"
    if tokens & hi_cues:
        return "hi"
    if "english" in tokens:
        return "en"
    return current_lang


def classify_identity(text: str, digits: str = "", customer_name: str = "") -> str:
    """Return 'yes', 'no', 'explain', or '' for natural human responses."""
    if digits == "1":
        return "yes"
    if digits == "2":
        return "no"

    lowered = (text or "").strip().lower()
    if not lowered:
        return ""

    # Questions asking who is calling -> explain naturally instead of repeating "didn't catch that"
    if any(p in lowered for p in ("who is this", "who are you", "what is this", "regarding what", "why are you calling", "yaar pesura", "kaun bol raha")):
        return "explain"

    tokens = re.findall(r"[a-z]+", lowered)
    yes_phrases = ("tell me", "speaking", "this is", "it's me", "its me", "i am", "go ahead", "yes", "yeah", "sollunga", "solunga", "boliye", "haan")
    if any(p in lowered for p in yes_phrases):
        return "yes"

    if customer_name:
        first_name = customer_name.strip().lower().split()[0]
        if first_name and _fuzzy_match(tokens, {first_name}, 0.8):
            return "yes"

    yes_words = {
        "yes", "yess", "yas", "yeah", "yeahs", "yeh", "yep", "yup", "ya",
        "es", "ys", "s", "correct", "right", "sure", "okay", "ok",
        "speaking", "aama", "haan", "haanji", "jee", "sollunga", "hmm",
    }
    no_words = {"no", "nope", "wrong", "illa", "illai", "nahi", "not"}
    if _fuzzy_match(tokens, yes_words) or any(w in text for w in ("ஆம்", "सही", "हां", "बताइए")):
        return "yes"
    if _fuzzy_match(tokens, no_words) or any(w in text for w in ("இல்லை", "नहीं")):
        return "no"
    return ""


def _normalize_spoken_numbers(text: str) -> str:
    """Convert spoken English number words (e.g. 'nine may two thousand five', 'twenty fifth') into digits."""
    lowered = (text or "").lower().replace("-", " ")
    # Compound tens + unit (e.g. "twenty fifth" -> "25", "ninety eight" -> "98")
    lowered = re.sub(
        r"\b(" + "|".join(_TENS_WORDS) + r")\s+(" + "|".join(_UNIT_WORDS) + r")\b",
        lambda m: str(_TENS_WORDS[m.group(1)] + _UNIT_WORDS[m.group(2)]),
        lowered,
    )
    # Years like "two thousand and five" or "two thousand 15"
    lowered = re.sub(
        r"\btwo thousand(?:\s+and)?\s+(\w+)\b",
        lambda m: str(2000 + int(m.group(1))) if m.group(1).isdigit() and int(m.group(1)) < 100
        else (str(2000 + _WORD_NUMBERS[m.group(1)]) if m.group(1) in _WORD_NUMBERS else m.group(0)),
        lowered,
    )
    # Years like "twenty oh five" -> "2005"
    lowered = re.sub(
        r"\btwenty\s+(?:oh|o|zero)\s+(\w+)\b",
        lambda m: str(2000 + _UNIT_WORDS[m.group(1)]) if m.group(1) in _UNIT_WORDS else m.group(0),
        lowered,
    )
    # Years like "nineteen 98" or "nineteen eighty"
    lowered = re.sub(
        r"\bnineteen\s+(\w+)\b",
        lambda m: str(1900 + int(m.group(1))) if m.group(1).isdigit() and int(m.group(1)) < 100
        else (str(1900 + _WORD_NUMBERS[m.group(1)]) if m.group(1) in _WORD_NUMBERS else m.group(0)),
        lowered,
    )
    tokens = re.split(r"(\s+|[,/])", lowered)
    out = []
    for tok in tokens:
        if tok in _WORD_NUMBERS:
            out.append(str(_WORD_NUMBERS[tok]))
        else:
            out.append(tok)
    return "".join(out)


def _parse_expected_dob(expected_dob: str) -> datetime | None:
    raw = (expected_dob or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def dob_matches(spoken_text: str, expected_dob: str) -> bool:
    """Match spoken DOB (words, digits, ordinals) against YYYY-MM-DD (or DD-MM-YYYY)."""
    dt = _parse_expected_dob(expected_dob)
    if not dt:
        return False

    year = str(dt.year)
    month_num = str(dt.month)
    month_padded = f"{dt.month:02d}"
    day_num = str(dt.day)
    day_padded = f"{dt.day:02d}"
    month_name = dt.strftime("%B").lower()
    month_abbr = dt.strftime("%b").lower()

    normalized = _normalize_spoken_numbers(spoken_text)
    digits_only = re.sub(r"\D", "", normalized)
    nums = re.findall(r"\d+", normalized)

    if digits_only in (
        f"{year}{month_padded}{day_padded}",
        f"{day_padded}{month_padded}{year}",
        f"{day_num}{month_num}{year}",
        f"{day_padded}{month_num}{year}",
        f"{day_num}{month_padded}{year}",
    ):
        return True

    has_year = year in nums or year in digits_only or year[2:] in nums
    has_day = day_num in nums or day_padded in nums
    has_month = (
        bool(re.search(rf"\b{re.escape(month_name)}\b", normalized))
        or bool(re.search(rf"\b{re.escape(month_abbr)}\b", normalized))
        or month_num in nums
        or month_padded in nums
    )
    return bool(has_year and has_day and has_month)


def classify_payment_intent(text: str) -> tuple[str, str]:
    """Return (intent, promise_date_str): 'already_paid', 'ptp', 'callback', 'repeat', or ''."""
    lowered = (text or "").lower()
    if any(w in lowered for w in ("already paid", "paid already", "payment done", "i paid", "gpay", "phonepe", "paytm", "anupiten", "kattiten", "kar diya")) or any(
        w in (text or "") for w in ("செலுத்திவிட்டேன்", "भुगतान कर दिया")
    ):
        return "already_paid", ""

    if any(w in lowered for w in ("how much", "amount", "which loan", "evlo", "kitna")):
        return "repeat", ""

    if any(w in lowered for w in ("call later", "busy", "call me", "next month", "no money", "don't have", "apram", "baad mein")):
        return "callback", ""

    # Strip negated date phrases like "not today" / "can't pay today" before date extraction
    negated_pay = any(p in lowered for p in ("cannot pay", "can't pay", "won't pay", "will not pay", "unable to pay", "not able to pay"))
    cleaned_for_dates = re.sub(r"\bnot\s+(today|tomorrow)\b", "", lowered)

    today = datetime.utcnow().date()
    if any(w in cleaned_for_dates for w in ("tomorrow", "naalaikku", "nalaiku", "kal")) or any(w in (text or "") for w in ("நாளை", "டுமாரோ", "कल")):
        return "ptp", (today + timedelta(days=1)).isoformat()
    if any(w in cleaned_for_dates for w in ("today", "inniku", "inaiku", "aaj")) or any(w in (text or "") for w in ("இன்று", "டுடே", "आज")):
        if not negated_pay:
            return "ptp", today.isoformat()

    day_match = re.search(r"(\d+)\s*days?", cleaned_for_dates)
    if day_match:
        return "ptp", (today + timedelta(days=min(30, int(day_match.group(1))))).isoformat()

    if negated_pay:
        return "callback", ""

    if any(w in lowered for w in ("yes", "yeah", "will pay", "pay", "okay", "ok", "sure", "friday", "monday", "tuesday", "wednesday", "thursday", "saturday", "next week", "kattuven", "de dunga")):
        return "ptp", (today + timedelta(days=2)).isoformat()

    return "", ""


def llm_turn(
    utterance: str,
    stage: str,
    lang: str,
    customer: dict,
    transcript: list[dict],
) -> dict | None:
    """Optional Gemini LLM brain when GEMINI_API_KEY is configured."""
    if not Config.GEMINI_API_KEY:
        return None

    system_prompt = (
        "You are Maya, a warm, empathetic, professional human voice agent at Kapture Finance calling a customer about an overdue loan EMI. "
        "Speak naturally and concisely (1-2 short sentences suitable for a phone call). "
        "Detect and match the customer's language (en, ta, or hi). "
        "If the customer says they already paid, transition to next_stage='ref_id' to ask for their UTR/reference number before ending the call. "
        "Respond ONLY with valid JSON: "
        '{"reply": "...", "language": "en|ta|hi", "next_stage": "identity|dob|overdue|ref_id|done", '
        '"action": "none|auth_verified|auth_failed|wrong_person|ptp|already_paid|callback", '
        '"promise_date": "YYYY-MM-DD or empty", "reference_id": "UTR or empty"}.'
    )
    user_payload = (
        f"Customer: {json.dumps(customer)}\n"
        f"Current stage: {stage}, Current language: {lang}\n"
        f"Recent transcript: {json.dumps(transcript[-6:])}\n"
        f"Customer just said: {utterance!r}"
    )

    body = json.dumps({
        "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_payload}"}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
    }).encode("utf-8")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{Config.GEMINI_MODEL}:generateContent?key={Config.GEMINI_API_KEY}"
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            text = raw["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)
            if isinstance(parsed, dict) and parsed.get("reply"):
                return parsed
    except Exception as exc:
        logger.warning(f"Gemini LLM fallback triggered: {exc}")
    return None
