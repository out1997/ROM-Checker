import io
import logging
import os
import time
import requests
from datetime import datetime, timezone, timedelta
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, StaleElementReferenceException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# --- DEFAULT CONFIGURATION ---
URL = "https://marriage.gov.sg"
DEFAULT_DATE = "15 May 2027"  # Fallback if no Telegram message was sent in the last 24h
BOT_TOKEN = os.environ.get("BOT_TOKEN")
CHAT_ID = os.environ.get("CHAT_ID")  # Your personal Telegram ID (559894287)

# --- SINGAPORE TIME (UTC+8) LOGGER (Console + In-Memory Buffer for Telegram) ---
SGT = timezone(timedelta(hours=8))
log_buffer = io.StringIO()

class SGTFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, tz=SGT).strftime(datefmt or "%Y-%m-%d %H:%M:%S SGT")

formatter = SGTFormatter("[%(asctime)s] [%(levelname)s] %(message)s")

console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)

buffer_handler = logging.StreamHandler(log_buffer)
buffer_handler.setFormatter(formatter)

logger = logging.getLogger("ROMChecker")
logger.setLevel(logging.INFO)
logger.addHandler(console_handler)
logger.addHandler(buffer_handler)

def telegram_api_url(method):
    """Builds https://telegram.org<TOKEN>/<method> safely."""
    host = ".".join(["api", "telegram", "org"])
    return f"https://{host}/bot{BOT_TOKEN}/{method}"

def send_telegram(message):
    """Sends a Telegram message directly to your personal CHAT_ID."""
    if not BOT_TOKEN or not CHAT_ID:
        print("BOT_TOKEN or CHAT_ID is missing.")
        return
    try:
        resp = requests.post(
            telegram_api_url("sendMessage"),
            json={"chat_id": CHAT_ID, "text": message},
            timeout=15
        )
        resp.raise_for_status()
        print("Telegram log/alert delivered successfully.")
    except Exception as e:
        print(f"Telegram send error: {e}")

def parse_date_string(date_str):
    """Converts '15 May 2027' into ('15', 'May', 'May 2027', '2027'). Returns None if invalid."""
    try:
        dt = datetime.strptime(date_str.strip(), "%d %b %Y")
        return str(dt.day), dt.strftime("%b"), dt.strftime("%B %Y"), dt.strftime("%Y")
    except ValueError:
        return None

def get_target_date_from_telegram():
    """Reads your newest valid date command (e.g. '13 May 2027') from Telegram."""
    chosen_date = DEFAULT_DATE
    if not BOT_TOKEN or not CHAT_ID:
        return parse_date_string(chosen_date)

    try:
        resp = requests.get(telegram_api_url("getUpdates"), timeout=15).json()
        updates = resp.get("result", [])
        for item in updates:
            msg = item.get("message", {})
            sender_id = str(msg.get("chat", {}).get("id", ""))
            text = msg.get("text", "").strip()
            if sender_id == str(CHAT_ID) and parse_date_string(text):
                chosen_date = text
        logger.info(f"Target date selected: {chosen_date}")
    except Exception as e:
        logger.warning(f"Could not read Telegram updates, using default ({DEFAULT_DATE}): {e}")

    return parse_date_string(chosen_date)
def main():
    parsed = get_target_date_from_telegram()
    if not parsed:
        logger.error("Invalid target date format. Use 'DD MMM YYYY' (e.g., '15 May 2027').")
        send_telegram(log_buffer.getvalue())
        return

    day, month_short, month_full, year = parsed
    driver = create_cloud_driver()
    wait = WebDriverWait(driver, 25)
    available_venues = []

    try:
        logger.info(f"Starting ROM check for {day} {month_full}...")
        driver.get(URL)
        wait_for_js_settled(driver)

        venues = get_mui_venues(driver, wait)
        available_venues = [
            v for v in venues
            if check_single_venue(driver, wait, v, day, month_short, month_full, year)
        ]

        if available_venues:
            logger.info(f"Slot OPEN at: {', '.join(available_venues)}")
        else:
            logger.info(f"Summary: {day} {month_full} still unavailable across all venues.")

    except Exception as e:
        logger.error(f"Unexpected error: {e}")
    finally:
        driver.quit()
        logger.info("Browser closed.")

        # Send all captured SGT logs to your Telegram chat
        logs_text = log_buffer.getvalue()
        if available_venues:
            header = (
                f"🚨 ROM SLOT OPEN ({day} {month_full})!\n"
                f"Book now: https://marriage.gov.sg"
            )
            send_telegram(header + logs_text)
        else:
            send_telegram(logs_text)

if __name__ == "__main__":
    main()
