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

# --- CONFIGURATION ---
URL = "https://marriage.gov.sg"
TARGET_DAY = "15"               # Exact day number (e.g., "13", "15")
TARGET_MONTH_SHORT = "May"      # 3-letter month name (e.g., "Jan", "Feb", "May")
TARGET_MONTH_FULL = "May 2027"  # Full header text (e.g., "May 2027")
TARGET_YEAR = "2027"            # Year string (e.g., "2027")

BOT_TOKEN = os.environ.get("BOT_TOKEN")
CHAT_ID = os.environ.get("CHAT_ID")

# --- LOGGING SETUP (Singapore Time UTC+8) ---
SGT = timezone(timedelta(hours=8))

class SGTFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created, tz=SGT)
        return dt.strftime(datefmt or "%Y-%m-%d %H:%M:%S SGT")

handler = logging.StreamHandler()
handler.setFormatter(SGTFormatter("[%(asctime)s] [%(levelname)s] %(message)s"))
logger = logging.getLogger("ROMChecker")
logger.setLevel(logging.INFO)
logger.addHandler(handler)

def send_telegram(message):
    """Sends a notification to your Telegram account."""
    if not BOT_TOKEN or not CHAT_ID:
        logger.error("BOT_TOKEN or CHAT_ID missing in environment secrets.")
        return
    api_url = f"https://telegram.org{BOT_TOKEN}/sendMessage"
    try:
        resp = requests.post(api_url, json={"chat_id": CHAT_ID, "text": message}, timeout=15)
        resp.raise_for_status()
        logger.info("Telegram alert sent successfully.")
    except Exception as e:
        logger.error(f"Failed to send Telegram alert: {e}")

def create_cloud_driver():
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
    combobox = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "input[role='combobox']")))
    combobox.click()
    options = wait.until(EC.presence_of_all_elements_located((By.CSS_SELECTOR, "li[role='option']")))
    venues = [opt.text.strip() for opt in options if opt.text.strip()]
    combobox.send_keys(Keys.ESCAPE)
    time.sleep(0.4)
    return venues

def select_mui_venue(driver, wait, venue_name):
    combobox = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "input[role='combobox']")))
    combobox.click()
    option = wait.until(EC.element_to_be_clickable((
        By.XPATH, f"//li[@role='option' and normalize-space(.)='{venue_name}']"
    )))
    option.click()
    wait_for_js_settled(driver)

def jump_to_year_and_month(driver, wait):
    if TARGET_MONTH_FULL.lower() in driver.find_element(By.TAG_NAME, "body").text.lower():
        wait_for_js_settled(driver)
        return True

    header_btn = wait.until(EC.element_to_be_clickable((
        By.CSS_SELECTOR,
        "button.MuiPickersCalendarHeader-switchViewButton, div.MuiPickersCalendarHeader-labelContainer"
    )))
    driver.execute_script("arguments[0].click();", header_btn)

    year_btn = wait.until(EC.element_to_be_clickable((
        By.XPATH,
        f"//button[(contains(@class, 'MuiYearCalendar-button') or @role='radio') and normalize-space(.)='{TARGET_YEAR}']"
    )))
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", year_btn)
    time.sleep(0.3)
    driver.execute_script("arguments[0].click();", year_btn)
    time.sleep(0.8)

    month_xpath = (
        f"//button[(contains(@class, 'MuiMonthCalendar-button') or contains(@class, 'MuiPickersMonth-monthButton') or @role='radio') "
        f"and not(@disabled) and normalize-space(.)='{TARGET_MONTH_SHORT}']"
    )
    try:
        month_btn = WebDriverWait(driver, 4).until(EC.element_to_be_clickable((By.XPATH, month_xpath)))
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", month_btn)
        time.sleep(0.3)
        driver.execute_script("arguments[0].click();", month_btn)
    except TimeoutException:
        disabled_month = driver.find_elements(
            By.XPATH,
            f"//button[(contains(@class, 'MuiMonthCalendar-button') or contains(@class, 'MuiPickersMonth-monthButton') or @role='radio') "
            f"and @disabled and normalize-space(.)='{TARGET_MONTH_SHORT}']"
        )
        if disabled_month:
            return False

        if TARGET_MONTH_FULL.lower() not in driver.find_element(By.TAG_NAME, "body").text.lower():
            header_btn = wait.until(EC.element_to_be_clickable((
                By.CSS_SELECTOR,
                "button.MuiPickersCalendarHeader-switchViewButton, div.MuiPickersCalendarHeader-labelContainer"
            )))
            driver.execute_script("arguments[0].click();", header_btn)
            month_btn = wait.until(EC.element_to_be_clickable((By.XPATH, month_xpath)))
            driver.execute_script("arguments[0].click();", month_btn)

    wait_for_js_settled(driver)
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "button.MuiPickersDay-root")))
    time.sleep(1.0)
    return TARGET_MONTH_FULL.lower() in driver.find_element(By.TAG_NAME, "body").text.lower()

