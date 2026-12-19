import os
import re
import asyncio
import logging
import sqlite3
import threading
from datetime import datetime, timezone
from urllib.parse import quote

import requests
from flask import Flask, jsonify

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# =====================================================
# WHEEL47 V6 CONFIGURATION
# =====================================================

TOKEN = os.getenv("TOKEN")
PORT = int(os.getenv("PORT", "10000"))

RTO_API = os.getenv(
    "RTO_API",
    "https://rto-directory-api.vercel.app/v1/rto/lookup/"
)

VIN_API = (
    "https://vpic.nhtsa.dot.gov/api/vehicles/"
    "DecodeVinValuesExtended"
)

DATABASE = os.getenv("DATABASE", "wheel47.db")

DAILY_LIMIT = 20
TIMEOUT = 15

if not TOKEN:
    raise RuntimeError("TOKEN missing in Render environment")

# =====================================================
# LOGGING
# =====================================================

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("Wheel47V6")

# =====================================================
# WEB SERVER
# =====================================================

web = Flask(__name__)


@web.route("/")
def home():
    return "Wheel47 V6 is running!"


@web.route("/health")
def health():
    return jsonify({
        "status": "online",
        "bot": "Wheel47",
        "version": "6",
        "time": datetime.now(timezone.utc).isoformat()
    })


def run_web():
    web.run(
        host="0.0.0.0",
        port=PORT,
        threaded=True,
        use_reloader=False
    )


# =====================================================
# SQLITE DATABASE
# =====================================================

def init_database():

    with sqlite3.connect(DATABASE, timeout=20) as db:

        db.execute("""
            CREATE TABLE IF NOT EXISTS usage (
                user_id INTEGER NOT NULL,
                usage_date TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, usage_date)
            )
        """)

        db.commit()


def check_limit(user_id):

    today = datetime.now(timezone.utc).date().isoformat()

    try:

        with sqlite3.connect(DATABASE, timeout=20) as db:

            db.execute("BEGIN IMMEDIATE")

            row = db.execute(
                """
                SELECT count FROM usage
                WHERE user_id = ? AND usage_date = ?
                """,
                (user_id, today)
            ).fetchone()

            count = row[0] if row else 0

            if count >= DAILY_LIMIT:
                db.rollback()
                return False

            db.execute(
                """
                INSERT INTO usage (user_id, usage_date, count)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, usage_date)
                DO UPDATE SET count = count + 1
                """,
                (user_id, today)
            )

            db.commit()

            return True

    except sqlite3.Error as error:

        logger.error("Database error: %s", error)

        # Fail closed: do not allow unlimited lookups
        return False


# =====================================================
# GENERAL HELPERS
# =====================================================

def clean(value):

    return re.sub(
        r"[^A-Z0-9]",
        "",
        str(value).upper().strip()
    )


def display(value):

    if value is None:
        return "Not available"

    value = str(value).strip()

    if value.lower() in (
        "",
        "none",
        "null",
        "not applicable",
        "not available",
        "n/a"
    ):
        return "Not available"

    return value


def find_value(data, names):

    names = {x.lower() for x in names}

    if isinstance(data, dict):

        for key, value in data.items():

            if (
                key.lower() in names
                and value not in (None, "", [], {})
            ):
                return value

        for value in data.values():

            result = find_value(value, names)

            if result not in (None, "", [], {}):
                return result

    elif isinstance(data, list):

        for item in data:

            result = find_value(item, names)

            if result not in (None, "", [], {}):
                return result

    return None


def fetched_time():

    return datetime.now(timezone.utc).strftime(
        "%d-%m-%Y %H:%M UTC"
    )


# =====================================================
# VEHICLE NUMBER VALIDATION
# =====================================================

def valid_number(number):

    # Bharat Series
    if re.fullmatch(
        r"\d{2}BH\d{4}[A-Z]{1,2}",
        number
    ):
        return "BH"

    # Normal Indian registration
    if re.fullmatch(
        r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}",
        number
    ):
        return "STANDARD"

    return None


def get_rto_code(number):

    if number[2:4] == "BH":
        return "BH"

    match = re.match(r"(\d{1,2})", number[2:])

    if not match:
        return None

    return number[:2] + match.group(1).zfill(2)


# =====================================================
# LIVE ONLINE RTO LOOKUP
# =====================================================

