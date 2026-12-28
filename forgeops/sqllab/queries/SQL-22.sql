-- SQL-22  Recurring incidents and the time between recurrences
-- Concepts: COUNT() OVER (PARTITION BY), ROW_NUMBER, LAG on timestamps, DENSE_RANK of groups
WITH keyed AS (
    SELECT t.recurrence_key,
           t.category,
           t.ticket_number,
           t.created_at,
           t.status,
           count(*)     OVER (PARTITION BY t.recurrence_key)                         AS occurrences,
           row_number() OVER (PARTITION BY t.recurrence_key ORDER BY t.created_at)   AS occurrence_number,
           t.created_at - lag(t.created_at) OVER (PARTITION BY t.recurrence_key ORDER BY t.created_at)
                                                                                     AS time_since_previous
      FROM support_tickets t
     WHERE t.recurrence_key IS NOT NULL
       AND t.created_at >= :start_date
)
SELECT dense_rank() OVER (ORDER BY occurrences DESC, recurrence_key) AS recurrence_rank,
       recurrence_key,
       category,
       occurrences,
       occurrence_number,
       ticket_number,
       created_at,
       status,
       time_since_previous
  FROM keyed
 WHERE occurrences > 1
 ORDER BY recurrence_rank, occurrence_number
