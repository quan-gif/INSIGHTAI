"""
insight_core.py - lõi xử lý cho vòng 2 (giải thích dự đoán). Đặt tại backend/insight_core.py

Gồm: kiểm tra chất lượng dữ liệu, xác suất đã hiệu chuẩn + 3 mức tin cậy, giải thích bằng cách xóa từng từ,
khoảng sai số Wilson, cảnh báo 3 trạng thái, chủ đề + khuyến nghị tham khảo (có bộ kiểm tra câu chữ).
Các hàm không cần mô hình (quality_check, wilson, ...) kiểm thử được độc lập: python test_insight_core.py
"""
import html
import json
import math
import os
import re
import unicodedata
from typing import Dict, List, Optional

import numpy as np

CLASSES = ["NEG", "NEU", "POS"]
CLASS_VI = {"NEG": "Tiêu cực", "NEU": "Hỗn hợp / Trung lập", "POS": "Tích cực"}
DEFAULT_CAL = {"T": 1.591, "t_clear": 0.9, "t_unsure": 0.7}   # đo trên val, kiểm trên test (xem calibration.json)
MAX_LEN = 256
MIN_TOPIC_N = 5           # chủ đề dưới 5 review thì ẩn
SMALL_SAMPLE_N = 30       # dưới 30 review hợp lệ: cảnh báo cỡ mẫu nhỏ
ALERT_THRESHOLD = 0.20

# Độ chính xác thực của từng mức trên tập test UIT-ViSFD (n=2224), ngưỡng 0,9/0,7 - số đo từ Colab
TIER_FACTS = {"clear": ("94,8%", "69,7%"), "unsure": ("71,7%", "23,7%"), "review": ("55,5%", "6,6%")}
TIER_VI = {"clear": "Rõ ràng", "unsure": "Chưa chắc chắn", "review": "Nên xem lại"}


# ----------------------------------------------------------------------------- cấu hình
def load_calibration(path: Optional[str] = None) -> dict:
    cal = dict(DEFAULT_CAL)
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibration.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            cal.update({k: float(v) for k, v in json.load(f).items()})
    except Exception:
        pass
    return cal


# ----------------------------------------------------------------------------- chất lượng dữ liệu
VI_CHARS = set("àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ")
BLOCK_MSG = {
    "empty": "Review rỗng.",
    "symbols_only": "Review chỉ có ký hiệu hoặc biểu tượng, không có chữ.",
    "too_short": "Review quá ngắn (dưới 3 chữ cái) nên không đủ thông tin.",
    "non_vietnamese": "Review không phải chữ Latin/tiếng Việt; mô hình chỉ học trên tiếng Việt.",
    "url_only": "Review chỉ có đường link, không có nội dung đánh giá.",
}
SOFT_MSG = {
    "no_diacritics": "Review không có dấu tiếng Việt (hoặc không phải tiếng Việt); mô hình học chủ yếu trên văn bản có dấu nên có thể kém tin cậy.",
    "short_text": "Review rất ngắn (dưới 3 từ) nên ít thông tin.",
    "truncated": "Review dài hơn giới hạn của mô hình (256 token); phần cuối bị cắt khi dự đoán.",
    "low_info": "Review lặp ký tự hoặc lặp từ, ít thông tin thật sự.",
    "out_of_scope": "Review không nhắc tới điện thoại, linh kiện hay dịch vụ mua máy; có thể nằm ngoài phạm vi của mô hình (chỉ học trên review điện thoại).",
}
CAP_CODES = {"no_diacritics", "short_text", "truncated", "low_info", "out_of_scope"}

# Từ khóa cho thấy review nói về điện thoại hoặc việc mua điện thoại (kể cả giao hàng, bảo hành, tư vấn)
PHONE_CUES = [
    "máy", "điện thoại", "đt", "smartphone", "pin", "sạc", "màn", "camera", "cam", "chụp", "ảnh", "selfie", "quay", "loa", "mic",
    "game", "lag", "giật", "mượt", "chip", "ram", "rom", "bộ nhớ", "wifi", "sóng", "4g", "5g", "bluetooth", "vân tay", "cảm ứng",
    "hiệu năng", "android", "ios", "iphone", "samsung", "xiaomi", "oppo", "vivo", "realme", "nokia", "vsmart", "huawei", "sim",
    "viền", "cấu hình", "nóng", "treo", "đơ", "app", "ứng dụng", "giao", "ship", "đóng gói", "hộp", "shop", "nhân viên", "tư vấn",
    "bảo hành", "đổi trả", "dt", "note", "redmi", "bphone", "joy", "live", "mặt lưng", "độ sáng", "đa nhiệm", "chíp", "phục vụ", "khuôn mặt", "came", "cập nhật", "thế giới di động", "tgdd", "fpt", "cellphones", "hoàng hà", "hàng", "sản phẩm", "sp",
]
_CUE_RE = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in sorted(PHONE_CUES, key=len, reverse=True)) + r")(?!\w)")   # các cờ này hạ mức tin cậy tối đa còn "Chưa chắc chắn"


