"""Windows: an expired copy of an intermediate certificate in the store must not break a good server.
Puts test certificates into the machine's stores, so it only runs on the throwaway Windows test machine (needs admin)."""
import datetime as dt, http.server, os, ssl, subprocess, sys, tempfile, threading, urllib.request
if os.name != "nt" or not os.environ.get("CI"):
    print("skipped: Windows CI only"); sys.exit(0)
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.dont_write_bytecode = True

now, day = dt.datetime.now(dt.timezone.utc), dt.timedelta(days=1)
name = lambda cn: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
def cert(cn, key, issuer, issuer_key, start, end, ca):
    b = (x509.CertificateBuilder().subject_name(name(cn)).issuer_name(name(issuer)).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(end)
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), False)
         .add_extension(x509.KeyUsage(True, False, False, False, False, ca, ca, False, False), True))
    if not ca:
        b = (b.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
             .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False))
    return b.sign(issuer_key, hashes.SHA256())

root_key, mid_key, leaf_key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
root = cert("AC Test Root", root_key, "AC Test Root", root_key, now - 900 * day, now + 900 * day, True)
good = cert("AC Test Middle", mid_key, "AC Test Root", root_key, now - 30 * day, now + 300 * day, True)
old = cert("AC Test Middle", mid_key, "AC Test Root", root_key, now - 800 * day, now - 100 * day, True)
leaf = cert("localhost", leaf_key, "AC Test Middle", mid_key, now - day, now + 30 * day, False)

tmp = tempfile.mkdtemp(prefix="acwin-")
pem = lambda c: c.public_bytes(serialization.Encoding.PEM)
def write(file, data):
    path = os.path.join(tmp, file); open(path, "wb").write(data); return path
chain = write("chain.pem", pem(leaf) + pem(good))
key = write("key.pem", leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
for store, file, c in (("Root", "root.cer", root), ("CA", "old.cer", old)):
    subprocess.run(["certutil", "-f", "-addstore", store, write(file, pem(c))], check=True, capture_output=True)

class Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); server_ctx.load_cert_chain(chain, key)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 8877), Ok)
srv.socket = server_ctx.wrap_socket(srv.socket, server_side=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()

try:
    try:
        urllib.request.urlopen("https://localhost:8877/", timeout=10)
        before = "connected"
    except OSError as e:
        before = str(e)
    assert "certificate has expired" in before, f"could not reproduce the problem: {before}"
    print("PASS plain Python fails with 'certificate has expired'")
    import connect
    assert connect.urlopen("https://localhost:8877/", 10).read() == b"ok"
    print("PASS the connector gets through")
    try:
        connect.urlopen("https://127.0.0.1:8877/", 10)
        sys.exit("FAIL a certificate for another host name was accepted")
    except OSError:
        print("PASS certificates are still checked")
    print("\n3 passed, 0 failed")
finally:
    for store, c in (("Root", root), ("CA", old)):
        subprocess.run(["certutil", "-delstore", store, format(c.serial_number, "x")], capture_output=True)
