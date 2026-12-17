"""Opus fallback availability. In Cloud Run Opus needs the keyless Bedrock federation (MRD_BEDROCK_AUTH=oidc) and Arnav's even-prod grant (TokenCreator on aws-access@even-prod). Until the grant exists the token
mint fails: the batch must then still run end to end, with every page MedGemma is unsure of kept as low-confidence (classify) / read_lowconf (read) / unresolved, never sent to a model that cannot answer.
check() is free (no model call): it mints the token, assumes the role and asks STS who it is (profile mode: finds credentials). Called once at start; the verdict goes to the run summary."""
import os

MESSAGE = "opus fallback unavailable"


class UnavailableOpus:
    """Stands in for OpusBlind / OpusRead when check() failed: every page answers {"error": "OpusUnavailable"}, so apply_opus keeps MedGemma's own answer flagged low-confidence."""
    calls = 0
    def classify(self, items): return {i: {"error": "OpusUnavailable"} for i, _ in items}
    def read(self, items): return {i: {"error": "OpusUnavailable"} for i, _ in items}


def check(env=None, sts=None):
    """-> {"available": bool, "mode": "oidc"|"profile", "reason": <exception type> | None}. Never raises, never contains a token / key / message text."""
    env = os.environ if env is None else env; mode = (env.get("MRD_BEDROCK_AUTH") or "profile").strip().lower() or "profile"
    try:
        if sts is not None: sts()
        elif mode == "oidc":
            from classifier import aws_federation as AF
            AF.get_bedrock_session(env=env).client("sts").get_caller_identity()
        else:
            import boto3
            if boto3.Session(profile_name=env.get("C10_OPUS_PROFILE", "bedrock")).get_credentials() is None: raise LookupError("no credentials")
        return {"available": True, "mode": mode, "reason": None}
    except Exception as e: return {"available": False, "mode": mode, "reason": type(e).__name__}
