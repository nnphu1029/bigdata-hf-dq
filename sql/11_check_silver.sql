SELECT 'person' t, count(*) FROM silver.person UNION ALL
SELECT 'visit_occurrence', count(*) FROM silver.visit_occurrence UNION ALL
SELECT 'condition_occurrence', count(*) FROM silver.condition_occurrence UNION ALL
SELECT 'measurement', count(*) FROM silver.measurement UNION ALL
SELECT 'observation', count(*) FROM silver.observation UNION ALL
SELECT 'death', count(*) FROM silver.death;

-- Creatinine (mg/dL) theo bệnh viện: các giá trị > 20 hoặc < 0.1 chính là lỗi đơn vị
SELECT c.care_site_name,
       count(*) AS n,
       round(avg(m.value_as_number),2) AS avg_mgdl,
       count(*) FILTER (WHERE m.value_as_number > 20)  AS nghi_sai_don_vi_cao,
       count(*) FILTER (WHERE m.value_as_number < 0.1) AS nghi_sai_don_vi_thap
FROM silver.measurement m
JOIN silver.visit_occurrence v USING (visit_occurrence_id)
JOIN silver.care_site c ON c.care_site_id = v.care_site_id
WHERE m.measurement_key = 'creatinine'
GROUP BY 1 ORDER BY 1;
