import unittest
from unittest.mock import MagicMock, patch
import os

from src.gemini_client import GeminiClient
from google.genai.errors import APIError

class TestGeminiClientFallback(unittest.TestCase):
    @patch("src.gemini_client.genai.Client")
    def test_client_initializes_with_v1beta_api_version(self, mock_client_cls):
        """-latest エイリアスが google-genai v3.x でも 404 にならないよう v1beta が明示指定されること"""
        GeminiClient(api_key="dummy_key")
        mock_client_cls.assert_called_once()
        http_options = mock_client_cls.call_args.kwargs.get("http_options")
        self.assertIsNotNone(http_options)
        self.assertEqual(http_options.api_version, "v1beta")

    @patch.dict(os.environ, {
        "GEMINI_API_KEY": "dummy_key",
        "GEMINI_MODEL": "invalid-primary-model",
        "GEMINI_FALLBACK_MODEL": "safe-fallback-model"
    })
    @patch("src.gemini_client.genai.Client")
    def test_immediate_fallback_on_non_retryable_error(self, mock_client_cls):
        """一次モデルが404などの非リトライ例外を返した場合、直ちに二次モデルへフォールバックして成功すること"""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        # APIError(404) をシミュレート
        err_404 = APIError(404, {"error": {"code": 404, "message": "Model not found"}})

        # 1回目の呼び出し（一次モデル）は404、2回目（二次モデル）は成功レスポンス
        mock_success_resp = MagicMock()
        mock_success_resp.text = "成功アドバイス"

        def mock_generate_content(model, contents, config=None):
            if model == "invalid-primary-model":
                raise err_404
            elif model == "safe-fallback-model":
                return mock_success_resp
            raise ValueError(f"Unexpected model: {model}")

        mock_client.models.generate_content.side_effect = mock_generate_content

        gc = GeminiClient(api_key="dummy_key")
        result = gc._generate_with_retry("test prompt")

        self.assertEqual(result, "成功アドバイス")
        # 一次モデルは1回で即座に打ち切られ（2回目の試行なし）、二次モデルが呼ばれたこと
        self.assertEqual(mock_client.models.generate_content.call_count, 2)
        call_models = [c[1]["model"] for c in mock_client.models.generate_content.call_args_list]
        self.assertEqual(call_models, ["invalid-primary-model", "safe-fallback-model"])

    @patch.dict(os.environ, {
        "GEMINI_API_KEY": "dummy_key",
        "GEMINI_MODEL": "primary-model",
        "GEMINI_FALLBACK_MODEL": "fallback-model"
    })
    @patch("time.sleep", return_value=None)
    @patch("src.gemini_client.genai.Client")
    def test_retry_on_503_and_fallback(self, mock_client_cls, mock_sleep):
        """一次モデルが503過負荷を返し続けた場合、リトライ後に二次モデルへフォールバックして成功すること"""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        err_503 = APIError(503, {"error": {"code": 503, "message": "High demand"}})

        mock_success_resp = MagicMock()
        mock_success_resp.text = "フォールバック成功"

        def mock_generate_content(model, contents, config=None):
            if model == "primary-model":
                raise err_503
            elif model == "fallback-model":
                return mock_success_resp
            raise ValueError(f"Unexpected model: {model}")

        mock_client.models.generate_content.side_effect = mock_generate_content

        gc = GeminiClient(api_key="dummy_key")
        result = gc._generate_with_retry("test prompt")

        self.assertEqual(result, "フォールバック成功")
        # primaryで2回試行された後、fallbackで1回呼ばれて成功（計3回）
        self.assertEqual(mock_client.models.generate_content.call_count, 3)

    @patch("src.gemini_client.genai.Client")
    def test_strategy_advice_prompts_include_3000_impressions_threshold(self, mock_client_cls):
        """週次・月次プロンプト内のCTR参考値基準がデフォルト3,000回未満になっていること"""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_resp = MagicMock()
        mock_resp.text = "アドバイス"
        mock_client.models.generate_content.return_value = mock_resp

        gc = GeminiClient(api_key="dummy_key")
        gc.generate_strategy_advice("KPI", view_growth=2000, current_subscribers=200)
        weekly_prompt = mock_client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("インプレッション3,000回未満", weekly_prompt)

        gc.generate_monthly_strategy_advice("KPI", "AUD", "TRAF", current_subscribers=200)
        monthly_prompt = mock_client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("インプレッション数が3,000回未満", monthly_prompt)

if __name__ == "__main__":
    unittest.main()
