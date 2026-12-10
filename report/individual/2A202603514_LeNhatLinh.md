# Báo cáo Day 24 · Track 3 · Lê Nhật Linh · 2A202603514

Fork: https://github.com/NhatLinh056/K5-L3A-Track3-Day24-LeNhatLinh-2A202603514-MCP-A2A-AI-Gateway

## 0. Dự đoán (đã commit trước thí nghiệm fault)

Commit dự đoán: `091ed69`. Luật xử lý dùng 398 yêu cầu MCP cho 100 case ở lần `dev` không lỗi. Gateway thử tối đa 3 lần cho 503 độc lập. Dự đoán đã ghi trong commit:

| Điều kiện | `retries` dự đoán | `fallback_cases` dự đoán | Cơ chế |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Không có 503. |
| `fault=0.05` | 15–30 | 0–1 | Khoảng 5% lượt gọi đầu cần retry; ba lỗi liên tiếp hiếm. |
| `fault=0.2` | 80–120 | 1–6 | Khoảng `398 × 0,2³ ≈ 3,2` lời gọi có thể hết ba lần. |

Ba lần chạy đều nằm trong khoảng dự đoán: lần lượt `0/0`, `23/0`, `91/4` cho `retries/fallback_cases`. Ở `fault=0.2`, `requests=390` thay vì 398 vì 4 case dừng sớm tại tool lỗi; ước lượng 3,2 chỉ là kỳ vọng trên lượt gọi cơ sở. Mọi lần fault dùng cùng `workflow_sha=eeaee4b44b10`.

## 1. Thí nghiệm độ bền

Số từ `results/runs.csv`; mỗi điều kiện chạy một lần với server khởi động riêng. `fault` là xác suất tiêm lỗi 503 trên từng call, không phải tỷ lệ case lỗi.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | `eeaee4b44b10` | 398 | 398 | 0 | 0 | 0 |
| `fault=0.05` | `eeaee4b44b10` | 398 | 421 | 23 | 0 | 0 |
| `fault=0.2` | `eeaee4b44b10` | 390 | 481 | 91 | 4 | 4 |

- Ở `fault=0.05`, 23 retry che hết các lỗi tạm thời: 0/100 case phải dùng fallback. Ở `fault=0.2`, 91 retry vẫn còn 4/100 case cạn ba lần thử.
- `server_calls - requests` là 0, 23, 91 tương ứng ba điều kiện; bằng số retry vì mỗi retry là một call bổ sung. Ở `fault=0.2`, `requests` giảm 8 so với mức không lỗi do bốn nhánh dừng sớm.
- `L3A_MOCK_009`, `011`, `039`, `072` fallback ở `fault=0.2`: lần lượt lỗi tại `get_order`, `get_payments`, `get_policy`, `get_order_items`. Output của các case đó là `insufficient_evidence`, `needs_investigation`, không hoàn tiền. Lần `final` sau khi tắt fault có 398 requests, 0 retry, 0 fallback và khôi phục kết luận từ evidence.

## 2. Naive so với resilient (`day24 simulate`)

`day24 simulate` là mô phỏng offline có cùng kịch bản cho hai đường chạy; số calls không phải phép đo của 100 case.

| Scenario | Naive | Naive calls | Resilient | Resilient calls | Retry | Dedup |
|---|---|---:|---|---:|---:|---:|
| happy_path | OK | 4 | OK | 4 | 0 | 0 |
| transient_timeout | CRASH | 2 | OK | 3 | 1 | 0 |
| server_503_twice | CRASH | 1 | OK | 4 | 2 | 0 |
| hung_call | OK | 2 | OK | 3 | 1 | 0 |
| full_outage | CRASH | 2 | FALLBACK | 4 | 2 | 0 |
| not_found | CRASH | 1 | FALLBACK | 1 | 0 | 0 |
| bad_response | CRASH | 2 | FALLBACK | 2 | 0 | 0 |
| duplicate_calls | OK | 5 | OK | 2 | 0 | 3 |
| llm_primary_down | CRASH | 1 | OK (secondary) | 1 | 0 | 0 |
| llm_bad_json | CRASH | 1 | OK (secondary) | 1 | 0 | 0 |
| llm_all_down | CRASH | 1 | FALLBACK (rule) | 1 | 0 | 0 |

Ở `transient_timeout`, naive crash sau 2 calls; resilient thêm 1 retry và hoàn thành sau 3 calls. `ResilientGateway._call_with_retry` đặt timeout, phân loại lỗi và retry có giới hạn. Ở `duplicate_calls`, cache idempotency giảm server calls từ 5 xuống 2. Workflow nộp bài không gọi LLM; ba dòng LLM chỉ là thử hạ tầng có sẵn.

