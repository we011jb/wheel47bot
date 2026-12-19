import os
import threading
import requests
from datetime import date
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

TOKEN = os.environ.get("TOKEN")
RC_API_KEY = os.environ.get("RC_API_KEY")
RC_API_URL = os.environ.get("RC_API_URL")

app_web = Flask(__name__)
usage = {}

@app_web.route('/')
def home():
    return "Bot is running"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    app_web.run(host="0.0.0.0", port=port)

STATE = {"KL":"Kerala","TN":"Tamil Nadu","KA":"Karnataka","MH":"Maharashtra","DL":"Delhi","AP":"Andhra Pradesh","TS":"Telangana","GJ":"Gujarat","RJ":"Rajasthan","UP":"Uttar Pradesh","WB":"West Bengal","MP":"Madhya Pradesh","HR":"Haryana","PB":"Punjab","GA":"Goa","PY":"Puducherry"}

RTO = {
"KL01":"Thiruvananthapuram","KL02":"Kollam","KL03":"Pathanamthitta","KL04":"Alappuzha","KL05":"Kottayam","KL06":"Idukki","KL07":"Kochi, Ernakulam","KL08":"Thrissur","KL09":"Palakkad","KL10":"Malappuram","KL11":"Kozhikode","KL12":"Wayanad","KL13":"Kannur","KL14":"Kasaragod","KL16":"Attingal","KL17":"Muvattupuzha","KL18":"Vadakara","KL19":"Parassala","KL20":"Neyyattinkara","KL21":"Nedumangad","KL22":"Kazhakootam","KL23":"Karunagappally","KL24":"Kottarakkara","KL25":"Punalur","KL26":"Adoor","KL27":"Thiruvalla","KL28":"Mallappally","KL29":"Kayamkulam","KL30":"Chengannur","KL31":"Mavelikkara","KL32":"Cherthala","KL33":"Changanassery","KL34":"Kanjirappally","KL35":"Pala","KL36":"Vaikom","KL37":"Vandiperiyar","KL38":"Thodupuzha","KL39":"Thripunithura","KL40":"Perumbavoor","KL41":"Aluva","KL42":"North Paravur","KL43":"Mattancherry","KL44":"Kothamangalam","KL45":"Irinjalakuda","KL46":"Guruvayur","KL47":"Kodungallur","KL48":"Wadakkanchery","KL49":"Alathur","KL50":"Mannarkkad","KL51":"Ottapalam","KL52":"Pattambi","KL53":"Perinthalmanna","KL54":"Ponnani","KL55":"Tirur","KL56":"Koyilandy","KL57":"Koduvally","KL58":"Thalassery","KL59":"Thaliparamba","KL60":"Kanhangad","KL61":"Kunnathur","KL62":"Ranni","KL63":"Angamaly","KL64":"Chalakudy","KL65":"Thirurangadi","KL66":"Kuttanad","KL67":"Uzhavoor","KL68":"Devikulam","KL69":"Udumbanchola","KL70":"Chittur","KL71":"Nilambur","KL72":"Mananthavady","KL73":"Sulthan Bathery","KL74":"Kattakkada","KL76":"Nanmanda","KL77":"Perambra","KL78":"Iritty","KL79":"Vellarikundu","KL80":"Pathanapuram","KL81":"Varkala","KL82":"Kundara","KL83":"Konni","KL84":"Kondotty","KL85":"Ramanattukara","KL86":"Payyannur"
}

def mask_last4(value):
    if not value:
        return "Not available"
    text = str(value).strip()
    if len(text) <= 4:
        return "****" + text
    return "****" + text[-4:]

def find_value(data, names):
    # Search inside API answer, different providers use different names
    if isinstance(data, dict):
        for key, value in data.items():
            if key.lower() in names and value:
                return value
        for value in data.values():
            result = find_value(value, names)
            if result:
                return result
    if isinstance(data, list):
        for item in data:
            result = find_value(item, names)
            if result:
                return result
    return None

def check_limit(user_id):
    today = str(date.today())
    key = f"{user_id}-{today}"
    count = usage.get(key, 0)
    if count >= 5:
        return False
    usage[key] = count + 1
    return True

