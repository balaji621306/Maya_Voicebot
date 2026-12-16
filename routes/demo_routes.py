from datetime import datetime
from urllib.parse import urlencode

from flask import Blueprint, render_template, render_template_string, jsonify, request

from config import Config
from database.database import SessionLocal
from database.models import CallRecord, Customer, Disposition, PromiseToPay
from services.call_service import (
    get_transcript as get_call_transcript,
    hangup_call as service_hangup_call,
    sync_call_status,
    trigger_outbound_call,
)
from services.sms_service import send_payment_link_sms
from services.whatsapp_service import get_whatsapp_status, send_payment_link_whatsapp

demo_bp = Blueprint("demo_bp", __name__)


@demo_bp.route("/")
def index():
    return render_template("demo_maya.html")


@demo_bp.route("/demo/maya")
def demo_maya_page():
    return render_template("demo_maya.html")


@demo_bp.route("/api/demo/customers", methods=["GET", "POST"])
def customers_endpoint():
    db = SessionLocal()
    try:
        if request.method == "POST":
            data = request.get_json() or {}
            customer_id = (data.get("customer_id") or "").strip().upper()
            name = (data.get("name") or "").strip()
            phone_number = (data.get("phone_number") or "").strip()
            date_of_birth = (data.get("date_of_birth") or "").strip()
            due_date = (data.get("due_date") or "").strip()
            loan_id = (data.get("loan_id") or "").strip()
            try:
                overdue_amount = float(data.get("overdue_amount") or 0)
            except (TypeError, ValueError):
                return jsonify({"success": False, "error": "Invalid overdue_amount"}), 400

            if not all([customer_id, name, phone_number, date_of_birth, due_date, loan_id]):
                return jsonify({"success": False, "error": "All customer fields are required"}), 400

            parsed_dob = None
            for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
                try:
                    parsed_dob = datetime.strptime(date_of_birth, fmt)
                    break
                except ValueError:
                    continue
            if not parsed_dob:
                return jsonify({"success": False, "error": "Invalid date_of_birth. Use YYYY-MM-DD (or DD-MM-YYYY)."}), 400
            date_of_birth = parsed_dob.strftime("%Y-%m-%d")

            existing = db.query(Customer).filter_by(customer_id=customer_id).first()
            if existing:
                return jsonify({"success": False, "error": f"Customer {customer_id} already exists"}), 409

            cust = Customer(
                customer_id=customer_id,
                name=name,
                phone_number=phone_number,
                date_of_birth=date_of_birth,
                overdue_amount=overdue_amount,
                due_date=due_date,
                loan_id=loan_id,
            )
            db.add(cust)
            db.commit()
            return jsonify({"success": True, "customer_id": customer_id}), 201

        customers = db.query(Customer).all()
        return jsonify([
            {
                "customer_id": c.customer_id,
                "name": c.name,
                "phone_number": c.phone_number,
                "date_of_birth": c.date_of_birth,
                "overdue_amount": c.overdue_amount,
                "due_date": c.due_date,
                "loan_id": c.loan_id,
            }
            for c in customers
        ])
    finally:
        db.close()


@demo_bp.route("/api/demo/call", methods=["POST"])
def start_call():
    data = request.get_json() or {}
    customer_id = (data.get("customer_id") or "").strip()
    if not customer_id:
        return jsonify({"success": False, "error": "customer_id is required"}), 400

    db = SessionLocal()
    try:
        customer = db.query(Customer).filter_by(customer_id=customer_id).first()
        if not customer:
            return jsonify({"success": False, "error": "Customer not found"}), 404
        phone = (data.get("phone_number") or customer.phone_number or "").strip()
        result = trigger_outbound_call(
            customer_id=customer_id,
            phone_number=phone,
            from_number=data.get("from_number"),
        )
        return jsonify(result), (200 if result.get("success") else 400)
    finally:
        db.close()


