# pg-query-optimizer

Automatic SQL query optimizer for PostgreSQL, driven by execution plans.

It runs `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` on a query, walks the plan tree to detect known performance problems, proposes fixes (indexes, extended statistics, query rewrites), then **applies and measures every fix inside a rolled-back transaction** so only the ones that actually make the query faster are kept. Nothing is ever committed to the database.

![Streamlit](https://img.shields.io/badge/interface-Streamlit-ff4b4b) ![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-336791) ![Python 3](https://img.shields.io/badge/python-3-3776ab)

## How it works

1. **Analyse**: get the real execution plan and the catalogue (existing indexes, nullable columns) of every table it touches.
2. **Detect**: apply 8 rules to the plan nodes, each producing a finding, a severity (based on the node's share of total time) and a concrete fix.
3. **Measure**: for each fix, run the query again with the fix applied in a transaction that is rolled back, and compare timings (median of 3 runs). A fix is validated when it gives at least a ×1.2 speed-up, or when it halves the cardinality estimation error.
4. **Combine**: greedily stack the validated fixes, best first, keeping each one only if it still helps on top of the others.
5. **Repeat**: re-analyse the optimised query (up to 3 passes), since fixing one bottleneck often reveals the next.

The interface can also check that a rewritten query returns exactly the same rows as the original.

## Detection rules

| Rule | Plan symptom | Fix |
|---|---|---|
| Missing index on a filter | Seq Scan discarding most rows | B-tree index, equality columns first, range column last |
| Unindexed join key | Join on a foreign key with no index on it | Index on the join column |
| Function applied to a column | `lower(col) = …`, `date_trunc`, `EXTRACT(YEAR …)`, casts | Expression index, or rewrite into a sargable range |
| `LIKE` pattern search | Prefix or substring `LIKE` doing a Seq Scan | `text_pattern_ops` index (prefix) or `pg_trgm` GIN index (substring) |
| Avoidable / on-disk sort | Sort node, or sort spilling to disk | Index matching the `ORDER BY`, or more `work_mem` |
| Wrong cardinality estimate | Estimated vs. actual rows off by ×10 or more | `CREATE STATISTICS` on correlated columns, or `ANALYZE` |
| `NOT IN` subquery | Hashed / looped SubPlan | Rewrite into `NOT EXISTS` (anti-join), with a warning when the column is nullable |
| `SELECT *` | Every column fetched | Advice: list only needed columns (enables Index Only Scan) |

## Results

On the bundled test database (100k customers, 10k products, 1M orders, 3M order lines, about 4.1M rows), over 14 example queries:

| Query | Before | After | Speed-up |
|---|---:|---:|---:|
| `NOT IN` subquery | 26.5 s | 21 ms | ×1 256 |
| Sort with `LIMIT` | 197 ms | 0.05 ms | ×3 793 |
| Order details (join) | 122 ms | 0.05 ms | ×2 703 |
| Join on a foreign key | 99 ms | 0.07 ms | ×1 474 |
| `lower(email) = …` | 26 ms | 0.04 ms | ×739 |
| `date_trunc('day', …) = …` | 104 ms | 0.5 ms | ×195 |
| Substring `LIKE '%…%'` | 10 ms | 0.1 ms | ×93 |
| Correlated columns | 6.8 ms | 0.2 ms | ×38 |
| Selective two-column filter | 44 ms | 2.8 ms | ×16 |

Queries that were already optimal, or where no fix helped (large full sort, aggregate over most of a table), are left unchanged: the rejected recommendations are reported with their measured effect. Full data in [`resultats/`](resultats/) (CSV + one Markdown optimisation report per query).

## Getting started

Requires Docker and Python 3.

```bash
docker compose up -d                 # PostgreSQL 16 on port 5433, test data generated on first start (~1 min)
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/streamlit run app.py        # web interface
```

The interface lets you pick an example or type any query, then shows the plan as a graph with the problem nodes highlighted, each recommendation with its SQL and measured gain, the final optimised query, and a downloadable Markdown report.

```bash
venv/bin/pytest -q                   # 26 tests (unit + against the database)
venv/bin/python experiences.py       # rerun the benchmarks into resultats/
docker compose down -v               # stop and delete the database
```

To use it on another database, change `PARAMETRES` in `optimiseur.py`.

## Project layout

| File | Role |
|---|---|
| `optimiseur.py` | Plan analysis, rules, measurement, greedy selection, reports |
| `app.py` | Streamlit interface |
| `requetes.py` | The 14 example queries |
| `experiences.py` | Benchmarks (example queries + scan vs. index across table sizes) |
| `test_optimiseur.py` | pytest suite |
| `boutique.sql` | Schema and data generator of the test database |
| `docker-compose.yml` | PostgreSQL 16 container |

Identifiers, messages and the interface are in French.

## Limitations

- Rules work on patterns of the plan and of the SQL text (regular expressions), not on a full SQL parser.
- Timings are measured on the live database, so gains depend on cache state and data distribution.
- Index coverage checks only compare columns, not operator classes or sort direction.
- Parallel query is disabled during measurement to keep timings comparable.
