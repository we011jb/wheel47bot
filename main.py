import os, re, asyncio, logging, threading
from datetime import datetime, timezone
from collections import defaultdict
import requests
from flask import Flask, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

TOKEN = os.getenv("TOKEN")
PORT = int(os.getenv("PORT", "10000"))
RC_API_KEY = os.getenv("RC_API_KEY")
RC_API_URL = os.getenv("RC_API_URL")
RTO_API = os.getenv("RTO_API", "https://rto-directory-api.vercel.app/v1/rto/lookup/")
VIN_API = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues"
DAILY_LIMIT = 20

if not TOKEN:
    raise RuntimeError("TOKEN missing in Render")

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger("Wheel47V5")

app_web = Flask(__name__)

@app_web.route("/")
def home():
    return "Wheel47 Bot Version 5 is running!"

@app_web.route("/health")
def health():
    return jsonify({"status":"online","version":"5","time":datetime.now(timezone.utc).isoformat()})

def run_web():
    app_web.run(host="0.0.0.0", port=PORT, use_reloader=False, threaded=True)

usage = defaultdict(int)
lock = threading.Lock()

def check_limit(user_id):
    key = f"{user_id}:{datetime.now(timezone.utc).date()}"
    with lock:
        if usage[key] >= DAILY_LIMIT:
            return False
        usage[key] += 1
        return True

STATE = {"KL":"Kerala","TN":"Tamil Nadu","KA":"Karnataka","MH":"Maharashtra","DL":"Delhi","AP":"Andhra Pradesh","TS":"Telangana","GJ":"Gujarat","RJ":"Rajasthan","UP":"Uttar Pradesh","WB":"West Bengal","MP":"Madhya Pradesh","HR":"Haryana","PB":"Punjab","GA":"Goa","PY":"Puducherry","OD":"Odisha","AS":"Assam","BR":"Bihar","JH":"Jharkhand","UK":"Uttarakhand","HP":"Himachal Pradesh","JK":"Jammu and Kashmir","CG":"Chhattisgarh"}

KERALA_RTO = {"KL01":"Thiruvananthapuram","KL02":"Kollam","KL03":"Pathanamthitta","KL04":"Alappuzha","KL05":"Kottayam","KL06":"Idukki","KL07":"Kochi, Ernakulam","KL08":"Thrissur","KL09":"Palakkad","KL10":"Malappuram","KL11":"Kozhikode","KL12":"Wayanad","KL13":"Kannur","KL14":"Kasaragod","KL16":"Attingal","KL17":"Muvattupuzha","KL18":"Vadakara","KL19":"Parassala","KL20":"Neyyattinkara","KL21":"Nedumangad","KL22":"Kazhakootam","KL23":"Karunagappally","KL24":"Kottarakkara","KL25":"Punalur","KL26":"Adoor","KL27":"Thiruvalla","KL28":"Mallappally","KL29":"Kayamkulam","KL30":"Chengannur","KL31":"Mavelikkara","KL32":"Cherthala","KL33":"Changanassery","KL34":"Kanjirappally","KL35":"Pala","KL36":"Vaikom","KL37":"Vandiperiyar","KL38":"Thodupuzha","KL39":"Thripunithura","KL40":"Perumbavoor","KL41":"Aluva","KL42":"North Paravur","KL43":"Mattancherry","KL44":"Kothamangalam","KL45":"Irinjalakuda","KL46":"Guruvayur","KL47":"Kodungallur","KL48":"Wadakkanchery","KL49":"Alathur","KL50":"Mannarkkad","KL51":"Ottapalam","KL52":"Pattambi","KL53":"Perinthalmanna","KL54":"Ponnani","KL55":"Tirur","KL56":"Koyilandy","KL57":"Koduvally","KL58":"Thalassery","KL59":"Thaliparamba","KL60":"Kanhangad","KL61":"Kunnathur","KL62":"Ranni","KL63":"Angamaly","KL64":"Chalakudy","KL65":"Thirurangadi","KL66":"Kuttanad","KL67":"Uzhavoor","KL68":"Devikulam","KL69":"Udumbanchola","KL70":"Chittur","KL71":"Nilambur","KL72":"Mananthavady","KL73":"Sulthan Bathery","KL74":"Kattakkada","KL76":"Nanmanda","KL77":"Perambra","KL78":"Iritty","KL79":"Vellarikundu","KL80":"Pathanapuram","KL81":"Varkala","KL82":"Kundara","KL83":"Konni","KL84":"Kondotty","KL85":"Ramanattukara","KL86":"Payyannur"}

