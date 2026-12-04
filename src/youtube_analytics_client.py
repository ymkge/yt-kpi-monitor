import os
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from dotenv import load_dotenv

load_dotenv()

class YouTubeAnalyticsClient:
    def __init__(self, client_id=None, client_secret=None, refresh_token=None):
        self.client_id = client_id or os.getenv("YOUTUBE_OAUTH_CLIENT_ID")
        self.client_secret = client_secret or os.getenv("YOUTUBE_OAUTH_CLIENT_SECRET")
        self.refresh_token = refresh_token or os.getenv("YOUTUBE_OAUTH_REFRESH_TOKEN")

        if not all([self.client_id, self.client_secret, self.refresh_token]):
            raise ValueError(
                "YOUTUBE_OAUTH_CLIENT_ID, YOUTUBE_OAUTH_CLIENT_SECRET, and "
                "YOUTUBE_OAUTH_REFRESH_TOKEN must be set."
            )

        self.credentials = Credentials(
            token=None,
            refresh_token=self.refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=self.client_id,
            client_secret=self.client_secret,
        )

        # アクセストークンの初回更新
        self.credentials.refresh(Request())

        self.analytics = build("youtubeAnalytics", "v2", credentials=self.credentials, static_discovery=False)
        self.youtube = build("youtube", "v3", credentials=self.credentials, static_discovery=False)
        self.reporting = build("youtubeReporting", "v1", credentials=self.credentials, static_discovery=False)

    def _get_video_details(self, video_ids):
        """
        動画IDリストから動画タイトルおよび累計再生数（total_views）のマッピングを取得する。
        """
        if not video_ids:
            return {}

        details = {}
        for i in range(0, len(video_ids), 50):
            chunk = video_ids[i:i+50]
            request = self.youtube.videos().list(
                part="snippet,statistics",
                id=",".join(chunk)
            )
            response = request.execute()
            for item in response.get("items", []):
                vid = item["id"]
                title = item.get("snippet", {}).get("title", "不明な動画")
                stats = item.get("statistics", {})
                raw_views = stats.get("viewCount")
                total_views = int(raw_views) if raw_views is not None and str(raw_views).isdigit() else None
                details[vid] = {
                    "title": title,
                    "total_views": total_views
                }
        return details

    def _get_video_titles(self, video_ids):
        """
        動画IDリストから動画タイトルのマッピングを取得する（後方互換ラッパー）。
        """
        details = self._get_video_details(video_ids)
        return {vid: d["title"] for vid, d in details.items()}

    def get_top_videos(self, start_date_str, end_date_str, max_results=3):
        """
        指定期間内の動画データを取得し、再生数上位と高評価数上位の動画リストを返す。
        API側の制限（sortパラメータの制限など）を回避するため、
        再生数順で多めにデータを取得した後にPython側でソートとフィルタリングを行います。
        """
        # APIからは最も基本的な「再生数による降順ソート」で多めに取得する
        api_max_results = max(30, max_results)
        request = self.analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date_str,
            endDate=end_date_str,
            metrics="views,likes",
            dimensions="video",
            sort="-views",
            maxResults=api_max_results
        )
        response = request.execute()

        rows = response.get("rows", [])
        if not rows:
            return [], []

        # 取得したデータを一旦パース
        parsed_videos = []
        for row in rows:
            video_id = row[0]
            views = int(row[1]) if row[1] is not None else 0
            likes = int(row[2]) if row[2] is not None else 0
            parsed_videos.append({
                "video_id": video_id,
                "views": views,
                "likes": likes
            })

        # 再生数ランキング（views 降順）
        views_sorted = sorted(parsed_videos, key=lambda x: x["views"], reverse=True)[:max_results]
        
        # 高評価数ランキング（likes 降順）
        likes_sorted = sorted(parsed_videos, key=lambda x: x["likes"], reverse=True)[:max_results]

        # タイトルと累計再生数を一括取得するための動画IDを収集
        unique_video_ids = list(set(
            [v["video_id"] for v in views_sorted] + [v["video_id"] for v in likes_sorted]
        ))
        details = self._get_video_details(unique_video_ids)

        # 各リストにタイトルと累計再生数を適用
        for v in views_sorted:
            d = details.get(v["video_id"], {})
            v["title"] = d.get("title", "不明な動画")
            v["total_views"] = d.get("total_views")
        for v in likes_sorted:
            d = details.get(v["video_id"], {})
            v["title"] = d.get("title", "不明な動画")
            v["total_views"] = d.get("total_views")

        return views_sorted, likes_sorted

    def get_video_metrics(self, video_ids, start_date_str, end_date_str):
        """
        指定した動画IDリストについて、期間内の視聴回数、Premium視聴回数、登録者増分、平均視聴時間、いいね数を取得する。
        """
        if not video_ids:
            return {}

        # フィルターに指定する動画IDをカンマ区切りにする
        video_filter = ",".join(video_ids)

        metrics_str = "views,redViews,engagedViews,subscribersGained,averageViewDuration,likes"
        try:
            request = self.analytics.reports().query(
                ids="channel==MINE",
                startDate=start_date_str,
                endDate=end_date_str,
                metrics=metrics_str,
                dimensions="video",
                filters=f"video=={video_filter}"
            )
            response = request.execute()
        except Exception as e:
            print(f"::warning::Failed to query video metrics with engagedViews: {e}. Retrying without engagedViews...")
            try:
                fallback_metrics = "views,redViews,subscribersGained,averageViewDuration,likes"
                request = self.analytics.reports().query(
                    ids="channel==MINE",
                    startDate=start_date_str,
                    endDate=end_date_str,
                    metrics=fallback_metrics,
                    dimensions="video",
                    filters=f"video=={video_filter}"
                )
                response = request.execute()
            except Exception as retry_err:
                print(f"::warning::Failed to fetch video metrics: {retry_err}")
                return {}

        column_headers = response.get("columnHeaders", [])
        col_map = {h.get("name"): idx for idx, h in enumerate(column_headers) if h.get("name")}
        rows = response.get("rows", [])
        metrics_by_video = {}
        
        # 初期値で埋める（API未反映時は None を許容）
        for vid in video_ids:
            metrics_by_video[vid] = {
                "views": 0,
                "red_views": None,
                "engaged_views": None,
                "subscribers_gained": None,
                "average_view_duration": None,
                "likes": 0
            }

        if rows and "video" in col_map:
            video_idx = col_map["video"]
            for row in rows:
                vid = row[video_idx]
                if vid in metrics_by_video:
                    def _get_val(col_name, default=0, is_optional=False):
                        if col_name in col_map:
                            idx = col_map[col_name]
                            if idx < len(row) and row[idx] is not None:
                                return int(row[idx])
                        return None if is_optional else default

                    metrics_by_video[vid] = {
                        "views": _get_val("views", default=0),
                        "red_views": _get_val("redViews", is_optional=True),
                        "engaged_views": _get_val("engagedViews", is_optional=True),
                        "subscribers_gained": _get_val("subscribersGained", default=0),
                        "average_view_duration": _get_val("averageViewDuration", default=0),
                        "likes": _get_val("likes", default=0)
                    }

        return metrics_by_video

    def get_impressions_and_ctr(self, video_ids):
        """
        YouTube Reporting APIを使用して、指定された動画の直近14日分のインプレッション数とCTRを集計する。
        """
        import gzip
        import io
        import csv
        import requests
        from datetime import datetime, timezone, timedelta

        if not video_ids:
            return {}

        # 1. channel_reach_basic_a1 ジョブの確認・作成
        try:
            jobs_response = self.reporting.jobs().list().execute()
            jobs = jobs_response.get("jobs", [])
        except Exception as e:
            print(f"Warning: Failed to list Reporting API jobs: {e}")
            return {}

        job_id = None
        for job in jobs:
            if job.get("reportTypeId") == "channel_reach_basic_a1":
                job_id = job.get("id")
                break

        if not job_id:
            try:
                new_job = self.reporting.jobs().create(body={
                    "reportTypeId": "channel_reach_basic_a1",
                    "name": "Channel Reach Basic Job"
                }).execute()
                job_id = new_job.get("id")
                print(f"Created new Reporting API Job for channel_reach_basic_a1: {job_id}")
            except Exception as e:
                print(f"Warning: Failed to create Reporting API job: {e}")
            return {} # 新規作成直後はレポートデータがないため空で返す

        # 2. 直近14日以内に生成されたレポートのリストを取得
        created_after = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat().replace("+00:00", "Z")
        try:
            reports_response = self.reporting.jobs().reports().list(
                jobId=job_id,
                createdAfter=created_after
            ).execute()
            reports = reports_response.get("reports", [])
        except Exception as e:
            print(f"Warning: Failed to list reports for job {job_id}: {e}")
            return {}

        if not reports:
            return {}

        # 3. レポートのソートとダウンロード・デデュープ集計
        target_video_ids = set(video_ids)

        def _safe_int(val, default=0):
            if val is None or val == "":
                return default
            try:
                return int(val)
            except (ValueError, TypeError):
                return default

        def _safe_float(val, default=0.0):
            if val is None or val == "":
                return default
            try:
                return float(val)
            except (ValueError, TypeError):
                return default

        def _parse_create_time(r):
            ct = r.get("createTime", "")
            if not ct:
                return datetime.min.replace(tzinfo=timezone.utc)
            try:
                return datetime.fromisoformat(ct.replace("Z", "+00:00"))
            except Exception:
                return datetime.min.replace(tzinfo=timezone.utc)

        # createTime の昇順（古い順）にソートして処理することで、同一日付のデータは自然に最新値で上書きされる
        reports.sort(key=_parse_create_time)

        # key: (video_id, normalized_date), value: {"impressions": int, "ctr": float}
        daily_records = {}
        headers = {"Authorization": f"Bearer {self.credentials.token}"}

        for report in reports:
            download_url = report.get("downloadUrl")
            if not download_url:
                continue

            try:
                # credentials.tokenが期限切れの場合は自動リフレッシュされる
                if self.credentials.expired:
                    self.credentials.refresh(Request())
                    headers["Authorization"] = f"Bearer {self.credentials.token}"

                response = requests.get(download_url, headers=headers)
                response.raise_for_status()

                # GZIP 展開またはプレーンテキストとして CSV パース
                if response.content.startswith(b'\x1f\x8b'):
                    f = gzip.open(io.BytesIO(response.content), "rt", encoding="utf-8")
                else:
                    f = io.StringIO(response.content.decode("utf-8"))

                with f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        v_id = row.get("video_id")
                        if v_id in target_video_ids:
                            raw_date = str(row.get("date", "")).strip().replace("-", "")
                            if not raw_date:
                                continue
                            imprs = _safe_int(row.get("video_thumbnail_impressions"))
                            ctr = _safe_float(row.get("video_thumbnail_impressions_ctr"))
                            
                            daily_records[(v_id, raw_date)] = {
                                "impressions": imprs,
                                "ctr": ctr
                            }
            except Exception as err:
                print(f"Warning: Failed to process report {report.get('id')}: {err}")

        # 4. デデュープ後の日別レコードから全体のインプレッション数と加重平均CTRを集計
        video_stats = {vid: {"impressions": 0, "clicks_accumulated": 0.0} for vid in target_video_ids}
        for (v_id, _date), stats in daily_records.items():
            imprs = stats["impressions"]
            ctr = stats["ctr"]
            video_stats[v_id]["impressions"] += imprs
            video_stats[v_id]["clicks_accumulated"] += imprs * ctr

        result = {}
        for v_id in video_ids:
            stats = video_stats.get(v_id, {"impressions": 0, "clicks_accumulated": 0.0})
            total_imprs = stats["impressions"]
            clicks = stats["clicks_accumulated"]
            overall_ctr = round((clicks / total_imprs * 100), 2) if total_imprs > 0 else 0.0
            
            result[v_id] = {
                "impressions": total_imprs,
                "ctr": overall_ctr
            }

        return result

    def get_traffic_sources(self, start_date_str, end_date_str, max_results=5):
        """
        指定期間内のチャンネル全体のトラフィックソース（流入元）別のデータを取得する。
        """
        request = self.analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date_str,
            endDate=end_date_str,
            metrics="views,estimatedMinutesWatched",
            dimensions="insightTrafficSourceType",
            sort="-views",
            maxResults=max_results
        )
        response = request.execute()
        
        rows = response.get("rows", [])
        sources = []
        for row in rows:
            sources.append({
                "source_type": row[0],
                "views": int(row[1]) if row[1] is not None else 0,
                "watch_time_minutes": int(row[2]) if row[2] is not None else 0
            })
        return sources

    def get_audience_retention(self, video_id, start_date_str, end_date_str):
        """
        指定された動画の視聴維持率データを取得する。
        """
        request = self.analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date_str,
            endDate=end_date_str,
            metrics="audienceWatchRatio",
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video_id}"
        )
        response = request.execute()
        
        rows = response.get("rows", [])
        # elapsedVideoTimeRatio でソート（昇順）
        sorted_rows = sorted(rows, key=lambda x: float(x[0]))
        
        retention_data = []
        for row in sorted_rows:
            retention_data.append({
                "ratio": float(row[0]),
                "retention_percentage": float(row[1]) * 100.0 if row[1] is not None else 0.0
            })
        return retention_data

    def get_subscriber_views(self, start_date_str, end_date_str):
        """
        指定期間内のチャンネル登録者・未登録者別の視聴回数と視聴時間を取得する。
        """
        request = self.analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date_str,
            endDate=end_date_str,
            metrics="views,estimatedMinutesWatched",
            dimensions="subscribedStatus"
        )
        response = request.execute()
        
        rows = response.get("rows", [])
        sub_views = {}
        for row in rows:
            status = row[0] # 'SUBSCRIBED' or 'UNSUBSCRIBED'
            sub_views[status] = {
                "views": int(row[1]) if row[1] is not None else 0,
                "watch_time_minutes": int(row[2]) if row[2] is not None else 0
            }
        return sub_views

    @staticmethod
    def select_top_ctr_videos(candidates, primary_min_impr=3000, fallback_min_impr=1500, limit=3):
        """
        CTR Top N 動画を選出する（二段階フォールバック方式）。
        1. impressions >= primary_min_impr の動画から CTR 降順で最大 limit 件を選出（is_ctr_fallback=False）。
        2. limit 件に満たない場合、fallback_min_impr <= impressions < primary_min_impr から不足分を補完（is_ctr_fallback=True）。
        """
        if not candidates or limit <= 0:
            return []

        selected = []
        seen_ids = set()

        def _append_sorted(filtered_items, is_fallback):
            sorted_items = sorted(
                filtered_items,
                key=lambda x: (x.get("ctr") or 0.0),
                reverse=True
            )
            for item in sorted_items:
                if len(selected) >= limit:
                    break
                vid = item.get("video_id")
                if vid and vid in seen_ids:
                    continue
                if vid:
                    seen_ids.add(vid)
                copied = dict(item)
                copied["is_ctr_fallback"] = is_fallback
                selected.append(copied)

        primary_candidates = [
            v for v in candidates
            if (v.get("ctr") or 0.0) > 0 and (v.get("impressions") or 0) >= primary_min_impr
        ]
        _append_sorted(primary_candidates, is_fallback=False)

        if len(selected) < limit and fallback_min_impr < primary_min_impr:
            fallback_candidates = [
                v for v in candidates
                if (v.get("ctr") or 0.0) > 0
                and fallback_min_impr <= (v.get("impressions") or 0) < primary_min_impr
            ]
            _append_sorted(fallback_candidates, is_fallback=True)

        return selected

