from ..base_request import BaseRequest


class GetTitanToken(BaseRequest):
    """获取 Titan 业务推送会话所需的网页 JWT（janus getAuthToken）。

    m-ws 认证用的是 /chats/getToken 的短 token（32 字符）；Titan 业务会话
    需要 janus /subSystem/getAuthToken 返回的 authToken（151 字符 JWT，
    s=17 网页端）。该 token 属于会话凭据，任何日志都不得输出其值。
    """

    def __init__(self, shop_id, user_id, channel_name="pinduoduo"):
        super().__init__(shop_id, user_id, channel_name)

    @staticmethod
    def parse_auth_token(result) -> str | None:
        """从 janus getAuthToken 响应中提取 authToken（不含值日志）。"""
        if not isinstance(result, dict):
            return None
        inner = result.get("result")
        if not isinstance(inner, dict):
            return None
        token = inner.get("authToken")
        if isinstance(token, str) and token:
            return token
        return None

    def get_auth_token(self) -> str | None:
        url = "https://mms.pinduoduo.com/janus/api/subSystem/getAuthToken"
        result = self.post(url, json_data={"subSystemId": 17})
        token = self.parse_auth_token(result)
        if token is None:
            if isinstance(result, dict):
                self.logger.error(
                    f"账号 {self.account_name} janus getAuthToken 响应缺少 authToken: "
                    f"success={result.get('success')} errorCode={result.get('errorCode')} "
                    f"errorMsg={result.get('errorMsg')}"
                )
            else:
                self.logger.error(
                    f"账号 {self.account_name} janus getAuthToken 请求失败: "
                    f"{type(result).__name__}"
                )
        return token
