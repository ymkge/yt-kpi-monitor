import unittest
from unittest.mock import MagicMock, patch
from src.youtube_analytics_client import YouTubeAnalyticsClient

class TestYouTubeAnalyticsClient(unittest.TestCase):
    @patch("src.youtube_analytics_client.Credentials")
    @patch("src.youtube_analytics_client.build")
    def setUp(self, mock_build, mock_credentials):
        mock_creds_instance = MagicMock()
        mock_credentials.return_value = mock_creds_instance

        self.mock_analytics = MagicMock()
        self.mock_youtube = MagicMock()
        self.mock_reporting = MagicMock()

        def build_side_effect(service, version, credentials=None, static_discovery=False):
            if service == "youtubeAnalytics":
                return self.mock_analytics
            elif service == "youtube":
                return self.mock_youtube
            elif service == "youtubeReporting":
                return self.mock_reporting
            return MagicMock()

        mock_build.side_effect = build_side_effect

        self.client = YouTubeAnalyticsClient(
            client_id="dummy_client_id",
            client_secret="dummy_client_secret",
            refresh_token="dummy_refresh_token"
        )

    def test_get_video_details_and_titles(self):
        """_get_video_details でタイトルと累計再生数が正しくパースされ、_get_video_titles の互換動作も維持されること"""
        mock_req = MagicMock()
        mock_req.execute.return_value = {
            "items": [
                {
                    "id": "vid_1",
                    "snippet": {"title": "動画1"},
                    "statistics": {"viewCount": "860", "likeCount": "7"}
                },
                {
                    "id": "vid_2",
                    "snippet": {"title": "動画2"},
                    "statistics": {} # viewCount なし
                }
            ]
        }
        self.mock_youtube.videos().list.return_value = mock_req

        details = self.client._get_video_details(["vid_1", "vid_2"])

        self.assertEqual(len(details), 2)
        self.assertEqual(details["vid_1"]["title"], "動画1")
        self.assertEqual(details["vid_1"]["total_views"], 860)

        self.assertEqual(details["vid_2"]["title"], "動画2")
        self.assertIsNone(details["vid_2"]["total_views"])

        # _get_video_titles の互換ラッパー検証
        titles = self.client._get_video_titles(["vid_1", "vid_2"])
        self.assertEqual(titles["vid_1"], "動画1")
        self.assertEqual(titles["vid_2"], "動画2")

    def test_get_video_details_empty(self):
        """video_ids が空の場合は空辞書を返すこと"""
        self.assertEqual(self.client._get_video_details([]), {})
        self.assertEqual(self.client._get_video_titles([]), {})

    def test_get_traffic_sources_uses_insight_dimension(self):
        """get_traffic_sources が YouTube Analytics API v2 の insightTrafficSourceType を指定すること"""
        mock_req = MagicMock()
        mock_req.execute.return_value = {
            "rows": [
                ["YT_SEARCH", 120, 450],
                ["SUGGESTED", 80, 300],
            ]
        }
        self.mock_analytics.reports().query.return_value = mock_req

        sources = self.client.get_traffic_sources("2026-11-01", "2026-11-30", max_results=5)

        self.mock_analytics.reports().query.assert_called_with(
            ids="channel==MINE",
            startDate="2026-11-01",
            endDate="2026-11-30",
            metrics="views,estimatedMinutesWatched",
            dimensions="insightTrafficSourceType",
            sort="-views",
            maxResults=5
        )
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0], {"source_type": "YT_SEARCH", "views": 120, "watch_time_minutes": 450})

if __name__ == "__main__":
    unittest.main()
