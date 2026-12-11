# Agent sửa lỗi dữ liệu (Correction Agent)

Phạm vi: **không phát hiện lỗi** (việc của 33 luật SQL + IQR/PSI/IF). Agent chỉ nhận các nhóm lỗi đã phát hiện, rồi
1. **đề xuất** thao tác sửa có cấu trúc kèm giải thích tiếng Việt, mức rủi ro và độ tin cậy;
2. **áp dụng** vào `cdm.*` sau khi người duyệt bấm *Duyệt & áp dụng*, có sổ cái trước/sau và hoàn tác;
3. gợi ý **chạy lại kiểm tra** để cập nhật số lỗi và Gold Gate.

## Luồng

```
run_demo_check -> pipeline DQ -> issue_group/issue_detail
              -> agent.correction.build_proposals -> analytics.cdm_proposal (ops_json, explanation, risk, confidence)
UI "Duyệt Data Quality": preview lỗi | preview sau sửa + giải thích -> Duyệt & áp dụng
              -> executor.apply_proposal (1 giao dịch) -> cdm.* + analytics.cdm_correction (sổ cái)
              -> Chạy lại kiểm tra   |   Hoàn tác -> rollback_proposal (đọc sổ cái)
```

## Mã nguồn (`src/agent/correction/`)

| File | Vai trò |
|---|---|
| `models.py` | `FixOp` (một thay đổi trên một dòng, kiểm tra whitelist bảng/cột theo `schema_spec`), `Proposal` |
| `fixers.py` | 19 bộ sửa tất định theo luật + `MANUAL_REASONS` cho các luật cố ý để người quyết định |
| `llm.py` | LLM tùy chọn: viết lại giải thích; với luật không có fixer, đề xuất `ops` JSON (được kiểm tra lại, không bao giờ là SQL) |
| `engine.py` | `build_proposals(conn, run_id)` |
| `preview.py` | SQL tương đương (chỉ để xem) và bảng trước/sau |
| `executor.py` | `apply_proposal`, `rollback_proposal`, DDL sổ cái `analytics.cdm_correction` |

## Luật nào tự sửa, luật nào để người quyết định

Tự sửa (đều cần người duyệt): `CONCEPT_ID_NEGATIVE`, `DRUG_NEGATIVE_REFILLS`, `DRUG_NEGATIVE_DAYS_SUPPLY`,
`DRUG_NONFINITE_QUANTITY`, `MEASUREMENT_NONFINITE_VALUE`, `MEASUREMENT_RANGE_ORDER`, `MEASUREMENT_RESULT_CONFLICT`,
`MEASUREMENT_RESULT_MISSING` (chỉ dòng còn `value_source_value`), `*_DATETIME_MISMATCH`, `CONDITION_DATE_ORDER`,
`DRUG_DATE_ORDER`, `DRUG_DURATION_MISMATCH`, `PERSON_BIRTH_COMPONENTS_INVALID`, `PERSON_BIRTH_DATETIME_MISMATCH`,
`*_DUPLICATE_CANDIDATE` (giữ ID nhỏ nhất, dòng bị xóa lưu nguyên vẹn trong sổ cái).

Chỉ người quyết định (agent nêu lý do): `*_BEFORE_BIRTH`, `*_FUTURE_DATE`, `*_PERSON_REFERENCE`, `DRUG_NEGATIVE_QUANTITY`,
`PERSON_BIRTH_YEAR_RANGE`, `MEASUREMENT_UNIT_UNMAPPED`, `MEASUREMENT_DEFINITION_UNMAPPED`,
`MEASUREMENT_OUTSIDE_RECORDED_RANGE`, IQR/PSI/IF. Nếu có API key LLM, agent có thể đề xuất `ops` cho các nhóm này
(mức rủi ro luôn là *cao*, độ tin cậy tối đa 0.6).

## An toàn

- Không thực thi SQL từ người dùng/LLM: chỉ `FixOp` đã kiểm tra whitelist, tham số hóa.
- Mỗi UPDATE có **guard giá trị cũ**: nếu dòng đã đổi từ lúc đề xuất (hoặc nhóm khác đã sửa) thì từ chối cả đề xuất, không sửa nửa chừng.
- Một đề xuất = một giao dịch; khóa advisory chung với lần chạy DQ (`REVIEW_LOCK`).
- `analytics.cdm_correction`: chỉ-thêm (trigger chặn DELETE và sửa các cột khác ngoài `rolled_back_*`), lưu giá trị cũ/mới, người duyệt, lý do, thời điểm.
- Hoàn tác chỉ chạy khi các ô vẫn đang giữ giá trị đã sửa.
- Prompt LLM chỉ chứa bằng chứng tối thiểu (ID nội bộ, ngày, số), tối đa 5 mẫu/nhóm.

## Cấu hình LLM (tùy chọn)

Dùng chung biến môi trường với harmonizer: `LLM_BACKEND` (`google_ai_studio` | `openai_compatible` | `none`), `LLM_MODEL`,
`GOOGLE_AI_STUDIO_API_KEY` hoặc `LLM_API_URL` + `LLM_API_KEY`. Không có key thì agent chạy hoàn toàn offline.

## Lưu ý

- Các đề xuất trong cùng một lần chạy có thể chồng chéo (ví dụ `DRUG_DATE_ORDER` đổi ngày làm `DRUG_DURATION_MISMATCH` lệch). Guard sẽ chặn nếu chồng trực tiếp lên cùng ô; với phụ thuộc gián tiếp, chạy lại kiểm tra sau khi áp dụng để agent đề xuất lại.
- Ràng buộc "không sửa trực tiếp `cdm.*`" trong sơ đồ triển khai cần đổi thành: *chỉ Correction Executor được ghi, sau khi người duyệt, có sổ cái và hoàn tác* (đúng yêu cầu mục E của `PRODUCTION_READINESS.md`).