def as_text(x) -> str:
    """None và NaN (ô trống khi đọc CSV bằng pandas) đều là chuỗi rỗng, không phải chữ 'nan'."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return ""
    return str(x)


URL_RE = re.compile(r"(?:https?://|www\.)\S+|\S+\.(?:com|vn|ee|me|net|org|io)(?:/\S*)?", re.I)


def quality_check(text) -> dict:
    """Trả về {blocked, code, message, soft}. blocked=True nghĩa là KHÔNG dự đoán (không âm thầm gán nhãn)."""
    t = unicodedata.normalize("NFC", as_text(text)).strip()
    if not t:
        return dict(blocked=True, code="empty", message=BLOCK_MSG["empty"], soft=[])
    stripped = URL_RE.sub(" ", t).strip()
    if stripped != t and sum(c.isalpha() for c in stripped) < 3:
        return dict(blocked=True, code="url_only", message=BLOCK_MSG["url_only"], soft=[])
    letters = [c for c in t if c.isalpha()]
    if not letters:
        return dict(blocked=True, code="symbols_only", message=BLOCK_MSG["symbols_only"], soft=[])
    if len(letters) < 3:
        return dict(blocked=True, code="too_short", message=BLOCK_MSG["too_short"], soft=[])
    nonlatin = sum(1 for c in letters if ord(c) > 0x24F and not (0x1E00 <= ord(c) <= 0x1EFF))
    if nonlatin / len(letters) > 0.3:
        return dict(blocked=True, code="non_vietnamese", message=BLOCK_MSG["non_vietnamese"], soft=[])
    soft = []
    if len(letters) >= 12 and not any(c in VI_CHARS for c in t.lower()):
        soft.append("no_diacritics")
    if len(t.split()) < 3:
        soft.append("short_text")
    low = [c for c in stripped.lower() if c.isalpha()]
    words = stripped.lower().split()
    if (len(low) >= 8 and len(set(low)) <= 3) or (len(words) >= 5 and len(set(words)) <= 2):
        soft.append("low_info")
    if len(words) >= 6 and not _CUE_RE.search(stripped.lower()):
        soft.append("out_of_scope")
    return dict(blocked=False, code="ok", message="", soft=soft)


def norm_key(text) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", as_text(text)).lower()).strip()


# ----------------------------------------------------------------------------- xác suất + mức tin cậy
def softmax(z, T: float = 1.0):
    z = np.asarray(z, dtype=float) / T
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def tier_of(conf: float, soft: List[str], cal: dict) -> str:
    t = "clear" if conf >= cal["t_clear"] else ("unsure" if conf >= cal["t_unsure"] else "review")
    if t == "clear" and any(s in CAP_CODES for s in soft):
        t = "unsure"
    return t


def _cols(an):
    inv = {v: k for k, v in an.label_map.items()}
    return [inv["NEG"], inv["NEU"], inv["POS"]]


def score_texts(an, texts: List[str], T: float, bs: int = 32):
    """Xác suất đã hiệu chuẩn theo thứ tự NEG, NEU, POS + cờ bị cắt. an = SentimentAnalyzer."""
    import torch
    cols, P, trunc = _cols(an), [], []
    for i in range(0, len(texts), bs):
        seg = [an._prep(t) for t in texts[i:i + bs]]
        ids = an.tokenizer(seg, truncation=False, add_special_tokens=True, verbose=False)["input_ids"]
        trunc += [len(x) > MAX_LEN for x in ids]
        enc = an.tokenizer(seg, truncation=True, max_length=MAX_LEN, padding=True, return_tensors="pt")
        with torch.no_grad():
            lg = an.model(**enc).logits.float().numpy()
        P.append(softmax(lg[:, cols], T))
    return (np.concatenate(P) if P else np.zeros((0, 3))), trunc


# ----------------------------------------------------------------------------- giải thích bằng cách xóa từng từ
def explain(an, text: str, T: float, max_words: int = 120, bs: int = 32) -> dict:
    """Xóa lần lượt từng từ (đã tách từ bằng pyvi), đo log-odds của lớp dự đoán giảm bao nhiêu.
    effect > 0: từ ủng hộ dự đoán; effect < 0: từ đi ngược dự đoán. Đây là xấp xỉ hành vi của MÔ HÌNH."""
    import torch
    cols = _cols(an)
    all_words = an._prep(text).split()
    words = all_words[:max_words]
    variants = [" ".join(words)] + [" ".join(words[:i] + words[i + 1:]) for i in range(len(words))]
    P = []
    for i in range(0, len(variants), bs):
        enc = an.tokenizer(variants[i:i + bs], truncation=True, max_length=MAX_LEN, padding=True, return_tensors="pt")
        with torch.no_grad():
            lg = an.model(**enc).logits.float().numpy()
        P.append(softmax(lg[:, cols], T))
    P = np.concatenate(P)
    c = int(P[0].argmax())
    p = np.clip(P[:, c], 1e-6, 1 - 1e-6)
    lo = np.log(p / (1 - p))
    return dict(words=[w.replace("_", " ") for w in words], effects=(lo[0] - lo[1:]).tolist(), pred=CLASSES[c],
                cut_words=len(all_words) > max_words)


def top_words(exp: dict, k_support: int = 3, k_against: int = 2, min_effect: float = 0.3):
    items = [(w, e) for w, e in zip(exp["words"], exp["effects"]) if any(ch.isalnum() for ch in w)]
    sup = sorted([x for x in items if x[1] >= min_effect], key=lambda x: -x[1])[:k_support]
    aga = sorted([x for x in items if x[1] <= -min_effect], key=lambda x: x[1])[:k_against]
    return sup, aga


def highlight_html(exp: dict, min_effect: float = 0.3) -> str:
    """Tô sáng từ; dùng thêm ký hiệu ▲/▼ để không phụ thuộc màu."""
    parts = []
    for w, e in zip(exp["words"], exp["effects"]):
        w_h = html.escape(w)
        if e >= min_effect:
            a = min(0.18 + 0.12 * min(e, 3.0), 0.6)
            parts.append(f'<mark style="background:rgba(30,110,230,{a:.2f});padding:1px 3px;border-radius:3px" '
                         f'title="ủng hộ dự đoán ({e:+.2f})">{w_h}<sup>▲</sup></mark>')
        elif e <= -min_effect:
            a = min(0.18 + 0.12 * min(-e, 3.0), 0.6)
            parts.append(f'<mark style="background:rgba(240,150,20,{a:.2f});padding:1px 3px;border-radius:3px" '
                         f'title="đi ngược dự đoán ({e:+.2f})">{w_h}<sup>▼</sup></mark>')
        else:
            parts.append(w_h)
    return " ".join(parts)


# ----------------------------------------------------------------------------- thống kê theo shop
def wilson(k: int, n: int, z: float = 1.96):
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - h) / d), min(1.0, (c + h) / d)


def alert_state(k_neg: int, n: int, thr: float = ALERT_THRESHOLD) -> dict:
    """3 trạng thái: over (cả khoảng trên ngưỡng), near (khoảng chứa ngưỡng), under (cả khoảng dưới ngưỡng)."""
    if n == 0:
        return dict(state="none", rate=0.0, lo=0.0, hi=1.0, small=True)
    lo, hi = wilson(k_neg, n)
    state = "over" if lo > thr else ("under" if hi < thr else "near")
    return dict(state=state, rate=k_neg / n, lo=lo, hi=hi, small=n < SMALL_SAMPLE_N)


# ----------------------------------------------------------------------------- chủ đề + khuyến nghị
TOPICS = {
    "pin_sac": ("Pin và sạc", ["pin", "sạc", "sạc nhanh", "dung lượng pin", "tụt pin", "sụt pin"]),
    "man_hinh": ("Màn hình", ["màn hình", "màn", "độ sáng", "cảm ứng", "sọc", "ám vàng", "ám xanh", "tần số quét"]),
    "camera": ("Camera", ["camera", "cam", "chụp", "ảnh", "selfie", "quay video", "quay phim"]),
    "hieu_nang": ("Hiệu năng", ["lag", "giật", "mượt", "chip", "hiệu năng", "game", "treo", "đơ", "nóng", "ram", "đứng máy"]),
    "am_thanh": ("Loa và âm thanh", ["loa", "âm thanh", "mic", "micro", "rè"]),
    "thiet_ke": ("Thiết kế", ["thiết kế", "đẹp", "mỏng", "nặng", "viền", "màu", "sang", "cầm"]),
    "gia": ("Giá", ["giá", "tầm giá", "rẻ", "đắt", "tiền"]),
    "giao_hang": ("Giao hàng và đóng gói", ["giao", "ship", "đóng gói", "hộp", "móp", "vận chuyển", "shipper"]),
    "bao_hanh": ("Bảo hành và tư vấn", ["bảo hành", "nhân viên", "tư vấn", "đổi trả", "hỗ trợ", "trung tâm"]),
    "ket_noi": ("Kết nối", ["wifi", "sóng", "4g", "3g", "5g", "bluetooth", "kết nối", "mạng"]),
}
_TOPIC_RE = {k: re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in kws) + r")(?!\w)")
             for k, (_, kws) in TOPICS.items()}

CHECKS = {
    "pin_sac": "Đọc lại các review nhắc pin/sạc, đối chiếu mô tả dung lượng pin và tốc độ sạc trên trang sản phẩm, xem có tập trung ở một lô hàng không.",
    "man_hinh": "Đọc các review nhắc màn hình, kiểm tra hình ảnh khách gửi (nếu có) và mô tả loại màn hình trên trang sản phẩm.",
    "camera": "Đọc các review nhắc camera, so với ảnh mẫu trên trang sản phẩm; xem khách có nói rõ điều kiện chụp không.",
    "hieu_nang": "Đọc các review nhắc giật, lag, nóng máy; kiểm tra cấu hình ghi trên trang bán và xem khách dùng tác vụ nào.",
    "am_thanh": "Đọc các review nhắc loa, mic; thử máy mẫu cùng lô nếu có.",
    "thiet_ke": "Đọc các review nhắc thiết kế, trọng lượng; đối chiếu kích thước và trọng lượng ghi trên trang sản phẩm.",
    "gia": "Đọc các review nhắc giá, xem khách so sánh với sản phẩm nào và mức giá kỳ vọng của họ.",
    "giao_hang": "Đọc các review nhắc giao hàng, đóng gói; kiểm tra đơn vị vận chuyển và quy trình đóng gói.",
    "bao_hanh": "Đọc các review nhắc bảo hành, tư vấn; kiểm tra thời gian phản hồi và quy trình đổi trả.",
    "ket_noi": "Đọc các review nhắc wifi, sóng, mạng; xem có tập trung ở một mẫu máy hoặc khu vực không.",
}
DISCLAIMER = "Đây là mối liên quan trong dữ liệu, chưa chứng minh nguyên nhân."
FORBIDDEN = [r"nguyên nhân (là|chính|duy nhất)", r"chắc chắn", r"gây ra", r"bởi vì", r"chính là lý do", r"đảm bảo"]


def topics_in(text: str) -> List[str]:
    t = unicodedata.normalize("NFC", str(text)).lower()
    return [k for k, rx in _TOPIC_RE.items() if rx.search(t)]


def topic_table(texts: List[str], labels: List[str]) -> dict:
    """texts/labels: chỉ review hợp lệ, đã bỏ trùng. Mỗi chủ đề có mức bằng chứng cho VẤN ĐỀ (level) và ĐIỂM MẠNH (strength):
    'Có dấu hiệu' (từ 10 review, khoảng sai số tách khỏi nhóm còn lại), 'Đáng chú ý' (sơ bộ, chênh lệch rõ nhưng ít dữ liệu), hoặc không có."""
    n = len(texts)
    is_neg = np.array([lb == "NEG" for lb in labels])
    is_pos = np.array([lb == "POS" for lb in labels])
    det = [set(topics_in(t)) for t in texts]
    rows, hidden = [], 0
    for key, (name, _) in TOPICS.items():
        m = np.array([key in d for d in det])
        nm = int(m.sum())
        if nm < MIN_TOPIC_N:
            if nm > 0:
                hidden += 1
            continue
        n_o = n - nm

        def stats(arr):
            k_m, k_o = int(arr[m].sum()), int(arr[~m].sum())
            lo_m, hi_m = wilson(k_m, nm)
            lo_o, hi_o = wilson(k_o, n_o) if n_o > 0 else (0.0, 1.0)
            return k_m, lo_m, hi_m, lo_o, hi_o, k_m / nm, (k_o / n_o if n_o else 0.0)

        k_m, lo_m, hi_m, lo_o, hi_o, rate_m, rate_o = stats(is_neg)
        pk_m, plo_m, phi_m, plo_o, phi_o, prate_m, prate_o = stats(is_pos)
        if nm >= 10 and rate_m > rate_o and lo_m > hi_o:
            level = "Có dấu hiệu"
        elif rate_m - rate_o >= 0.15 and rate_m >= 0.3:
            level = "Đáng chú ý"
        else:
            level = "Chưa rõ"
        if nm >= 10 and prate_m > prate_o and plo_m > phi_o:
            strength = "Có dấu hiệu"
        elif prate_m - prate_o >= 0.15 and prate_m >= 0.6:
            strength = "Đáng chú ý"
        else:
            strength = None
        rows.append(dict(key=key, topic=name, mentions=nm, neg_k=k_m, neg_mention=rate_m, neg_other=rate_o,
                         lo=lo_m, hi=hi_m, level=level, pos_k=pk_m, pos_mention=prate_m, pos_other=prate_o,
                         pos_lo=plo_m, pos_hi=phi_m, strength=strength))
    rank = {"Có dấu hiệu": 0, "Đáng chú ý": 1, "Chưa rõ": 2}
    rows.sort(key=lambda r: (rank[r["level"]], -(r["neg_mention"] - r["neg_other"])))
    return dict(rows=rows, hidden=hidden)


def _num_tokens(text: str) -> List[str]:
    return re.findall(r"\d+(?:[.,]\d+)?%?", text)


def validate_text(text: str, allowed_numbers: List[str]) -> List[str]:
    """Trả về danh sách lỗi (rỗng = đạt): có cụm khẳng định nguyên nhân, thiếu câu 'chưa chứng minh', hoặc số lạ."""
    problems = []
    low = text.lower()
    for pat in FORBIDDEN:
        if re.search(pat, low):
            problems.append(f"cụm cấm: {pat}")
    if "chưa chứng minh nguyên nhân" not in low:
        problems.append("thiếu câu lưu ý về nguyên nhân")
    allowed = set(allowed_numbers)
    for tok in _num_tokens(text):
        if tok not in allowed:
            problems.append(f"số không có trong dữ liệu: {tok}")
    return problems


def recommend(table: dict) -> List[dict]:
    """Khuyến nghị tham khảo theo mẫu; chỉ cho chủ đề có dấu hiệu. Mỗi khuyến nghị phải qua validate_text."""
    out = []
    for r in table["rows"]:
        if r["level"] != "Có dấu hiệu":
            continue
        nm = str(r["mentions"])
        pm, po = f"{r['neg_mention']:.0%}", f"{r['neg_other']:.0%}"
        lo, hi = f"{r['lo']:.0%}", f"{r['hi']:.0%}"
        obs = (f"{nm} review nhắc tới «{r['topic']}»; trong đó {pm} là tiêu cực "
               f"(khoảng 95%: {lo} đến {hi}), so với {po} ở các review không nhắc.")
        check = CHECKS[r["key"]]
        text = f"{obs} Gợi ý kiểm tra (chỉ để tham khảo): {check} {DISCLAIMER}"
        probs = validate_text(text, [nm, pm, po, lo, hi, "95%"])
        if probs:   # không bao giờ hiển thị câu không đạt
            continue
        out.append(dict(topic=r["topic"], observation=obs, check=check, disclaimer=DISCLAIMER, level=r["level"]))
    return out


# ----------------------------------------------------------------------------- phân tích cả lô (cần mô hình)
def analyze_reviews(an, reviews: List[str], cal: dict):
    """Trả về list dict theo đúng thứ tự đầu vào. status: ok | blocked | duplicate."""
    import pandas as pd
    rows, seen, todo = [], set(), []
    for i, r in enumerate(reviews):
        q = quality_check(r)
        row = dict(review=as_text(r), status="ok", reason="", soft=q["soft"],
                   label=None, p_neg=None, p_neu=None, p_pos=None, conf=None, tier=None)
        if q["blocked"]:
            row.update(status="blocked", reason=q["message"])
        else:
            k = norm_key(r)
            if k in seen:
                row.update(status="duplicate", reason="Trùng với một review đã có (chỉ tính một lần).")
            else:
                seen.add(k)
                todo.append(i)
        rows.append(row)
    if todo:
        P, trunc = score_texts(an, [as_text(reviews[i]) for i in todo], cal["T"])
        for j, i in enumerate(todo):
            soft = rows[i]["soft"] + (["truncated"] if trunc[j] else [])
            c = int(P[j].argmax())
            rows[i].update(soft=soft, label=CLASSES[c], p_neg=float(P[j][0]), p_neu=float(P[j][1]),
                           p_pos=float(P[j][2]), conf=float(P[j][c]), tier=tier_of(float(P[j][c]), soft, cal))
    return pd.DataFrame(rows)


# ============================================================================ nhận định, kế hoạch hành động, chatbot
STATE_VI = {"over": "Vượt ngưỡng", "near": "Sát ngưỡng", "under": "Dưới ngưỡng", "none": "Chưa có dữ liệu"}
ACC_TEXT = ("Độ chính xác thực trên tập kiểm tra: mức Rõ ràng khoảng 94,8%, mức Chưa chắc chắn khoảng 71,7%, "
            "mức Nên xem lại khoảng 55,5%; toàn bộ khoảng 87%.")
# Văn bản do AI viết: chỉ chặn khẳng định nguyên nhân và số bịa; trích nguyên văn lời khách (trong « » hoặc ngoặc kép) không bị soi cụm từ
FORBIDDEN_AI = [r"nguyên nhân (là|chính|duy nhất)", r"chắc chắn", r"chính là lý do", r"gây ra"]


def _clip(t, n=110):
    t = re.sub(r"\s+", " ", str(t)).strip()
    return t if len(t) <= n else t[:n].rstrip() + "…"


def build_context(df) -> dict:
    """Gom mọi số liệu đã tính của một lô review. df = kết quả analyze_reviews."""
    ok = df[df.status == "ok"]
    n = len(ok)
    cnt = {k: int((ok.label == k).sum()) for k in CLASSES}
    tt = topic_table(ok.review.tolist(), ok.label.tolist()) if n else dict(rows=[], hidden=0)
    examples = {}
    for r in tt["rows"]:
        sub = ok[ok.review.map(lambda t: r["key"] in topics_in(t))]
        examples[r["key"]] = dict(
            neg=[_clip(x) for x in sub[sub.label == "NEG"].sort_values("conf", ascending=False).review.head(2)],
            pos=[_clip(x) for x in sub[sub.label == "POS"].sort_values("conf", ascending=False).review.head(1)])
    neg = ok[ok.label == "NEG"].sort_values("conf", ascending=False)
    return dict(total=len(df), n=n, blocked=int((df.status == "blocked").sum()), dup=int((df.status == "duplicate").sum()),
                cnt=cnt, al=alert_state(cnt["NEG"], n), tiers={t: int((ok.tier == t).sum()) for t in TIER_VI},
                table=tt, examples=examples, neg_clear=int(((ok.label == "NEG") & (ok.tier == "clear")).sum()),
                low=int(ok.tier.isin(["unsure", "review"]).sum()), samples=[_clip(s, 140) for s in neg.review.head(5).tolist()])


def problems_of(ctx):
    return [r for r in ctx["table"]["rows"] if r["level"] in ("Có dấu hiệu", "Đáng chú ý")]


def strengths_of(ctx):
    rank = {"Có dấu hiệu": 0, "Đáng chú ý": 1}
    rows = [r for r in ctx["table"]["rows"] if r["strength"]]
    return sorted(rows, key=lambda r: (rank[r["strength"]], -(r["pos_mention"] - r["pos_other"])))


def context_text(ctx: dict, with_samples: bool = True) -> str:
    n, cnt, al = ctx["n"], ctx["cnt"], ctx["al"]
    pc = lambda k: f"{cnt[k] / n:.0%}" if n else "0%"
    lines = [
        f"Review nhận được: {ctx['total']}; dùng để thống kê: {n} (bỏ {ctx['blocked']} review không đủ dữ liệu và {ctx['dup']} review trùng).",
        f"Tích cực: {cnt['POS']} ({pc('POS')}); Hỗn hợp/Trung lập (vừa khen vừa chê hoặc trung lập): {cnt['NEU']} ({pc('NEU')}); "
        f"Tiêu cực: {cnt['NEG']} ({pc('NEG')}).",
        f"Tỷ lệ tiêu cực {al['rate']:.0%}, khoảng 95% từ {al['lo']:.0%} đến {al['hi']:.0%}; ngưỡng cảnh báo {ALERT_THRESHOLD:.0%}; "
        f"trạng thái: {STATE_VI[al['state']]}." + (" Cỡ mẫu nhỏ nên khoảng sai số rộng." if al["small"] else ""),
        f"Mức tin cậy: Rõ ràng {ctx['tiers']['clear']}; Chưa chắc chắn {ctx['tiers']['unsure']}; Nên xem lại {ctx['tiers']['review']}.",
        ACC_TEXT,
    ]
    for r in ctx["table"]["rows"]:
        tag = []
        if r["level"] != "Chưa rõ":
            tag.append(f"vấn đề: {r['level']}")
        if r["strength"]:
            tag.append(f"điểm mạnh: {r['strength']}")
        lines.append(f"Chủ đề «{r['topic']}» ({'; '.join(tag) or 'chưa rõ'}): {r['mentions']} review nhắc; {r['neg_mention']:.0%} tiêu cực "
                     f"(khoảng 95%: {r['lo']:.0%} đến {r['hi']:.0%}) so với {r['neg_other']:.0%} ở review không nhắc; "
                     f"{r['pos_mention']:.0%} tích cực so với {r['pos_other']:.0%} ở review không nhắc.")
        if with_samples:
            ex = ctx["examples"].get(r["key"], {})
            if ex.get("neg"):
                lines.append(f"  Khách chê «{r['topic']}»: " + " | ".join(f"«{x}»" for x in ex["neg"]))
            if ex.get("pos"):
                lines.append(f"  Khách khen «{r['topic']}»: " + " | ".join(f"«{x}»" for x in ex["pos"]))
    if with_samples and ctx["samples"]:
        lines.append("Review tiêu cực tiêu biểu: " + " | ".join(f"«{x}»" for x in ctx["samples"]))
    return "\n".join(lines)


def validate_ai(text: str, pool_text: str) -> List[str]:
    """Văn bản AI: không khẳng định nguyên nhân chắc chắn, không có số ngoài dữ liệu. Lời khách trích nguyên văn không bị soi cụm từ."""
    problems = []
    low = re.sub(r"«[^»]*»|\"[^\"]*\"|“[^”]*”", " ", text.lower())
    for pat in FORBIDDEN_AI:
        if re.search(pat, low):
            problems.append(f"cụm cấm: {pat}")
    allowed = set(_num_tokens(pool_text))
    for tok in _num_tokens(text):
        if tok not in allowed:
            problems.append(f"số không có trong dữ liệu: {tok}")
    return problems


def quick_summary(ctx: dict) -> List[tuple]:
    """Các gạch đầu dòng 'Tóm tắt nhanh' kiểu dashboard: (màu, câu)."""
    n, cnt, al = ctx["n"], ctx["cnt"], ctx["al"]
    out = []
    if n == 0:
        return out
    out.append(("green", f"**{cnt['POS'] / n:.0%}** khách hài lòng ({cnt['POS']}/{n} review tích cực)."))
    pr = problems_of(ctx)
    if pr:
        r = pr[0]
        out.append(("red", f"Cần để ý nhất: **{r['topic']}** - {r['neg_k']}/{r['mentions']} review nhắc tới là tiêu cực ({r['neg_mention']:.0%})."))
    st = strengths_of(ctx)
    if st:
        r = st[0]
        out.append(("green", f"Điểm mạnh: **{r['topic']}** - {r['pos_k']}/{r['mentions']} review nhắc tới là tích cực ({r['pos_mention']:.0%})."))
    tail = {"over": "vượt ngưỡng cảnh báo", "near": "sát ngưỡng cảnh báo, nên xử lý sớm", "under": "dưới ngưỡng cảnh báo"}[al["state"]]
    out.append(({"over": "red", "near": "orange", "under": "green"}[al["state"]],
                f"Tỷ lệ tiêu cực: **{al['rate']:.0%}** - {tail} ({ALERT_THRESHOLD:.0%})."))
    return out


def caution_notes(ctx: dict) -> List[str]:
    """Hộp 'Lưu ý khi dùng kết quả': cảnh báo cẩn trọng, tách khỏi phần hành động."""
    n = ctx["n"]
    notes = [
        "Nhận định và kế hoạch hành động do hệ thống tính từ các review để **tham khảo**; hãy đọc trực tiếp một số review trước khi quyết định.",
        "Chủ đề và khuyến nghị là **mối liên quan** trong dữ liệu, chưa chứng minh nguyên nhân.",
        f"Mô hình đoán đúng khoảng 87% review; còn {ctx['low']} review ở mức Chưa chắc chắn hoặc Nên xem lại, nên đọc tay các review đó.",
    ]
    if ctx["al"]["small"] or n < 100:
        notes.insert(0, f"**Đừng quá tập trung vào các đánh giá ban đầu:** mới có {n} review hợp lệ nên các tỷ lệ còn dao động nhiều; "
                        "hãy chạy lại khi có thêm review rồi mới thay đổi lớn.")
    notes.append("Phần chữ do AI viết chỉ diễn đạt lại số liệu ở trên và có thể sai chi tiết; hãy đối chiếu với review gốc.")
    return notes


def action_plan(ctx: dict) -> List[dict]:
    """Kế hoạch hành động tham khảo, cụ thể, xếp theo ưu tiên; phần câu chữ của hệ thống đều qua validate_text."""
    pool = context_text(ctx)
    nums = _num_tokens(pool)
    al, items = ctx["al"], []

    def add(action, why, check, example=None):
        text = f"{action} {why} {check} {DISCLAIMER}"
        if not validate_text(text, nums):           # chỉ soi câu của hệ thống, không soi lời khách trích dẫn
            items.append(dict(action=action, why=why, check=check, example=example, disclaimer=DISCLAIMER))

    if ctx["n"] == 0:
        return items
    rng = f"tỷ lệ tiêu cực {al['rate']:.0%}, khoảng 95% từ {al['lo']:.0%} đến {al['hi']:.0%}, ngưỡng {ALERT_THRESHOLD:.0%}"
    if al["state"] == "over":
        add("Xử lý ngay các vấn đề lặp lại trong review tiêu cực.",
            f"Căn cứ: {rng}; có {ctx['neg_clear']} review tiêu cực mà mô hình rất chắc là tiêu cực.",
            "Cách kiểm tra: đọc danh sách review tiêu cực bên dưới, nhóm theo chủ đề, ưu tiên chủ đề lặp nhiều nhất.")
    elif al["state"] == "near":
        add("Xử lý sớm các vấn đề lặp lại trong review tiêu cực để tránh vượt ngưỡng.",
            f"Căn cứ: {rng}; tỷ lệ đang sát ngưỡng cảnh báo.",
            "Cách kiểm tra: đọc danh sách review tiêu cực bên dưới, nhóm theo chủ đề, theo dõi lại khi có review mới.")
    elif al["state"] == "under":
        add("Giữ chất lượng hiện tại và theo dõi định kỳ.",
            f"Căn cứ: {rng}; cả khoảng đều dưới ngưỡng.",
            "Cách kiểm tra: chạy lại khi có lô review mới.")
    for r in problems_of(ctx)[:3]:
        ex = ctx["examples"].get(r["key"], {}).get("neg", [])
        pre = "Rà soát chủ đề" if r["level"] == "Có dấu hiệu" else "Rà soát sớm chủ đề"
        note = "" if r["level"] == "Có dấu hiệu" else " Mới là dấu hiệu sơ bộ vì ít review, cần thêm dữ liệu để chắc hơn."
        add(f"{pre} «{r['topic']}».",
            f"Căn cứ: {r['neg_k']}/{r['mentions']} review nhắc tới là tiêu cực ({r['neg_mention']:.0%}; khoảng 95%: {r['lo']:.0%} đến {r['hi']:.0%}) "
            f"so với {r['neg_other']:.0%} ở các review không nhắc.{note}",
            f"Gợi ý kiểm tra (chỉ để tham khảo): {CHECKS[r['key']]}",
            example=" | ".join(f"«{x}»" for x in ex) or None)
    for r in strengths_of(ctx)[:2]:
        ex = ctx["examples"].get(r["key"], {}).get("pos", [])
        add(f"Giữ vững và nêu bật điểm mạnh «{r['topic']}» khi bán hàng.",
            f"Căn cứ: {r['pos_k']}/{r['mentions']} review nhắc tới là tích cực ({r['pos_mention']:.0%}) so với {r['pos_other']:.0%} ở các review không nhắc.",
            "Cách kiểm tra: đối chiếu với mô tả sản phẩm và dùng lời khen thật của khách làm điểm nhấn.",
            example=" | ".join(f"«{x}»" for x in ex) or None)
    if ctx["low"] > 0:
        add("Đọc trực tiếp các review mô hình chưa chắc chắn.",
            f"Căn cứ: {ctx['low']} review ở mức Chưa chắc chắn hoặc Nên xem lại; độ chính xác thực ở các mức này khoảng 71,7% và 55,5%.",
            "Cách kiểm tra: dùng bảng review mô hình chưa chắc bên dưới, tự đánh giá lại bằng tay.")
    if al["small"]:
        add("Thu thêm review để các tỷ lệ ổn định hơn.",
            f"Căn cứ: mới có {ctx['n']} review hợp lệ nên khoảng sai số còn rộng.",
            "Cách kiểm tra: chạy lại khi có thêm review.")
    return items


def fallback_insight(ctx: dict) -> str:
    n, cnt, al = ctx["n"], ctx["cnt"], ctx["al"]
    if n == 0:
        return "Chưa có review hợp lệ để nhận định."
    s = (f"Trong {n} review hợp lệ, {cnt['POS'] / n:.0%} tích cực, {cnt['NEU'] / n:.0%} hỗn hợp/trung lập và {cnt['NEG'] / n:.0%} tiêu cực; "
         f"tỷ lệ tiêu cực đang {STATE_VI[al['state']].lower()} ({ALERT_THRESHOLD:.0%}).")
    pr, st = problems_of(ctx), strengths_of(ctx)
    if pr:
        s += " Cần để ý: " + "; ".join(f"«{r['topic']}» ({r['neg_k']}/{r['mentions']} review nhắc là tiêu cực)" for r in pr[:2]) + "."
    if st:
        s += " Điểm mạnh: " + "; ".join(f"«{r['topic']}» ({r['pos_k']}/{r['mentions']} review nhắc là tích cực)" for r in st[:2]) + "."
    return s + " " + DISCLAIMER


def fallback_answer(ctx: dict) -> str:
    return "[Trả lời theo số liệu, không dùng AI]\n" + context_text(ctx, with_samples=False)


INSIGHT_SYSTEM = (
    "Bạn là chuyên gia phân tích dữ liệu cho chủ shop online Việt Nam. Hãy viết nhận định CỤ THỂ, dứt khoát và hữu ích để chủ shop biết nên chú ý và làm gì, "
    "dựa hoàn toàn vào phần DỮ LIỆU: nêu tên chủ đề, số liệu và trích 1-2 lời khách nguyên văn (đặt trong « »). Chép số đúng nguyên văn, không tự tính số mới. "
    "Dùng cách nói về mối liên quan ('nhiều review nhắc tới', 'có dấu hiệu'); không dùng các cụm: nguyên nhân là, chắc chắn, gây ra. "
    "Chỉ đưa vào mục 'Cần để ý' những chủ đề có nhãn 'vấn đề: Có dấu hiệu' hoặc 'vấn đề: Đáng chú ý' trong DỮ LIỆU; chủ đề 'chưa rõ' hoặc chênh lệch nhỏ thì không nhấn mạnh (nếu nhắc thì nói rõ chênh lệch nhỏ). Chỉ nêu điểm mạnh khi có nhãn 'điểm mạnh'. Không suy đoán kỳ vọng hay lý do trong đầu khách hàng. Không cần nhắc lại cảnh báo thận trọng vì giao diện đã có hộp lưu ý riêng. Không nhắc mục mức tin cậy của mô hình. "
    "Định dạng đúng như sau, tiếng Việt, ngắn gọn:\n"
    "**Tóm tắt:** 2-3 câu.\n**Cần để ý:**\n- (2-3 gạch đầu dòng)\n**Nên làm:**\n- (2-3 gạch đầu dòng hành động cụ thể)"
)
CHAT_SYSTEM = (
    "Bạn là trợ lý phân tích cho chủ shop online Việt Nam. Trả lời cụ thể và hữu ích dựa trên phần DỮ LIỆU (có thể trích lời khách trong « »); "
    "nếu dữ liệu không có thì nói: Không có trong dữ liệu. Chép số đúng nguyên văn, không tự tính số mới. "
    "Chỉ nói về mối liên quan, không dùng các cụm: nguyên nhân là, chắc chắn, gây ra. Tối đa 5 câu, tiếng Việt."
)










