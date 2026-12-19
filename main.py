"""
WHEEL47 — SANDBOX EDITION
Telegram vehicle-information bot with:
- Live RTO directory lookup (configurable endpoint)
- NHTSA vPIC VIN decoder
- Optional authorized RC API sandbox adapter
- Owner name masked only when an actual name is returned by the RC provider
- Daily usage limit stored in SQLite
- Flask health endpoint for Render

IMPORTANT:
The RC provider request format varies by vendor/account. Configure RC_API_URL,
RC_API_METHOD, RC_API_KEY, RC_API_KEY_HEADER, RC_API_KEY_PREFIX and
RC_REQUEST_TEMPLATE to match the sandbox documentation supplied to your account.
Do not assume the sample defaults are a vendor's official schema.
"""

import os
import re
import json
import sqlite3
import logging
import threading
import asyncio
from datetime import datetime, timezone, date

import requests
from flask import Flask, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ChatAction
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    ContextTypes, filters
)

# ---------------- Configuration ----------------
TOKEN = os.getenv("TOKEN", "").strip()
PORT = int(os.getenv("PORT", "10000"))
DAILY_LIMIT = max(1, int(os.getenv("DAILY_LIMIT", "20")))
DATABASE_PATH = os.getenv("DATABASE_PATH", "wheel47.sqlite3")

RTO_API = os.getenv(
    "RTO_API",
    "https://rto-directory-api.vercel.app/v1/rto/lookup/"
).strip()
VIN_API = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues"

RC_API_URL = os.getenv("RC_API_URL", "").strip()
RC_API_KEY = os.getenv("RC_API_KEY", "").strip()
RC_API_METHOD = os.getenv("RC_API_METHOD", "POST").upper()
RC_API_KEY_HEADER = os.getenv("RC_API_KEY_HEADER", "Authorization").strip()
RC_API_KEY_PREFIX = os.getenv("RC_API_KEY_PREFIX", "Bearer").strip()
RC_REQUEST_TEMPLATE = os.getenv(
    "RC_REQUEST_TEMPLATE",
    '{"vehicle_number":"{registration}"}'
)
RC_RESPONSE_ROOT = os.getenv("RC_RESPONSE_ROOT", "").strip()
HTTP_TIMEOUT = (5, 20)
USER_AGENT = "Wheel47/9.0"

if not TOKEN:
    raise RuntimeError("TOKEN is missing. Add your Telegram bot token in Render Environment.")

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("wheel47")

# ---------------- Web health server ----------------
web = Flask(__name__)

@web.get("/")
def home():
    return "Wheel47 Sandbox Bot is running."

@web.get("/health")
def health():
    return jsonify({
        "status": "online",
        "version": "9.0-sandbox",
        "rc_sandbox_configured": bool(RC_API_URL and RC_API_KEY),
        "time_utc": datetime.now(timezone.utc).isoformat()
    })

def run_web():
    web.run(host="0.0.0.0", port=PORT, use_reloader=False, threaded=True)

# ---------------- Persistent usage quota ----------------
db_lock = threading.Lock()

