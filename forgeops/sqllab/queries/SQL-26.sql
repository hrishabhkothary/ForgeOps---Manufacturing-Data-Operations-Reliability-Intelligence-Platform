-- SQL-26  Index usage statistics (which indexes are used, which only cost writes)
-- Concepts: PostgreSQL statistics views (pg_stat_user_indexes), catalog functions, sizes
SELECT s.relname                                         AS table_name,
       s.indexrelname                                    AS index_name,
       s.idx_scan                                        AS index_scans,
       s.idx_tup_read                                    AS tuples_read,
       s.idx_tup_fetch                                   AS tuples_fetched,
       pg_size_pretty(pg_relation_size(s.indexrelid))    AS index_size,
       pg_get_indexdef(s.indexrelid)                     AS definition
  FROM pg_stat_user_indexes s
 WHERE s.schemaname = 'public'
   AND (:table_name = 'ALL' OR s.relname = :table_name)
 ORDER BY s.idx_scan ASC, pg_relation_size(s.indexrelid) DESC
