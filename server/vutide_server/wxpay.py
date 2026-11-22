"""WeChat Pay v3 integration (Native scan-to-pay) for membership orders.

Merchants enabled in 2024+ use the "WeChat Pay public key" mode (no platform
certificate rotation): callback signatures are verified with the configured
public key, whose id must match the Wechatpay-Serial header.

Configuration (env, no secrets in code):
  VUTIDE_WXPAY_MCHID            商户号
  VUTIDE_WXPAY_APPID            应用 appid
  VUTIDE_WXPAY_CERT_SERIAL      商户 API 证书序列号
  VUTIDE_WXPAY_PRIVATE_KEY_PATH 商户私钥 apiclient_key.pem 路径
  VUTIDE_WXPAY_APIV3_KEY        APIv3 密钥（回调解密）
  VUTIDE_WXPAY_NOTIFY_URL       支付结果回调地址（公网 https）
  VUTIDE_WXPAY_PUBLIC_KEY_PATH  微信支付公钥 PEM 路径（回调验签）
  VUTIDE_WXPAY_PUBLIC_KEY_ID    微信支付公钥 ID（PUB_KEY_ID_...）

红线：本模块不持久化任何密钥；回调必须验签后才解密与激活订单。
"""
from __future__ import annotations

import base64
import json
import os
import time
import uuid

try:
    import httpx
except ImportError:  # pragma: no cover - server requirements always include it
    httpx = None

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:  # pragma: no cover
    hashes = padding = AESGCM = serialization = None

_API_BASE = "https://api.mch.weixin.qq.com"


def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name, default) or default).strip()


def mchid() -> str:
    return _env("VUTIDE_WXPAY_MCHID")


def appid() -> str:
    return _env("VUTIDE_WXPAY_APPID")


def cert_serial() -> str:
    return _env("VUTIDE_WXPAY_CERT_SERIAL")


def private_key_path() -> str:
    return _env("VUTIDE_WXPAY_PRIVATE_KEY_PATH")


def apiv3_key() -> str:
    return _env("VUTIDE_WXPAY_APIV3_KEY")


def notify_url() -> str:
    return _env("VUTIDE_WXPAY_NOTIFY_URL")


def public_key_path() -> str:
    return _env("VUTIDE_WXPAY_PUBLIC_KEY_PATH")


def public_key_id() -> str:
    return _env("VUTIDE_WXPAY_PUBLIC_KEY_ID")


def configured() -> bool:
    """支付下单所需配置是否齐全（回调验签项在 verify 时再校验）。"""
    return bool(mchid() and appid() and cert_serial() and private_key_path()
                and apiv3_key() and notify_url())


def _load_private_key():
    with open(private_key_path(), "rb") as handle:
        return serialization.load_pem_private_key(handle.read(), password=None)


def _authorization(method: str, path_with_query: str, body: str) -> str:
    """WECHATPAY2-SHA256-RSA2048 签名头（认证类型名与官方 SDK 一致，
    此前误写 WECHATPAY2-SHA256-With-RSA 导致 SIGN_ERROR 401）。"""
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    message = f"{method}\n{path_with_query}\n{timestamp}\n{nonce}\n{body}\n"
    signature = _load_private_key().sign(
        message.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return ("WECHATPAY2-SHA256-RSA2048 "
            f'mchid="{mchid()}",nonce_str="{nonce}",signature="'
            f'{base64.b64encode(signature).decode()}",timestamp="{timestamp}",'
            f'serial_no="{cert_serial()}"')


class WxPayError(Exception):
    """微信支付调用失败（网络/非 200/业务错误）。"""


def create_native(out_trade_no: str, description: str,
                  amount_cents: int) -> str:
    """JSAPI/Native 下单：返回 code_url（weixin://wxpay/... 二维码内容）。

    amount_cents 以分为单位，必须为正整数；调用方保证配置齐全。
    """
    if httpx is None:
        raise WxPayError("httpx 未安装")
    path = "/v3/pay/transactions/native"
    payload = json.dumps({
        "appid": appid(), "mchid": mchid(), "description": description[:127],
        "out_trade_no": out_trade_no, "notify_url": notify_url(),
        "amount": {"total": int(amount_cents), "currency": "CNY"},
    }, ensure_ascii=False)
    response = httpx.post(
        _API_BASE + path, content=payload.encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Accept": "application/json",
                 "Authorization": _authorization("POST", path, payload)},
        timeout=15.0)
    if response.status_code != 200:
        raise WxPayError("native_order_failed_%d" % response.status_code)
    data = response.json()
    code_url = str(data.get("code_url") or "")
    if not code_url:
        raise WxPayError("native_order_missing_code_url")
    return code_url


