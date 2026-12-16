"""The only module that touches GCS, Vertex or Bedrock. Stages receive a Backends object; tests pass a fake with the same methods.
  download(object_name, dest)          GCS -> file
  title_call(region, png_bytes)->str   Gemini catalogue reader on Vertex in `region`
  model_caller(name, role)             -> call(image_bytes, system, user) -> str   (role: classify | referee)
  proposal_client()                    -> object with .converse(**kw) (Opus, session form-novelty)
Bedrock rules: session page-classifier (AWS profile `bedrock`) / form-novelty (profile `form-novelty`); the system prompt is one
string, identical every call, with cachePoint as the last system item; no temperature for Anthropic models; Claude maxTokens 600."""
import copy, os

import panel_decide, v3_readers
from .common import CLAUDE_MAX_TOKENS


def pipeline_config():
    cfg = copy.deepcopy(panel_decide.load_config())
    for m in ("sonnet", "opus"): cfg["call"]["max_tokens"][m] = CLAUDE_MAX_TOKENS
    cfg["call"]["max_tokens"]["classify"] = max(cfg["call"]["max_tokens"]["classify"], 300)
    return cfg


class RealBackends:
    def __init__(self, bucket="clinical-infra-mrd-drive-mirror", project="clinical-infra"):
        self.bucket_name, self.project, self._bucket, self._gen = bucket, project, None, {}
        self.cfg = pipeline_config()

    def download(self, object_name, dest):
        if self._bucket is None:
            from google.cloud import storage
            self._bucket = storage.Client(project=self.project).bucket(self.bucket_name)
        tmp = dest + ".part"
        self._bucket.blob(object_name).download_to_filename(tmp); os.replace(tmp, dest)   # never leave a half file that looks done

    def title_call(self, region, png):
        if region not in self._gen:
            from google import genai; from google.genai import types
            self._gen[region] = (genai.Client(vertexai=True, project=self.project, location=region, http_options=types.HttpOptions(timeout=90_000)), types)
        c, types = self._gen[region]
        prompt, _ = v3_readers.catalogue_prompt("forms")
        r = c.models.generate_content(model=v3_readers.MODELS["gemini"], contents=[types.Part.from_bytes(data=png, mime_type="image/png"), prompt],
                                      config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
        return r.text

    def model_caller(self, name, role="classify"):
        return panel_decide.make_caller(name, self.cfg, role)

    def check_session(self):
        """Refuse to run Bedrock stages unless the STS Arn of profile `bedrock` ends in /page-classifier."""
        import boto3
        try: from classifier.aws_federation import session as _bsess
        except ImportError: from aws_federation import session as _bsess
        arn = _bsess(profile_name=self.cfg["call"]["aws_profile"]).client("sts", region_name="ap-south-1").get_caller_identity()["Arn"]
        want = self.cfg["call"]["session_name"]
        if not arn.endswith("/" + want): raise SystemExit(f"session mismatch: Arn ends '{arn.split('/')[-1]}', need '{want}'. Stopping.")

    def proposal_client(self):
        from classifier.novelty import propose
        propose.check_session()
        return propose.make_client()