## 3. Phân tích 3 case

Refs dưới đây do MCP server cấp trong lần `final`; cùng refs nằm trong output, trace và audit của ZIP.

### 3.1 `L3A_MOCK_007`: thiếu evidence

Khách nói đã trả tiền cho đơn `17730abfa8d9d28e57620c6e99043790` nhưng không được phản hồi. Order agent gọi `get_order`; response có `found=false`, ref `ev_MOCK_MY15npthwBJq9ySuJJxW10_hf8Hbhvxw`. Không có bằng chứng xác nhận đơn và thanh toán, nên `insufficient_evidence`, `needs_investigation`, confidence 0,2, hoàn 0 BRL. Đây là thiếu bằng chứng, không phải chứng minh lời khách sai.

### 3.2 `L3A_MOCK_021`: xung đột nguồn

Khách nói giao trễ 22 ngày. Order agent gọi `get_order`, `get_order_items`; shipment agent gọi `get_shipment`; policy agent gọi `get_policy(data_sources)` và `get_policy(late_delivery)`. Refs: `ev_MOCK_tmLRs6u-TycdcmivbujgACGTTYZdOtEw`, `ev_MOCK_v_ba8FAqlJ49LDFOA1-cxpDOHT6b3M2b`, `ev_MOCK_MWERXzcH4zkWZYagrgkufhf-_JQgpRRi`, `ev_MOCK_4lzGEChKGlZvqd1o10-81VOUSt6g-SwY`, `ev_MOCK_AzWL_EsAr_5YjIfDgNGoXQK6hTmX676w`.

Order ghi giao ngày 08/01/2018; carrier tracking ghi 09/01/2018, sau ngày hẹn 18/12/2017. Policy chọn shipment làm nguồn chuẩn, nên `data_conflicts` ghi `CARRIER_AUTHORITATIVE`. Seller bàn giao 29/11/2017, trước hạn 04/12/2017; trách nhiệm thuộc logistics provider. Kết luận `late_delivery_logistics`, confidence 0,96, hoàn phí ship 14,10 BRL.

### 3.3 `L3A_MOCK_045`: kết luận còn giới hạn

Khách nói chưa nhận đơn `710f37eedfb2fb87e94a613ba119a086`. Order agent gọi `get_order`, `get_order_items`; shipment agent gọi `get_shipment`. Refs: `ev_MOCK_-n4sj9COreKqWmlzWSguZINT3jSiStPq`, `ev_MOCK_OgVhwLQ_H49DNefyRUMe-0-cQBtM1iRf`, `ev_MOCK_r7ioU-4TbDvSn0A6FPgemeucfNZ1F0Ys`. Carrier ghi đã giao ngày 16/03/2018, trước ngày hẹn 11/04/2018. Workflow trả `unsupported_claim`, `no_action`, confidence 0,93, hoàn 0 BRL. Điểm chưa chắc: một scan giao hàng không chứng minh chính khách đã nhận. Trong vận hành thật cần xác nhận người nhận hoặc bằng chứng ký nhận trước khi bác yêu cầu.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist 2016–2018 và refund/lỗi được bổ sung | Kết luận đúng trên bộ 100 case không chứng minh quy tắc đúng với giao dịch hiện tại hay lỗi chưa được tiêm. |
| Lời khiếu nại tiếng Anh sinh từ mẫu | Nhánh từ khóa có thể phân loại sai lời khách mơ hồ, đa ngôn ngữ hoặc nhiều vấn đề trong một tin. |
| Gateway local, lỗi 503 ngẫu nhiên theo `--fault-rate` | Số retry/fallback của ba lần chạy không dự báo tỷ lệ lỗi mạng thật hoặc outage kéo dài. |
| Scorer đối chiếu đáp án có sẵn | Điểm cao chỉ chứng minh khớp oracle mô phỏng, chưa chứng minh quyết định chăm sóc khách phù hợp ngoài đời. |

## 5. Ghi nhận hỗ trợ

Dùng OpenAI Codex để đọc repo, xây `solve_case`, chạy kiểm thử và tổng hợp báo cáo. Đã đọc README, GUIDE, RULES, RUBRIC, ARCHITECTURE, mock-server, resilience và public contracts trong repo. Không trao đổi với người khác. Policy và dữ liệu case lấy qua MCP khi kiểm tra; số đo lấy từ lệnh lab. Tôi chịu trách nhiệm giải thích và kiểm tra lại code trước khi nộp.

## 6. Bonus

Không làm bonus; ưu tiên hoàn thành phần bắt buộc.