@demo_bp.route("/api/demo/call/<call_sid>/hangup", methods=["POST"])
def hangup_call(call_sid):
    result = service_hangup_call(call_sid)
    return jsonify(result), (200 if result.get("success") else 500)


@demo_bp.route("/api/demo/transcript/<call_sid>", methods=["GET"])
def get_transcript(call_sid):
    db = SessionLocal()
    try:
        sync_call_status(call_sid)
        record = db.query(CallRecord).filter_by(call_sid=call_sid).first()
        disp = (
            db.query(Disposition)
            .filter_by(call_sid=call_sid)
            .order_by(Disposition.id.desc())
            .first()
        )
        ptp = (
            db.query(PromiseToPay)
            .filter_by(call_sid=call_sid)
            .order_by(PromiseToPay.id.desc())
            .first()
        )
        return jsonify({
            "call_sid": call_sid,
            "call_status": record.status if record else "unknown",
            "duration": record.duration if record else 0,
            "disposition": {"code": disp.code, "reason": disp.reason} if disp else None,
            "ptp": (
                {
                    "amount": ptp.amount,
                    "promise_date": ptp.promise_date,
                    "status": ptp.status,
                    "reference_id": ptp.reference_id,
                }
                if ptp
                else None
            ),
            "transcript": get_call_transcript(call_sid),
        })
    finally:
        db.close()


