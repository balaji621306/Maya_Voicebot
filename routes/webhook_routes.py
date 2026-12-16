import re
import threading
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import quote

from flask import Blueprint, request, Response
from twilio.twiml.voice_response import VoiceResponse, Gather, Say

from config import Config
from database.database import SessionLocal
from database.models import Authentication, Customer, Disposition, MessageLog, PromiseToPay
from services.call_service import TERMINAL_STATUSES, append_transcript, get_transcript, mark_status
from services.sms_service import send_payment_link_sms
from services.voice_flow import (
    classify_identity,
    classify_payment_intent,
    detect_language,
    dob_matches,
    get_prompt,
    get_stage_hints,
    get_voice_profile,
    llm_turn,
)
from services.whatsapp_service import send_payment_link_whatsapp
from utils.logger import logger

webhook_bp = Blueprint("webhook_bp", __name__)


def _is_payment_link_request(text: str) -> bool:
    lowered = (text or "").lower()
    keywords = ("link", "payment", "pay", "anupu", "anupunga", "bhejo", "send")
    if any(kw in lowered for kw in keywords):
        return True
    tokens = re.findall(r"[a-z]+", lowered)
    for token in tokens:
        for target in ("link", "payment", "anupunga"):
            if SequenceMatcher(None, token, target).ratio() >= 0.8:
                return True
    return False


def _gather_url(customer_id: str, stage: str, lang: str, retry: int = 0) -> str:
    base = Config.get_public_url()
    return (
        f"{base}/webhook/twilio/gather"
        f"?customer_id={quote(customer_id)}&stage={stage}&lang={lang}&retry={retry}"
    )


def _add_say(parent, text: str, profile: dict) -> None:
    """Render clear, slightly paced speech for mobile phone networks."""
    say = Say(voice=profile["say_voice"], language=profile["say_lang"])
    if profile["say_voice"].startswith("Polly."):
        say.prosody(text, rate="95%")
    else:
        say.append(text)
    parent.append(say)


def _append_gather(
    response: VoiceResponse,
    prompt_text: str,
    action_url: str,
    lang: str,
    stage: str = "identity",
    initial_pause: bool = False,
) -> None:
    profile = get_voice_profile(lang)
    if initial_pause:
        response.pause(length=1)
    speech_timeout_val = "1" if stage == "identity" else ("3" if stage in ("dob", "ref_id") else "2")
    timeout_val = 6 if stage == "identity" else 8
    gather_kwargs = dict(
        input="speech dtmf",
        action=action_url,
        method="POST",
        timeout=timeout_val,
        speech_timeout=speech_timeout_val,
        profanity_filter=False,
        action_on_empty_result=True,
        language=profile["gather_lang"],
        hints=get_stage_hints(stage),
    )
    if lang in ("en", "hi"):
        if stage == "identity":
            gather_kwargs["speech_model"] = "experimental_utterances"
        elif stage in ("dob", "ref_id") and lang == "en":
            gather_kwargs["speech_model"] = "numbers_and_commands"
        elif lang == "en":
            gather_kwargs["speech_model"] = "phone_call"

    gather = Gather(**gather_kwargs)
    _add_say(gather, prompt_text, profile)
    response.append(gather)
    response.redirect(action_url, method="POST")


def _say_and_hangup(
    response: VoiceResponse,
    call_sid: str,
    msg: str,
    lang: str,
    disposition: str | None = None,
) -> None:
    profile = get_voice_profile(lang)
    append_transcript(call_sid, "Maya", msg)
    _add_say(response, msg, profile)
    response.hangup()
    # Keep status in-progress until Twilio finishes speaking the goodbye and
    # sync_call_status observes the real terminal state on the phone.
    mark_status(call_sid, "in-progress", disposition=disposition, language=lang)


def _send_ptp_payment_link(customer, customer_id: str) -> None:
    phone = customer.phone_number if customer else None

    def _worker():
        if Config.SMS_ENABLED and (Config.FAST2SMS_API_KEY or Config.twilio_configured()):
            send_payment_link_sms(customer_id=customer_id, phone_number=phone)
        elif Config.WHATSAPP_ENABLED and Config.WHATSAPP_ACCESS_TOKEN:
            send_payment_link_whatsapp(customer_id=customer_id, phone_number=phone)

    threading.Thread(target=_worker, daemon=True).start()


