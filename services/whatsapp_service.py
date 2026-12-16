"""Meta WhatsApp Cloud API helper for delivering the payment link."""

import json
import re
import urllib.error
import urllib.request

from config import Config
from database.database import SessionLocal
from database.models import Customer, MessageLog
from utils.logger import logger


def _resolve_payment_link(payment_link: str | None, customer_id: str = ""):
    link = (payment_link or Config.PAYMENT_LINK or "").strip()
    if not link:
        return None, "PAYMENT_LINK is not configured. Paste your payment URL in .env or the dashboard box."
    link = link.replace("{public_url}", Config.get_public_url().rstrip("/"))
    link = link.replace("{customer_id}", customer_id or "")
    if not link.startswith(("http://", "https://")):
        return None, "Payment link must start with http:// or https://"
    return link, None


META_HINTS = {
    "133010": (
        "No open 24-hour customer-service window. Ask the customer to message the "
        "WhatsApp number first, or set WHATSAPP_TEMPLATE_NAME to an approved template."
    ),
    "190": "Access token is invalid or expired. Generate a new Meta System User token.",
    "100": "Check WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_MESSAGE_ACCOUNT_ID and template fields.",
    "131031": "This phone number is not registered with the WhatsApp Cloud API.",
    "130429": "Meta throughput limit reached. Retry shortly.",
}


class WhatsAppError(Exception):
    def __init__(self, code, message, raw=""):
        super().__init__(message)
        self.code = str(code or "")
        self.message = message
        self.raw = raw


def _graph_url() -> str:
    version = Config.WHATSAPP_GRAPH_VERSION or "v26.0"
    return (
        f"https://graph.facebook.com/{version}/"
        f"{Config.WHATSAPP_PHONE_NUMBER_ID}/messages"
    )


def _post_graph(payload: dict) -> dict:
    if not Config.WHATSAPP_ACCESS_TOKEN:
        raise WhatsAppError("missing_token", "WHATSAPP_ACCESS_TOKEN is not configured.")

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        _graph_url(),
        data=data,
        headers={
            "Authorization": f"Bearer {Config.WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        try:
            parsed = json.loads(raw)
            error = parsed.get("error") or {}
            code = error.get("code") or error.get("error_code") or exc.code
            message = error.get("message") or raw[:300]
        except Exception:
            code = exc.code
            message = raw[:300] or str(exc)
        raise WhatsAppError(code, message, raw) from exc
    except Exception as exc:
        raise WhatsAppError("network_error", str(exc)) from exc


def _message_id(response: dict) -> str:
    messages = response.get("messages") or []
    if messages and isinstance(messages[0], dict):
        return str(messages[0].get("id") or "")
    return str(response.get("id") or "")


def _template_parameters(customer, payment_link: str) -> list[dict]:
    tokens = [
        token.strip().lower()
        for token in Config.WHATSAPP_TEMPLATE_PARAMS.split(",")
        if token.strip()
    ] or ["link"]

    name = customer.name.strip() if customer and customer.name else "Customer"
    amount = f"{float(customer.overdue_amount):,.0f}" if customer and customer.overdue_amount else "0"
    values = {
        "name": name,
        "link": payment_link,
        "amount": amount,
        "due": customer.due_date if customer and customer.due_date else "recently",
    }
    return [
        {"type": "text", "text": str(values.get(token, payment_link))}
        for token in tokens
    ]


def build_whatsapp_body(customer, payment_link: str) -> str:
    name = customer.name.strip() if customer and customer.name else "Customer"
    return (
        f"Hello {name}, your Kapture Finance payment link: {payment_link} "
        f"- Maya, Kapture Finance"
    )


def send_payment_link_whatsapp(
    customer_id: str,
    phone_number: str | None = None,
    payment_link: str | None = None,
) -> dict:
    """Send the payment link over Meta WhatsApp and log the result."""
    if not Config.WHATSAPP_ENABLED:
        return {
            "success": False,
            "error": "WhatsApp sending is disabled (WHATSAPP_ENABLED=false).",
            "error_code": "whatsapp_disabled",
            "hint": "Set WHATSAPP_ENABLED=true in .env and restart.",
            "link_included": False,
        }
    if not (Config.WHATSAPP_PHONE_NUMBER_ID and Config.WHATSAPP_ACCESS_TOKEN):
        return {
            "success": False,
            "error": "Meta WhatsApp credentials are not configured.",
            "error_code": "whatsapp_not_configured",
            "hint": "Set WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN in .env.",
            "link_included": False,
        }

    link, link_error = _resolve_payment_link(payment_link, customer_id)
    if link_error:
        return {
            "success": False,
            "error": link_error,
            "error_code": "payment_link_missing",
            "hint": "Set PAYMENT_LINK in .env.",
            "link_included": False,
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
            }
        # Meta expects E.164 without a leading '+'.
        meta_to = re.sub(r"[^\d]", "", phone)

        template_name = Config.WHATSAPP_TEMPLATE_NAME
        if template_name:
            payload = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": meta_to,
                "type": "template",
                "template": {
                    "name": template_name,
                    "language": {"code": Config.WHATSAPP_TEMPLATE_LANG or "en"},
                    "components": [{
                        "type": "body",
                        "parameters": _template_parameters(customer, link),
                    }],
                },
            }
            logged_body = f"[WhatsApp template: {template_name}] Payment link: {link}"
        else:
            payload = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": meta_to,
                "type": "text",
                "text": {"body": build_whatsapp_body(customer, link)},
            }
            logged_body = payload["text"]["body"]

        if Config.WHATSAPP_MESSAGE_ACCOUNT_ID:
            payload["messaging_account_id"] = Config.WHATSAPP_MESSAGE_ACCOUNT_ID

        logger.info(
            f"Sending payment-link WhatsApp ({'template' if template_name else 'text'}) "
            f"to {phone} for {customer_id}"
        )

        try:
            try:
                response = _post_graph(payload)
            except WhatsAppError as first_error:
                # Newer Graph versions require messaging_account_id; older ones
                # reject it as an unknown field. Retry once without it.
                lowered = first_error.message.lower()
                if (
                    "messaging_account_id" in payload
                    and ("unknown" in lowered or "messaging_account_id" in lowered)
                ):
                    payload.pop("messaging_account_id", None)
                    response = _post_graph(payload)
                else:
                    raise

            message_id = _message_id(response)
            db.add(MessageLog(
                customer_id=customer_id,
                phone_number=phone,
                body=logged_body,
                message_sid=message_id or None,
                status="sent",
                channel="whatsapp",
            ))
            db.commit()
            logger.info(f"WhatsApp sent to {phone}: message id {message_id}")
            return {
                "success": True,
                "message_sid": message_id,
                "status": "sent",
                "phone_number": phone,
                "body": logged_body,
                "link_included": True,
                "channel": "whatsapp",
                "template": template_name or None,
            }
        except WhatsAppError as exc:
            hint = META_HINTS.get(exc.code)
            if not hint and "24" in exc.message and "hour" in exc.message.lower():
                hint = META_HINTS["133010"]
            db.add(MessageLog(
                customer_id=customer_id,
                phone_number=phone,
                body=logged_body,
                status="failed",
                channel="whatsapp",
                error_code=exc.code,
                error_message=exc.message[:500],
            ))
            db.commit()
            logger.error(
                f"Meta WhatsApp error for {phone}: code={exc.code} message={exc.message}"
            )
            return {
                "success": False,
                "error": exc.message,
                "error_code": exc.code,
                "hint": hint or "Check the Meta WhatsApp Cloud API dashboard for details.",
                "phone_number": phone,
                "link_included": False,
                "channel": "whatsapp",
            }
    finally:
        db.close()


