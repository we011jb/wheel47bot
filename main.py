import os
import re
import json
import sqlite3
import asyncio
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

import requests
from flask import Flask, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ============================================================
# WHEEL47 V7 - FREE-FIRST VEHICLE INFORMATION BOT
#
# Free/public sources:
#   1. RTO directory endpoint: state and RTO office only.
#   2. NHTSA vPIC: VIN decoding where supported.
#   3. Parivahan/eChallan: official links for RC/document checks.
#
# IMPORTANT:
# A registration number alone cannot be used here to retrieve
# private Indian RC records. No owner/chassis/engine details are
# guessed or scraped. An authorized RC API would be needed for
# those fields.
# ============================================================

TOKEN = os.getenv("TOKEN", "").strip()
PORT = int(os.getenv("PORT", "10000"))
RTO_API = os.getenv(
    "RTO_API",
    "https://rto-directory-api.vercel.app/v1/rto/lookup/"
).strip()
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "20"))
DB_PATH = os.getenv("DB_PATH", "wheel47.db")

VIN_API = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues"

if not TOKEN:
    raise RuntimeError("Missing TOKEN environment variable. Add your Telegram bot token in Render.")

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("wheel47")

web = Flask(__name__)


@web.get("/")
def home():
    return "Wheel47 V7 is running."


@web.get("/health")
def health():
    return jsonify({
        "status": "ok",
        "service": "Wheel47",
        "version": "7",
        "time_utc": datetime.now(timezone.utc).isoformat(),
    })


def run_web():
    web.run(host="0.0.0.0", port=PORT, use_reloader=False, threaded=True)


# ------------------------- DATABASE -------------------------

def db_connect():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.execute("PRAGMA busy_timeout = 20000")
    return conn


