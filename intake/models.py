"""Model access. Reader protocol: classify(jpeg)->str and extract(jpeg)->str (raw reply text).
GeminiReader uses Vertex (clinical-infra, asia-south1). Tests inject a stub."""
EXTRACT_PROMPT = ("You read one scanned page from an Indian hospital's inpatient paper record. Return JSON only with keys: "
                  '"uhid" (the patient UHID exactly as printed including its prefix, e.g. UHID-123456 or AH1234/567890, or ""), "ip_number" (inpatient/admission number as printed, or ""), '
                  '"admission_date" and "discharge_date" (YYYY-MM-DD, or ""), "printed_title" (the form title as printed, or ""), '
                  '"is_blank" (true if the page has no filled content). Do not output names or any other identifiers.')
MODEL = "gemini-3.5-flash"


class GeminiReader:
    def __init__(self, classify_prompt, project="clinical-infra", location="asia-south1"):
        from google import genai
        from google.genai import types
        self.types = types
        self.c = genai.Client(vertexai=True, project=project, location=location, http_options=types.HttpOptions(timeout=90_000))
        self.cp = classify_prompt

    def _call(self, jpeg, prompt):
        t = self.types
        r = self.c.models.generate_content(model=MODEL, contents=[t.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), prompt],
                                           config=t.GenerateContentConfig(response_mime_type="application/json", temperature=0))
        return r.text

    def classify(self, jpeg):
        return self._call(jpeg, self.cp)

    def extract(self, jpeg):
        return self._call(jpeg, EXTRACT_PROMPT)