def query_order(out_trade_no: str) -> dict:
    """商户订单号查单（对账/补偿轮询用）。返回微信响应原文节选。"""
    if httpx is None:
        raise WxPayError("httpx 未安装")
    path = f"/v3/pay/transactions/out-trade-no/{out_trade_no}?mchid={mchid()}"
    response = httpx.get(
        _API_BASE + path,
        headers={"Accept": "application/json",
                 "Authorization": _authorization("GET", path, "")},
        timeout=15.0)
    if response.status_code != 200:
        raise WxPayError("query_failed_%d" % response.status_code)
    data = response.json()
    return {"trade_state": str(data.get("trade_state") or ""),
            "transaction_id": str(data.get("transaction_id") or ""),
            "amount_total": data.get("amount", {}).get("total")}


def _verify_callback_signature(headers: dict, body: bytes) -> None:
    """回调验签：Wechatpay-Signature 对
    timestamp\\nnonce\\nbody\\n 以微信支付公钥验签（RSA-SHA256）。

    头名大小写不敏感：ASGI 层会把头名规范为小写，这里统一按小写取。
    """
    if any(k.isupper() for k in headers):
        headers = {str(k).lower(): v for k, v in headers.items()}
    timestamp = str(headers.get("wechatpay-timestamp") or "")
    nonce = str(headers.get("wechatpay-nonce") or "")
    signature = str(headers.get("wechatpay-signature") or "")
    serial = str(headers.get("wechatpay-serial") or "")
    if not (timestamp and nonce and signature):
        raise WxPayError("callback_headers_missing")
    expected_id = public_key_id()
    if expected_id and serial and serial != expected_id:
        raise WxPayError("callback_serial_mismatch")
    key_path = public_key_path()
    if not key_path:
        raise WxPayError("callback_public_key_unconfigured")
    with open(key_path, "rb") as handle:
        public_key = serialization.load_pem_public_key(handle.read())
    message = f"{timestamp}\n{nonce}\n".encode("utf-8") + body + b"\n"
    try:
        public_key.verify(base64.b64decode(signature), message,
                          padding.PKCS1v15(), hashes.SHA256())
    except Exception as exc:
        raise WxPayError("callback_signature_invalid") from exc


def _decrypt_resource(resource: dict) -> dict:
    """APIv3 AES-256-GCM 解密回调 resource 并解析 JSON。"""
    key = apiv3_key().encode("utf-8")
    nonce = str(resource.get("nonce") or "").encode("utf-8")
    ciphertext = base64.b64decode(str(resource.get("ciphertext") or ""))
    associated = str(resource.get("associated_data") or "").encode("utf-8")
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, associated)
    return json.loads(plaintext.decode("utf-8"))


def verify_callback(headers: dict, body: bytes) -> dict:
    """验签 + 解密回调，返回支付结果摘要。

    仅 trade_state=SUCCESS 的结果对激活有意义；调用方仍须比对订单金额与
    归属（out_trade_no → orders 表）后再激活。
    """
    if None in (hashes, padding, AESGCM, serialization):
        raise WxPayError("cryptography 未安装")
    _verify_callback_signature(headers, body)
    envelope = json.loads(body.decode("utf-8"))
    resource = envelope.get("resource")
    if not isinstance(resource, dict):
        raise WxPayError("callback_resource_missing")
    data = _decrypt_resource(resource)
    amount = data.get("amount") or {}
    return {"out_trade_no": str(data.get("out_trade_no") or ""),
            "transaction_id": str(data.get("transaction_id") or ""),
            "trade_state": str(data.get("trade_state") or ""),
            "amount_total": amount.get("total"),
            "payer_openid": str(data.get("payer", {}).get("openid") or "")}
