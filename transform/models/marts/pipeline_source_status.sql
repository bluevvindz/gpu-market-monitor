-- Sources switched off in config/sources.yml drop out of the site's data-health table: a
-- frozen "last success" for a source nobody reads would look like a stale feed.
select * from {{ ref('stg_pipeline_state') }}
where enabled = 'true'
