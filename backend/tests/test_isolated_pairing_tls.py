"""Strict TLS acceptance for the isolated pairing certificate, without trust bypass."""
import importlib.util
import socket
import ssl
import threading
from pathlib import Path

def test_pairing_certificate_accepts_strict_loopback_tls(tmp_path):
    file=Path(__file__).resolve().parents[2]/"tools"/"isolated_local_pairing.py"
    spec=importlib.util.spec_from_file_location("isolated_pairing_tls",file)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stage=tmp_path/"stand"
    module.prepare(stage,28443)
    server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(stage/"tls-cert.pem",stage/"tls-key.pem")
    client=ssl.create_default_context(cafile=str(stage/"core-ca.pem"))
    client.verify_flags |= ssl.VERIFY_X509_STRICT
    assert client.check_hostname and client.verify_mode==ssl.CERT_REQUIRED
    with socket.socket() as listener:
        listener.bind(("127.0.0.1",0))
        listener.listen(1)
        listener.settimeout(5)
        errors=[]
        def serve():
            try:
                raw,_=listener.accept()
                with raw:
                    raw.settimeout(5)
                    with server.wrap_socket(raw,server_side=True) as tls:
                        tls.sendall(b"ok")
            except Exception as exc:
                errors.append(exc)
        worker=threading.Thread(target=serve,daemon=True)
        worker.start()
        try:
            with socket.create_connection(listener.getsockname(),timeout=5) as raw:
                with client.wrap_socket(raw,server_hostname="127.0.0.1") as tls:
                    assert tls.recv(2)==b"ok"
        finally:
            worker.join(timeout=6)
        assert not worker.is_alive()
        assert not errors
