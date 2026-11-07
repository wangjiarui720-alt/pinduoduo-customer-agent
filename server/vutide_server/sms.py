"""SMS verification codes. Dev provider prints to stdout; aliyun awaits
AccessKey config. Codes are single-purpose and expire quickly."""
import secrets
import time

from . import config, db


def send_code(phone: str) -> bool:
    code = "".join(secrets.choice("0123456789") for _ in range(6))
    con = db.connect()
    try:
        con.execute("INSERT OR REPLACE INTO verification_codes(phone,code,expires_at,attempts) VALUES(?,?,?,0)",
                    (phone, code, time.time() + config.code_ttl_seconds()))
        con.commit()
    finally:
        con.close()
    provider = config.sms_provider()
    if provider == "dev":
        print(f"[dev-sms] {phone} code={code}")  # local testing only
        return True
    if provider == "aliyun":
        # P1.5: plug the aliyun SDK call here once the AccessKey + approved
        # signature/template are provisioned. Until then registration falls
        # back to dev provider or the admin grant path.
        raise RuntimeError("aliyun sms provider not configured yet")
    raise RuntimeError("unknown sms provider: " + provider)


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