def clean(v):
    return re.sub(r"[^A-Z0-9]", "", str(v).upper().strip())

def display(v):
    return "Not available" if v in (None,"","Not Applicable","Not Available") else str(v)

def mask(v):
    return "Not available" if not v else "****" + str(v).strip()[-4:]

def find_value(data, names):
    names = {n.lower() for n in names}
    if isinstance(data, dict):
        for k, v in data.items():
            if k.lower() in names and v not in (None,"",[],{}):
                return v
        for v in data.values():
            r = find_value(v, names)
            if r not in (None,"",[],{}):
                return r
    elif isinstance(data, list):
        for item in data:
            r = find_value(item, names)
            if r not in (None,"",[],{}):
                return r
    return None

def valid_number(n):
    if re.fullmatch(r"\d{2}BH\d{4}[A-Z]{1,2}", n):
        return "BH"
    if re.fullmatch(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}", n):
        return "STANDARD"
    return None

def rto_code_of(n):
    m = re.match(r"\d+", n[2:])
    return n[:2] + m.group().zfill(2) if m else n[:4]

def get_rto(n):
    if n[2:4] == "BH":
        return {"state":"Bharat Series","office":"Central Bharat Series","code":"BH","source":"Number format"}
    code = rto_code_of(n)
    # Online try first
    try:
        r = requests.get(RTO_API + code, timeout=12, headers={"User-Agent":"Wheel47/5.0"})
        if r.ok:
            data = r.json()
            state = find_value(data, ["state","state_name","stateName"])
            office = find_value(data, ["office","office_name","rto_name","name","location","district","city"])
            if office:
                return {"state":display(state or STATE.get(n[:2])),"office":display(office),"code":code,"source":"Live online RTO directory"}
    except Exception as e:
        logger.warning("RTO API failed: %s", e)
    # Backup list
    if code in KERALA_RTO:
        return {"state":"Kerala","office":KERALA_RTO[code],"code":code,"source":"Backup Kerala RTO list"}
    return {"state":STATE.get(n[:2],"India"),"office":"Check official site","code":code,"source":"State code backup"}

def get_paid(n):
    if not RC_API_KEY or not RC_API_URL:
        return None
    try:
        headers = {"Authorization":f"Bearer {RC_API_KEY}","x-api-key":RC_API_KEY,"Content-Type":"application/json"}
        payload = {"id_number":n,"vehicle_number":n,"reg_no":n}
        r = requests.post(RC_API_URL, json=payload, headers=headers, timeout=20)
        if not r.ok:
            return f"\nPaid API error: {r.status_code}\nCheck balance and API key.\n"
        d = r.json()
        return (
            "\n📋 PAID API DETAILS\n━━━━━━━━━━━━━━━━━━\n"
            f"Model: {display(find_value(d,['maker_model','model','vehicle_model','maker']))}\n"
            f"Vehicle Class: {display(find_value(d,['vehicle_class','class','vehicle_category']))}\n"
            f"Fuel: {display(find_value(d,['fuel_type','fuel']))}\n"
            f"Registration Date: {display(find_value(d,['registration_date','reg_date']))}\n"
            f"Insurance Expiry: {display(find_value(d,['insurance_upto','insurance_expiry','insurance_valid_upto']))}\n"
            f"Fitness Expiry: {display(find_value(d,['fitness_upto','fitness_expiry']))}\n"
            f"PUCC Expiry: {display(find_value(d,['pucc_upto','puc_upto','pucc_expiry']))}\n"
            f"Chassis Number: {mask(find_value(d,['chassis_number','chassis_no','chassis']))}\n"
            f"Engine Number: {mask(find_value(d,['engine_number','engine_no','engine']))}\n"
        )
    except Exception as e:
        logger.warning("Paid API failed: %s", e)
        return "\nPaid API connection failed.\n"