def get_whatsapp_status() -> dict:
    """Report WhatsApp configuration without exposing the access token."""
    hints = []
    if not Config.WHATSAPP_ENABLED:
        hints.append("WHATSAPP_ENABLED=false in .env.")
    if not Config.WHATSAPP_PHONE_NUMBER_ID:
        hints.append("WHATSAPP_PHONE_NUMBER_ID is missing.")
    if not Config.WHATSAPP_ACCESS_TOKEN:
        hints.append("WHATSAPP_ACCESS_TOKEN is missing.")
    if not Config.WHATSAPP_TEMPLATE_NAME:
        hints.append(
            "WHATSAPP_TEMPLATE_NAME is empty: free-form text works only inside "
            "a 24-hour customer-service window. Template kapture_payment_link_v1 is "
            "submitted; set it here after Meta approval."
        )
    if not Config.WHATSAPP_VERIFY_TOKEN:
        hints.append("WHATSAPP_VERIFY_TOKEN is missing; Meta webhook cannot be verified.")

    return {
        "enabled": Config.WHATSAPP_ENABLED,
        "configured": bool(Config.WHATSAPP_PHONE_NUMBER_ID and Config.WHATSAPP_ACCESS_TOKEN),
        "webhook_verify_token_set": bool(Config.WHATSAPP_VERIFY_TOKEN),
        "phone_number_id": Config.WHATSAPP_PHONE_NUMBER_ID or None,
        "business_account_id": Config.WHATSAPP_BUSINESS_ACCOUNT_ID or None,
        "message_account_id": Config.WHATSAPP_MESSAGE_ACCOUNT_ID or None,
        "graph_version": Config.WHATSAPP_GRAPH_VERSION,
        "template_name": Config.WHATSAPP_TEMPLATE_NAME or None,
        "template_lang": Config.WHATSAPP_TEMPLATE_LANG,
        "template_params": Config.WHATSAPP_TEMPLATE_PARAMS,
        "hint": " ".join(hints) if hints else "Ready: payment link will be sent on PTP.",
    }
