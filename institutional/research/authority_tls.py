"""Private mutual-TLS transport for independently signed research enrollment."""
from __future__ import annotations
import ssl
import stat
from .contracts import exact_keys


def context_from_config(root, config, *, server):
    from .campaign import scope_file
    exact_keys(config, {"ca", "certificate", "private_key"})
    paths = {k: scope_file(root, v) for k, v in config.items()}
    if any(not p.is_file() or p.is_symlink() for p in paths.values()):
        raise PermissionError("TLS material must be regular scoped files")
    key = paths["private_key"]
    if stat.S_IMODE(key.stat().st_mode) & 0o077:
        raise PermissionError("TLS private key permissions")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    if not server:
        ctx.check_hostname = True
    ctx.load_verify_locations(cafile=str(paths["ca"]))
    ctx.load_cert_chain(str(paths["certificate"]), str(key))
    ctx.options |= ssl.OP_NO_COMPRESSION
    return ctx
