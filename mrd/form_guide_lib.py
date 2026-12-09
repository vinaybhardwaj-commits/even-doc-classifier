"""Shared Gemini helper for guide building (same prompt safety clause and retry logic as form_guide.py)."""
import time
from google.genai import types
import v2_common as c
MODEL = "gemini-3.5-flash"
SAFE = "Never output any patient name, number, date of birth, UHID, phone number, address or other identifier; describe only the generic form."
bucket, client = c.clients()
def gen(parts):
    for a in range(4):
        try:
            return client.models.generate_content(model=MODEL, contents=parts, config=types.GenerateContentConfig(temperature=0)).text.strip()
        except Exception:
            time.sleep(4 * (a + 1))
    return None
