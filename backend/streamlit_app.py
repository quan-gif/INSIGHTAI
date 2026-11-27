"""
Insight AI - bản demo Streamlit (1 tiến trình duy nhất, không cần frontend Next.js).

Đặt file này tại:  backend/streamlit_app.py
Chạy (trong thư mục backend, đã kích hoạt venv):
    pip install streamlit
    python -m streamlit run streamlit_app.py --server.port 8501
"""
import os
import sys
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
load_dotenv()

st.set_page_config(page_title="Insight AI", page_icon="📊", layout="wide")

LABEL_VI = {"POSITIVE": "Tích cực", "NEGATIVE": "Tiêu cực", "NEUTRAL": "Hỗn hợp / Trung lập"}
ALERT_THRESHOLD = 0.20


@st.cache_resource(show_spinner="Đang tải mô hình PhoBERT (lần đầu ~30 giây)...")
def get_analyzer():
    from app.services.nlp_service import SentimentAnalyzer
    return SentimentAnalyzer()


@st.cache_resource
def get_deepseek():
    try:
        from app.services.deepseek_service import DeepSeekService
        return DeepSeekService()
    except Exception:
        return None


SHORT = {"POS": "POSITIVE", "NEG": "NEGATIVE", "NEU": "NEUTRAL"}

def norm(label: str) -> str:
    l = str(label).upper().strip()
    l = SHORT.get(l, l)
    return l if l in LABEL_VI else "NEUTRAL"


def ask_deepseek(prompt_user: str, system: str, max_tokens: int = 300):
    ds = get_deepseek()
    if ds is None:
        return None
    try:
        r = ds.client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt_user}],
            temperature=0.5, max_tokens=max_tokens)
        return r.choices[0].message.content.strip()
    except Exception as e:  # hết tiền, mất mạng... -> không làm sập demo
        st.session_state["ai_error"] = str(e)[:120]
        return None


st.title("📊 Insight AI")
st.caption("Phân tích cảm xúc đánh giá khách hàng tiếng Việt cho chủ shop online - PhoBERT fine-tune (test macro-F1 0,858)")

with st.sidebar:
    st.header("Nhập dữ liệu")
    up = st.file_uploader("Tải file CSV (có cột 'review')", type=["csv"])
    pasted = st.text_area("...hoặc dán review (mỗi dòng 1 review)", height=160)
    run = st.button("Phân tích", type="primary", use_container_width=True)

if run:
    reviews = []
    if up is not None:
        df_in = pd.read_csv(up)
        col = "review" if "review" in df_in.columns else df_in.columns[0]
        reviews = df_in[col].dropna().astype(str).tolist()
    elif pasted.strip():
        reviews = [x.strip() for x in pasted.splitlines() if x.strip()]
    if not reviews:
        st.warning("Chưa có review nào để phân tích.")
        st.stop()
    reviews = reviews[:2000]

    an = get_analyzer()
    with st.spinner(f"Đang phân tích {len(reviews)} review..."):
        res = an.analyze_batch(reviews)
        keywords = an.extract_keywords(reviews, top_n=10)
    df = pd.DataFrame({
        "review": reviews,
        "label": [norm(r.get("label")) for r in res],
        "score": [round(float(r.get("score", 0)), 3) for r in res],
    })
    counts = df["label"].value_counts().to_dict()
    for k in LABEL_VI:
        counts.setdefault(k, 0)
    st.session_state["data"] = dict(df=df, counts=counts, keywords=keywords, total=len(df), summary=None)

data = st.session_state.get("data")
if not data:
    st.info("Tải CSV hoặc dán review ở thanh bên trái rồi bấm **Phân tích**. Có thể dùng file demo_reviews.csv.")
    st.stop()

df, counts, keywords, total = data["df"], data["counts"], data["keywords"], data["total"]
neg_rate = counts["NEGATIVE"] / total

