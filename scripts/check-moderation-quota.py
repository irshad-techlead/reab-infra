import datetime
import hashlib
import hmac
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

REGION = "ap-southeast-1"
HOST = "ark.ap-southeast-1.byteplusapi.com"
def secret(name):
    result = subprocess.run(
        ["aws", "--profile", "reab", "secretsmanager", "get-secret-value", "--region", "eu-west-1", "--secret-id", name,
         "--query", "SecretString", "--output", "text"],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return json.loads(result.stdout)

def signed_call(action, payload, credentials):
    if action != "GetEndpoint":
        raise ValueError("Unsupported ModelArk operation")
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day = now[:8]
    query = urllib.parse.urlencode({"Action": action, "Version": "2024-01-01"}, quote_via=urllib.parse.quote)
    body = json.dumps(payload, separators=(",", ":")).encode()
    body_hash = hashlib.sha256(body).hexdigest()
    headers = {
        "content-type": "application/json",
        "host": HOST,
        "x-content-sha256": body_hash,
        "x-date": now,
    }
    signed = ";".join(sorted(headers))
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in sorted(headers))
    canonical = f"POST\n/\n{query}\n{canonical_headers}\n{signed}\n{body_hash}"
    scope = f"{day}/{REGION}/ark/request"
    string_to_sign = f"HMAC-SHA256\n{now}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    key = credentials["BYTEPLUS_SECRET_KEY"].strip().encode()
    for value in (day, REGION, "ark", "request"):
        key = hmac.digest(key, value.encode(), "sha256")
    signature = hmac.new(key, string_to_sign.encode(), "sha256").hexdigest()
    access_key = credentials["BYTEPLUS_ACCESS_KEY"].strip()
    headers["authorization"] = (
        f"HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={signature}"
    )
    request = urllib.request.Request(f"https://{HOST}/?{query}", body, headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            status = response.status
            raw = response.read(131072)
    except urllib.error.HTTPError as error:
        status = error.code
        raw = error.read(131072)
    data = json.loads(raw)
    meta = data.get("ResponseMetadata") or {}
    code = (meta.get("Error") or {}).get("Code")
    if code or status != 200:
        safe_code = code if isinstance(code, str) and re.fullmatch(r"[\w.%-]{1,100}", code) else None
        return {"http": status, "error": safe_code}
    return {"http": status, "result": data.get("Result") or {}}


def summary(result):
    usage = result["UsageLimit"]
    limit, used = usage["Limit"], usage["CurrentUsage"]
    if not usage["Enabled"] or limit <= 0 or used < 0:
        raise ValueError("Cannot verify endpoint quota")
    threshold = max(t for t in (0, 80, 90, 100) if used * 100 >= limit * t)
    return dict(limit=limit, used=used, remaining=max(0, limit-used),
                threshold=threshold, status=result["Status"], updated=usage["UpdateTime"])


if __name__ == "__main__":
    try:
        response = signed_call("GetEndpoint", {"Id": "ep-20261124115435-fwks9"},
                               secret("production/reab-backend"))
        print(json.dumps(summary(response["result"])))
    except Exception as exc:
        print("Quota check unavailable:", type(exc).__name__)
        sys.exit(1)