def get_rto(number):

    code = get_rto_code(number)

    if not code:
        return None

    if code == "BH":

        return {
            "state": "Bharat Series",
            "office": "Central Bharat Series registration",
            "code": "BH",
            "source": "Registration format"
        }

    try:

        url = RTO_API.rstrip("/") + "/" + quote(code)

        response = requests.get(
            url,
            timeout=TIMEOUT,
            headers={
                "User-Agent": "Wheel47/6.0"
            }
        )

        response.raise_for_status()

        data = response.json()

        # Avoid accepting an API error as a successful lookup
        if isinstance(data, dict) and data.get("error"):
            return None

        state = find_value(
            data,
            [
                "state",
                "state_name",
                "statename"
            ]
        )

        office = find_value(
            data,
            [
                "office",
                "office_name",
                "rto_name",
                "name",
                "location",
                "district",
                "city"
            ]
        )

        if not office:
            return None

        return {
            "state": display(state),
            "office": display(office),
            "code": code,
            "source": "Live online RTO directory"
        }

    except requests.RequestException as error:

        logger.warning("RTO connection error: %s", error)

    except (ValueError, TypeError) as error:

        logger.warning("RTO data error: %s", error)

    return None


# =====================================================
# FREE VIN DECODER
# =====================================================

def decode_vin(vin):

    try:

        response = requests.get(
            f"{VIN_API}/{quote(vin)}",
            params={"format": "json"},
            timeout=TIMEOUT,
            headers={
                "User-Agent": "Wheel47/6.0"
            }
        )

        response.raise_for_status()

        results = response.json().get("Results", [])

        if not results:
            return None

        data = results[0]

        if data.get("ErrorCode") == "1":
            return None

        return {
            "manufacturer": data.get("Manufacturer"),
            "make": data.get("Make"),
            "model": data.get("Model"),
            "year": data.get("ModelYear"),
            "fuel": data.get("FuelTypePrimary"),
            "engine": data.get("DisplacementL"),
            "body": data.get("BodyClass"),
            "vehicle_type": data.get("VehicleType"),
            "country": data.get("PlantCountry"),
            "source": "NHTSA vPIC"
        }

    except requests.RequestException as error:

        logger.warning("VIN API connection error: %s", error)

    except (ValueError, TypeError, KeyError) as error:

        logger.warning("VIN decode error: %s", error)

    return None


# =====================================================
# TELEGRAM BUTTONS
# =====================================================

def buttons():

    return InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "🔎 RC Status - Parivahan",
                url="https://parivahan.gov.in/rcdlstatus/?pur_cd=101"
            )
        ],

        [
            InlineKeyboardButton(
                "🚨 Challan Check",
                url="https://echallan.parivahan.gov.in/"
            )
        ],

        [
            InlineKeyboardButton(
                "📱 Parivahan Official",
                url="https://parivahan.gov.in/"
            )
        ],

        [
            InlineKeyboardButton(
                "🔍 VIN Decoder",
                url="https://vpic.nhtsa.dot.gov/decoder/"
            )
        ]

    ])


# =====================================================
# VEHICLE REPORT
# =====================================================

def vehicle_report(number, rto):

    if rto:

        state = rto["state"]
        office = rto["office"]
        code = rto["code"]
        source = rto["source"]

    else:

        state = "Not verified online"
        office = "Not available"
        code = get_rto_code(number) or "Not available"
        source = "RTO directory unavailable"

    return (
        "🚘 WHEEL47 - VEHICLE REPORT V6\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"Registration Number: {number}\n\n"

        "📍 REGISTRATION INFORMATION\n"
        "━━━━━━━━━━━━━━━━━━\n"

        f"State: {state}\n"
        f"RTO Code: {code}\n"
        f"RTO Office: {office}\n\n"

        "📋 VEHICLE DETAILS\n"
        "━━━━━━━━━━━━━━━━━━\n"

        "Manufacturer: Not available\n"
        "Model: Not available\n"
        "Fuel: Not available\n"
        "Vehicle Class: Not available\n"
        "Registration Date: Not available\n\n"

        "🛡️ DOCUMENT DETAILS\n"
        "━━━━━━━━━━━━━━━━━━\n"

        "Insurance: Verify officially\n"
        "Fitness: Verify officially\n"
        "PUCC: Verify officially\n"
        "Challan: Verify officially\n\n"

        "━━━━━━━━━━━━━━━━━━\n"

        f"RTO Source: {source}\n"
        f"Fetched: {fetched_time()}\n\n"

        "⚠️ RTO lookup is not official RC verification."
    )


