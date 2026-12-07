select count(*) from pg_constraint where conrelid='pgbench_branches'::regclass and contype='p';
