# Private paper host: non-authorizing deployment readiness

Use the existing dedicated paper-only worker and a reviewed deployment revision.
Do not install this on the real-money host. The read-only service invokes
opening account preflight and the **actual private Databento stdio MCP child**.
It has no strategy loop, signing key, execution ledger, order endpoint or
automatic rearm. Its evidence never authorizes a trade, downloads, or
establishes live data licensing or independent account identity.

## Install (existing Linux host, root operator)

1. Install the reviewed package into the root-managed /opt/scorpion/venv
   using the patched Python/SQLite runtime and the `private-mcp,paper-evidence`
   extras. Verify the checked-out revision independently. Make the package
   and venv read-only to the service identity.
2. Create a dedicated non-login system user and group named
   `scorpion-readiness`. Do not reuse the execution worker identity.
3. Provision four files via the private secret manager under
   /etc/scorpion/readiness (directory root-owned 0700, file modes 0400).
   Names: alpaca-key, alpaca-secret, alpaca-account-pin, databento-key.
   Use rotated credentials, a separately confirmed account ID, and never
   put the content into shell arguments, commits, CI, or a shared chat.
   systemd LoadCredential gives the scoped service access without an
   EnvironmentFile. The Alpaca capability is not provider-enforced read-only;
   this service's code uses reads only. Restrict access to the worker.
4. Verify and copy the two readiness unit files (not the paper execution
   service or timer), then daemon-reload.

       systemd-analyze verify deploy/systemd/scorpion-private-paper-readiness.*
       install -m 0644 deploy/systemd/scorpion-private-paper-readiness.{service,timer} /etc/systemd/system/
       systemctl daemon-reload
       systemctl start scorpion-private-paper-readiness.service
       journalctl -u scorpion-private-paper-readiness.service -n 20 --no-pager

5. After reviewing the first report, enable only the readiness timer if desired.

       systemctl enable --now scorpion-private-paper-readiness.timer

Reports are private immutable-at-publication JSON files in
/var/lib/scorpion-private-paper-readiness. Journal output contains only
the report SHA256, generic blocker names and non-authorization. A failed
check exits nonzero *after* recording evidence. Missing credential files
can prevent systemd from starting the service at all. No retry storm:
one attempt daily, no restart, 90-second process timeout. The report
directory stops admitting new reports at 180 entries; export and verify
historical evidence separately before operator-managed archival. No automatic
deletion. The timer is an opening readiness check, not post-dispatch
monitoring: once the campaign starts, orders/positions may legitimately exist
and this opening-only service should be disabled or treated as blocked.

Required dataset catalog entries are OPRA.PILLAR and GLBX.MDP3; they are not
proof of entitlement. A historical zero-fill candidate is also not authority
to admit that history. Follow the separate signed opening history workflow
in OPTIONS_PAPER_OPERATOR_PILOT.md. No supervised mutation is permitted until
the independent operator completes identity, account exclusivity, provenance,
risk, host and per-order approval checks there.

To stop: disable --now the readiness timer and stop its service. This does
not affect the execution worker or its latch. This procedure does not
deploy the MCP as a public endpoint.
