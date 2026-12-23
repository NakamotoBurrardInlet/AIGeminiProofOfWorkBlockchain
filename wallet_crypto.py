# wallet_crypto.py
"""
Real Bitcoin-style cryptographic primitives for Proof of A.I. Algorithm (PoAIA) v2.0.
- secp256k1 ECDSA key generation, DER signing & verification via `cryptography` (OpenSSL 3.0+)
- WIF (Wallet Import Format) export & import for compressed secp256k1 private keys
- Double-SHA256 (dsha256), Bitcoin pairwise Merkle root, and SPV Merkle inclusion proofs
- Base58Check addresses (version 0x17 -> 'A...') using SHA-256 -> BLAKE2b-160
  for deterministic cross-platform compatibility (avoids disabled OpenSSL 3 ripemd160).
"""

import hashlib
from typing import Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
ADDRESS_VERSION_BYTE = b"\x17"  # Base58Check addresses starting with 'A'
WIF_VERSION_BYTE = b"\x97"      # 0x17 + 0x80 compressed WIF convention
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dsha256(data: bytes) -> bytes:
    """Bitcoin-standard double SHA-256."""
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def dsha256_hex(data: bytes) -> str:
    return dsha256(data).hex()


def hash160_blake(data: bytes) -> bytes:
    """20-byte pubkey hash: BLAKE2b-160(SHA-256(pubkey)) — portable across OpenSSL 3 builds."""
    return hashlib.blake2b(sha256(data), digest_size=20).digest()


def b58encode(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    chars: List[str] = []
    while n > 0:
        n, rem = divmod(n, 58)
        chars.append(BASE58_ALPHABET[rem])
    pad = 0
    for b in raw:
        if b == 0:
            pad += 1
        else:
            break
    return ("1" * pad) + "".join(reversed(chars))


def b58decode(encoded: str) -> bytes:
    n = 0
    for ch in encoded:
        idx = BASE58_ALPHABET.find(ch)
        if idx == -1:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        n = n * 58 + idx
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n > 0 else b""
    pad = 0
    for ch in encoded:
        if ch == "1":
            pad += 1
        else:
            break
    return (b"\x00" * pad) + raw


def b58check_encode(version: bytes, payload: bytes) -> str:
    body = version + payload
    checksum = dsha256(body)[:4]
    return b58encode(body + checksum)


def b58check_decode(encoded: str) -> Tuple[bytes, bytes]:
    raw = b58decode(encoded)
    if len(raw) < 5:
        raise ValueError("Base58Check string too short")
    body, checksum = raw[:-4], raw[-4:]
    if dsha256(body)[:4] != checksum:
        raise ValueError("Invalid Base58Check checksum")
    return body[:1], body[1:]


def pubkey_to_address(compressed_pubkey: bytes) -> str:
    """Derive a Base58Check %AIA% address from a 33-byte compressed secp256k1 pubkey."""
    if len(compressed_pubkey) != 33:
        raise ValueError("Expected 33-byte compressed secp256k1 public key")
    return b58check_encode(ADDRESS_VERSION_BYTE, hash160_blake(compressed_pubkey))


def is_valid_address(address: str) -> bool:
    if not isinstance(address, str) or len(address) < 26 or len(address) > 40:
        return False
    try:
        version, payload = b58check_decode(address)
        return version == ADDRESS_VERSION_BYTE and len(payload) == 20
    except ValueError:
        return False


def _serialize_private_key(
    priv: ec.EllipticCurvePrivateKey, passphrase: Optional[str] = None
) -> Tuple[str, str, str, bool]:
    pub = priv.public_key()
    compressed = pub.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.CompressedPoint,
    )
    if passphrase:
        encryption = serialization.BestAvailableEncryption(passphrase.encode("utf-8"))
        is_enc = True
    else:
        encryption = serialization.NoEncryption()
        is_enc = False

    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=encryption,
    ).decode("utf-8")

    return pubkey_to_address(compressed), compressed.hex(), priv_pem, is_enc


def generate_keypair(passphrase: Optional[str] = None) -> Tuple[str, str, str, bool]:
    """Generate a new secp256k1 keypair -> (address, pubkey_hex, priv_pem, is_encrypted)."""
    priv = ec.generate_private_key(ec.SECP256K1())
    return _serialize_private_key(priv, passphrase=passphrase)


