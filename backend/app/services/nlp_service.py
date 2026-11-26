"""
nlp_service.py (v2) — thay cho backend/app/services/nlp_service.py

Khác bản cũ:
  1. Dùng mô hình đã fine-tune (đường dẫn qua biến môi trường SENTIMENT_MODEL_PATH).
  2. Tách từ bằng pyvi trước khi đưa vào PhoBERT, ĐÚNG như lúc huấn luyện (cột text_seg trong notebook).
  3. Ánh xạ nhãn theo TÊN và kiểm tra ngay khi khởi động: nhãn lạ -> báo lỗi, không âm thầm gán NEU.
  4. analyze_batch chạy theo lô (nhanh hơn gọi từng review).
Lớp NEU của mô hình mới nghĩa là "trung lập HOẶC vừa khen vừa chê" (hỗn hợp).
"""
import os
import logging
import unicodedata
from typing import Dict, List

import torch
from dotenv import load_dotenv
from sklearn.feature_extraction.text import CountVectorizer
from transformers import AutoModelForSequenceClassification, AutoTokenizer

load_dotenv()   # đọc backend/.env TRƯỚC khi đọc các biến môi trường bên dưới

logger = logging.getLogger(__name__)

MODEL_PATH = os.getenv("SENTIMENT_MODEL_PATH", "./models/phobert_base_finetune")
USE_WORD_SEGMENTATION = os.getenv("USE_WORD_SEGMENTATION", "1") == "1"   # phải = 1 với mô hình fine-tune PhoBERT
MAX_LEN = 256
BATCH_SIZE = int(os.getenv("SENTIMENT_BATCH_SIZE", "32"))

# Stopwords tiếng Việt cơ bản
VIETNAMESE_STOPWORDS = [
    "và", "của", "một", "các", "được", "có", "trong", "cho", "với",
    "nhưng", "vì", "nên", "rất", "quá", "thì", "là", "ở", "tại", "từ",
    "vào", "ra", "đã", "sẽ", "đang", "cũng", "nếu", "khi", "để", "bị",
    "không", "như", "này", "kia", "ấy", "đó", "nào", "cả", "mỗi", "mọi"
]

# Tên nhãn (đã chuẩn hoá: NFC + chữ thường) -> nhãn ngắn dùng trong hệ thống
LABEL_BY_NAME = {
    "negative": "NEG", "neg": "NEG", "tiêu cực": "NEG",
    "neutral": "NEU", "neu": "NEU", "trung tính": "NEU", "trung lập": "NEU",
    "positive": "POS", "pos": "POS", "tích cực": "POS",
}


def build_label_map(id2label: Dict[int, str]) -> Dict[int, str]:
    """id của model -> NEG/NEU/POS. Báo lỗi ngay nếu có nhãn không nhận ra hoặc thiếu lớp."""
    mapping = {}
    for idx, name in id2label.items():
        key = unicodedata.normalize("NFC", str(name)).strip().lower()
        if key not in LABEL_BY_NAME:
            raise ValueError(f"Nhãn lạ của model: {name!r} (id2label={id2label}). Cập nhật LABEL_BY_NAME.")
        mapping[int(idx)] = LABEL_BY_NAME[key]
    if sorted(mapping.values()) != ["NEG", "NEU", "POS"]:
        raise ValueError(f"id2label phải có đúng 3 lớp NEG/NEU/POS, nhận được: {mapping}")
    return mapping


class SentimentAnalyzer:
    """Phân tích cảm xúc review tiếng Việt bằng PhoBERT đã fine-tune."""

    def __init__(self):
        logger.info(f"🔄 Đang tải mô hình từ {MODEL_PATH} ...")
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH)
        self.model = AutoModelForSequenceClassification.from_pretrained(MODEL_PATH)
        self.model.eval()
        self.label_map = build_label_map(self.model.config.id2label)
        logger.info(f"✅ Đã tải model. Ánh xạ nhãn: {self.label_map}")

        self._segment = None
        if USE_WORD_SEGMENTATION:
            try:
                from pyvi import ViTokenizer          # pip install pyvi==0.1.1
            except ImportError as e:
                raise RuntimeError("Thiếu pyvi: mô hình được huấn luyện trên văn bản đã tách từ.") from e
            self._segment = ViTokenizer.tokenize

        self.vectorizer = CountVectorizer(
            ngram_range=(1, 2), max_features=100, stop_words=VIETNAMESE_STOPWORDS, min_df=2
        )
        logger.info("✅ CountVectorizer đã sẵn sàng!")

    def _prep(self, text: str) -> str:
        return self._segment(text) if self._segment else text

    def analyze(self, text: str) -> dict:
        return self.analyze_batch([text])[0]

    def analyze_batch(self, reviews: List[str]) -> List[dict]:
        """Phân tích nhiều review theo lô; giữ nguyên thứ tự đầu vào."""
        logger.info(f"📊 Bắt đầu phân tích {len(reviews)} review...")
        results: List[dict] = [{"label": "NEU", "score": 0.5} for _ in reviews]   # review rỗng/quá ngắn giữ NEU như bản cũ
        valid = [i for i, r in enumerate(reviews) if r and len(str(r).strip()) >= 3]

        for start in range(0, len(valid), BATCH_SIZE):
            idxs = valid[start:start + BATCH_SIZE]
            texts = [self._prep(str(reviews[i])) for i in idxs]
            enc = self.tokenizer(texts, truncation=True, max_length=MAX_LEN, padding=True, return_tensors="pt")
            with torch.no_grad():
                probs = torch.softmax(self.model(**enc).logits, dim=-1)
            score, pred = probs.max(dim=-1)
            for i, s, p in zip(idxs, score.tolist(), pred.tolist()):
                results[i] = {"label": self.label_map[int(p)], "score": float(s)}
            if (start // BATCH_SIZE) % 5 == 0:
                logger.info(f"⏳ Đã xử lý {min(start + BATCH_SIZE, len(valid))}/{len(valid)} review...")
        logger.info("✅ Phân tích hoàn tất!")
        return results

    def extract_keywords(self, reviews: List[str], top_n: int = 10) -> List[str]:
        """Trích xuất từ khóa xuất hiện nhiều nhất."""
        if not reviews:
            return []
        try:
            X = self.vectorizer.fit_transform(reviews)
            terms = self.vectorizer.get_feature_names_out()
            sums = X.sum(axis=0).A1
            top_indices = sums.argsort()[-top_n:][::-1]
            keywords = [terms[i] for i in top_indices if sums[i] > 0]
            logger.info(f"🔑 Đã trích xuất {len(keywords)} từ khóa")
            return keywords
        except Exception as e:
            logger.warning(f"⚠️ Lỗi khi trích xuất từ khóa: {e}")
            return []



            