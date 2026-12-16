import json
import re
import time
from datetime import datetime
from urllib.parse import quote

from twilio.base.exceptions import TwilioRestException
from twilio.rest import Client

from config import Config
from database.database import SessionLocal
from database.models import CallRecord, Disposition
from utils.logger import logger

TERMINAL_STATUSES = {"completed", "busy", "no-answer", "failed", "canceled"}
_LAST_SYNC_AT: dict[str, float] = {}
_TWILIO_CLIENT: Client | None = None


def _normalize_e164(phone: str) -> str:
    cleaned = re.sub(r"[^\d+]", "", (phone or "").strip())
    if not cleaned:
        return ""
    if not cleaned.startswith("+"):
        if len(cleaned) == 10:
            return f"+91{cleaned}"
        return f"+{cleaned}"
    return cleaned


def _get_client() -> Client:
    global _TWILIO_CLIENT
    if not Config.twilio_configured():
        raise ValueError(
            "Twilio is not configured. Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_PHONE_NUMBER in .env."
        )
    if _TWILIO_CLIENT is None:
        _TWILIO_CLIENT = Client(Config.TWILIO_ACCOUNT_SID, Config.TWILIO_AUTH_TOKEN)
    return _TWILIO_CLIENT


def _record_no_answer_disposition(db, call_sid: str, customer_id: str) -> None:
    exists = db.query(Disposition).filter_by(call_sid=call_sid).first()
    if not exists:
        db.add(Disposition(
            call_sid=call_sid,
            customer_id=customer_id,
            code="NO_ANSWER",
            reason="Person not answer",
        ))


def trigger_outbound_call(customer_id: str, phone_number: str, from_number: str | None = None) -> dict:
    """Place an outbound Twilio Voice call immediately and create a CallRecord."""
    if not Config.twilio_configured():
        return {
            "success": False,
            "error": "Twilio credentials are not configured in .env (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER).",
        }

    public_url = Config.get_public_url()
    if any(host in public_url for host in ("127.0.0.1", "localhost", "0.0.0.0")):
        return {
            "success": False,
            "error": "Ngrok public URL is not active. Start ngrok or set PUBLIC_URL so Twilio can reach webhooks.",
        }

    to_number = _normalize_e164(phone_number)
    caller_id = _normalize_e164(Config.get_from_number(customer_id, from_number))
    if not to_number:
        return {"success": False, "error": "Invalid customer phone number."}

    try:
        client = _get_client()
        voice_url = f"{public_url}/webhook/twilio/voice?customer_id={quote(customer_id)}"
        status_url = f"{public_url}/webhook/twilio/status"
        status_events = ["initiated", "ringing", "answered", "completed"]

        try:
            call = client.calls.create(
                to=to_number,
                from_=caller_id,
                url=voice_url,
                timeout=Config.RING_TIMEOUT_SECONDS,
                status_callback=status_url,
                status_callback_event=status_events,
                status_callback_method="POST",
            )
        except TwilioRestException as trial_exc:
            if trial_exc.status == 400 and "disallowed parameters" in str(trial_exc).lower():
                try:
                    call = client.calls.create(
                        to=to_number,
                        from_=caller_id,
                        url=voice_url,
                        status_callback=status_url,
                        status_callback_event=status_events,
                        status_callback_method="POST",
                    )
                except TwilioRestException as inner_exc:
                    if inner_exc.status == 400 and "disallowed parameters" in str(inner_exc).lower():
                        call = client.calls.create(
                            to=to_number,
                            from_=caller_id,
                            url=voice_url,
                        )
                    else:
                        raise
            else:
                raise

        db = SessionLocal()
        try:
            record = CallRecord(
                call_sid=call.sid,
                customer_id=customer_id,
                phone_number=to_number,
                status=call.status or "queued",
                language=Config.DEFAULT_LANGUAGE,
                transcript="[]",
            )
            db.add(record)
            db.commit()
        finally:
            db.close()

        logger.info(f"Outbound call initiated: {call.sid} -> {to_number} (customer={customer_id})")
        return {
            "success": True,
            "call_sid": call.sid,
            "status": call.status or "queued",
            "public_url": public_url,
        }
    except Exception as exc:
        logger.error(f"Failed to initiate outbound call: {exc}")
        return {"success": False, "error": str(exc)}


