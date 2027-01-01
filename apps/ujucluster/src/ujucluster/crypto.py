"""자격 증명을 노드의 공개 키로 암호화합니다.

조정자와 에이전트가 함께 씁니다. 복호화는 개인 키를 가진 노드에서만 할 수 있습니다(:mod:`ujucluster.agent.keys`).
"""

from __future__ import annotations

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

#: 노드 키의 크기(비트)입니다. 이보다 작은 키로는 암호화하지 않습니다.
KEY_BITS = 2048
_HASHES = {"sha256": hashes.SHA256, "sha1": hashes.SHA1}


def oaep(oaep_hash: str) -> padding.OAEP:
    """RSA-OAEP 의 패딩입니다. `oaep_hash` 는 `sha256` 이나 `sha1` 입니다."""
    if oaep_hash not in _HASHES:
        raise ValueError(f"Unsupported OAEP hash: {oaep_hash} ({', '.join(_HASHES)})")
    algorithm = _HASHES[oaep_hash]()
    return padding.OAEP(mgf=padding.MGF1(algorithm=algorithm), algorithm=algorithm, label=None)


def encrypt_for(public_key_pem: str, plaintext: bytes, oaep_hash: str = "sha256") -> bytes:
    """노드의 공개 키(PEM)로 암호화합니다. 쓸 수 없는 키이면 `ValueError` 입니다."""
    key = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
    if not isinstance(key, rsa.RSAPublicKey) or key.key_size < KEY_BITS:
        raise ValueError(f"The node public key is not an RSA key of {KEY_BITS} bits or more.")
    return key.encrypt(plaintext, oaep(oaep_hash))
