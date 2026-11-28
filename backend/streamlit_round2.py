"""
Insight AI - vòng 2: Giải thích dự đoán để hỗ trợ quyết định của người bán hàng.
Đặt cùng thư mục với insight_core.py và calibration.json:  backend/streamlit_round2.py
Chạy (trong backend, đã bật venv):  python -m streamlit run streamlit_round2.py --server.port 8501
"""
import os
import sys

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
load_dotenv()
import insight_core as ic

st.set_page_config(page_title="Insight AI - Giải thích dự đoán", page_icon="📊", layout="wide")
CAL = ic.load_calibration()

PRESETS = {
    "(tự nhập)": "",
    "1. Khen rõ ràng": "Máy rất tuyệt vời, không có độ trễ luôn, ứng dụng mượt mà rất nhanh và rất đáng trải nghiệm.",
    "2. Chê rõ ràng": "Pin tụt nhanh quá, mới dùng một tuần đã phải sạc liên tục, thất vọng thật sự.",
    "3. Vừa khen vừa chê": "Sản phẩm quá tốt, pin trâu, camera chụp đẹp, hiệu năng cực ngon trong tầm giá, thiết kế sang, chỉ có cái máy hơi nặng.",
    "4. Mô hình khó đoán": "Máy tạm được, dùng cũng ổn nhưng không có gì nổi bật.",
    "5. Thiếu dữ liệu (chỉ có biểu tượng)": "👍👍👍 !!!",
    "6. Quá ngắn": "ok",
    "7. Không dấu": "May dung rat tot pin trau giao hang nhanh dong goi can than",
    "8. Không phải tiếng Việt": "这个手机很好用，电池也很耐用",
    "9. Ngoài phạm vi điện thoại": "Cái nồi chiên không dầu này nấu rất nhanh và dễ lau chùi.",
}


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


