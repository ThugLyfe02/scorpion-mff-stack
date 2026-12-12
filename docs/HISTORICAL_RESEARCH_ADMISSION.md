# Private historical research admission

Use the existing offline CLI, never the execution worker or a public repository.
Do not commit licensed market data, Discord text, archive pins or private reports.
Pin the original archive bytes outside the research process.

```sh
python -m scorpion aegis-archive-audit --archive /private/research.zip \
  --archive-sha256 ARCHIVE_PIN --out /private/archive-audit.json
python -m scorpion aegis-historical-screen --archive /private/stock-csv.zip \
  --archive-sha256 ARCHIVE_PIN --symbol SYMBOL --start YYYY-MM-DD --end YYYY-MM-DD \
  --assumed-spread-bps 5 --candidates 10000 --out /private/historical-screen.json
```

The stock CSV adapter accepts only the explicit monthly stock-bar schema and
one symbol. It uses the exchange calendar, requires all regular-session minutes,
refuses duplicate selected minutes, uses prior complete-session returns only,
and retains missing days. The first session is warmup. Spread is an operator
assumption and the existing screening engine adds its one-basis-point modeled
fee and triple-cost stress. No fill or option return is inferred from stock OHLCV.
The five-regime gate intentionally abstains because trade bars alone cannot
establish a quote-based liquidity-stress regime. This is a historical diagnostic,
not a paper order recommendation. All archive data is development-only.
Audit counts exact CSV records, not independent Discord messages or actual
receipt times. ZIP members are read as data, never extracted or executed.

Future ingestion: independently verify CSV/Parquet equivalence and instrument
definitions, add original event/receipt clocks and quote costs, deduplicate
cross-archive observations, reconstruct callout revisions, and independently
reserve fresh prospective evidence. Do not reset the historical-use boundary.
