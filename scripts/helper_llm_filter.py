#!/usr/bin/env python3
"""Local LLM (llama.cpp llama-server) text classifier for distinguishing official Japanese brand CMs from reuploads."""

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from pydantic import BaseModel, Field, ValidationError

DEFAULT_LLM_BASE_URL = "http://127.0.0.1:8080"

# Official verdicts lose confidence once more than this share of the video
# description is non-Japanese. Shorter descriptions are too small to judge.
MAX_NON_JAPANESE_SHARE = 0.5
MIN_DESCRIPTION_UNITS = 10

URL_PATTERN = re.compile(r"https?://\S+|www\.\S+|\S+@\S+|[\w-]+(?:\.[\w-]+)+(?:/\S*)?", re.ASCII)
KANA_PATTERN = re.compile(r"[\u3041-\u309f\u30a1-\u30fa\uff66-\uff9f]")
JAPANESE_PATTERN = re.compile(
    r"[\u3005\u3041-\u309f\u30a1-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]"
)
WORD_PATTERN = re.compile(r"[^\W\d_]+")

# Japanese on purpose: on 146 reviewed videos it made 7 mistakes, versus 15 for the same
# rules in English, and it is less overconfident. See docs/notes.md.
TEXT_SYSTEM_INSTRUCTION = """\
あなたはYouTubeの動画とチャンネルを評価し、その動画が日本の企業・ブランド自身の公式チャンネルで公開された公式コマーシャル（TVCM、WebCM、ブランドムービー）なのか、それとも非公式の転載、テレビ録画、総集編、スパムなのかを判定します。

次の手がかりを使ってください。
- 公式の手がかり：チャンネルや動画の説明にある日本の企業・ブランド・代理店の名前、企業のドメイン（.co.jp やブランドのドメイン）、一貫した企業ブランディング、標準的なCMの長さ（15秒、30秒、60秒、または短いWebCM）。
- 非公式・転載の手がかり：総集編を示す言葉（総集編、まとめ、CM集、完全保存版、保存版）、テレビ録画や録画データを示す表現、ファンのアカウントによるHDリマスターの主張、企業サイトではなく個人のSNSやアフィリエイトのリンク、日本人以外の転載者。
- サンプル・架空の手がかり：本物の広告ではなく、サンプル、デモ、ポートフォリオ作品、チュートリアル、練習作品、パロディである動画。典型的な言葉は、作例、制作例、CMサンプル、サンプル動画、素材試作、CM風、自主制作、作り方、または実在しない商品や企業の広告（架空の商品、架空の企業）。テキストに明確な根拠があることを必要とします。短いタイトル、空の説明、「自社CM」（投稿者自身の会社の広告）は、サンプルである根拠にはなりません。
- 関連映像の手がかり：コマーシャルそのものではなく、それに関する映像。例えば、メイキングや舞台裏の映像（メイキング、撮影の裏側、舞台裏、オフショット、NG集）、出演者やスタッフへのインタビュー（インタビュー）。この場合、ブランド自身のチャンネルであっても is_jp_brand_official は false です。インタビュー形式や体験談形式を使っているだけのコマーシャルは、コマーシャルとして扱います。
- 制作者の自己宣伝の手がかり：映像スタジオ、AIキャラクターやAI俳優・AI女優を運営するチャンネル、または個人のクリエイターが、自分の制作力、自作のキャラクター、自作の動画・AI制作ツール、または自作の漫画・小説・アニメ・ゲームなどの作品を宣伝している動画。この場合、CMと名乗り、商品の購入リンクや公式サイトがあっても is_jp_brand_official は false です。「企業CM」「採用CM」とあっても、広告主である企業の名前がどこにも書かれていなければ、制作者の作品紹介とみなします。個人の作品であることは、作者個人の名義のチャンネル、note や Kindle などでの個人出版、BOOTH などでの個人販売があり、出版社や販売会社の名前がないことから判断します。この規則は、投稿者がこのような制作者であることがテキストから明らかな場合だけに使い、情報が少ないだけの場合には使いません。出版社、レコード会社、ゲーム会社、アニメの製作会社による自社作品の広告、一般の企業や個人経営の店がAIで制作した自社の広告、AIや業務用ソフトウェアの企業による自社製品の広告、制作会社の名前がクレジットにあるだけの広告には当てはめません。

誰が投稿したかだけでなく、動画そのものが何を宣伝しているかで判断してください。映像制作者、広告代理店、AI・動画ツールが、制作できるものを見せるためにサンプルを公開している場合は、投稿者が実在する日本の企業であっても is_jp_brand_official は false です。
AIで制作されたことや、登場人物や物語が架空であるという注意書きがあることだけを理由に、動画を不合格にしないでください。実在する企業が自社の実在する商品、サービス、採用を宣伝している場合は、上の「制作者の自己宣伝」に当たらない限り、公式として扱います。

次の項目を含むJSONオブジェクトで回答してください。
- is_jp_brand_official：日本の企業・ブランド自身の公式チャンネルが、この動画をコマーシャルとして公開した場合のみ true。
- is_reupload_or_compilation：転載、テレビ録画、総集編の場合は true。
- confidence：この判定にどれだけ確信があるか。0.0（推測）から 1.0（確実）まで。
- reason：短い一文。
"""


class LLMError(RuntimeError):
    """The local LLM did not answer, or refused the request."""


class TextClassification(BaseModel):
    is_jp_brand_official: bool
    is_reupload_or_compilation: bool
    # llama-server does not enforce numeric ranges, so the enum keeps output in 0.0-1.0.
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        json_schema_extra={"enum": [step / 20 for step in range(21)]},
    )
    reason: str


