"""GetTitanToken 响应解析测试（不发起网络请求）。"""
import unittest

from Channel.pinduoduo.utils.API.get_titan_token import GetTitanToken


class GetTitanTokenParseTests(unittest.TestCase):
    def test_extracts_auth_token(self):
        result = {"success": True, "errorCode": 1000000,
                  "result": {"authToken": "eyJ0token"}}
        self.assertEqual(GetTitanToken.parse_auth_token(result), "eyJ0token")

    def test_rejects_missing_result(self):
        self.assertIsNone(GetTitanToken.parse_auth_token({"success": False, "errorCode": 43001}))
        self.assertIsNone(GetTitanToken.parse_auth_token(None))
        self.assertIsNone(GetTitanToken.parse_auth_token("not-a-dict"))

    def test_rejects_blank_token(self):
        self.assertIsNone(
            GetTitanToken.parse_auth_token({"result": {"authToken": ""}}))


if __name__ == "__main__":
    unittest.main()
