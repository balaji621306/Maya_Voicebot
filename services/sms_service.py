"""Fast2SMS helper for delivering the payment link by SMS."""

import re

import requests

from config import Config
from database.database import SessionLocal
from database.models import Customer, MessageLog
from services.whatsapp_service import _resolve_payment_link
from utils.logger import logger


FAST2SMS_URL = "https://www.fast2sms.com/dev/bulkV2"


def _normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("91") and len(digits) == 12:
        return digits[2:]
    if len(digits) > 10:
        return digits[-10:]
    return digits


def build_sms_body(customer, payment_link: str) -> str:
    name = customer.name.strip() if customer and customer.name else "Customer"
    amount = f"{float(customer.overdue_amount):,.0f}" if customer and customer.overdue_amount else "0"
    due = customer.due_date if customer and customer.due_date else "recently"
    return (
        f"Hello {name}, your Kapture Finance EMI of Rs.{amount} due {due} is overdue. "
        f"Pay securely here: {payment_link} - Maya, Kapture Finance"
    )


def send_payment_link_sms(
    customer_id: str,
    phone_number: str | None = None,
    payment_link: str | None = None,
) -> dict:
    """Send the payment link SMS via Fast2SMS and log the result."""
    if not Config.SMS_ENABLED:
        return {
            "success": False,
            "error": "SMS sending is disabled (SMS_ENABLED=false).",
            "error_code": "sms_disabled",
            "hint": "Set SMS_ENABLED=true in .env and restart.",
            "link_included": False,
            "channel": "sms",
        }
    if not Config.FAST2SMS_API_KEY and not Config.twilio_configured():
        return {
            "success": False,
            "error": "Neither Fast2SMS API key nor Twilio SMS is configured.",
            "error_code": "sms_not_configured",
            "hint": "Set FAST2SMS_API_KEY or Twilio credentials in .env and restart.",
            "link_included": False,
            "channel": "sms",
        }

    link, link_error = _resolve_payment_link(payment_link, customer_id)
    if link_error:
        return {
            "success": False,
            "error": link_error,
            "error_code": "payment_link_missing",
            "hint": "Set PAYMENT_LINK in .env.",
            "link_included": False,
            "channel": "sms",
        }

    db = SessionLocal()
    try:
        customer = db.query(Customer).filter_by(customer_id=customer_id).first()
        phone = (phone_number or (customer.phone_number if customer else "") or "").strip()
        if not phone:
            return {
                "success": False,
                "error": "No recipient phone number found for this customer.",
                "error_code": "phone_missing",
                "link_included": False,
                "channel": "sms",
            }

        normalized = _normalize_phone(phone)
        if len(normalized) != 10:
            return {
                "success": False,
                "error": f"Invalid phone number for Fast2SMS: {phone}",
                "error_code": "invalid_phone",
                "hint": "Use a 10-digit Indian mobile number or +91 format.",
                "link_included": False,
                "channel": "sms",
            }

        body = build_sms_body(customer, link)

        # Fallback to Twilio SMS when Fast2SMS API key is not set.
        if not Config.FAST2SMS_API_KEY:
            from twilio.rest import Client
            e164 = phone if phone.startswith("+") else f"+91{normalized}"
            from_num = Config.get_from_number(customer_id)
            try:
                client = Client(Config.TWILIO_ACCOUNT_SID, Config.TWILIO_AUTH_TOKEN)
                msg = client.messages.create(to=e164, from_=from_num, body=body)
                db.add(MessageLog(
                    customer_id=customer_id,
                    phone_number=e164,
                    body=body,
                    message_sid=msg.sid,
                    status=msg.status or "queued",
                    channel="sms",
                ))
                db.commit()
                logger.info(f"Twilio SMS sent to {e164}: {msg.sid}")
                return {
                    "success": True,
                    "message_sid": msg.sid,
                    "status": msg.status or "queued",
                    "phone_number": e164,
                    "body": body,
                    "link_included": True,
                    "channel": "sms",
                }
            except Exception as exc:
                db.add(MessageLog(
                    customer_id=customer_id,
                    phone_number=e164,
                    body=body,
                    status="failed",
                    channel="sms",
                    error_code="twilio_sms_error",
                    error_message=str(exc)[:500],
                ))
                db.commit()
                logger.error(f"Twilio SMS error for {e164}: {exc}")
                return {
                    "success": False,
                    "error": str(exc),
                    "error_code": "twilio_sms_error",
                    "phone_number": e164,
                    "link_included": False,
                    "channel": "sms",
                }

        payload = {
            "route": Config.FAST2SMS_ROUTE or "q",
            "message": body,
            "numbers": normalized,
            "flash": 0,
        }
        headers = {
            "authorization": Config.FAST2SMS_API_KEY,
            "Content-Type": "application/json",
        }

        logger.info(f"Sending payment-link SMS to {phone} for {customer_id} via Fast2SMS")
        try:
            response = requests.post(FAST2SMS_URL, json=payload, headers=headers, timeout=20)
            data = response.json() if response.content else {}
        except Exception as exc:
            db.add(MessageLog(
                customer_id=customer_id,
                phone_number=phone,
                body=body,
                status="failed",
                channel="sms",
                error_code="request_error",
                error_message=str(exc)[:500],
            ))
            db.commit()
            logger.error(f"Fast2SMS request error for {phone}: {exc}")
            return {
                "success": False,
                "error": str(exc),
                "error_code": "request_error",
                "hint": "Check internet access and Fast2SMS API availability.",
                "link_included": False,
                "channel": "sms",
            }

        if response.ok and isinstance(data, dict) and data.get("return") is True:
            request_id = str(data.get("request_id") or data.get("message") or "")
            db.add(MessageLog(
                customer_id=customer_id,
                phone_number=phone,
                body=body,
                message_sid=request_id or None,
                status="sent",
                channel="sms",
            ))
            db.commit()
            logger.info(f"Fast2SMS sent to {phone}: request_id {request_id}")
            return {
                "success": True,
                "message_sid": request_id,
                "status": "sent",
                "phone_number": phone,
                "body": body,
                "link_included": True,
                "channel": "sms",
            }

        error_message = str((data.get("message") if isinstance(data, dict) else None) or response.text[:300] or "Fast2SMS send failed")
        logger.warning(f"Fast2SMS error for {phone}: {error_message}")

        # Automatic fallback to Twilio SMS if Fast2SMS fails (e.g. low wallet balance)
        if Config.twilio_configured():
            from twilio.rest import Client
            e164 = phone if phone.startswith("+") else f"+91{normalized}"
            from_num = Config.get_from_number(customer_id)
            try:
                client = Client(Config.TWILIO_ACCOUNT_SID, Config.TWILIO_AUTH_TOKEN)
                msg = client.messages.create(to=e164, from_=from_num, body=body)
                db.add(MessageLog(
                    customer_id=customer_id,
                    phone_number=e164,
                    body=body,
                    message_sid=msg.sid,
                    status=msg.status or "queued",
                    channel="sms",
                ))
                db.commit()
                logger.info(f"Twilio SMS fallback sent to {e164}: {msg.sid}")
                return {
                    "success": True,
                    "message_sid": msg.sid,
                    "status": msg.status or "queued",
                    "phone_number": e164,
                    "body": body,
                    "link_included": True,
                    "channel": "sms",
                }
            except Exception as twilio_exc:
                logger.error(f"Twilio SMS fallback failed for {e164}: {twilio_exc}")
                error_message = f"Fast2SMS: {error_message} | Twilio: {twilio_exc}"

        db.add(MessageLog(
            customer_id=customer_id,
            phone_number=phone,
            body=body,
            status="failed",
            channel="sms",
            error_code=str(response.status_code),
            error_message=error_message[:500],
        ))
        db.commit()
        hint = "Check FAST2SMS_API_KEY, route, and account balance/permissions."
        if "balance" in error_message.lower():
            hint = "Recharge Fast2SMS wallet balance, or upgrade Twilio Trial (Trial blocks custom SMS templates)."
        return {
            "success": False,
            "error": error_message,
            "error_code": str(response.status_code),
            "hint": hint,
            "phone_number": phone,
            "link_included": False,
            "channel": "sms",
        }
    finally:
        db.close()
