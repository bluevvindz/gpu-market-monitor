select
    sampled_at,
    cast(sampled_at as date) as sample_date,
    appid,
    game,
    player_count
from {{ source('raw', 'steam_players') }}
where player_count is not null