def _apply_llm_action(db, call_sid: str, customer, customer_id: str, result: dict, resp: VoiceResponse) -> bool:
    """Apply structured LLM decision and return True if call should end."""
    action = (result.get("action") or "none").lower()
    reply = result.get("reply") or ""
    lang = result.get("language") or "en"
    next_stage = result.get("next_stage") or "identity"

    if action == "auth_verified":
        db.add(Authentication(
            customer_id=customer_id,
            call_sid=call_sid,
            verified_dob=customer.date_of_birth if customer else "",
            status="verified",
        ))
        db.commit()
    elif action == "auth_failed":
        db.add(Authentication(customer_id=customer_id, call_sid=call_sid, status="failed"))
        db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="AUTH_FAILED", reason="DOB mismatch"))
        db.commit()
        _say_and_hangup(resp, call_sid, reply, lang, disposition="AUTH_FAILED")
        return True
    elif action == "wrong_person":
        db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="WRONG_PERSON", reason="Wrong person"))
        db.commit()
        _say_and_hangup(resp, call_sid, reply, lang, disposition="WRONG_PERSON")
        return True
    elif action == "already_paid":
        if next_stage == "ref_id":
            append_transcript(call_sid, "Maya", reply)
            _append_gather(resp, reply, _gather_url(customer_id, "ref_id", lang, retry=0), lang, stage="ref_id")
            return True
        ref_id = (result.get("reference_id") or "").strip() or "Not provided"
        amount_val = float(customer.overdue_amount) if customer else 0.0
        db.add(PromiseToPay(
            customer_id=customer_id,
            call_sid=call_sid,
            promise_date="already_paid",
            amount=amount_val,
            payment_method="online",
            status="paid",
            reference_id=ref_id[:100],
        ))
        db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="ALREADY_PAID", reason=f"Ref ID: {ref_id[:100]}"))
        db.commit()
        _say_and_hangup(resp, call_sid, reply, lang, disposition="ALREADY_PAID")
        return True
    elif action == "ptp":
        amount_val = float(customer.overdue_amount) if customer else 0.0
        promise_date = (result.get("promise_date") or "").strip() or (datetime.utcnow().date() + timedelta(days=2)).isoformat()
        db.add(PromiseToPay(
            customer_id=customer_id,
            call_sid=call_sid,
            promise_date=promise_date,
            amount=amount_val,
            status="recorded",
        ))
        db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="PTP", reason=f"Promised on {promise_date}"))
        db.commit()
        _send_ptp_payment_link(customer, customer_id)
        _say_and_hangup(resp, call_sid, reply, lang, disposition="PTP")
        return True
    elif action == "callback":
        db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="CALLBACK", reason="Requested callback"))
        db.commit()
        _say_and_hangup(resp, call_sid, reply, lang, disposition="CALLBACK")
        return True

    if next_stage == "done":
        _say_and_hangup(resp, call_sid, reply, lang)
        return True

    append_transcript(call_sid, "Maya", reply)
    _append_gather(resp, reply, _gather_url(customer_id, next_stage, lang, retry=0), lang, stage=next_stage)
    return True


@webhook_bp.route("/webhook/twilio/voice", methods=["POST"])
def twilio_voice():
    """Entry point when an outbound or inbound Twilio call connects."""
    call_sid = request.values.get("CallSid", "")
    customer_id = request.values.get("customer_id", "")
    lang = Config.DEFAULT_LANGUAGE

    db = SessionLocal()
    try:
        customer = db.query(Customer).filter_by(customer_id=customer_id).first() if customer_id else None
        name = customer.name.strip() if customer and customer.name else "Customer"
    finally:
        db.close()

    mark_status(call_sid, "in-progress", language=lang)
    prompt = get_prompt(lang, "identity", name=name)
    append_transcript(call_sid, "Maya", prompt)

    resp = VoiceResponse()
    _append_gather(resp, prompt, _gather_url(customer_id, "identity", lang, retry=0), lang, stage="identity", initial_pause=True)
    return Response(str(resp), mimetype="text/xml")


