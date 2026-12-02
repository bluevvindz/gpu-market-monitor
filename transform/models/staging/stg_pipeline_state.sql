select * from {{ source('raw', 'pipeline_state') }}
