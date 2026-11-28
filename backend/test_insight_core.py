"""Chạy: python test_insight_core.py  (không cần mô hình)"""
import numpy as np
from insight_core import *
from insight_core import _num_tokens

def test_quality():
    assert quality_check("")["code"] == "empty"
    assert quality_check(None)["code"] == "empty"
    assert quality_check("   ")["code"] == "empty"
    assert quality_check("👍👍👍 !!!")["code"] == "symbols_only"
    assert quality_check("ok")["code"] == "too_short"
    assert quality_check("这个手机很好用，电池也很耐用")["code"] == "non_vietnamese"
    q = quality_check("May dung rat tot pin trau giao hang nhanh")
    assert not q["blocked"] and "no_diacritics" in q["soft"]
    q = quality_check("Tốt")
    assert not q["blocked"] and "short_text" in q["soft"]
    q = quality_check("Máy dùng mượt, pin trâu, giao hàng nhanh")
    assert not q["blocked"] and q["soft"] == []

def test_edge_cases():
    assert quality_check(float("nan"))["code"] == "empty"                       # ô trống CSV
    assert quality_check("https://shope.ee/abc123xyz")["code"] == "url_only"
    assert quality_check("Máy tốt lắm, xem thêm tại https://shope.ee/abc")["blocked"] is False
    assert "low_info" in quality_check("hahahahahahahahaha")["soft"]
    assert "low_info" in quality_check("tốt tốt tốt tốt tốt tốt")["soft"]
    assert "low_info" not in quality_check("Máy dùng mượt, pin trâu, giao hàng nhanh")["soft"]
    assert tier_of(0.97, ["low_info"], DEFAULT_CAL) == "unsure"
    assert norm_key(float("nan")) == ""
    import pandas as pd, io
    d = pd.read_csv(io.StringIO('review\n"Tốt lắm shop"\n""\n"pin yếu"\n'))
    assert [quality_check(x)["code"] for x in d.review] == ["ok", "empty", "ok"]


def test_out_of_scope():
    assert "out_of_scope" in quality_check("Cái nồi chiên không dầu này nấu nhanh, dễ lau chùi, rất đáng tiền.")["soft"]
    assert "out_of_scope" in quality_check("Áo mặc vừa, vải mát nhưng màu hơi nhạt so với hình.")["soft"]
    assert "out_of_scope" not in quality_check("Giao hàng nhanh, shop tư vấn nhiệt tình, rất hài lòng.")["soft"]
    assert "out_of_scope" not in quality_check("Máy chạy mượt, pin trâu, màn hình đẹp, rất hài lòng.")["soft"]
    assert "out_of_scope" not in quality_check("Tốt lắm")["soft"]            # quá ngắn thì không kết luận ngoài phạm vi
    assert tier_of(0.98, ["out_of_scope"], DEFAULT_CAL) == "unsure"


def test_wilson_alert():
    lo, hi = wilson(0, 0); assert (lo, hi) == (0.0, 1.0)
    lo, hi = wilson(6, 30); assert 0.09 < lo < 0.10 and 0.37 < hi < 0.38       # khoảng rộng khi n nhỏ
    lo2, hi2 = wilson(200, 1000); assert hi2 - lo2 < hi - lo
    assert alert_state(6, 30)["state"] == "near" and not alert_state(6, 30)["small"]
    assert alert_state(4, 20)["small"]
    assert alert_state(400, 1000)["state"] == "over"
    assert alert_state(50, 1000)["state"] == "under"
    assert alert_state(0, 0)["state"] == "none"

def test_tier():
    cal = DEFAULT_CAL
    assert tier_of(0.95, [], cal) == "clear"
    assert tier_of(0.95, ["no_diacritics"], cal) == "unsure"     # bị hạ vì dữ liệu kém
    assert tier_of(0.8, [], cal) == "unsure"
    assert tier_of(0.5, [], cal) == "review"
    assert tier_of(0.9, [], cal) == "clear" and tier_of(0.7, [], cal) == "unsure"

def test_softmax_T():
    z = np.array([[2.0, 0.0, -1.0]])
    assert softmax(z, 1.0).max() < softmax(z, 0.5).max()
    assert softmax(z, 1.591).max() < softmax(z, 1.0).max()       # T>1 làm bớt tự tin
    assert abs(softmax(z, 1.591).sum() - 1) < 1e-9

def test_topics_and_reco():
    pos = ["Máy mượt, giao hàng nhanh, đóng gói đẹp"] * 40
    neg = ["Pin tụt nhanh, sạc lâu, thất vọng"] * 15
    texts, labels = pos + neg, ["POS"] * 40 + ["NEG"] * 15
    t = topic_table(texts, labels)
    names = {r["topic"]: r for r in t["rows"]}
    assert names["Pin và sạc"]["level"] == "Có dấu hiệu" and names["Pin và sạc"]["mentions"] == 15
    rec = recommend(t)
    assert rec and all("chưa chứng minh nguyên nhân" in r["disclaimer"] for r in rec)
    # chủ đề ít hơn 10 review bị ẩn
    t2 = topic_table(["Pin tệ"] * 3 + ["Máy ổn áp"] * 30, ["NEG"] * 3 + ["POS"] * 30)
    assert all(r["topic"] != "Pin và sạc" for r in t2["rows"]) and t2["hidden"] >= 1