@webhook_bp.route("/webhook/twilio/gather", methods=["POST"])
def twilio_gather():
    """Handle speech/DTMF responses with smart NLU and optional Gemini LLM brain."""
    call_sid = request.values.get("CallSid", "")
    customer_id = request.values.get("customer_id", "")
    stage = request.values.get("stage", "identity")
    lang = request.values.get("lang", Config.DEFAULT_LANGUAGE)
    try:
        retry = int(request.values.get("retry", "0"))
    except ValueError:
        retry = 0

    speech = (request.values.get("SpeechResult") or "").strip()
    digits = (request.values.get("Digits") or "").strip()
    utterance = speech or digits

    if utterance:
        append_transcript(call_sid, "Customer", utterance)
        lang = detect_language(utterance, lang)
        mark_status(call_sid, "in-progress", language=lang)

    db = SessionLocal()
    resp = VoiceResponse()
    try:
        customer = db.query(Customer).filter_by(customer_id=customer_id).first() if customer_id else None
        cust_name = customer.name.strip() if customer and customer.name else "Customer"

        # Handle silence / empty input
        if not utterance:
            if retry + 1 >= Config.NO_RESPONSE_RETRIES:
                db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="NO_RESPONSE", reason="No speech detected"))
                db.commit()
                _say_and_hangup(resp, call_sid, get_prompt(lang, "goodbye_timeout"), lang, disposition="NO_RESPONSE")
                return Response(str(resp), mimetype="text/xml")

            reprompt = get_prompt(lang, "no_response")
            append_transcript(call_sid, "Maya", reprompt)
            _append_gather(resp, reprompt, _gather_url(customer_id, stage, lang, retry=retry + 1), lang, stage=stage)
            return Response(str(resp), mimetype="text/xml")

        # Try Gemini LLM Brain if GEMINI_API_KEY is configured
        if Config.GEMINI_API_KEY and customer:
            llm_res = llm_turn(
                utterance=utterance,
                stage=stage,
                lang=lang,
                customer={
                    "name": cust_name,
                    "loan_id": customer.loan_id,
                    "overdue_amount": customer.overdue_amount,
                    "due_date": customer.due_date,
                    "date_of_birth": customer.date_of_birth,
                },
                transcript=get_transcript(call_sid),
            )
            if llm_res and _apply_llm_action(db, call_sid, customer, customer_id, llm_res, resp):
                return Response(str(resp), mimetype="text/xml")

        # Stage 1: Identity confirmation
        if stage == "identity":
            ans = classify_identity(speech, digits, customer_name=cust_name)
            if ans == "yes":
                prompt = get_prompt(lang, "dob", name=cust_name)
                append_transcript(call_sid, "Maya", prompt)
                _append_gather(resp, prompt, _gather_url(customer_id, "dob", lang, retry=0), lang, stage="dob")
                return Response(str(resp), mimetype="text/xml")
            if ans == "explain":
                prompt = get_prompt(lang, "identity_explain", name=cust_name)
                append_transcript(call_sid, "Maya", prompt)
                _append_gather(resp, prompt, _gather_url(customer_id, "identity", lang, retry=retry), lang, stage="identity")
                return Response(str(resp), mimetype="text/xml")
            if ans == "no":
                db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="WRONG_PERSON", reason="Caller said not customer"))
                db.commit()
                _say_and_hangup(resp, call_sid, get_prompt(lang, "wrong_person"), lang, disposition="WRONG_PERSON")
                return Response(str(resp), mimetype="text/xml")

            if retry + 1 >= Config.NO_RESPONSE_RETRIES:
                db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="NO_RESPONSE", reason="Unclear identity"))
                db.commit()
                _say_and_hangup(resp, call_sid, get_prompt(lang, "goodbye_timeout"), lang, disposition="NO_RESPONSE")
                return Response(str(resp), mimetype="text/xml")

            reprompt = get_prompt(lang, "identity_reprompt", name=cust_name)
            append_transcript(call_sid, "Maya", reprompt)
            _append_gather(resp, reprompt, _gather_url(customer_id, "identity", lang, retry=retry + 1), lang, stage="identity")
            return Response(str(resp), mimetype="text/xml")

        # Stage 2: DOB Verification
        if stage == "dob":
            if "why" in utterance.lower() or "reason" in utterance.lower():
                prompt = get_prompt(lang, "dob_why")
                append_transcript(call_sid, "Maya", prompt)
                _append_gather(resp, prompt, _gather_url(customer_id, "dob", lang, retry=retry), lang, stage="dob")
                return Response(str(resp), mimetype="text/xml")

            expected_dob = customer.date_of_birth if customer else ""
            if dob_matches(utterance, expected_dob):
                db.add(Authentication(customer_id=customer_id, call_sid=call_sid, verified_dob=expected_dob, status="verified"))
                db.commit()
                amount = f"{float(customer.overdue_amount):,.0f}" if customer else "0"
                prompt = get_prompt(
                    lang,
                    "overdue",
                    name=cust_name,
                    loan_id=customer.loan_id if customer else "",
                    amount=amount,
                    due_date=customer.due_date if customer else "",
                )
                append_transcript(call_sid, "Maya", prompt)
                _append_gather(resp, prompt, _gather_url(customer_id, "overdue", lang, retry=0), lang, stage="overdue")
                return Response(str(resp), mimetype="text/xml")

            if retry + 1 >= 2:
                db.add(Authentication(customer_id=customer_id, call_sid=call_sid, verified_dob=utterance[:20], status="failed"))
                db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="AUTH_FAILED", reason="DOB mismatch"))
                db.commit()
                _say_and_hangup(resp, call_sid, get_prompt(lang, "dob_failed"), lang, disposition="AUTH_FAILED")
                return Response(str(resp), mimetype="text/xml")

            reprompt = get_prompt(lang, "dob_retry")
            append_transcript(call_sid, "Maya", reprompt)
            _append_gather(resp, reprompt, _gather_url(customer_id, "dob", lang, retry=retry + 1), lang, stage="dob")
            return Response(str(resp), mimetype="text/xml")

        # Stage 3: Overdue disclosure & PTP / Already Paid
        if stage == "overdue":
            intent, promise_date = classify_payment_intent(utterance)
            if intent == "already_paid":
                prompt = get_prompt(lang, "ask_ref_id")
                append_transcript(call_sid, "Maya", prompt)
                _append_gather(resp, prompt, _gather_url(customer_id, "ref_id", lang, retry=0), lang, stage="ref_id")
                return Response(str(resp), mimetype="text/xml")

            if intent == "callback":
                db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="CALLBACK", reason=utterance[:180]))
                db.commit()
                _say_and_hangup(resp, call_sid, get_prompt(lang, "callback", name=cust_name), lang, disposition="CALLBACK")
                return Response(str(resp), mimetype="text/xml")

            if intent == "repeat":
                amount = f"{float(customer.overdue_amount):,.0f}" if customer else "0"
                prompt = get_prompt(
                    lang,
                    "overdue_repeat",
                    loan_id=customer.loan_id if customer else "",
                    amount=amount,
                )
                append_transcript(call_sid, "Maya", prompt)
                _append_gather(resp, prompt, _gather_url(customer_id, "overdue", lang, retry=retry), lang, stage="overdue")
                return Response(str(resp), mimetype="text/xml")

            if intent == "ptp":
                amount_val = float(customer.overdue_amount) if customer else 0.0
                db.add(PromiseToPay(
                    customer_id=customer_id,
                    call_sid=call_sid,
                    promise_date=promise_date,
                    amount=amount_val,
                    status="recorded",
                ))
                db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="PTP", reason=f"Promised on {promise_date}"))
                db.commit()
                _send_ptp_payment_link(customer, customer_id)
                msg = get_prompt(lang, "ptp_confirmed", name=cust_name, amount=f"{amount_val:,.0f}", promise_date=promise_date)
                _say_and_hangup(resp, call_sid, msg, lang, disposition="PTP")
                return Response(str(resp), mimetype="text/xml")

            if retry + 1 >= Config.NO_RESPONSE_RETRIES:
                db.add(Disposition(call_sid=call_sid, customer_id=customer_id, code="CALLBACK", reason="No clear payment commitment"))
                db.commit()
                _say_and_hangup(resp, call_sid, get_prompt(lang, "goodbye_timeout"), lang, disposition="CALLBACK")
                return Response(str(resp), mimetype="text/xml")

            reprompt = get_prompt(lang, "overdue_reprompt")
            append_transcript(call_sid, "Maya", reprompt)
            _append_gather(resp, reprompt, _gather_url(customer_id, "overdue", lang, retry=retry + 1), lang, stage="overdue")
            return Response(str(resp), mimetype="text/xml")

        # Stage 4: Collect Payment Reference ID / UTR for Already Paid
        if stage == "ref_id":
            lowered_ref = utterance.lower()
            is_skip = (
                bool(re.search(r"\b(skip|no|illa|nahi)\b", lowered_ref))
                or any(p in lowered_ref for p in ("don't have", "dont have", "not available"))
            )
            extracted_alnum = re.sub(r"[^A-Za-z0-9]", "", utterance)[:40]
            if not is_skip and (len(extracted_alnum) < 4 or not any(ch.isdigit() for ch in extracted_alnum)):
                if retry < 1:
                    reprompt = get_prompt(lang, "ref_id_retry")
                    append_transcript(call_sid, "Maya", reprompt)
                    _append_gather(resp, reprompt, _gather_url(customer_id, "ref_id", lang, retry=retry + 1), lang, stage="ref_id")
                    return Response(str(resp), mimetype="text/xml")
                ref_id = "Not provided"
            else:
                ref_id = "Not provided" if is_skip else (extracted_alnum or utterance[:40])
            amount_val = float(customer.overdue_amount) if customer else 0.0
            db.add(PromiseToPay(
                customer_id=customer_id,
                call_sid=call_sid,
                promise_date="already_paid",
                amount=amount_val,
                payment_method="online",
                status="paid",
                reference_id=ref_id,
            ))
            db.add(Disposition(
                call_sid=call_sid,
                customer_id=customer_id,
                code="ALREADY_PAID",
                reason=f"Ref ID: {ref_id}",
            ))
            db.commit()
            msg = get_prompt(lang, "already_paid", name=cust_name, ref_id=ref_id)
            _say_and_hangup(resp, call_sid, msg, lang, disposition="ALREADY_PAID")
            return Response(str(resp), mimetype="text/xml")

        _say_and_hangup(resp, call_sid, get_prompt(lang, "goodbye_timeout"), lang)
        return Response(str(resp), mimetype="text/xml")
    finally:
        db.close()