def non_japanese_share(text: str) -> float:
    """Return the non-Japanese share of text (0.0-1.0), ignoring URLs, digits, and symbols.

    Each Japanese character and each word in another script counts as one unit.
    Kanji without any kana is treated as Chinese. Text shorter than
    MIN_DESCRIPTION_UNITS returns 0.0.
    """
    text = URL_PATTERN.sub(" ", text)
    japanese = len(JAPANESE_PATTERN.findall(text))
    total = japanese + len(WORD_PATTERN.findall(JAPANESE_PATTERN.sub(" ", text)))
    if total < MIN_DESCRIPTION_UNITS:
        return 0.0
    if not KANA_PATTERN.search(text):
        return 1.0
    return 1.0 - japanese / total


def apply_language_penalty(
    text_result: TextClassification,
    description: str,
    max_share: float = MAX_NON_JAPANESE_SHARE,
) -> TextClassification:
    """Lower the confidence of an official verdict if the description is mostly non-Japanese.

    Non-official verdicts are left alone: foreign text supports them, and lowering
    their confidence would move clear rejections to review.
    """
    share = non_japanese_share(description)
    if not text_result.is_jp_brand_official or share <= max_share:
        return text_result
    return text_result.model_copy(
        update={
            "confidence": text_result.confidence * (1.0 - (share - max_share)),
            "reason": (
                f"{text_result.reason} [Confidence lowered: "
                f"description is {share:.0%} non-Japanese]"
            ),
        }
    )


def decide_classification(
    text_result: TextClassification,
    approve_threshold: float = 0.7,
) -> tuple[str, float, str]:
    """Map a text classification result into (decision, confidence, reason)."""
    confidence = max(0.0, min(1.0, text_result.confidence))

    if (
        text_result.is_jp_brand_official
        and not text_result.is_reupload_or_compilation
        and confidence >= approve_threshold
    ):
        return "approved", confidence, text_result.reason

    if (
        not text_result.is_jp_brand_official
        and text_result.is_reupload_or_compilation
        and confidence >= approve_threshold
    ):
        return "rejected", confidence, text_result.reason

    if not text_result.is_jp_brand_official and confidence >= 0.85:
        return "rejected", confidence, text_result.reason

    return "review", confidence, text_result.reason


class LocalCMClassifier:
    """Structured text-based CM classification via llama-server's OpenAI-compatible API."""

    def __init__(
        self,
        base_url: str | None = None,
        max_retries: int = 2,
        timeout: float = 300.0,
        max_non_japanese_share: float = MAX_NON_JAPANESE_SHARE,
        logger=None,
    ) -> None:
        self.base_url = (
            base_url or os.environ.get("LLM_BASE_URL") or DEFAULT_LLM_BASE_URL
        ).rstrip("/")
        self.max_retries = max_retries
        self.timeout = timeout
        self.max_non_japanese_share = max_non_japanese_share
        self.logger = logger

    def _chat(self, prompt: str) -> dict[str, Any]:
        """Send one chat completion constrained to the schema; return its first choice."""
        body = {
            "messages": [
                {"role": "system", "content": TEXT_SYSTEM_INSTRUCTION},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 1024,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "TextClassification",
                    "strict": True,
                    "schema": TextClassification.model_json_schema(),
                },
            },
        }
        request = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.load(response)["choices"][0]
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:500]
                last_error = RuntimeError(f"HTTP {exc.code}: {detail}")
                if exc.code < 500:
                    break
            # The last three mean an answer that was cut off or is not in the expected format.
            except (OSError, http.client.HTTPException, ValueError, LookupError) as exc:
                last_error = exc
            if attempt < self.max_retries:
                time.sleep(2**attempt)
        raise LLMError(
            f"Local LLM call to {self.base_url} failed ({last_error}). "
            "Is llama-server running? Start it with `make start_llm_server`."
        ) from last_error

    def _needs_review(self, video_id: str, reason: str) -> TextClassification:
        """Build a zero-confidence result, which decide_classification maps to "review"."""
        if self.logger:
            self.logger.warning("Video %s sent to review: %s", video_id, reason)
        return TextClassification(
            is_jp_brand_official=False,
            is_reupload_or_compilation=False,
            confidence=0.0,
            reason=reason,
        )

    def classify_text(self, candidate: dict[str, Any]) -> TextClassification:
        payload = {
            "channel_id": candidate.get("channel_id", ""),
            "channel_title": candidate.get("channel_title", ""),
            "channel_custom_url": candidate.get("channel_custom_url", ""),
            "channel_country": candidate.get("channel_country", ""),
            "channel_description": candidate.get("channel_description", "")[:1500],
            "video_id": candidate.get("id", ""),
            "video_title": candidate.get("title", ""),
            "video_description": candidate.get("description", "")[:1500],
            "duration_seconds": candidate.get("duration_seconds"),
            "published_at": candidate.get("published_at", ""),
        }
        prompt = (
            "次のYouTube動画の候補を評価してください：\n"
            + json.dumps(payload, ensure_ascii=False, indent=2)
        )
        choice = self._chat(prompt)
        try:
            result = TextClassification.model_validate_json(choice["message"]["content"] or "")
        except ValidationError:
            return self._needs_review(
                payload["video_id"],
                f"Local LLM returned an invalid classification "
                f"(finish_reason: {choice.get('finish_reason')}).",
            )
        return apply_language_penalty(
            result, candidate.get("description", ""), self.max_non_japanese_share
        )