def load_private_key(priv_pem: str, passphrase: Optional[str] = None) -> ec.EllipticCurvePrivateKey:
    pw = passphrase.encode("utf-8") if passphrase else None
    try:
        key = serialization.load_pem_private_key(priv_pem.encode("utf-8"), password=pw)
    except UnsupportedAlgorithm as e:
        raise ValueError(f"Unsupported key algorithm/curve: {e}") from e
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise TypeError("Key is not an elliptic curve private key")
    return key


def export_private_key_wif(priv_pem: str, passphrase: Optional[str] = None) -> str:
    """Export a compressed secp256k1 private key in Base58Check WIF format."""
    priv = load_private_key(priv_pem, passphrase=passphrase)
    scalar_bytes = priv.private_numbers().private_value.to_bytes(32, "big")
    return b58check_encode(WIF_VERSION_BYTE, scalar_bytes + b"\x01")


def import_private_key_wif(
    wif: str, passphrase: Optional[str] = None
) -> Tuple[str, str, str, bool]:
    """Import a compressed WIF key -> (address, pubkey_hex, priv_pem, is_encrypted)."""
    version, payload = b58check_decode(wif.strip())
    if version != WIF_VERSION_BYTE or len(payload) != 33 or payload[-1:] != b"\x01":
        raise ValueError("Invalid PoAIA compressed WIF key format")
    scalar = int.from_bytes(payload[:32], "big")
    if not (1 <= scalar < SECP256K1_N):
        raise ValueError("WIF private scalar outside secp256k1 order bounds")
    priv = ec.derive_private_key(scalar, ec.SECP256K1())
    return _serialize_private_key(priv, passphrase=passphrase)


def sign_digest_hex(priv_pem: str, digest_32: bytes, passphrase: Optional[str] = None) -> str:
    """Sign a 32-byte double-SHA256 digest using secp256k1 ECDSA (DER-encoded hex)."""
    if len(digest_32) != 32:
        raise ValueError("Digest must be 32 bytes")
    priv = load_private_key(priv_pem, passphrase=passphrase)
    sig = priv.sign(digest_32, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    return sig.hex()


def verify_digest_signature(compressed_pubkey_hex: str, sig_hex: str, digest_32: bytes) -> bool:
    """Verify a DER-encoded secp256k1 ECDSA signature over a 32-byte digest."""
    try:
        pub_bytes = bytes.fromhex(compressed_pubkey_hex)
        sig_bytes = bytes.fromhex(sig_hex)
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), pub_bytes)
        pub.verify(sig_bytes, digest_32, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def compute_merkle_root(txids_hex: List[str]) -> str:
    """Bitcoin-style pairwise double-SHA256 Merkle root (duplicates last leaf when odd)."""
    if not txids_hex:
        return "0" * 64
    level = [bytes.fromhex(h) for h in txids_hex]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        level = [dsha256(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0].hex()


def compute_merkle_proof(txids_hex: List[str], target_txid: str) -> List[Dict[str, str]]:
    """Build an SPV Merkle inclusion proof path from target_txid up to the block root."""
    if target_txid not in txids_hex:
        raise ValueError("Transaction ID not present in block")
    level = [bytes.fromhex(h) for h in txids_hex]
    idx = txids_hex.index(target_txid)
    proof: List[Dict[str, str]] = []
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        if idx % 2 == 0:
            proof.append({"hash": level[idx + 1].hex(), "position": "right"})
        else:
            proof.append({"hash": level[idx - 1].hex(), "position": "left"})
        level = [dsha256(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
        idx //= 2
    return proof


def verify_merkle_proof(txid_hex: str, merkle_root_hex: str, proof: List[Dict[str, str]]) -> bool:
    """Independently verify an SPV Merkle inclusion proof against a block header's root."""
    try:
        curr = bytes.fromhex(txid_hex)
        for step in proof:
            sib = bytes.fromhex(step["hash"])
            pos = step["position"]
            if pos == "right":
                curr = dsha256(curr + sib)
            elif pos == "left":
                curr = dsha256(sib + curr)
            else:
                return False
        return curr.hex() == merkle_root_hex
    except (ValueError, KeyError, TypeError):
        return False

