-- Least-privilege account for the read-only container. Tables are in database `moodle`.
-- Replace <<APP HOST>> with the address the container connects from, and set the password from a secret
-- at run time, never in this file.

-- 1. User, from the application host only, with a connection cap.
CREATE USER 'pysource_ro'@'<<APP HOST>>' IDENTIFIED BY '<<PASSWORD FROM SECRET>>';

-- 2. Tree: all columns of mdl_sources are needed.
GRANT SELECT ON moodle.mdl_sources TO 'pysource_ro'@'<<APP HOST>>';

-- 3. Problems: only the columns the dir page renders (no review/analysis, no ejudge fields).
GRANT SELECT (id, name, content, description, sample_tests_html, timelimit, memorylimit, show_limits)
  ON moodle.mdl_problems TO 'pysource_ro'@'<<APP HOST>>';

-- Not granted on purpose: mdl_user (only the legacy to_verify endpoints use it),
-- mdl_statements_problems_correlation, mdl_course*, mdl_role*, mdl_context.

-- 4. Limits.
ALTER USER 'pysource_ro'@'<<APP HOST>>' WITH MAX_USER_CONNECTIONS 8;

-- Check:
-- SHOW GRANTS FOR 'pysource_ro'@'<<APP HOST>>';
-- Then from the application host: SELECT COUNT(*) FROM moodle.mdl_sources;   (must work)
--                       SELECT password FROM moodle.mdl_user LIMIT 1; (must fail)
-- Check write access with SHOW GRANTS only; do not test with a real DELETE/UPDATE.

-- Rollback:
-- DROP USER 'pysource_ro'@'<<APP HOST>>';
