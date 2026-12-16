# Kapture Finance - Maya Collections Voicebot

An end-to-end, compliance-first AI voice collection agent for Kapture Finance.
Located at: `E:\Kapture_Voicebot`

## Features
- **Compliance-First Voice Flow**: 
  1. Default opening in English: *"Hello! This is Maya calling from Kapture Finance. Am I speaking with {name}? Please say Yes or No."*
  2. Dynamic Language Detection: Automatically detects and switches to Tamil (`தமிழ்`) or Hindi (`हिंदी`) when spoken or requested by the borrower, and maintains that language for the rest of the call.
  3. Identity & DOB Verification: Strict date of birth validation prior to disclosing overdue loan EMI details.
  4. Overdue Amount Disclosure.
  5. Promise to Pay (PTP) Recording: Records the borrower's promise-to-pay commitment with date and amount in English, Tamil, or Hindi.
  6. Already Paid Tracking: Collects and records payment reference number / UTR.
- **Live Twilio Telephony**: Outbound calls routed via Twilio Voice and real-time Speech-to-Text Gather.
- **Live Monitoring Dashboard**: High-resolution web console at `/demo/maya` with audio visualizer, turn-by-turn live transcript, and PTP tracker.

## How to Run

1. Open PowerShell or Command Prompt:
   ```cmd
   cd E:\Kapture_Voicebot
   python app.py
   ```
   Or double-click `run.bat`.

2. Open the Live Dashboard:
   - **Local Link**: `http://127.0.0.1:5000/demo/maya`
   - **Public Link**: `{PUBLIC_URL}/demo/maya` (use the current `PUBLIC_URL` from `.env`)

## Configuration (`.env`)
- `TWILIO_ACCOUNT_SID`: Twilio account identifier
- `TWILIO_AUTH_TOKEN`: Twilio auth token
- `TWILIO_PHONE_NUMBER`: +17372583478
- `NGROK_DOMAIN`: ripeness-gown-monoxide.ngrok-free.dev

### Voice Webhook Endpoints
- `POST /webhook/twilio/voice` — Inbound / answered call entry point
- `POST /webhook/twilio/gather` — Multilingual speech recognition & dialogue flow
- `POST /webhook/twilio/status` — Twilio call status callbacks (completed, busy, no-answer)
- `POST /api/demo/call` — Trigger outbound call to a borrower
- `GET /api/demo/transcript/<call_sid>` — Real-time turn transcript
