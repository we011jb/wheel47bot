
import os
import re
import time
import asyncio
import logging
import threading
from datetime import datetime, timezone
from collections import defaultdict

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
# CONFIGURATION
# =====================================================

TOKEN = os.getenv("TOKEN")

PORT = int(os.getenv("PORT", "10000"))

# Free online RTO directory.
# Third-party service; not an official RC verification API.
RTO_API = os.getenv(
    "RTO_API",
    "https://rto-directory-api.vercel.app/v1/rto/lookup/"
)

# Free NHTSA VIN decoder
VIN_API = (
    "https://vpic.nhtsa.dot.gov/api/vehicles/"
    "DecodeVinValues"
)

REQUEST_TIMEOUT = 15
DAILY_LIMIT = 20

if not TOKEN:
    raise RuntimeError("TOKEN environment variable is missing")

# =====================================================
# LOGGING
# =====================================================

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("Wheel47")

# =====================================================
# FLASK WEB SERVER
# =====================================================

app_web = Flask(__name__)


@app_web.route("/")
def home():
    return "Wheel47 Bot is running!"


@app_web.route("/health")
def health():
    return jsonify({
        "status": "online",
        "bot": "Wheel47",
        "time": datetime.now(timezone.utc).isoformat(),
    })


def run_web():
    app_web.run(
        host="0.0.0.0",
        port=PORT,
        use_reloader=False,
        threaded=True,
    )


# =====================================================
# USAGE LIMIT
# =====================================================

usage = defaultdict(int)
usage_lock = threading.Lock()


def check_limit(user_id):

    today = datetime.now(timezone.utc).date().isoformat()
    key = f"{user_id}:{today}"

    with usage_lock:

        if usage[key] >= DAILY_LIMIT:
            return False

        usage[key] += 1

        return True


# =====================================================
# GENERAL HELPERS
# =====================================================

def clean_number(value):

    return re.sub(
        r"[^A-Z0-9]",
        "",
        str(value).upper().strip()
    )


def find_value(data, names):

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


def display(value):

    if value in (None, "", "Not Applicable", "Not Available"):
        return "Not available"

    return str(value)


def mask_number(value):

    if not value:
        return "Not available"

    value = str(value).strip()

    return "****" + value[-4:]


# =====================================================
# VEHICLE NUMBER VALIDATION
# =====================================================

def validate_vehicle_number(number):

    # Bharat Series
    bh_pattern = r"^\d{2}BH\d{4}[A-Z]{1,2}$"

    # Standard Indian registration
    standard_pattern = (
        r"^[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}$"
    )

    if re.fullmatch(bh_pattern, number):
        return "BH"

    if re.fullmatch(standard_pattern, number):
        return "STANDARD"

    return None


# =====================================================
# LIVE RTO LOOKUP
# =====================================================

def get_rto_details(number):

    try:

        # Bharat Series has no ordinary state RTO prefix.
        if number[2:4] == "BH":
            return {
                "state": "Bharat Series",
                "rto": "Central Bharat Series registration",
                "code": "BH",
                "source": "Registration format",
            }

        # Example KL02CC3490 -> KL02
        state_code = number[:2]

        digits = re.match(r"\d+", number[2:])

        if not digits:
            return None

        rto_number = digits.group()

        # Handle one-digit RTO codes such as DL1.
        rto_number = rto_number.zfill(2)

        rto_code = state_code + rto_number

        response = requests.get(
            RTO_API + rto_code,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": "Wheel47-Vehicle-Bot/1.0"},
        )

        response.raise_for_status()

        data = response.json()

        state = find_value(
            data,
            {"state", "state_name", "stateName"}
        )

        office = find_value(
            data,
            {
                "office",
                "office_name",
                "rto_name",
                "name",
                "location",
                "district",
            }
        )

        return {
            "state": display(state),
            "rto": display(office),
            "code": rto_code,
            "source": "Live online RTO directory",
        }

    except requests.RequestException as error:

        logger.warning("RTO lookup failed: %s", error)

    except (ValueError, TypeError, KeyError) as error:

        logger.warning("RTO response error: %s", error)

    return None


# =====================================================
# FREE VIN DECODER
# =====================================================

def decode_vin(vin):

    url = f"{VIN_API}/{vin}"

    try:

        response = requests.get(
            url,
            params={"format": "json"},
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": "Wheel47/1.0"},
        )

        response.raise_for_status()

        data = response.json()

        results = data.get("Results", [])

        if not results:
            return None

        d = results[0]

        return {
            "company": d.get("Make"),
            "model": d.get("Model"),
            "year": d.get("ModelYear"),
            "fuel": d.get("FuelTypePrimary"),
            "engine": d.get("DisplacementL"),
            "body": d.get("BodyClass"),
            "country": d.get("PlantCountry"),
            "manufacturer": d.get("Manufacturer"),
            "vehicle_type": d.get("VehicleType"),
            "source": "NHTSA vPIC live API",
        }

    except requests.RequestException as error:

        logger.error("VIN API error: %s", error)

    except (ValueError, KeyError, TypeError) as error:

        logger.error("VIN decoding error: %s", error)

    return None


# =====================================================
# VIN RESPONSE
# =====================================================

