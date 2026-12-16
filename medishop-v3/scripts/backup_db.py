"""Encrypted, verifiable backups of the MediShop database.

  python scripts/backup_db.py                       create instance/backups/medishop_<timestamp>.db.enc (+ .sha256)
  python scripts/backup_db.py --keep 14             ...and delete all but the newest 14 backups
  python scripts/backup_db.py --verify FILE.enc     decrypt in memory and check both SHA-256 checksums
  python scripts/backup_db.py --restore FILE.enc OUT.db   decrypt to a new file (stop the app first, then copy it in place)

The passphrase comes from BACKUP_PASSPHRASE (.env or environment) - keep it somewhere OTHER than the server.

Cipher: AES-256-GCM (authenticated; any change to the file makes decryption fail) with a key derived from the
passphrase by scrypt. Note: cryptography's "Fernet" is AES-128-CBC + HMAC, so it is NOT used here.
File layout: MAGIC(6) | scrypt salt(16) | nonce(12) | ciphertext+tag.  The header is authenticated as AAD.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app, db  # noqa: E402

MAGIC = b"MSBK1\n"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1


def _passphrase():
    pw = os.environ.get("BACKUP_PASSPHRASE", "")
    if len(pw) < 12:
        sys.exit("Set BACKUP_PASSPHRASE (at least 12 characters) in .env or the environment.")
    return pw.encode()


def _key(passphrase, salt):
    return Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(passphrase)


def encrypt_bytes(data, passphrase):
    salt, nonce = os.urandom(16), os.urandom(12)
    header = MAGIC + salt + nonce
    return header + AESGCM(_key(passphrase, salt)).encrypt(nonce, data, header)


def decrypt_bytes(blob, passphrase):
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28:
        raise ValueError("Not a MediShop backup file.")
    header = blob[: len(MAGIC) + 28]
    salt, nonce = header[len(MAGIC): len(MAGIC) + 16], header[len(MAGIC) + 16:]
    try:
        return AESGCM(_key(passphrase, salt)).decrypt(nonce, blob[len(header):], header)
    except InvalidTag:
        raise ValueError("Wrong passphrase, or the backup file was modified/corrupted.") from None


def snapshot_bytes(src_path):
    """Consistent online copy of the live database (SQLite backup API)."""
    src = db.connect(src_path)
    fd, tmp = tempfile.mkstemp(suffix=".db")  # mkstemp -> mode 0600
    os.close(fd)
    try:
        dst = db.connect(tmp)  # same key as the source, so the copy is a valid database of the same kind
        with dst:
            src.backup(dst)
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        dst.close()
        with open(tmp, "rb") as fh:
            return fh.read()
    finally:
        src.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(tmp + suffix)
            except FileNotFoundError:
                pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def create_backup(src_path, out_dir, passphrase):
    os.makedirs(out_dir, exist_ok=True)
    raw = snapshot_bytes(src_path)
    blob = encrypt_bytes(raw, passphrase)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(out_dir, f"medishop_{stamp}.db.enc")
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
        fh.write(blob)
    manifest = {"file": os.path.basename(path), "created": datetime.now().isoformat(timespec="seconds"),
                "sha256_encrypted_file": sha256(blob), "sha256_database": sha256(raw), "cipher": "AES-256-GCM",
                "database_encrypted_at_rest": bool(db.encryption_key() and db.sqlcipher_available())}
    with open(path + ".sha256", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return path, manifest


def verify_backup(path, passphrase):
    with open(path, "rb") as fh:
        blob = fh.read()
    with open(path + ".sha256", encoding="utf-8") as fh:
        manifest = json.load(fh)
    if sha256(blob) != manifest["sha256_encrypted_file"]:
        raise ValueError("Checksum mismatch: the backup file changed after it was created.")
    raw = decrypt_bytes(blob, passphrase)
    if sha256(raw) != manifest["sha256_database"]:
        raise ValueError("Checksum mismatch inside the decrypted database.")
    return raw


def prune(out_dir, keep):
    files = sorted(f for f in os.listdir(out_dir) if f.startswith("medishop_") and f.endswith(".db.enc"))
    for f in files[:-keep] if keep > 0 else []:
        for suffix in ("", ".sha256"):
            try:
                os.remove(os.path.join(out_dir, f + suffix))
            except FileNotFoundError:
                pass
        print("Removed old backup", f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir")
    ap.add_argument("--keep", type=int, default=0, help="keep only the newest N backups")
    ap.add_argument("--verify", metavar="FILE")
    ap.add_argument("--restore", nargs=2, metavar=("FILE", "OUT"))
    args = ap.parse_args()
    app = create_app()
    try:
        if args.verify:
            verify_backup(args.verify, _passphrase())
            print("OK: checksums match and the backup decrypts correctly.")
        elif args.restore:
            raw = verify_backup(args.restore[0], _passphrase())
            if os.path.exists(args.restore[1]):
                sys.exit("Refusing to overwrite " + args.restore[1])
            with open(os.open(args.restore[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
                fh.write(raw)
            print("Restored to", args.restore[1], "- stop the app and copy it over the live database file.")
        else:
            out_dir = args.out_dir or os.path.join(app.instance_path, "backups")
            path, manifest = create_backup(app.config["DATABASE"], out_dir, _passphrase())
            print("Encrypted backup written to", path)
            print("SHA-256 (encrypted file):", manifest["sha256_encrypted_file"])
            if args.keep:
                prune(out_dir, args.keep)
    except (ValueError, OSError, sqlite3.Error, KeyError) as exc:
        sys.exit(f"Backup error: {exc}")


if __name__ == "__main__":
    main()
