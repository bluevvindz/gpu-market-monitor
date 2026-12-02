{# Fails when the newest value of a date column is older than max_days.
   Used at warn severity: stale data should alert, not block publishing. #}
{% test recency_days(model, column_name, max_days) %}
select max_value
from (select max(cast({{ column_name }} as date)) as max_value from {{ model }}) m
where max_value is null or max_value < {{ add_days('current_date', -max_days) }}
{% endtest %}
