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
