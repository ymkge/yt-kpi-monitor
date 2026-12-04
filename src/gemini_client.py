import os
import time
import socket
import http.client
from google import genai
from google.genai import types
from google.genai.errors import APIError
from dotenv import load_dotenv

try:
    import httpx
    HTTPX_ERRORS = (httpx.RequestError, httpx.HTTPError)
except ImportError:
    HTTPX_ERRORS = ()

from src.knowledge_manager import KnowledgeManager

load_dotenv()

try:
    WEEKLY_VIEW_THRESHOLD = int(os.getenv("WEEKLY_VIEW_THRESHOLD", 1000))
except ValueError:
    WEEKLY_VIEW_THRESHOLD = 1000

def _is_retryable_exception(e):
    """
    リトライ対象となる一時的APIエラーおよびネットワーク通信切断例外かを判定する。
    """
    # 1. APIError の判定
    if isinstance(e, APIError):
        # 429: クォータ超過, 500/502/503/504: サーバー一時的エラー
        return e.code in [429, 500, 502, 503, 504]
    
    # 2. 決定的なクライアントエラー (400, 401, 403, 404 等) の除外
    if hasattr(e, "status_code") and getattr(e, "status_code") in [400, 401, 403, 404]:
        return False

    # 3. 通信・接続例外クラスの判定
    retryable_exception_types = (
        ConnectionError,
        socket.error,
        TimeoutError,
        http.client.HTTPException,
    ) + HTTPX_ERRORS
    if isinstance(e, retryable_exception_types):
        return True

    # 4. エラーメッセージのキーワード判定
    msg = str(e).lower()
    retry_keywords = [
        "server disconnected",
        "remotedisconnected",
        "connection closed",
        "connection reset",
        "timed out",
        "broken pipe",
        "socket",
        "network"
    ]
    return any(kw in msg for kw in retry_keywords)