def get_paid_details(number):
    if not RC_API_KEY or not RC_API_URL:
        return None
    headers = {
        "Authorization": f"Bearer {RC_API_KEY}",
        "x-api-key": RC_API_KEY,
        "Content-Type": "application/json"
    }
    payload = {"id_number": number, "vehicle_number": number, "reg_no": number}
    try:
        r = requests.post(RC_API_URL, json=payload, headers=headers, timeout=20)
        if r.status_code != 200:
            return f"API error: {r.status_code}. Check API key, balance, and API URL."
        data = r.json()
    except Exception as e:
        return "API connection failed. Try again later."

    model = find_value(data, ["maker_model","model","vehicle_model","maker"])
    fuel = find_value(data, ["fuel_type","fuel","fueltype"])
    reg_date = find_value(data, ["registration_date","reg_date","registered_date"])
    insurance = find_value(data, ["insurance_upto","insurance_expiry","insurance_valid_upto","insurance_date"])
    fitness = find_value(data, ["fitness_upto","fitness_expiry","fit_upto"])
    chassis = find_value(data, ["chassis_number","chassis_no","chassis"])
    engine = find_value(data, ["engine_number","engine_no","engine"])
    vehicle_class = find_value(data, ["vehicle_class","class","vehicle_category"])

    return (
        "\nPaid API Details:\n"
        f"Model: {model or 'Not available'}\n"
        f"Vehicle Class: {vehicle_class or 'Not available'}\n"
        f"Fuel: {fuel or 'Not available'}\n"
        f"Registration Date: {reg_date or 'Not available'}\n"
        f"Insurance Expiry: {insurance or 'Not available'}\n"
        f"Fitness Expiry: {fitness or 'Not available'}\n"
        f"Chassis Number: {mask_last4(chassis)}\n"
        f"Engine Number: {mask_last4(engine)}\n"
    )

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Welcome to Wheel47 Bot\n\n"
        "Send vehicle number\nExample: KL02CC3490\n\n"
        "Or send VIN / Chassis number (17 letters/numbers)"
    )

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().upper().replace(" ", "").replace("-", "")
    user_id = update.effective_user.id

    if len(text) == 17:
        url = f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{text}?format=json"
        try:
            d = requests.get(url, timeout=10).json()['Results'][0]
            reply = (
                "VIN / Chassis Decode\n\n"
                f"Company: {d.get('Make') or 'Not found'}\n"
                f"Model: {d.get('Model') or 'Not found'}\n"
                f"Year: {d.get('ModelYear') or 'Not found'}\n"
                f"Fuel: {d.get('FuelTypePrimary') or 'Not found'}\n"
                f"Engine: {d.get('DisplacementL') or '-'} L\n"
                f"Body Type: {d.get('BodyClass') or 'Not found'}\n"
                f"Made In: {d.get('PlantCountry') or 'Not found'}"
            )
        except:
            reply = "VIN not found. Check number again."
        await update.message.reply_text(reply)
        return

    if len(text) >= 6:
        await update.message.reply_text("Checking details, please wait...")
        state = STATE.get(text[:2], "India")
        place = RTO.get(text[:4], "Check official site for RTO place")

        reply = (
            f"Vehicle Number: {text}\n\n"
            f"State: {state} ({text[:2]})\n"
            f"RTO Code: {text[:4]}\n"
            f"RTO Place: {place}\n"
        )

        if RC_API_KEY and RC_API_URL:
            if check_limit(user_id):
                paid = get_paid_details(text)
                if paid:
                    reply += paid
            else:
                reply += "\nDaily limit finished. 5 paid checks per day only.\n"
        else:
            reply += "\nPaid API not connected yet.\nUse official buttons below.\n"

        keyboard = [
            [InlineKeyboardButton("RC / Masked Chassis Check", url="https://parivahan.gov.in/rcdlstatus/?pur_cd=101")],
            [InlineKeyboardButton("Challan Check", url="https://echallan.parivahan.gov.in/")],
            [InlineKeyboardButton("Parivahan Official Site", url="https://parivahan.gov.in/")]
        ]
        await update.message.reply_text(reply, reply_markup=InlineKeyboardMarkup(keyboard))
        return

    await update.message.reply_text("Please send correct vehicle number. Example: KL07AB1234")

if __name__ == "__main__":
    threading.Thread(target=run_web).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT, handle))
    print("Bot is running...")
    app.run_polling()
