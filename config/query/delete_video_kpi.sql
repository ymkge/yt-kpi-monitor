DELETE FROM
    `{{project_id}}.{{dataset_id}}.video_kpis`
WHERE
    video_id IN UNNEST(@video_ids)
    AND dt = @today;