def ask_deepseek(system, user, max_tokens=1200):
    ds = get_deepseek()
    if ds is None:
        return None, "không khởi tạo được DeepSeek"
    try:
        r = ds.client.chat.completions.create(
            model="deepseek-chat", temperature=0.3, max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        if r.choices[0].finish_reason == "length":      # bị cắt giữa chừng -> coi như lỗi để gọi lại ngắn hơn
            return None, "length"
        return r.choices[0].message.content.strip(), None
    except Exception as e:   # hết tiền, mất mạng... -> không làm sập demo
        return None, str(e)[:120]


def ai_checked(system, user, pool_text):
    """Gọi AI tối đa 2 lần; chỉ trả văn bản qua được ic.validate_ai. Trả (text, nguồn)."""
    err = None
    for attempt in range(2):
        text, err = ask_deepseek(system, user)
        if text is None and err == "length":
            user += "\n\nBản trước bị dài quá nên bị cắt. Viết ngắn hơn, tối đa 150 từ."
            continue
        if text is None:
            return None, "error:" + (err or "")
        problems = ic.validate_ai(text, pool_text)
        if not problems:
            return text, "ai"
        err = "; ".join(problems[:3])
        user += "\n\nBản trước vi phạm quy tắc: " + err + ". Viết lại, chỉ dùng số trong DỮ LIỆU."
    return None, "invalid:" + (err or "")


st.title("📊 Insight AI")
st.caption("Giải thích dự đoán cảm xúc review để người bán hàng quyết định - PhoBERT fine-tune trên review điện thoại (UIT-ViSFD)")

tab2, tab1, tab3 = st.tabs(["1. Cả shop: nhận định và kế hoạch hành động", "2. Giải thích một review", "3. Phương pháp và giới hạn"])

# ============================================================================ TAB 1
with tab1:
    choice = st.selectbox("Ca mẫu (hoặc tự nhập):", list(PRESETS))
    text = st.text_area("Review", value=PRESETS[choice], key=f"ta_{choice}", height=110)
    if st.button("Phân tích review này", type="primary"):
        q = ic.quality_check(text)
        res = dict(text=text, q=q)
        if not q["blocked"]:
            an = get_analyzer()
            P, trunc = ic.score_texts(an, [text], CAL["T"])
            soft = q["soft"] + (["truncated"] if trunc[0] else [])
            c = int(P[0].argmax())
            res.update(P=P[0], soft=soft, label=ic.CLASSES[c], conf=float(P[0][c]),
                       tier=ic.tier_of(float(P[0][c]), soft, CAL))
            with st.spinner("Đang tìm từ ảnh hưởng tới dự đoán..."):
                res["exp"] = ic.explain(an, text, CAL["T"])
        st.session_state["single"] = res

    r = st.session_state.get("single")
    if r:
        q = r["q"]
        if q["blocked"]:
            st.error(f"**Không đủ dữ liệu để dự đoán.** {q['message']} Hệ thống không đoán bừa; bạn có thể bỏ review này khỏi thống kê.")
        else:
            for code in r["soft"]:
                st.warning(ic.SOFT_MSG[code])
            tier = r["tier"]
            box = {"clear": st.success, "unsure": st.warning, "review": st.error}[tier]
            acc, share = ic.TIER_FACTS[tier]
            box(f"**Dự đoán: {ic.CLASS_VI[r['label']]}** - mức tin cậy **{ic.TIER_VI[tier]}** "
                f"(xác suất đã hiệu chuẩn {r['conf']:.0%}). "
                f"Trên tập kiểm tra, các dự đoán ở mức này đúng khoảng {acc} (chiếm {share} số review).")
            if tier != "clear":
                st.caption("Nên đọc review này trực tiếp trước khi dựa vào nhãn của mô hình.")
            for k, name in enumerate(ic.CLASSES):
                st.progress(float(r["P"][k]), text=f"{ic.CLASS_VI[name]}: {r['P'][k]:.0%}")

            st.markdown("**Từ ảnh hưởng tới dự đoán của mô hình** (▲ ủng hộ dự đoán, ▼ đi ngược dự đoán)")
            st.markdown(ic.highlight_html(r["exp"]), unsafe_allow_html=True)
            sup, aga = ic.top_words(r["exp"])
            if sup:
                st.write("Ủng hộ dự đoán: " + ", ".join(f"**{w}** ({e:+.1f})" for w, e in sup))
            if aga:
                st.write("Đi ngược dự đoán: " + ", ".join(f"**{w}** ({e:+.1f})" for w, e in aga))
            if not sup and not aga:
                st.caption("Không có từ đơn lẻ nào ảnh hưởng rõ: dự đoán dựa trên nhiều tín hiệu cùng lúc, xóa một từ không đổi được kết quả.")
            if r["exp"]["cut_words"]:
                st.caption("Review dài: chỉ giải thích 120 từ đầu tiên.")
            st.info("Giải thích cho biết **từ nào làm mô hình nghiêng về dự đoán này**. Đây là xấp xỉ hành vi của mô hình, "
                    "không phải lý do thật khiến khách hàng đánh giá như vậy.")
            with st.expander("Cách tính"):
                st.write(f"Xác suất được hiệu chuẩn bằng nhiệt độ T = {CAL['T']:.2f} (đo trên tập val). "
                         f"Ngưỡng mức tin cậy: Rõ ràng từ {CAL['t_clear']:.0%}, Chưa chắc chắn từ {CAL['t_unsure']:.0%}. "
                         "Từ ảnh hưởng: xóa lần lượt từng từ rồi đo log-odds của lớp dự đoán giảm bao nhiêu.")

# ============================================================================ TAB 2 (hiển thị đầu tiên)
with tab2:
    up = st.file_uploader("Tải CSV (cột 'review')", type=["csv"])
    pasted = st.text_area("...hoặc dán review (mỗi dòng 1 review)", height=120)
    if st.button("Phân tích cả shop", type="primary"):
        reviews = []
        if up is not None:
            d = pd.read_csv(up)
            col = "review" if "review" in d.columns else d.columns[0]
            reviews = d[col].tolist()
        elif pasted.strip():
            reviews = [x for x in pasted.splitlines() if x.strip()]
        if not reviews:
            st.warning("Chưa có review nào.")
        else:
            an = get_analyzer()
            with st.spinner(f"Đang phân tích {len(reviews)} review..."):
                st.session_state["shop"] = ic.analyze_reviews(an, reviews[:3000], CAL)
            st.session_state["shop_ai"] = None
            st.session_state["chat"] = []

    df = st.session_state.get("shop")
    if df is not None:
        ctx = ic.build_context(df)
        ok = df[df.status == "ok"]
        n = ctx["n"]
        a_, b_, c_, d_ = st.columns(4)
        a_.metric("Review nhận được", ctx["total"])
        b_.metric("Dùng để thống kê", n)
        c_.metric("Không đủ dữ liệu", ctx["blocked"])
        d_.metric("Trùng lặp (bỏ)", ctx["dup"])
        if n == 0:
            st.error("Không có review hợp lệ để thống kê.")
        else:
            cnt, al = ctx["cnt"], ctx["al"]

            # ================= TÓM TẮT NHANH (kiểu dashboard) =================
            st.subheader("✨ Tóm tắt nhanh")
            if st.session_state.get("shop_ai") is None:
                pool = ic.context_text(ctx)
                with st.spinner("AI đang viết nhận định..."):
                    st.session_state["shop_ai"] = ai_checked(ic.INSIGHT_SYSTEM, "DỮ LIỆU:\n" + pool, pool)
            txt, src = st.session_state["shop_ai"]
            if txt:
                st.success("**Nhận định từ AI**\n\n" + txt)
            else:
                why = "không gọi được DeepSeek" if str(src).startswith("error") else "bản AI chưa đạt kiểm tra câu chữ"
                st.success("**Nhận định (bản mẫu tính từ số liệu)**\n\n" + ic.fallback_insight(ctx))
                st.caption(f"Đang dùng bản mẫu vì {why}. {str(src).split(':', 1)[1] if ':' in str(src) else ''}")
            dot = {"green": "🟢", "red": "🔴", "orange": "🟠"}
            for color, line in ic.quick_summary(ctx):
                st.markdown(f"{dot[color]} {line}")
            if st.button("Viết lại nhận định"):
                st.session_state["shop_ai"] = None
                st.rerun()

            m1, m2, m3 = st.columns(3)
            m1.metric("Tích cực", f"{cnt['POS']} ({cnt['POS']/n:.0%})")
            m2.metric("Hỗn hợp / Trung lập", f"{cnt['NEU']} ({cnt['NEU']/n:.0%})")
            m3.metric("Tiêu cực", f"{cnt['NEG']} ({cnt['NEG']/n:.0%})")
            rng = f"tỷ lệ tiêu cực {al['rate']:.0%} (khoảng 95%: {al['lo']:.0%} đến {al['hi']:.0%}), ngưỡng {ic.ALERT_THRESHOLD:.0%}"
            if al["state"] == "over":
                st.error(f"⚠️ **Cần xử lý ngay:** {rng}, vượt ngưỡng cảnh báo.")
            elif al["state"] == "near":
                st.warning(f"🟠 **Cần để ý:** {rng}, đang sát ngưỡng cảnh báo; nên xử lý sớm các vấn đề lặp lại.")
            else:
                st.success(f"✅ **Ổn định:** {rng}, dưới ngưỡng cảnh báo.")

            # ================= KẾ HOẠCH HÀNH ĐỘNG =================
            st.subheader("Kế hoạch hành động (xếp theo ưu tiên)")
            plan = ic.action_plan(ctx)
            for i, it in enumerate(plan, 1):
                with st.container(border=True):
                    st.markdown(f"**{i}. {it['action']}**")
                    st.write(it["why"])
                    if it.get("example"):
                        st.write("Ví dụ khách viết: " + it["example"])
                    st.write(it["check"])
                    st.caption(it["disclaimer"])
            if not plan:
                st.info("Chưa có hành động nào đủ bằng chứng. Cần thêm review.")

            # ================= LƯU Ý KHI DÙNG KẾT QUẢ =================
            with st.container(border=True):
                st.markdown("### ⚠️ Lưu ý khi dùng kết quả này")
                for note in ic.caution_notes(ctx):
                    st.markdown("- " + note)

            # ================= CHỦ ĐỀ =================
            st.subheader("Chủ đề được nhắc")
            tt = ctx["table"]
            if tt["rows"]:
                st.dataframe(pd.DataFrame([{
                    "Chủ đề": r["topic"], "Số review nhắc": r["mentions"],
                    "Tiêu cực khi nhắc": f"{r['neg_mention']:.0%} ({r['lo']:.0%}-{r['hi']:.0%})",
                    "Tiêu cực khi không nhắc": f"{r['neg_other']:.0%}",
                    "Vấn đề": r["level"], "Điểm mạnh": r["strength"] or "-"} for r in tt["rows"]]),
                    use_container_width=True, hide_index=True)
                st.caption("'Có dấu hiệu': từ 10 review và khoảng sai số tách khỏi nhóm còn lại. 'Đáng chú ý': chênh lệch rõ nhưng ít dữ liệu nên mới là sơ bộ.")
            else:
                st.info("Chưa chủ đề nào có đủ review để thống kê.")
            if tt["hidden"]:
                st.caption(f"{tt['hidden']} chủ đề bị ẩn vì có dưới {ic.MIN_TOPIC_N} review nhắc tới.")
            st.bar_chart(pd.Series({ic.CLASS_VI[k]: v for k, v in cnt.items()}))

            # ================= DANH SÁCH REVIEW =================
            st.subheader("Review tiêu cực (để đọc ngay)")
            neg = ok[ok.label == "NEG"].sort_values("conf", ascending=False)
            st.dataframe(neg.assign(conf=neg.conf.round(2), tier=neg.tier.map(ic.TIER_VI))[["review", "conf", "tier"]],
                         use_container_width=True, height=240, hide_index=True)
            st.subheader("Review mô hình chưa chắc (nên đọc trực tiếp)")
            low = ok[ok.tier.isin(["review", "unsure"])].sort_values("conf")
            st.caption(f"{len(low)} review ở mức Chưa chắc chắn hoặc Nên xem lại.")
            st.dataframe(low.assign(label=low.label.map(ic.CLASS_VI), tier=low.tier.map(ic.TIER_VI), conf=low.conf.round(2))
                         [["review", "label", "conf", "tier"]], use_container_width=True, height=240, hide_index=True)
        bad = df[df.status != "ok"]
        if len(bad):
            with st.expander(f"Review không dùng được ({len(bad)})"):
                st.dataframe(bad[["review", "status", "reason"]], use_container_width=True, hide_index=True)

        # ---- Chatbot: chỉ trả lời dựa trên số liệu của lô này ----
        st.subheader("💬 Hỏi đáp về dữ liệu")
        for role, msg in st.session_state.get("chat", []):
            with st.chat_message(role):
                st.write(msg)
        q = st.chat_input("Ví dụ: Khách đang phàn nàn nhiều nhất về điều gì?")
        if q:
            st.session_state.setdefault("chat", []).append(("user", q))
            pool = ic.context_text(ctx) + "\n" + q
            ans, src = ai_checked(ic.CHAT_SYSTEM, f"DỮ LIỆU:\n{ic.context_text(ctx)}\n\nCÂU HỎI: {q}", pool)
            if not ans:
                ans = ic.fallback_answer(ctx)
            st.session_state["chat"].append(("assistant", ans))
            st.rerun()

# ============================================================================ TAB 3
with tab3:
    st.markdown(f"""
**Mô hình:** PhoBERT-base fine-tune trên UIT-ViSFD (11.122 review điện thoại). Trên tập test: macro-F1 0,858, độ chính xác 0,868.

**Xác suất hiệu chuẩn:** xác suất gốc quá tự tin; sau khi chia cho nhiệt độ T = {CAL['T']:.2f}, sai số hiệu chuẩn (ECE) giảm từ 0,092 xuống 0,042.

**Ba mức tin cậy (ngưỡng {CAL['t_clear']:.0%}/{CAL['t_unsure']:.0%}):**

| Mức | Độ chính xác thực (test) | Độ chính xác thực (val) |
|---|---|---|
| Rõ ràng | 94,8% | 96,1% |
| Chưa chắc chắn | 71,7% | 73,0% |
| Nên xem lại | 55,5% | 47,4% (chỉ 57 review) |

**Giải thích:** xóa từng từ, đo log-odds giảm bao nhiêu. Kiểm chứng trên 200 review test: xóa 1 từ quan trọng nhất làm log-odds giảm 1,26, xóa 1 từ ngẫu nhiên chỉ giảm 0,07; đổi nhãn 26% so với 3,5%. Từ "quan trọng nhất" được chọn bằng chính phép đo này nên đây là kiểm tra nhất quán, không phải bằng chứng độc lập.

**Giới hạn cần biết:**
- Chỉ huấn luyện trên review điện thoại; review sản phẩm khác có thể sai mà vẫn có vẻ tự tin.
- Lớp "Hỗn hợp / Trung lập" gộp review trung lập và review vừa khen vừa chê.
- Mô hình sai khoảng 13% review; mức "Rõ ràng" vẫn sai khoảng 5%.
- Review có nhiều tín hiệu giống nhau: xóa một từ gần như không đổi kết quả, từ tô sáng yếu.
- Mô hình đôi khi dựa vào từ chung chung (ví dụ "sản phẩm").
- Chủ đề dùng từ điển từ khóa, chưa kiểm định; tỷ lệ theo chủ đề là mối liên quan, không phải nguyên nhân.
- Khuyến nghị chỉ để tham khảo; chưa có thử nghiệm với người bán hàng thật.
""")











