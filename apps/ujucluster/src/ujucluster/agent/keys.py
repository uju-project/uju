"""노드의 RSA 키입니다. 사용자의 자격 증명은 노드의 공개 키로 암호화해 보내고, 개인 키를 가진 노드만 복호화합니다.

- :class:`NCryptKey` 는 Windows 가 보관하는 내보낼 수 없는 머신 키입니다. 연산 노드에서 씁니다.
- :class:`FileKey` 는 PEM 파일의 키입니다. 개인 키를 보호하지 않으므로 개발과 테스트에만 씁니다.

키의 크기는 TPM 2.0 이 공통으로 지원하는 2048 비트입니다. OAEP-SHA256 으로 190 바이트까지 암호화할 수 있습니다.
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
from pathlib import Path
from typing import Protocol

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from ..crypto import KEY_BITS, oaep
from ..errors import ClusterError
from ..settings import AgentSettings


class NodeKey(Protocol):
    """노드의 키입니다."""

    #: 개인 키를 보관하는 방식입니다: `tpm`, `cng`, `file`. 노드 목록에 표시합니다.
    storage: str
    #: 이 키로 복호화할 때 쓰는 OAEP 해시입니다.
    oaep_hash: str

    def public_key_pem(self) -> str: ...

    def decrypt(self, ciphertext: bytes) -> bytes: ...


def open_node_key(settings: AgentSettings) -> NodeKey:
    """설정의 `key_provider` 에 맞는 키를 엽니다. 키가 없으면 만듭니다."""
    if settings.key_provider == "file":
        if not settings.key_file:
            raise ClusterError('key_provider = "file" requires [agent] key_file.')
        return FileKey(Path(settings.key_file))
    try:
        return NCryptKey(settings.key_provider, settings.key_name, settings.oaep_hash)
    except NCryptError as error:
        if settings.key_provider != "tpm":
            raise
        raise ClusterError(
            f"The TPM of this node cannot be used ({error}).\n"
            '  → If the TPM is missing or turned off, set [agent] key_provider = "cng" in ujucluster.toml and start '
            "the agent again. If a deployment tool writes that file, change the value there."
        ) from error


def _to_pem(key: rsa.RSAPublicKey) -> str:
    return key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")


# =============================================================================
# PEM 파일의 키 (개발과 테스트)
# =============================================================================


class FileKey:
    """PEM 파일에 보관하는 키입니다. 파일이 없으면 이 계정만 읽을 수 있게 만듭니다."""

    storage = "file"
    oaep_hash = "sha256"

    def __init__(self, path: Path) -> None:
        if path.is_file():
            self._key = serialization.load_pem_private_key(path.read_bytes(), password=None)
            if not isinstance(self._key, rsa.RSAPrivateKey):
                raise ClusterError(f"Not an RSA private key: {path}")
            return
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_BITS)
        pem = self._key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(pem)

    def public_key_pem(self) -> str:
        return _to_pem(self._key.public_key())

    def decrypt(self, ciphertext: bytes) -> bytes:
        return self._key.decrypt(ciphertext, oaep(self.oaep_hash))


# =============================================================================
# Windows 의 머신 키 (NCrypt)
# =============================================================================

#: `[agent] key_provider` 마다 NCrypt 키 공급자의 이름입니다. `tpm` 은 개인 키를 TPM 안에서 만들고 밖으로 내보내지
#: 않습니다. `cng` 는 Windows 키 저장소에 보관하므로, 노드의 관리자가 전용 도구로 빼낼 수 있습니다(README
#: 「Credentials」).
_PROVIDERS = {
    "tpm": "Microsoft Platform Crypto Provider",
    "cng": "Microsoft Software Key Storage Provider",
}

_NCRYPT_MACHINE_KEY_FLAG = 0x00000020
_NCRYPT_PAD_OAEP_FLAG = 0x00000004
_NTE_BAD_KEYSET = 0x80090016

#: `BCRYPT_RSAKEY_BLOB` 입니다: Magic, BitLength, cbPublicExp, cbModulus, cbPrime1, cbPrime2.
_RSA_BLOB_HEADER = struct.Struct("<6I")
_RSA_PUBLIC_MAGIC = 0x31415352


class NCryptError(OSError):
    """NCrypt 함수가 실패했습니다."""

    def __init__(self, function: str, status: int) -> None:
        super().__init__(f"{function} failed (SECURITY_STATUS {status:#010x})")


class _OaepPaddingInfo(ctypes.Structure):
    """`BCRYPT_OAEP_PADDING_INFO` 입니다."""

    _fields_ = [
        ("pszAlgId", ctypes.c_wchar_p),
        ("pbLabel", ctypes.c_void_p),
        ("cbLabel", ctypes.c_ulong),
    ]


class NCryptKey:
    """NCrypt 의 내보낼 수 없는 머신 키입니다. LocalSystem 으로 실행하는 에이전트가 엽니다."""

    def __init__(self, storage: str, name: str, oaep_hash: str) -> None:
        if sys.platform != "win32":
            raise ClusterError(
                f'key_provider = "{storage}" works only on Windows.\n'
                '  → In a development environment, set [agent] key_provider = "file".'
            )
        self.storage = storage
        self.oaep_hash = oaep_hash
        self._ncrypt = ctypes.WinDLL("ncrypt")
        self._provider = ctypes.c_void_p()
        self._key = ctypes.c_void_p()
        self._call("NCryptOpenStorageProvider", ctypes.byref(self._provider), ctypes.c_wchar_p(_PROVIDERS[storage]), 0)
        self._open_or_create(name)

    def _open_or_create(self, name: str) -> None:
        opened = self._status(
            "NCryptOpenKey",
            self._provider,
            ctypes.byref(self._key),
            ctypes.c_wchar_p(name),
            0,
            _NCRYPT_MACHINE_KEY_FLAG,
        )
        if opened == _NTE_BAD_KEYSET:
            self._create(name)
        elif opened:
            raise NCryptError("NCryptOpenKey", opened)

    def _create(self, name: str) -> None:
        self._call(
            "NCryptCreatePersistedKey",
            self._provider,
            ctypes.byref(self._key),
            ctypes.c_wchar_p("RSA"),
            ctypes.c_wchar_p(name),
            0,
            _NCRYPT_MACHINE_KEY_FLAG,
        )
        self._set_property("Length", KEY_BITS)
        if self.storage == "cng":
            # 0 은 어떤 방법으로도 내보내지 못하게 합니다. TPM 의 키는 이 속성이 없어도 내보낼 수 없습니다.
            self._set_property("Export Policy", 0)
        self._call("NCryptFinalizeKey", self._key, 0)

    def _set_property(self, name: str, value: int) -> None:
        number = ctypes.c_ulong(value)
        self._call(
            "NCryptSetProperty", self._key, ctypes.c_wchar_p(name), ctypes.byref(number), ctypes.sizeof(number), 0
        )

    def public_key_pem(self) -> str:
        kind = ctypes.c_wchar_p("RSAPUBLICBLOB")
        size = ctypes.c_ulong()
        # 버퍼 없이 부르면 필요한 크기만 알려 줍니다.
        self._call("NCryptExportKey", self._key, None, kind, None, None, 0, ctypes.byref(size), 0)
        blob = ctypes.create_string_buffer(size.value)
        self._call("NCryptExportKey", self._key, None, kind, None, blob, size, ctypes.byref(size), 0)
        return rsa_public_blob_to_pem(blob.raw[: size.value])

    def decrypt(self, ciphertext: bytes) -> bytes:
        padding = ctypes.byref(_OaepPaddingInfo(self.oaep_hash.upper(), None, 0))
        source = (self._key, ctypes.create_string_buffer(ciphertext, len(ciphertext)), len(ciphertext), padding)
        size = ctypes.c_ulong()
        self._call("NCryptDecrypt", *source, None, 0, ctypes.byref(size), _NCRYPT_PAD_OAEP_FLAG)
        plaintext = ctypes.create_string_buffer(size.value)
        try:
            self._call("NCryptDecrypt", *source, plaintext, size, ctypes.byref(size), _NCRYPT_PAD_OAEP_FLAG)
            return plaintext.raw[: size.value]
        finally:
            ctypes.memset(plaintext, 0, len(plaintext))

    def _call(self, function: str, *args: object) -> None:
        if status := self._status(function, *args):
            raise NCryptError(function, status)

    def _status(self, function: str, *args: object) -> int:
        """NCrypt 함수를 부르고 `SECURITY_STATUS` 를 부호 없는 값으로 반환합니다. 0 이면 성공입니다."""
        return getattr(self._ncrypt, function)(*args) & 0xFFFFFFFF


def rsa_public_blob_to_pem(blob: bytes) -> str:
    """`NCryptExportKey` 가 내보낸 `RSAPUBLICBLOB` 를 PEM 으로 바꿉니다.

    머리 뒤에 공개 지수와 모듈러스가 빅 엔디언으로 있습니다.
    """
    if len(blob) < _RSA_BLOB_HEADER.size:
        raise ValueError("The RSA public key blob is too short.")
    magic, _bits, exponent_size, modulus_size, _prime1, _prime2 = _RSA_BLOB_HEADER.unpack_from(blob)
    if magic != _RSA_PUBLIC_MAGIC:
        raise ValueError(f"Not an RSA public key blob (magic={magic:#x}).")
    exponent, modulus = blob[_RSA_BLOB_HEADER.size :][:exponent_size], blob[_RSA_BLOB_HEADER.size + exponent_size :]
    numbers = rsa.RSAPublicNumbers(int.from_bytes(exponent, "big"), int.from_bytes(modulus[:modulus_size], "big"))
    return _to_pem(numbers.public_key())