def test_validator():
    ok = "Có 12 review nhắc tới pin. Đây là mối liên quan trong dữ liệu, chưa chứng minh nguyên nhân."
    assert validate_text(ok, ["12"]) == []
    assert validate_text("Nguyên nhân là pin yếu. " + DISCLAIMER, [])            # cụm cấm
    assert validate_text("Chắc chắn do pin. " + DISCLAIMER, [])
    assert validate_text("Pin gây ra phàn nàn. " + DISCLAIMER, [])
    assert validate_text("Có 99% khách chê pin. " + DISCLAIMER, ["12"])            # số bịa
    assert validate_text("Pin hơi yếu.", [])                                       # thiếu câu lưu ý

def test_highlight_escape():
    exp = dict(words=["<b>tốt</b>", "máy"], effects=[1.5, 0.0], pred="POS", cut_words=False)
    h = highlight_html(exp)
    assert "<b>" not in h and "&lt;b&gt;" in h and "▲" in h

def _fake_df():
    import pandas as pd
    rows = []
    for i in range(40):
        rows.append(dict(review="Máy mượt, giao hàng nhanh", status="ok", label="POS", conf=0.97, tier="clear"))
    for i in range(15):
        rows.append(dict(review=f"Pin tụt nhanh, sạc lâu, thất vọng {i}", status="ok", label="NEG", conf=0.95, tier="clear"))
    rows += [dict(review="👍", status="blocked", label=None, conf=None, tier=None),
             dict(review="Máy mượt, giao hàng nhanh", status="duplicate", label=None, conf=None, tier=None)]
    return pd.DataFrame(rows)

def test_context_and_plan():
    ctx = build_context(_fake_df())
    assert ctx["n"] == 55 and ctx["blocked"] == 1 and ctx["dup"] == 1 and ctx["cnt"]["NEG"] == 15
    plan = action_plan(ctx)
    assert len(plan) >= 2
    for it in plan:
        assert it["disclaimer"] == DISCLAIMER
        assert validate_text(f"{it['action']} {it['why']} {it['check']} {it['disclaimer']}", _num_tokens(context_text(ctx, False))) == []
    assert any("Pin và sạc" in it["action"] for it in plan)

def test_validate_ai():
    ctx = build_context(_fake_df()); pool = context_text(ctx)
    good = "Tỷ lệ tiêu cực là 27%, vượt ngưỡng 20%. Có dấu hiệu liên quan tới pin."
    assert validate_ai(good, pool) == []
    assert validate_ai("Nguyên nhân là pin yếu.", pool)
    assert validate_ai("Có 83% khách hài lòng.", pool)          # số bịa
    assert validate_ai("Chắc chắn pin kém.", pool)
    # lời khách trích nguyên văn có chữ "chắc chắn" thì không bị chặn
    assert validate_ai("Khách viết «chắc chắn không mua lại» về pin.", pool) == []
    # văn xuôi tự nhiên (bởi vì, đảm bảo) không còn bị chặn oan
    assert validate_ai("Pin được nhắc nhiều vì khách dùng game nhiều, đảm bảo theo dõi thêm.", pool) == []

def test_fallbacks_valid():
    ctx = build_context(_fake_df())
    assert "chưa chứng minh nguyên nhân" in fallback_insight(ctx)
    assert validate_ai(fallback_insight(ctx), context_text(ctx)) == []
    empty = build_context(_fake_df().iloc[0:0])
    assert action_plan(empty) == [] and "Chưa có" in fallback_insight(empty)


def test_small_sample_still_useful():
    """Cỡ mẫu nhỏ (30) vẫn phải ra hành động cụ thể; cảnh báo thận trọng nằm ở hộp riêng, không ở hành động số 1."""
    import pandas as pd
    rows = [dict(review=f"Máy mượt, giao hàng nhanh {i}", status="ok", label="POS", conf=0.96, tier="clear") for i in range(18)]
    rows += [dict(review=f"Pin tụt nhanh, nóng máy {i}", status="ok", label="NEG", conf=0.95, tier="clear") for i in range(7)]
    rows += [dict(review=f"Hàng tạm ổn {i}", status="ok", label="NEU", conf=0.8, tier="unsure") for i in range(5)]
    ctx = build_context(pd.DataFrame(rows))
    assert ctx["n"] == 30 and ctx["al"]["state"] == "near"
    plan = action_plan(ctx)
    assert plan[0]["action"].startswith("Xử lý sớm") and "Chưa kết luận" not in plan[0]["action"]
    assert any("Pin và sạc" in it["action"] and it["example"] for it in plan)
    assert any("điểm mạnh" in it["action"] for it in plan)
    qs = quick_summary(ctx)
    assert len(qs) == 4 and any("Cần để ý nhất" in t for _, t in qs)
    notes = caution_notes(ctx)
    assert "Đừng quá tập trung vào các đánh giá ban đầu" in notes[0]
    assert any("chưa chứng minh nguyên nhân" in x for x in notes)
    assert validate_ai(fallback_insight(ctx), context_text(ctx)) == []


def test_preliminary_topic_level():
    texts = ["Pin tụt nhanh"] * 6 + ["Máy mượt tốt"] * 20
    t = topic_table(texts, ["NEG"] * 6 + ["POS"] * 20)
    r = [x for x in t["rows"] if x["topic"] == "Pin và sạc"][0]
    assert r["mentions"] == 6 and r["level"] == "Đáng chú ý"        # ít review nên chỉ 'sơ bộ'


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("OK ", name)
    print("Tất cả kiểm thử đạt.")




    



