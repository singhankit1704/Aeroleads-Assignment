#!/usr/bin/env python3
"""
Improved LinkedIn scraper (educational demo)

Features:
- webdriver-manager to manage chromedriver automatically
- WebDriverWait + Expected Conditions for robust waiting
- Logging with timestamps and selector-tracking (which selector matched)
- Multiple fallback selectors per field (CSS & XPath)
- Saves failing profile pages to failed_pages/ for inspection
- Appends rows to CSV as they are scraped (safe on partial runs)

IMPORTANT: Educational use only. Do not use to violate LinkedIn's Terms of Service.
"""
import os
import time
import csv
import logging
from urllib.parse import urlparse
from pathlib import Path
from dotenv import load_dotenv
import pandas as pd

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import TimeoutException, NoSuchElementException, WebDriverException
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

# ------------------ Configuration ------------------
load_dotenv()

EMAIL = os.getenv("LINKEDIN_EMAIL")
PASSWORD = os.getenv("LINKEDIN_PASSWORD")
HEADLESS = os.getenv("HEADLESS", "false").lower() == "true"

URLS_FILE = "urls.txt"
OUTPUT_CSV = "profiles.csv"
FAILED_DIR = Path("failed_pages")
FAILED_DIR.mkdir(exist_ok=True)

TIMEOUT = 15               # seconds for WebDriverWait
POLITE_SLEEP = 5           # base sleep between profile visits
MAX_PROFILES = 50          # safety cap

# ------------------ Logging ------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger("linkedin-scraper")

# ------------------ Selectors (fallback lists) ------------------
# These are ordered: first matching selector wins. Add or modify entries for your target page.
FIELD_SELECTORS = {
    "name": [
        ("css", "div.ph5 h1"),
        ("css", "h1.text-heading-xlarge"),
        ("xpath", "//h1"),
    ],
    "headline": [
        ("css", "div.ph5 h2"),
        ("css", "div.text-body-medium"),
        ("xpath", "//div[contains(@class,'headline') or contains(@class,'text-body')]/span"),
    ],
    "location": [
        ("css", "div.ph5 .pv-top-card--list-bullet"),
        ("css", ".text-body-small.inline"),
        ("xpath", "//span[contains(@class,'pv-top-card__location')]"),
    ],
    "about": [
        ("css", "section.pv-about-section p"),
        ("css", "div[data-section='summary'] span"),
        ("xpath", "//section[contains(@id,'about') or contains(@class,'about')]//p"),
    ],
    "current_company": [
        # Try a few experience selectors
        ("css", "section#experience-section ul li .pv-entity__secondary-title"),
        ("css", "section.experience-section li .pv-entity__summary-info h3"),
        ("xpath", "//section[contains(@id,'experience')]//li[1]//h3"),
    ],
}

# ------------------ Helpers ------------------
def start_driver(headless=HEADLESS):
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--window-size=1200,900")
    # Basic precaution; do NOT add aggressive evasion flags here.
    try:
        from selenium.webdriver.chrome.service import Service
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=options)

        driver.set_page_load_timeout(30)
        logger.info("Started Chrome WebDriver")
        return driver
    except WebDriverException as e:
        logger.exception("Failed to start Chrome WebDriver: %s", e)
        raise

def safe_find_text(driver, by, selector):
    try:
        if by == By.CSS_SELECTOR:
            el = driver.find_element(By.CSS_SELECTOR, selector)
        else:
            el = driver.find_element(By.XPATH, selector)
        text = el.text.strip()
        return text
    except NoSuchElementException:
        return ""

def try_selectors(driver, selector_list):
    """
    selector_list: list of tuples ("css" | "xpath", selector_string)
    returns (value, matched_selector) where matched_selector is tuple or (None,None)
    """
    for typ, sel in selector_list:
        try:
            if typ == "css":
                val = safe_find_text(driver, By.CSS_SELECTOR, sel)
            else:
                val = safe_find_text(driver, By.XPATH, sel)
            if val:
                return val, (typ, sel)
        except Exception as e:
            logger.debug("Selector attempt error (%s %s): %s", typ, sel, e)
    return "", (None, None)

def slug_from_url(url):
    parsed = urlparse(url)
    base = parsed.path.strip("/").replace("/", "_")
    if not base:
        base = parsed.netloc
    return base[:120]

