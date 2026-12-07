select count(*) from pgbench_tellers t left join pgbench_branches b using(bid) where b.bid is null;