# =====================================================
# VIN REPORT
# =====================================================

def vin_report(vin, data):

    return (
        "🚘 WHEEL47 - VIN REPORT V6\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"VIN: {vin}\n\n"

        f"Manufacturer: {display(data['manufacturer'])}\n"
        f"Company: {display(data['make'])}\n"
        f"Model: {display(data['model'])}\n"
        f"Year: {display(data['year'])}\n"
        f"Fuel: {display(data['fuel'])}\n"
        f"Engine: {display(data['engine'])} L\n"
        f"Body Type: {display(data['body'])}\n"
        f"Vehicle Type: {display(data['vehicle_type'])}\n"
        f"Made In: {display(data['country'])}\n\n"

        "━━━━━━━━━━━━━━━━━━\n"

        f"Source: {data['source']}\n"
        f"Fetched: {fetched_time()}\n\n"

        "Note: NHTSA data primarily covers vehicles "
        "intended for the US market. Indian VIN coverage "
        "may be incomplete."
    )


# =====================================================
# START COMMAND
# =====================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(

        "🚘 WELCOME TO WHEEL47 V6\n\n"

        "Free online vehicle information assistant.\n\n"

        "Send vehicle registration number:\n"
        "Example: KL02CC3490\n\n"

        "Or send 17-character VIN:\n"
        "Example: 1HGCM82633A004352\n\n"

        "FEATURES\n"
        "✅ Live RTO directory lookup\n"
        "✅ Free VIN decoder\n"
        "✅ Official RC verification\n"
        "✅ Challan verification\n"
        "✅ Persistent daily usage limit\n\n"

        "Note: Private Indian RC information "
        "requires authorized verification."
    )


# =====================================================
# HELP COMMAND
# =====================================================

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(

        "🚘 WHEEL47 HELP\n\n"

        "Send registration number:\n"
        "KL07AB1234\n\n"

        "Or send 17-character VIN.\n\n"

        "/start - Start bot\n"
        "/help - Help"
    )


# =====================================================
# MAIN MESSAGE HANDLER
# =====================================================

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.message or not update.message.text:
        return

    number = clean(update.message.text)

    user_id = update.effective_user.id

    # ---------------------------------------------
    # CHECK VIN
    # ---------------------------------------------

    if (
        len(number) == 17
        and re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", number)
    ):

        if not check_limit(user_id):

            await update.message.reply_text(
                "⚠️ Daily limit reached.\n"
                "Please try again tomorrow."
            )

            return

        message = await update.message.reply_text(
            "🔍 Fetching VIN information online..."
        )

        data = await asyncio.to_thread(
            decode_vin,
            number
        )

        if not data:

            await message.edit_text(
                "❌ VIN information unavailable.\n\n"
                "Check the VIN or try another source."
            )

            return

        await message.edit_text(
            vin_report(number, data)
        )

        return

    # ---------------------------------------------
    # CHECK REGISTRATION NUMBER
    # ---------------------------------------------

    vehicle_type = valid_number(number)

    if vehicle_type:

        if not check_limit(user_id):

            await update.message.reply_text(
                "⚠️ Daily limit reached.\n"
                "Please try again tomorrow."
            )

            return

        message = await update.message.reply_text(
            "🌐 Fetching live RTO information..."
        )

        rto = await asyncio.to_thread(
            get_rto,
            number
        )

        report = vehicle_report(number, rto)

        await message.edit_text(
            report,
            reply_markup=buttons()
        )

        return

    # ---------------------------------------------
    # INVALID INPUT
    # ---------------------------------------------

    await update.message.reply_text(

        "❌ Invalid vehicle number.\n\n"

        "Example:\n"
        "KL07AB1234\n\n"

        "Or send a 17-character VIN."
    )


# =====================================================
# ERROR HANDLER
# =====================================================

async def error_handler(update, context):

    logger.error(
        "Telegram error: %s",
        context.error,
        exc_info=context.error
    )


# =====================================================
# MAIN
# =====================================================

def main():

    init_database()

    threading.Thread(
        target=run_web,
        daemon=True
    ).start()

    application = (
        Application.builder()
        .token(TOKEN)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("help", help_command)
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle
        )
    )

    application.add_error_handler(error_handler)

    logger.info("Wheel47 V6 started successfully")

    application.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
