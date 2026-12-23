# APEX Databento metadata bridge

This connects the offline Wave V acquisition planner to the official historical
SDK. It is metadata-only, and does not alter the paper session, trading policy,
broker adapter, or NO_TRADE state. The repo already contains a live adapter and
a guarded historical downloader in src/scorpion/databento_feed.py.

## Activate on an authorized operator machine

The repository is public. Never place API keys, licensed tape, private
callouts, or account-specific access reports in Git, CI logs or public artifacts.
Rotate any key shared in a chat and inject the replacement through an approved
secret store as DATABENTO_API_KEY. The SDK reads that environment variable.
From the branch checkout using Python 3.13:

    python -m pip install -e '.[databento,paper-evidence]'
    umask 077
    mkdir -p "$HOME/scorpion-private"
    python -m scorpion.apex_databento probe \
      --out "$HOME/scorpion-private/databento-probe.json"

Run inside the vendor-permitted network, with a bounded process deadline
configured by the operator (for example timeout 120s on Linux).
The probe queries list_datasets, list_schemas and get_dataset_range for
GLBX.MDP3 (CME), OPRA.PILLAR (options), XNAS.ITCH and DBEQ.BASIC (equities).
Catalog visibility is not proof of live rights, one particular symbol's
availability, or a guarantee that a download will succeed. Check the vendor
account's exchange agreements, historical and live subscriptions, display/
non-display usage, and distribution rights separately.

## Estimate a frozen acquisition

Run Wave V's acquisition mode and keep its output off Git. Make a JSON object
with exactly these top-level keys:
- authority: METADATA_ESTIMATION_ONLY
- acquisition: the full Wave V acquisition output object
- policy: the exact AcquisitionPolicy used by Wave V

Then pin the manifest's exact bytes:

    INPUT="$HOME/scorpion-private/metadata-input.json"
    HASH=$(python -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$INPUT")
    python -m scorpion.apex_databento estimate --input "$INPUT" \
      --input-sha256 "$HASH" --out "$HOME/scorpion-private/estimates.json"

The command recomputes acquisition and policy hashes and request identity,
requires a complete resolved roster, and limits each invocation to at most
500 planned requests. It translates millisecond boundaries to exact integer
nanoseconds and uses the explicitly bound instrument IDs. For each request it
queries get_cost, get_billable_size and get_record_count; conservatively rounds
the estimate upward to integer microdollars; and hashes the normalized response
with its request and observation time. This hash is local evidence, not a
provider signature. Quotes retain the earliest observation time. Failed
requests stop the batch and leave explicit missing estimates; stale estimates,
over-budget totals, missing requests or unresolved windows block review.

The result includes estimates compatible with the existing Wave V budget mode,
a budget review, failure records, and a deterministic report hash. Outputs
are exclusive-create, mode 0600, and require operator-controlled private
storage. Nonzero exit means blocked or failed; no time-series endpoint is
called by this command. Estimate accuracy and SDK authentication must be
verified with the real account before qualification.

## Next separately controlled stage

1. Review actual account rights and returned coverage, price, bytes and count.
2. Approve narrow historical capture using the existing guarded downloader,
   with a separate cumulative spending control and a private raw DBN store.
3. Bind raw bytes, dated definitions, publisher and instrument identity to the
   Wave VI normalized admission workflow. Preserve event/receive timestamps,
   raw flags, venue sequence and local export ordinals independently.
4. Do not call vendor receive timestamps local receipt timestamps. No raw
   DBN decoder or vendor completeness proof is delivered by this module.
5. Run historical replay and prospective, supervised paper qualification.

No vendor access was exercised in development. Synthetic stub tests do not
indicate real entitlements, data quality, profitability, or fills.

Vendor documentation:
- https://databento.com/docs/api-historical/metadata?lang=python
- https://databento.com/docs/api-historical/timeseries/timeseries-get-range?lang=python
