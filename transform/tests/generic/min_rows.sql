{% test min_rows(model, min_count) %}
select n from (select count(*) as n from {{ model }}) c where n < {{ min_count }}
{% endtest %}
