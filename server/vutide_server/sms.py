"""SMS verification codes.

dev  : print the code to stdout (local development only)
aliyun: 号码认证服务 (dypnsapi) SendSmsVerifyCode, plain stdlib HTTP + RPC
        signature so no extra SDK dependency is needed.

The code is generated locally and stored in SQLite, then handed to Aliyun as
TemplateParam, so verification stays a local compare (check_code). Cloud-side
CheckSmsVerifyCode is deliberately not used: local compare works offline, keeps
attempt counters under our control, and avoids a second billed API call.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import config, db

_API_VERSION = "2017-05-25"


def _percent_encode(value: str) -> str:
    """Aliyun POP canonical encoding (RFC 3986, no '*' left over)."""
    quoted = urllib.parse.quote(str(value), safe="")
    return quoted.replace("*", "%2A").replace("%7E", "~").replace("+", "%20")


def _sign(params: dict, secret: str) -> str:
    canonical = "&".join(
        f"{_percent_encode(k)}={_percent_encode(v)}"
        for k, v in sorted(params.items())
    )
    string_to_sign = "GET&%2F&" + _percent_encode(canonical)
    digest = hmac.new((secret + "&").encode("utf-8"), string_to_sign.encode("utf-8"),
                      hashlib.sha1).digest()
    return base64.b64encode(digest).decode("utf-8")


def _aliyun_send(phone: str, code: str) -> None:
    ak_id = config.aliyun_ak_id()
    ak_secret = config.aliyun_ak_secret()
    sign_name = config.aliyun_sms_sign_name()
    template_code = config.aliyun_sms_template_code()
    if not (ak_id and ak_secret and sign_name):
        raise RuntimeError("aliyun sms credentials missing (VUTIDE_ALIYUN_AK_ID / "
                           "VUTIDE_ALIYUN_AK_SECRET / VUTIDE_ALIYUN_SMS_SIGN_NAME)")

    params = {
        "Action": "SendSmsVerifyCode",
        "Version": _API_VERSION,
        "Format": "JSON",
        "AccessKeyId": ak_id,
        "SignatureMethod": "HMAC-SHA1",
        "SignatureVersion": "1.0",
        "SignatureNonce": str(uuid.uuid4()),
        "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "RegionId": config.aliyun_sms_region(),
        "PhoneNumber": phone,
        "SignName": sign_name,
        "TemplateCode": template_code,
        "TemplateParam": json.dumps({"code": code, "min": "5"}, separators=(",", ":")),
    }
    params["Signature"] = _sign(params, ak_secret)
    url = config.aliyun_sms_endpoint().rstrip("/") + "/?" + "&".join(
        f"{_percent_encode(k)}={_percent_encode(v)}" for k, v in sorted(params.items())
    )
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # API returns 4xx with a JSON body
        body = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(body)
        except ValueError:
            raise RuntimeError(f"aliyun sms http {exc.code}: {body[:200]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"aliyun sms unreachable: {exc}") from exc

    if str(payload.get("Code")) != "OK" or payload.get("Success") is False:
        raise RuntimeError("aliyun sms failed: {} {} (request_id={})".format(
            payload.get("Code"), payload.get("Message"), payload.get("RequestId")))


def _send_via_provider(phone: str, code: str) -> bool:
    provider = config.sms_provider()
    if provider == "dev":
        print(f"[dev-sms] {phone} code={code}")  # local testing only
        return True
    if provider == "aliyun":
        _aliyun_send(phone, code)
        return True
    raise RuntimeError("unknown sms provider: " + provider)


def send_code(phone: str) -> bool:
    code = "".join(secrets.choice("0123456789") for _ in range(6))
    con = db.connect()
    try:
        con.execute("INSERT OR REPLACE INTO verification_codes(phone,code,expires_at,attempts) VALUES(?,?,?,0)",
                    (phone, code, time.time() + config.code_ttl_seconds()))
        con.commit()
    finally:
        con.close()
    # Row is written first: if the carrier rejects the send the code simply
    # expires, but a successful send always has a matching row to verify against.
    return _send_via_provider(phone, code)


def check_code(phone: str, code: str) -> bool:
    con = db.connect()
    try:
        row = con.execute("SELECT code, expires_at, attempts FROM verification_codes WHERE phone=?",
                          (phone,)).fetchone()
        if row is None or row["expires_at"] < time.time():
            return False
        if row["attempts"] >= 5:
            return False
        ok = secrets.compare_digest(row["code"], code or "")
        con.execute("UPDATE verification_codes SET attempts=attempts+1 WHERE phone=?", (phone,))
        if ok:
            con.execute("DELETE FROM verification_codes WHERE phone=?", (phone,))
        con.commit()
        return ok
    finally:
        con.close()
