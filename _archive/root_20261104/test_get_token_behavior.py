import unittest
from unittest.mock import Mock

from Channel.pinduoduo.utils.API.get_token import GetToken


class GetTokenBehaviorTests(unittest.TestCase):
    def test_session_expired_token_response_is_nonfatal(self):
        client = GetToken("shop", "user")
        client.post = Mock(return_value={"error_code": 43001, "error_msg": "会话已过期"})
        client.logger = Mock()

        self.assertIsNone(client.get_token())
        client.logger.warning.assert_called_once()
        client.logger.error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