c1, c2, c3, c4 = st.columns(4)
c1.metric("Tổng review", total)
c2.metric("Tích cực", f"{counts['POSITIVE']} ({counts['POSITIVE']/total:.0%})")
c3.metric("Hỗn hợp / Trung lập", f"{counts['NEUTRAL']} ({counts['NEUTRAL']/total:.0%})")
c4.metric("Tiêu cực", f"{counts['NEGATIVE']} ({neg_rate:.0%})")

if neg_rate >= ALERT_THRESHOLD:
    st.error(f"⚠️ Cảnh báo: tỷ lệ tiêu cực {neg_rate:.0%} vượt ngưỡng {ALERT_THRESHOLD:.0%}. Nên kiểm tra các review tiêu cực ngay.")
else:
    st.success(f"Tỷ lệ tiêu cực {neg_rate:.0%}, dưới ngưỡng cảnh báo {ALERT_THRESHOLD:.0%}.")

left, right = st.columns([1, 1])
with left:
    st.subheader("Phân bố cảm xúc")
    st.bar_chart(pd.Series({LABEL_VI[k]: v for k, v in counts.items()}))
with right:
    st.subheader("Từ khóa nổi bật")
    st.write(", ".join(keywords) if keywords else "(không có)")

st.subheader("Nhận định từ AI")
if data["summary"] is None:
    neg_s = df[df.label == "NEGATIVE"]["review"].head(5).tolist()
    pos_s = df[df.label == "POSITIVE"]["review"].head(5).tolist()
    system = ("Bạn là chuyên gia phân tích dữ liệu cho chủ shop online Việt Nam. Viết tóm tắt 2-3 câu: tỷ lệ hài lòng, "
              "1-2 vấn đề lớn nhất, 1-2 điểm mạnh. Dùng số liệu cụ thể, tiếng Việt, giọng chuyên nghiệp.")
    user = (f"Tổng: {total}; Tích cực: {counts['POSITIVE']}; Tiêu cực: {counts['NEGATIVE']}; "
            f"Hỗn hợp/trung lập (vừa khen vừa chê hoặc trung lập): {counts['NEUTRAL']}.\nReview tiêu biểu:\n"
            + "\n".join(f"- {r}" for r in neg_s + pos_s))
    with st.spinner("AI đang viết nhận định..."):
        data["summary"] = ask_deepseek(user, system) or ""
if data["summary"]:
    st.info(data["summary"])
else:
    st.caption("Chưa có nhận định AI (không gọi được DeepSeek). Số liệu phía trên vẫn là kết quả của mô hình PhoBERT. "
               + st.session_state.get("ai_error", ""))

st.subheader("Chi tiết review")
flt = st.multiselect("Lọc theo cảm xúc", list(LABEL_VI.values()), default=list(LABEL_VI.values()))
show = df.assign(label=df.label.map(LABEL_VI))
st.dataframe(show[show.label.isin(flt)], use_container_width=True, height=320)

st.subheader("💬 Hỏi đáp về dữ liệu")
q = st.chat_input("Ví dụ: Khách đang phàn nàn nhiều nhất về điều gì?")
if q:
    with st.chat_message("user"):
        st.write(q)
    system = ("Bạn là trợ lý phân tích dữ liệu cho chủ shop online Việt Nam. Trả lời ngắn gọn, thân thiện, "
              "dựa trên số liệu được cung cấp, không bịa số liệu, tiếng Việt, tối đa 3-4 câu.")
    user = (f"Tổng: {total}; Tích cực: {counts['POSITIVE']}; Tiêu cực: {counts['NEGATIVE']}; "
            f"Hỗn hợp/trung lập: {counts['NEUTRAL']}; Từ khóa: {', '.join(keywords[:5])}\nCâu hỏi: {q}")
    ans = ask_deepseek(user, system)
    with st.chat_message("assistant"):
        if ans:
            st.write(ans)
        else:
            st.write(f"[Trả lời theo số liệu, không dùng AI] Có {total} review: {counts['POSITIVE']} tích cực, "
                     f"{counts['NEGATIVE']} tiêu cực ({neg_rate:.0%}), {counts['NEUTRAL']} hỗn hợp/trung lập. "
                     f"Từ khóa nổi bật: {', '.join(keywords[:5]) or 'không có'}.")