# LinkedIn Scraper — Tuned Project (Educational)

This package contains the improved LinkedIn Selenium scraper:
- Robust WebDriverWait usage
- Logging
- Multiple fallback selectors per field
- Saves failing pages for inspection

**Setup & Run**
1. Create a virtual environment and activate it:
   ```bash
   python -m venv .venv
   source .venv/bin/activate   # macOS / Linux
   .venv\Scripts\activate    # Windows (PowerShell)
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill your LinkedIn test account credentials.
4. Edit `urls.txt` and add LinkedIn profile URLs you are allowed to view (one per line).
5. Run:
   ```bash
   python linkedin_scraper.py
   ```
Output: `profiles.csv` will be created. Failing pages' HTML will be saved to `failed_pages/`.

**Notes**
- If LinkedIn prompts for 2FA/captcha during login, you'll need to complete that manually.
- Inspect `failed_pages/*.html` to find correct selectors and then update `FIELD_SELECTORS` in `linkedin_scraper.py`.
- Use only for educational/testing with accounts you own.
