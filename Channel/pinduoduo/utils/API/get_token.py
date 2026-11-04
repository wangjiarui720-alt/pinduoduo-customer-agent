from ..base_request import BaseRequest


class GetToken(BaseRequest):
    def __init__(self, shop_id, user_id, channel_name="pinduoduo"):
        super().__init__(shop_id, user_id, channel_name)

    def get_token(self):
        """
        根据提供的店铺名获取对应的token
        Returns:
            str: 成功返回token字符串
            None: 获取失败返回None
        """
        url = "https://mms.pinduoduo.com/chats/getToken"
        payload = {'version': '3'}

        result = self.post(url, data=payload)
        
        if result:
            # 处理响应
            if 'token' in result:
                return result['token']
            elif 'result' in result and 'token' in result['result']:
                return result['result']['token']
            elif isinstance(result, dict) and result.get('error_code') == 43001:
                # 当前客服 WebSocket 可在浏览器会话下继续建立连接；
                # 不把平台 token 接口的失效响应伪装成应用崩溃，但保留明确告警。
                self.logger.warning(
                    f"账号 {self.account_name} 平台 token 接口返回会话过期，"
                    "继续使用当前会话尝试建立 WebSocket"
                )
            else:
                self.logger.error(f"账号 {self.account_name} 无法从响应中获取token: {result}")
        
        return None



