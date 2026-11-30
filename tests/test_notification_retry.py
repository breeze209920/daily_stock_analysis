# -*- coding: utf-8 -*-
"""
审计 M11：通知渠道传输层重试原语（``src/notification_sender/_retry.py``）
与渠道接入的行为测试。

口径与 telegram 既有重试一致：
- 传输错误（ConnectionError/Timeout）/ HTTP 429 / HTTP >= 500 → 指数退避重试；
- 业务级错误（钉钉 errcode!=0、PushPlus code!=200、Slack ok=false、HTTP 4xx）
  → 不重试，由调用方按响应体判定。
"""

import unittest
from unittest.mock import MagicMock, patch

import requests

from src.notification_sender._retry import send_with_retry


def _response(status_code=200, headers=None, text=""):
    response = MagicMock()
    response.status_code = status_code
    response.headers = headers or {}
    response.text = text
    return response


class TestSendWithRetry(unittest.TestCase):
    def _run(self, side_effects, **kwargs):
        request_fn = MagicMock(side_effect=side_effects)
        sleeps = []
        result = send_with_retry(
            request_fn, describe="test", sleep=sleeps.append, **kwargs
        )
        return result, request_fn, sleeps

    def test_success_first_attempt_no_retry(self):
        response, request_fn, sleeps = self._run([_response(200)])
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 200)
        request_fn.assert_called_once()
        self.assertEqual(sleeps, [])

    def test_transport_error_then_success(self):
        result, request_fn, sleeps = self._run(
            [requests.exceptions.ConnectionError("boom"), _response(200)]
        )
        self.assertIsNotNone(result)
        self.assertEqual(request_fn.call_count, 2)
        # 指数退避：2s（base_delay ** 1）
        self.assertEqual(sleeps, [2.0])

    def test_transport_error_exhaust_returns_none(self):
        error = requests.exceptions.Timeout("timeout")
        result, request_fn, sleeps = self._run([error, error, error])
        self.assertIsNone(result)
        self.assertEqual(request_fn.call_count, 3)
        self.assertEqual(sleeps, [2.0, 4.0])

    def test_429_respects_retry_after_header(self):
        result, request_fn, sleeps = self._run(
            [
                _response(429, headers={"Retry-After": "7"}),
                _response(200),
            ],
            retry_after_header="Retry-After",
        )
        self.assertIsNotNone(result)
        self.assertEqual(request_fn.call_count, 2)
        self.assertEqual(sleeps, [7.0])

    def test_429_without_header_uses_backoff(self):
        result, request_fn, sleeps = self._run([_response(429), _response(200)])
        self.assertIsNotNone(result)
        self.assertEqual(sleeps, [2.0])

    def test_429_exhaust_returns_response_for_caller(self):
        # 耗尽后返回 429 响应本身，让调用方走业务判定路径
        result, request_fn, sleeps = self._run([_response(429), _response(429), _response(429)])
        self.assertIsNotNone(result)
        self.assertEqual(result.status_code, 429)
        self.assertEqual(sleeps, [2.0, 4.0])

    def test_5xx_then_success_retries(self):
        result, request_fn, sleeps = self._run([_response(503), _response(200)])
        self.assertIsNotNone(result)
        self.assertEqual(request_fn.call_count, 2)
        self.assertEqual(sleeps, [2.0])

    def test_4xx_not_retried(self):
        result, request_fn, sleeps = self._run([_response(400)])
        self.assertIsNotNone(result)
        self.assertEqual(result.status_code, 400)
        request_fn.assert_called_once()
        self.assertEqual(sleeps, [])


class TestDingtalkRetryIntegration(unittest.TestCase):
    """钉钉接入重试后：传输层瞬时失败可恢复；业务错误不重试。"""

    def setUp(self):
        from src.config import Config
        from src.notification_sender.dingtalk_sender import DingtalkSender

        self.config = Config()
        self.config.dingtalk_webhook_url = "https://oapi.dingtalk.com/robot/send?access_token=test"
        self.config.dingtalk_secret = ""
        self.sender = DingtalkSender(self.config)

    @patch("src.notification_sender._retry.time.sleep")
    @patch("src.notification_sender.dingtalk_sender.requests.post")
    def test_connection_error_then_success(self, mock_post, mock_sleep):
        ok = MagicMock()
        ok.status_code = 200
        ok.json.return_value = {"errcode": 0, "errmsg": "ok"}
        mock_post.side_effect = [
            requests.exceptions.ConnectionError("transient"),
            ok,
        ]
        self.assertTrue(self.sender.send_to_dingtalk("content"))
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(2.0)

    @patch("src.notification_sender._retry.time.sleep")
    @patch("src.notification_sender.dingtalk_sender.requests.post")
    def test_business_error_not_retried(self, mock_post, mock_sleep):
        bad = MagicMock()
        bad.status_code = 200
        bad.json.return_value = {"errcode": 310000, "errmsg": "invalid token"}
        mock_post.return_value = bad
        self.assertFalse(self.sender.send_to_dingtalk("content"))
        self.assertEqual(mock_post.call_count, 1)
        mock_sleep.assert_not_called()


