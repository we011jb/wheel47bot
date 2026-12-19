import os
import threading
import requests
from flask import Flask
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

TOKEN = os.environ.get("TOKEN")

app_web = Flask(__name__)

@app_web.route('/')
def home():
    return "Bot is running"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    app_web.run(host="0.0.0.0", port=port)

RTO = {
    "KL07": "Kochi, Ernakulam",
    "KL39": "Thripunithura, Ernakulam",
    "KL41": "Aluva, Ernakulam",
    "KL40": "Perumbavoor, Ernakulam",
    "KL01": "Thiruvananthapuram",
    "KL11": "Kozhikode",
    "KL08": "Thrissur",
    "KL05": "Kottayam",
    "KL13": "Kannur",
    "KL09": "Palakkad",
}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Welcome!\n\nSend vehicle number\nExample: KL07AB1234\n\nOr send VIN number (17 letters/numbers)"
    )

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().upper().replace(" ", "").replace("-", "")

    if len(text) == 17:
        url = f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{text}?format=json"
        try:
            data = requests.get(url, timeout=10).json()['Results'][0]
            reply = (
                f"VIN Details\n\n"
                f"Company: {data.get('Make')}\n"
                f"Model: {data.get('Model')}\n"
                f"Year: {data.get('ModelYear')}\n"
                f"Fuel: {data.get('FuelTypePrimary')}\n"
                f"Body Type: {data.get('BodyClass')}\n"
                f"Made In: {data.get('PlantCountry')}"
            )
        except:
            reply = "VIN not found. Check number again."
        await update.message.reply_text(reply)
        return

    if len(text) >= 6:
        code = text[:4]
        place = RTO.get(code, "RTO place not in list")
        reply = (
            f"Vehicle Number: {text}\n"
            f"RTO Code: {code}\n"
            f"RTO Place: {place}\n\n"
            f"Check Challan:\nhttps://echallan.parivahan.gov.in/\n\n"
            f"Check RC and Insurance:\nhttps://parivahan.gov.in/"
        )
        await update.message.reply_text(reply)
        return

    await update.message.reply_text("Please send correct number.")

if __name__ == "__main__":
    threading.Thread(target=run_web).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT, handle))
    print("Bot is running...")
    app.run_polling()
