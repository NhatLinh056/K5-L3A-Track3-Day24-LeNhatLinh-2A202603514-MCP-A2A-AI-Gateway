# Architecture Record · Day 24 · Track 3

## 1. System overview

`day24 run` đọc 100 input và ghi `case_received`. `solve_case` lấy order qua MCP, giao từng truy vấn cần thiết cho specialist, áp policy, kiểm output, rồi ghi `verification_completed`. CLI kiểm schema, ghi output và `case_finalized`. Không đọc file dữ liệu server trong workflow. Không dùng LLM; các quyết định là luật xác định từ evidence và policy.

## 2. Agent ownership

| Actor | Input | Tool được gọi | Output/handoff |
|---|---|---|---|
| Coordinator | `case_id`, `referenced_order_ids`, lời khách | Không | Chọn nhánh điều tra, ghép output |
| Order/item | `case_id`, `order_id` | `get_order`, `get_order_items` | Trạng thái đơn, item, seller, giá và phí ship |
| Payment | `case_id`, `order_id` | `get_payments` | Capture, authorization, tổng đã thu |
| Shipment | `case_id`, `order_id` | `get_shipment` | Mốc giao và hãng vận chuyển |
| Refund | `case_id`, `order_id` | `get_refunds` | Trạng thái, số tiền và hạn hoàn |
| Policy | `case_id`, topic theo nhánh | `get_policy` | Luật refund, SLA, payment, giao trễ, ưu tiên nguồn |
| Verifier | Output nháp và refs đã nhận | Không | PASS hoặc hạ cấp `insufficient_evidence` |

## 3. Giao tiếp giữa các agent

Coordinator ghi `task_assigned` với `target` và `decision_code`, rồi gọi specialist theo thứ tự cố định. Specialist ghi `tool_result_consumed` cho từng response, sau đó `handoff` về coordinator. `case_id` đi cùng mọi MCP call và trace event. Mỗi nhánh gọi tối đa một lần cho một cặp tool/args. Không có vòng lặp agent; timeout và retry nằm trong `ResilientGateway`.

## 4. Evidence lifecycle

`EvidenceGateway` kiểm evidence envelope và hash. Workflow chỉ giữ ref do response MCP trả về trong case hiện tại. Mỗi ref dùng trong output xuất hiện trong `tool_result_consumed`. `ResilientGateway.forget_case` được CLI gọi sau mỗi case. Order `found=false` là evidence cho `insufficient_evidence`, không suy ra đơn khác. Thông tin entity chỉ lấy từ order, items, payments và shipment đã nhận. Policy cũng được trích dẫn khi áp dụng.

## 5. Failure policy

| Failure | Retry | Kết quả | Trace |
|---|---|---|---|
| Timeout, 429, 5xx | Gateway tối đa 3 lần, backoff và jitter | CLI fallback toàn case khi hết lần | `verification_completed` với `FALLBACK_TOOL_TRANSIENT` |
| Not found trong response | Không | `insufficient_evidence`, giữ ref vắng mặt | `ORDER_NOT_FOUND`, `INSUFFICIENT_EVIDENCE` |
| Response sai contract | Không | CLI fallback, không dùng response lỗi | `FALLBACK_TOOL_INVALID_RESPONSE` |
| Xung đột ngày giao order/shipment | Không | Hỏi `data_sources`; chọn shipment nếu policy xác nhận | `RESOLVE_SOURCE_CONFLICT`, `data_conflicts` |
| Kết quả không đủ mốc hoặc không nhất quán tiền | Không | `insufficient_evidence`, không đề nghị hoàn | `INSUFFICIENT_EVIDENCE` |

Không gọi LLM; khi cần đổi sang LLM phải đi qua gateway và rule fallback của repo.

## 6. Verification invariants

Trước PASS: tổng `refund_lines` bằng `recommended_refund_brl` tới 2 chữ số; `no_action` không hoàn tiền; `action_required` có action; output refs bằng refs đã nhận trong case. Schema, `case_id` và trace schema được CLI/`Contracts` kiểm. Entity IDs đến từ evidence cùng case. Confidence thuộc [0,1]: 0,88–0,98 cho kết luận có evidence; 0,2 cho thiếu evidence. Trường hợp thiếu dữ liệu hoặc bất biến sai bị hạ cấp.

## 7. Reproducibility

Python >=3.11, các dependency giới hạn phiên bản trong `pyproject.toml`. Dùng `uv sync --extra dev`, không LLM, không random seed trong luật phân loại, xử lý tuần tự 100 case. Server inject fault ngẫu nhiên; số retry giữa các lần chạy có thể khác. Chạy `day24 mock-server`, `day24 run --note ...`, `day24 validate`, `day24 simulate`, `day24 package`, `day24 verify --mssv 2A202603514`. Máy CPU là đủ; server local và lời khiếu nại theo mẫu hạn chế khả năng suy rộng.