def save_failed_html(driver, url):
    slug = slug_from_url(url)
    path = FAILED_DIR / f"{slug}_last_page.html"
    try:
        html = driver.page_source
        path.write_text(html, encoding="utf-8")
        logger.info("Saved failed page HTML to %s", path)
    except Exception as e:
        logger.exception("Could not save failed HTML: %s", e)
    return str(path)

# ------------------ Core logic ------------------
def linkedin_login(driver):
    logger.info("Opening LinkedIn login page")
    driver.get("https://www.linkedin.com/login")
    wait = WebDriverWait(driver, TIMEOUT)
    try:
        wait.until(EC.presence_of_element_located((By.ID, "username")))
    except TimeoutException:
        raise RuntimeError("Login page didn't load in time")

    # Input credentials
    driver.find_element(By.ID, "username").clear()
    driver.find_element(By.ID, "username").send_keys(EMAIL)
    driver.find_element(By.ID, "password").clear()
    driver.find_element(By.ID, "password").send_keys(PASSWORD + Keys.RETURN)

    # Wait until feed or profile indicator appears or URL changes away from /login
    try:
        WebDriverWait(driver, TIMEOUT).until(lambda d: "feed" in d.current_url or "login" not in d.current_url)
    except TimeoutException:
        # still may have login problems (2FA/captcha)
        raise RuntimeError("Login may have failed or requires extra verification (2FA/CAPTCHA)")

    logger.info("Login appears successful (current URL: %s)", driver.current_url)

def extract_profile(driver, profile_url):
    logger.info("Navigating to %s", profile_url)
    try:
        driver.get(profile_url)
    except Exception as e:
        logger.exception("Failed to open %s : %s", profile_url, e)
        return None

    # Wait for top card or some identifiable element
    try:
        WebDriverWait(driver, TIMEOUT).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
    except TimeoutException:
        logger.warning("Page didn't load fast enough for %s", profile_url)

    profile = {"url": profile_url, "name": "", "headline": "", "location": "", "about": "", "current_company": ""}

    # For each field, try selectors
    for field, selectors in FIELD_SELECTORS.items():
        val, matched = try_selectors(driver, selectors)
        if val:
            profile[field] = val
            logger.info("Field '%s' matched selector %s -> value length=%d", field, matched, len(val))
        else:
            profile[field] = ""
            logger.warning("Field '%s' not found with configured selectors", field)

    # If critical fields empty (e.g., name), save HTML for manual inspection
    if not profile["name"] or all(not profile[f] for f in ("headline", "location")):
        saved = save_failed_html(driver, profile_url)
        logger.warning("Saved HTML for inspection: %s (name empty=%s)", saved, not bool(profile["name"]))

    return profile

def append_row_to_csv(path, row, headers=None):
    file_exists = os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers or row.keys())
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)
    logger.info("Appended row for %s to %s", row.get("url"), path)

def main():
    if not EMAIL or not PASSWORD:
        logger.error("Missing LINKEDIN_EMAIL / LINKEDIN_PASSWORD in environment (.env).")
        return

    if not os.path.exists(URLS_FILE):
        logger.error("Missing urls.txt. Create it with one LinkedIn profile URL per line.")
        return

    with open(URLS_FILE, "r", encoding="utf-8") as f:
        urls = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]

    if not urls:
        logger.error("No URLs found in urls.txt")
        return

    urls = urls[:MAX_PROFILES]
    driver = start_driver()
    try:
        linkedin_login(driver)
    except Exception as e:
        logger.exception("Login failed: %s", e)
        driver.quit()
        return

    headers = ["url", "name", "headline", "location", "about", "current_company"]
    # create/clear output file
    if not os.path.exists(OUTPUT_CSV):
        # create header
        with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()

    for i, url in enumerate(urls, start=1):
        logger.info("Processing [%d/%d] %s", i, len(urls), url)
        try:
            profile = extract_profile(driver, url)
            if profile:
                append_row_to_csv(OUTPUT_CSV, profile, headers)
        except Exception as e:
            logger.exception("Unexpected error while processing %s: %s", url, e)
        # polite sleep - small jitter
        jitter = (i % 3)
        time.sleep(POLITE_SLEEP + jitter)

    logger.info("Done. Output saved to %s", OUTPUT_CSV)
    driver.quit()

if __name__ == "__main__":
    main()