def hangup_call(call_sid: str) -> dict:
    """Terminate an active Twilio call and mark its DB record terminal."""
    db = SessionLocal()
    try:
        record = db.query(CallRecord).filter_by(call_sid=call_sid).first()
        final_status = "completed"

        if Config.twilio_configured() and call_sid.startswith("CA"):
            try:
                client = _get_client()
                live_call = client.calls(call_sid).fetch()
                if live_call.status in TERMINAL_STATUSES:
                    final_status = live_call.status
                elif live_call.status in ("queued", "ringing"):
                    client.calls(call_sid).update(status="canceled")
                    final_status = "canceled"
                else:
                    client.calls(call_sid).update(status="completed")
                    final_status = "completed"
            except Exception as exc:
                logger.warning(f"Twilio hangup note for {call_sid}: {exc}")
                if record and record.status in ("queued", "ringing"):
                    final_status = "canceled"

        if record:
            record.status = final_status
            db.commit()

        return {"success": True, "call_sid": call_sid, "call_status": final_status}
    except Exception as exc:
        logger.error(f"Hangup error for {call_sid}: {exc}")
        return {"success": False, "error": str(exc)}
    finally:
        db.close()


def mark_status(
    call_sid: str,
    status: str,
    duration: int | None = None,
    disposition: str | None = None,
    language: str | None = None,
) -> None:
    if not call_sid:
        return
    db = SessionLocal()
    try:
        record = db.query(CallRecord).filter_by(call_sid=call_sid).first()
        if not record:
            return
        if record.status in TERMINAL_STATUSES:
            if status not in TERMINAL_STATUSES:
                return
            # Preserve no-answer/busy if a late "canceled" callback arrives
            if record.status in ("no-answer", "busy") and status == "canceled":
                return
        record.status = status
        if duration is not None:
            record.duration = int(duration)
        if disposition:
            record.disposition = disposition
        if language:
            record.language = language
        if status in ("no-answer", "busy"):
            record.disposition = record.disposition or "NO_ANSWER"
            _record_no_answer_disposition(db, call_sid, record.customer_id)
        db.commit()
    finally:
        db.close()


def sync_call_status(call_sid: str) -> None:
    """Throttled status sync with Twilio API and 30s ring timeout enforcement."""
    if not call_sid or not call_sid.startswith("CA") or not Config.twilio_configured():
        return
    now = time.time()
    # Poll faster while queued/ringing so call cuts/rejects are detected immediately
    if now - _LAST_SYNC_AT.get(call_sid, 0.0) < 0.8:
        return
    _LAST_SYNC_AT[call_sid] = now

    db = SessionLocal()
    try:
        record = db.query(CallRecord).filter_by(call_sid=call_sid).first()
        if not record or record.status in TERMINAL_STATUSES:
            return

        client = _get_client()
        live = client.calls(call_sid).fetch()
        if live.status and live.status != record.status:
            record.status = live.status
        if live.duration is not None:
            record.duration = int(live.duration or 0)

        # Safety-net timeout if Twilio webhook hasn't already marked no-answer after RING_TIMEOUT_SECONDS
        elapsed = (datetime.utcnow() - record.created_at).total_seconds() if record.created_at else 0
        if record.status in ("queued", "ringing") and elapsed >= Config.RING_TIMEOUT_SECONDS + 8:
            try:
                client.calls(call_sid).update(status="canceled")
            except Exception:
                pass
            record.status = "no-answer"
            record.disposition = "NO_ANSWER"
            _record_no_answer_disposition(db, call_sid, record.customer_id)
        elif record.status in ("no-answer", "busy"):
            record.disposition = record.disposition or "NO_ANSWER"
            _record_no_answer_disposition(db, call_sid, record.customer_id)

        db.commit()
    except Exception as exc:
        logger.debug(f"Twilio status sync skipped for {call_sid}: {exc}")
    finally:
        db.close()


def append_transcript(call_sid: str, speaker: str, text: str) -> None:
    if not call_sid or not text:
        return
    db = SessionLocal()
    try:
        record = db.query(CallRecord).filter_by(call_sid=call_sid).first()
        if not record:
            return
        try:
            entries = json.loads(record.transcript or "[]")
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []
        entries.append({
            "speaker": speaker,
            "text": text.strip(),
            "timestamp": datetime.utcnow().strftime("%H:%M:%S"),
        })
        record.transcript = json.dumps(entries, ensure_ascii=False)
        db.commit()
    finally:
        db.close()


def get_transcript(call_sid: str) -> list[dict]:
    if not call_sid:
        return []
    db = SessionLocal()
    try:
        record = db.query(CallRecord).filter_by(call_sid=call_sid).first()
        if not record or not record.transcript:
            return []
        data = json.loads(record.transcript)
        return data if isinstance(data, list) else []
    except Exception:
        return []
    finally:
        db.close()
