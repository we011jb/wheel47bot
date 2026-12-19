import os
import re
import json
import time
import sqlite3
import logging
import threading
from datetime import datetime, timezone, date
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ChatAction
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    ContextTypes, filters
)

# ============================================================
# WHEEL47 V8 — FREE EDITION
#
# Live RTO directory lookup + NHTSA VIN decoder.
# Does NOT scrape Parivahan or claim access to private RC data.
# ============================================================

TOKEN = os.getenv("TOKEN", "").strip()
PORT = int(os.getenv("PORT", "10000"))
DAILY_LIMIT = max(1, int(os.getenv("DAILY_LIMIT", "20")))
DATABASE = os.getenv("DATABASE_PATH", "wheel47_usage.sqlite3")

# This is a public RTO directory endpoint, not an official RC database.
# Override it in Render if the provider changes its API.
RTO_API = os.getenv(
    "RTO_API",
    "https://rto-directory-api.vercel.app/v1/rto/lookup/"
).strip()

VIN_API = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues"
REQUEST_TIMEOUT = (5, 15)
USER_AGENT = "Wheel47/8.0 (+https://github.com/)"

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("wheel47")

if not TOKEN:
    raise RuntimeError("Missing TOKEN environment variable. Set it in Render.")

# ---------- Web health server ----------
web = Flask(__name__)

@web.get("/")
def home():
    return "Wheel47 V8 is running."

@web.get("/health")
def health():
    return jsonify({
        "status": "online",
        "service": "Wheel47",
        "version": "8.0",
        "time_utc": datetime.now(timezone.utc).isoformat()
    })

def run_web():
    web.run(host="0.0.0.0", port=PORT, use_reloader=False, threaded=True)

# ---------- Persistent daily limits ----------
_db_lock = threading.Lock()

