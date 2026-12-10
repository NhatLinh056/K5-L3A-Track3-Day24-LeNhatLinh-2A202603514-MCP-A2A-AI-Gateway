# Báo cáo Day 24 · Track 3 · Lê Nhật Linh · 2A202603514

Fork: https://github.com/NhatLinh056/K5-L3A-Track3-Day24-LeNhatLinh-2A202603514-MCP-A2A-AI-Gateway

## 0. Dự đoán (ghi trước thí nghiệm fault)

Luật xử lý hiện tại dùng 398 yêu cầu MCP cho 100 case ở lần `dev` không lỗi. Gateway thử tối đa 3 lần cho 503 độc lập. Tôi dự đoán:

| Điều kiện | `retries` dự đoán | `fallback_cases` dự đoán | Cơ chế |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Không có 503. |
| `fault=0.05` | 15–30 | 0–1 | Khoảng 5% lượt gọi đầu cần retry; xác suất ba lần lỗi liên tiếp thấp. |
| `fault=0.2` | 80–120 | 1–6 | Retry tăng theo xác suất 503; khoảng `398 × 0,2³ ≈ 3,2` lời gọi có thể hết ba lần. |

Số thực đo và đối chiếu sẽ được bổ sung sau ba lần chạy thí nghiệm. Lần chạy `dev` không thuộc thí nghiệm fault.
