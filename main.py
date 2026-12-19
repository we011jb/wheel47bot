import os
import threading
import requests
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

TOKEN = os.environ.get("TOKEN")

app_web = Flask(__name__)

@app_web.route('/')
def home():
    return "Bot is running"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    app_web.run(host="0.0.0.0", port=port)

STATE = {
    "KL":"Kerala","TN":"Tamil Nadu","KA":"Karnataka","MH":"Maharashtra",
    "DL":"Delhi","AP":"Andhra Pradesh","TS":"Telangana","GJ":"Gujarat",
    "RJ":"Rajasthan","UP":"Uttar Pradesh","WB":"West Bengal","MP":"Madhya Pradesh",
    "HR":"Haryana","PB":"Punjab","GA":"Goa","PY":"Puducherry"
}

RTO = {
    "KL01":"Thiruvananthapuram","KL02":"Kollam","KL03":"Pathanamthitta",
    "KL04":"Alappuzha","KL05":"Kottayam","KL06":"Idukki","KL07":"Kochi, Ernakulam",
    "KL08":"Thrissur","KL09":"Palakkad","KL10":"Malappuram","KL11":"Kozhikode",
    "KL12":"Wayanad","KL13":"Kannur","KL14":"Kasaragod","KL15":"KSRTC Thiruvananthapuram",
    "KL16":"Attingal","KL17":"Muvattupuzha","KL18":"Vadakara","KL19":"Parassala",
    "KL20":"Neyyattinkara","KL21":"Nedumangad","KL22":"Kazhakootam","KL23":"Karunagappally",
    "KL24":"Kottarakkara","KL25":"Punalur","KL26":"Adoor","KL27":"Thiruvalla",
    "KL28":"Mallappally","KL29":"Kayamkulam","KL30":"Chengannur","KL31":"Mavelikkara",
    "KL32":"Cherthala","KL33":"Changanassery","KL34":"Kanjirappally","KL35":"Pala",
    "KL36":"Vaikom","KL37":"Vandiperiyar","KL38":"Thodupuzha","KL39":"Thripunithura",
    "KL40":"Perumbavoor","KL41":"Aluva","KL42":"North Paravur","KL43":"Mattancherry",
    "KL44":"Kothamangalam","KL45":"Irinjalakuda","KL46":"Guruvayur","KL47":"Kodungallur",
    "KL48":"Wadakkanchery","KL49":"Alathur","KL50":"Mannarkkad","KL51":"Ottapalam",
    "KL52":"Pattambi","KL53":"Perinthalmanna","KL54":"Ponnani","KL55":"Tirur",
    "KL56":"Koyilandy","KL57":"Koduvally","KL58":"Thalassery","KL59":"Thaliparamba",
    "KL60":"Kanhangad","KL61":"Kunnathur","KL62":"Ranni","KL63":"Angamaly",
    "KL64":"Chalakudy","KL65":"Thirurangadi","KL66":"Kuttanad","KL67":"Uzhavoor",
    "KL68":"Devikulam","KL69":"Udumbanchola","KL70":"Chittur","KL71":"Nilambur",
    "KL72":"Mananthavady","KL73":"Sulthan Bathery","KL74":"Kattakkada","KL75":"Thrippunithura SRTO",
    "KL76":"Nanmanda","KL77":"Perambra","KL78":"Iritty","KL79":"Vellarikundu",
    "KL80":"Pathanapuram","KL81":"Varkala","KL82":"Kundara","KL83":"Konni",
    "KL84":"Kondotty","KL85":"Ramanattukara","KL86":"Payyannur"
}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Welcome to Wheel47 Bot\n\n"
        "Send vehicle number\nExample: KL02CC3490\n\n"
        "Or send VIN / Chassis number (17 letters/numbers)\n"
        "Bot will decode company, model, year, engine type."
    )

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().upper().replace(" ", "").replace("-", "")

    # VIN decode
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

    # Vehicle number
    if len(text) >= 6:
        state_code = text[:2]
        rto_code = text[:4]
        state = STATE.get(state_code, "India")
        place = RTO.get(rto_code, "Check official site for RTO place")

        reply = (
            f"Vehicle Number: {text}\n\n"
            f"State: {state} ({state_code})\n"
            f"RTO Code: {rto_code}\n"
            f"RTO Place: {place}\n\n"
            "Click button below for official live details.\n"
            "Masked chassis and engine number will show on official RC page."
        )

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
