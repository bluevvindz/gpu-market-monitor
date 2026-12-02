select
    sample_date,
    appid,
    max(game) as game,
    count(*) as samples,
    avg(cast(player_count as double precision)) as avg_players,
    max(player_count) as max_players,
    min(player_count) as min_players
from {{ ref('stg_steam_players') }}
group by sample_date, appid
