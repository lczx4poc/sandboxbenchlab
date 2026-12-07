select count(*) from pgbench_accounts a left join pgbench_branches b using(bid) where b.bid is null;