def init_db():
    with db_lock, sqlite3.connect(DATABASE_PATH, timeout=20) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS usage (
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, day)
            )
        """)
        db.commit()

def consume_quota(user_id):
    today = date.today().isoformat()
    with db_lock, sqlite3.connect(DATABASE_PATH, timeout=20) as db:
        db.execute(
            "INSERT OR IGNORE INTO usage(user_id, day, count) VALUES (?, ?, 0)",
            (int(user_id), today)
        )
        row = db.execute(
            "SELECT count FROM usage WHERE user_id=? AND day=?",
            (int(user_id), today)
        ).fetchone()
        used = int(row[0]) if row else 0
        if used >= DAILY_LIMIT:
            return False, used
        db.execute(
            "UPDATE usage SET count=count+1 WHERE user_id=? AND day=?",
            (int(user_id), today)
        )
        db.commit()
        return True, used + 1

def get_usage(user_id):
    today = date.today().isoformat()
    with db_lock, sqlite3.connect(DATABASE_PATH, timeout=20) as db:
        row = db.execute(
            "SELECT count FROM usage WHERE user_id=? AND day=?",
            (int(user_id), today)
        ).fetchone()
    return int(row[0]) if row else 0

# ---------------- Helpers ----------------
def clean(value):
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())

def available(value):
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in {
            "", "none", "null", "n/a", "na", "not available",
            "not applicable", "unknown", "-"
        }
    return value != [] and value != {}

def show(value):
    if not available(value):
        return "Not available"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()

def normalize_key(key):
    return re.sub(r"[^a-z0-9]", "", str(key).lower())

def find_value(data, aliases):
    wanted = {normalize_key(x) for x in aliases}
    if isinstance(data, dict):
        for key, value in data.items():
            if normalize_key(key) in wanted and available(value):
                return value
        for value in data.values():
            result = find_value(value, aliases)
            if available(result):
                return result
    elif isinstance(data, list):
        for item in data:
            result = find_value(item, aliases)
            if available(result):
                return result
    return None

def mask_owner_name(name):
    """Mask a real provider-returned name; never invent a name."""
    if not available(name):
        return "Not available"
    # Avoid rendering arbitrary structured data as a person's name.
    if not isinstance(name, str):
        return "Not available"
    words = name.strip().split()
    if not words:
        return "Not available"
    masked = []
    for word in words:
        # Preserve initials; mask remaining characters.
        if len(word) == 1:
            masked.append(word[0].upper() + ".")
        else:
            masked.append(word[0].upper() + "*" * min(len(word) - 1, 8))
    return " ".join(masked)

def state_name(code):
    states = {
        "AN":"Andaman and Nicobar Islands","AP":"Andhra Pradesh",
        "AR":"Arunachal Pradesh","AS":"Assam","BR":"Bihar","CH":"Chandigarh",
        "CG":"Chhattisgarh","DD":"Dadra and Nagar Haveli and Daman and Diu",
        "DL":"Delhi","GA":"Goa","GJ":"Gujarat","HR":"Haryana",
        "HP":"Himachal Pradesh","JH":"Jharkhand","JK":"Jammu and Kashmir",
        "KA":"Karnataka","KL":"Kerala","LA":"Ladakh","LD":"Lakshadweep",
        "MH":"Maharashtra","ML":"Meghalaya","MN":"Manipur","MP":"Madhya Pradesh",
        "MZ":"Mizoram","NL":"Nagaland","OD":"Odisha","PB":"Punjab",
        "PY":"Puducherry","RJ":"Rajasthan","SK":"Sikkim","TN":"Tamil Nadu",
        "TR":"Tripura","TS":"Telangana","UK":"Uttarakhand","UP":"Uttar Pradesh",
        "WB":"West Bengal"
    }
    return states.get(code, "Not identified")

def valid_registration(number):
    if re.fullmatch(r"\d{2}BH\d{4}[A-HJ-NP-Z]{1,2}", number):
        return "BH"
    if re.fullmatch(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}", number):
        return "STANDARD"
    return None

def rto_code(number):
    if number[2:4] == "BH":
        return "BH"
    match = re.match(r"\d{1,2}", number[2:])
    return number[:2] + match.group().zfill(2) if match else None

def fetch_rto(number):
    code = rto_code(number)
    if code == "BH":
        return {
            "state": "Bharat Series",
            "code": "BH",
            "office": "Bharat Series registration",
            "source": "Registration format"
        }

    state = state_name(number[:2])
    try:
        url = RTO_API.rstrip("/") + "/" + code
        response = requests.get(
            url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=HTTP_TIMEOUT
        )
        response.raise_for_status()
        payload = response.json()
        office = find_value(payload, [
            "office", "office_name", "rto_name", "rto_office",
            "name", "location", "district", "city"
        ])
        api_state = find_value(payload, ["state", "state_name", "stateName"])
        if available(office):
            return {
                "state": show(api_state) if available(api_state) else state,
                "code": code,
                "office": show(office),
                "source": "Live RTO directory"
            }
        return {
            "state": state, "code": code,
            "office": "No office result returned",
            "source": "RTO directory returned no matching office"
        }
    except (requests.RequestException, ValueError) as exc:
        log.warning("RTO lookup failed for %s: %s", code, exc)
        return {
            "state": state, "code": code,
            "office": "Live lookup temporarily unavailable",
            "source": "RTO directory unavailable"
        }

# ---------------- Optional RC sandbox adapter ----------------
def build_rc_payload(registration):
    """
    Template example: {"vehicle_number":"{registration}"}
    Set RC_REQUEST_TEMPLATE to the exact JSON body documented by your provider.
    """
    try:
        template = json.loads(RC_REQUEST_TEMPLATE)
        def replace(value):
            if isinstance(value, str):
                return value.replace("{registration}", registration)
            if isinstance(value, list):
                return [replace(x) for x in value]
            if isinstance(value, dict):
                return {k: replace(v) for k, v in value.items()}
            return value
        return replace(template)
    except json.JSONDecodeError as exc:
        raise ValueError("RC_REQUEST_TEMPLATE must be valid JSON") from exc

def fetch_rc_sandbox(registration):
    if not RC_API_URL or not RC_API_KEY:
        return None, "RC sandbox not configured"

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT
    }
    auth_value = f"{RC_API_KEY_PREFIX} {RC_API_KEY}".strip()
    headers[RC_API_KEY_HEADER] = auth_value if RC_API_KEY_PREFIX else RC_API_KEY

    try:
        payload = build_rc_payload(registration)
        method = RC_API_METHOD
        if method == "GET":
            response = requests.get(
                RC_API_URL, params=payload, headers=headers, timeout=HTTP_TIMEOUT
            )
        elif method == "POST":
            response = requests.post(
                RC_API_URL, json=payload, headers=headers, timeout=HTTP_TIMEOUT
            )
        else:
            return None, "Unsupported RC_API_METHOD; use GET or POST"

        if response.status_code in (401, 403):
            return None, "RC sandbox authentication/permission denied"
        if response.status_code == 429:
            return None, "RC sandbox rate limit reached"
        response.raise_for_status()
        data = response.json()

        # Optional root path, e.g. "data" or "result.vehicle".
        if RC_RESPONSE_ROOT:
            current = data
            for part in RC_RESPONSE_ROOT.split("."):
                if isinstance(current, dict):
                    current = current.get(part)
                else:
                    current = None
                    break
            if current is not None:
                data = current

        # Only use owner name if the provider actually returned a recognized field.
        details = {
            "owner_name": find_value(data, [
                "owner_name", "ownername", "owner", "registered_owner",
                "registered_owner_name"
            ]),
            "make_model": find_value(data, [
                "maker_model", "make_model", "vehicle_model", "model"
            ]),
            "manufacturer": find_value(data, ["manufacturer", "maker", "make"]),
            "fuel": find_value(data, ["fuel_type", "fueltype", "fuel"]),
            "vehicle_class": find_value(data, [
                "vehicle_class", "class", "vehicle_category"
            ]),
            "registration_date": find_value(data, [
                "registration_date", "reg_date", "registered_date"
            ]),
            "insurance_upto": find_value(data, [
                "insurance_upto", "insurance_expiry", "insurance_valid_upto"
            ]),
            "fitness_upto": find_value(data, [
                "fitness_upto", "fitness_expiry", "fit_upto"
            ]),
            "pucc_upto": find_value(data, ["pucc_upto", "puc_upto", "pucc_expiry"])
        }
        return details, "RC sandbox response received"
    except (requests.RequestException, ValueError) as exc:
        log.warning("RC sandbox request failed: %s", exc)
        return None, "RC sandbox request failed; check endpoint, schema and credentials"

# ---------------- VIN decoder ----------------
def fetch_vin(vin):
    try:
        response = requests.get(
            f"{VIN_API}/{vin}",
            params={"format": "json"},
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT
        )
        response.raise_for_status()
        results = response.json().get("Results") or []
        return results[0] if results else None
    except (requests.RequestException, ValueError) as exc:
        log.warning("VIN decode failed: %s", exc)
        return None

# ---------------- Telegram UI ----------------
def official_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔎 Official RC Status — Parivahan",
                              url="https://parivahan.gov.in/rcdlstatus/?pur_cd=101")],
        [InlineKeyboardButton("🚨 Official eChallan Check",
                              url="https://echallan.parivahan.gov.in/")],
        [InlineKeyboardButton("📱 Parivahan Website",
                              url="https://parivahan.gov.in/")]
    ])

def timestamp():
    return datetime.now(timezone.utc).strftime("%d-%m-%Y %H:%M UTC")

async def run_blocking(func, *args):
    return await asyncio.to_thread(func, *args)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🚘 WELCOME TO WHEEL47 — SANDBOX EDITION\n\n"
        "Send an Indian registration number, e.g. KL02CC3490\n"
        "Or send a 17-character VIN.\n\n"
        "Features: live RTO directory, VIN decoder and optional RC API sandbox.\n"
        "Owner name is shown masked only if returned by the configured provider.\n\n"
        "Commands: /help /about /usage"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "Send a registration number such as KL07AB1234 or a valid 17-character VIN.\n\n"
        "The RTO directory is not an official RC record. VIN decoding coverage varies.\n"
        "RC sandbox data depends on your provider credentials and access permissions."
    )

async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "WHEEL47 Sandbox Edition\n"
        "• Live RTO directory lookup\n"
        "• NHTSA vPIC VIN decoder\n"
        "• Optional configurable RC sandbox connector\n"
        "• Masked owner name only when provider returns a name\n"
        "• Daily user quota\n\n"
        "This bot does not identify owners from public registration numbers "
        "or bypass government access controls."
    )

async def usage_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    used = get_usage(update.effective_user.id)
    await update.effective_message.reply_text(
        f"Daily checks used: {used}/{DAILY_LIMIT}."
    )

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text:
        return

    value = clean(msg.text)
    is_vin = len(value) == 17 and bool(re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", value))
    reg_type = valid_registration(value)

    if not is_vin and not reg_type:
        await msg.reply_text(
            "❌ Invalid input.\nSend a registration like KL02CC3490 "
            "or a valid 17-character VIN."
        )
        return

    allowed, used = consume_quota(update.effective_user.id)
    if not allowed:
        await msg.reply_text(f"Daily limit reached ({DAILY_LIMIT}). Try again tomorrow.")
        return

    status = await msg.reply_text("🌐 Fetching available information…")
    try:
        await context.bot.send_chat_action(msg.chat_id, ChatAction.TYPING)

        if is_vin:
            data = await run_blocking(fetch_vin, value)
            if not data:
                await status.edit_text(
                    "⚠️ VIN decoder returned no result. Check the VIN. "
                    "Some Indian-market VINs are not covered."
                )
                return
            report = (
                "🚘 WHEEL47 — VIN REPORT\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"VIN: {value}\n"
                f"Manufacturer: {show(data.get('Manufacturer'))}\n"
                f"Make: {show(data.get('Make'))}\n"
                f"Model: {show(data.get('Model'))}\n"
                f"Model year: {show(data.get('ModelYear'))}\n"
                f"Fuel: {show(data.get('FuelTypePrimary'))}\n"
                f"Engine displacement: {show(data.get('DisplacementL'))} L\n"
                f"Body class: {show(data.get('BodyClass'))}\n"
                f"Vehicle type: {show(data.get('VehicleType'))}\n"
                f"Plant country: {show(data.get('PlantCountry'))}\n\n"
                "Source: NHTSA vPIC live VIN decoder\n"
                f"Fetched: {timestamp()}\n"
                "Note: VIN decoding is not Indian RC verification."
            )
            await status.edit_text(report)
            return

        rto, rc_result = await asyncio.gather(
            run_blocking(fetch_rto, value),
            run_blocking(fetch_rc_sandbox, value)
        )

        report = (
            "🚘 WHEEL47 — VEHICLE REPORT\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"Registration: {value}\n\n"
            "📍 REGISTRATION IDENTIFICATION\n"
            f"State: {rto['state']}\n"
            f"RTO code: {rto['code'] or 'Not identified'}\n"
            f"RTO office: {rto['office']}\n\n"
            "👤 OWNER INFORMATION\n"
        )

        if rc_result and rc_result[0]:
            details, rc_status = rc_result
            owner = details.get("owner_name")
            report += (
                f"Owner name: {mask_owner_name(owner) if available(owner) else 'Not returned by provider'}\n"
                "Owner privacy: Masked when provided\n\n"
                "🚗 VEHICLE DETAILS\n"
                f"Manufacturer: {show(details.get('manufacturer'))}\n"
                f"Model: {show(details.get('make_model'))}\n"
                f"Fuel: {show(details.get('fuel'))}\n"
                f"Vehicle class: {show(details.get('vehicle_class'))}\n"
                f"Registration date: {show(details.get('registration_date'))}\n\n"
                "🛡️ DOCUMENT DETAILS\n"
                f"Insurance expiry: {show(details.get('insurance_upto'))}\n"
                f"Fitness expiry: {show(details.get('fitness_upto'))}\n"
                f"PUCC expiry: {show(details.get('pucc_upto'))}\n"
                f"RC source: Authorized provider sandbox response ({rc_status})\n"
            )
        else:
            reason = rc_result[1] if rc_result else "RC sandbox not configured"
            report += (
                "Owner name: Not available\n"
                "Owner privacy: Protected\n\n"
                "🚗 VEHICLE DETAILS\n"
                "Manufacturer: Not available\n"
                "Model: Not available\n"
                "Fuel: Not available\n"
                "Vehicle class: Not available\n"
                "Registration date: Not available\n\n"
                "🛡️ DOCUMENT DETAILS\n"
                "Insurance: Verify through official service\n"
                "Fitness: Verify through official service\n"
                "PUCC: Verify through official service\n"
                f"RC API: {reason}\n"
            )

        report += (
            "\n━━━━━━━━━━━━━━━━━━\n"
            f"RTO source: {rto['source']}\n"
            f"Fetched: {timestamp()}\n"
            "Important: RTO directory data is not official RC verification."
        )
        await status.edit_text(report, reply_markup=official_buttons())

    except Exception:
        log.exception("Message handler failed")
        try:
            await status.edit_text("⚠️ Lookup failed unexpectedly. Please try again.")
        except Exception:
            pass

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.error("Telegram update error: %s", context.error, exc_info=context.error)

def main():
    init_db()
    threading.Thread(target=run_web, daemon=True, name="wheel47-health").start()

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about_command))
    application.add_handler(CommandHandler("usage", usage_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.add_error_handler(error_handler)

    log.info("Wheel47 sandbox bot starting; daily limit=%s", DAILY_LIMIT)
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