def decode_vin(vin):
    try:
        r = requests.get(f"{VIN_API}/{vin}", params={"format":"json"}, timeout=15)
        r.raise_for_status()
        d = r.json().get("Results",[{}])[0]
        return d
    except Exception as e:
        logger.warning("VIN failed: %s", e)
        return None

def buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔎 RC Status - Parivahan", url="https://parivahan.gov.in/rcdlstatus/?pur_cd=101")],
        [InlineKeyboardButton("🚨 Challan Check", url="https://echallan.parivahan.gov.in/")],
        [InlineKeyboardButton("📱 Parivahan Official", url="https://parivahan.gov.in/")],
    ])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🚘 Welcome to WHEEL47 BOT Version 5\n\n"
        "Send vehicle number:\nExample: KL02CC3490\n\n"
        "Or send VIN (17 characters):\nExample: 1HGCM82633A004352\n\n"
        "✅ Online RTO lookup\n✅ Kerala backup RTO list\n"
        "✅ VIN decode\n✅ Official RC and Challan buttons\n"
        "✅ Paid API ready"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Send vehicle number like KL07AB1234\nOr send 17 character VIN.\n\n/start - Start bot\n/help - Help")

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    n = clean(update.message.text)
    if not check_limit(update.effective_user.id):
        await update.message.reply_text("Daily limit finished. Try tomorrow.")
        return

    # VIN
    if len(n) == 17 and re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", n):
        msg = await update.message.reply_text("🔍 Fetching VIN details...")
        d = await asyncio.to_thread(decode_vin, n)
        if not d:
            await msg.edit_text("VIN not found. Check number again.")
            return
        await msg.edit_text(
            "🚘 WHEEL47 - VIN REPORT\n━━━━━━━━━━━━━━━━━━\n\n"
            f"VIN: {n}\n\n"
            f"Manufacturer: {display(d.get('Manufacturer'))}\n"
            f"Company: {display(d.get('Make'))}\n"
            f"Model: {display(d.get('Model'))}\n"
            f"Year: {display(d.get('ModelYear'))}\n"
            f"Fuel: {display(d.get('FuelTypePrimary'))}\n"
            f"Engine: {display(d.get('DisplacementL'))} L\n"
            f"Body Type: {display(d.get('BodyClass'))}\n"
            f"Vehicle Type: {display(d.get('VehicleType'))}\n"
            f"Made In: {display(d.get('PlantCountry'))}\n\n"
            "Source: NHTSA vPIC live API\n"
            "Note: Some Indian VINs may give incomplete result."
        )
        return

    # Vehicle number
    if valid_number(n):
        msg = await update.message.reply_text("🌐 Fetching vehicle details...")
        rto = await asyncio.to_thread(get_rto, n)
        paid = await asyncio.to_thread(get_paid, n)
        text = (
            "🚘 WHEEL47 - VEHICLE REPORT V5\n━━━━━━━━━━━━━━━━━━\n\n"
            f"Registration Number: {n}\n\n"
            "📍 REGISTRATION INFORMATION\n━━━━━━━━━━━━━━━━━━\n"
            f"State: {rto['state']}\n"
            f"RTO Code: {rto['code']}\n"
            f"RTO Office: {rto['office']}\n"
        )
        if paid:
            text += paid
        else:
            text += (
                "\n📋 RC DETAILS\n━━━━━━━━━━━━━━━━━━\n"
                "Model: Paid API not connected\n"
                "Fuel: Paid API not connected\n"
                "Insurance: Check official button\n"
                "Chassis: Masked number on official RC page\n"
                "Engine: Masked number on official RC page\n"
            )
        text += (
            "\n━━━━━━━━━━━━━━━━━━\n"
            f"RTO Source: {rto['source']}\n"
            f"Fetched: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
        )
        await msg.edit_text(text, reply_markup=buttons())
        return

    await update.message.reply_text("❌ Invalid input.\n\nSend vehicle number:\nKL07AB1234\n\nOr 17 character VIN.")

async def error_handler(update, context):
    logger.error("Telegram error: %s", context.error, exc_info=context.error)

def main():
    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    app.add_error_handler(error_handler)
    logger.info("Wheel47 Version 5 started")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