def is_date_available(driver):
    xpath = (
        f"//button[@role='gridcell' and contains(@class, 'MuiPickersDay-root') "
        f"and not(@disabled) and not(contains(@class, 'Mui-disabled')) and normalize-space(.)='{TARGET_DAY}']"
    )
    for _ in range(3):
        try:
            day_buttons = driver.find_elements(By.XPATH, xpath)
            return any(btn.is_displayed() and btn.is_enabled() for btn in day_buttons)
        except StaleElementReferenceException:
            time.sleep(0.5)
    return False

def main():
    driver = create_cloud_driver()
    wait = WebDriverWait(driver, 25)

    try:
        logger.info(f"Starting ROM check for {TARGET_DAY} {TARGET_MONTH_FULL}...")
        driver.get(URL)
        wait_for_js_settled(driver)

        venues = get_mui_venues(driver, wait)
        logger.info(f"Found venues: {venues}")
        available_venues = []

        for venue in venues:
            logger.info(f"Checking '{venue}'...")
            driver.get(URL)
            wait_for_js_settled(driver)

            select_mui_venue(driver, wait, venue)

            view_btns = driver.find_elements(By.XPATH, "//button[contains(., 'View available dates')]")
            if view_btns:
                driver.execute_script("arguments[0].click();", view_btns[0])
                wait_for_js_settled(driver)
                wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "button.MuiPickersDay-root")))

            if jump_to_year_and_month(driver, wait):
                if is_date_available(driver):
                    logger.info(f"OPEN slot detected at '{venue}' on {TARGET_DAY} {TARGET_MONTH_FULL}!")
                    available_venues.append(venue)
                else:
                    logger.info(f"No slot at '{venue}' on {TARGET_DAY} {TARGET_MONTH_FULL}.")
            else:
                logger.warning(f"{TARGET_MONTH_FULL} is locked or outside the 6-month booking window.")

        if available_venues:
            now_sgt = datetime.now(SGT).strftime("%Y-%m-%d %H:%M:%S SGT")
            venues_list = "\n".join([f"• {v}" for v in available_venues])
            msg = (
                f"🚨 ROM SLOT OPEN!\n\n"
                f"Date: {TARGET_DAY} {TARGET_MONTH_FULL}\n"
                f"Detected at: {now_sgt}\n\n"
                f"Available Venue(s):\n{venues_list}\n\n"
                f"Book now: https://marriage.gov.sg"
            )
            send_telegram(msg)
        else:
            logger.info(f"Summary: {TARGET_DAY} {TARGET_MONTH_FULL} still unavailable across all venues. No Telegram sent.")

    except Exception as e:
        logger.error(f"Unexpected error during check: {e}")
    finally:
        driver.quit()
        logger.info("Browser closed. Check complete.")

if __name__ == "__main__":
    main()
