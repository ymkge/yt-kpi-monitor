import unittest
from unittest.mock import MagicMock, patch
from src.bigquery_client import BigQueryClient


class TestBigQueryClient(unittest.TestCase):
    @patch("src.bigquery_client.bigquery.Client")
    def setUp(self, mock_bq_client_cls):
        self.mock_bq_client = MagicMock()
        mock_bq_client_cls.return_value = self.mock_bq_client
        self.client = BigQueryClient(project_id="test_proj", dataset_id="test_ds")

    def test_save_video_kpis_bulk_delete(self):
        """save_video_kpis が動画ごとにループせず1回のバルク DELETE クエリを発行し重複IDを排除すること"""
        videos_kpis = [
            {
                "video_id": "vid_1",
                "title": "動画1",
                "published_at": "2026-11-01T00:00:00Z",
                "metrics": {"views": 100, "likes": 5}
            },
            {
                "video_id": "vid_2",
                "title": "動画2",
                "published_at": "2026-11-02T00:00:00Z",
                "metrics": {"views": 200, "likes": 10}
            },
            {
                "video_id": "vid_1",  # 重複ID
                "title": "動画1",
                "published_at": "2026-11-01T00:00:00Z",
                "metrics": {"views": 100, "likes": 5}
            }
        ]

        mock_query_job = MagicMock()
        self.mock_bq_client.query.return_value = mock_query_job
        mock_load_job = MagicMock()
        self.mock_bq_client.load_table_from_json.return_value = mock_load_job

        self.client.save_video_kpis(videos_kpis)

        # DELETE クエリは1回のみ実行されること
        self.assertEqual(self.mock_bq_client.query.call_count, 1)
        query_sql, kwargs = self.mock_bq_client.query.call_args[0][0], self.mock_bq_client.query.call_args[1]
        self.assertIn("IN UNNEST(@video_ids)", query_sql)

        job_config = kwargs["job_config"]
        video_ids_param = [p for p in job_config.query_parameters if p.name == "video_ids"][0]
        self.assertEqual(video_ids_param.values, ["vid_1", "vid_2"])

        # ロードジョブが1回実行されること
        self.mock_bq_client.load_table_from_json.assert_called_once()
        mock_query_job.result.assert_called_once()
        mock_load_job.result.assert_called_once()

    def test_save_video_kpis_empty(self):
        """空リストの場合は BigQuery クエリおよびロードを実行しないこと"""
        self.client.save_video_kpis([])
        self.mock_bq_client.query.assert_not_called()
        self.mock_bq_client.load_table_from_json.assert_not_called()


if __name__ == "__main__":
    unittest.main()
