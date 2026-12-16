"""Internet requests that work on more Windows PCs.

Python can't always check a website's certificate on Windows ("certificate
verify failed: unable to get issuer certificate"). Windows itself can, so we
ask Windows first (truststore), then fall back to the certificate list that
comes with pip (certifi). Certificate checking is never switched off.
"""
import ssl
import urllib.request

from . import VERSION

_ctx = None


def _contexts():
    try:
        import truststore
        yield truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        pass
    try:
        from pip._vendor import truststore as pts
        yield pts.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        pass
    for mod in ("certifi", "pip._vendor.certifi"):
        try:
            import importlib
            yield ssl.create_default_context(cafile=importlib.import_module(mod).where())
        except Exception:
            pass
    yield ssl.create_default_context()


def open_url(req, timeout=15):
    """urllib.request.urlopen, trying each way of checking certificates until one works."""
    global _ctx
    if isinstance(req, str):
        req = urllib.request.Request(req, headers={"User-Agent": "BeeLine/%s" % VERSION})
    if _ctx is not None:
        return urllib.request.urlopen(req, timeout=timeout, context=_ctx)
    last = None
    for ctx in _contexts():
        try:
            r = urllib.request.urlopen(req, timeout=timeout, context=ctx)
            _ctx = ctx
            return r
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), ssl.SSLError) or "CERTIFICATE" in str(e):
                last = e
                continue
            raise
    raise last
