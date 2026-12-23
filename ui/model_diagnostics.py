"""One-shot generation check for the model settings form."""

from time import perf_counter
from urllib.parse import urlsplit


_STATUS_MESSAGES = {
    400: "接口拒绝了样例请求。请核对 API 地址和模型名称。",
    401: "API Key 未通过验证。请核对密钥。",
    402: "模型接口返回计费错误。请检查模型服务商账户的余额和计费设置，恢复后用当前模型重新测试。",
    403: "当前 API Key 无权访问该模型。请检查账户权限。",
    404: "接口或模型未找到。请核对 API 地址和模型名称。",
    429: "接口限流或额度不足。请检查用量，稍后再试。",
}


def check_model_generation(*, api_base: str, api_key: str, model_name: str,
                           timeout_seconds: int | float) -> str:
    """Run a fixed sample with an independent client and return status text."""
    missing = [label for label, value in (("API Key", api_key), ("模型名称", model_name)) if not value]
    if missing:
        return f"请填写{'和'.join(missing)}。"
    if api_base:
        try:
            address = urlsplit(api_base)
            port = address.port
            valid = (address.scheme in {"http", "https"} and address.hostname
                     and (port is None or 1 <= port <= 65535)
                     and address.username is None and address.password is None)
        except ValueError:
            valid = False
        if not valid:
            return "请填写有效的 HTTP 或 HTTPS 接口地址。"

    import asyncio
    import httpx
    from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

    from Agent.CustomerAgent.custom.llm_client import LLMClient

    async def generate_sample():
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as http_client:
            client = AsyncOpenAI(api_key=api_key, base_url=api_base or None, timeout=timeout_seconds,
                                 max_retries=0, http_client=http_client)
            request = client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": "请只回复 OK。"}],
                max_tokens=64,
                extra_body=LLMClient._thinking_disabled_extra_body_for(api_base, model_name),
            )
            return await asyncio.wait_for(request, timeout=timeout_seconds)

    start = perf_counter()
    try:
        response = asyncio.run(generate_sample())
    except (APITimeoutError, TimeoutError):
        return "模型请求超时。请检查连接或延长超时设置。"
    except APIConnectionError:
        return "无法连接模型接口。请检查 API 地址和网络。"
    except APIStatusError as error:
        code = error.status_code
        if 300 <= code < 400:
            return f"HTTP {code} · 接口返回重定向。请填写模型服务的实际 API 地址。"
        if code in _STATUS_MESSAGES:
            return f"HTTP {code} · {_STATUS_MESSAGES[code]}"
        if 500 <= code < 600:
            return f"HTTP {code} · 模型服务暂时异常。请稍后重新测试。"
        return f"模型接口返回 HTTP {code}。"

    choices = getattr(response, "choices", None)
    choice = choices[0] if choices else None
    finish_reason = getattr(choice, "finish_reason", None)
    if finish_reason == "content_filter":
        return "样例回复被模型服务过滤。请检查服务配置。"
    if finish_reason == "length":
        return "样例生成达到输出上限，未返回完整回复。请检查模型配置。"
    message = getattr(choice, "message", None)
    content = getattr(message, "content", None)
    if not isinstance(content, str) or not content.strip():
        return "模型未返回可用文字。请检查模型名称和服务配置。"
    return f"已生成样例（{round((perf_counter() - start) * 1000)} 毫秒）。"