_PAYMENT_PAGE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Pay · Kapture Finance</title>
  <style>
    body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
           background:#0d1424; font-family:system-ui,-apple-system,Segoe UI,sans-serif; color:#e8eefc; }
    .card { width:min(420px,92vw); background:#151f34; border:1px solid #273656; border-radius:18px;
            padding:28px; box-shadow:0 20px 60px rgba(0,0,0,.35); }
    .brand { color:#5ee0b0; font-weight:700; letter-spacing:.08em; font-size:12px; text-transform:uppercase; }
    h1 { margin:10px 0 4px; font-size:24px; }
    .sub { margin:0 0 22px; color:#8fa3c8; font-size:13px; }
    .row { display:flex; justify-content:space-between; gap:16px; padding:11px 0;
           border-bottom:1px solid #273656; font-size:14px; }
    .row span { color:#8fa3c8; }
    .amount { font-size:32px; font-weight:700; color:#5ee0b0; margin:18px 0 6px; }
    .note { color:#8fa3c8; font-size:13px; line-height:1.6; }
    .btn { display:block; margin-top:20px; padding:14px; text-align:center; text-decoration:none;
           background:#5ee0b0; color:#08131f; border-radius:10px; font-weight:700; }
  </style>
</head>
<body>
  <div class="card">
    <div class="brand">Kapture Finance</div>
    <h1>Payment details</h1>
    <p class="sub">Sent by Maya after your call.</p>
    <div class="row"><span>Borrower</span><strong>{{ name }}</strong></div>
    <div class="row"><span>Loan reference</span><strong>{{ loan }}</strong></div>
    <div class="row"><span>Due date</span><strong>{{ due }}</strong></div>
    <div class="amount">₹{{ amount }}</div>
    {% if upi_url %}
      <a class="btn" href="{{ upi_url }}">Pay with UPI app</a>
    {% else %}
      <p class="note">Use loan reference <strong>{{ loan }}</strong> when you pay through your bank or UPI app. Your payment will be matched automatically.</p>
    {% endif %}
  </div>
</body>
</html>
"""


@demo_bp.route("/pay/<customer_id>")
def payment_page(customer_id):
    """Live payment link that is texted to the borrower after a PTP."""
    db = SessionLocal()
    try:
        customer = db.query(Customer).filter_by(customer_id=customer_id).first()
        if not customer:
            return "Borrower not found", 404
        name = customer.name.strip() if customer.name else customer_id
        raw_amount = float(customer.overdue_amount or 0)
        amount = f"{raw_amount:,.0f}"
        loan = customer.loan_id or customer_id
        due = customer.due_date or "recently"
    finally:
        db.close()

    upi_url = ""
    if Config.UPI_ID:
        upi_url = "upi://pay?" + urlencode({
            "pa": Config.UPI_ID,
            "pn": "Kapture Finance",
            "am": f"{raw_amount:.2f}",
            "cu": "INR",
            "tn": f"EMI {loan}",
        })

    return render_template_string(
        _PAYMENT_PAGE,
        name=name, amount=amount, loan=loan, due=due, upi_url=upi_url,
    )


@demo_bp.route("/api/demo/whatsapp/logs", methods=["GET"])
def whatsapp_logs():
    customer_id = request.args.get("customer_id")
    try:
        limit = min(100, max(1, int(request.args.get("limit", 20))))
    except ValueError:
        limit = 20
    db = SessionLocal()
    try:
        from database.models import MessageLog
        query = db.query(MessageLog).filter(
            MessageLog.channel.in_(("whatsapp", "whatsapp_in", "sms"))
        )
        if customer_id:
            query = query.filter(MessageLog.customer_id == customer_id)
        logs = query.order_by(MessageLog.id.desc()).limit(limit).all()
        return jsonify([
            {
                "id": log.id,
                "customer_id": log.customer_id,
                "phone_number": log.phone_number,
                "message_sid": log.message_sid,
                "status": log.status,
                "channel": getattr(log, "channel", "whatsapp") or "whatsapp",
                "error_code": log.error_code,
                "error_message": log.error_message,
                "body": log.body,
                "created_at": log.created_at.isoformat(sep=" ", timespec="seconds") if log.created_at else None,
            }
            for log in logs
        ])
    finally:
        db.close()


@demo_bp.route("/api/demo/sms/send", methods=["POST"])
def send_sms():
    """Manual Fast2SMS payment-link send."""
    data = request.get_json() or {}
    customer_id = (data.get("customer_id") or "").strip()
    if not customer_id:
        return jsonify({"success": False, "error": "customer_id is required"}), 400
    result = send_payment_link_sms(
        customer_id=customer_id,
        phone_number=data.get("phone_number"),
        payment_link=data.get("payment_link"),
    )
    return jsonify(result), (200 if result.get("success") else 400)


@demo_bp.route("/api/demo/whatsapp/send", methods=["POST"])
def send_whatsapp():
    """Manual WhatsApp payment-link send."""
    data = request.get_json() or {}
    customer_id = (data.get("customer_id") or "").strip()
    if not customer_id:
        return jsonify({"success": False, "error": "customer_id is required"}), 400
    result = send_payment_link_whatsapp(
        customer_id=customer_id,
        phone_number=data.get("phone_number"),
        payment_link=data.get("payment_link"),
    )
    return jsonify(result), (200 if result.get("success") else 400)


@demo_bp.route("/api/demo/whatsapp/status", methods=["GET"])
def whatsapp_status():
    return jsonify(get_whatsapp_status())


@demo_bp.route("/api/demo/stats", methods=["GET"])
def get_stats():
    db = SessionLocal()
    try:
        total_calls = db.query(CallRecord).count()
        total_ptps = db.query(PromiseToPay).count()
        latest_calls = db.query(CallRecord).order_by(CallRecord.created_at.desc()).limit(5).all()
        customers = {c.customer_id: c.name.strip() for c in db.query(Customer).all()}
        public_url = Config.get_public_url()
        is_tunnel = bool(public_url) and not any(
            h in public_url for h in ("127.0.0.1", "localhost", "0.0.0.0")
        )

        return jsonify({
            "total_calls": total_calls,
            "total_ptps": total_ptps,
            "public_url": public_url,
            "tunnel_active": is_tunnel,
            "twilio_configured": Config.twilio_configured(),
            "latest_calls": [
                {
                    "call_sid": c.call_sid,
                    "customer_id": c.customer_id,
                    "customer_name": customers.get(c.customer_id, c.customer_id),
                    "status": c.status,
                    "duration": c.duration or 0,
                    "created_at": c.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                }
                for c in latest_calls
            ],
        })
    finally:
        db.close()
