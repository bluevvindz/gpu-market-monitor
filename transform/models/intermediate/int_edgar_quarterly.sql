-- Quarterly values for duration metrics (revenue, capex, ...). See macro quarterize.
{{ quarterize(ref('int_edgar_facts_latest'), ['ticker', 'metric']) }}