def init_db():
    with _db_lock:
        with sqlite3.connect(DATABASE, timeout=15) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS usage (
                    user_id INTEGER NOT NULL,
                    usage_date TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, usage_date)
                )
            """)
            conn.commit()

def consume_quota(user_id):
    today = date.today().isoformat()
    with _db_lock:
        with sqlite3.connect(DATABASE, timeout=15) as conn:
            conn.execute("""
                INSERT OR IGNORE INTO usage(user_id, usage_date, count)
                VALUES (?, ?, 0)
            """, (int(user_id), today))
            row = conn.execute(
                "SELECT count FROM usage WHERE user_id=? AND usage_date=?",
                (int(user_id), today)
            ).fetchone()
            used = int(row[0]) if row else 0
            if used >= DAILY_LIMIT:
                return False, used
            conn.execute(
                "UPDATE usage SET count=count+1 WHERE user_id=? AND usage_date=?",
                (int(user_id), today)
            )
            conn.commit()
            return True, used + 1

# ---------- Common helpers ----------
def clean_input(value):
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())

def value_or_na(value):
    if value is None:
        return "Not available"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    value = str(value).strip()
    if not value or value.lower() in {
        "none", "null", "not applicable", "not available",
        "n/a", "na", "unknown", "-"
    }:
        return "Not available"
    return value

def find_value(data, aliases):
    """Find a matching field recursively in differently-shaped JSON."""
    aliases = {str(x).lower().replace("_", "").replace("-", "") for x in aliases}
    if isinstance(data, dict):
        for key, value in data.items():
            normalized = str(key).lower().replace("_", "").replace("-", "")
            if normalized in aliases and value not in (None, "", [], {}):
                return value
        for value in data.values():
            found = find_value(value, aliases)
            if found not in (None, "", [], {}):
                return found
    elif isinstance(data, list):
        for item in data:
            found = find_value(item, aliases)
            if found not in (None, "", [], {}):
                return found
    return None

def validate_registration(number):
    # Standard Indian registration number; supports common old/new formats.
    if re.fullmatch(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}", number):
        return "STANDARD"
    # Bharat Series: 22BH1234AA
    if re.fullmatch(r"\d{2}BH\d{4}[A-HJ-NP-Z]{1,2}", number):
        return "BH"
    return None

def get_state_name(code):
    # Names are used only to label the state code; office details come from live lookup.
    states = {
        "AN": "Andaman and Nicobar Islands", "AP": "Andhra Pradesh",
        "AR": "Arunachal Pradesh", "AS": "Assam", "BR": "Bihar",
        "CH": "Chandigarh", "CG": "Chhattisgarh", "DD": "Dadra and Nagar Haveli and Daman and Diu",
        "DL": "Delhi", "GA": "Goa", "GJ": "Gujarat", "HR": "Haryana",
        "HP": "Himachal Pradesh", "JH": "Jharkhand", "JK": "Jammu and Kashmir",
        "KA": "Karnataka", "KL": "Kerala", "LA": "Ladakh", "LD": "Lakshadweep",
        "MH": "Maharashtra", "ML": "Meghalaya", "MN": "Manipur",
        "MP": "Madhya Pradesh", "MZ": "Mizoram", "NL": "Nagaland",
        "OD": "Odisha", "PB": "Punjab", "PY": "Puducherry",
        "RJ": "Rajasthan", "SK": "Sikkim", "TN": "Tamil Nadu",
        "TR": "Tripura", "TS": "Telangana", "UK": "Uttarakhand",
        "UP": "Uttar Pradesh", "WB": "West Bengal"
    }
    return states.get(code, "Not identified from registration prefix")

def get_rto_code(number):
    if number[2:4] == "BH":
        return "BH"
    match = re.match(r"\d{1,2}", number[2:])
    if not match:
        return None
    return number[:2] + match.group().zfill(2)

# ---------- Live RTO lookup ----------
def fetch_rto(number):
    code = get_rto_code(number)
    state = "Bharat Series" if code == "BH" else get_state_name(number[:2])

    if code == "BH":
        return {
            "state": state,
            "code": code,
            "office": "Bharat Series registration",
            "source": "Registration number format"
        }

    if not RTO_API:
        return {
            "state": state, "code": code,
            "office": "Live RTO provider not configured",
            "source": "No live RTO provider configured"
        }

    url = RTO_API.rstrip("/") + "/" + code
    try:
        response = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=REQUEST_TIMEOUT
        )
        response.raise_for_status()
        payload = response.json()

        office = find_value(payload, [
            "office", "office_name", "rto_name", "rto_office",
            "name", "location", "district", "city"
        ])
        api_state = find_value(payload, ["state", "state_name", "stateName"])
        api_code = find_value(payload, ["rto_code", "code", "rtoCode"])

        if office:
            return {
                "state": value_or_na(api_state) if api_state else state,
                "code": value_or_na(api_code) if api_code else code,
                "office": value_or_na(office),
                "source": "Live online RTO directory"
            }

        logger.warning("RTO response did not contain an office field for %s", code)
        return {
            "state": state, "code": code,
            "office": "No office result returned by provider",
            "source": "RTO provider returned no matching office"
        }

    except requests.Timeout:
        logger.warning("RTO lookup timed out for %s", code)
        return {
            "state": state, "code": code,
            "office": "Lookup timed out; try again",
            "source": "Live RTO lookup timed out"
        }
    except (requests.RequestException, ValueError) as exc:
        logger.warning("RTO lookup failed for %s: %s", code, exc)
        return {
            "state": state, "code": code,
            "office": "Live lookup temporarily unavailable",
            "source": "RTO provider unavailable"
        }

# ---------- VIN decode ----------
def fetch_vin(vin):
    try:
        response = requests.get(
            f"{VIN_API}/{vin}",
            params={"format": "json"},
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT
        )
        response.raise_for_status()
        results = response.json().get("Results") or []
        if not results:
            return None
        return results[0]
    except (requests.RequestException, ValueError) as exc:
        logger.warning("VIN lookup failed: %s", exc)
        return None

# ---------- Telegram UI ----------
def official_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🔎 Official RC Status — Parivahan",
            url="https://parivahan.gov.in/rcdlstatus/?pur_cd=101"
        )],
        [InlineKeyboardButton(
            "🚨 Official eChallan Check",
            url="https://echallan.parivahan.gov.in/"
        )],
        [InlineKeyboardButton(
            "📱 Parivahan Website",
            url="https://parivahan.gov.in/"
        )]
    ])

def report_time():
    return datetime.now(timezone.utc).strftime("%d-%m-%Y %H:%M UTC")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🚘 Welcome to WHEEL47 V8 — Free Edition\n\n"
        "Send an Indian vehicle registration number.\n"
        "Example: KL02CC3490\n\n"
        "Or send a 17-character VIN.\n"
        "Example: 1HGCM82633A004352\n\n"
        "Live RTO directory lookup and supported VIN decoding are available.\n"
        "Private RC owner/details are not exposed by this free bot.\n\n"
        "Commands: /help /about /usage"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "How to use Wheel47:\n\n"
        "• Vehicle number: KL02CC3490\n"
        "• VIN: 17 letters/numbers (excluding I, O and Q)\n\n"
        "The bot checks a live RTO directory where available. "
        "For official RC, insurance, fitness, PUCC and challan status, "
        "use the official buttons in the report.\n\n"
        "A directory result is not official RC verification."
    )

async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "WHEEL47 V8 — Free Edition\n\n"
        "• Live RTO directory lookup\n"
        "• NHTSA vPIC VIN decoder (coverage varies by vehicle)\n"
        "• Official Parivahan and eChallan links\n"
        "• Persistent daily usage limit\n"
        "• No paid RC API required\n\n"
        "This bot does not scrape protected government services, "
        "identify vehicle owners, or invent missing RC details."
    )

async def usage_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    today = date.today().isoformat()
    with _db_lock:
        with sqlite3.connect(DATABASE, timeout=15) as conn:
            row = conn.execute(
                "SELECT count FROM usage WHERE user_id=? AND usage_date=?",
                (int(user_id), today)
            ).fetchone()
    used = int(row[0]) if row else 0
    await update.effective_message.reply_text(
        f"Your daily usage: {used}/{DAILY_LIMIT} checks."
    )

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if not message or not message.text:
        return

    number = clean_input(message.text)
    is_vin = len(number) == 17 and bool(re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", number))
    registration_type = validate_registration(number)

    if not is_vin and not registration_type:
        await message.reply_text(
            "❌ I couldn't recognize that input.\n\n"
            "Send a registration number like KL02CC3490 "
            "or a valid 17-character VIN."
        )
        return

    allowed, used = consume_quota(update.effective_user.id)
    if not allowed:
        await message.reply_text(
            f"Daily limit reached ({DAILY_LIMIT} checks). Please try again tomorrow."
        )
        return

    status_message = await message.reply_text("🌐 Fetching available live information…")
    try:
        await context.bot.send_chat_action(
            chat_id=message.chat_id,
            action=ChatAction.TYPING
        )

        if is_vin:
            data = await _run_in_thread(fetch_vin, number)
            if not data:
                await status_message.edit_text(
                    "⚠️ VIN lookup did not return a result.\n"
                    "Check the VIN and try again. Some Indian-market VINs "
                    "are not covered by the NHTSA database."
                )
                return

            report = (
                "🚘 WHEEL47 V8 — VIN REPORT\n"
                "━━━━━━━━━━━━━━━━━━\n\n"
                f"VIN: {number}\n"
                f"Manufacturer: {value_or_na(data.get('Manufacturer'))}\n"
                f"Make: {value_or_na(data.get('Make'))}\n"
                f"Model: {value_or_na(data.get('Model'))}\n"
                f"Model year: {value_or_na(data.get('ModelYear'))}\n"
                f"Fuel: {value_or_na(data.get('FuelTypePrimary'))}\n"
                f"Engine displacement: {value_or_na(data.get('DisplacementL'))} L\n"
                f"Body class: {value_or_na(data.get('BodyClass'))}\n"
                f"Vehicle type: {value_or_na(data.get('VehicleType'))}\n"
                f"Plant country: {value_or_na(data.get('PlantCountry'))}\n\n"
                "Source: NHTSA vPIC live VIN decoder\n"
                f"Fetched: {report_time()}\n\n"
                "⚠️ VIN decode is not Indian RC verification."
            )
            await status_message.edit_text(report)
            return

        rto = await _run_in_thread(fetch_rto, number)
        report = (
            "🚘 WHEEL47 V8 — VEHICLE REPORT\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            f"Registration number: {number}\n\n"
            "📍 REGISTRATION IDENTIFICATION\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"State: {rto['state']}\n"
            f"RTO code: {rto['code'] or 'Not identified'}\n"
            f"RTO office: {rto['office']}\n\n"
            "📋 VEHICLE / RC DETAILS\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Manufacturer: Not available from this free public lookup\n"
            "Model: Not available from this free public lookup\n"
            "Fuel: Not available from this free public lookup\n"
            "Vehicle class: Not available from this free public lookup\n"
            "Registration date: Not available from this free public lookup\n\n"
            "🛡️ DOCUMENT STATUS\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Insurance: Verify through official RC service\n"
            "Fitness: Verify through official RC service\n"
            "PUCC: Verify through official service\n"
            "Challan: Check official eChallan portal\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"RTO source: {rto['source']}\n"
            f"Fetched: {report_time()}\n\n"
            "⚠️ This is an RTO directory lookup, NOT official RC verification. "
            "No owner or private vehicle data has been retrieved."
        )
        await status_message.edit_text(report, reply_markup=official_buttons())

    except Exception:
        logger.exception("Unhandled message processing error")
        try:
            await status_message.edit_text(
                "⚠️ Sorry, Wheel47 couldn't complete that lookup. "
                "Please try again in a moment."
            )
        except Exception:
            pass

async def _run_in_thread(func, *args):
    # asyncio.to_thread keeps blocking HTTP calls off Telegram's event loop.
    import asyncio
    return await asyncio.to_thread(func, *args)

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Telegram update error: %s", context.error, exc_info=context.error)

def main():
    init_db()
    threading.Thread(target=run_web, daemon=True, name="health-web").start()

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about_command))
    application.add_handler(CommandHandler("usage", usage_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.add_error_handler(error_handler)

    logger.info("Wheel47 V8 starting; daily limit=%s", DAILY_LIMIT)
    application.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
