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
URL = "https://www.marriage.gov.sg/e-services/civil/available-solemnisation-dates"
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

def gram(message, silent=False):
    """Sends a Telegram message directly to your personal CHAT_ID."""
    if not BOT_TOKEN or not CHAT_ID:
        print("BOT_TOKEN or CHAT_ID is missing.")
        return
    try:
        resp = requests.post(
            telegram_api_url("sendMessage"),
            json={
                "chat_id": CHAT_ID,
                "text": message,
                "parse_mode": "HTML",
                "disable_notification": silent
            },
            timeout=15
        )
        resp.raise_for_status()
        print(f"Telegram log/alert delivered successfully (silent={silent}).")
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
def create_cloud_driver():
    """Creates a headless Chrome instance configured for GitHub Actions Ubuntu."""
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--window-size=1280,900")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    return webdriver.Chrome(options=options)

def wait_for_js_settled(driver, timeout=25):
    """Waits for React JS and Material UI loading spinners to finish."""
    wait = WebDriverWait(driver, timeout)
    wait.until(lambda d: d.execute_script("return document.readyState") == "complete")
    wait.until(lambda d: len(d.find_element(By.ID, "root").get_attribute("innerHTML").strip()) > 0)
    try:
        WebDriverWait(driver, 15).until(
            EC.invisibility_of_element_located((
                By.CSS_SELECTOR, ".MuiCircularProgress-root, .MuiSkeleton-root, [role='progressbar']"
            ))
        )
    except TimeoutException:
        pass
    time.sleep(0.8)

def get_mui_venues(driver, wait):
    """Fetches all ROM venue names from the Material UI dropdown."""
    combobox = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "input[role='combobox']")))
    combobox.click()
    options = wait.until(EC.presence_of_all_elements_located((By.CSS_SELECTOR, "li[role='option']")))
    venues = [opt.text.strip() for opt in options if opt.text.strip()]
    combobox.send_keys(Keys.ESCAPE)
    time.sleep(0.4)
    return venues

def select_mui_venue(driver, wait, venue_name):
    """Selects a specific ROM venue from the Material UI dropdown."""
    combobox = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "input[role='combobox']")))
    combobox.click()
    option = wait.until(EC.element_to_be_clickable((
        By.XPATH, f"//li[@role='option' and normalize-space(.)='{venue_name}']"
    )))
    option.click()
    wait_for_js_settled(driver)

def jump_to_year_and_month(driver, wait, month_short, month_full, year):
    """Clicks calendar header -> selects Year -> selects Month."""
    if month_full.lower() in driver.find_element(By.TAG_NAME, "body").text.lower():
        wait_for_js_settled(driver)
        return True

    header_btn = wait.until(EC.element_to_be_clickable((
        By.CSS_SELECTOR,
        "button.MuiPickersCalendarHeader-switchViewButton, div.MuiPickersCalendarHeader-labelContainer"
    )))
    driver.execute_script("arguments[0].click();", header_btn)

    year_btn = wait.until(EC.element_to_be_clickable((
        By.XPATH,
        f"//button[(contains(@class, 'MuiYearCalendar-button') or @role='radio') and normalize-space(.)='{year}']"
    )))
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", year_btn)
    time.sleep(0.3)
    driver.execute_script("arguments[0].click();", year_btn)
    time.sleep(0.8)

    month_xpath = (
        f"//button[(contains(@class, 'MuiMonthCalendar-button') or contains(@class, 'MuiPickersMonth-monthButton') or @role='radio') "
        f"and not(@disabled) and normalize-space(.)='{month_short}']"
    )
    try:
        month_btn = WebDriverWait(driver, 4).until(EC.element_to_be_clickable((By.XPATH, month_xpath)))
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", month_btn)
        time.sleep(0.3)
        driver.execute_script("arguments[0].click();", month_btn)
    except TimeoutException:
        return False

    wait_for_js_settled(driver)
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "button.MuiPickersDay-root")))
    time.sleep(1.0)
    return month_full.lower() in driver.find_element(By.TAG_NAME, "body").text.lower()

def is_date_available(driver, day):
    """Returns True if the target day button is enabled and clickable."""
    xpath = (
        f"//button[@role='gridcell' and contains(@class, 'MuiPickersDay-root') "
        f"and not(@disabled) and not(contains(@class, 'Mui-disabled')) and normalize-space(.)='{day}']"
    )
    for _ in range(3):
        try:
            day_buttons = driver.find_elements(By.XPATH, xpath)
            return any(btn.is_displayed() and btn.is_enabled() for btn in day_buttons)
        except StaleElementReferenceException:
            time.sleep(0.5)
    return False

def check_single_venue(driver, wait, venue, day, month_short, month_full, year):
    """Checks one venue and returns True if the target date is open."""
    logger.info(f"Checking '{venue}'...")
    driver.get(URL)
    wait_for_js_settled(driver)
    select_mui_venue(driver, wait, venue)

    view_btns = driver.find_elements(By.XPATH, "//button[contains(., 'View available dates')]")
    if view_btns:
        driver.execute_script("arguments[0].click();", view_btns[0])
        wait_for_js_settled(driver)
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "button.MuiPickersDay-root")))

    if jump_to_year_and_month(driver, wait, month_short, month_full, year):
        return is_date_available(driver, day)

    logger.warning(f"{month_full} is locked or outside ROM's 6-month booking window.")
    return False

def main():
    parsed = get_target_date_from_telegram()
    if not parsed:
        logger.error("Invalid target date format. Use 'DD MMM YYYY' (e.g., '15 May 2027').")
        gram(log_buffer.getvalue())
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
            venues_html = "\n".join([f"• <b>{v}</b>" for v in available_venues])
            alert_msg = (
                f"🚨🚨 <b>ROM SLOT OPEN!</b> 🚨🚨\n\n"
                f"📅 <b>Date:</b> {day} {month_full}\n"
                f"📍 <b>Available Venue(s):</b>\n{venues_html}\n\n"
                f"👉 <a href='https://marriage.gov.sg'>Book Now via Singpass</a>\n\n"
                f"<pre>{logs_text}</pre>"
            )
            # Loud alert: vibrates and rings your phone!
            gram(alert_msg, silent=False)
        else:
            #log_msg = f"📋 <b>[LOG]</b> No slots open for <b>{day} {month_full}</b>\n<pre>{logs_text}</pre>"
            send_telegram(f"No slots for {day} {month_full}, silent=True")
            return

if __name__ == "__main__":
    main()