def format_vin(data, vin):

    return (
        "🚘 WHEEL47 - VIN REPORT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"VIN: {vin}\n\n"

        f"Manufacturer: {display(data['manufacturer'])}\n"
        f"Company: {display(data['company'])}\n"
        f"Model: {display(data['model'])}\n"
        f"Year: {display(data['year'])}\n"
        f"Fuel: {display(data['fuel'])}\n"
        f"Engine: {display(data['engine'])} L\n"
        f"Body Type: {display(data['body'])}\n"
        f"Vehicle Type: {display(data['vehicle_type'])}\n"
        f"Made In: {display(data['country'])}\n\n"

        "━━━━━━━━━━━━━━━━━━\n"
        f"Source: {data['source']}\n"
        f"Fetched: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n\n"

        "Note: NHTSA coverage is primarily for vehicles "
        "intended for the US market. Some Indian VINs may "
        "return incomplete results."
    )


# =====================================================
# REGISTRATION RESPONSE
# =====================================================

def format_registration(number, rto):

    if rto:

        state = rto["state"]
        office = rto["rto"]
        code = rto["code"]
        source = rto["source"]

    else:

        state = "Could not verify online"
        office = "Could not verify online"
        code = "Not verified"
        source = "Online RTO lookup unavailable"

    return (
        "🚘 WHEEL47 - VEHICLE REPORT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"Registration Number: {number}\n\n"

        "📍 REGISTRATION INFORMATION\n"
        "━━━━━━━━━━━━━━━━━━\n"

        f"State: {state}\n"
        f"RTO Code: {code}\n"
        f"RTO Office: {office}\n\n"

        "📋 LIVE RC DETAILS\n"
        "━━━━━━━━━━━━━━━━━━\n"

        "Vehicle Owner: Requires official verification\n"
        "Vehicle Model: Not available\n"
        "Fuel Type: Not available\n"
        "Registration Date: Not available\n"
        "Insurance: Not available\n"
        "Fitness: Not available\n"
        "PUCC: Not available\n"
        "Challan: Check official portal\n\n"

        "━━━━━━━━━━━━━━━━━━\n"
        f"RTO source: {source}\n"
        f"Fetched: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n\n"

        "⚠️ This is an RTO directory lookup, NOT an "
        "official RC verification."
    )


# =====================================================
# OFFICIAL LINKS
# =====================================================

def official_buttons():

    keyboard = [

        [
            InlineKeyboardButton(
                "🔎 RC Status - Parivahan",
                url="https://parivahan.gov.in/rcdlstatus/"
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
                "📱 mParivahan",
                url="https://parivahan.gov.in/"
            )
        ],

        [
            InlineKeyboardButton(
                "🔍 NHTSA VIN Decoder",
                url="https://vpic.nhtsa.dot.gov/decoder/"
            )
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


# =====================================================
# START COMMAND
# =====================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = (
        "🚘 Welcome to WHEEL47 BOT!\n\n"

        "Live vehicle information assistant.\n\n"

        "Send an Indian vehicle registration number:\n"
        "Example: KL07AB1234\n\n"

        "Or send a 17-character VIN:\n"
        "Example: 1HGCM82633A004352\n\n"

        "Features:\n"
        "✅ Online RTO directory lookup\n"
        "✅ Free VIN decoding\n"
        "✅ Official RC verification links\n"
        "✅ Official challan verification\n\n"

        "Note: Private RC information is not "
        "available through this free lookup."
    )

    await update.message.reply_text(message)


# =====================================================
# HELP COMMAND
# =====================================================

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "WHEEL47 HELP\n\n"
        "1. Send vehicle number: KL07AB1234\n"
        "2. Send VIN: 17 characters\n\n"
        "Use /start to begin.\n"
        "Use /help for instructions."
    )


# =====================================================
# MAIN MESSAGE HANDLER
# =====================================================

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.message or not update.message.text:
        return

    number = clean_number(update.message.text)

    user_id = update.effective_user.id

    if len(number) == 17 and re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", number):

        if not check_limit(user_id):

            await update.message.reply_text(
                "Daily lookup limit reached. Please try again tomorrow."
            )

            return

        status = await update.message.reply_text(
            "🔍 Fetching VIN details from the internet..."
        )

        data = await asyncio.to_thread(decode_vin, number)

        if not data:

            await status.edit_text(
                "VIN information could not be retrieved.\n"
                "Please check the VIN and try again."
            )

            return

        await status.edit_text(
            format_vin(data, number)
        )

        return

    vehicle_type = validate_vehicle_number(number)

    if vehicle_type:

        if not check_limit(user_id):

            await update.message.reply_text(
                "Daily lookup limit reached. Please try again tomorrow."
            )

            return

        status = await update.message.reply_text(
            "🌐 Fetching latest RTO information..."
        )

        rto = await asyncio.to_thread(
            get_rto_details,
            number
        )

        await status.edit_text(
            format_registration(number, rto),
            reply_markup=official_buttons()
        )

        return

    await update.message.reply_text(
        "❌ Invalid input.\n\n"
        "Send a valid vehicle number.\n"
        "Example: KL07AB1234\n\n"
        "Or a 17-character VIN."
    )


# =====================================================
# ERROR HANDLER
# =====================================================

async def error_handler(update, context):

    logger.error(
        "Telegram error: %s",
        context.error,
        exc_info=context.error,
    )


# =====================================================
# START BOT
# =====================================================

def main():

    threading.Thread(
        target=run_web,
        daemon=True,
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
            handle,
        )
    )

    application.add_error_handler(error_handler)

    logger.info("Wheel47 started successfully")

    application.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
