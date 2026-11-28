# Insight AI

Phân tích cảm xúc đánh giá khách hàng tiếng Việt cho chủ shop online: nhận định, kế hoạch hành động và giải thích dự đoán, kèm giới hạn rõ ràng.
Nhóm Greater Will (AI26B0015): Dương Minh Quân (nhóm trưởng), Từ Vĩnh Quý (cố vấn sản phẩm).

## Mô hình
PhoBERT-base (vinai/phobert-base, MIT) fine-tune trên UIT-ViSFD (11.122 review điện thoại), 3 lớp: Tích cực, Tiêu cực, Hỗn hợp/Trung lập. Văn bản được tách từ bằng pyvi trước khi vào mô hình.
Kết quả trên tập test (2.224 review): macro-F1 0,858 (khoảng tin cậy 95%: 0,842 đến 0,873), độ chính xác 0,868.

## Cấu trúc
- `backend/insight_core.py`: lõi xử lý Chặng 2 (kiểm tra dữ liệu, hiệu chỉnh, 3 mức tin cậy, giải thích che từ, Wilson, chủ đề, kế hoạch hành động)
- `backend/streamlit_round2.py`: ứng dụng demo Chặng 2
- `backend/test_insight_core.py`: 14 bài kiểm thử, không cần mô hình
- `backend/calibration.json`: nhiệt độ T = 1,591 và hai ngưỡng 0,9 / 0,7
- `backend/app/`: FastAPI của Chặng 1 (nạp mô hình, gọi DeepSeek)
- `frontend/`: dashboard Next.js của Chặng 1
- `notebooks/`: fine-tune, đánh giá, hiệu chỉnh
- `data_demo/`: bộ review demo và đáp án

## Trọng số mô hình
Tải thư mục `phobert_base_finetune_s43` tại Google Drive:
https://drive.google.com/drive/folders/1_RPKAdKqSJKXvpNmrPx84qfiDtYuI5U5?usp=drive_link
rồi đặt đường dẫn vào biến môi trường `SENTIMENT_MODEL_PATH`.

## Chạy lại Chặng 2
```
cd backend
pip install -r requirements.txt   # nếu lỗi FastAPI/Starlette, dùng requirements_demo_ok.txt
cp .env.example .env              # điền DEEPSEEK_API_KEY và SENTIMENT_MODEL_PATH
python test_insight_core.py       # phải in: Tất cả kiểm thử đạt
python -m streamlit run streamlit_round2.py --server.port 8501
```

## Chạy Chặng 1 (API và dashboard)
```
cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000
cd frontend && npm install && npm run dev   # http://localhost:3000
```

## Giới hạn
Mô hình học trên review điện thoại; chưa thử với người bán hàng thật; giải thích cho biết mô hình dựa vào từ nào, không phải nguyên nhân thật. Chi tiết trong báo cáo cải tiến Chặng 2.



