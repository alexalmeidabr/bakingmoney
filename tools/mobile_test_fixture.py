"""Disposable localhost-only fixture for the headless viewport smoke test."""
import base64
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_mobile_access import MobileHTTPTests
from test_mobile_backend import MobileBackendTests
import web_server as web
from cryptography import x509
from cryptography.hazmat.primitives import serialization


def main():
    desktop = MobileBackendTests()
    desktop.setUp()
    MobileHTTPTests.setUpClass()
    gateway = MobileHTTPTests()
    gateway.setUp()
    try:
        gateway.server.backend_port = desktop.server.server_port
        conn = web.get_db_connection()
        with conn:
            conn.execute("UPDATE analysis_versions SET company_name='Synthetic Company',current_price=100,business_model_text='Synthetic business for viewport testing.',business_summary_text='No live financial data.',assumptions_text='Isolated test only' WHERE id=1")
        conn.close()
        cert = x509.load_pem_x509_certificate((gateway.root / 'server.pem').read_bytes())
        spki = cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        print(json.dumps({'port': gateway.server.server_port,
                          'spki': base64.b64encode(hashlib.sha256(spki).digest()).decode()}), flush=True)
        sys.stdin.read()
    finally:
        gateway.tearDown()
        gateway.doCleanups()
        MobileHTTPTests.tearDownClass()
        desktop.doCleanups()


if __name__ == '__main__':
    main()
