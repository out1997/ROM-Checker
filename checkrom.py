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
DEFAULT_DATE = "15 May 2027"  # Fallback if you haven't texted a date to the bot yet
BOT_TOKEN = os.environ.get("BOT_TOKEN")
CHAT_ID = os.environ.get("CHAT_ID")  # Your personal Telegram ID (559894287)

# --- SINGAPORE TIME (UTC+8) LOGGER ---
SGT = timezone(timedelta(hours=8))

class SGTFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, tz=SGT).strftime(datefmt or "%Y-%m-%d %H:%M:%S SGT")

handler = logging.StreamHandler()
handler.setFormatter(SGTFormatter("[%(asctime)s] [%(levelname)s] %(message)s"))
logger = logging.getLogger("ROMChecker")
logger.setLevel(logging.INFO)
logger.addHandler(handler)


def send_telegram(message):
    """Sends a Telegram message directly to your personal CHAT_ID."""
    if not BOT_TOKEN or not CHAT_ID:
        logger.error("BOT_TOKEN or CHAT_ID is missing.")
        return
    url = f"https://telegram.org/{BOT_TOKEN}/sendMessage"
    try:
        resp = requests.post(url, json={"chat_id": CHAT_ID, "text": message}, timeout=15)
        resp.raise_for_status()
        logger.info("Telegram message sent.")
    except Exception as e:
        logger.error(f"Telegram send error: {e}")

def parse_date_string(date_str):
    """Converts '15 May 2027' into ('15', 'May', 'May 2027', '2027'). Returns None if invalid."""
    try:
        dt = datetime.strptime(date_str.strip(), "%d %b %Y")
        day = str(dt.day)                 # e.g., "15" (strips leading zero like "05" -> "5")
        month_short = dt.strftime("%b")   # e.g., "May"
        month_full = dt.strftime("%B %Y") # e.g., "May 2027"
        year = dt.strftime("%Y")          # e.g., "2027"
        return day, month_short, month_full, year
    except ValueError:
        return None

def get_target_date_from_telegram():
    """Checks your Telegram chat for the newest valid date command (e.g. '20 Jun 2027')."""
    chosen_date = DEFAULT_DATE
    if not BOT_TOKEN or not CHAT_ID:
        return parse_date_string(chosen_date)

    url = f"https://telegram.org{BOT_TOKEN}/getUpdates"
    try:
        resp = requests.get(url, timeout=15).json()
        updates = resp.get("result", [])
        latest_valid_update_id = None

        for item in updates:
            msg = item.get("message", {})
            sender_id = str(msg.get("chat", {}).get("id", ""))
            text = msg.get("text", "").strip()

            # Security: only accept commands from YOUR personal CHAT_ID
            if sender_id == str(CHAT_ID) and parse_date_string(text):
                chosen_date = text
                latest_valid_update_id = item["update_id"]

        # Confirm the newest command once by marking earlier updates as read
        if latest_valid_update_id is not None:
            # Keep the latest update in queue so future stateless runs still remember it,
            # but send a confirmation reply only if it hasn't been acknowledged yet
            requests.get(url, params={"offset": latest_valid_update_id}, timeout=10)
            logger.info(f"Using target date from Telegram chat: {chosen_date}")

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
        return

    day, month_short, month_full, year = parsed
    driver = create_cloud_driver()
    wait = WebDriverWait(driver, 25)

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
            now_sgt = datetime.now(SGT).strftime("%Y-%m-%d %H:%M:%S SGT")
            venues_list = "\n".join([f"• {v}" for v in available_venues])
            msg = (
                f"🚨 ROM SLOT OPEN!\n\n"
                f"Date: {day} {month_full}\n"
                f"Detected at: {now_sgt}\n\n"
                f"Available Venue(s):\n{venues_list}\n\n"
                f"Book now: https://marriage.gov.sg"
            )
            logger.info(f"Slot found at: {available_venues}")
            send_telegram(msg)
        else:
            logger.info(f"Summary: {day} {month_full} still unavailable across all venues.")

    except Exception as e:
        logger.error(f"Unexpected error: {e}")
    finally:
        driver.quit()
        logger.info("Browser closed.")

if __name__ == "__main__":
    main()