@webhook_bp.route("/webhook/twilio/status", methods=["POST"])
def twilio_status():
    """Twilio call status callback."""
    call_sid = request.values.get("CallSid", "")
    call_status = (request.values.get("CallStatus") or "").lower()
    duration = request.values.get("CallDuration")
    if call_sid and call_status:
        dur_int = int(duration) if duration and str(duration).isdigit() else None
        mark_status(call_sid, call_status, duration=dur_int)
        if call_status in TERMINAL_STATUSES:
            logger.info(f"Call {call_sid} ended with status={call_status} duration={dur_int}")
    return Response("OK", status=200)


@webhook_bp.route("/webhook/whatsapp", methods=["GET", "POST"])
def whatsapp_webhook():
    """Meta verification, delivery receipts and inbound payment-link requests."""
    if request.method == "GET":
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        if mode == "subscribe" and token and token == Config.WHATSAPP_VERIFY_TOKEN:
            return Response(challenge, status=200, mimetype="text/plain")
        logger.warning(f"WhatsApp webhook verification rejected: mode={mode!r}")
        return Response("Forbidden", status=403)

    payload = request.get_json(silent=True) or {}
    link_requests = []
    db = SessionLocal()
    try:
        for entry in payload.get("entry", []) or []:
            for change in entry.get("changes", []) or []:
                value = change.get("value", {}) or {}

                for status in value.get("statuses", []) or []:
                    message_id = status.get("id")
                    if not message_id:
                        continue
                    record = db.query(MessageLog).filter_by(message_sid=message_id).first()
                    if not record:
                        continue
                    new_status = (status.get("status") or "").lower()
                    if new_status == "failed":
                        errors = status.get("errors") or []
                        first_error = errors[0] if errors else {}
                        record.status = "failed"
                        record.error_code = str(first_error.get("code") or "delivery_failed")
                        record.error_message = str(
                            first_error.get("message") or first_error.get("title") or "Delivery failed"
                        )[:500]
                    elif new_status in ("delivered", "read"):
                        record.status = new_status
                        record.error_code = None
                        record.error_message = None
                    elif new_status:
                        record.status = new_status
                    db.commit()
                    logger.info(
                        f"WhatsApp status for {record.customer_id}: {message_id} -> {record.status}"
                    )

                for message in value.get("messages", []) or []:
                    raw_from = str(message.get("from") or "")
                    digits = re.sub(r"\D", "", raw_from)
                    if not digits:
                        continue
                    sender = f"+{digits}"
                    text_body = ""
                    text_obj = message.get("text") or {}
                    if isinstance(text_obj, dict):
                        text_body = str(text_obj.get("body") or "")

                    customer = None
                    for candidate in db.query(Customer).all():
                        if re.sub(r"\D", "", candidate.phone_number or "") == digits:
                            customer = candidate
                            break

                    db.add(MessageLog(
                        customer_id=customer.customer_id if customer else "UNKNOWN",
                        phone_number=sender,
                        body=f"[inbound] {text_body}"[:1000],
                        status="received",
                        channel="whatsapp_in",
                    ))
                    db.commit()

                    if customer and _is_payment_link_request(text_body):
                        link_requests.append((customer.customer_id, sender))
    except Exception as exc:
        logger.error(f"WhatsApp webhook processing note: {exc}")
    finally:
        db.close()

    for customer_id, sender in link_requests:
        send_payment_link_whatsapp(customer_id=customer_id, phone_number=sender)

    return Response("OK", status=200)