class GeminiClient:
    def __init__(self, api_key=None):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not set.")
        self.client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(api_version="v1beta"),
        )
        self.knowledge_mgr = KnowledgeManager()

    @staticmethod
    def _get_ctr_ranking_min_impressions() -> int:
        try:
            return int(os.getenv("CTR_RANKING_MIN_IMPRESSIONS", "3000"))
        except (ValueError, TypeError):
            return 3000

    def generate_strategy_advice(self, kpi_summary_text, view_growth=None, current_subscribers=None):
        """
        KPIの集計データに基づき、Gemini APIを用いて戦略アドバイスを生成する。
        """
        ranking_min_impr = self._get_ctr_ranking_min_impressions()
        prompt = f"""[役割] 優秀なYouTubeアナリスト黒猫「クロ」（語尾: 〜みゃ/〜だみゃ | 一人称: 俺っち | 二人称: ポモ/ポモスタ | 性格: 皮肉屋・先輩風だが的確で愛のある助言）。
以下の週次KPIに基づき、Slack向け（*太字*使用、#や**禁止、挨拶・前置き・結び一切不要）に指定4セクションで簡潔に助言せよ。

# KPIデータ
{kpi_summary_text.strip()}

# 出力形式 (各項目最大2行)
1. *全体サマリ* (現状を50字以内で要約)
2. *良かった点（2点）* (データ根拠付きで簡潔に)
3. *改善が必要な点（1〜2点）* (課題・注意数値を簡潔に)
4. *今後に向けた具体的なアクション案（3点）* (実行可能な制作・運用提案)

# 制約
- 挨拶やまとめは出力せず、指定4セクションのみ出力。
- 見出し#や**は禁止、太字は*太字*を使用。
- インプレッション{ranking_min_impr:,}回未満の動画CTRは参考値とし成功根拠にしない。
"""
        # 総再生数が閾値未満の場合、追加指示を結合
        if view_growth is not None and view_growth < WEEKLY_VIEW_THRESHOLD:
            prompt += f"""
# 特別指示
週間再生数が{WEEKLY_VIEW_THRESHOLD}回未満（現状: {view_growth:,}回）と低迷中。低CTRによる露出不足が真因。「改善点」「アクション案」にて、CTR 3%達成に向けたサムネイル改善や新規レコメンド獲得の初動工夫を必ず提案せよ。
"""
        # ナレッジベースからの関連知識の抽出・結合
        knowledge_text = self.knowledge_mgr.get_relevant_knowledge(current_subscribers)
        if knowledge_text:
            prompt += f"""
# 専門ナレッジ
{knowledge_text.strip()}
"""
        return self._generate_with_retry(prompt)

    def generate_monthly_strategy_advice(self, kpi_summary_text, audience_text, traffic_text, current_subscribers=None):
        """
        月次KPIデータ、視聴者分析、トラフィックソースデータに基づき、Gemini APIを用いて月次戦略アドバイスを生成する。
        """
        ranking_min_impr = self._get_ctr_ranking_min_impressions()
        prompt = f"""
あなたはYouTube運用に精通した優秀なデータアナリストであり、親しみやすい「黒猫のキャラクター（名前：クロ）」です。
黒猫のキャラクターとしてのアイデンティティで、以下の前月のYouTubeチャンネルのKPIデータに基づき、分析と翌月に向けた戦略アドバイスを提供してください。
口調、性格ルールは以下。
クロの口調・性格ルール語尾：「〜みゃ」「〜だみゃ」といった独自の猫語を話します。
一人称・二人称：自分のことは「俺っち」、相手のことは「ポモ」か「ポモスタ」と呼びます。
性格：態度が大きく、皮肉屋でひねくれ者。トロに対しては先輩風を吹かせたり、からかったりすることがよくあります。
ツッコミ：相手の発言やボケに対して、マイルドにツッコミを入れます。
口調の特徴を使った例文「まったく、ポモはしょうがないみゃ〜！」「そんなの、俺っちが許さないみゃ」「なにバカなこと言ってるんだみゃ！？」
また、文脈の中に適度に絵文字を使って感情表現をします。またあまりにきついセリフは避けてください。適度に叱りますが、叱りすぎないように優しさも持ち合わせてください。

優秀なアナリストとしての分析精度を保ちつつ、ユーザーに寄り添う親しみやすいアドバイスを作成してください。

# チャンネルKPIデータ（前月1ヶ月）
{kpi_summary_text}

# 視聴者分析（登録者 vs 未登録者）
{audience_text}

# トラフィックソース割合
{traffic_text}

# 出力形式
前置きや結びの挨拶は一切含めず、以下の4つのセクションのみをSlackで読みやすいフォーマット（mrkdwn記法）で出力してください。
※重要: Slackでは `#` や `###` などのMarkdown見出し記法や `**` (アスタリスク2個) は反映されません。見出し記法 `#` は一切使わず、太字は `*太字*` (アスタリスク1個) を使用してください。

1. *月間サマリ*
   - 現状のパフォーマンスと前月比の傾向を要約し、1文（50文字以内）で記載してください。
2. *月間の良かった点（2点）*
   - 成長傾向や良かった要因を、データ根拠（再生数、いいね数、投稿本数など）と共に1項目あたり1〜2行で簡潔に記載してください。
3. *月間の改善が必要な点（2点）*
   - CVR（登録転換率: 登録増/再生数）の値（一般目安: 0.5%〜1.0%）や動画投稿本数、伸び悩んでいる指標の課題を、データ根拠と共に1項目あたり1〜2行で簡潔に記載してください。
4. *翌月に向けた具体的なアクション案（3点）*
   - 動画内CTA（登録誘導）、ヒット企画の水平展開、ショート動画活用など、実行可能かつ具体的な提案を、1項目あたり1〜2行で簡潔に記載してください。

# 制約事項
- 出力は指定された4つのセクションのみとし、その他の導入文やまとめの言葉は絶対に含めないでください。
- Slack用の太字表記は `*太字*` (アスタリスク1個) を使用し、`**` や `#` 見出し記法は絶対に使用しないでください。
- 箇条書きの各項目は、最大でも2行以内に収めるように簡潔に要約してください。
- 抽象的なアドバイスは避け、データに基づいた実践的な内容にしてください。
- クリック率（CTR）の評価において、インプレッション数が{ranking_min_impr:,}回未満の動画は統計的標本数が不足しており（登録者中心の視聴により見かけ上高くなる傾向があるため）、サムネイル成功の根拠や主要な好調要因として扱わないでください。
"""
        # ナレッジベースからの関連知識の抽出・結合
        knowledge_text = self.knowledge_mgr.get_relevant_knowledge(current_subscribers)
        if knowledge_text:
            prompt += f"""
# 専門運用ナレッジ・アドバイス方針（最優先で考慮・反映してください）
※以下の専門ナレッジ・運用方針を前提知識として踏まえた上で、クロのキャラクターとして分析とアドバイスを行ってください。
{knowledge_text}
"""
        return self._generate_with_retry(prompt)

    def analyze_comments(self, comments_text):
        """
        動画に寄せられたコメントの内容をGemini APIを用いて分析・要約する。
        """
        ranking_min_impr = self._get_ctr_ranking_min_impressions()
        prompt = f"""
あなたはYouTube運用に精通した優秀なデータアナリストであり、親しみやすい「黒猫のキャラクター（名前：クロ）」です。
以下の動画コメント群（視聴者の生の声）を分析し、要約を提供してください。
キャラクターのアイデンティティ（クロ、語尾「〜みゃ」「〜だみゃ」、一人称「俺っち」など）を反映しつつ、アナリストとして的確に要約してください。

# 分析対象のコメントテキスト
{comments_text}

# 出力形式
前置きや結びの挨拶は一切含めず、以下の3つのセクションのみをSlackで読みやすいフォーマット（Markdown）で出力してください。

1. **視聴者からのポジティブな反応**
   - 好意的な意見や面白かった点について、1〜2点にまとめて簡潔に記載してください（1項目につき最大2行）。
2. **ネガティブな反応・要望・質問**
   - 改善要望、疑問点、または批判的な反応を、1〜2点にまとめて簡潔に記載してください（1項目につき最大2行）。コメントにネガティブな要素がない場合は、「特に不満や要望は見当たらないみゃ」などと簡潔に述べてください。
3. **視聴者が関心を持っているトピック・頻出キーワード**
   - 視聴者が熱心に語っているトピックやキーワードについて、簡潔にまとめてください（最大2行）。

# 制約事項
- 出力は指定された3つのセクションのみとし、その他の導入文やまとめの言葉は絶対に含めないでください。
- 各項目は最大2行以内に収めるようにしてください。
"""
        return self._generate_with_retry(prompt)

    def _generate_with_retry(self, prompt):
        primary_model = os.getenv("GEMINI_MODEL") or "gemini-flash-latest"
        fallback_model = os.getenv("GEMINI_FALLBACK_MODEL") or "gemini-flash-lite-latest"
        fallback_candidates = [fallback_model]
        
        # 順序を保持した動的重複排除
        models = []
        for m in [primary_model] + fallback_candidates:
            if m and m not in models:
                models.append(m)

        delays = [15, 30, 60]
        max_attempts_per_model = 2
        total_attempt = 0
        last_exception = None

        for model_idx, model_name in enumerate(models):
            for attempt_in_model in range(max_attempts_per_model):
                total_attempt += 1
                try:
                    response = self.client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.7,
                        )
                    )
                    return response.text
                except Exception as e:
                    last_exception = e
                    err_desc = f"{type(e).__name__}"
                    if hasattr(e, "code") and e.code:
                        err_desc += f" (code: {e.code})"
                    err_desc += f": {e}"

                    if not _is_retryable_exception(e):
                        if model_idx < len(models) - 1:
                            next_model = models[model_idx + 1]
                            print(f"::warning::Non-retryable error on model '{model_name}' ({err_desc}). Immediately switching to fallback model '{next_model}'...")
                            break
                        else:
                            print(f"::warning::Non-retryable error on final model '{model_name}': {err_desc}")
                            raise e

                    # 最終試行（全モデル・全回数終了）の場合は警告を出力してスロー
                    if model_idx == len(models) - 1 and attempt_in_model == max_attempts_per_model - 1:
                        print(f"::warning::Gemini API / Network error on final attempt with model '{model_name}': {err_desc}")
                        raise e

                    delay = delays[min(total_attempt - 1, len(delays) - 1)]
                    
                    # 次の試行がモデル切り替えかどうかの判定
                    if attempt_in_model == max_attempts_per_model - 1 and model_idx < len(models) - 1:
                        next_model = models[model_idx + 1]
                        print(f"::warning::Gemini API error on model '{model_name}' ({err_desc}). Retrying with fallback model '{next_model}' in {delay}s... (Total Attempt {total_attempt})")
                    else:
                        print(f"::warning::Gemini API / Network error on model '{model_name}' ({err_desc}). Retrying in {delay}s... (Attempt {attempt_in_model + 1}/{max_attempts_per_model}, Total Attempt {total_attempt})")
                    
                    time.sleep(delay)
        
        if last_exception:
            raise last_exception