class TestSlackWebhookStatusJudgment(unittest.TestCase):
    """审计 M11：Webhook 成功判定从 body=="ok" 改为 HTTP 200。"""

    def setUp(self):
        from src.config import Config
        from src.notification_sender.slack_sender import SlackSender

        self.config = Config()
        self.config.slack_webhook_url = "https://hooks.slack.com/services/T/B/X"
        self.config.slack_bot_token = None
        self.config.slack_channel_id = None
        self.config.webhook_verify_ssl = True
        self.sender = SlackSender(self.config)

    @patch("src.notification_sender.slack_sender.requests.post")
    def test_200_with_non_standard_body_succeeds(self, mock_post):
        # 行为变更：200 但 body 非 "ok"（如经代理改写）→ 以前误判失败，现判定成功
        mock_post.return_value = _response(200, text="accepted by gateway")
        self.assertTrue(self.sender.send_to_slack("content"))
        mock_post.assert_called_once()

    @patch("src.notification_sender.slack_sender.requests.post")
    def test_500_retried_then_success(self, mock_post):
        mock_post.side_effect = [_response(503), _response(200, text="ok")]
        with patch("src.notification_sender._retry.time.sleep"):
            self.assertTrue(self.sender.send_to_slack("content"))
        self.assertEqual(mock_post.call_count, 2)

    @patch("src.notification_sender.slack_sender.requests.post")
    def test_500_exhaust_fails(self, mock_post):
        mock_post.return_value = _response(500)
        with patch("src.notification_sender._retry.time.sleep"):
            self.assertFalse(self.sender.send_to_slack("content"))
        self.assertEqual(mock_post.call_count, 3)


class TestPushplusRetryIntegration(unittest.TestCase):
    def setUp(self):
        from src.config import Config
        from src.notification_sender.pushplus_sender import PushplusSender

        self.config = Config()
        self.config.pushplus_token = "test_token"
        self.config.pushplus_topic = None
        self.config.pushplus_max_bytes = 20000
        self.sender = PushplusSender(self.config)

    @patch("src.notification_sender._retry.time.sleep")
    @patch("src.notification_sender.pushplus_sender.requests.post")
    def test_timeout_then_success(self, mock_post, mock_sleep):
        ok = MagicMock()
        ok.status_code = 200
        ok.json.return_value = {"code": 200, "msg": "ok"}
        mock_post.side_effect = [requests.exceptions.Timeout("slow"), ok]
        self.assertTrue(self.sender.send_to_pushplus("content", title="t"))
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(2.0)

    @patch("src.notification_sender._retry.time.sleep")
    @patch("src.notification_sender.pushplus_sender.requests.post")
    def test_business_error_not_retried(self, mock_post, mock_sleep):
        bad = MagicMock()
        bad.status_code = 200
        bad.json.return_value = {"code": 903, "msg": "invalid token"}
        mock_post.return_value = bad
        self.assertFalse(self.sender.send_to_pushplus("content", title="t"))
        self.assertEqual(mock_post.call_count, 1)
        mock_sleep.assert_not_called()


class TestWechatRetryIntegration(unittest.TestCase):
    def setUp(self):
        from src.config import Config
        from src.notification_sender.wechat_sender import WechatSender

        self.config = Config()
        self.config.wechat_webhook_url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test"
        self.config.webhook_verify_ssl = True
        self.sender = WechatSender(self.config)

    @patch("src.notification_sender._retry.time.sleep")
    @patch("src.notification_sender.wechat_sender.requests.post")
    def test_connection_error_then_success(self, mock_post, mock_sleep):
        ok = MagicMock()
        ok.status_code = 200
        ok.json.return_value = {"errcode": 0, "errmsg": "ok"}
        mock_post.side_effect = [requests.exceptions.ConnectionError("x"), ok]
        self.assertTrue(self.sender.send_to_wechat("content"))
        self.assertEqual(mock_post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