def init_db():
    # Creates the usage table if it does not exist.
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with db_connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_usage (
                user_id TEXT NOT NULL,
                usage_date TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, usage_date)
            )
        """)
        conn.commit()


def check_limit(user_id):
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        with db_connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT count FROM daily_usage WHERE user_id=? AND usage_date=?",
                (str(user_id), today),
            ).fetchone()
            current = row[0] if row else 0

            if current >= DAILY_LIMIT:
                conn.commit()
                return False

            conn.execute("""
                INSERT INTO daily_usage (user_id, usage_date, count)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, usage_date)
                DO UPDATE SET count = count + 1
            """, (str(user_id), today))
            conn.commit()
            return True
    except sqlite3.Error:
        logger.exception("Could not update daily usage database")
        # Fail closed so a database problem cannot bypass the limit.
        return False


# --------------------- REGISTRATION HELPERS ------------------

STATE_NAMES = {
    "AN": "Andaman and Nicobar Islands",
    "AP": "Andhra Pradesh",
    "AR": "Arunachal Pradesh",
    "AS": "Assam",
    "BR": "Bihar",
    "CH": "Chandigarh",
    "CG": "Chhattisgarh",
    "DD": "Dadra and Nagar Haveli and Daman and Diu",
    "DL": "Delhi",
    "GA": "Goa",
    "GJ": "Gujarat",
    "HR": "Haryana",
    "HP": "Himachal Pradesh",
    "JH": "Jharkhand",
    "JK": "Jammu and Kashmir",
    "KA": "Karnataka",
    "KL": "Kerala",
    "LA": "Ladakh",
    "LD": "Lakshadweep",
    "MH": "Maharashtra",
    "ML": "Meghalaya",
    "MN": "Manipur",
    "MP": "Madhya Pradesh",
    "MZ": "Mizoram",
    "NL": "Nagaland",
    "OD": "Odisha",
    "PB": "Punjab",
    "PY": "Puducherry",
    "RJ": "Rajasthan",
    "SK": "Sikkim",
    "TN": "Tamil Nadu",
    "TS": "Telangana",
    "TR": "Tripura",
    "UK": "Uttarakhand",
    "UP": "Uttar Pradesh",
    "WB": "West Bengal",
}

# Backup only. The live directory is tried first.
KERALA_RTO = {
    "KL01": "Thiruvananthapuram",
    "KL02": "Kollam",
    "KL03": "Pathanamthitta",
    "KL04": "Alappuzha",
    "KL05": "Kottayam",
    "KL06": "Idukki",
    "KL07": "Kochi, Ernakulam",
    "KL08": "Thrissur",
    "KL09": "Palakkad",
    "KL10": "Malappuram",
    "KL11": "Kozhikode",
    "KL12": "Wayanad",
    "KL13": "Kannur",
    "KL14": "Kasaragod",
    "KL16": "Attingal",
    "KL17": "Muvattupuzha",
    "KL18": "Vadakara",
    "KL19": "Parassala",
    "KL20": "Neyyattinkara",
    "KL21": "Nedumangad",
    "KL22": "Kazhakootam",
    "KL23": "Karunagappally",
    "KL24": "Kottarakkara",
    "KL25": "Punalur",
    "KL26": "Adoor",
    "KL27": "Thiruvalla",
    "KL28": "Mallappally",
    "KL29": "Kayamkulam",
    "KL30": "Chengannur",
    "KL31": "Mavelikkara",
    "KL32": "Cherthala",
    "KL33": "Changanassery",
    "KL34": "Kanjirappally",
    "KL35": "Pala",
    "KL36": "Vaikom",
    "KL37": "Vandiperiyar",
    "KL38": "Thodupuzha",
    "KL39": "Thripunithura",
    "KL40": "Perumbavoor",
    "KL41": "Aluva",
    "KL42": "North Paravur",
    "KL43": "Mattancherry",
    "KL44": "Kothamangalam",
    "KL45": "Irinjalakuda",
    "KL46": "Guruvayur",
    "KL47": "Kodungallur",
    "KL48": "Wadakkanchery",
    "KL49": "Alathur",
    "KL50": "Mannarkkad",
    "KL51": "Ottapalam",
    "KL52": "Pattambi",
    "KL53": "Perinthalmanna",
    "KL54": "Ponnani",
    "KL55": "Tirur",
    "KL56": "Koyilandy",
    "KL57": "Koduvally",
    "KL58": "Thalassery",
    "KL59": "Thaliparamba",
    "KL60": "Kanhangad",
    "KL61": "Kunnathur",
    "KL62": "Ranni",
    "KL63": "Angamaly",
    "KL64": "Chalakudy",
    "KL65": "Thirurangadi",
    "KL66": "Kuttanad",
    "KL67": "Uzhavoor",
    "KL68": "Devikulam",
    "KL69": "Udumbanchola",
    "KL70": "Chittur",
    "KL71": "Nilambur",
    "KL72": "Mananthavady",
    "KL73": "Sulthan Bathery",
    "KL74": "Kattakkada",
    "KL76": "Nanmanda",
    "KL77": "Perambra",
    "KL78": "Iritty",
    "KL79": "Vellarikundu",
    "KL80": "Pathanapuram",
    "KL81": "Varkala",
    "KL82": "Kundara",
    "KL83": "Konni",
    "KL84": "Kondotty",
    "KL85": "Ramanattukara",
    "KL86": "Payyannur",
}


def clean_input(value):
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def is_valid_vin(value):
    # Standard 17-character VIN excludes I, O and Q.
    return bool(re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", value))


def registration_type(number):
    if re.fullmatch(r"\d{2}BH\d{4}[A-Z]{1,2}", number):
        return "BH"
    if re.fullmatch(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}", number):
        return "STANDARD"
    return None


def get_rto_code(number):
    match = re.match(r"^([A-Z]{2})(\d{1,2})", number)
    if not match:
        return None
    return match.group(1) + match.group(2).zfill(2)


def find_value(data, accepted_names):
    names = {name.lower() for name in accepted_names}
    if isinstance(data, dict):
        # Check direct keys first.
        for key, value in data.items():
            if str(key).lower() in names and value not in (None, "", [], {}):
                return value
        # Then search nested objects.
        for value in data.values():
            found = find_value(value, names)
            if found not in (None, "", [], {}):
                return found
    elif isinstance(data, list):
        for item in data:
            found = find_value(item, names)
            if found not in (None, "", [], {}):
                return found
    return None


def clean_display(value):
    if value is None:
        return "Not available from this source"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    result = str(value).strip()
    if not result or result.lower() in {
        "not applicable", "not available", "null", "none", "0", "n/a"
    }:
        return "Not available from this source"
    return result


def get_rto(number):
    # Bharat Series has no normal state RTO prefix.
    if number[2:4] == "BH":
        return {
            "state": "Bharat Series",
            "code": "BH",
            "office": "Bharat Series",
            "source": "Registration number format",
        }

    code = get_rto_code(number)
    if not code:
        return {
            "state": "Unknown",
            "code": "Unknown",
            "office": "Could not identify RTO code",
            "source": "No lookup",
        }

    # First try the live directory endpoint.
    try:
        response = requests.get(
            RTO_API.rstrip("/") + "/" + code,
            headers={"User-Agent": "Wheel47/7.0"},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()

        state = find_value(payload, ["state", "state_name", "stateName"])
        office = find_value(
            payload,
            ["office", "office_name", "rto_name", "rtoName", "location", "district", "city"],
        )

        if office:
            return {
                "state": clean_display(state or STATE_NAMES.get(number[:2], "India")),
                "code": code,
                "office": clean_display(office),
                "source": "Live online RTO directory",
            }
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Live RTO directory unavailable for %s: %s", code, exc)

    # Kerala-only backup directory. It is clearly labelled as a backup.
    if code in KERALA_RTO:
        return {
            "state": "Kerala",
            "code": code,
            "office": KERALA_RTO[code],
            "source": "Kerala RTO backup directory (live source unavailable)",
        }

    return {
        "state": STATE_NAMES.get(number[:2], "Unknown state code"),
        "code": code,
        "office": "Not available from the RTO directory",
        "source": "State-code identification only",
    }


# --------------------------- VIN -----------------------------

def decode_vin(vin):
    url = f"{VIN_API}/{vin}"
    response = requests.get(url, params={"format": "json"}, timeout=15)
    response.raise_for_status()
    results = response.json().get("Results") or []
    if not results:
        return None

    data = results[0]
    # Do not present a blank/error-only response as a successful decode.
    if not any(data.get(key) for key in ("Make", "Model", "ModelYear", "Manufacturer")):
        return None
    return data


# ------------------------- TELEGRAM UI -----------------------

def official_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🔎 RC Status – Parivahan",
            url="https://parivahan.gov.in/rcdlstatus/?pur_cd=101"
        )],
        [InlineKeyboardButton(
            "🚨 Challan Check – eChallan",
            url="https://echallan.parivahan.gov.in/"
        )],
        [InlineKeyboardButton(
            "📱 Parivahan Official Website",
            url="https://parivahan.gov.in/"
        )],
        [InlineKeyboardButton(
            "🪪 mParivahan",
            url="https://mparivahan.parivahan.gov.in/"
        )],
    ])


WELCOME = (
    "🚘 Welcome to WHEEL47 V7 – Free Auto Fetch\n\n"
    "Send an Indian vehicle registration number.\n"
    "Example: KL02CC3490\n\n"
    "Or send a compatible 17-character VIN.\n"
    "Example: 1HGCM82633A004352\n\n"
    "Free features:\n"
    "✅ Online RTO directory lookup\n"
    "✅ State and registration format detection\n"
    "✅ VIN decoding where supported\n"
    "✅ Official RC and challan links\n\n"
    "Note: Free public lookup does not provide private Indian RC records."
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(WELCOME)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "Send a registration number, e.g. KL07AB1234, "
            "or a compatible 17-character VIN.\n\n"
            "/start – Welcome\n"
            "/help – Help\n"
            "/about – Data-source explanation"
        )


async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "WHEEL47 V7 uses a public RTO directory for state/RTO identification "
            "and NHTSA vPIC for compatible VIN decoding.\n\n"
            "It does not claim to retrieve Indian owner details, private RC "
            "records, insurance records, fitness, PUCC or challans from a "
            "registration number. Use the official Parivahan/eChallan links "
            "for those checks."
        )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    user = update.effective_user
    if not message or not message.text or not user:
        return

    number = clean_input(message.text)

    is_vin = is_valid_vin(number)
    reg_type = registration_type(number)

    if not is_vin and not reg_type:
        await message.reply_text(
            "❌ I couldn't recognize that input.\n\n"
            "Vehicle number example: KL07AB1234\n"
            "VIN example: 1HGCM82633A004352"
        )
        return

    if not check_limit(user.id):
        await message.reply_text(
            f"Daily free lookup limit reached ({DAILY_LIMIT} checks per UTC day). "
            "Please try again tomorrow."
        )
        return

    status_message = await message.reply_text("🌐 Checking available public sources…")

    # VIN path
    if is_vin:
        try:
            data = await asyncio.to_thread(decode_vin, number)
            if not data:
                await status_message.edit_text(
                    "⚠️ No usable VIN decode was returned.\n"
                    "Some Indian and non-US VINs may not be supported by NHTSA vPIC."
                )
                return

            report = (
                "🚘 WHEEL47 V7 – VIN REPORT\n"
                "━━━━━━━━━━━━━━━━━━\n\n"
                f"VIN: {number}\n"
                f"Manufacturer: {clean_display(data.get('Manufacturer'))}\n"
                f"Make: {clean_display(data.get('Make'))}\n"
                f"Model: {clean_display(data.get('Model'))}\n"
                f"Model year: {clean_display(data.get('ModelYear'))}\n"
                f"Fuel: {clean_display(data.get('FuelTypePrimary'))}\n"
                f"Engine displacement: {clean_display(data.get('DisplacementL'))} L\n"
                f"Body type: {clean_display(data.get('BodyClass'))}\n"
                f"Vehicle type: {clean_display(data.get('VehicleType'))}\n"
                f"Plant country: {clean_display(data.get('PlantCountry'))}\n\n"
                "Source: NHTSA vPIC VIN decoder\n"
                f"Fetched: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n\n"
                "⚠️ VIN decode is not an Indian RC ownership or registration verification."
            )
            await status_message.edit_text(report)
        except requests.RequestException:
            logger.exception("VIN lookup request failed")
            await status_message.edit_text(
                "⚠️ VIN source is temporarily unavailable. Please try again later."
            )
        except Exception:
            logger.exception("Unexpected VIN lookup error")
            await status_message.edit_text(
                "⚠️ Could not complete VIN lookup. Please try again later."
            )
        return

    # Indian registration-number path
    try:
        rto = await asyncio.to_thread(get_rto, number)
        fetched = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        report = (
            "🚘 WHEEL47 V7 – VEHICLE REPORT\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            f"Registration number: {number}\n\n"
            "📍 REGISTRATION IDENTIFICATION\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"State: {rto['state']}\n"
            f"RTO code: {rto['code']}\n"
            f"RTO office: {rto['office']}\n\n"
            "📋 VEHICLE / RC DETAILS\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Manufacturer: Not available from free public lookup\n"
            "Model: Not available from free public lookup\n"
            "Fuel: Not available from free public lookup\n"
            "Vehicle class: Not available from free public lookup\n"
            "Registration date: Not available from free public lookup\n\n"
            "🛡️ DOCUMENT STATUS\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Insurance: Verify through official RC service\n"
            "Fitness: Verify through official RC service\n"
            "PUCC: Verify through official service\n"
            "Challan: Check official eChallan portal\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"RTO source: {rto['source']}\n"
            f"Fetched: {fetched}\n\n"
            "⚠️ This is an RTO directory lookup, NOT an official RC verification. "
            "No owner or vehicle details have been guessed."
        )
        await status_message.edit_text(report, reply_markup=official_buttons())
    except Exception:
        logger.exception("Registration lookup failed")
        await status_message.edit_text(
            "⚠️ Could not complete the lookup right now. Please try again later.",
            reply_markup=official_buttons(),
        )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Telegram update failed: %s", context.error, exc_info=context.error)


def main():
    init_db()

    # Render health-check web server.
    threading.Thread(target=run_web, daemon=True, name="wheel47-health").start()

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.add_error_handler(error_handler)

    logger.info("Wheel47 V7 starting; polling mode enabled.")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
