#!/usr/bin/env python3
"""Fresh local-only Core pairing stand for explicitly authorized device acceptance.

No working database, system trust, firewall, service or device is changed.
Prepare creates a new private directory; serve binds ONLY 127.0.0.1.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from galaxy_backend.config import Settings
from galaxy_backend.lila_core.sqlite_store import _check_private_directory
from galaxy_backend.local_auth import LocalTokenStore
from galaxy_backend.main import create_app
import uvicorn

OWNER = "local-owner"
MARKER = "pairing-stand.json"


def write_new(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(data)
    _check_private_directory(path)


def prepare(stage: Path, port: int) -> None:
    if not stage.is_absolute() or os.path.lexists(stage) or not stage.parent.is_dir():
        raise ValueError("Use a new absolute staging directory in an existing private parent.")
    if not 1024 <= port <= 65535:
        raise ValueError("Use an explicit unprivileged loopback port.")
    stage.mkdir(mode=0o700)
    _check_private_directory(stage)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Galaxy isolated pairing CA")])
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    def base(subject, issuer, public):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                .public_key(public).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(minutes=2)).not_valid_after(now+timedelta(days=7)))
    # Strict X.509 validation (including modern Python/OpenSSL) requires
    # issuer linkage and CA signing usage; never relax client verification.
    issuer_key_id=x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key())
    ca = (base(ca_name, ca_name, ca_key.public_key())
          .add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),critical=False)
          .add_extension(issuer_key_id,critical=False)
          .add_extension(x509.KeyUsage(digital_signature=False,content_commitment=False,
                                       key_encipherment=False,data_encipherment=False,key_agreement=False,
                                       key_cert_sign=True,crl_sign=True,encipher_only=False,decipher_only=False),critical=True)
          .sign(ca_key,hashes.SHA256()))
    leaf = (base(leaf_name,ca_name,leaf_key.public_key())
            .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()),critical=False)
            .add_extension(issuer_key_id,critical=False)
            .add_extension(x509.KeyUsage(digital_signature=True,content_commitment=False,
                                         key_encipherment=False,data_encipherment=False,key_agreement=False,
                                         key_cert_sign=False,crl_sign=False,encipher_only=False,decipher_only=False),critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
            .sign(ca_key,hashes.SHA256()))
    write_new(stage/"core-ca.pem",ca.public_bytes(serialization.Encoding.PEM))
    write_new(stage/"tls-cert.pem",leaf.public_bytes(serialization.Encoding.PEM))
    write_new(stage/"tls-key.pem",leaf_key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    del ca_key,leaf_key
    write_new(stage/"storage-key.hex",secrets.token_hex(32).encode("ascii"))
    _, token=LocalTokenStore(stage/"auth.sqlite3").issue(OWNER,ttl_seconds=86400,new_database=True)
    write_new(stage/"local-owner.token",token.encode("ascii")+b"\n")
    del token
    write_new(stage/MARKER,json.dumps({"schema":1,"id":str(uuid.uuid4()),"owner":OWNER,"port":port}).encode())
    print(f"Prepared isolated Core: https://127.0.0.1:{port}")
    print(f"Public CA: {stage/'core-ca.pem'}")
    print(f"Private local token file: {stage/'local-owner.token'} (not printed)")


def validated_stand(stage: Path) -> dict:
    if not stage.is_absolute() or not stage.is_dir() or stage.is_symlink():
        raise ValueError("Use a directory created by this tool.")
    _check_private_directory(stage)
    for name in (MARKER,"core-ca.pem","tls-cert.pem","tls-key.pem","storage-key.hex","auth.sqlite3","local-owner.token"):
        path=stage/name
        if not path.is_file() or path.is_symlink():
            raise ValueError("Stand file missing or unsafe.")
        _check_private_directory(path)
    marker=stage/MARKER
    if marker.stat().st_size>1024: raise ValueError("Invalid pairing stand marker.")
    value=json.loads(marker.read_text())
    if (value.get("schema")!=1 or value.get("owner")!=OWNER or type(value.get("port")) is not int
            or not 1024<=value["port"]<=65535): raise ValueError("Invalid pairing stand marker.")
    uuid.UUID(value["id"])
    return value


def serve(stage: Path, images: bool) -> None:
    value=validated_stand(stage)
    storage_key=bytes.fromhex((stage/"storage-key.hex").read_text().strip())
    if len(storage_key)!=32: raise ValueError("Invalid stand storage key.")
    LocalTokenStore(stage/"auth.sqlite3").verify_ready()
    settings=Settings(
        environment="development",openai_api_key=None,auth_jwks_url="",auth_issuer="",
        auth_audience="",safety_identifier_hmac_key=None,allowed_voices=frozenset({"alloy"}),
        allowed_character_ids=frozenset({"galaxy.default"}),
        lila_local_auth_database_path=str(stage/"auth.sqlite3"),lila_database_path=str(stage/"core.sqlite3"),
        lila_storage_encryption_key=storage_key,lila_image_generation_enabled=images,
        lila_memory_maintenance_interval_seconds=0,
    )
    uvicorn.run(create_app(settings=settings),host="127.0.0.1",port=value["port"],
                ssl_keyfile=str(stage/"tls-key.pem"),ssl_certfile=str(stage/"tls-cert.pem"),
                access_log=False)


def desktop(stage: Path, check_only: bool) -> None:
    """Open Desktop against this stand only, without installed profile or shortcut."""
    from desktop.lila_windows.client import ConnectionSettings,LilaClient,stable_conversation_id
    value=validated_stand(stage)
    token_file=stage/"local-owner.token"
    if token_file.stat().st_size>100:
        raise ValueError("Invalid stand token file.")
    token=token_file.read_text().strip()
    url=f"https://127.0.0.1:{value['port']}"
    settings=ConnectionSettings(url,local_ca_file=str(stage/"core-ca.pem"))
    client=LilaClient(settings)
    client.connect_local(token)
    if client.session is None or client.session.user_id!=OWNER:
        raise ValueError("Core did not prove the isolated owner.")
    conversation=stable_conversation_id(OWNER)
    # This is intentionally a read-only preflight, not a model generation.
    client.get_history(conversation)
    if check_only:
        print("Desktop preflight passed: isolated HTTPS, owner and main chat confirmed; no profile created.")
        return
    # Fresh process-local profile: no installed Desktop token, user settings or
    # working backup root imports. The new directory is never used by the normal app.
    profile=Path(tempfile.mkdtemp(prefix="desktop-profile-",dir=stage))
    _check_private_directory(profile)
    for name in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","TEMP","TMP"):
        os.environ[name]=str(profile)
    os.environ.pop("LILA_M01_TRUSTED_ROOT",None)
    import tkinter as tk
    from desktop.lila_windows.app import LilaDesktopApp
    root=tk.Tk()
    app=LilaDesktopApp(root,m01_trusted_root=None)
    root.title("Lila — Galaxy · тестовый стенд")
    app.core_url.set(url)
    app.core_ca.set(str(stage/"core-ca.pem"))
    app.local_token.set(token)
    del token
    root.after(5,app._connect)
    root.mainloop()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=["prepare","serve","desktop"])
    parser.add_argument("--stage",required=True,type=Path)
    parser.add_argument("--port",type=int,default=28443)
    parser.add_argument("--images",action="store_true")
    parser.add_argument("--check-only",action="store_true")
    args=parser.parse_args()
    if args.check_only and args.command!="desktop":parser.error("--check-only requires desktop")
    if args.command=="prepare":prepare(args.stage,args.port)
    elif args.command=="serve":serve(args.stage,args.images)
    else:desktop(args.stage,args.check_only)


if __name__=="__main__":
    main()
